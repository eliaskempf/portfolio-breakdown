"""The application-facing market reader. One instance per active workspace."""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import replace
from datetime import date
from pathlib import Path
import re
from threading import RLock
from typing import TYPE_CHECKING
from weakref import WeakValueDictionary
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from portfolio_app.market.acquisition import (
    Admission, Attempt, Capability, Coverage, Failure, Gateway, Request, Result, Route, Source, Unavailable,
)
from portfolio_app.market.contracts import Basis, DailyBars, DailyRequest, FXPair, ListingDetails, verify_listing
from portfolio_app.market.currencies import quote_unit
from portfolio_app.market.listing_quality import quote_issue
from portfolio_app.market.sessions import confirmed_through, rolling_start
from portfolio_app.market.yahoo import YahooAdapter

if TYPE_CHECKING:
    from portfolio_app.analytics.fundamentals import Fundamentals
    from portfolio_app.market.contracts import OptionChain
    from portfolio_app.market.instruments import Instrument


YAHOO = Source('yahoo', 'Yahoo Finance')
_BASES = {
    Basis.CLOSE: Capability.DAILY, Basis.ADJUSTED: Capability.ADJUSTED,
    Basis.ACTIONS: Capability.ACTIONS, Basis.PREMIUM: Capability.PREMIUM,
    Basis.DIVIDENDS: Capability.DIVIDENDS, Basis.FX: Capability.FX, Basis.FX_ADJUSTED: Capability.FX_ADJUSTED,
}
# Priority is explicit per capability. A registered adapter alone never enrolls
# it for a different use (e.g. adjusted risk, tax evidence or option history).
_LISTED = {c: (YAHOO,) for c in (
    *_BASES.values(), Capability.QUOTE, Capability.MONITOR, Capability.SEARCH, Capability.DETAILS,
    Capability.STATISTICS, Capability.EXPIRIES, Capability.CHAIN,
)}


def capability(request: DailyRequest) -> Capability:
    if request.include_session:
        return Capability.MONITOR
    if request.period == '5d' and request.basis == Basis.CLOSE:
        return Capability.QUOTE
    return _BASES[request.basis]


def _named_zone(bars):
    if bars.zone:
        try:
            return ZoneInfo(bars.zone)
        except (ValueError, ZoneInfoNotFoundError):
            pass  # Unknown exchange zones still allow dated historical closes.


def _zone(bars):
    return _named_zone(bars) or bars.frame.index.tz or 'UTC'


