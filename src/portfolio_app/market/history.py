"""On-demand market-price history, separate from personal investment returns."""
from collections import OrderedDict
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import math
import os
import re
from pathlib import Path
from portfolio_app.market.acquisition import Provenance, fresh_request, preserves_order, read_source
from portfolio_app.market.contracts import Basis, DailyRequest, FXPair
from portfolio_app.market.conversion import ConversionLeg, check_history_unit, converted_source, timestamp
from portfolio_app.market.service import current_market
from portfolio_app.market.sessions import confirmed_through, rolling_start
from portfolio_app.workspace.atomic_file import staged_text
from threading import Lock
from typing import Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd

from portfolio_app.market.currencies import quote_unit
from portfolio_app.market.listing_quality import quote_issue

PERIODS = {"1M": "1mo", "6M": "6mo", "1Y": "1y", "5Y": "5y", "Max": "max"}
REFRESH_FAILED = 'Refresh failed; showing cached market prices.'
REFRESH_PENDING = 'Showing saved market prices while refreshing.'
CACHE_ERROR = 'History cache could not be saved.'
_MISSING_FX = 'Historical FX unavailable or loading. Native-currency history remains available.'


def _notes(*messages):
    """Keep distinct notices separable for translation, even on a legacy result."""
    return '\n'.join(dict.fromkeys(line for message in messages for line in message.splitlines() if line))


@dataclass(frozen=True)
class HistoryResult:
    dates: tuple[str, ...] = ()
    prices: tuple[float, ...] = ()
    currency: str = ""
    status: str = "unavailable"
    fetched_at: str = ""
    note: str = ""
    attempted_at: str = ""
    source: Provenance | None = None


class HistoryProvider(Protocol):
    def history(self, ticker: str, period: str) -> HistoryResult: ...


def normalize_history(frame, currency: str) -> HistoryResult:
    currency, factor = quote_unit(currency)
    if len(currency) != 3 or not currency.isupper():
        raise ValueError("History quote currency is unavailable.")
    if "Close" not in frame:
        raise ValueError("No closing prices available.")
    closes = frame.Close.dropna().sort_index()
    closes = closes.loc[~closes.index.duplicated(keep="last")]
    pairs = [(stamp.isoformat(), float(value) * factor) for stamp, value in closes.items()
             if math.isfinite(value) and value > 0]
    if not pairs:
        raise ValueError("No closing prices available.")
    return HistoryResult(tuple(p[0] for p in pairs), tuple(p[1] for p in pairs), currency, "fresh")


class DailyHistory:
    def __init__(self, market=None):
        self.market = market or current_market()

    def history(self, ticker, period):
        if issue := quote_issue(ticker):
            raise ValueError(issue)
        pair = FXPair.from_key(ticker)
        bars = self.market.daily(DailyRequest(pair or ticker, Basis.FX if pair else Basis.CLOSE, period=period))
        source = bars.source
        if source:
            through = confirmed_through(bars, datetime.now(timezone.utc))
            source = replace(source, coverage=replace(source.coverage, confirmed_through=through.isoformat()))
        return replace(normalize_history(bars.frame, bars.currency), source=source)


# Compatibility for existing provider injection and instrumentation.
YahooHistoryProvider = DailyHistory


class DemoHistoryProvider:
    """Deterministic invented prices; never fetches or substitutes live data."""
    def __init__(self, directory=None):
        self.directory = directory

    def history(self, ticker, period):
        count = {"1mo": 30, "6mo": 180, "1y": 365, "5y": 1825, "max": 2200}[period]
        if self.directory is not None and (self.directory / '.public-demo').is_file():
            from portfolio_app.performance.history_observations import active_observations, load_observations
            store, _ = load_observations(self.directory)
            rows = sorted((o for o in active_observations(store) if o.listing == ticker), key=lambda o: o.date)[-count:]
            if not rows:
                return HistoryResult(note='No invented history for this listing')
            return HistoryResult(tuple(o.date for o in rows), tuple(float(o.amount) for o in rows),
                                 rows[-1].target or rows[-1].currency, 'fresh', note='Invented demo history')
        if (pair := FXPair.from_key(ticker)) and pair.target == 'EUR':
            rate = {'USD': .9, 'GBP': 1.2}.get(pair.base)
            if rate is None:
                return HistoryResult(note='No synthetic FX history')
            dates = pd.date_range(end="2026-09-01", periods=count)
            return replace(normalize_history(pd.DataFrame({'Close': rate}, index=dates), 'EUR'), note='Synthetic demo FX history')
        dates = pd.date_range(end="2026-09-01", periods=count)
        frame = pd.DataFrame({"Close": [80 + i * .03 + 3 * math.sin(i / 12) for i in range(count)]}, index=dates)
        return replace(normalize_history(frame, "EUR"), note="Synthetic demo price history")


