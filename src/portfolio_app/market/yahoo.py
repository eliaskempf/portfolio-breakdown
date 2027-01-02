"""The yfinance boundary. No portfolio, account or ledger data enters this module."""
from __future__ import annotations

import atexit
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from functools import partial
import inspect
import math
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock, RLock
from time import monotonic
from typing import TYPE_CHECKING
from urllib.parse import urljoin, urlsplit
from weakref import WeakValueDictionary

from portfolio_app.market._yahoo_fields import (
    _details, _has_statistics, _listing_fields, check_catalog, normalize_info,
    normalize_results as normalize_results, search_evidence,
)
from portfolio_app.market._yahoo_response import _Chart, _ListingData, _match_terms, _positive_number, _underlying
from portfolio_app.market.acquisition import (
    Failure, Unavailable, refresh_group, reject_response, remaining_timeout, response_headers, wire_timeout,
)
from portfolio_app.market.contracts import Basis, DailyBars, DailyRequest, FXPair, ListingDetails, MinuteCloses, OptionChain
from portfolio_app.market.currencies import quote_unit
from portfolio_app.market.listing_quality import quote_issue
from portfolio_app.market.provider_json import decode_json
from portfolio_app.market.transport import check_tunnel_refusal, read_bounded, redirect_location

if TYPE_CHECKING:
    from portfolio_app.analytics.fundamentals import Fundamentals
    from portfolio_app.market.instruments import Instrument


def provider_cache() -> Path:
    # Each SDK instance owns anonymous cookies and SQLite handles. Register
    # cleanup before importing the SDK so its database exit handlers run first.
    cache = TemporaryDirectory(prefix='portfolio-yahoo-', delete=False, ignore_cleanup_errors=True)
    owner = os.getpid()

    def cleanup():
        if os.getpid() == owner:
            cache.cleanup()

    atexit.register(cleanup)
    return Path(cache.name)


_lock = RLock()
_configured = None
_session = None
_HOSTS = {'query1.finance.yahoo.com', 'query2.finance.yahoo.com', 'finance.yahoo.com', 'fc.yahoo.com'}
_MAX_BODY = 16 * 1024**2
_REDIRECTS = {301, 302, 303, 307, 308}
_INFO_TTL = 60
_INFO_LIMIT = 64


def _utc_now():
    return datetime.now(timezone.utc)


def _recent(until, received, ttl):
    return monotonic() < until and 0 <= (_utc_now() - received).total_seconds() < ttl


def _sdk():
    global _configured, _session
    with _lock:
        location = provider_cache() if _configured != os.getpid() else None
        import yfinance as yf
        if location is not None:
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
            reject_response(status, response_headers(response))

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
        reject_response(429, response_headers(response))
    if hasattr(response, 'content'):
        # Both backends otherwise accept duplicate keys before the SDK (or
        # even get_raw_json) can check the symbol or any quoted amount.
        response.json = partial(decode_json, response.content)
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
                check_tunnel_refusal(exc)
                if isinstance(exc, (TimeoutError, ConnectionError)) or type(exc).__name__ in {
                        'ConnectionError', 'Timeout', 'ConnectTimeout', 'ReadTimeout', 'ReadTimeoutError', 'DNSError'}:
                    raise Unavailable(Failure.TEMPORARY) from None
                raise
            if response.status_code not in _REDIRECTS:
                return response
            location = redirect_location(response.status_code, response_headers(response))
            if not follow:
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
    # Yahoo publishes USD/EUR as EUR=X, even when queried with the longer alias.
    # Keep the ordered pair in requests and caches. Match the response symbol exactly.
    if pair == FXPair('USD', 'EUR'):
        return 'EUR=X'
    return f'{pair.base}{pair.target}=X'


@contextmanager
def _listing_lock(owner, pending, key):
    # Each active or waiting caller holds its lock. An idle key disappears.
    with owner:
        lock = pending.setdefault(key, Lock())
    if not lock.acquire(timeout=remaining_timeout(24.)):
        raise Unavailable(Failure.BUDGET)
    try:
        remaining_timeout(24.)
        yield
    finally:
        lock.release()