def _check_daily(request: DailyRequest, bars: DailyBars, now) -> Coverage:
    """Check identity and units before the cache. Features decide session completion."""
    import numpy as np
    import pandas as pd

    if bars.instrument != request.instrument or bars.basis != request.basis:
        raise Unavailable(Failure.CONFLICT)
    frame = bars.frame
    if frame.empty:
        raise Unavailable(Failure.MISSING)
    if (not isinstance(frame.index, pd.DatetimeIndex) or frame.index.hasnans
            or not frame.columns.is_unique or not frame.index.is_monotonic_increasing):
        raise Unavailable(Failure.INVALID)
    if bars.venue and request.venue and bars.venue != request.venue:
        raise Unavailable(Failure.CONFLICT)
    if request.venue and not bars.venue:
        raise Unavailable(Failure.INCOMPLETE)
    currency, _ = quote_unit(bars.currency)
    expected = request.instrument.target if isinstance(request.instrument, FXPair) else request.currency
    if expected and currency != expected:
        raise Unavailable(Failure.CONFLICT)
    if not re.fullmatch('[A-Z]{3}', currency):
        raise Unavailable(Failure.INCOMPLETE)
    fields = {'Close', *request.required}
    if request.basis == Basis.DIVIDENDS:
        fields = {'Dividends'}
    if not fields <= set(frame) or request.include_session and not bars.zone:
        raise Unavailable(Failure.INCOMPLETE)
    local = frame.index.tz_localize(None).normalize()
    if local.has_duplicates:
        raise Unavailable(Failure.CONFLICT)
    first, last = local[0].date().isoformat(), local[-1].date().isoformat()
    today = pd.Timestamp(now).tz_convert(_zone(bars)).date().isoformat()
    if last > today or request.start and first < request.start or request.end and last >= request.end:
        raise Unavailable(Failure.CONFLICT)
    partial = False
    for field in fields:
        if (not pd.api.types.is_numeric_dtype(frame[field]) or pd.api.types.is_bool_dtype(frame[field])
                or pd.api.types.is_complex_dtype(frame[field])):
            raise Unavailable(Failure.INVALID)
        values = frame[field].to_numpy(dtype=float, na_value=np.nan)
        missing = np.isnan(values)
        if missing.all() or np.isinf(values).any():
            raise Unavailable(Failure.INVALID)
        if field in ('Close', 'Adj Close') and np.any(values <= 0):
            raise Unavailable(Failure.INVALID)
        if field in ('Stock Splits', 'Dividends') and (np.any(values < 0) or missing.any()):
            raise Unavailable(Failure.INCOMPLETE)
        partial |= bool(missing.any())
    # A trailing blank day is not an observation. Preserve internal gaps
    # and keep the calendar-aware completion decision with each consumer.
    present = frame['Dividends' if request.basis == Basis.DIVIDENDS else 'Close'].notna()
    if partial:
        observed = local[present.to_numpy()]
        first, last = observed[0].date().isoformat(), observed[-1].date().isoformat()
    zone = getattr(_named_zone(bars), 'key', '') or getattr(frame.index.tz, 'key', '') or getattr(frame.index.tz, 'zone', '') or ''
    return Coverage(last, bars.currency, first, last, False if partial else None,
                    venue=bars.venue, zone=zone)


def _consistent(request, provider, bars, previous_key, previous, requested):
    """Compare only like-for-like history, including overlapping windows.

    Issuers can correct their own history. Retire affected earlier responses
    together so that an old projection cannot undo the correction. A provider
    change must agree on every already known completed observation.
    """
    import pandas as pd

    old, _ = previous_key
    if (request.instrument != old.instrument or request.basis != old.basis
            or request.venue != old.venue or request.currency != old.currency
            or request.end != old.end and request.basis != Basis.FX):
        return False
    cross_window = request.period != old.period or request.include_session != old.include_session
    same = provider.id == previous.source.provider
    if same and cross_window:
        # A provider's own period-specific queries keep their cache and
        # refresh semantics. A switch must preserve completed common days.
        return False
    prior = previous.value
    if (request.start and old.end and request.start >= old.end
            or request.end and old.start and request.end <= old.start):
        return False
    if (bars.currency != prior.currency or prior.venue and prior.venue != bars.venue
            or _named_zone(prior) and prior.zone != bars.zone
            or request.end == old.end and bars.frame.index[-1].date() < prior.frame.index[-1].date()):
        raise Unavailable(Failure.CONFLICT)
    if not same and (_zone(prior) != _zone(bars) or (not isinstance(request.instrument, FXPair)
                     and (not bars.venue or not bars.zone or prior.venue != bars.venue))):
        raise Unavailable(Failure.INCOMPLETE)
    before, after = prior.frame.copy(deep=False), bars.frame.copy(deep=False)
    before.index = before.index.tz_localize(None).normalize()
    after.index = after.index.tz_localize(None).normalize()
    if not same:
        acquired = pd.Timestamp(previous.source.started or previous.source.retrieved)
        through = pd.Timestamp(confirmed_through(prior, acquired))
    if request.start:
        before = before.loc[request.start:]
    if request.end:
        before = before.loc[before.index < request.end]
    rolling = re.fullmatch(r'([1-9][0-9]*)(d|mo|y)', request.period)
    if rolling and not before.empty:
        # The response's first date does not define the requested window.
        # A five-session quote may roll one session for each new bar. Month
        # and year queries roll by calendar date, including leap years.
        count, unit = int(rolling[1]), rolling[2]
        if unit == 'd' and (cross_window or after.index[-1] > before.index[-1]):
            arrived = int((after.index > before.index[-1]).sum())
            before = before.tail(max(0, count - arrived))
        elif unit != 'd':
            months = count if unit == 'mo' else count * 12
            start = rolling_start(months, requested, _zone(bars), after.index[-1].date())
            before = before.loc[pd.Timestamp(start):]
    columns = {'Close', 'Adj Close', 'Dividends', 'Stock Splits'} & set(before) & set(after)
    # A corrected delivery may add a previously absent date or fill a blank.
    # Compare additions inside the old request only. An earlier start or
    # later end outside that range does not change the old observations.
    overlapping = after
    if old.start:
        overlapping = overlapping.loc[old.start:]
    elif cross_window:
        # Widening a five-session quote adds older prices without
        # superseding a still valid quote from the other provider.
        overlapping = overlapping.loc[prior.frame.index[0].tz_localize(None).normalize():]
    if old.end:
        overlapping = overlapping.loc[overlapping.index < old.end]
    changed = False
    for column in columns:
        known = before[column].dropna()
        if not changed and not overlapping[column].dropna().index.isin(known.index).all():
            changed = True
        if known.empty:
            continue
        replacement = after[column].reindex(known.index)
        if replacement.isna().any():
            raise Unavailable(Failure.INCOMPLETE)
        different = ~replacement.eq(known).fillna(False)
        if not same and different.loc[different.index <= through].any():
            raise Unavailable(Failure.CONFLICT)
        changed |= same and bool(different.any())
    return changed


