"""The yfinance boundary. No portfolio, account or ledger data enters this module."""
from __future__ import annotations

import atexit
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from functools import partial
import inspect
import math
from numbers import Real
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock, RLock
from time import monotonic
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urljoin, urlsplit
from weakref import WeakValueDictionary
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from portfolio_app.market.acquisition import (
    Failure, Unavailable, refresh_group, reject_response, remaining_timeout, wire_timeout,
)
from portfolio_app.market.contracts import Basis, DailyBars, DailyRequest, FXPair, ListingDetails, OptionChain
from portfolio_app.market.currencies import SUBUNITS, quote_unit
from portfolio_app.market.listing_quality import quote_issue
from portfolio_app.market.provider_json import decode_json
from portfolio_app.market.transport import read_bounded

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
    try:
        return isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value) and value > 0
    except OverflowError:
        return False


def _match_terms(terms, row):
    # Compare only listing fields. Financial statements, fund assets and
    # underlying securities can be reported in other currencies.
    for key in ('currency', 'quoteType', 'exchange'):
        value = row.get(key)
        if not isinstance(value, str) or not value:
            continue
        if len(value) > 64:
            raise Unavailable(Failure.INVALID)
        if key == 'exchange' and not re.fullmatch('[A-Z0-9]{3}', value):
            continue  # Compare only short Yahoo venue codes.
        if key == 'currency':
            value = quote_unit(value)
        if terms.setdefault(key, value) != value:
            raise Unavailable(Failure.CONFLICT)


def _check_listing(payload, symbol, url='', terms=None, expiries=None):
    """Inspect only the SDK's single-listing envelopes, before lossy parsing."""
    if payload is None:
        return None
    for key in ('quoteSummary', 'quoteResponse', 'chart', 'optionChain'):
        rows = (payload.get(key) or {}).get('result')
        if not rows:
            continue
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise Unavailable(Failure.IDENTITY)
        row = rows[0]
        if key == 'chart':
            # The timezone preflight uses this before history_metadata exists.
            sources = [row.get('meta')]
        elif key == 'optionChain':
            sources = [row.get('quote')]
        else:
            # Quote._fetch_info replaces the first row's symbol with the
            # requested string, even when Yahoo returned another listing.
            sources = [row, row.get('quoteType'), row.get('price'), row.get('summaryDetail')]
        symbols = [item['symbol'] for item in sources if isinstance(item, dict) and 'symbol' in item]
        if key == 'optionChain' and 'underlyingSymbol' in row:
            symbols.append(row['underlyingSymbol'])
        if not symbols and key != 'chart':
            raise Unavailable(Failure.INCOMPLETE)
        if any(not isinstance(value, str) or value.upper() != symbol for value in symbols):
            raise Unavailable(Failure.IDENTITY)
        if terms is not None:
            for item in sources:
                if isinstance(item, dict):
                    _match_terms(terms, item)
        if key == 'optionChain':
            if expiries is not None:
                _check_dates(expiries, row.get('expirationDates'))
            if row.get('options'):
                dates = parse_qs(urlsplit(url).query).get('date')
                if dates:
                    _check_expiry(row['options'][0], dates[0])
    return payload


def _check_dates(expiries, epochs):
    """Prevent the SDK from silently overwriting two identifiers on the same UTC day."""
    if not isinstance(epochs, list):
        raise Unavailable(Failure.INVALID)
    for epoch in epochs:
        if type(epoch) is not int:
            raise Unavailable(Failure.INVALID)
        try:
            key = datetime.fromtimestamp(epoch, timezone.utc).date().isoformat()
        except (OverflowError, OSError, ValueError):
            raise Unavailable(Failure.INVALID) from None
        if expiries.setdefault(key, epoch) != epoch:
            raise Unavailable(Failure.CONFLICT)


def _check_expiry(chain, requested):
    # The SDK drops these fields while building the option tables.
    if 'expirationDate' in chain and str(chain['expirationDate']) != requested:
        raise Unavailable(Failure.CONFLICT)
    for right in ('calls', 'puts'):
        if any('expiration' in leg and str(leg['expiration']) != requested
               for leg in chain.get(right) or ()):
            raise Unavailable(Failure.CONFLICT)


def _valid_prices(column, count):
    return (isinstance(column, list) and len(column) == count
            and all(value is None or _positive_number(value) for value in column))


