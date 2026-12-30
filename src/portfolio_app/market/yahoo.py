"""The yfinance boundary. No portfolio, account or ledger data enters this module."""
from __future__ import annotations

from dataclasses import replace
import inspect
import os
import re
from urllib.parse import urlsplit
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING

from portfolio_app.market.acquisition import Failure, Unavailable, reject_response, wire_timeout
from portfolio_app.market.contracts import Basis, DailyBars, DailyRequest, FXPair, ListingDetails, OptionChain
from portfolio_app.market.listing_quality import quote_issue

if TYPE_CHECKING:
    from portfolio_app.analytics.fundamentals import Fundamentals
    from portfolio_app.market.instruments import Instrument


def provider_cache() -> Path:
    from portfolio_app.settings import state_path

    # yfinance owns these SQLite files. Never put session cookies into a
    # portable portfolio or point a process-global setting at the last search.
    return state_path() / 'provider-cache' / str(os.getpid())


_lock = RLock()
_configured = None
_session = None


def _sdk():
    global _configured, _session
    import yfinance as yf
    with _lock:
        if _configured != os.getpid():
            location = provider_cache()
            location.mkdir(parents=True, exist_ok=True)
            yf.set_tz_cache_location(str(location))
            # The SDK settings are process-global. Configure once, before
            # creating any ticker, so concurrent jobs cannot hide failures.
            yf.config.debug.hide_exceptions = False
            yf.config.network.retries = 0
            _session = None
            _configured = os.getpid()
    return yf


def _instrument_session(session):
    """Meter the SDK's own calls, including cookie and timezone requests."""
    send = session.request

    def request(method, url, **kwargs):
        kwargs['timeout'] = wire_timeout(min(float(kwargs.get('timeout') or 10), 15))
        try:
            response = send(method, url, **kwargs)
        except Exception as exc:
            # curl_cffi and requests expose different network exceptions.
            if isinstance(exc, (TimeoutError, ConnectionError)) or type(exc).__name__ in {
                    'ConnectionError', 'Timeout', 'ConnectTimeout', 'ReadTimeout', 'DNSError'}:
                raise Unavailable(Failure.TEMPORARY) from None
            raise
        # The cookie bootstrap deliberately visits a non-resource returning
        # 404. Reject rate limits and authorization failures even on preflights.
        if response.status_code >= 400 and not (
                response.status_code == 404 and urlsplit(url).hostname == 'fc.yahoo.com'):
            reject_response(response.status_code, response.headers)
        return response

    session.request = request
    return session


def _open(factory, *args, **kwargs):
    global _session
    # Custom factories used by offline consumers need no SDK session.
    if 'session' in inspect.signature(factory).parameters:
        with _lock:
            if _session is None:
                # The SDK selects its supported backend for this installation.
                from yfinance._http import new_session
                _session = _instrument_session(new_session())
        kwargs['session'] = _session
    return factory(*args, **kwargs)


def fx_symbol(pair: FXPair) -> str:
    return f'{pair.base}{pair.target}=X'


