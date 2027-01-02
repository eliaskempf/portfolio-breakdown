"""Nonblocking market-data requests. Workers never access Streamlit state."""
from collections import OrderedDict, deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import Context, copy_context
from dataclasses import dataclass
from pathlib import Path
from threading import Condition, RLock
from weakref import WeakValueDictionary

from portfolio_app.market.acquisition import fresh_request
from portfolio_app.market.service import market_for
from portfolio_app.market.yahoo import provider_cache as provider_cache
from portfolio_app.market.history import HistoryService, DailyHistory
from portfolio_app.market.metal_prices import SpotMetalProvider
from portfolio_app.market.prices import PriceService, ListingPrices


@dataclass
class Refreshable:
    """A queued task may take a stronger refresh request up to worker start."""
    work: Callable[[bool], object]
    refresh: bool = False
    scope: object = None

    def __call__(self):
        with fresh_request(self.refresh):
            return self.work(self.refresh)


@dataclass(slots=True)
class _Pending:
    """Keep each job's workspace context paired with the work it authorizes."""
    context: Context
    work: Callable[[], object]
    standalone: bool
    channel: str | None
    started: bool = False
    replacement: '_Pending | None' = None


class RequestCoordinator:
    """Bound outstanding requests, count a portfolio batch once, and share workers fairly."""
    def __init__(self, workers=4, capacity=256, *, channel_limits=None):
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix='market-data')
        self._lock = RLock()
        self._idle = Condition(self._lock)
        self._pending = {}
        self._queue = OrderedDict()
        self._batch_sizes = {}
        self._available_by_channel = dict(channel_limits or {})
        if any(slots < 1 for slots in self._available_by_channel.values()):
            raise ValueError('Channel concurrency must be positive')
        self._workers = workers
        self._running = 0
        self._closed = False
        self._revisions = {}
        self._channel_revisions = {}
        self._channel_sizes = {}
        self._snapshots = {}
        self._publishers = {}
        self._errors = {}
        self.capacity = capacity

    def request(self, workspace, key, work, *, channel=None, capture=None, prepare_write=None, inputs_changed=False):
        """Changed inputs can replace a standalone refresh even after dispatch."""
        if inputs_changed and (not isinstance(work, Refreshable) or capture is not None or prepare_write is not None):
            raise ValueError('Replacing inputs requires a standalone refresh.')
        identity = str(workspace), key
        with self._lock:
            if inputs_changed and not self._closed and identity in self._pending:
                pending = self._pending[identity]
                if (not pending.standalone or pending.channel != channel
                        or not isinstance(pending.work, Refreshable) or pending.work.scope != work.scope):
                    return False
                replacement = _Pending(copy_context(), work, True, channel)
                if pending.started:
                    # The worker may already have read the previous definitions.
                    pending.replacement = replacement
                else:
                    work.refresh |= pending.work.refresh
                    self._pending[identity] = replacement
                return True
            if self._join(identity, work):
                return False
            return self._enqueue(workspace, [(key, work)], identity, channel, capture, prepare_write)

    def refresh_pending(self, workspace, key, scope=None):
        """Upgrade queued work in place. A running read remains one request."""
        with self._lock:
            job = self._pending.get((str(workspace), key))
            if job and job.started:
                job = job.replacement
            if job and isinstance(job.work, Refreshable) and job.work.scope == scope:
                job.work.refresh = True

    def _join(self, identity, work):
        if identity not in self._pending:
            return False
        if isinstance(work, Refreshable) and work.refresh:
            self.refresh_pending(*identity, work.scope)
        return True

    def request_group(self, workspace, requests, *, channel, capture, prepare_write=None):
        """Admit all newly discovered legs together, even if they outnumber free workers."""
        batch = str(workspace), channel, capture
        with self._lock:
            return self._enqueue(workspace, requests, batch, channel, capture, prepare_write)

    def _enqueue(self, workspace, requests, batch, channel, capture, prepare_write):
        workspace = str(workspace)
        missing = {}
        for key, work in requests:
            if not self._join((workspace, key), work):
                if key not in missing or isinstance(work, Refreshable) and work.refresh:
                    missing[key] = work
        if not missing:
            return True
        if self._closed or (batch not in self._batch_sizes and len(self._batch_sizes) >= self.capacity):
            return False
        group = (workspace, channel) if channel is not None else None
        if group is not None:
            self._channel_sizes[group] = self._channel_sizes.get(group, 0) + len(missing)
            if prepare_write is not None:
                self._publishers.setdefault(group, set()).add(prepare_write)
            if capture is not None:
                snapshots = self._snapshots.setdefault(group, {})
                if capture not in snapshots:
                    snapshots[capture] = self._channel_revisions.get(group, 0), capture()
        queue = self._queue.setdefault(batch, deque())
        self._batch_sizes[batch] = self._batch_sizes.get(batch, 0) + len(missing)
        for key, work in missing.items():
            identity = workspace, key
            standalone = batch == identity and capture is None and prepare_write is None
            self._pending[identity] = _Pending(copy_context(), work, standalone, channel)
            queue.append((identity, group))
        self._dispatch()
        return True

    def _dispatch(self):
        while self._queue and self._running < self._workers:
            for batch, queue in self._queue.items():
                group = queue[0][1]
                channel = group[1] if group else None
                if self._available_by_channel.get(channel, 1) > 0:
                    break
            else:
                return
            del self._queue[batch]
            if channel in self._available_by_channel:
                self._available_by_channel[channel] -= 1
            identity, group = queue.popleft()
            if queue:
                self._queue[batch] = queue
            self._running += 1
            self._pool.submit(self._start, identity, group, batch)

    def _start(self, identity, group, batch):
        with self._lock:
            job = self._pending[identity]
            job.started = True
        job.context.run(self._run, identity, group, batch, job.work)

    def _run(self, identity, group, batch, work):
        try:
            changed = work()
            error = ''
        except Exception as exc:
            changed = False
            error = str(exc) or type(exc).__name__
        while True:
            with self._lock:
                writers = []
                if group is not None and self._channel_sizes[group] == 1:
                    for prepare in self._publishers.pop(group, ()):
                        try:
                            if write := prepare():
                                writers.append(write)
                        except Exception as exc:
                            error = str(exc) or type(exc).__name__
                if not writers:
                    self._finish(identity, group, batch, changed, error)
                    return
            # Keep the last request pending while persisting. New readers still see the
            # prior snapshot; new requests can join without waiting for a filesystem lock.
            for write in writers:
                try:
                    write()
                except Exception as exc:
                    error = str(exc) or type(exc).__name__

    def _finish(self, identity, group, batch, changed, error):
        channel = group[1] if group else None
        if channel in self._available_by_channel:
            self._available_by_channel[channel] += 1
        if group is not None and changed is not False:
            self._channel_revisions[group] = self._channel_revisions.get(group, 0) + 1
        if replacement := self._pending[identity].replacement:
            # Keep the same batch and channel pending. Let other queued work run first.
            self._pending[identity] = replacement
            self._queue.setdefault(batch, deque()).append((identity, group))
        else:
            if group is not None:
                self._channel_sizes[group] -= 1
                if not self._channel_sizes[group]:
                    del self._channel_sizes[group]
                    self._snapshots.pop(group, None)
            self._batch_sizes[batch] -= 1
            if not self._batch_sizes[batch]:
                del self._batch_sizes[batch]
            del self._pending[identity]
        if error:
            self._errors[identity] = error
        else:
            self._errors.pop(identity, None)
        self._revisions[identity[0]] = self._revisions.get(identity[0], 0) + 1
        self._running -= 1
        self._dispatch()
        if not self._pending:
            self._idle.notify_all()

    def pending(self, workspace, key=None):
        with self._lock:
            if key is not None:
                return (str(workspace), key) in self._pending
            return any(w == str(workspace) for w, _ in self._pending)

    def revision(self, workspace):
        with self._lock:
            return self._revisions.get(str(workspace), 0)

    def channel_state(self, workspace, channel):
        """Material revision and outstanding work for one consumer group."""
        key = str(workspace), channel
        with self._lock:
            return self._channel_revisions.get(key, 0), key in self._channel_sizes

    def channel_snapshot(self, workspace, channel, capture):
        """Read one complete revision, including when another window starts mid-refresh."""
        group = str(workspace), channel
        with self._lock:
            pinned = self._snapshots.get(group, {}).get(capture)
            if pinned is not None:
                revision, reader = pinned
                return revision, reader, True
            return self._channel_revisions.get(group, 0), capture(), group in self._channel_sizes

    def close(self):
        with self._idle:
            self._closed = True
            self._idle.wait_for(lambda: not self._pending)
        self._pool.shutdown(wait=True)