def _event_amounts(events, zone, currency, *, dividends):
    """Preserve ex-dates before the SDK aligns events to available quote rows."""
    expected = {}
    seen = set()
    if not events:
        return expected
    try:
        local = ZoneInfo(zone)
        for event in events.values():
            if type(event.get('date')) is not int:
                raise Unavailable(Failure.INVALID)
            day = datetime.fromtimestamp(event['date'], local).date().isoformat()
            if dividends:
                # The SDK drops the payout currency even with repair disabled.
                unit = event.get('currency')
                if unit not in (None, '') and (not isinstance(unit, str) or quote_unit(unit) != quote_unit(currency)):
                    raise Unavailable(Failure.CONFLICT)
                if not _positive_number(event.get('amount')):
                    raise Unavailable(Failure.INVALID)
                identity = (event['date'], event['amount'], event.get('dividendType'), event.get('id'))
                if identity in seen:
                    raise Unavailable(Failure.CONFLICT)
                seen.add(identity)
                # Several cash distributions can legitimately share one ex-date.
                expected[day] = expected.get(day, 0.) + event['amount']
            else:
                if not _positive_number(event.get('numerator')) or not _positive_number(event.get('denominator')):
                    raise Unavailable(Failure.INVALID)
                if day in expected:
                    raise Unavailable(Failure.CONFLICT)
                ratio = event['numerator'] / event['denominator']
                if not _positive_number(ratio):
                    raise Unavailable(Failure.INVALID)
                if event.get('splitRatio'):
                    left, right = map(float, event['splitRatio'].split(':'))
                    if not (left > 0 and right > 0 and math.isclose(ratio, left / right, rel_tol=1e-12)):
                        raise Unavailable(Failure.CONFLICT)
                expected[day] = ratio
    except Unavailable:
        raise
    except (ArithmeticError, AttributeError, OSError, TypeError, ValueError, ZoneInfoNotFoundError):
        raise Unavailable(Failure.INVALID) from None
    return expected


def _check_action(request, column, expected):
    amounts = {day: amount for day, amount in expected.items()
               if request.start <= day and (not request.end or day < request.end)}
    # Events in a price gap can move to an earlier trading day or disappear
    # when the SDK clips its action table to the available quotes.
    for stamp, value in column[column != 0].items():
        amount = amounts.pop(stamp.date().isoformat(), None)
        if amount is None or not _positive_number(value) or not math.isclose(value, amount, rel_tol=1e-12):
            raise Unavailable(Failure.CONFLICT)
    if amounts:
        raise Unavailable(Failure.INCOMPLETE)


@dataclass(repr=False)
class _Chart:
    """Keep track of inputs that the SDK drops, coerces or fills from another series."""
    excluded: dict[str, Failure] = field(default_factory=dict)
    observed: bool = False
    expected: dict[str, dict[str, float]] = field(default_factory=dict)

    def inspect(self, row):
        stamps = row.get('timestamp')
        if not stamps:
            return row
        if not (row.get('meta') or {}).get('symbol'):
            raise Unavailable(Failure.INCOMPLETE)
        if (not isinstance(stamps, list) or any(type(t) is not int for t in stamps)
                or not isinstance(row.get('indicators'), dict)):
            raise Unavailable(Failure.INVALID)
        if len(set(stamps)) != len(stamps):
            raise Unavailable(Failure.CONFLICT)
        indicators = row['indicators']
        quotes = indicators.get('quote')
        if (not isinstance(quotes, list) or len(quotes) != 1 or not isinstance(quotes[0], dict)
                or not _valid_prices(quotes[0].get('close'), len(stamps))):
            raise Unavailable(Failure.INVALID)
        # parse_quotes defaults Adj Close to Close, including for auto_adjust.
        adjusted = indicators.get('adjclose')
        if (not isinstance(adjusted, list) or len(adjusted) != 1 or not isinstance(adjusted[0], dict)
                or not _valid_prices(adjusted[0].get('adjclose'), len(stamps))):
            self.excluded['Adj Close'] = Failure.INCOMPLETE
        events = row.get('events') or {}
        meta = row['meta']
        for field, column in (('dividends', 'Dividends'), ('splits', 'Stock Splits')):
            try:
                self.expected[column] = _event_amounts(events.get(field), meta.get('exchangeTimezoneName'),
                                                       meta.get('currency'), dividends=field == 'dividends')
            except Unavailable as exc:
                self.excluded[column] = exc.reason
        self.observed = True
        # A bad optional field can break SDK parsing even with actions=False.
        # Remove it from the SDK input and also discard the filled output.
        if 'Adj Close' in self.excluded:
            row = dict(row, indicators={key: v for key, v in indicators.items() if key != 'adjclose'})
        if 'Dividends' in self.excluded or 'Stock Splits' in self.excluded:
            events = dict(events)
            if 'Dividends' in self.excluded:
                events.pop('dividends', None)
            if 'Stock Splits' in self.excluded:
                events.pop('splits', None)
            row = dict(row, events=events)
        return row

    def checked(self, request, frame):
        required = set(request.required)
        if request.basis in (Basis.ADJUSTED, Basis.FX_ADJUSTED):
            required.add('Adj Close')
        if request.basis == Basis.DIVIDENDS:
            required.add('Dividends')
        for name, expected in self.expected.items():
            if name in frame and name not in self.excluded:
                try:
                    _check_action(request, frame[name], expected)
                except Unavailable as exc:
                    self.excluded[name] = exc.reason
        for name, reason in self.excluded.items():
            if name in required:
                raise Unavailable(reason)
        # A later projection may demand more evidence than this caller did.
        return frame.drop(columns=list(self.excluded), errors='ignore') if self.excluded else frame