class YahooAdapter:
    """No hidden feature or workspace cache. A factory permits completely offline tests."""

    def __init__(self, factory=None):
        self._factory = factory

    def _ticker(self, symbol):
        # Ticker(ISIN) silently chooses the first search result, which may be
        # a different listing, venue or currency. Search and confirm first.
        if re.fullmatch(r'[A-Z]{2}[A-Z0-9]{9}[0-9]', symbol.upper()):
            raise Unavailable(Failure.UNSUPPORTED)
        if self._factory is not None:
            return self._factory(symbol)
        return _open(_sdk().Ticker, symbol)

    def daily(self, request: DailyRequest) -> DailyBars:
        pair = request.instrument if isinstance(request.instrument, FXPair) else None
        symbol = fx_symbol(pair) if pair else request.instrument
        if issue := quote_issue(symbol):
            raise ValueError(issue)
        ticker = self._ticker(symbol)
        kwargs = {'auto_adjust': request.basis == Basis.ADJUSTED,
                  'actions': request.basis in (Basis.ACTIONS, Basis.DIVIDENDS),
                  'timeout': request.timeout, 'interval': '1d'}
        if request.period:
            kwargs['period'] = request.period
        else:
            kwargs['start'] = request.start
            if request.end:
                kwargs['end'] = request.end
        if request.basis == Basis.ACTIONS:
            kwargs.update(back_adjust=False, repair=False)
        if request.include_session:
            kwargs['keepna'] = True
        frame = ticker.history(**kwargs)
        identity = dict(instrument=request.instrument, basis=request.basis)
        if request.basis == Basis.PREMIUM and frame.empty:
            return DailyBars(frame, '', **identity)
        # Access individual keys only. Enumerating this lazy object triggers
        # unrelated requests for intraday trading periods.
        meta = getattr(ticker, 'history_metadata', {})
        actual = meta.get('symbol')
        if actual and str(actual).upper() != symbol.upper():
            raise Unavailable(Failure.CONFLICT)
        if pair:
            if actual and meta.get('currency') and meta.get('currency') != pair.target:
                raise Unavailable(Failure.CONFLICT)
            return DailyBars(frame, pair.target, **identity)
        currency = meta.get('currency') or ''
        venue = meta.get('exchangeName') or ''
        zone = meta.get('exchangeTimezoneName') or ''
        if not request.include_session:
            return DailyBars(frame, currency, venue, zone, **identity)
        regular = (meta.get('currentTradingPeriod') or {}).get('regular') or {}
        price, stamp = meta.get('regularMarketPrice'), meta.get('regularMarketTime')
        if not stamp:
            try:
                info = ticker.get_info() or {}
            except Exception:
                info = {}  # Completed history is still useful.
            price = info.get('regularMarketPrice', price)
            stamp = info.get('regularMarketTime')
        return DailyBars(frame, currency, venue, zone, regular.get('end'), price, stamp, **identity)

    def search(self, query: str, limit: int = 20) -> list[Instrument]:
        result = _open(_sdk().Search, query, max_results=limit, news_count=0, lists_count=0,
                       include_cb=False, timeout=10)
        return normalize_results(result.quotes)

    def details(self, ticker: str) -> ListingDetails:
        from portfolio_app.market.instruments import valid_isin

        info = self._ticker(ticker).get_info() or {}
        if str(info.get('symbol', ticker)).upper() != ticker.upper():
            raise Unavailable(Failure.IDENTITY)
        return ListingDetails(str(info.get('currency') or ''), valid_isin(info.get('isin')))

    def fundamentals(self, ticker: str) -> Fundamentals:
        instrument = self._ticker(ticker)
        info = instrument.get_info()
        if not info or not info.get('quoteType'):
            raise ValueError('No fundamentals returned')
        if str(info.get('symbol', ticker)).upper() != ticker.upper():
            raise Unavailable(Failure.IDENTITY)
        extra = {}
        note = ''
        if info.get('quoteType') == 'ETF':
            try:
                data = instrument.get_funds_data()
                operations, equity = data.fund_operations, data.equity_holdings
                for frame, row, key in ((operations, 'Annual Report Expense Ratio', 'fee'),
                                        (equity, 'Price/Earnings', 'fund_pe'), (equity, 'Price/Book', 'fund_pb')):
                    if ticker in frame and row in frame.index:
                        extra[key] = frame.at[row, ticker]
            except Exception:
                note = 'Some fund statistics are unavailable.'
        return replace(normalize_info(ticker, info, extra), note=note)

    def expiries(self, ticker: str) -> tuple[str, ...]:
        return tuple(self._ticker(ticker).options)

    def chain(self, ticker: str, expiry: str) -> OptionChain:
        value = self._ticker(ticker).option_chain(expiry)
        underlying = value.underlying or {}
        if str(underlying.get('symbol', ticker)).upper() != ticker.upper():
            raise ValueError('Option chain has the wrong underlying.')
        return OptionChain(value.calls, value.puts, underlying, expiry)


