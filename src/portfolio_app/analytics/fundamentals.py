"""Listing fundamentals with explicit units and exact-share-class fund fees."""
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime
import json
import math
from pathlib import Path
import re
from typing import Protocol

from portfolio_app.market.acquisition import Provenance, preserves_order, read_source
from portfolio_app.market.contracts import ListingDetails, verify_listing
from portfolio_app.market.service import current_market
from portfolio_app.market.yahoo import normalize_info as normalize_info
from portfolio_app.analytics.analytics_cache import AnalyticsCache, atomic_json, source_retrieval, utc_now
from portfolio_app.market.conversion import timestamp
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.locking import write_lock as _write_lock
from portfolio_app.workspace.workspace_lock import document_write


@dataclass(frozen=True)
class MetricDefinition:
    label: str
    unit: str
    description: str


DEFINITIONS = {
    'trailing_pe': MetricDefinition('P/E (trailing)', 'ratio', 'Price divided by trailing 12-month earnings; nonpositive ratios are not meaningful.'),
    'forward_pe': MetricDefinition('P/E (forward)', 'ratio', 'Price divided by provider-estimated forward earnings.'),
    'price_book': MetricDefinition('Price / book', 'ratio', 'Price divided by book value per share.'),
    'price_sales': MetricDefinition('Price / sales', 'ratio', 'Market capitalization divided by trailing revenue.'),
    'market_cap': MetricDefinition('Market capitalization', 'currency', 'Provider market value of the company, in quote currency.'),
    'distribution_yield': MetricDefinition('Trailing cash yield', 'fraction', 'Trailing cash dividends or distributions divided by price; not a forecast.'),
    'payout_ratio': MetricDefinition('Payout ratio', 'fraction', 'Provider-reported dividends relative to earnings.'),
    'revenue_growth': MetricDefinition('Revenue growth', 'fraction', 'Provider-reported year-over-year quarterly revenue growth.'),
    'earnings_growth': MetricDefinition('Earnings growth', 'fraction', 'Provider-reported year-over-year quarterly earnings growth.'),
    'profit_margin': MetricDefinition('Profit margin', 'fraction', 'Provider-reported net income relative to revenue.'),
    'return_equity': MetricDefinition('Return on equity', 'fraction', 'Provider-reported trailing net income relative to shareholder equity.'),
    'fee': MetricDefinition('TER / annual fund fee', 'fraction', 'Annual recurring fund cost, already reflected in the fund price. Fee definitions vary by source. For charges paid on a trade, open the holding and choose Transactions.'),
    'fund_assets': MetricDefinition('Fund assets', 'currency', 'Provider-reported assets in fund reporting currency; unavailable when that currency is unspecified.'),
    'fund_pe': MetricDefinition('Fund-reported P/E', 'ratio', 'Provider aggregate valuation of fund holdings; methodology may differ from direct equities.'),
    'fund_pb': MetricDefinition('Fund-reported price / book', 'ratio', 'Provider aggregate book-value multiple of fund holdings.'),
}


@dataclass(frozen=True)
class Metric:
    value: float | None = None
    unit: str = ''
    source: str = ''
    as_of: str = ''
    note: str = ''
    # A saved override or dated issuer fact has its own evidence. It does
    # not inherit the delivery, status or age of adjacent market statistics.
    delivery: str = 'provider'


@dataclass(frozen=True)
class Fundamentals:
    ticker: str
    kind: str = 'unknown'
    metrics: dict[str, Metric] = field(default_factory=dict)
    status: str = 'unavailable'
    fetched_at: str = ''
    note: str = ''
    listing: ListingDetails | None = None
    source: Provenance | None = None


@dataclass(frozen=True)
class FundFee:
    rate: float
    source: str
    verified_on: str
    label: str = 'TER'
    accumulating: bool = False


# Public issuer metadata, independent of any user's portfolio. These are dated
# observations, not an automatic feed. Overrides remain in the private workspace.
PUBLIC_FEES = {
    'IE00BMC38736': FundFee(.0035, 'https://www.vaneck.com/ucits/en/semiconductor-etf/', '2026-09-27', accumulating=True),
    'IE00BJ0KDQ92': FundFee(.0012, 'https://etf.dws.com/en-gb/product-finder/', '2026-09-27', accumulating=True),
    'IE00BKM4GZ66': FundFee(.0018, 'https://www.ishares.com/uk/individual/en/products/264659/ishares-msci-emerging-markets-imi-ucits-etf', '2026-09-27', accumulating=True),
    'LU1681041460': FundFee(.00229, 'https://www.amundietf.com/pdfDocuments/kiid/LU1681041460/ENG/GBR/20260211', '2026-09-27', 'Estimated ongoing charges (KIID 2026-02-11)', True),
}