def _project(request: DailyRequest, previous: DailyRequest, bars: DailyBars):
    """Reuse only an entire same-basis interval. Never splice histories.

    Keep the end anchor for actions and adjusted closes. A later split can
    affect every older value. Periods and session snapshots depend on wall time.
    """
    if request.period and replace(request, required=previous.required) == previous:
        return bars  # Identical wire request. Revalidate every required field.
    if (not request.start or not previous.start or previous.start > request.start
            or previous.instrument != request.instrument or previous.basis != request.basis
            or previous.currency != request.currency or previous.venue != request.venue
            or previous.include_session or request.include_session or request.pin != previous.pin):
        return None
    if request.end != previous.end and (request.basis != Basis.FX or not request.end or not previous.end
                                        or previous.end < request.end):
        return None
    local = bars.frame.index.tz_localize(None)
    keep = local >= request.start
    if request.end:
        keep &= local < request.end
    if not keep.any():
        return None
    return replace(bars, frame=bars.frame[keep])


def _frame_bytes(frame):
    return int(frame.memory_usage(index=True, deep=True).sum()) if frame is not None else 0


def _valid_search(query, limit):
    return bool(query.strip()) and len(query) <= 160 and 1 <= limit <= 20


def _profile_guard(ticker):
    def compare(source, value, key, saved):
        if key.upper() == ticker.upper():
            earlier = saved.value if isinstance(saved.value, ListingDetails) else saved.value.listing
            latest = value if isinstance(value, ListingDetails) else value.listing
            # Details and statistics need not expose exactly the same fields.
            # Within one record, losing a known field would erase the guard
            # against a later change of listing.
            verify_listing(earlier, latest, replacing=type(saved.value) is type(value))
        return False
    return compare


