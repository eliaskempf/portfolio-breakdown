"""Injectable market data with a small persistent cache and stale fallback."""

from functools import cache, cached_property
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
from portfolio_app.market.acquisition import Provenance, fresh_request, preserves_order, read_source
from portfolio_app.market.contracts import Basis, DailyRequest, FXPair
from portfolio_app.market.service import current_market
from portfolio_app.workspace.atomic_file import staged_text
from threading import RLock
from typing import Callable, Protocol

from portfolio_app.market.currencies import SUBUNITS, quote_unit
from portfolio_app.market.listing_quality import quote_issue
from portfolio_app.portfolio.physical_assets import METAL_BASIS, METALS_BY_KEY

UTC = timezone.utc


def utc_now() -> datetime:
    return datetime.now(UTC)


def parse_time(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("Market-data timestamps must include a timezone.")
    return result.astimezone(UTC)


@dataclass(frozen=True)
class Quote:
    price: float
    currency: str
    observed_at: datetime
    source: Provenance | None = None

    def __post_init__(self) -> None:
        if isinstance(self.price, bool) or not math.isfinite(self.price) or self.price <= 0:
            raise ValueError("A quote must have a finite positive price.")
        if len(self.currency) != 3 or not self.currency.isalpha() or not self.currency.isupper():
            raise ValueError("A quote must have a three-letter currency.")
        if self.observed_at.tzinfo is None:
            raise ValueError("A quote timestamp must include a timezone.")


@dataclass(frozen=True)
class PriceResult:
    quote: Quote | None
    status: str
    error: str = ""
    _withheld: bool = field(default=False, compare=False, repr=False)


def _can_follow(old: Quote, new: Quote) -> bool:
    if old.currency != new.currency or old.observed_at > new.observed_at:
        return False
    before, after = old.source, new.source
    if not before:
        return True  # Legacy results did not record the publisher.
    if not after or before.basis != after.basis:
        return False
    a, b = before.coverage, after.coverage
    if (a.venue and a.venue != b.venue or a.zone and a.zone != b.zone
            or a.currency and quote_unit(a.currency) != quote_unit(b.currency)):
        return False
    if old.observed_at != new.observed_at:
        return True
    # Even a matching late response must preserve the latest confirmation.
    # Only the original feed can revise a developing bar in the same session.
    return preserves_order(before, after) and (
        old.price == new.price or (before.provider, before.origin) == (after.provider, after.origin))


def _keep_concurrent(current: PriceResult, incoming: PriceResult) -> bool:
    """Prefer the newest comparable observation, protecting successful refreshes."""
    old, new = current.quote, incoming.quote
    if old is None:
        return current._withheld and new is None
    if new is None or not _can_follow(old, new):
        return True
    if old.observed_at != new.observed_at:
        return old.observed_at > new.observed_at
    if bool(current.error) != bool(incoming.error):
        return bool(incoming.error)
    if old.source and new.source:
        # A developing bar can change while retaining the same date label.
        return old.source.request_time >= new.source.request_time
    return True


class QuoteSnapshot:
    """Read each requested quote or FX leg once during a valuation or monitoring pass."""
    def __init__(self, service):
        self._service = service

    def now(self):
        return self._service.now()

    @cached_property
    def price(self):
        return cache(self._service.price)

    @cached_property
    def fx(self):
        return cache(self._service.fx)


class MarketDataProvider(Protocol):
    def price(self, ticker: str) -> Quote: ...

    def fx(self, currency: str) -> Quote: ...


class UnavailableProvider:
    """Allow editing when an explicitly offline demo has no price fixture."""
    def price(self, ticker: str) -> Quote:
        raise ValueError('No offline price fixture is available.')

    def fx(self, currency: str) -> Quote:
        raise ValueError('No offline FX fixture is available.')


class ListingPrices:
    """Compatibility reader for price and EUR-per-foreign-currency quotes."""

    def __init__(self, cache_dir: Path | None = None, *, market=None):
        self.market = market or current_market()

    def _latest(self, ticker) -> Quote:
        basis = Basis.FX if isinstance(ticker, FXPair) else Basis.CLOSE
        bars = self.market.daily(DailyRequest(ticker, basis, period='5d'))
        history = bars.frame
        closes = history["Close"].dropna() if "Close" in history else []
        if len(closes) == 0:
            raise ValueError(f"No recent price returned for {ticker}.")
        units = bars.currency
        if not units:
            raise ValueError(f"Quote currency unavailable for {ticker}.")
        # Yahoo uses case-sensitive currency codes for some exchange subunits.
        units, factor = quote_unit(units)
        observed = closes.index[-1].to_pydatetime()
        if observed.tzinfo is None:
            observed = observed.replace(tzinfo=UTC)
        return Quote(float(closes.iloc[-1]) * factor, units, observed.astimezone(UTC), bars.source)

    def price(self, ticker: str) -> Quote:
        if issue := quote_issue(ticker):
            raise ValueError(issue)
        return self._latest(ticker)

    def fx(self, currency: str) -> Quote:
        return self._latest(FXPair(currency))


# Compatibility for existing provider injection and instrumentation.
YahooProvider = ListingPrices


class StaticProvider:
    """Explicit offline demo/test input; never a fallback for live prices."""

    def __init__(self, path: Path):
        self.data = json.loads(path.read_text(encoding="utf-8"))

    def _quote(self, section: str, key: str) -> Quote:
        record = self.data[section][key]
        return Quote(float(record["price"]), record["currency"], parse_time(record["observed_at"]))

    def price(self, ticker: str) -> Quote:
        return self._quote("prices", ticker)

    def fx(self, currency: str) -> Quote:
        return self._quote("fx", currency)


class PriceService:
    def __init__(
        self,
        provider: MarketDataProvider,
        cache_path: Path | None = None,
        *,
        now: Callable[[], datetime] = utc_now,
        ttl: timedelta = timedelta(minutes=15),
        observation_limit: timedelta | None = timedelta(days=7),
        price_basis: Basis = Basis.CLOSE,
    ):
        self.provider = provider
        self.cache_path = cache_path
        self.now = now
        self.ttl = ttl
        self.observation_limit = observation_limit
        self.price_basis = price_basis
        self.cache_warning = ""
        self._lock = RLock()
        self._snapshot_reader = None
        self._pending_writes = {}
        self._sequence = 0
        self._saved_versions = {}
        self._entries: dict = {}
        if cache_path and cache_path.exists():
            try:
                loaded = json.loads(cache_path.read_text(encoding="utf-8"))
                if not isinstance(loaded, dict):
                    raise ValueError("Expected an object")
                self._entries = loaded
            except (OSError, ValueError) as exc:
                self.cache_warning = f"Price cache could not be read; fetching fresh data: {exc}"
        # Entries are replaced wholesale. A detached batch may already be visible
        # in memory while the last published revision is still on disk.
        self._published = self._entries.copy()

    def take_cache_write(self):
        """Detach complete background evidence without file I/O under the coordinator lock."""
        with self._lock:
            if not self._pending_writes:
                return None
            pending, self._pending_writes = self._pending_writes, {}

        def publish():
            from portfolio_app.workspace.workspace_lock import write_context
            for context, entries in pending.items():
                token = write_context.set(context)
                try:
                    self._save(entries)
                finally:
                    write_context.reset(token)
        return publish

    def _save(self, entries) -> None:
        from portfolio_app.portfolio.holdings import DataError
        try:
            from portfolio_app.workspace.locking import write_lock as _write_lock
            from portfolio_app.workspace.workspace_lock import workspace_lock, document_workspace
            with workspace_lock(document_workspace(self.cache_path)):
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                with _write_lock(self.cache_path.with_suffix('.lock')):
                    # A newer synchronous fetch can finish before a detached batch takes the lock.
                    changes = {key: (version, entry) for key, (version, entry) in entries.items()
                               if version > self._saved_versions.get(key, 0)}
                    if not changes:
                        return
                    try:
                        saved = json.loads(self.cache_path.read_text())
                        if not isinstance(saved, dict):
                            saved = {}
                    except (FileNotFoundError, ValueError):
                        saved = {}
                    for key, (version, entry) in list(changes.items()):
                        current = saved.get(key)
                        if current == self._published.get(key):
                            continue
                        if _keep_concurrent(self._cached_entry(key, current)[0], self._cached_entry(key, entry)[0]):
                            # A different writer published while this request was
                            # in flight. Adopt its evidence unless we refreshed again.
                            with self._lock:
                                if self._entries.get(key) is entry:
                                    self._entries[key] = self._published[key] = current
                                    self._snapshot_reader = None
                            self._saved_versions[key] = version
                            del changes[key]
                    if not changes:
                        return
                    saved.update((key, entry) for key, (_, entry) in changes.items())
                    with staged_text(self.cache_path, lambda handle: json.dump(saved, handle)) as temporary:
                        temporary.replace(self.cache_path)
                    self._saved_versions.update((key, version) for key, (version, _) in changes.items())
                    self._published.update((key, entry) for key, (_, entry) in changes.items())
        except (OSError, DataError) as exc:
            self.cache_warning = f"Price cache could not be saved: {exc}"

    def cached(self, key: str) -> tuple[PriceResult, bool]:
        """Read without network access; the boolean indicates a refresh is due."""
        with self._lock:
            entry = self._entries.get(key)
        return self._cached_entry(key, entry)

    def cached_reader(self):
        """Pin the complete in-memory evidence; quote age is still evaluated at read time."""
        with self._lock:
            if self._snapshot_reader is None:
                # Writers replace entire entries. Readers can safely share their contents.
                entries = self._entries.copy()
                def read(key):
                    return self._cached_entry(key, entries.get(key))
                self._snapshot_reader = read
            return self._snapshot_reader

    def _validate_quote(self, key, quote):
        basis = self.price_basis
        if key.startswith('fx:'):
            basis = Basis.FX
        elif key.removeprefix('price:') in METALS_BY_KEY:
            basis = METAL_BASIS
            if quote.currency != 'USD':
                raise ValueError('Metal spot quotes must be in USD.')
        if quote.source and quote.source.basis != basis:
            raise ValueError('The quote has an incompatible price basis.')
        if key.startswith('fx:') and (quote.currency != 'EUR' or
                quote.source and quote.source.coverage.currency not in ('', 'EUR')):
            raise ValueError('FX quote must be in EUR.')
        if (quote.source and quote.source.coverage.currency
                and quote_unit(quote.source.coverage.currency)[0] != quote.currency):
            raise ValueError('Quote and source have different currencies.')
        if quote.observed_at > self.now() + timedelta(minutes=1):
            raise ValueError('Quote is dated in the future.')

    def _aged(self, quote, now):
        # A current download can still end on an old session. Warn without
        # shortening the refresh interval or replacing the observed amount.
        return self.observation_limit is not None and now - quote.observed_at > self.observation_limit

    def _cached_entry(self, key, entry):
        if key.startswith('fx:') and key[3:] in SUBUNITS:
            return PriceResult(None, 'missing', 'Use major currency units for market FX.'), False
        if key.startswith('price:') and (issue := quote_issue(key.removeprefix('price:'))):
            return PriceResult(None, 'missing', issue), False
        if entry is None:
            return PriceResult(None, 'missing'), True
        cached = None
        attempted_at = None
        error = ""
        try:
            if entry.get("quote") is not None:
                record = entry["quote"]
                if isinstance(record['price'], bool):
                    raise ValueError('Invalid cached quote.')
                quote = Quote(float(record["price"]), record["currency"], parse_time(record["observed_at"]),
                              read_source(record.get('source')))
                try:
                    self._validate_quote(key, quote)
                except ValueError as exc:
                    # A clock rollback can temporarily hide the only good quote.
                    return PriceResult(None, 'missing', str(exc), _withheld=True), True
                cached = quote
            attempted_at = parse_time(entry["attempted_at"])
            error = str(entry.get("error", ""))
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            pass
        now = self.now()
        due = not (attempted_at and timedelta(0) <= now - attempted_at < self.ttl)
        if not due and not error and cached and cached.source:
            due = not timedelta(0) <= now - parse_time(cached.source.retrieved) < self.ttl
        if not cached:
            status = 'missing'
        elif error:
            status = 'cached fallback'
        else:
            status = 'stale' if due or self._aged(cached, now) else 'cached'
        return PriceResult(cached, status, error), bool(due)

    def _get(self, key: str, fetch: Callable[[], Quote], refresh: bool, defer_save: bool) -> PriceResult:
        with self._lock:
            baseline = self._entries.get(key)
        previous, due = self._cached_entry(key, baseline)
        if not refresh and not due:
            return previous
        cached = previous.quote
        try:
            with fresh_request(refresh):
                quote = fetch()
            self._validate_quote(key, quote)
            if cached and not _can_follow(cached, quote):
                raise ValueError('The quote is older than or conflicts with the saved observation.')
            record = asdict(quote)
            record["observed_at"] = quote.observed_at.isoformat()
            now = self.now()
            entry = {"quote": record, "attempted_at": now.isoformat(), "error": ""}
            result = PriceResult(quote, 'stale' if self._aged(quote, now) else 'fresh')
        except Exception as exc:
            # Market providers raise several exception types. Failure is isolated per instrument.
            error = str(exc) or type(exc).__name__
            record = asdict(cached) if cached else None
            if record:
                record["observed_at"] = cached.observed_at.isoformat()
            entry = {"quote": record, "attempted_at": self.now().isoformat(), "error": error}
            result = PriceResult(cached, "cached fallback" if cached else "missing", error)
        with self._lock:
            current = self._entries.get(key)
            if current is not baseline:
                latest, _ = self._cached_entry(key, current)
                if _keep_concurrent(latest, result):
                    return latest
            elif previous._withheld and result.quote is None:
                return result
            self._entries[key] = entry
            self._snapshot_reader = None
            if self.cache_path is None:
                return result
            self._sequence += 1
            update = self._sequence, entry
            if defer_save:
                from portfolio_app.workspace.workspace_lock import write_context
                self._pending_writes.setdefault(write_context.get(), {})[key] = update
                return result
        # Persistence may wait on another process's writer; cached UI reads
        # must stay available while that happens.
        self._save({key: update})
        with self._lock:
            current = self._entries.get(key)
        return result if current is entry else self._cached_entry(key, current)[0]

    def price(self, ticker: str, *, refresh: bool = False, defer_save: bool = False) -> PriceResult:
        if issue := quote_issue(ticker):
            return PriceResult(None, 'missing', issue)
        return self._get(f"price:{ticker}", lambda: self.provider.price(ticker), refresh, defer_save)

    def fx(self, currency: str, *, refresh: bool = False, defer_save: bool = False) -> PriceResult:
        if currency in SUBUNITS:
            return PriceResult(None, 'missing', 'Use major currency units for market FX.')
        if currency == "EUR":
            return PriceResult(Quote(1.0, "EUR", self.now()), "identity")
        return self._get(f"fx:{currency}", lambda: self.provider.fx(currency), refresh, defer_save)
