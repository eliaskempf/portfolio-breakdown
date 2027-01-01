"""Common acquisition contract. Only validated observations enter the shared cache.

This layer never writes a portfolio, polls a feature or schedules a worker. The
requesting worker owns a miss. Other workers can join it without submitting a
second job to a saturated pool. Broker data must use the private boundary.
"""
from __future__ import annotations

from collections import Counter, OrderedDict, deque
from collections.abc import Callable, Hashable, Sequence
from concurrent.futures import Future
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from enum import StrEnum
import math
import random
import re
from threading import Condition, RLock, get_ident
import time
from typing import Generic, TypeVar
from urllib.error import HTTPError, URLError
from weakref import WeakSet

T = TypeVar('T')


class Capability(StrEnum):
    QUOTE = 'quote'
    DAILY = 'daily'
    FX = 'market-fx'
    FX_ADJUSTED = 'adjusted-market-fx'
    ADJUSTED = 'adjusted'
    ACTIONS = 'actions'
    MONITOR = 'session'
    DIVIDENDS = 'distributions'
    PREMIUM = 'option-premium'
    EXPIRIES = 'expiries'
    CHAIN = 'chain'
    MINUTE = 'minute-close'
    STATISTICS = 'fundamentals'
    SEARCH = 'listing-search'
    DETAILS = 'listing-details'
    IDENTIFIERS = 'identifiers'
    METAL = 'spot-metal'
    FIXING = 'ecb-reference'
    BENCHMARK = 'overnight-benchmark'
    CURVE = 'treasury-curve'
    REGISTER = 'firds'
    FUND = 'fund-directory'
    HOLDINGS = 'fund-holdings'
    PRODUCT = 'futures-product'
    SETTLEMENT = 'futures-statistics'
    DELAYED = 'delayed-futures'
    MARGIN = 'indicative-margin'
    ACCOUNT = 'private-margin'


class Failure(StrEnum):
    MISSING = 'no observations'
    NOT_PUBLISHED = 'awaiting publication'
    NO_HISTORY = 'no history for requested date'
    UNSUPPORTED = 'unsupported request'
    INCOMPLETE = 'incomplete observations'
    INVALID = 'invalid response'
    CONFLICT = 'inconsistent observations'
    IDENTITY = 'Provider returned a different listing'
    DENIED = 'access denied'
    LIMITED = 'rate limited'
    TEMPORARY = 'temporarily unavailable'
    BUSY = 'request limit reached'
    BUDGET = 'request budget exhausted'


class Unavailable(ValueError):
    """Only safe, bounded failure categories may cross the provider boundary."""
    def __init__(self, reason: Failure, retry_after: float = 0):
        self.reason = reason
        self.retry_after = retry_after
        super().__init__(str(reason))


class _Dependency(Unavailable):
    """The failed route has already charged its own publisher's cooldown."""


class LocalLimit(Unavailable):
    """Local admission or a stored quota stopped a send. No provider failure."""


@dataclass(frozen=True)
class Request:
    capability: Capability
    key: Hashable = field(repr=False)
    basis: str = ''
    # Explicit pins are part of the evidence. They exclude every other route.
    pin: str = ''
    # Compare identity across related capabilities without reusing their values.
    consistency_group: str = ''


@dataclass(frozen=True)
class Source:
    id: str
    origin: str   # Original publisher. Two deliveries need not be independent.
    host: str = ''  # Shared quota or authorization realm, never a URL or key.

    @property
    def scope(self):
        return self.host or self.id


@dataclass(frozen=True)
class Route(Generic[T]):
    source: Source
    load: Callable[[], T] = field(repr=False)
    # Only idempotent public operations are eligible for a transient retry.
    retry: bool = True
    # Hard minimum interval per public request, including forced refreshes.
    minimum_interval: float = 0.
    # A running load may itself have used an adapter-specific cache. A caller
    # asking to refresh those inputs must join only another forced refresh.
    reuses_inputs: bool = False


@dataclass(frozen=True)
class Coverage:
    observed: str = ''
    currency: str = ''
    first: str = ''
    last: str = ''
    complete: bool | None = None
    published: str = ''
    venue: str = ''
    zone: str = ''
    # The latest date whose session can be complete at acquisition. This
    # says nothing about whether all expected observations were delivered.
    confirmed_through: str = ''


@dataclass(frozen=True)
class Attempt:
    provider: str
    reason: Failure
    suppressed: bool = False


@dataclass(frozen=True)
class Provenance:
    provider: str
    origin: str
    basis: str
    retrieved: str
    coverage: Coverage = Coverage()
    fallback: Failure | None = None
    started: str = ''

    @property
    def request_time(self) -> datetime:
        """Earlier saved observations record only the receipt time."""
        return datetime.fromisoformat(self.started or self.retrieved)

    def as_of(self, now: datetime) -> datetime:
        """A response can cross a session boundary while it is in flight."""
        return min(now, self.request_time)