def _validated_history(result):
    dates, prices = tuple(result.dates), tuple(result.prices)
    if not isinstance(result.note, str):
        raise ValueError('Invalid market history status.')
    if len(dates) != len(prices) or any(isinstance(v, bool) or not math.isfinite(v) or v <= 0 for v in prices):
        raise ValueError('Invalid market-price history')
    return replace(result, dates=dates, prices=prices)


def _completed(stamp, day, source):
    if source.coverage.confirmed_through:
        return day.isoformat() <= source.coverage.confirmed_through
    acquired = source.request_time
    if zone := source.coverage.zone:
        try:
            return day < acquired.astimezone(ZoneInfo(zone)).date()
        except (ValueError, ZoneInfoNotFoundError):
            pass
    # Legacy chart rows may be the only evidence of the original UTC offset.
    if offset := pd.Timestamp(stamp).tzinfo:
        acquired = acquired.astimezone(offset)
    return day < acquired.date()


def check_history_replacement(previous, incoming, *, since, old_source, new_source):
    """Require a complete replacement on known local trading days. Never stitch feeds."""
    updates = {}
    for stamp, value in incoming:
        day = _trading_day(stamp)
        if day is pd.NaT or day in updates:
            raise ValueError('Refresh returned an invalid trading date.')
        updates[day] = value
    if not updates:
        raise ValueError('Refresh returned no market prices')
    latest = max(updates)
    switch = old_source and new_source and (old_source.provider, old_source.origin) != (new_source.provider, new_source.origin)
    if old_source:
        if not new_source or old_source.basis != new_source.basis:
            raise ValueError('The verified history basis changed.')
        prior = old_source.coverage
        if (prior.venue and new_source.coverage.venue != prior.venue
                or prior.zone and new_source.coverage.zone != prior.zone):
            raise ValueError('The verified listing venue or time zone changed.')
    ordered = preserves_order(old_source, new_source)
    for stamp, value in previous:
        day = _trading_day(stamp)
        if not ordered and day >= since:
            raise ValueError('The overlapping history request predates the saved observation.')
        if day > latest or day >= since and day not in updates:
            raise ValueError('Refresh lost a known trading date.')
        if switch and day >= since and updates[day] != value and _completed(stamp, day, old_source):
            raise ValueError('Conflicting historical observations from different providers.')


def _check_refresh(previous, result, period, now):
    if previous.currency != result.currency:
        raise ValueError('The quote currency changed.')
    since = date.min
    if period != 'Max':
        months = {'1M': 1, '6M': 6, '1Y': 12, '5Y': 60}[period]
        source = result.source
        since = rolling_start(months, source.as_of(now) if source else now, source.coverage.zone if source else '',
                              _trading_day(result.dates[-1]))
    check_history_replacement(zip(previous.dates, previous.prices), zip(result.dates, result.prices),
                              since=since, old_source=previous.source, new_source=result.source)


