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
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from portfolio_app.market.acquisition import (
    Admission, Capability, Coverage, Failure, Gateway, Request, Result, Route, Source, Unavailable,
)
from portfolio_app.market.contracts import Basis, DailyBars, DailyRequest, FXPair
from portfolio_app.market.currencies import quote_unit
from portfolio_app.market.listing_quality import quote_issue
from portfolio_app.market.yahoo import YahooAdapter

if TYPE_CHECKING:
    from portfolio_app.analytics.fundamentals import Fundamentals
    from portfolio_app.market.contracts import ListingDetails, OptionChain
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


def _zone(bars):
    if bars.zone:
        try:
            return ZoneInfo(bars.zone)
        except ZoneInfoNotFoundError:
            pass  # Unknown exchange zones still allow dated historical closes.
    return bars.frame.index.tz or 'UTC'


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
    # A row's date is not a closing time. The calendar-aware consumer owns
    # completion. A partial response must not be certified complete here.
    return Coverage(last, bars.currency, first, last, False if partial else None)


def _consistent(request, provider, bars, previous):
    """Reject regressing units, coverage and conflicting completed histories.

    The same publisher may issue corrections. When switching providers, a
    change to any established completed observation needs separate review.
    """
    import pandas as pd

    prior = previous.value
    if (bars.currency != prior.currency or prior.venue and prior.venue != bars.venue
            or bars.frame.index[-1].date() < prior.frame.index[-1].date()):
        raise Unavailable(Failure.CONFLICT)
    if provider.id == previous.source.provider:
        return
    if _zone(prior) != _zone(bars) or (not isinstance(request.instrument, FXPair)
                                       and (not bars.venue or not bars.zone or prior.venue != bars.venue)):
        raise Unavailable(Failure.INCOMPLETE)
    before, after = prior.frame.copy(deep=False), bars.frame.copy(deep=False)
    before.index = before.index.tz_localize(None).normalize()
    after.index = after.index.tz_localize(None).normalize()
    cutoff = pd.Timestamp(previous.source.started or previous.source.retrieved).tz_convert(
        _zone(bars)).tz_localize(None).normalize()
    before = before.loc[(before.index < cutoff) & (before.index >= after.index[0])]
    if not request.period and after.index[0] > prior.frame.index[0].tz_localize(None).normalize():
        raise Unavailable(Failure.INCOMPLETE)
    columns = {'Close', 'Adj Close', 'Dividends', 'Stock Splits'} & set(before) & set(after)
    for column in columns:
        known = before[column].dropna()
        if not known.empty and not after[column].reindex(known.index).eq(known).fillna(False).all():
            raise Unavailable(Failure.CONFLICT)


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
            if method in ('daily', 'chain') and getattr(value, 'source', None) is not None:
                raise Unavailable(Failure.CONFLICT)
            return value

        return tuple(Route(source, lambda source=source, fn=fn: load(source, fn))
                     for source in self._priority.get(cap, ())
                     if (fn := getattr(self._adapters.get(source.id), method, None)) is not None)

    def daily_result(self, request: DailyRequest) -> Result[DailyBars]:
        if isinstance(request.instrument, str) and (issue := quote_issue(request.instrument)):
            raise ValueError(issue)
        cap = capability(request)
        # One day boundary must never authorize yesterday's 'today' or a
        # differently anchored split series after a date rollover.
        key = (request, self.gateway.now().date())
        routes = self._routes(cap, 'daily', request)
        ttl = 60 if cap in {Capability.QUOTE, Capability.MONITOR, Capability.FX} else 300
        result = self.gateway.acquire(
            Request(cap, key, request.basis.value, request.pin), routes, ttl=ttl,
            validate=lambda bars: _check_daily(request, bars, self.gateway.now()),
            compare=lambda source, bars, old: _consistent(request, source, bars, old),
            project=lambda previous, bars: _project(request, previous[0], bars) if previous[1] == key[1] else None,
            copy=lambda bars: replace(bars, frame=bars.frame.copy(deep=True)),
            size=lambda bars: _frame_bytes(bars.frame) + 1024,
        )
        if result.value is not None:
            result = replace(result, value=replace(result.value, source=result.source))
        return result

    def daily(self, request: DailyRequest) -> DailyBars:
        return self.daily_result(request).require()

    def search(self, query: str, limit: int = 20) -> list[Instrument]:
        if not query.strip() or len(query) > 160 or not 1 <= limit <= 20:
            return []
        def check(rows):
            if len(rows) > limit or any(not item.ticker for item in rows):
                raise Unavailable(Failure.INVALID)
            return Coverage(complete=None)
        return self.gateway.acquire(Request(Capability.SEARCH, (query, limit)),
            self._routes(Capability.SEARCH, 'search', query, limit), ttl=120,
            validate=check, copy=list, size=lambda rows: len(repr(rows)) * 4 + 128).require()

    def details(self, ticker: str) -> ListingDetails:
        def check(details):
            if not details.currency and not details.isin:
                raise Unavailable(Failure.MISSING)
            return Coverage(currency=details.currency)
        return self.gateway.acquire(Request(Capability.DETAILS, ticker),
            self._routes(Capability.DETAILS, 'details', ticker), ttl=3600, validate=check,
            size=lambda details: len(repr(details)) * 4 + 128).require()

    def fundamentals(self, ticker: str) -> Fundamentals:
        def check(data):
            if data.ticker.upper() != ticker.upper():
                raise Unavailable(Failure.CONFLICT)
            return Coverage(complete=False if data.note else None)
        return self.gateway.acquire(Request(Capability.STATISTICS, ticker),
            self._routes(Capability.STATISTICS, 'fundamentals', ticker), ttl=600,
            validate=check, copy=deepcopy, size=lambda data: len(repr(data)) * 4 + 512).require()

    def expiries(self, ticker: str) -> tuple[str, ...]:
        def check(days):
            if len(days) != len(set(days)) or any(date.fromisoformat(d).isoformat() != d for d in days):
                raise Unavailable(Failure.INVALID)
            return Coverage()
        return self.gateway.acquire(Request(Capability.EXPIRIES, ticker),
            self._routes(Capability.EXPIRIES, 'expiries', ticker), ttl=300,
            validate=check, copy=tuple, size=lambda days: len(days) * 96 + 64).require()

    def chain(self, ticker: str, expiry: str) -> OptionChain:
        def check(chain):
            if (str(chain.underlying.get('symbol', ticker)).upper() != ticker.upper()
                    or chain.expiry != expiry):
                raise Unavailable(Failure.CONFLICT)
            seen = set()
            for table in (chain.calls, chain.puts):
                if table is None:
                    continue
                for symbol in table['contractSymbol']:
                    if not isinstance(symbol, str) or not symbol or symbol in seen:
                        raise Unavailable(Failure.CONFLICT)
                    seen.add(symbol)
            if not seen:
                raise Unavailable(Failure.MISSING)
            return Coverage()
        result = self.gateway.acquire(Request(Capability.CHAIN, (ticker, expiry)),
            self._routes(Capability.CHAIN, 'chain', ticker, expiry), ttl=30, validate=check, copy=deepcopy,
            size=lambda data: _frame_bytes(data.calls) + _frame_bytes(data.puts) + 4 * len(repr(data.underlying)))
        return replace(result.require(), source=result.source)