def preserves_order(previous: Provenance | None, incoming: Provenance | None) -> bool:
    """A later completion cannot put an earlier request ahead of a saved observation."""
    return previous is None or incoming is not None and incoming.request_time >= previous.request_time


def read_source(record) -> Provenance | None:
    """Older records lack lineage. Never infer a provider from today's policy."""
    if record is None:
        return None
    if not isinstance(record, dict):
        raise ValueError('Invalid source metadata.')
    values = dict(record)
    coverage = Coverage(**values.pop('coverage', {}))
    if values.get('fallback') is not None:
        values['fallback'] = Failure(values['fallback'])
    source = Provenance(**values, coverage=coverage)
    if (not source.provider or not source.origin or
            not all(isinstance(s, str) and len(s) <= 256 for s in (
                source.provider, source.origin, source.retrieved, source.basis, coverage.observed,
                coverage.currency, coverage.first, coverage.last, coverage.published,
                coverage.venue, coverage.zone, coverage.confirmed_through))
            or coverage.confirmed_through and
            date.fromisoformat(coverage.confirmed_through).isoformat() != coverage.confirmed_through
            or coverage.complete is not None and type(coverage.complete) is not bool
            or datetime.fromisoformat(source.retrieved).tzinfo is None
            or not isinstance(source.started, str)
            or source.started and datetime.fromisoformat(source.started).tzinfo is None):
        raise ValueError('Invalid source metadata.')
    return source


@dataclass(frozen=True, slots=True)
class _Receipt:
    """Local only. Projections and refresh batches retain the original two clocks."""
    at: float
    received: datetime

    def age(self, tick, wall):
        # A monotonic timer may pause during suspend. A wall clock may
        # move backward. Neither can make an old observation young again.
        elapsed = tick - self.at
        dated = (wall - self.received).total_seconds()
        return max(elapsed, dated) if elapsed >= 0 and dated >= 0 else math.inf


@dataclass(frozen=True)
class Result(Generic[T]):
    value: T | None = field(default=None, repr=False)
    source: Provenance | None = None
    failures: tuple[Attempt, ...] = ()
    cached: bool = False
    stale: bool = False
    # Break ties on coarse clocks in this gateway. Never add process
    # ordering to the delivered financial observation or saved provenance.
    sequence: int = field(default=0, compare=False, repr=False)
    receipt: _Receipt | None = field(default=None, compare=False, repr=False)

    @property
    def order(self):
        source = self.source
        if source is None:
            raise ValueError('Missing acquisition time.')
        return source.request_time, self.sequence

    def require(self) -> T:
        if self.value is None or self.stale:
            raise _Dependency(self.failures[-1].reason if self.failures else Failure.MISSING)
        return self.value

    def reused(self) -> Result[T]:
        """A waiter receives the same evidence, without spending the owner's attempts."""
        return replace(self, cached=True,
                       failures=tuple(replace(failure, suppressed=True) for failure in self.failures))


def retry_after(value, now):
    if not value:
        return 0
    try:
        if str(value).strip().isdecimal():
            delay = int(value)
        else:
            stamp = parsedate_to_datetime(value)
            # RFC 9110 §5.6.7 also permits asctime dates. Only that legacy
            # form omits an explicit GMT zone in a valid HTTP timestamp.
            if stamp.tzinfo is None and re.fullmatch(
                    r'(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) [A-Z][a-z]{2} [ 0-9][0-9] [0-9]{2}:[0-9]{2}:[0-9]{2} [0-9]{4}',
                    value.strip()):
                stamp = stamp.replace(tzinfo=timezone.utc)
            delay = (stamp - now).total_seconds()
        return max(0, float(delay))
    except (ValueError, TypeError, OverflowError, IndexError):
        return 0


def response_headers(response):
    """Prefer the original fields before an SDK merges duplicate values."""
    raw = getattr(response, 'raw', None)
    return getattr(raw, 'headers', None) or getattr(response, 'headers', None) or {}


def header_items(headers):
    return headers.multi_items() if hasattr(headers, 'multi_items') else headers.items()


def status_failure(status: int, headers, now):
    reason = Failure.INVALID
    if status in {401, 403, 407, 451}:
        reason = Failure.DENIED
    elif status == 429:
        reason = Failure.LIMITED
    elif status in {408, 425, 500, 502, 503, 504}:
        reason = Failure.TEMPORARY
    elif status in {404, 410}:
        reason = Failure.MISSING
    # Do not let a shorter duplicate cancel a provider's wait instruction.
    # Some wrappers already joined delta-seconds. HTTP dates contain commas.
    delay = 0.
    for key, value in header_items(headers or {}):
        if key.lower() == 'retry-after':
            # A proxy can join seconds and dates in either order. The
            # date parser accepts the portion after the weekday comma.
            for hint in str(value).split(','):
                delay = max(delay, retry_after(hint.strip(), now))
    return Unavailable(reason, delay)