class BackgroundPrices:
    """PriceService-compatible cached reader; fetches run on the coordinator."""
    def __init__(self, service, coordinator, workspace):
        self.service, self.coordinator, self.workspace = service, coordinator, str(workspace)
        self.now = service.now
        self.display_revision, self._cached, _ = coordinator.channel_snapshot(
            self.workspace, 'valuation', service.cached_reader)
        self._results = {}
        self._forced = set()
        self._deferred = None
        self._waiting = []

    @property
    def cache_warning(self):
        return self.service.cache_warning

    def still_current(self):
        """Reuse mounted quotes while any due replacements are already being fetched."""
        revision, cached, pending = self.coordinator.channel_snapshot(
            self.workspace, 'valuation', self.service.cached_reader)
        if revision != self.display_revision:
            return False
        for key, previous in self._results.items():
            result, due = cached(key)
            if result != previous or (due and not pending and not self._waiting):
                return False
        return True

    @contextmanager
    def collect_requests(self):
        """Discover the price and currency legs for this valuation before submitting them."""
        requests = []
        self._deferred = requests
        try:
            yield
        finally:
            self._deferred = None
            self._waiting.extend(requests)
            self.submit_waiting()

    def submit_waiting(self):
        """Retry a whole valuation rejected while every request slot was occupied."""
        if self._waiting and self.coordinator.request_group(
                self.workspace, self._waiting, channel='valuation', capture=self.service.cached_reader,
                prepare_write=self.service.take_cache_write):
            self._waiting.clear()
        return bool(self._waiting)

    def _read(self, kind, value, refresh):
        key = f'{kind}:{value}'
        if key in self._results and (not refresh or key in self._forced):
            return self._results[key]
        if refresh:
            self._forced.add(key)
        result, due = self._cached(key)
        self._results[key] = result
        if due or refresh:
            current, live_due = self.service.cached(key)
            if not live_due and not refresh:
                return result
            def update(force):
                getattr(self.service, kind)(value, refresh=force, defer_save=True)
                return self.service.cached(key)[0] != current
            self.request_valuation(key, Refreshable(update, refresh))
        return result

    def request_valuation(self, key, work):
        if self._deferred is None:
            self.coordinator.request(self.workspace, key, work, channel='valuation',
                                     capture=self.service.cached_reader, prepare_write=self.service.take_cache_write)
        else:
            self._deferred.append((key, work))

    def price(self, ticker, *, refresh=False):
        return self._read('price', ticker, refresh)

    def fx(self, currency, *, refresh=False):
        if currency == 'EUR':
            return self.service.fx(currency)
        return self._read('fx', currency, refresh)