class Market:
    """Read typed market data using a reviewed ordered set of compatible providers."""
    def __init__(self, *, gateway=None, adapters: Mapping[str, object] | None = None,
                 priorities: Mapping[Capability, Sequence[Source]] | None = None):
        self.gateway = gateway or Gateway()
        self._adapters = {'yahoo': YahooAdapter()} if adapters is None else dict(adapters)
        self._priority = {cap: tuple(routes) for cap, routes in
                          (_LISTED if priorities is None else priorities).items()}

    def _routes(self, cap, method, *args):
        def load(source, fn):
            value = fn(*args)
            # Adapters return raw observations. They may not smuggle a stored
            # result from a different provider through a pin or renew its age.
            if method in ('daily', 'chain', 'fundamentals') and getattr(value, 'source', None) is not None:
                raise Unavailable(Failure.CONFLICT)
            return value

        return tuple(Route(source, lambda source=source, fn=fn: load(source, fn),
                           reuses_inputs=method in {'details', 'fundamentals', 'expiries', 'chain'})
                     for source in self._priority.get(cap, ())
                     if (fn := getattr(self._adapters.get(source.id), method, None)) is not None)

    def daily_result(self, request: DailyRequest) -> Result[DailyBars]:
        if isinstance(request.instrument, str) and (issue := quote_issue(request.instrument)):
            raise ValueError(issue)
        cap = capability(request)
        # One day boundary must never authorize yesterday's 'today' or a
        # differently anchored split series after a date rollover.
        requested = self.gateway.now()
        key = (replace(request, pin='') if request.pin else request, requested.date())
        routes = self._routes(cap, 'daily', request)
        ttl = 60 if cap in {Capability.QUOTE, Capability.MONITOR, Capability.FX} else 300
        result = self.gateway.acquire(
            Request(cap, key, request.basis.value, request.pin, consistency_group='daily'), routes, ttl=ttl,
            validate=lambda bars: _check_daily(request, bars, self.gateway.now()),
            compare=lambda source, bars, earlier, old: _consistent(key[0], source, bars, earlier, old, requested),
            project=lambda previous, bars: _project(key[0], previous[0], bars) if previous[1] == key[1] else None,
            copy=lambda bars: replace(bars, frame=bars.frame.copy(deep=True)),
            size=lambda bars: _frame_bytes(bars.frame) + 1024,
        )
        if result.value is not None:
            result = replace(result, value=replace(result.value, source=result.source))
        return result

    def daily(self, request: DailyRequest) -> DailyBars:
        return self.daily_result(request).require()

    def search_result(self, query: str, limit: int = 20, *, pin='') -> Result[list[Instrument]]:
        if not _valid_search(query, limit):
            return Result(failures=(Attempt(pin, Failure.INVALID),))
        def check(rows):
            if len(rows) > limit or any(not item.ticker for item in rows):
                raise Unavailable(Failure.INVALID)
            return Coverage(complete=None)
        return self.gateway.acquire(Request(Capability.SEARCH, (query, limit), pin=pin),
            self._routes(Capability.SEARCH, 'search', query, limit), ttl=120,
            validate=check, copy=list, size=lambda rows: len(repr(rows)) * 4 + 128)

    def search(self, query: str, limit: int = 20) -> list[Instrument]:
        if not _valid_search(query, limit):
            return []
        return self.search_result(query, limit).require()

    def details_result(self, ticker: str, *, pin='') -> Result[ListingDetails]:
        def check(details):
            if not details.currency and not details.isin:
                raise Unavailable(Failure.MISSING)
            return Coverage(currency=details.currency)
        return self.gateway.acquire(Request(Capability.DETAILS, ticker, pin=pin, consistency_group='profile'),
            self._routes(Capability.DETAILS, 'details', ticker), ttl=3600, validate=check,
            compare=_profile_guard(ticker), size=lambda details: len(repr(details)) * 4 + 128)

    def details(self, ticker: str) -> ListingDetails:
        return self.details_result(ticker).require()

    def fundamentals_result(self, ticker: str, *, pin='') -> Result[Fundamentals]:
        def check(data):
            if (data.ticker.upper() != ticker.upper()
                    or data.listing and data.listing.kind and data.listing.kind != data.kind):
                raise Unavailable(Failure.CONFLICT)
            return Coverage(currency=data.listing.currency if data.listing else '', complete=False if data.note else None)
        result = self.gateway.acquire(Request(Capability.STATISTICS, ticker, pin=pin, consistency_group='profile'),
            self._routes(Capability.STATISTICS, 'fundamentals', ticker), ttl=600,
            validate=check, compare=_profile_guard(ticker), copy=deepcopy, size=lambda data: len(repr(data)) * 4 + 512)
        if result.value is not None:
            return replace(result, value=replace(result.value, source=result.source))
        return result

    def fundamentals(self, ticker: str) -> Fundamentals:
        return self.fundamentals_result(ticker).require()

    def expiries_result(self, ticker: str, *, pin='') -> Result[tuple[str, ...]]:
        def check(days):
            if len(days) != len(set(days)) or any(date.fromisoformat(d).isoformat() != d for d in days):
                raise Unavailable(Failure.INVALID)
            return Coverage()
        return self.gateway.acquire(Request(Capability.EXPIRIES, ticker, pin=pin),
            self._routes(Capability.EXPIRIES, 'expiries', ticker), ttl=300,
            validate=check, copy=tuple, size=lambda days: len(days) * 96 + 64)

    def expiries(self, ticker: str) -> tuple[str, ...]:
        return self.expiries_result(ticker).require()

    def chain_result(self, ticker: str, expiry: str, *, pin='') -> Result[OptionChain]:
        from portfolio_app.market.option_symbols import verified_chain

        def checked(route):
            def load():
                chain = route.load()
                return verified_chain(chain, ticker, expiry) if chain is not None else None
            return replace(route, load=load)

        routes = self._routes(Capability.CHAIN, 'chain', ticker, expiry)
        result = self.gateway.acquire(Request(Capability.CHAIN, (ticker, expiry), pin=pin),
            [checked(route) for route in routes], ttl=30, validate=lambda chain: Coverage(), copy=deepcopy,
            size=lambda data: _frame_bytes(data.calls) + _frame_bytes(data.puts) + 4 * len(repr(data.underlying)))
        if result.value is not None:
            return replace(result, value=replace(result.value, source=result.source))
        return result

    def chain(self, ticker: str, expiry: str) -> OptionChain:
        return self.chain_result(ticker, expiry).require()