@dataclass(repr=False)
class _ListingResponse:
    """Validate single-listing envelopes after one decode of the response."""
    response: object
    symbol: str
    requested_url: str
    chart: _Chart | None = None
    terms: dict | None = None
    expiries: dict | None = None

    def __getattr__(self, name):
        return getattr(self.response, name)

    def json(self, *args, **kwargs):
        payload = _check_listing(self.response.json(*args, **kwargs), self.symbol, self.requested_url,
                                 self.terms, self.expiries)
        if self.chart is not None:
            envelope = (payload or {}).get('chart') or {}
            if rows := envelope.get('result'):
                return dict(payload, chart=dict(envelope, result=[self.chart.inspect(rows[0])]))
        return payload


@dataclass(repr=False)
class _ListingData:
    """Ticker-local view of the shared YfData used by yfinance 1.8."""
    data: object
    symbol: str
    terms: dict
    chart: _Chart | None = None
    expiries: dict | None = None

    def get_raw_json(self, *args, **kwargs):
        return _check_listing(self.data.get_raw_json(*args, **kwargs), self.symbol, terms=self.terms)

    def _read(self, load, url, kwargs):
        # The timezone preflight also uses /chart and has no events parameter.
        params = kwargs.get('params') or {}
        chart = self.chart if params.get('interval') == '1d' and 'events' in params else None
        return _ListingResponse(load(url=url, **kwargs), self.symbol, url, chart,
                                self.terms if self.expiries is not None else None, self.expiries)

    def get(self, url, **kwargs):
        return self._read(self.data.get, url, kwargs)

    def cache_get(self, url, **kwargs):
        return self._read(self.data.cache_get, url, kwargs)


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


def _underlying(row, ticker):
    if not isinstance(row, dict):
        raise Unavailable(Failure.INVALID)
    if str(row.get('symbol', ticker)).upper() != ticker.upper():
        raise ValueError('Option chain has the wrong underlying.')
    fields = {}
    if 'symbol' in row:
        fields['symbol'] = row['symbol']
    if 'currency' in row:
        unit = row['currency']
        if not isinstance(unit, str) or not re.fullmatch('[a-zA-Z]{3}', unit):
            return fields  # Never infer the premium unit for a malformed spot.
        fields['currency'] = unit
    for name in ('regularMarketPrice', 'regularMarketTime'):
        if _positive_number(row.get(name)):
            fields[name] = row[name]
    return fields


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


def normalize_results(quotes: list[dict]) -> list[Instrument]:
    from portfolio_app.market.instruments import CATALOG_BY_TICKER, Instrument, valid_isin

    results, identities, ambiguous = {}, {}, set()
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
        if not ticker or kind not in {"EQUITY", "ETF", "CRYPTOCURRENCY"} or ticker in ambiguous:
            continue
        # A symbol cannot identify two different securities in one search.
        # Compare actual venue codes independently of display names. An
        # intermediate sparse row must not erase a field seen earlier.
        isin = valid_isin(quote.get('isin'))
        currency = str(quote.get('currency') or '')
        identity = identities.setdefault(ticker, {})
        checks = {'isin': isin, 'kind': kind, 'venue': quote.get('exchange'),
                  'unit': quote_unit(currency) if currency else None}
        if any(value and value != identity.setdefault(key, value) for key, value in checks.items()):
            ambiguous.add(ticker)
            results.pop(ticker, None)
            continue
        if ticker in results:
            continue
        results[ticker] = Instrument(
            ticker=ticker,
            name=str(quote.get("longname") or quote.get("shortname") or ticker).strip(),
            exchange=str(quote.get("exchDisp") or quote.get("exchange") or ""),
            kind=kind,
            isin=isin, currency=currency,
        )
    if ambiguous and not results:
        raise Unavailable(Failure.CONFLICT)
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


