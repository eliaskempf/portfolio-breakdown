"""Read-only reuse of matching index history for futures charts."""
from bisect import bisect_left
from dataclasses import replace
from datetime import date, datetime
from functools import lru_cache
import math

from portfolio_app.analytics.analytics_cache import AnalyticsCache
from portfolio_app.market.history import HistoryResult, HistoryService, MSCI_ACCESS_DENIED, PERIODS
from portfolio_app.market.msci_history import SYMBOLS, history_start


@lru_cache(maxsize=16)
def _monitoring_levels(directory, key, currency, version):
    """Validate once per workspace and file revision. Never refresh a monitoring rule."""
    try:
        entry, _ = AnalyticsCache(directory).cached(key)
        raw = entry.data
        if not raw or raw.get('proxy_ticker') or raw['quality'] != 'valid' or raw['currency'] != currency:
            return None
        dates, levels, complete = map(tuple, (raw['dates'], raw['closes'], raw['complete']))
        if not dates or not len(dates) == len(levels) == len(complete):
            return None
        previous = ''
        for day, level, closed in zip(dates, levels, complete):
            if (closed is not True or day <= previous or date.fromisoformat(day).isoformat() != day
                    or isinstance(level, bool) or not math.isfinite(level) or level <= 0):
                return None
            previous = day
        if dates[-1] > datetime.fromisoformat(entry.fetched_at).date().isoformat():
            return None
        return HistoryResult(dates, levels, currency, 'stale', entry.fetched_at)
    except (ValueError, KeyError, TypeError, OverflowError, AttributeError):
        return None


def _saved_index(directory, ticker):
    from portfolio_app.monitoring.monitoring import SeriesSpec
    from portfolio_app.monitoring.monitoring_catalog import BENCHMARKS
    from portfolio_app.monitoring.monitoring_market import series_cache_key

    ref = BENCHMARKS[ticker]
    key = series_cache_key(SeriesSpec(ticker, ref.name, ref.currency, 'close', ref.source, ref.convention))
    cache = AnalyticsCache(directory)
    version = cache.disk_revision(key)
    return _monitoring_levels(directory, key, ref.currency, version)


class ReferenceHistoryService(HistoryService):
    """Supplement a failed or pending chart read without writing into either cache."""
    def cached(self, ticker, period='1Y', *, manual=False):
        result, due = super().cached(ticker, period, manual=manual)
        if (manual or ticker not in SYMBOLS or not self.cache_dir
                or result.status in {'fresh', 'cached'}):
            return result, due

        # A denial applies to the index endpoint across chart periods. An explicit
        # retry remains available. A later successful fetch restores normal polling.
        read_period = super().cached
        attempts = {item: result if item == period else read_period(ticker, item)[0] for item in PERIODS}
        denied = max((item.attempted_at for item in attempts.values()
                      if item.note == MSCI_ACCESS_DENIED), default='')
        if denied and denied >= max(item.fetched_at for item in attempts.values()):
            result = replace(result, note=MSCI_ACCESS_DENIED)
            due = False

        # Use a single snapshot. A shorter chart must never displace a longer
        # requested period. Prefer the latest close, then the best coverage.
        end = self.now().date()
        start = history_start(end, PERIODS[period]).isoformat()
        candidates = [_saved_index(self.cache_dir.parent / 'monitoring', ticker)]
        periods = list(PERIODS)
        candidates.extend(attempts[item] for item in periods[periods.index(period)+1:])
        for saved in candidates:
            if (not saved or saved.currency != SYMBOLS[ticker] or not saved.dates
                    or not start <= saved.dates[-1] <= end.isoformat()):
                continue
            offset = bisect_left(saved.dates, start)
            if result.dates and (saved.dates[-1], len(saved.dates)-offset) <= (result.dates[-1], len(result.dates)):
                continue
            result = replace(result, dates=saved.dates[offset:], prices=saved.prices[offset:],
                             currency=saved.currency, status='stale', fetched_at=saved.fetched_at)
        return result, due
