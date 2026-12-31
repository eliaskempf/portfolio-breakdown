"""Synthetic coverage checks across restarts of both durable history readers."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pandas as pd
import pytest

from portfolio_app.analytics.risk_data import AdjustedHistory, RiskHistoryService
from portfolio_app.market.acquisition import Provenance
from portfolio_app.market.contracts import Basis
from portfolio_app.market.history import HistoryResult, HistoryService


class Feed:
    def __init__(self):
        self.now = datetime(2026, 3, 5, tzinfo=timezone.utc)
        self.rows = [('2026-03-02', 10.), ('2026-03-03', 20.), ('2026-03-04', 30.)]
        self.currency = 'USD'
        self.publisher = 'synthetic'

    def source(self, basis):
        if self.publisher:
            return Provenance(self.publisher, 'Invented exchange', basis, self.now.isoformat())

    def history(self, ticker, period):
        days, values = zip(*self.rows)
        return HistoryResult(days, values, self.currency, 'fresh', source=self.source(Basis.CLOSE))

    def fetch(self, ticker, years):
        days, values = zip(*self.rows)
        return AdjustedHistory(pd.Series(values, index=pd.to_datetime(days)), self.currency,
                               source=self.source(Basis.ADJUSTED))

    def read(self, directory, period, *, refresh=False):
        # Reopen the cache every time. No in-memory gateway can protect this refresh.
        service = RiskHistoryService if isinstance(period, int) else HistoryService
        return service(self, directory, now=lambda: self.now).get('TEST', period, refresh=refresh)


@pytest.mark.parametrize('status', ['fresh', 'stale', 'unavailable'])
def test_unattributed_chart_keeps_the_original_saved_fields(tmp_path, status):
    feed = Feed()
    feed.publisher = None
    if status == 'stale':
        feed.read(tmp_path, '1Y')
        feed.now += timedelta(hours=2)
    if status != 'fresh':
        feed.rows.clear()
    result = feed.read(tmp_path, '1Y')
    assert result.status == status
    # Older chart readers pass this entire dictionary to the result constructor.
    raw = json.loads(next(tmp_path.glob('*.json')).read_bytes())
    assert set(raw) == {'dates', 'prices', 'currency', 'status', 'fetched_at', 'note', 'attempted_at'}
    reopened = feed.read(tmp_path, '1Y')
    assert reopened.source is None and reopened.status == ('cached' if status == 'fresh' else status)
    assert tuple(reopened.prices) == tuple(result.prices)


@pytest.mark.parametrize('period', ['Max', 3])
@pytest.mark.parametrize('change', ['last only', 'interior', 'nonfinite', 'boolean', 'currency', 'other publisher'])
def test_incomplete_or_conflicting_refresh_preserves_durable_observations(tmp_path, period, change):
    feed = Feed()
    before = feed.read(tmp_path, period)
    feed.now += timedelta(hours=2)
    if change == 'last only':
        feed.rows = feed.rows[-1:]
    elif change == 'interior':
        feed.rows.pop(1)
        feed.rows.append(('2026-03-05', 40.))
    elif change == 'nonfinite':
        feed.rows[1] = ('2026-03-03', float('nan'))
    elif change == 'boolean':
        feed.rows[1] = ('2026-03-03', True)
    elif change == 'currency':
        feed.currency = 'EUR'
    else:
        feed.publisher = 'other'
        feed.rows[1] = ('2026-03-03', 200.)
    refreshed = feed.read(tmp_path, period, refresh=True)
    reopened = feed.read(tmp_path, period)
    for result in (refreshed, reopened):
        assert result.status == 'stale'
        assert tuple(result.prices) == (10., 20., 30.)
        assert result.currency == before.currency
        assert result.source == before.source
        assert result.fetched_at == before.fetched_at


def test_failed_manual_chart_refresh_stays_stale_until_recovery(tmp_path):
    feed = Feed()
    feed.read(tmp_path, 'Max')
    earlier = feed.rows.pop(0)
    assert feed.read(tmp_path, 'Max', refresh=True).status == 'stale'
    feed.now += timedelta(seconds=61)
    service = HistoryService(feed, tmp_path, now=lambda: feed.now)
    result, due = service.cached('TEST', 'Max')
    assert result.status == 'stale' and due
    feed.rows.insert(0, earlier)
    assert service.get('TEST', 'Max').status == 'fresh'


@pytest.mark.parametrize('period', ['Max', 3])
@pytest.mark.parametrize('legacy', [False, True])
def test_corrections_and_compatible_whole_series_switches_are_accepted(tmp_path, period, legacy):
    feed = Feed()
    if legacy:
        feed.publisher = None
    before = feed.read(tmp_path, period)
    feed.now += timedelta(hours=1)
    feed.publisher = 'synthetic'
    feed.rows[0] = ('2026-03-02', 12.)
    updated = feed.read(tmp_path, period, refresh=True)
    assert updated.status == 'fresh' and tuple(updated.prices) == (12., 20., 30.)
    assert before.source is not None or legacy
    feed.publisher = 'other'
    feed.rows.append(('2026-03-05', 40.))
    updated = feed.read(tmp_path, period, refresh=True)
    assert updated.status == 'fresh' and updated.source.provider == 'other'
    assert tuple(updated.prices) == (12., 20., 30., 40.)


@pytest.mark.parametrize('period,as_of', [('1M', '2024-04-01'), ('1Y', '2025-03-01'), (1, '2025-03-15')])
def test_rolling_window_allows_leap_day_to_leave_but_retains_first_requested_day(tmp_path, period, as_of):
    feed = Feed()
    feed.now = datetime.fromisoformat(as_of).replace(tzinfo=timezone.utc) - timedelta(days=1)
    feed.rows = [('2024-02-29', 10.), ('2024-03-01', 11.), ('2024-03-04', 12.)]
    feed.read(tmp_path, period)
    feed.now += timedelta(days=1)
    feed.rows.pop(0)
    assert feed.read(tmp_path, period, refresh=True).status == 'fresh'
    feed.rows.pop(0)
    result = feed.read(tmp_path, period, refresh=True)
    assert result.status == 'stale' and tuple(result.prices) == (11., 12.)


@pytest.mark.parametrize('period', ['Max', 3])
def test_explicit_deletion_invalidates_coverage_and_allows_a_new_start(tmp_path, period):
    feed = Feed()
    feed.read(tmp_path, period)
    path, = tmp_path.glob('*.json')
    path.unlink()
    feed.rows = feed.rows[-1:]
    result = feed.read(tmp_path, period)
    assert result.status == 'fresh' and tuple(result.prices) == (30.,)


@pytest.mark.parametrize('period', ['Max', 3])
@pytest.mark.parametrize('delete', [True, False])
def test_rejected_refresh_cannot_republish_a_concurrently_invalidated_series(tmp_path, period, delete):
    class RacingFeed(Feed):
        def source(self, basis):
            path, = tmp_path.glob('*.json')
            if delete:
                path.unlink()
            else:
                other = Feed()
                other.rows[0] = ('2026-03-02', 12.)
                other.read(tmp_path, period, refresh=True)
            return super().source(basis)

    Feed().read(tmp_path, period)
    feed = RacingFeed()
    feed.rows = feed.rows[-1:]
    result = feed.read(tmp_path, period, refresh=True)
    if delete:
        assert result.status == 'unavailable'
        assert not list(tmp_path.glob('*.json'))
    else:
        assert tuple(result.prices) == (12., 20., 30.)
        assert tuple(Feed().read(tmp_path, period).prices) == (12., 20., 30.)


@pytest.mark.parametrize('period', ['Max', 3])
def test_transient_read_failure_cannot_hide_a_longer_series(tmp_path, period, monkeypatch):
    feed = Feed()
    feed.read(tmp_path, period)
    path, = tmp_path.glob('*.json')
    feed.rows = feed.rows[-1:]
    original = Path.open
    failed = False

    def intermittent(self, *args, **kwargs):
        nonlocal failed
        if self == path and not failed:
            failed = True
            raise PermissionError('Synthetic sharing violation')
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', intermittent)
    feed.read(tmp_path, period, refresh=True)
    assert failed and tuple(feed.read(tmp_path, period).prices) == (10., 20., 30.)