def _file_version(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _history_version(path):
    try:
        return _file_version(path.stat())
    except OSError as exc:
        return exc.errno


class HistoryService:
    def __init__(self, provider: HistoryProvider, cache_dir: Path | None = None, *, now=None):
        self.provider, self.cache_dir = provider, cache_dir
        self.now = now or (lambda: datetime.now(timezone.utc))
        self._memory = {}  # Only results without a durable copy.
        self._saved = OrderedDict()
        self._saved_lock = Lock()

    def _path(self, ticker, period):
        return self.cache_dir / (sha256(f"{ticker}:{period}:close-v1".encode()).hexdigest() + ".json") if self.cache_dir else None

    def _read_history(self, key, path, version):
        pending = self._memory.get(key)
        if pending is not None and pending[0] == version:
            return pending[1]
        if path is None or isinstance(version, int):
            return None
        return self._read_saved(key, path, version)

    def _read_saved(self, key, path, version):
        with self._saved_lock:
            saved = self._saved.get(key)
            if saved is not None and saved[0] == version:
                self._saved.move_to_end(key)
                return saved[1]
        # Capture the opened document's identity. A concurrent atomic replacement
        # must not associate the parsed prices with a different file.
        with path.open('rb') as handle:
            opened = _file_version(os.fstat(handle.fileno()))
            raw = json.load(handle)
            if 'dates' not in raw or 'prices' not in raw:
                raise ValueError('Incomplete market-price history')
            raw['source'] = read_source(raw.get('source'))
            if raw['source']:
                # Older files could use the chart's later local cache time.
                raw['fetched_at'] = raw['source'].retrieved
            result = _validated_history(HistoryResult(**raw))
            if result.prices:
                check_history_unit(key[0], result.currency, result.source, listing_basis=Basis.CLOSE, normalized=True)
            if opened != version:
                # On Windows the path and handle can report different ctimes.
                # A replacement before open can also make the first stat stale.
                # Pin the current pathname revision only if it names the same
                # open file with the same size and modification timestamp.
                version = _history_version(path)
                if not isinstance(version, tuple) or version[:-1] != opened[:-1]:
                    return result
            stable = opened == _file_version(os.fstat(handle.fileno()))
        if stable:
            with self._saved_lock:
                self._saved[key] = version, result
                self._saved.move_to_end(key)
                if len(self._saved) > 32:
                    self._saved.popitem(last=False)
        return result

    def cached(self, ticker: str, period: str = "1Y", *, manual=False) -> tuple[HistoryResult, bool]:
        """Read saved history immediately, including a short failed-attempt cooldown."""
        return self._lookup(ticker, period, manual)[0]

    def _lookup(self, ticker, period, manual):
        if issue := quote_issue(ticker):
            return (HistoryResult(note=issue), False), None, None
        if not ticker or manual:
            return (HistoryResult(note="Market-price history is unavailable for this instrument."), False), None, None
        if period not in PERIODS:
            raise ValueError("Unsupported history period.")
        path = self._path(ticker, period)
        version = _history_version(path) if path else None
        try:
            reading = self._cached_value(self._read_history((ticker, period), path, version))
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            reading = HistoryResult(note='Loading market prices…'), True
        return reading, path, version

    def _cached_value(self, cached):
        if cached and cached.attempted_at and cached.status in {'stale', 'unavailable'}:
            age = self.now() - datetime.fromisoformat(cached.attempted_at)
            if timedelta(0) <= age < timedelta(seconds=60):
                return cached, False
        if cached and cached.prices:
            if cached.status != 'stale':
                age = self.now() - datetime.fromisoformat(cached.fetched_at)
                if timedelta(0) <= age < timedelta(hours=1):
                    return replace(cached, status='cached'), False
            return replace(cached, status='stale', note=REFRESH_PENDING), True
        return HistoryResult(note='Loading market prices…'), True

    def get(self, ticker: str, period: str = "1Y", *, manual=False, refresh=False) -> HistoryResult:
        (cached, due), path, version = self._lookup(ticker, period, manual)
        if not ticker or manual or quote_issue(ticker) or (not due and not refresh):
            return cached
        protect_file = False
        if not cached.prices and isinstance(version, tuple):
            # A transient sharing violation can hide a longer saved series.
            # Retry before the download so a partial response cannot displace it.
            try:
                cached, _ = self._cached_value(self._read_saved((ticker, period), path, version))
            except (ValueError, TypeError, AttributeError, KeyError):
                protect_file = True
            except OSError:
                return cached
        try:
            with fresh_request(refresh):
                result = _validated_history(self.provider.history(ticker, PERIODS[period]))
            if result.prices:
                check_history_unit(ticker, result.currency, result.source, listing_basis=Basis.CLOSE, normalized=True)
            if cached.prices:
                _check_refresh(cached, result, period, self.now())
            stamp = self.now().isoformat()
            received = result.source.retrieved if result.source else stamp
            result = replace(result, fetched_at=received, attempted_at=stamp)
        except Exception:
            note = (REFRESH_FAILED if cached.prices else
                    'Market-price history could not be loaded. Try again later.')
            result = replace(cached, status='stale' if cached.prices else 'unavailable',
                             attempted_at=self.now().isoformat(), note=note)
        if path:
            try:
                from portfolio_app.workspace.workspace_lock import workspace_lock, document_workspace
                with workspace_lock(document_workspace(path)):
                    if _history_version(path) != version:
                        latest, _ = self.cached(ticker, period)
                        # Honor replacements and deletions. A concurrent failed
                        # attempt with no prices can still accept a successful fetch.
                        if latest.prices or not latest.attempted_at or result.status != 'fresh' or not result.prices:
                            return latest
                    if protect_file and not result.prices:
                        # A failed repair cannot replace an unreadable observation.
                        # Keep the cooldown tied to this exact revision.
                        self._memory[ticker, period] = version, result
                        return result
                    path.parent.mkdir(parents=True, exist_ok=True)
                    # The original reader passes every key to HistoryResult.
                    # Keep its schema when there is no provenance to record.
                    record = vars(result).copy()
                    if result.source is None:
                        del record['source']
                    else:
                        record['source'] = asdict(result.source)
                    with staged_text(path, lambda handle: json.dump(record, handle)) as temporary:
                        temporary.replace(path)
                    self._memory.pop((ticker, period), None)
                    return result
            except OSError:
                result = replace(result, note=_notes(result.note, CACHE_ERROR))
        self._memory[ticker, period] = version, result
        return result


# Daily providers emit ISO calendar dates or timestamps with a local clock.
# Only strip a clock that is well formed. Older formats use the original parser.
_ISO_DAILY = re.compile(
    r'[0-9]{4}-[0-9]{2}-[0-9]{2}'
    r'(?:T(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](?:\.[0-9]{1,9})?'
    r'(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?)?'
)


def _trading_day(stamp):
    # Taking the provider's local date preserves the trading day across DST.
    if isinstance(stamp, datetime):
        return stamp.date()
    if isinstance(stamp, str) and _ISO_DAILY.fullmatch(stamp):
        try:
            return date.fromisoformat(stamp[:10])
        except ValueError:
            pass
    return pd.Timestamp(stamp).date()


def _trading_dates(dates):
    return pd.DatetimeIndex([_trading_day(stamp) for stamp in dates])


def convert_price_history(result, target, legs, *, signed_values=False):
    """Match positive FX rates to closes or to already aggregated signed position values."""
    if result.currency == target:
        return result
    prices = pd.Series(result.prices, index=_trading_dates(result.dates))
    inputs = [ConversionLeg.from_history(result)]
    notes = [result.note]
    if result.status == 'stale' and not result.note:
        notes.append('Using saved market prices.')
    for currency, inverse in ((result.currency, False), (target, True)):
        if currency == 'EUR':
            continue
        fx = legs.get(currency)
        if fx and CACHE_ERROR in fx.note.splitlines():
            notes.append(CACHE_ERROR)
        if fx is None or not fx.prices or fx.currency != 'EUR':
            return HistoryResult(currency=target, note=_notes(*notes, _MISSING_FX))
        if fx.status == 'stale':
            if REFRESH_FAILED in fx.note.splitlines():
                notes.append('FX refresh failed. Using saved rates.')
            elif REFRESH_PENDING in fx.note.splitlines():
                notes.append('Showing saved FX rates while refreshing.')
            else:
                notes.append('Using saved historical FX rates.')
        rates = pd.Series(fx.prices, index=_trading_dates(fx.dates))
        rates = rates.where(rates.between(0, math.inf, inclusive="neither")).reindex(prices.index)
        prices = prices / rates if inverse else prices * rates
        inputs.append(ConversionLeg.from_history(fx, FXPair(currency), inverse=inverse))
    lower = -math.inf if signed_values else 0
    prices = prices[prices.between(lower, math.inf, inclusive="neither")]
    if prices.empty:
        return HistoryResult(currency=target, note=_notes(*notes, _MISSING_FX))
    dates = prices.index.to_numpy(dtype='datetime64[s]').astype(str).tolist()
    omitted = len(prices) < len(result.prices)
    return replace(result, dates=tuple(dates), prices=tuple(prices), currency=target,
                   status='stale' if any(leg.status == 'stale' for leg in inputs) else result.status,
                   fetched_at=timestamp(leg.fetched_at for leg in inputs),
                   attempted_at=timestamp((leg.attempted_at for leg in inputs), latest=True),
                   source=converted_source(inputs, prices.index, target, omitted=omitted),
                   note=_notes(*notes, 'Dates without historical FX are omitted.' if omitted else ''))