def finite(value):
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (ValueError, TypeError):
        return None


class FundamentalsProvider(Protocol):
    def fetch(self, ticker: str) -> Fundamentals: ...


class MetricsReader:
    def __init__(self, market=None):
        self.market = market or current_market()

    def fetch(self, ticker):
        return self.market.fundamentals(ticker)


# Compatibility for existing provider injection and instrumentation.
YahooFundamentalsProvider = MetricsReader


class DemoFundamentalsProvider:
    def fetch(self, ticker):
        # Deliberately invented values, unrelated to the named public instruments.
        info = dict(quoteType='EQUITY', trailingPE=20., forwardPE=18., priceToBook=3.,
                    priceToSalesTrailing12Months=4., marketCap=1e9, currency='EUR',
                    trailingAnnualDividendYield=.02, payoutRatio=.4, revenueGrowth=.1,
                    earningsGrowth=.12, profitMargins=.2, returnOnEquity=.15)
        return replace(normalize_info(ticker, info, source='Synthetic demo'), note='Synthetic demo fundamentals')


def fee_key(row):
    return 'isin:' + str(row['isin']).strip().upper() if row.get('isin') else 'ticker:' + str(row.get('ticker', '')).strip().upper()


def validate_fee(key: str, fee: FundFee):
    if not re.fullmatch(r'(isin:[A-Z]{2}[A-Z0-9]{9}[0-9]|ticker:[A-Z0-9^=._-]+)', key):
        raise DataError('A fee needs an exact ISIN or listing ticker.')
    if finite(fee.rate) is None or not isinstance(fee.rate, (float, int)) or not 0 <= fee.rate <= 1:
        raise DataError('Annual fees must be finite fractions between zero and one.')
    if not isinstance(fee.source, str) or not fee.source.strip() or not isinstance(fee.label, str):
        raise DataError('Enter a fee source and text label.')
    if not isinstance(fee.accumulating, bool) or date.fromisoformat(fee.verified_on) > date.today():
        raise DataError('Enter a valid verification date and accumulation policy.')


def load_fee_overrides(path: Path) -> dict[str, FundFee]:
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text())
        result = {}
        for key, record in raw.items():
            fee = FundFee(**record)
            validate_fee(key, fee)
            result[key] = fee
        return result
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise DataError('Invalid private fund fee overrides') from exc