def classify(exc, now):
    if isinstance(exc, _Dependency):
        return Unavailable(Failure.MISSING)
    if isinstance(exc, Unavailable):
        return exc
    if isinstance(exc, HTTPError):
        return status_failure(exc.code, exc.headers, now)
    response = getattr(exc, 'response', None)
    if response is not None and type(getattr(response, 'status_code', None)) is int:
        return status_failure(response.status_code, response_headers(response), now)
    if isinstance(exc, (TimeoutError, ConnectionError, URLError)):
        return Unavailable(Failure.TEMPORARY)
    return Unavailable(Failure.INVALID)


@dataclass
class Budget:
    """Shared across retries, redirects, nested SDK calls and fallback routes."""
    until: float
    clock: Callable[[], float]
    remaining: int
    parent: Budget | None = None

    def for_route(self, remaining_routes, attempts):
        """Share time across eligible deliveries and reserve one send for each backup.

        A retry, redirect or child lookup spends this route's share. Its unused
        allowance is available to later routes without extending the deadline.
        """
        slots = min(remaining_routes, attempts, self.remaining)
        if slots < 2:
            return self
        now = self.clock()
        return Budget(now + (self.until - now) / slots, self.clock, self.remaining - slots + 1, self)

    def timeout(self, requested: float):
        if stop := _rejection.get():
            raise stop
        left = self.until - self.clock()
        if self.remaining <= 0 or left <= 0:
            raise Unavailable(Failure.BUDGET)
        if charge := _wire_charge.get():
            charge()
        current = self
        while current:
            current.remaining -= 1
            current = current.parent
        return min(requested, left)


_rejection: ContextVar[Unavailable | None] = ContextVar('market_rejection', default=None)
_wire_charge: ContextVar[Callable | None] = ContextVar('market_wire_charge', default=None)
_budget: ContextVar[Budget | None] = ContextVar('market_budget', default=None)


class _Refresh:
    def __init__(self):
        # A forced pass must not extend cache lifetimes or retain evicted
        # responses. Waiters and owners can belong to independent passes.
        self.deliveries: WeakSet[_Entry] = WeakSet()


_refresh: ContextVar[_Refresh | None] = ContextVar('market_refresh', default=None)


def refresh_group() -> _Refresh | None:
    """Identity of a single forced refresh pass, including nested lookups."""
    return _refresh.get()


def refresh_requested() -> bool:
    return refresh_group() is not None


def wire_timeout(seconds: float) -> float:
    current = _budget.get()
    return current.timeout(seconds) if current else seconds


def remaining_timeout(seconds: float) -> float:
    """Time left for the current I/O operation without starting a new request."""
    if stop := _rejection.get():
        raise stop
    current = _budget.get()
    if current:
        seconds = min(seconds, current.until - current.clock())
    if seconds <= 0:
        raise Unavailable(Failure.BUDGET)
    return seconds


def reject_response(status, headers=None):
    """Stop an SDK that would otherwise retry a denied or throttled response."""
    failure = status_failure(status, headers, datetime.now(timezone.utc))
    current = _budget.get()
    if current and (failure.reason in {Failure.DENIED, Failure.LIMITED} or failure.retry_after):
        _rejection.set(failure)
    raise failure


@contextmanager
def fresh_request(force=True):
    """Invalidate ordinary freshness only. Access and failure stops still apply."""
    token = _refresh.set(refresh_group() or (_Refresh() if force else None))
    try:
        yield
    finally:
        _refresh.reset(token)


@dataclass(frozen=True)
class _Stop:
    reason: Failure
    until: float
    count: int


