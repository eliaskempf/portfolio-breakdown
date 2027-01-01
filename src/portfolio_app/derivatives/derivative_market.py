"""Free, exact-contract observations. Fetching a quote never records cash or trades.

The website statistics interface is not a guaranteed historical-data service.
Its date selector may advertise dates with no rows. Final settlements must be
entered manually until a separately verified final-settlement source is added.
"""
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path
import re
from types import MappingProxyType

from portfolio_app.derivatives.eurex_products import INDEX_FUTURES
from portfolio_app.derivatives.derivative_types import ContractSpec, PriceObservation
from portfolio_app.market.acquisition import Capability, Coverage, Failure, Result, Unavailable, fresh_request
from portfolio_app.market.feeds import EUREX, public_feeds
from portfolio_app.market.provider_json import decode_json
from portfolio_app.market.transport import get_bytes
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.storage import revision, save_document


class SettlementNotPublished(DataError):
    """The source still advertises an earlier business date."""


class SettlementUnavailable(DataError):
    """The requested historical date/contract has no available source row."""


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


def _product(code, name, currency, multiplier, tick, convention, underlying, isin, path, pid, *, as_of='2026-10-11'):
    return ProductDefinition(code, name, currency, Decimal(multiplier), Decimal(tick),
                             convention, underlying, isin, 'https://www.eurex.com/ex-en/markets/idx/' + path, pid, as_of)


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


def product_label(code, *, listed=True):
    """Use the exchange name for catalog products, retaining custom codes verbatim."""
    spec = CATALOG.get(code) if listed else None
    return f'{code} · {spec.name}' if spec else code


def contract_product_label(contract):
    try:
        _known_product(contract)
    except DataError:
        return contract.product
    return product_label(contract.product)


def investment_label(contract, name):
    """Expand former generated defaults without changing a custom investment name."""
    if name.casefold() in {f'{contract.product} future'.casefold(), f'{contract.product} futures'.casefold()}:
        return contract_product_label(contract)
    return name


def _day(value):
    try:
        return date.fromisoformat(value) if isinstance(value, str) else date.fromisoformat(value.isoformat())
    except (ValueError, TypeError, AttributeError) as exc:
        raise DataError('A valid ISO business date is required.') from exc


def make_contract(product, expiry, *, last_trade_date='', final_settlement_date=''):
    """Use curated economics with an explicit maturity; never invent a calendar."""
    try:
        spec = CATALOG[product]
    except KeyError as exc:
        raise DataError('Product is not in the verified catalog. Enter a manual contract.') from exc
    maturity = _day(expiry).isoformat()
    return ContractSpec(product=product, expiry=maturity, currency=spec.currency,
                        multiplier=spec.multiplier, tick=spec.tick, name=spec.name,
                        source=spec.source, as_of=spec.as_of,
                        last_trade_date=last_trade_date or maturity,
                        final_settlement_date=final_settlement_date,
                        return_convention=spec.return_convention)


def manual_contract(product, expiry, currency, multiplier, tick, **metadata):
    """Manual specifications are available without a network or catalog match."""
    return ContractSpec(product=product, expiry=_day(expiry).isoformat(), currency=currency,
                        multiplier=multiplier, tick=tick, **metadata)


def manual_mark(contract, business_date, price, *, source='manual', kind='manual'):
    if not source.strip():
        raise DataError('A manual price requires provenance.')
    return PriceObservation(contract_id=contract.id, date=_day(business_date).isoformat(),
                            price=price, kind=kind, source=source,
                            observed_at=datetime.now(timezone.utc).isoformat())


def _get(url, *, redirects=True):
    return get_bytes(url, hosts={'www.eurex.com'}, timeout=20, limit=4 * 1024**2,
                     redirects=redirects).decode('utf-8-sig')


