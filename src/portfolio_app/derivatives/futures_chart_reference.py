"""Curated market-chart references; never inputs to valuation, risk or settlement."""
from dataclasses import dataclass
from types import MappingProxyType

from portfolio_app.derivatives.derivative_market import CATALOG
from portfolio_app.market.index_sources import index_etf


@dataclass(frozen=True)
class ChartReference:
    ticker: str
    name: str
    currency: str
    convention: str
    index_points: bool = True
    source: str = 'Yahoo Finance'


# World contracts use exchange prices of an accumulating ETF for context.
_WORLD = {currency: index_etf(f'MSCI:990100:NETR:{currency}') for currency in ('EUR', 'USD', 'GBP')}
REFERENCES = MappingProxyType({item.ticker: item for item in (
    ChartReference('^GDAXI', 'DAX', 'EUR', 'Gross total return'),
    ChartReference('^STOXX50E', 'EURO STOXX 50', 'EUR', 'Price return'),
    ChartReference('^STOXX', 'STOXX Europe 600', 'EUR', 'Price return'),
    ChartReference('^FTSE', 'FTSE 100', 'GBP', 'Price return'),
    *(ChartReference(ticker, 'iShares Core MSCI World UCITS ETF', currency, 'ETF proxy',
                     index_points=False) for currency, ticker in _WORLD.items()),
)})
PRODUCT_REFERENCES = MappingProxyType(dict(
    FXXP='^STOXX', FSXE='^STOXX50E', FDAX='^GDAXI', FDXM='^GDAXI', FDXS='^GDAXI', FESX='^STOXX50E', FTUK='^FTSE',
    FMWN=_WORLD['EUR'], FMWO=_WORLD['USD'], FMWB=_WORLD['GBP']))


def reference_for(contract):
    """Never infer a custom underlying from a name or look-through holding."""
    product = CATALOG.get(contract.product)
    if (product is None or contract.exchange != 'EUREX'
            or contract.currency != product.currency
            or contract.return_convention != product.return_convention):
        return None
    return REFERENCES.get(PRODUCT_REFERENCES.get(contract.product))
