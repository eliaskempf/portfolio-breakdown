"""The yfinance boundary. No portfolio, account or ledger data enters this module."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import replace
from datetime import datetime
import inspect
import math
from numbers import Real
import os
import re
from pathlib import Path
from threading import RLock
from time import monotonic
from typing import TYPE_CHECKING
from urllib.parse import urljoin, urlsplit

from portfolio_app.market.acquisition import (
    Failure, Unavailable, refresh_group, reject_response, remaining_timeout, wire_timeout,
)
from portfolio_app.market.contracts import Basis, DailyBars, DailyRequest, FXPair, ListingDetails, OptionChain
from portfolio_app.market.listing_quality import quote_issue
from portfolio_app.market.transport import read_bounded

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
_HOSTS = {'query1.finance.yahoo.com', 'query2.finance.yahoo.com', 'finance.yahoo.com', 'fc.yahoo.com'}
_MAX_BODY = 16 * 1024**2
_REDIRECTS = {301, 302, 303, 307, 308}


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


def _read_once(send, curl, url, kwargs, timeout):
    """Bound decoded content before either SDK backend can buffer it."""
    deadline = monotonic() + timeout
    content = bytearray()
    aborted = None

    def check_status(response):
        status = response.status_code
        # The cookie bootstrap deliberately visits a non-resource returning 404.
        if status == 404 and urlsplit(url).hostname == 'fc.yahoo.com':
            return
        if status != 200 and status not in _REDIRECTS:
            reject_response(status, response.headers)

    def append(chunk):
        nonlocal aborted
        try:
            remaining_timeout(deadline - monotonic())
            if len(content) + len(chunk) > _MAX_BODY:
                raise Unavailable(Failure.INVALID)
        except Unavailable as exc:
            # Returning the libcurl abort signal preserves status and headers
            # on its error response. Raising from CFFI would discard them.
            from curl_cffi.curl import CURL_WRITEFUNC_ERROR
            aborted = exc
            return CURL_WRITEFUNC_ERROR
        content.extend(chunk)
        return len(chunk)

    def read_response(response, **options):
        nonlocal content
        # requests consumes even a disabled redirect's body while preparing
        # Response.next. A response hook runs before that implicit read.
        try:
            check_status(response)
            response.raw.decode_content = True
            content = read_bounded(response.raw, limit=_MAX_BODY, deadline=deadline, clock=monotonic)
            response._content = content
            response._content_consumed = True
        except Exception:
            response.close()
            raise

    options = dict(content_callback=append) if curl else dict(stream=True, hooks={'response': read_response})
    try:
        response = send('GET', url, timeout=timeout, allow_redirects=False, **options, **kwargs)
    except Exception as exc:
        response = getattr(exc, 'response', None)
        if response is not None and getattr(response, 'status_code', 0) >= 400:
            check_status(response)
        if aborted:
            raise aborted from None
        raise
    check_status(response)
    if aborted:
        raise aborted
    if curl:
        response.content = bytes(content)
    remaining_timeout(deadline - monotonic())
    length = response.headers.get('Content-Length')
    if length is not None:
        # Content-Length refers to the encoded bytes on the wire.
        size = len(content)
        if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
            size = response.download_size if curl else response.raw.tell()
        if not length.isdecimal() or int(length) != size:
            raise Unavailable(Failure.INVALID)
    if urlsplit(url).path == '/v1/test/getcrumb' and b'Too Many Requests' in content:
        # yfinance otherwise saves this notice as a crumb and proceeds.
        reject_response(429, response.headers)
    return response


def _instrument_session(session):
    """Meter every GET including cookie, timezone and redirected requests."""
    send = session.request
    curl = 'content_callback' in inspect.signature(send).parameters
    if not curl:
        # An explicit auth handler disables implicit .netrc credentials, while
        # retaining requests' environment proxy and CA bundle support.
        session.auth = lambda prepared: prepared

    def request(method, url, **kwargs):
        timeout = min(float(kwargs.pop('timeout', None) or 10), 15)
        follow = kwargs.pop('allow_redirects', True)
        for _ in range(5):
            target = urlsplit(url)
            # The SDK can attempt to submit a consent form automatically.
            if (method.upper() != 'GET' or target.scheme != 'https' or target.hostname not in _HOSTS
                    or target.username is not None or target.password is not None
                    or target.port not in (443, None) or target.fragment):
                reject_response(403)
            if not math.isfinite(timeout) or timeout <= 0:
                raise Unavailable(Failure.BUDGET)
            timeout = wire_timeout(timeout)
            if curl and timeout < .001:
                # libcurl truncates to milliseconds and zero means no timeout.
                raise Unavailable(Failure.BUDGET)
            started = monotonic()
            try:
                response = _read_once(send, curl, url, kwargs, timeout)
            except Exception as exc:
                # curl_cffi and requests expose different network exceptions.
                if isinstance(exc, (TimeoutError, ConnectionError)) or type(exc).__name__ in {
                        'ConnectionError', 'Timeout', 'ConnectTimeout', 'ReadTimeout', 'ReadTimeoutError', 'DNSError'}:
                    raise Unavailable(Failure.TEMPORARY) from None
                raise
            if response.status_code not in _REDIRECTS:
                return response
            if not follow or not (location := response.headers.get('Location')):
                raise Unavailable(Failure.INVALID)
            url = urljoin(url, location)
            kwargs = {}  # Never forward a crumb, query parameters or headers.
            timeout -= monotonic() - started
        raise Unavailable(Failure.BUDGET)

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
                from yfinance.data import YfData
                session = _instrument_session(new_session())
                # Search runs inside its constructor. Install the managed session
                # first and bypass the singleton's undated raw-response LRU for
                # both search and past intervals. The gateway owns freshness.
                data = YfData(session=session)
                data.cache_get = data.get
                _session = session
        kwargs['session'] = _session
    return factory(*args, **kwargs)


def fx_symbol(pair: FXPair) -> str:
    return f'{pair.base}{pair.target}=X'


def _positive_number(value):
    return isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value) and value > 0


class YahooAdapter:
    """A factory permits completely offline tests. Each workspace owns its adapter."""

    def __init__(self, factory=None):
        self._factory = factory
        self._option_lock = RLock()
        self._option_tickers = OrderedDict()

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
        kwargs = {'auto_adjust': request.basis in (Basis.ADJUSTED, Basis.FX_ADJUSTED),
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
            if meta.get('currency') and meta.get('currency') != pair.target:
                raise Unavailable(Failure.CONFLICT)
            if not actual and not meta.get('currency'):
                raise Unavailable(Failure.INCOMPLETE)
            return DailyBars(frame, pair.target, **identity)
        currency = meta.get('currency') or ''
        venue = meta.get('exchangeName') or ''
        zone = meta.get('exchangeTimezoneName') or ''
        if not request.include_session:
            return DailyBars(frame, currency, venue, zone, **identity)
        regular = (meta.get('currentTradingPeriod') or {}).get('regular') or {}
        price, stamp = meta.get('regularMarketPrice'), meta.get('regularMarketTime')
        if not stamp:
            price, stamp = None, None
            try:
                info = ticker.get_info() or {}
                if (str(info.get('symbol', '')).upper() == symbol.upper() and info.get('currency') == currency
                        and not (venue and info.get('exchange') and info['exchange'] != venue)):
                    price, stamp = info.get('regularMarketPrice'), info.get('regularMarketTime')
            except Exception:
                pass  # Completed history is still useful.
        if not (_positive_number(price) and
                (_positive_number(stamp) or isinstance(stamp, datetime) and stamp.tzinfo is not None)):
            price, stamp = None, None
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

    def _options(self, ticker, expiry=None):
        # yfinance stores its date-to-epoch map on the Ticker and consults
        # the root URL again for each new instance. Keep the mutable Ticker
        # private, use it serially and never reuse a chain's prices.
        with self._option_lock:
            group = refresh_group()
            cached = self._option_tickers.pop(ticker, None)
            if cached and monotonic() < cached[0] and (group is None or group is cached[1]):
                until, group, reader = cached
            else:
                reader = self._ticker(ticker)
                until = monotonic() + 300
            result = tuple(reader.options) if expiry is None else reader.option_chain(expiry)
            underlying = (getattr(reader, '_underlying', None) if expiry is None else result.underlying) or {}
            if str(underlying.get('symbol', ticker)).upper() != ticker.upper():
                raise ValueError('Option chain has the wrong underlying.')
            self._option_tickers[ticker] = until, group, reader
            if len(self._option_tickers) > 16:
                self._option_tickers.popitem(last=False)
            return result

    def expiries(self, ticker: str) -> tuple[str, ...]:
        return self._options(ticker)

    def chain(self, ticker: str, expiry: str) -> OptionChain:
        value = self._options(ticker, expiry)
        return OptionChain(value.calls, value.puts, value.underlying or {}, expiry)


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