def normalize_results(quotes: list[dict]) -> list[Instrument]:
    from portfolio_app.market.instruments import CATALOG_BY_TICKER, Instrument, valid_isin

    results = {}
    for quote in quotes:
        if not isinstance(quote, dict):
            continue
        ticker = str(quote.get("symbol") or "").strip().upper()
        if quote_issue(ticker):
            continue
        kind = str(quote.get("quoteType") or "").upper()
        # Verified listing metadata takes precedence over provider categories
        # (Yahoo labels EUWAX Gold II as MUTUALFUND). Match exact symbols only.
        if ticker in CATALOG_BY_TICKER:
            results[ticker] = CATALOG_BY_TICKER[ticker]
            continue
        if not ticker or kind not in {"EQUITY", "ETF", "CRYPTOCURRENCY"} or ticker in results:
            continue
        results[ticker] = Instrument(
            ticker=ticker,
            name=str(quote.get("longname") or quote.get("shortname") or ticker).strip(),
            exchange=str(quote.get("exchDisp") or quote.get("exchange") or ""),
            kind=kind,
            isin=valid_isin(quote.get("isin")),
            currency=str(quote.get("currency") or ""),
        )
    return list(results.values())


_STAT_FIELDS = {
    'trailing_pe': 'trailingPE',
    'forward_pe': 'forwardPE',
    'price_book': 'priceToBook',
    'price_sales': 'priceToSalesTrailing12Months',
    'market_cap': 'marketCap',
    'distribution_yield': 'trailingAnnualDividendYield',
    'payout_ratio': 'payoutRatio',
    'revenue_growth': 'revenueGrowth',
    'earnings_growth': 'earningsGrowth',
    'profit_margin': 'profitMargins',
    'return_equity': 'returnOnEquity',
    'fund_assets': 'totalAssets',
}


def normalize_info(ticker: str, info: dict, fund_data=None, *, source: str | None = None) -> Fundamentals:
    from portfolio_app.analytics.fundamentals import DEFINITIONS, Fundamentals, Metric, finite

    kind = {'EQUITY': 'equity', 'ETF': 'etf', 'CRYPTOCURRENCY': 'crypto'}.get(info.get('quoteType'), 'unknown')
    allowed = (set(DEFINITIONS) - {'fee', 'fund_assets', 'fund_pe', 'fund_pb'}) if kind == 'equity' else (
        {'distribution_yield', 'fund_assets'} if kind == 'etf' else set())
    metrics = {}
    currency = str(info.get('currency') or '')
    if source is None:
        source = f'https://finance.yahoo.com/quote/{ticker}/'
    for name in allowed:
        definition = DEFINITIONS[name]
        value = finite(info.get(_STAT_FIELDS[name]))
        # Fund assets can be reported in a different currency from the listing.
        units = str(info.get('fundCurrency') or info.get('financialCurrency') or '') if name == 'fund_assets' else currency
        unit = units if definition.unit == 'currency' else definition.unit
        if definition.unit == 'currency' and (len(units) != 3 or not units.isalpha() or not units.isupper()):
            value = None
        if name in {'distribution_yield', 'market_cap', 'fund_assets'} and value is not None and value < 0:
            value = None
        metrics[name] = Metric(value, unit, source)
    if kind == 'etf':
        fund_data = fund_data or {}
        fee = finite(fund_data.get('fee', info.get('annualReportExpenseRatio')))
        metrics['fee'] = Metric(fee if fee is not None and 0 <= fee <= 1 else None, 'fraction', source,
                                note='Provider annual report expense ratio')
        for name in ('fund_pe', 'fund_pb'):
            metrics[name] = Metric(finite(fund_data.get(name)), 'ratio', source)
    return Fundamentals(ticker, kind, metrics)