@document_write
def save_fee_override(path: Path, key: str, fee: FundFee | None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with _write_lock(path.with_suffix('.lock')):
        records = load_fee_overrides(path)
        if fee is None:
            records.pop(key, None)
        else:
            validate_fee(key, fee)
            records[key] = fee
        atomic_json(path, {key: asdict(value) for key, value in records.items()})


def apply_fund_metadata(snapshot, row, overrides, *, today=None):
    today = today or date.today()
    isin = str(row.get('isin') or '').upper()
    public = PUBLIC_FEES.get(isin)
    # An explicit saved type is authoritative; unknown rows may use provider metadata.
    declared = row.get('instrument_type') or 'unknown'
    kind = declared if declared != 'unknown' else ('etf' if public else snapshot.kind)
    if kind not in {'equity', 'etf'}:
        return replace(snapshot, kind=kind, metrics={})
    if kind == 'equity':
        return replace(snapshot, kind=kind, metrics={k: v for k, v in snapshot.metrics.items()
                       if k not in {'fee', 'fund_assets', 'fund_pe', 'fund_pb'}})
    metrics = {k: v for k, v in snapshot.metrics.items() if k in {'fee', 'fund_assets', 'fund_pe', 'fund_pb', 'distribution_yield'}}
    # Never interpret equity dividend fields as fund metrics after a type mismatch.
    if snapshot.kind != 'etf':
        metrics = {}
    fee = overrides.get(fee_key(row)) or public
    if fee:
        age = (today - date.fromisoformat(fee.verified_on)).days
        metrics['fee'] = Metric(fee.rate, 'fraction', fee.source, fee.verified_on,
            fee.label + (' · private override' if fee_key(row) in overrides else ' · dated issuer metadata')
            + (' · verification older than 90 days' if age > 90 else ''), delivery='verified')
        income_source = fee if fee.accumulating else public if public and public.accumulating else None
        if income_source:
            metrics['distribution_yield'] = Metric(0., 'fraction', income_source.source, income_source.verified_on,
                                                   'Accumulating share class: no cash distributions', delivery='verified')
    return replace(snapshot, kind='etf', metrics=metrics)


def _retrieval(data):
    profile = (data.get('listing') or {}).get('profile_retrieved', '')
    if profile and any(m.get('delivery') == 'profile' for m in data.get('metrics', {}).values()):
        return timestamp((profile, source_retrieval(data)))
    return source_retrieval(data)


class FundamentalsService:
    def __init__(self, provider: FundamentalsProvider, directory: Path | None = None, *, now=utc_now):
        self.provider, self.cache = provider, AnalyticsCache(directory, now=now, retrieval=_retrieval)

    def cached(self, ticker: str):
        ticker = ticker.strip().upper()
        if not ticker:
            return Fundamentals('', note='No listing ticker'), False
        result, due = self.cache.cached('fundamentals-v1:' + ticker)
        return self._decode(ticker, result), due

    def get(self, ticker: str, *, refresh=False):
        if not ticker:
            return Fundamentals('', note='No listing ticker')
        ticker = ticker.strip().upper()

        def fetch():
            value = self.provider.fetch(ticker)
            if value.ticker.upper() != ticker:
                raise ValueError('Different fundamentals listing.')
            return asdict(value)

        def check(saved, incoming):
            previous = self._decode(ticker, saved)
            if previous.status == 'unavailable':
                return
            if previous.kind != 'unknown' and previous.kind != incoming['kind']:
                raise ValueError('Different security type.')
            if not preserves_order(previous.source, read_source(incoming.get('source'))):
                raise ValueError('Company statistics predate the saved observation.')
            listing = incoming.get('listing')
            current = ListingDetails(**listing) if listing else None
            verify_listing(previous.listing, current)
            # A fresh fund supplement can share an earlier company profile.
            if (previous.listing and previous.listing.profile_retrieved
                    and any(metric.delivery == 'profile' for metric in previous.metrics.values())
                    and any(metric.get('delivery') == 'profile' for metric in incoming['metrics'].values())
                    and (not current or not current.profile_retrieved
                         or datetime.fromisoformat(current.profile_retrieved)
                         < datetime.fromisoformat(previous.listing.profile_retrieved))):
                raise ValueError('Company profile predates the saved observation.')

        result = self.cache.get('fundamentals-v1:' + ticker, fetch, refresh=refresh,
                                preserve_updates=True, validate_update=check)
        return self._decode(ticker, result)

    @staticmethod
    def _decode(ticker, result):
        try:
            raw = result.data or {}
            if raw.get('ticker', ticker).upper() != ticker:
                raise ValueError('Different cached listing.')
            listing = ListingDetails(**raw['listing']) if raw.get('listing') else None
            source = read_source(raw.get('source'))
            if listing:
                if (not all(isinstance(s, str) for s in (listing.currency, listing.isin, listing.kind, listing.profile_retrieved))
                        or listing.kind and listing.kind != raw.get('kind')
                        or listing.profile_retrieved and datetime.fromisoformat(listing.profile_retrieved).tzinfo is None
                        or source and source.coverage.currency != listing.currency):
                    raise ValueError('Invalid listing metadata')
            metrics = {key: Metric(**value) for key, value in raw.get('metrics', {}).items() if key in DEFINITIONS}
            if any(value.delivery not in {'profile', 'provider', 'verified'}
                   or value.value is not None and finite(value.value) is None for value in metrics.values()):
                raise ValueError('Invalid cached metric')
            return Fundamentals(ticker, raw.get('kind', 'unknown'), metrics, result.status, _retrieval(raw) or result.fetched_at,
                                result.note or raw.get('note', ''), listing, source)
        except (ValueError, TypeError, AttributeError):
            return Fundamentals(ticker, note='Invalid cached fundamentals; refresh to retry.')