def download(url):
    """Eurex product pages can contain a session token. Never cache this HTML."""
    product = next((p for p in CATALOG.values() if p.source == url), None)
    if product is None:
        raise DataError('Unsupported Eurex product page.')
    result = public_feeds().read(
        Capability.PRODUCT, 'EUREX', product.product, 'product page', {EUREX: lambda: _get(url)},
        validate=lambda html: Coverage(observed=statistics_request(html, product)[0].isoformat()),
        ttl=0, retry=False)
    if result.value is None:
        raise DataError('Free market source is unavailable. Saved observations are retained.')
    return result.value


def statistics_request(html, product):
    """Discover a business date/API identifier from the verified product page."""
    candidates = []
    try:
        pattern = r'<script\b[^>]*data-product="' + re.escape(product.statistics_id) + r'"[^>]*>(.*?)</script>'
        for script in re.findall(pattern, html, re.S):
            raw = decode_json(script)
            if 'busDate' in raw and 'productId' in raw:
                if str(raw['productId']) != product.statistics_id:
                    continue
                day = datetime.strptime(raw['busDate'], '%Y%m%d').date()
                if day > date.today():
                    raise ValueError('Future business date')
                candidates.append((day, str(raw['productId'])))
        if len(set(candidates)) != 1:
            raise ValueError('Missing or ambiguous product statistics')
        return candidates[0]
    except (ValueError, TypeError, KeyError) as exc:
        raise DataError('Could not verify the Eurex product business date.') from exc


def _url(product, day):
    return f'https://www.eurex.com/api/v1/overallstatistics/{product.statistics_id}?busdate={day:%Y%m%d}&filtertype=overview'


def _rows(raw, product, day):
    try:
        if (raw['meta']['productCode'] != product.product or raw['meta']['isin'] != product.product_isin
                or raw['meta'].get('productType', 'F') != 'F'):
            raise ValueError('Wrong instrument')
        published = {datetime.strptime(value, '%d-%m-%Y %H:%M').date() for value in raw['header']['tradingDates']}
        if day not in published or day > date.today():
            raise ValueError('Requested business date is unavailable')
        rows = raw.get('dataRows', [])
        if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
            raise ValueError('No observations for requested business date')
        # The list of available dates alone does not identify a selected
        # date. Reject any explicit conflicting business date. A row's
        # 'date' field is the contract maturity.
        labels = {day.isoformat(), day.strftime('%Y%m%d'), day.strftime('%d-%m-%Y')}
        for item in (raw, raw['header'], raw['meta'], *rows):
            for name in ('busDate', 'busdate', 'businessDate', 'selectedTradingDate'):
                if (name in item and str(item[name]) not in labels
                        and datetime.strptime(str(item[name]), '%d-%m-%Y %H:%M').date() != day):
                    raise ValueError('Mismatched business date')
        return rows
    except (KeyError, ValueError, TypeError) as exc:
        raise DataError(f'Could not verify Eurex observations: {exc}') from exc


