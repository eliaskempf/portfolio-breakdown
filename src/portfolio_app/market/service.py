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
from threading import RLock
from typing import TYPE_CHECKING
from weakref import WeakValueDictionary

from portfolio_app.market.acquisition import (
    Admission, Attempt, Capability, Coverage, Failure, Gateway, Request, Result, Route, Source, Unavailable,
)
from portfolio_app.market.contracts import Basis, DailyBars, DailyRequest, ListingDetails, SearchResults, verify_listing
from portfolio_app.market.daily_validation import check_daily, consistent, project
from portfolio_app.market.listing_quality import quote_issue
from portfolio_app.market.yahoo import YahooAdapter

if TYPE_CHECKING:
    from portfolio_app.analytics.fundamentals import Fundamentals
    from portfolio_app.market.contracts import MinuteCloses, OptionChain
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
    Capability.STATISTICS, Capability.EXPIRIES, Capability.CHAIN, Capability.MINUTE,
)}


def capability(request: DailyRequest) -> Capability:
    if request.include_session:
        return Capability.MONITOR
    if request.period == '5d' and request.basis == Basis.CLOSE:
        return Capability.QUOTE
    return _BASES[request.basis]


def _frame_bytes(frame):
    if frame is None:
        return 0
    # Charge the index once and include object contents without allocating
    # a pandas Series of column totals for every quote.
    columns = sum(series.memory_usage(index=False, deep=True) for _, series in frame.items())
    return int(frame.index.memory_usage(deep=True) + columns)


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
            if method in ('daily', 'chain', 'fundamentals', 'minute_closes') and getattr(value, 'source', None) is not None:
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
            validate=lambda bars: check_daily(request, bars, self.gateway.now()),
            compare=lambda source, bars, earlier, old: consistent(key[0], source, bars, earlier, old, requested),
            project=lambda previous, bars: project(key[0], previous[0], bars) if previous[1] == key[1] else None,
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
            rejected = rows.conflicts if isinstance(rows, SearchResults) else ()
            if ((isinstance(rows, SearchResults) and rows.unscoped_conflict)
                    or len({item.ticker for item in rows}) != len(rows)):
                raise Unavailable(Failure.CONFLICT)
            if (len(rows) + len(rejected) > limit
                    or any(not item.ticker or item.ticker in rejected for item in rows)):
                raise Unavailable(Failure.CONFLICT if rejected else Failure.INVALID)
            return Coverage(complete=False if rejected else None)
        return self.gateway.acquire(Request(Capability.SEARCH, (query, limit), pin=pin),
            self._routes(Capability.SEARCH, 'search', query, limit), ttl=120,
            validate=check, copy=lambda rows: rows.copy() if isinstance(rows, SearchResults) else list(rows),
            size=lambda rows: 4 * (len(repr(rows)) + len(repr(getattr(rows, 'conflicts', ())))) + 256)

    def search(self, query: str, limit: int = 20) -> list[Instrument]:
        if not _valid_search(query, limit):
            return []
        rows = self.search_result(query, limit).require()
        return rows.checked() if isinstance(rows, SearchResults) else rows

    def details_result(self, ticker: str, *, pin='') -> Result[ListingDetails]:
        def check(details):
            # A known product type alone can invalidate a proposed listing.
            if not (details.currency or details.isin or details.kind):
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

    def minute_closes(self, ticker: str, currency: str) -> MinuteCloses:
        """Only for matching a listed option print to its underlying."""
        import pandas as pd

        if issue := quote_issue(ticker):
            raise ValueError(issue)

        def validate(bars):
            if (bars.instrument, bars.currency) != (ticker, currency):
                raise Unavailable(Failure.CONFLICT)
            prices = bars.prices
            index = prices.index
            if (prices.empty or not isinstance(index, pd.DatetimeIndex) or index.tz is None
                    or index.hasnans or not index.is_unique or not index.is_monotonic_increasing
                    or (index.second != 0).any() or (index.microsecond != 0).any() or (index.nanosecond != 0).any()
                    or index[-1] > self.gateway.now() or not pd.api.types.is_numeric_dtype(prices)
                    or pd.api.types.is_bool_dtype(prices) or prices.isna().any()
                    or not prices.between(0, float('inf'), inclusive='neither').all()):
                raise Unavailable(Failure.INVALID)
            return Coverage(currency=currency, first=index[0].date().isoformat(), last=index[-1].date().isoformat())

        cap = Capability.MINUTE
        key = (ticker, currency, '5d', '1m', 'regular', 'no-actions', self.gateway.now().date())
        result = self.gateway.acquire(
            Request(cap, key, 'unadjusted'), self._routes(cap, 'minute_closes', ticker, currency),
            ttl=60, timeout=8, validate=validate, copy=lambda bars: replace(bars, prices=bars.prices.copy()),
            size=lambda bars: int(bars.prices.memory_usage(deep=True)) + 1024,
        )
        return replace(result.require(), source=result.source)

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
            ('nbb-stat', 6, 60), ('nbb-stat', 60, 86400),
            ('datahub-core', 6, 60), ('datahub-core', 60, 86400),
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
