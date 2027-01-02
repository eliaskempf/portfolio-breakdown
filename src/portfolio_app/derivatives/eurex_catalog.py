"""Verified Eurex product terms, independent of price adapters and the journal."""

from dataclasses import dataclass, replace
from decimal import Decimal
from types import MappingProxyType

from portfolio_app.derivatives.derivative_types import ContractSpec
from portfolio_app.derivatives.eurex_products import INDEX_FUTURES
from portfolio_app.portfolio.holdings import DataError


@dataclass(frozen=True)
class ProductDefinition:
    product: str
    name: str
    currency: str
    multiplier: Decimal
    tick: Decimal
    return_convention: str
    underlying: str
    product_isin: str
    source: str
    statistics_id: str
    as_of: str = '2026-10-11'
    trade_entry_tick: Decimal | None = None
    index_code: str = ''

    @property
    def price_precision(self) -> Decimal:
        # Settlement parsing only removes binary noise. It never imposes a fill grid.
        return self.trade_entry_tick or self.tick


def _product(code, name, currency, multiplier, tick, convention, underlying, isin, path, pid, *, as_of='2026-10-11'):
    product = ProductDefinition(code, name, currency, Decimal(multiplier), Decimal(tick),
                             convention, underlying, isin, 'https://www.eurex.com/ex-en/markets/idx/' + path, pid, as_of)
    if code == 'FTAW':
        # XEUR RDF 2026-12-31, outright complexity 1. TrdType 0 vs T7 TES.
        # https://www.eurex.com/ex-en/find/circulars/circular-3932234
        return replace(product, as_of='2026-12-31', trade_entry_tick=Decimal('0.01'), index_code='TAWNT01U')
    return product


# Public product metadata, verified against Eurex specifications. MSCI multipliers
# and ticks also appear in the public MSCI specifications/vendor-codes workbook.
CATALOG = MappingProxyType({p.product: p for p in (
    _product('FMWN', 'MSCI World EUR', 'EUR', '100', '.05', 'net', 'MSCI World', 'DE000A11Q364',
             'msci/regional/MSCI-World-Index-Futures-in-EUR-254542', '33934'),
    _product('FMWO', 'MSCI World USD', 'USD', '10', '1', 'net', 'MSCI World', 'DE000A1RRXJ7',
             'msci/regional/MSCI-World-Index-Futures-in-USD-254552', '33938'),
    _product('FMWB', 'MSCI World GBP', 'GBP', '5', '1', 'net', 'MSCI World', 'DE000A2RPLX5',
             'msci/regional/MSCI-World-Index-Futures-in-GBP-1525872', '1525870'),
    _product('FESX', 'EURO STOXX 50', 'EUR', '10', '1', 'price', 'EURO STOXX 50', 'DE0009652388',
             'stx/euro-stoxx-50-derivatives/products/EURO-STOXX-50-Index-Futures-160088', '34652'),
    _product('FTUK', 'FTSE 100', 'GBP', '10', '.5', 'price', 'FTSE 100', 'DE000A2QNKH7',
             'ftse/ftse-100/ftse-100-derivatives/FTSE-100-Index-Futures-2593794', '2593794'),
    _product('FDAX', 'DAX', 'EUR', '25', '1', 'gross', 'DAX', 'DE0008469594',
             'dax/DAX-Futures-139902', '34642'),
    _product('FDXM', 'Mini-DAX', 'EUR', '5', '1', 'gross', 'DAX', 'DE000A160WT6',
             'dax/Mini-DAX-Futures-34666', '34666'),
    _product('FDXS', 'Micro-DAX', 'EUR', '1', '1', 'gross', 'DAX', 'DE000A2QNFN5',
             'dax/Micro-DAX-Futures-2615492', '2615492'),
    *(_product(*row, as_of='2026-12-24') for row in INDEX_FUTURES),
)})


# The earlier catalogue stored the generic minimum and did not verify the index
# return convention. Keep its saved terms and quote identity exactly as recorded.
_LEGACY_FTAW = replace(CATALOG['FTAW'], as_of='2026-12-24', tick=Decimal('0.01'),
                       return_convention='unknown', index_code='', trade_entry_tick=None)


def _known_product(contract):
    product = CATALOG.get(contract.product)
    if (contract.product == 'FTAW' and contract.source == _LEGACY_FTAW.source
            and contract.as_of == _LEGACY_FTAW.as_of):
        product = _LEGACY_FTAW
    if (product is None or contract.exchange != 'EUREX' or contract.currency != product.currency
            or contract.multiplier != product.multiplier or contract.tick != product.tick
            or contract.return_convention != product.return_convention):
        raise DataError('Automatic data requires a matching verified contract specification. Use manual entry.')
    return product


def recorded_product(contract: ContractSpec) -> ProductDefinition | None:
    """Attribute saved terms only when their original source and review date match."""
    try:
        product = _known_product(contract)
    except DataError:
        return None
    if contract.source == product.source and contract.as_of == product.as_of:
        return product
    return None


def execution_terms(contract: ContractSpec) -> ProductDefinition | None:
    """Apply current trading rules to verified products, including earlier catalogue vintages."""
    if contract.product != 'FTAW' or not recorded_product(contract):
        return None
    return CATALOG[contract.product]


def same_listed_maturity(first: ContractSpec, second: ContractSpec) -> bool:
    """Allow only the documented catalogue revision, never a conflicting manual specification."""
    return (first.id == second.id and first.as_of != second.as_of
            and execution_terms(first) is not None and execution_terms(second) is not None
            and (first.last_trade_date or first.expiry) == (second.last_trade_date or second.expiry)
            and (first.final_settlement_date or first.expiry) == (second.final_settlement_date or second.expiry))


def execution_tick(contract: ContractSpec, method: str) -> Decimal:
    if not method:
        # Unspecified legacy fills use their stored minimum. Never infer the venue from price.
        return contract.tick
    terms = execution_terms(contract)
    if terms is None:
        raise DataError('Execution method requires a verified contract with separate trading increments.')
    return terms.trade_entry_tick if method == 'trade_entry' else terms.tick