# These are local safety ceilings. They confer no entitlement to a feed.
def _new_admission():
    admission = Admission()
    for host, count, window in (
            ('openfigi', 25, 60), ('metalcharts', 30, 60), ('metalcharts', 1500, 86400),
            ('ibkr-accounts', 1, 5), ('ibkr-local', 10, 1)):
        admission.limit(host, count, window)
    return admission


_ADMISSION = _new_admission()
_markets = OrderedDict()
_lock = RLock()


def market_for(directory) -> Market:
    """Cache scope is a resolved workspace. Never key by a user, position or account."""
    scope = Path(directory).resolve()
    with _lock:
        if scope not in _markets:
            _markets[scope] = Market(gateway=Gateway(admission=_ADMISSION))
            if len(_markets) > 8:
                _markets.popitem(last=False)
        _markets.move_to_end(scope)
        return _markets[scope]


def market_for_cache(directory) -> Market:
    if directory:
        path = Path(directory)
        if path.parent.name == '.cache':
            return market_for(path.parent.parent)
    return Market(gateway=Gateway(admission=_ADMISSION))


_active: ContextVar[Market | None] = ContextVar('market_reader', default=None)


def current_market(factory=None):
    if factory is not None:
        return Market(adapters={'yahoo': YahooAdapter(factory)})
    return _active.get() or Market(gateway=Gateway(admission=_ADMISSION))


@contextmanager
def market_scope(directory):
    """Provide an explicitly scoped reader to legacy loader callbacks."""
    token = _active.set(market_for(directory))
    try:
        yield
    finally:
        _active.reset(token)