class YahooAdapter:
    """A factory permits completely offline tests. Each workspace owns its adapter."""

    def __init__(self, factory=None):
        self._factory = factory
        self._info_lock = RLock()
        self._info_pending = WeakValueDictionary()
        self._info_cache = OrderedDict()
        self._option_lock = RLock()
        self._option_pending = WeakValueDictionary()
        self._option_roots = OrderedDict()

    def _ticker(self, symbol):
        # Ticker(ISIN) silently chooses the first search result, which may be
        # a different listing, venue or currency. Search and confirm first.
        if re.fullmatch(r'[A-Z]{2}[A-Z0-9]{9}[0-9]', symbol.strip().upper()):
            raise Unavailable(Failure.UNSUPPORTED)
        ticker = self._factory(symbol) if self._factory is not None else _open(_sdk().Ticker, symbol)
        # Quote is constructed eagerly, while history and fund readers are
        # created on demand. Leave the SDK singleton and its session intact.
        terms = {}
        for owner in (ticker, getattr(ticker, '_quote', None)):
            data = getattr(owner, '_data', None)
            if isinstance(data, _ListingData):
                if data.symbol != symbol.upper():
                    raise Unavailable(Failure.IDENTITY)
            elif data is not None:
                owner._data = _ListingData(data, symbol.upper(), terms)
        return ticker

    def minute_closes(self, symbol: str, currency: str) -> MinuteCloses:
        ticker = self._ticker(symbol)
        data = getattr(ticker, '_data', None)
        if isinstance(data, _ListingData):
            data.chart = _Chart(interval='1m')
        frame = ticker.history(period='5d', interval='1m', auto_adjust=False, actions=False,
                               prepost=False, timeout=8)
        if frame.empty or 'Close' not in frame or not frame.columns.is_unique:
            raise Unavailable(Failure.INCOMPLETE)
        if self._factory is None and isinstance(data, _ListingData) and not data.chart.observed:
            raise Unavailable(Failure.INCOMPLETE)
        meta = ticker.history_metadata
        if (meta.get('symbol') != symbol or meta.get('currency') != currency
                or meta.get('dataGranularity') != '1m' or frame.index.tz is None
                or meta.get('exchangeTimezoneName') not in (None, str(frame.index.tz))):
            raise Unavailable(Failure.CONFLICT)
        return MinuteCloses(frame.Close.dropna().sort_index(), symbol, currency)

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
        data = getattr(ticker, '_data', None)
        chart = _Chart()
        if isinstance(data, _ListingData):
            data.chart = chart
        frame = ticker.history(**kwargs)
        if self._factory is None and isinstance(data, _ListingData) and not frame.empty and not chart.observed:
            raise Unavailable(Failure.INCOMPLETE)
        frame = chart.checked(request, frame)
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
            return DailyBars(frame, pair.target, zone=meta.get('exchangeTimezoneName') or '', **identity)
        check_catalog(symbol, meta, chart=True)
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
                check_catalog(symbol, info)
                if (str(info.get('symbol', '')).upper() == symbol.upper()
                        and currency and quote_unit(info.get('currency', '')) == quote_unit(currency)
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
        return search_evidence(result.quotes)

    def _info(self, ticker):
        """Share only listing and accounting fields. Live session quotes bypass this cache."""
        key, group = ticker.upper(), refresh_group()
        with _listing_lock(self._info_lock, self._info_pending, key):
            with self._info_lock:
                cached = self._info_cache.pop(key, None)
                if (cached and (group is None or group is cached[1])
                        and _recent(cached[0], datetime.fromisoformat(cached[3]), _INFO_TTL)):
                    self._info_cache[key] = cached
                    return cached[2], None, cached[3]

            instrument = self._ticker(ticker)
            raw = instrument.get_info() or {}
            retrieved = _utc_now().isoformat()
            if not isinstance(raw, dict):
                raise Unavailable(Failure.INVALID)
            if 'symbol' in raw and (not isinstance(raw['symbol'], str) or raw['symbol'].upper() != key):
                raise Unavailable(Failure.IDENTITY)
            check_catalog(key, raw)
            fields = _listing_fields(raw)
            # An SDK may catch an error from a constituent request. Check for
            # a pending denial or expired deadline before publishing anything.
            remaining_timeout(24.)
            if ('symbol' in raw and re.fullmatch(r'[A-Z0-9^=._-]{1,64}', key)
                    and (fields.get('currency') or fields.get('isin')) and _has_statistics(fields)):
                with self._info_lock:
                    self._info_cache[key] = monotonic() + _INFO_TTL, group, fields, retrieved
                    if len(self._info_cache) > _INFO_LIMIT:
                        self._info_cache.popitem(last=False)
            return fields, instrument, retrieved

    def details(self, ticker: str) -> ListingDetails:
        info, _, retrieved = self._info(ticker)
        return _details(info, retrieved)

    def fundamentals(self, ticker: str) -> Fundamentals:
        info, instrument, retrieved = self._info(ticker)
        if not info.get('quoteType'):
            raise ValueError('No fundamentals returned')
        extra = {}
        note = ''
        if info.get('quoteType') == 'ETF':
            try:
                if instrument is None:
                    instrument = self._ticker(ticker)
                    if isinstance(data := getattr(instrument, '_data', None), _ListingData):
                        _match_terms(data.terms, info)
                data = instrument.get_funds_data()
                operations, equity = data.fund_operations, data.equity_holdings
                for frame, row, key in ((operations, 'Annual Report Expense Ratio', 'fee'),
                                        (equity, 'Price/Earnings', 'fund_pe'), (equity, 'Price/Book', 'fund_pb')):
                    if ticker in frame and row in frame.index:
                        extra[key] = frame.at[row, ticker]
            except Exception:
                note = 'Some fund statistics are unavailable.'
        return replace(normalize_info(ticker, info, extra), note=note, listing=_details(info, retrieved))

    def _options(self, ticker, expiry=None):
        # yfinance 1.8 consults the root URL on every new Ticker unless
        # the expiry map is present. Never retain its quote or mutable reader.
        key, group = ticker.upper(), refresh_group()
        with _listing_lock(self._option_lock, self._option_pending, key):
            with self._option_lock:
                cached = self._option_roots.pop(key, None)
            reader, until, received = self._ticker(ticker), monotonic() + 300, _utc_now()
            data = getattr(reader, '_data', None)
            managed = isinstance(data, _ListingData) and isinstance(getattr(reader, '_expirations', None), dict)
            if managed:
                data.expiries = {}
                if cached and (group is None or group is cached[1]) and _recent(cached[0], cached[4], 300):
                    until, group, dates, terms, received = cached
                    data.expiries.update(dates)
                    data.terms.update(terms)
                    reader._expirations = dates.copy()
            result = tuple(reader.options) if expiry is None else reader.option_chain(expiry)
            raw = getattr(reader, '_underlying', None) if expiry is None else result.underlying
            underlying = _underlying(raw or {}, ticker)
            remaining_timeout(24.)
            if (managed and 0 < len(data.expiries) <= 1024 and len(key) <= 64
                    and data.expiries == reader._expirations):
                with self._option_lock:
                    self._option_roots[key] = until, group, data.expiries.copy(), data.terms.copy(), received
                    if len(self._option_roots) > 16:
                        self._option_roots.popitem(last=False)
            return result if expiry is None else OptionChain(result.calls, result.puts, underlying, expiry)

    def expiries(self, ticker: str) -> tuple[str, ...]:
        return self._options(ticker)

    def chain(self, ticker: str, expiry: str) -> OptionChain:
        return self._options(ticker, expiry)
