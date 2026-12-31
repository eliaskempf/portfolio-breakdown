"""Checks across fresh service readers of the same synthetic workspace."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.analytics.fundamentals import Fundamentals, FundamentalsService, Metric
from portfolio_app.analytics.risk_data import AdjustedHistory, RiskHistoryService
from portfolio_app.exposure import contribution_market
from portfolio_app.market.acquisition import Coverage, Provenance
from portfolio_app.market.contracts import Basis, DailyBars, ListingDetails
from portfolio_app.market.fx import HistoricalFX
from portfolio_app.market.history import HistoryResult, HistoryService
from portfolio_app.monitoring.monitoring import MarketSeries, SeriesSpec
from portfolio_app.monitoring.monitoring_market import MonitoringMarket

DAYS = ('2026-03-02', '2026-03-03', '2026-03-04')
NOW = datetime.fromisoformat('2026-03-05T09:00:00+00:00')


def stamp(minute):
    return (NOW + timedelta(minutes=minute)).isoformat()


def delivery(basis, minute, *, feed='first', received=50):
    if minute is None:
        raise OSError('Synthetic outage')
    return Provenance(feed, 'Synthetic feed', basis, stamp(received),
                      Coverage(DAYS[-1], 'EUR', DAYS[0], DAYS[-1], True,
                               venue='NYQ', zone='America/New_York', confirmed_through=DAYS[-1]),
                      started=stamp(minute))


def fetch_service(folder, consumer, phase, minute, value, monkeypatch, *, profile=50):
    now = lambda: NOW + timedelta(minutes=55 + phase)
    prices = (100., 110., value)
    dates = pd.to_datetime(DAYS)

    def source(basis):
        return delivery(basis, minute, received=50 + phase)

    if consumer == 'chart':
        def history(*_):
            return HistoryResult(DAYS, prices, 'EUR', 'fresh', source=source(Basis.CLOSE))
        chart = HistoryService(SimpleNamespace(history=history), folder, now=now).get('SYN', refresh=True)
        return chart.prices[-1]

    if consumer == 'risk':
        def risk(*_):
            return AdjustedHistory(pd.Series(prices, index=dates), 'EUR', source=source(Basis.ADJUSTED))
        series = RiskHistoryService(SimpleNamespace(fetch=risk), folder, now=now).get('SYN', refresh=True)
        return series.prices.iloc[-1]

    if consumer == 'monitoring':
        def monitor(*_, **kwargs):
            return MarketSeries(DAYS, prices, (True,) * 3, 'EUR', stamp(50 + phase), quality='valid',
                                timezone='America/New_York', source=source(Basis.ACTIONS))
        reader = MonitoringMarket(folder, provider=SimpleNamespace(fetch=monitor), now=now)
        return reader.get(SeriesSpec('SYN', source=''), refresh=True).closes[-1]

    if consumer == 'contribution':
        def bars(*_):
            frame = pd.DataFrame({'Close': prices, 'Adj Close': prices, 'Stock Splits': 0.}, index=dates)
            return DailyBars(frame, 'EUR', venue='NYQ', zone='America/New_York', source=source(Basis.ACTIONS))
        monkeypatch.setattr(contribution_market, 'utc_now', now)
        reader = contribution_market.ContributionMarket(folder, 'EUR', start=date(2025, 12, 1))
        reader.market = SimpleNamespace(daily=bars)
        reader.cache.now = now
        # Force the normal successful-entry TTL to expire. Keep the error cooldown.
        cached = reader.cache.cached
        reader.cache.cached = lambda key, **kw: cached(key, **dict(kw, ttl=timedelta(0)))
        history, days = reader._series('SYN')
        assert history['prices'][days[-1]][0] == history['prices'][days[-1]][1]
        return history['prices'][days[-1]][0]

    assert consumer == 'fundamentals'
    def fetch(*_):
        fields = {'trailing_pe': Metric(value, delivery='profile')}
        listing = ListingDetails(kind='equity', currency='EUR', profile_retrieved=stamp(profile))
        return Fundamentals('SYN', 'equity', fields, source=source('profile'), listing=listing)
    result = FundamentalsService(SimpleNamespace(fetch=fetch), folder, now=now).get('SYN', refresh=True)
    return result.metrics['trailing_pe'].value


@pytest.mark.parametrize('consumer', ['chart', 'risk', 'monitoring', 'contribution', 'fundamentals'])
@pytest.mark.parametrize('starts,expected', [
    ((20, None, 10), 120.), ((20, 0, 10), 120.), ((0, 20, 10), 120.), ((20, 30, 40), 105.),
])
def test_late_or_failed_refresh_cannot_lower_the_timestamp_of_a_matching_observation(
        tmp_path, consumer, starts, expected, monkeypatch):
    values = [fetch_service(tmp_path, consumer, i, start, 120. if i < 2 else 105., monkeypatch)
              for i, start in enumerate(starts)]
    assert values == [120., 120., expected]


def test_fresh_fund_operation_cannot_renew_older_profile_metrics(tmp_path, monkeypatch):
    values = [fetch_service(tmp_path, 'fundamentals', phase, 10 + phase, value, monkeypatch, profile=profile)
              for phase, (value, profile) in enumerate([(120., 49), (105., 42), (108., 51)])]
    assert values == [120., 120., 108.]


def purchase_rate(folder, minute, numerator, denominator, *, target='GBP', prior=None):
    def fetch(currency, *_):
        acquired = minute if currency == 'USD' else prior
        amount = numerator if currency == 'USD' else denominator
        rows = pd.Series([amount], index=pd.to_datetime([DAYS[-1]]))
        if acquired != 'legacy':
            rows.attrs['source'] = delivery(Basis.FX, acquired)
        return rows
    lookup = HistoricalFX(SimpleNamespace(fetch=fetch), folder)
    lookup.cache.now = lambda: NOW + timedelta(minutes=55)
    return lookup.get('USD', target, DAYS[-1], refresh=True)


@pytest.mark.parametrize('target', ['GBP', 'EUR'])
@pytest.mark.parametrize('older', ['numerator', 'denominator', 'both', 'missing'])
def test_purchase_fx_checks_each_non_identity_leg_on_its_own(tmp_path, target, older):
    first = purchase_rate(tmp_path, 20, 1.2, 1., target=target, prior=20)
    early = 0 if older in {'numerator', 'both'} else 'legacy' if older == 'missing' else 30
    other = 0 if older in {'denominator', 'both'} else 30
    replay = purchase_rate(tmp_path, early, 1.2, 1., target=target, prior=other)
    assert first.rate == replay.rate == 1.2
    assert bool(replay.note) == (target != 'EUR' or older != 'denominator')
    intervening = purchase_rate(tmp_path, 10, 1.05, .95, target=target, prior=10)
    assert intervening.rate == 1.2 and intervening.note
    newer = purchase_rate(tmp_path, 40, 1.05, .95, target=target, prior=40)
    assert newer.rate == 1.05 / (.95 if target == 'GBP' else 1.) and not newer.note
