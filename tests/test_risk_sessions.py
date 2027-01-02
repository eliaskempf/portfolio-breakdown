"""Synthetic same-session reads, weekly cutoffs and restart evidence."""
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from portfolio_app.analytics.risk import native_future_weekly_returns, risk_analytics, weekly_returns
from portfolio_app.analytics.risk_data import AdjustedRiskReader, RiskHistoryService
from portfolio_app.market.acquisition import Coverage, Provenance, read_source
from portfolio_app.market.contracts import Basis, DailyBars
from portfolio_app.market.history import check_history_replacement
from portfolio_app.monitoring.monitoring import SeriesSpec
from portfolio_app.monitoring.monitoring_market import (
    MonitoringMarket, MonitoringProvider, monitoring_series, series_cache_key,
)


NY = 'America/New_York'
PRE = '2025-11-28T17:59:59+00:00'
POST = '2025-11-28T18:00:01+00:00'
TODAY = date(2025, 11, 29)
DATES = ['2025-11-14', '2025-11-21', '2025-11-26', '2025-11-27', '2025-11-28']


class Synthetic:
    def __init__(self, started=PRE, zone=NY, venue='NYQ', dates=DATES):
        self.started, self.venue, self.zone, self.dates = started, venue, zone, dates
        self.calls = 0

    def daily(self, request):
        self.calls += 1
        prices = pd.DataFrame({'Close': (100., 110., 115., 200., 121.)[:len(self.dates)]},
                              index=pd.to_datetime(self.dates))
        cover = Coverage(self.dates[-1], 'EUR', self.dates[0], self.dates[-1], zone=self.zone, venue=self.venue)
        stamp = (datetime.fromisoformat(self.started) + timedelta(seconds=3)).isoformat()
        source = Provenance('synthetic', 'Test', Basis.ADJUSTED, stamp, cover, started=self.started)
        return DailyBars(prices, 'EUR', self.venue, self.zone, source=source)


def test_open_half_session_does_not_authorize_earlier_price_as_weekly_close_after_restart(tmp_path):
    market = Synthetic()
    clock = [datetime.fromisoformat(POST) + timedelta(seconds=2)]

    def read():
        return RiskHistoryService(AdjustedRiskReader(market), tmp_path, now=lambda: clock[0]).get('TEST')

    result = read()
    assert result.prices.tolist() == [100., 110., 115.]  # Neither holiday nor open session.
    assert result.source.coverage.confirmed_through == '2025-11-27'
    assert result.source.coverage.last == result.source.coverage.observed == '2025-11-26'
    assert read().prices.attrs == {'confirmed_through': '2025-11-27'}
    assert market.calls == 1
    assert weekly_returns(result.prices, today=TODAY).last_valid_index() == pd.Timestamp('2025-11-21')
    market.started = POST
    clock[0] += timedelta(hours=12)
    complete = read()
    assert market.calls == 2
    assert complete.prices.tolist() == [100., 110., 115., 121.]
    assert weekly_returns(complete.prices, today=TODAY).iloc[-1] == pytest.approx(.1)
    assert read().status == 'cached' and market.calls == 2


def test_shared_ui_cache_rechecks_a_developing_week_on_saturday(tmp_path):
    from portfolio_app.analytics.risk_refresh import workspace_history_cache

    workspace = (tmp_path, 'synthetic')
    cache = workspace_history_cache(workspace)
    clock = [datetime.fromisoformat(POST) + timedelta(seconds=2)]
    cache.now = lambda: clock[0]
    market = Synthetic()

    def service():
        reader = RiskHistoryService.for_workspace(tmp_path, False, track_inputs=True,
                                                  cache=workspace_history_cache(workspace))
        assert reader.cache is cache
        reader.provider = AdjustedRiskReader(market)
        return reader

    risk = service()
    assert risk.get('TEST').source.coverage.confirmed_through == '2025-11-27'
    assert risk.inputs_current()
    clock[0] += timedelta(hours=12)
    assert not risk.inputs_current()
    market.started = POST
    assert service().get('TEST').prices.iloc[-1] == 121.
    assert service().get('TEST').status == 'cached' and market.calls == 2


def test_holiday_friday_is_closed_even_if_exchange_supplies_a_non_session_row():
    market = Synthetic('2025-07-04T17:30:00+00:00', dates=['2025-06-27', '2025-07-03', '2025-07-04'])
    result = AdjustedRiskReader(market).fetch('TEST', 3)
    assert result.prices.tolist() == [100., 110.]
    assert weekly_returns(result.prices, today='2025-07-05').iloc[-1] == pytest.approx(.1)