def statistics(product, day, fetch=download):
    """One verified product/day document across positions, planning and studies.

    The exchange date selector describes available history. The exact busdate
    parameter selects the requested rows. Maturity checks stay with the caller.
    """
    day = _day(day)
    if CATALOG.get(product.product) != product or day > date.today():
        raise DataError('Invalid Eurex product or business date.')
    url = _url(product, day)
    if fetch is not download:
        return Result(decode_json(fetch(url)))

    def load():
        # The exact query selects a business date. A redirect could drop it
        # while still advertising that date in the selector.
        raw = decode_json(_get(url, redirects=False))
        meta = raw['meta']
        if (meta['productCode'] != product.product or meta['isin'] != product.product_isin
                or meta.get('productType', 'F') != 'F'):
            raise Unavailable(Failure.IDENTITY)
        available = {datetime.strptime(d, '%d-%m-%Y %H:%M').date() for d in raw['header']['tradingDates']}
        if available and day > max(available):
            raise Unavailable(Failure.NOT_PUBLISHED)
        if day not in available or not raw.get('dataRows'):
            raise Unavailable(Failure.NO_HISTORY)
        rows = _rows(raw, product, day)
        # Retain only public contract fields used by the consumers. Neither
        # the product page nor arbitrary response metadata belongs in cache.
        monthly = []
        for row in rows:
            if row.get('contractType') != 'M':
                continue
            datetime.strptime(row['date'], '%Y%m%d')
            value = row.get('dSettle')
            if value is not None and (type(value) not in (int, float, str) or len(str(value)) > 64):
                raise Unavailable(Failure.INVALID)
            monthly.append(dict(contractType='M', date=row['date'], dSettle=value))
        if not monthly:
            raise Unavailable(Failure.NO_HISTORY)
        return dict(meta=dict(productCode=product.product, isin=product.product_isin, productType='F'),
                    header=dict(tradingDates=raw['header']['tradingDates']), dataRows=monthly)

    result = public_feeds().read(
        Capability.SETTLEMENT, 'EUREX', (product.product, product.statistics_id, day), 'daily statistics',
        {EUREX: load}, validate=lambda _: Coverage(day.isoformat(), product.currency),
        ttl=60, timeout=30, copy=deepcopy, size=lambda raw: 1024 + len(repr(raw))*12)
    if result.value is None:
        reason = result.failures[-1].reason
        if reason == Failure.NOT_PUBLISHED:
            raise SettlementNotPublished('Awaiting publication for the requested business date.')
        if reason == Failure.NO_HISTORY:
            raise SettlementUnavailable('Daily settlement history is unavailable for this business date.')
        raise DataError('Could not verify Eurex observations. Saved observations are retained.')
    return result


def _known_product(contract):
    product = CATALOG.get(contract.product)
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


def _settlement_price(row, tick):
    price = Decimal(str(row['dSettle']))
    if not price.is_finite() or price <= 0:
        raise ValueError('Invalid daily settlement')
    # Remove tiny binary-float tails without restricting valid off-tick settlements.
    nearest = (price / tick).to_integral_value() * tick
    return nearest if abs(price-nearest) <= tick * Decimal('0.00000001') else price


def parse_settlement(raw, contract, business_date, *, source, observed_at=None):
    product, day = _known_product(contract), _day(business_date)
    if day >= _day(contract.last_trade_date or contract.expiry):
        raise DataError('Automatic final/expiry-day settlement is unsupported; record a verified final settlement manually.')
    if source != _url(product, day):
        raise DataError('Settlement source does not match the requested product and date.')
    try:
        rows = [r for r in _rows(raw, product, day)
                if r.get('contractType') == 'M' and r.get('date') == _day(contract.expiry).strftime('%Y%m%d')]
        if len(rows) != 1:
            raise ValueError('Exact maturity is missing or ambiguous')
        price = _settlement_price(rows[0], contract.tick)
        return PriceObservation(contract_id=contract.id, date=day.isoformat(), price=price,
                                kind='daily_settlement', source=source,
                                observed_at=observed_at or datetime.now(timezone.utc).isoformat())
    except (KeyError, ValueError, TypeError, InvalidOperation) as exc:
        raise DataError(f'Could not verify the exact contract settlement: {exc}') from exc