def _details(info, retrieved):
    kind = {'EQUITY': 'equity', 'ETF': 'etf', 'CRYPTOCURRENCY': 'crypto'}.get(info.get('quoteType'), '')
    return ListingDetails(info.get('currency', ''), info.get('isin', ''), kind, retrieved)


def _listing_fields(raw: dict) -> dict[str, str | float]:
    """Keep scalar evidence only, without retaining quotes or the SDK response."""
    from portfolio_app.market.instruments import valid_isin

    fields = {}
    currency = raw.get('currency')
    if isinstance(currency, str) and (re.fullmatch('[A-Z]{3}', currency) or currency in SUBUNITS):
        fields['currency'] = currency
    if isinstance(raw.get('isin'), str) and (isin := valid_isin(raw['isin'])):
        fields['isin'] = isin
    kind = raw.get('quoteType')
    if not isinstance(kind, str) or not kind:
        return fields
    fields['quoteType'] = kind if kind in ('EQUITY', 'ETF', 'CRYPTOCURRENCY') else 'UNKNOWN'
    if kind not in ('EQUITY', 'ETF'):
        return fields
    fund_currency = raw.get('fundCurrency') or raw.get('financialCurrency')
    if kind == 'ETF' and isinstance(fund_currency, str) and re.fullmatch('[A-Z]{3}', fund_currency):
        fields['fundCurrency'] = fund_currency
    for metric, field in _STAT_FIELDS.items():
        if kind == 'ETF' and metric not in {'distribution_yield', 'fund_assets'}:
            continue
        if metric == 'fund_assets' and 'fundCurrency' not in fields:
            continue
        if metric == 'market_cap' and ('currency' not in fields or not currency.isupper()):
            continue
        if (value := _metric_value(metric, raw.get(field))) is not None:
            fields[field] = value
    if kind == 'ETF' and (fee := _metric_value('fee', raw.get('annualReportExpenseRatio'))) is not None:
        fields['annualReportExpenseRatio'] = fee
    return fields


def _metric_value(name: str, raw) -> float | None:
    from portfolio_app.analytics.fundamentals import finite

    try:
        value = finite(raw)
    except OverflowError:
        return None
    if value is None or (name in {'distribution_yield', 'market_cap', 'fund_assets'} and value < 0):
        return None
    if name == 'fee' and not 0 <= value <= 1:
        return None
    return value


def _has_statistics(fields: dict) -> bool:
    # Fund ratios come from a separate endpoint. No equity statistics apply
    # to crypto. A listing-only equity reply must not suppress a later lookup.
    kind = fields.get('quoteType')
    return kind in ('ETF', 'CRYPTOCURRENCY') or (
        kind == 'EQUITY' and any(field in fields for field in _STAT_FIELDS.values()))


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
        value = _metric_value(name, info.get(_STAT_FIELDS[name]))
        # Fund assets can be reported in a different currency from the listing.
        units = str(info.get('fundCurrency') or info.get('financialCurrency') or '') if name == 'fund_assets' else currency
        unit = units if definition.unit == 'currency' else definition.unit
        if definition.unit == 'currency' and (len(units) != 3 or not units.isalpha() or not units.isupper()):
            value = None
        metrics[name] = Metric(value, unit, source, delivery='profile')
    if kind == 'etf':
        fund_data = fund_data or {}
        fee = _metric_value('fee', fund_data.get('fee', info.get('annualReportExpenseRatio')))
        metrics['fee'] = Metric(fee, 'fraction', source, note='Provider annual report expense ratio',
                                delivery='provider' if 'fee' in fund_data else 'profile')
        for name in ('fund_pe', 'fund_pb'):
            metrics[name] = Metric(finite(fund_data.get(name)), 'ratio', source)
    return Fundamentals(ticker, kind, metrics)