class Admission:
    """Host pressure is shared even across workspaces. No instrument data here."""
    def __init__(self, *, capacity=4, per_host=2):
        self.capacity, self.per_host = capacity, per_host
        self._active = Counter()
        self._stops = {}
        self._failures = Counter()
        self._probes = {}
        self._limits = {}
        self._timestamps = {}
        self._lock = RLock()
        self._available = Condition(self._lock)

    def limit(self, host, requests, seconds):
        with self._lock:
            if requests <= 0 or seconds <= 0:
                raise ValueError('Provider rate limits must be positive.')
            self._limits.setdefault(host, {})[seconds] = requests

    def blocked(self, scope, now):
        with self._lock:
            stop = self._stops.get(scope)
            if stop and (stop.until > now or scope in self._probes):
                return stop.reason

    def _probe_stop(self, scope):
        """Under the admission lock, identify the exact stop being tested."""
        probe = self._probes.get(scope)
        if probe and probe[0] == get_ident():
            return probe[1]

    def charge(self, scope, now, reservation=None):
        with self._lock:
            if reason := self.blocked(scope, now):
                stop = self._stops[scope]
                if stop.until > now or self._probe_stop(scope) is not stop:
                    raise LocalLimit(reason)
            self._charge(scope, now, move=reservation)

    def _charge(self, scope, now, *, move=None):
        # A slow setup (e.g. TLS) must not advance the start of the rolling
        # quota window. Replace this operation's admission with its send time.
        for window, count in self._limits.get(scope, {}).items():
            stamps = self._timestamps.setdefault((scope, window), deque())
            while stamps and now - stamps[0][0] >= window:
                stamps.popleft()
            if len(stamps) >= count and (move is None or move not in stamps):
                raise LocalLimit(Failure.LIMITED, window - (now - stamps[0][0]))
        new = now, object()
        for window in self._limits.get(scope, ()):
            stamps = self._timestamps[scope, window]
            if move is not None and move in stamps:
                stamps.remove(move)
            stamps.append(new)
        return new

    def enter(self, scope, now, wait=0., clock=None):
        with self._available:
            # Synchronous callers outside the coordinator can overlap with all
            # four workers. Wait for a slot for at most the remaining budget.
            def ready():
                return (self._active.total() < self.capacity and self._active[scope] < self.per_host
                        or self.blocked(scope, now))

            if not self._available.wait_for(ready, timeout=wait):
                raise Unavailable(Failure.BUSY)
            if clock:
                now = clock()
            if reason := self.blocked(scope, now):
                raise Unavailable(reason)
            reservation = self._charge(scope, now)
            if stop := self._stops.get(scope):
                self._probes[scope] = get_ident(), stop
            self._active[scope] += 1
            return reservation

    def cancel(self, scope, reservation):
        """Release an unused admission without reporting a recovery or failure."""
        with self._available:
            for window in self._limits.get(scope, ()):
                stamps = self._timestamps.get((scope, window), ())
                if reservation in stamps:
                    stamps.remove(reservation)
            if self._probe_stop(scope):
                self._probes.pop(scope)
            self._active[scope] -= 1
            self._available.notify_all()

    def leave(self, scope, now, failure):
        with self._lock:
            self._active[scope] -= 1
            self._available.notify_all()
            original = self._probe_stop(scope)
            if original:
                self._probes.pop(scope)
            stop = self._stops.get(scope)
            probe = original is not None and original is stop
            # Other work admitted before a hard failure cannot reopen the host.
            if not failure:
                if probe and stop and stop.until <= now:
                    self._stops.pop(scope)
                self._failures[scope] = 0
                return
            if isinstance(failure, LocalLimit):
                return
            reason = failure.reason
            if reason == Failure.DENIED:
                self._stops[scope] = _Stop(reason, math.inf, 1)
            elif reason == Failure.LIMITED or failure.retry_after or reason == Failure.TEMPORARY:
                self._failures[scope] += 1
                if reason == Failure.TEMPORARY and not failure.retry_after and not probe and self._failures[scope] < 3:
                    return
                count = (stop.count if stop else 0) + 1
                delay = max(failure.retry_after, _backoff(count))
                if not stop or stop.until < now + delay:
                    self._stops[scope] = _Stop(reason, now + delay, count)
            elif probe and stop and stop.until <= now:
                self._stops.pop(scope)


def _backoff(count):
    return (60, 300, 900, 3600)[min(count - 1, 3)]


@dataclass(eq=False)
class _Entry:
    result: Result
    size: int
    failed: bool = False


@dataclass
class _Flight:
    owner: int
    future: Future
    live_only: bool
    superseded: set[Source] = field(default_factory=set)


def _fallback(failures, source):
    """Keep retries in the attempt history without relabeling the publisher."""
    return next((attempt.reason for attempt in failures if attempt.provider != source.id), None)


def _utc():
    return datetime.now(timezone.utc)