def test_monitoring_skips_holiday_and_rejects_an_early_report_of_the_session_end():
    bars = Synthetic().daily(None)
    bars = replace(bars, regular_end='2025-11-28T17:00:00+00:00')
    result = monitoring_series(bars, 'raw', datetime.fromisoformat(POST))
    assert result.dates == tuple(day for day in DATES if day != '2025-11-27')
    assert result.complete == (True, True, True, False)


def test_derived_currency_history_and_futures_use_earliest_confirmed_day():
    underlying = AdjustedRiskReader(Synthetic(POST)).fetch('TEST', 3)
    currency = AdjustedRiskReader(Synthetic('2025-11-29T01:00:00+00:00', venue='')).fetch('USDEUR=X', 3)
    memo = {'TEST': replace(underlying, currency='USD'), 'USDEUR=X': currency}
    converted = RiskHistoryService(None).eur('TEST', memo=memo)
    assert converted.source.coverage.confirmed_through == '2025-11-27'
    assert weekly_returns(converted.prices, today=TODAY).last_valid_index() == pd.Timestamp('2025-11-21')
    returns = native_future_weekly_returns(underlying.prices, fx=currency.prices, today=TODAY)
    assert returns.last_valid_index() == pd.Timestamp('2025-11-21')


def test_bulk_risk_cannot_carry_a_thursday_into_an_unconfirmed_week():
    days = pd.date_range(end='2025-11-28', periods=70, freq='W-FRI')
    bench = pd.Series(100 + np.arange(70) + np.sin(np.arange(70)), index=days)
    prices = bench.iloc[:-1].copy()
    prices.loc['2025-11-27'] = 250.
    prices.attrs['confirmed_through'] = '2025-11-27'
    positions = pd.DataFrame([dict(id='A', name='Test', shares=1., current_value_reporting=100.,
                                   instrument_type='equity', quote_currency='EUR')])
    result = risk_analytics(positions, {'A': prices}, bench, today=TODAY)
    assert result.observations == 68 and result.beta == pytest.approx(1.)


@pytest.mark.parametrize('day,zone', [
    ('2025-11-28T00:00:00-10:00', ''), ('2025-11-28', 'Pacific/Honolulu'),
])
def test_preceding_local_day_can_still_be_developing_at_midnight_utc(day, zone):
    stamp = '2025-11-29T01:00:00+00:00'
    source = Provenance('a', 'Test', Basis.CLOSE, stamp, Coverage(zone=zone))

    def check(prior):
        check_history_replacement([(day, 1.)], [(day, 2.)], since=date.min, old_source=prior,
                                  new_source=replace(prior, provider='b'))

    check(source)
    with pytest.raises(ValueError, match='Conflicting'):
        check(replace(source, retrieved='2025-11-29T11:00:00+00:00'))
    with pytest.raises(ValueError, match='Conflicting'):
        check(replace(source, coverage=Coverage(confirmed_through='2025-11-28')))


@pytest.mark.parametrize('change', [dict(venue='NMS'), dict(zone=''), dict(zone='Europe/Paris')])
def test_restart_rejects_loss_or_change_of_a_verified_exchange(change):
    source = Synthetic().daily(None).source
    incoming = replace(source, coverage=replace(source.coverage, **change))
    with pytest.raises(ValueError, match='venue'):
        check_history_replacement([(DATES[0], 1.)], [(DATES[0], 1.)], since=date.min,
                                  old_source=source, new_source=incoming)


@pytest.mark.parametrize('field,value', [('zone', 0), ('venue', True), ('confirmed_through', '2025-02-29'),
                                         ('confirmed_through', '20250101')])
def test_rejects_corrupt_session_evidence(field, value):
    raw = asdict(Synthetic().daily(None).source)
    raw['coverage'][field] = value
    with pytest.raises(ValueError):
        read_source(raw)


def test_late_missing_friday_is_neither_a_quote_nor_a_complete_week():
    market = Synthetic(POST, dates=DATES[:-1])
    result = AdjustedRiskReader(market).fetch('TEST', 3)
    assert result.source.coverage.confirmed_through == '2025-11-27'
    assert result.source.coverage.complete is False
    assert weekly_returns(result.prices, today=TODAY).last_valid_index() == pd.Timestamp('2025-11-21')