class BackgroundHistory:
    def __init__(self, service, coordinator, workspace):
        self.service, self.coordinator, self.workspace = service, coordinator, str(workspace)

    def get(self, ticker, period='1Y', *, manual=False, refresh=False):
        result, due = self.service.cached(ticker, period, manual=manual)
        key = ('history', ticker, period)
        if ticker and not manual and (due or refresh):
            self.coordinator.request(self.workspace, key,
                Refreshable(lambda force: self.service.get(ticker, period, refresh=force), refresh))
        return result

    def snapshot(self, ticker, period, **options):
        """Read the display value and remember whether its job still needs observing."""
        generation = self.coordinator.revision(self.workspace)
        result = self.get(ticker, period, **options)
        pending = self.pending(ticker, period)
        if not pending and generation != self.coordinator.revision(self.workspace):
            # The worker may have published after get() read the cache but before
            # pending() observed its completion. Read the publication without enqueueing.
            result, _ = self.service.cached(ticker, period, manual=options.get('manual', False))
        return result, pending

    def pending(self, ticker, period):
        return self.coordinator.pending(self.workspace, ('history', ticker, period))


# Optional analytics leave a worker available for valuation and FX even when both queues are full.
coordinator = RequestCoordinator(channel_limits={'fundamentals': 2, 'risk': 1})
_services = OrderedDict()
_live_prices, _live_histories = WeakValueDictionary(), WeakValueDictionary()
_services_lock = RLock()


def services(data_dir):
    """One cache writer per workspace in this process; disk writes also lock."""
    workspace = str(Path(data_dir).resolve())
    with _services_lock:
        if workspace in _services:
            _services.move_to_end(workspace)
            return _services[workspace]
        cache = Path(workspace) / '.cache'
        reader = market_for(workspace)
        prices = _live_prices.get(workspace)
        history = _live_histories.get(workspace)
        if prices is None:
            prices = PriceService(SpotMetalProvider(ListingPrices(market=reader)), cache / 'prices.json')
            _live_prices[workspace] = prices
        if history is None:
            history = HistoryService(DailyHistory(reader), cache / 'history')
            _live_histories[workspace] = history
        _services[workspace] = prices, history
        if len(_services) > 8:
            _services.popitem(last=False)
        return prices, history


def prices_for(data_dir):
    return BackgroundPrices(services(data_dir)[0], coordinator, Path(data_dir).resolve())


def history_for(data_dir):
    return BackgroundHistory(services(data_dir)[1], coordinator, Path(data_dir).resolve())