class Gateway:
    """Bounded, workspace-local observations with process-wide provider limits."""
    def __init__(self, *, admission=None, clock=time.monotonic, now=_utc, pause=time.sleep,
                 entries=128, max_bytes=32 * 1024**2):
        self.admission = admission or Admission()
        self.clock, self.now, self.pause = clock, now, pause
        self.entries, self.max_bytes = entries, max_bytes
        self._cache = OrderedDict()
        self._size = 0
        self._stops = OrderedDict()
        self._next_request = {}
        self._flights = {}
        self._loading = set()
        self._sequence = 0
        self._lock = RLock()
        self._publication = RLock()
        self._projections = OrderedDict()
        self._projection_size = 0
        self._counts = Counter()

    def counts(self):
        with self._lock:
            return dict(self._counts)

    def earlier_edition(self, request: Request, source: Source, ttl: float, *,
                        earlier: Hashable, covers: Callable[[T], bool]) -> Result[T] | None:
        """Cache-only access to an immutable archive for a closed period.

        A miss must never start acquisition under the earlier edition.
        Preserve the original receipt and recheck after evaluating coverage.
        """
        if request.capability != Capability.FIXING or request.pin or refresh_requested():
            return None
        prior = replace(request, key=earlier), source
        current = request, source

        def warm(key):
            entry = self._cache.get(key)
            if (entry and not entry.failed and key not in self._stops
                    and entry.result.receipt.age(self.clock(), self.now()) < ttl):
                return entry

        with self._lock:
            if (old := warm(prior)) is None:
                return None
            new = warm(current)
        if new and covers(new.result.value) or not covers(old.result.value):
            return None
        with self._lock:
            if warm(prior) is not old or warm(current) is not new:
                return None
            self._cache.move_to_end(prior)
            self._record(request.capability, source.id, 'hit')
            return old.result.reused()

    def _record(self, capability, provider, event):
        with self._lock:
            self._counts[capability, provider, event] += 1

    def _remember(self, key, result, size):
        with self._lock:
            if previous := self._cache.pop(key, None):
                self._size -= previous.size
            if not self.entries or size > self.max_bytes:
                return
            self._size += size
            self._cache[key] = _Entry(result, size)
            while len(self._cache) > self.entries or self._size > self.max_bytes:
                self._size -= self._cache.popitem(last=False)[1].size

    def _retire(self, keys):
        """Under the publication and cache locks, discard replaced evidence."""
        for key in keys:
            if old := self._cache.pop(key, None):
                self._size -= old.size

    def _newer(self, key, started):
        entry = self._cache.get(key)
        if not entry:
            return False
        source = entry.result.source
        return started < datetime.fromisoformat(source.started or source.retrieved)

    def _supersede(self, identity, key):
        """A newer decision wins even with a coarse clock or no cache.

        Flights are in registration order. Mark only older overlapping
        producers. No permanent per-symbol generation table is needed.
        """
        request, source = key
        for other, flight in self._flights.items():
            if other == identity:
                break
            if other[0] == request and source in other[1]:
                flight.superseded.add(source)

    def _block(self, key, error, started, identity):
        with self._lock:
            if key[1] in self._flights[identity].superseded or self._newer(key, started):
                return  # Do not mark a more recent successful request as failed.
            self._supersede(identity, key)
            if entry := self._cache.get(key):
                entry.failed = True
            previous = self._stops.pop(key, None)
            count = previous.count + 1 if previous else 1
            delay = max(error.retry_after, _backoff(count))
            if isinstance(error, LocalLimit) or error.reason in {
                    Failure.DENIED, Failure.LIMITED, Failure.BUSY, Failure.BUDGET}:
                # Admission owns the provider stop. Mark a failed refresh so
                # another caller cannot present the previous value as fresh.
                delay = 0.
            self._stops[key] = _Stop(error.reason, self.clock() + delay, count)
            while len(self._stops) > 1024:
                self._stops.popitem(last=False)

    def _unconfirmed(self, key, identity, entry, reason):
        """A suppressed refresh cannot confirm an exact or projected hit.

        Preserve the original cooldown, other ranges and any concurrent
        correction. Only the attempted range requires revalidation.
        """
        with self._lock:
            if self._cache.get(key) is entry and key not in self._stops:
                self._block(key, LocalLimit(reason), self.now(), identity)

    def acquire(self, request: Request, routes: Sequence[Route[T]], *,
                validate: Callable[[T], Coverage], ttl: float, stale: float = 0,
                refresh=False, timeout=24., max_attempts=3, wire_limit=12,
                size: Callable[[T], int] | None = None, copy: Callable[[T], T] | None = None,
                project: Callable[[Hashable, T], T | None] | None = None,
                compare: Callable[[Source, T, Hashable, Result[T]], bool] | None = None,
                publish: Callable[[Result[T]], None] | None = None) -> Result[T]:
        """Resolve in declared order. A projection must supply the entire request.

        Use a stable key including the complete semantic contract. No caching
        without an explicit size bound. Mutable values require a copy function.
        A comparator rejects conflicts before publication and can retire a
        superseded delivery by returning True. The comparator must reject
        incompatible evidence with Unavailable before allowing replacement.
        A publication callback may check and retain additional public facts
        under the same lock. It must do no I/O or mutate the delivered value.
        """
        if request.capability == Capability.ACCOUNT:
            raise ValueError('Private broker observations cannot enter the public cache.')
        routes = tuple(r for r in routes if not request.pin or r.source.id == request.pin)
        if not routes:
            return Result(failures=(Attempt('', Failure.UNSUPPORTED),))
        scopes = tuple(r.source for r in routes)
        if len(set(s.id for s in scopes)) != len(scopes):
            raise ValueError('Duplicate provider route.')
        # A pin filters eligible sources. A given provider's evidence, failures
        # and quotas are the same whether selected automatically or explicitly.
        if request.pin:
            request = replace(request, pin='')
        timeout = min(60., max(.1, timeout))
        refresh = refresh or refresh_requested()
        identity = request, scopes, ttl, stale, refresh
        with self._lock:
            running = self._flights.get(identity)
            other = (*identity[:-1], not refresh)
            # An ordinary request that has started its primary may still
            # resolve from an older cached alternative or a nested reader.
            if not running and (alternate := self._flights.get(other)):
                if not refresh or alternate.live_only and other in self._loading:
                    running = alternate
            if not running:
                if len(self._flights) >= 256:
                    return Result(failures=(Attempt('', Failure.BUSY, True),))
                future = Future()
                live_only = len(routes) == 1 and not routes[0].reuses_inputs
                self._flights[identity] = _Flight(get_ident(), future, live_only)
            else:
                owner, future = running.owner, running.future
                self._record(request.capability, '', 'coalesced')
                if owner == get_ident():
                    raise RuntimeError('Recursive market acquisition.')
        if running:
            if parent := _budget.get():
                timeout = max(0., min(timeout, parent.until - parent.clock()))
            try:
                result = future.result(timeout)
            except TimeoutError:
                return Result(failures=(Attempt('', Failure.BUDGET, True),))
            if result.value is not None:
                # The reader can resume after suspend or a clock reset.
                # Preserve the owner's stale allowance only when the owner
                # actually returned a stale result. Live-only reads can
                # share this send within the waiting reader's timeout.
                lifetime = ttl + (stale if result.stale else 0)
                age = result.receipt.age(self.clock(), self.now())
                if age >= (lifetime or timeout):
                    reason = Failure.CONFLICT if math.isinf(age) else Failure.BUDGET
                    expired = Attempt(result.source.provider, reason, True)
                    return Result(failures=(*result.reused().failures, expired))
        else:
            parent = _budget.get()
            if parent:
                timeout = min(timeout, parent.until - parent.clock())
                wire_limit = min(wire_limit, parent.remaining)
            budget = Budget(self.clock() + timeout, self.clock, min(32, wire_limit), parent)
            token = _budget.set(budget)
            try:
                with fresh_request(refresh):
                    result = self._resolve(request, routes, validate, ttl, stale, refresh,
                                           min(max_attempts, 3), budget, size, project, identity, copy, compare, publish)
                future.set_result(result)
            except BaseException as exc:
                future.set_exception(exc)
                raise
            finally:
                _budget.reset(token)
                with self._lock:
                    self._flights.pop(identity, None)
                    self._loading.discard(identity)
        group = refresh_group()
        if group and result.value is not None and not result.cached and not result.stale:
            with self._lock:
                for source in scopes:
                    entry = self._cache.get((request, source))
                    if entry and entry.result is result:
                        group.deliveries.add(entry)
                        break
        if copy and result.value is not None:
            result = replace(result, value=copy(result.value))
        # A forced group must register the original delivery above. Only
        # change accounting on the copy returned to the joining reader.
        return result.reused() if running else result

    def _check_prior(self, request, source, value, compare, order=None):
        """Check compatible ranges, including evidence past its reuse TTL."""
        with self._lock:
            evidence = [(query, route, entry.result) for (query, route), entry in self._cache.items()
                        if (query.capability == request.capability or
                            request.consistency_group and request.consistency_group == query.consistency_group)
                        and query.basis == request.basis
                        and query.pin == request.pin]
        retire = []
        for query, route, saved in evidence:
            if compare(source, value, query.key, saved):
                if order is not None and route == source and order < saved.order:
                    raise Unavailable(Failure.CONFLICT)
                retire.append((query, route))
        return retire

    def publish_projection(self, request, source, answer, *, compare, publish):
        """Commit a selected public rate after each caller checks its own evidence.

        Share the underlying download independently of this decision. Only
        public facts can retire a history or enter the comparison ledger.
        No saved workspace records or consumer failures enter the gateway.
        """
        if (request.capability != Capability.BENCHMARK or answer.value is None or answer.stale
                or not answer.source or answer.source.provider != source.id
                or answer.source.origin != source.origin or answer.source.basis != request.basis):
            raise ValueError('Expected a verified public rate.')
        with self._publication:
            retire = self._check_prior(request, source, answer.value, compare, answer.order)
            with self._lock:
                publish(answer)
                self._retire(retire)

    def check_projection(self, request: Request, reconcile: Callable[[T | None], tuple[T, int]]):
        """Atomically check and retain public facts that span response shapes.

        Reconcile must leave the previous record untouched on failure. Never
        answer a request from these facts. Keep their budget separate so one
        large archive download cannot erase its own comparison evidence.
        """
        if request.capability not in {Capability.FIXING, Capability.BENCHMARK, Capability.CURVE}:
            raise ValueError('Expected public reference rates.')
        key = replace(request, pin='')
        limit = 16 * 1024**2
        with self._publication:
            previous, old_size = self._projections.get(key, (None, 0))
            value, size = reconcile(previous)
            if not 0 < size <= limit:
                raise Unavailable(Failure.BUDGET)
            self._projections[key] = value, size
            self._projections.move_to_end(key)
            self._projection_size += size - old_size
            while len(self._projections) > 64 or self._projection_size > limit:
                self._projection_size -= self._projections.popitem(last=False)[1][1]

    def _cached(self, request, source, ttl, stale, project, validate, compare):
        now, wall = self.clock(), self.now()
        key = request, source
        with self._lock:
            entry = self._cache.get(key)
            retained = None
            if entry and (age := entry.result.receipt.age(now, wall)) < ttl + stale:
                self._cache.move_to_end(key)
                retained = replace(entry.result, cached=True, stale=entry.failed or age >= ttl)
                if not retained.stale:
                    return retained
            if not project:
                return retained
            candidates = [(r, item) for (r, s), item in reversed(self._cache.items())
                          if s == source and r.capability == request.capability and r.basis == request.basis
                          and r.pin == request.pin and item.result.receipt.age(now, wall) < ttl
                          and not item.failed and (r, s) not in self._stops]
        for other, item in candidates:
            result = item.result
            try:
                projected = project(other.key, result.value)
                if projected is not None:
                    coverage = validate(projected)
                    if compare and self._check_prior(request, source, projected, compare):
                        continue
                    # Projection and comparison can be slow. A concurrent
                    # refresh may have corrected or invalidated the parent.
                    parent = other, source
                    with self._lock:
                        if (self._cache.get(parent) is not item or item.failed or parent in self._stops
                                or result.receipt.age(self.clock(), self.now()) >= ttl):
                            continue
                    return replace(result, value=projected, cached=True,
                                   source=replace(result.source, coverage=coverage))
            except (TypeError, ValueError, KeyError):
                continue  # The wider delivery need not cover a narrower contract.
        if retained:
            with self._lock:
                if (self._cache.get(key) is not entry
                        or retained.receipt.age(self.clock(), self.now()) >= ttl + stale):
                    return None
        return retained

    def _reserve_interval(self, key):
        """Under the cache lock, after host admission and before starting the loader."""
        now = self.clock()
        self._next_request = {k: t for k, t in self._next_request.items() if t > now}
        if key in self._next_request or len(self._next_request) >= 1024:
            return False
        # A concurrent reader cannot send again while the first call is in flight,
        # even if it runs for longer than the interval or evicts the original result.
        self._next_request[key] = math.inf
        return True

    def _resolve(self, request, routes, validate, ttl, stale, refresh, attempts, budget, size, project, identity,
                 copy, compare, publish):
        failures = []
        previous = None
        for position, route in enumerate(routes):
            source = route.source
            key = request, source
            cached = self._cached(request, source, ttl, stale, project, validate, compare)
            with self._lock:
                # Until the wall clock catches up, an earlier timestamp
                # cannot supersede a later delivery. Avoid a futile request.
                if (entry := self._cache.get(key)) and self.now() < entry.result.receipt.received:
                    entry.failed = True
                    failures.append(Attempt(source.id, Failure.CONFLICT, True))
                    self._record(request.capability, source.id, 'suppressed')
                    continue
                flight = self._flights[identity]
                if source in flight.superseded:
                    # A concurrent refresh can finish while a wider answer
                    # is being projected. Only reuse the new exact answer.
                    cached = self._cached(request, source, ttl, stale, None, validate, compare)
                stop = self._stops.get(key)
                wait = route.minimum_interval and self._next_request.get(key, 0.) > self.clock()
                group = refresh_group()
                shared = (group and entry and cached and not entry.failed and entry.result.source is cached.source
                          and entry in group.deliveries)
                if cached and not cached.stale and not stop and (not refresh or wait or shared):
                    self._record(request.capability, source.id, 'hit')
                    return replace(cached, failures=tuple(failures), source=replace(
                        cached.source, fallback=_fallback(failures, source)))
            if cached and stale and previous is None:
                previous = source
            now = self.clock()
            reason = self.admission.blocked(source.scope, now)
            if not reason and stop and stop.until > now:
                reason = stop.reason
            if not reason and wait:
                reason = Failure.LIMITED
            if reason:
                self._record(request.capability, source.id, 'suppressed')
                failures.append(Attempt(source.id, reason, True))
                if refresh and cached and not cached.stale:
                    self._unconfirmed(key, identity, entry, reason)
                continue
            # Give an eligible third source a chance within the same cap.
            retry = route.retry and not route.minimum_interval and attempts > len(routes) - position
            allowance = budget.for_route(len(routes) - position, attempts)
            last_error = None
            for index in range(2 if retry else 1):
                with self._lock:
                    if source in flight.superseded:
                        failures.append(Attempt(source.id, Failure.CONFLICT, True))
                        break
                if not attempts or self.clock() >= allowance.until or allowance.remaining <= 0:
                    failures.append(Attempt(source.id, Failure.BUDGET, True))
                    break
                try:
                    reservation = self.admission.enter(source.scope, self.clock(),
                        0. if _wire_charge.get() else min(allowance.until - self.clock(), 10.), self.clock)
                except Unavailable as exc:
                    failures.append(Attempt(source.id, exc.reason, True))
                    self._record(request.capability, source.id, 'suppressed')
                    break
                with self._lock:
                    if source in flight.superseded or self.clock() >= allowance.until:
                        self.admission.cancel(source.scope, reservation)
                        reason = Failure.CONFLICT if source in flight.superseded else Failure.BUDGET
                        failures.append(Attempt(source.id, reason, True))
                        break
                    if route.minimum_interval and not self._reserve_interval(key):
                        self.admission.cancel(source.scope, reservation)
                        failures.append(Attempt(source.id, Failure.LIMITED, True))
                        break
                    self._loading.add(identity)
                self._record(request.capability, source.id, 'attempt')
                attempts -= 1
                error = None
                rejection = _rejection.set(None)
                def charge():
                    nonlocal reservation
                    self.admission.charge(source.scope, self.clock(), reservation)
                    reservation = None

                meter = _wire_charge.set(charge)
                limit = _budget.set(allowance)
                with self._lock:
                    self._sequence += 1
                    started, sequence = self.now(), self._sequence
                try:
                    value = route.load()
                    if rejected := _rejection.get():
                        raise rejected
                    if value is None:
                        raise Unavailable(Failure.MISSING)
                    if copy:
                        # The adapter may retain a reference to its response.
                        # Validate and publish our own snapshot.
                        value = copy(value)
                    coverage = validate(value)
                    weight = max(1, size(value)) if ttl > 0 and size else 0
                    # Check and publish comparable deliveries in one order even
                    # when different windows finish on separate worker threads.
                    # No cache lock is held during I/O or frame comparisons.
                    with self._publication if compare or publish else nullcontext():
                        retire = self._check_prior(request, source, value, compare, (started, sequence)) if compare else ()
                        if self.clock() > allowance.until:
                            raise Unavailable(Failure.BUDGET)
                        received = self.now()
                        if received < started:
                            raise Unavailable(Failure.CONFLICT)
                        provenance = Provenance(source.id, source.origin, request.basis, received.isoformat(),
                                                coverage, _fallback(failures, source), started.isoformat())
                        result = Result(value, provenance, tuple(failures), sequence=sequence,
                                        receipt=_Receipt(self.clock(), received))
                        with self._lock:
                            if source in flight.superseded or self._newer(key, started):
                                raise Unavailable(Failure.CONFLICT)
                            if publish:
                                publish(result)
                            self._supersede(identity, key)
                            self._stops.pop(key, None)
                            self._retire(retire)
                            if weight:
                                self._remember((request, source), result, weight)
                except Exception as exc:
                    error = _rejection.get() or classify(exc, self.now())
                finally:
                    unused = isinstance(error, LocalLimit) and reservation is not None
                    if route.minimum_interval:
                        with self._lock:
                            if unused:
                                self._next_request.pop(key, None)
                            else:
                                self._next_request[key] = self.clock() + route.minimum_interval
                    _wire_charge.reset(meter)
                    _budget.reset(limit)
                    _rejection.reset(rejection)
                    if unused:
                        self.admission.cancel(source.scope, reservation)
                    else:
                        self.admission.leave(source.scope, self.clock(), error)
                if unused:
                    attempts += 1
                    self._record(request.capability, source.id, 'suppressed')
                    failures.append(Attempt(source.id, error.reason, True))
                    break
                if not error:
                    self._record(request.capability, source.id, 'success')
                    return result
                self._record(request.capability, source.id, error.reason)
                failures.append(Attempt(source.id, error.reason))
                last_error = error, started
                if (index or not retry or error.reason != Failure.TEMPORARY or error.retry_after
                        or attempts <= 0 or allowance.remaining <= 0 or allowance.until - self.clock() < .5
                        or self.admission.blocked(source.scope, self.clock())):
                    break
                self.pause(random.uniform(.06, .16))
            if last_error:
                # The next attempt might have been suppressed during jitter.
                self._block(key, *last_error, identity)
            elif refresh and cached and not cached.stale:
                self._unconfirmed(key, identity, entry, failures[-1].reason)
        if previous:
            saved = self._cached(request, previous, ttl, stale, project, validate, compare)
            if saved:
                return replace(saved, failures=tuple(failures), stale=True)
        return Result(failures=tuple(failures))