# These are local safety ceilings. They confer no entitlement to a feed.
def _new_admission():
    admission = Admission()
    for host, count, window in (
            ('openfigi', 25, 60), ('gold-api', 6, 1), ('metalcharts', 30, 60), ('metalcharts', 1500, 86400),
            ('agent-data-hub', 2, 1), ('agent-data-hub', 40, 86400),
            ('ibkr-accounts', 1, 5), ('ibkr-local', 10, 1)):
        admission.limit(host, count, window)
    return admission


_ADMISSION = _new_admission()
_active_readers = WeakValueDictionary()
_markets = OrderedDict()
_lock = RLock()


def market_for(directory) -> Market:
    """Cache scope is a resolved workspace. Never key by a user, position or account."""
    scope = Path(directory).resolve()
    with _lock:
        # An active worker can outlive the recent-workspace list. Keep the
        # same gateway while anyone still holds a reference to its reader.
        reader = _markets.pop(scope, None) or _active_readers.get(scope)
        if reader is None:
            reader = Market(gateway=Gateway(admission=_ADMISSION))
            _active_readers[scope] = reader
        _markets[scope] = reader
        if len(_markets) > 8:
            _markets.popitem(last=False)
        return reader


def market_for_cache(directory) -> Market:
    if directory:
        path = Path(directory)
        if path.parent.name == '.cache':
            return market_for(path.parent.parent)
    return Market(gateway=Gateway(admission=_ADMISSION))


_active: ContextVar[Market | None] = ContextVar('market_reader', default=None)


def listed_sources(capability: Capability) -> tuple[Source, ...]:
    """Public labels for matching saved evidence, without creating a reader or starting I/O."""
    reader = _active.get()
    if isinstance(reader, Market):
        return reader._priority.get(capability, ())
    return _LISTED.get(capability, ())


def current_market(factory=None):
    if factory is not None:
        return Market(adapters={'yahoo': YahooAdapter(factory)})
    return _active.get() or Market(gateway=Gateway(admission=_ADMISSION))


@contextmanager
def using_market(market):
    """Keep legacy callbacks on the same reader as their calling service."""
    token = _active.set(market)
    try:
        yield
    finally:
        _active.reset(token)


def market_scope(directory):
    """Provide an explicitly scoped reader to legacy loader callbacks."""
    return using_market(market_for(directory))