def test_failed_weekend_refresh_preserves_safe_cutoff_and_cooldown(tmp_path):
    clock = [datetime.fromisoformat(POST)]

    class Failing(Synthetic):
        def daily(self, request):
            if self.calls:
                self.calls += 1
                raise ValueError('Synthetic outage')
            return super().daily(request)

    market = Failing()

    def read():
        return RiskHistoryService(AdjustedRiskReader(market), tmp_path, now=lambda: clock[0]).get('TEST')

    read()
    clock[0] += timedelta(hours=12)
    result = read()
    assert result.status == 'stale' and market.calls == 2
    assert weekly_returns(result.prices, today=TODAY).last_valid_index() == pd.Timestamp('2025-11-21')
    clock[0] += timedelta(minutes=14)
    assert read().status == 'stale' and market.calls == 2
    clock[0] += timedelta(minutes=2)
    assert read().status == 'stale' and market.calls == 3


def test_legacy_cache_without_venue_keeps_bytes_but_withholds_possible_partial_week(tmp_path):
    clock = [datetime.fromisoformat(PRE)]
    service = RiskHistoryService(None, tmp_path, now=lambda: clock[0])
    entry = dict(prices=[100., 110., 130., 200.], dates=[*DATES[:3], DATES[-1]], currency='EUR')
    service.cache.get('adjusted-daily-v1:TEST:3', lambda: entry)
    path, = tmp_path.glob('*.json')
    before = path.read_bytes()
    clock[0] += timedelta(hours=12)
    result = service.get('TEST')
    assert result.prices.tolist() == [100., 110., 130.]
    assert result.source is None and path.read_bytes() == before
    assert weekly_returns(result.prices, today=TODAY).last_valid_index() == pd.Timestamp('2025-11-21')


@pytest.mark.parametrize('consumer', ['risk', 'monitoring'])
@pytest.mark.parametrize('case', ['holiday', 'lost_close', 'unknown_venue', 'wrong_zone'])
def test_legacy_calendar_repair_preserves_actual_sessions_and_uncertain_days(tmp_path, consumer, case):
    now = datetime.fromisoformat('2026-01-07T17:00:00+00:00')
    days = ['2025-12-30', '2025-12-31', '2026-01-01', '2026-01-02', '2026-01-05']
    prices = [100., 101., 101., 102., 103.]
    zone = 'UTC' if case == 'wrong_zone' else NY
    venue = '' if case == 'unknown_venue' else 'NYQ'

    class Daily:
        def daily(self, request):
            frame = pd.DataFrame({'Close': prices + [104.]}, index=pd.to_datetime([*days, '2026-01-06']))
            if case == 'lost_close':
                frame = frame.drop('2026-01-02')
            if case in ('unknown_venue', 'wrong_zone'):
                frame = frame.drop('2026-01-01')
            coverage = Coverage('2026-01-06', 'EUR', days[0], '2026-01-06', zone=zone, venue=venue)
            source = Provenance('yahoo', 'Yahoo Finance', request.basis, now.isoformat(), coverage)
            return DailyBars(frame, 'EUR', venue, zone, source=source)

    if consumer == 'risk':
        def reader():
            return RiskHistoryService(AdjustedRiskReader(Daily()), tmp_path, now=lambda: now)

        reader().cache.get('adjusted-daily-v1:TEST:3', lambda: dict(prices=prices, dates=days, currency='EUR'))

        def read(refresh):
            result = reader().get('TEST', refresh=refresh)
            return result.status == 'stale', result.prices.tolist()
    else:
        spec = SeriesSpec('TEST', currency='EUR')

        def reader():
            return MonitoringMarket(tmp_path, provider=MonitoringProvider(Daily()), now=lambda: now)

        reader().cache.get(series_cache_key(spec), lambda: dict(
            dates=days, closes=prices, complete=[True]*5, currency='EUR', timezone=zone,
            fetched_at=now.isoformat(), quality='valid',
        ))

        def read(refresh):
            result = reader().get(spec, refresh=refresh)
            return result.quality == 'stale', list(result.closes)

    for refresh in (True, False, True):
        if case == 'holiday':
            assert read(refresh) == (False, [100., 101., 102., 103., 104.])
        else:
            assert read(refresh) == (True, prices)