def fetch_settlement(contract, business_date, fetch=download):
    product, day = _known_product(contract), _day(business_date)
    if day >= _day(contract.last_trade_date or contract.expiry):
        raise DataError('Automatic final/expiry-day settlement is unsupported; record a verified final settlement manually.')
    url = _url(product, day)
    try:
        report = statistics(product, day, fetch)
        raw = report.require()
    except DataError:
        raise
    except (ValueError, TypeError) as exc:
        raise DataError('Market source returned invalid statistics.') from exc
    try:
        if raw['meta']['productCode'] != product.product or raw['meta']['isin'] != product.product_isin:
            raise ValueError('Wrong product')
        published = [datetime.strptime(value, '%d-%m-%Y %H:%M').date() for value in raw['header']['tradingDates']]
        if published and day > max(published):
            raise SettlementNotPublished('Awaiting publication for the requested business date.')
        if day not in published or not raw.get('dataRows'):
            raise SettlementUnavailable('Daily settlement history is unavailable for this business date.')
        if not any(row.get('contractType') == 'M' and row.get('date') == contract.expiry.replace('-', '')
                   for row in raw['dataRows']):
            raise SettlementUnavailable('The exact maturity has no published daily settlement.')
    except (SettlementNotPublished, SettlementUnavailable):
        raise
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise DataError('Cannot verify settlement publication status.') from exc
    # Daily settlements use the start of retrieval as a conservative ordering
    # bound. An in-flight response may already be obsolete when a later
    # scanner joins it. The exchange business date is still the requested day.
    requested = (report.source.started or report.source.retrieved) if report.source else None
    return parse_settlement(raw, contract, day, source=url, observed_at=requested)


def _standard_series(product, fetch):
    try:
        spec = CATALOG[product]
        day, _ = statistics_request(fetch(spec.source), spec)
        raw = statistics(spec, day, fetch).require()
        rows = _rows(raw, spec, day)
        series = {}
        for row in rows:
            if row.get('contractType') != 'M':
                continue
            expiry = datetime.strptime(row['date'], '%Y%m%d').date()
            if expiry > day:
                series[expiry.isoformat()] = row if expiry.isoformat() not in series else None
        return day, series
    except (KeyError, ValueError, TypeError) as exc:
        raise DataError('Could not discover supported contract maturities.') from exc


def discover_contracts(product, fetch=download):
    """List observed maturities only; not a promise of liquidity/history coverage."""
    _, series = _standard_series(product, fetch)
    return tuple(make_contract(product, expiry) for expiry in sorted(series))


@dataclass(frozen=True)
class QuoteResult:
    observation: PriceObservation | None
    status: str  # fresh, cached, stale, unavailable
    message: str = ''


class SettlementCache:
    """Private per-contract/date observations, with optimistic revision checks."""
    def __init__(self, root):
        self.root = Path(root)

    def _path(self, contract, day):
        identity = sha256(contract.id.encode()).hexdigest()
        return self.root / identity / (_day(day).isoformat() + '.json')

    def load(self, contract, business_date):
        path = self._path(contract, business_date)
        if not path.exists():
            return None
        try:
            raw = json.loads(path.read_text())
            if raw['version'] != 1:
                raise ValueError('Unsupported cache version')
            observation = PriceObservation(**raw['observation'])
            if observation.contract_id != contract.id or observation.date != _day(business_date).isoformat():
                raise ValueError('Wrong observation identity')
            return observation
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise DataError('Invalid saved contract observation.') from exc

    def save(self, contract, observation, expected_revision):
        if observation.contract_id != contract.id:
            raise DataError('Observation belongs to another contract.')
        path = self._path(contract, observation.date)
        save_document(path, json.dumps({'version': 1, 'observation': asdict(observation)}, default=str) + '\n', expected_revision)

    def get(self, contract, business_date, *, refresh=False, fetch=download, as_of=None, max_age_days=7):
        day = _day(business_date)
        current = _day(as_of or date.today())
        if day > current:
            raise DataError('A quote cannot be later than the valuation date.')
        path = self._path(contract, day)
        expected = revision(path)
        saved = self.load(contract, day)
        stale = (current - day).days > max_age_days
        if saved is not None and not refresh:
            return QuoteResult(saved, 'stale' if stale else 'cached')
        try:
            with fresh_request(refresh):
                observed = fetch_settlement(contract, day, fetch)
        except (DataError, OSError) as exc:
            return QuoteResult(saved, 'stale' if saved else 'unavailable', str(exc))
        self.save(contract, observed, expected)
        return QuoteResult(observed, 'stale' if stale else 'fresh')
