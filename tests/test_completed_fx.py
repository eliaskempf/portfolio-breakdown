"""Only closed FX dates may become dated historical evidence."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.market.acquisition import Provenance, refresh_requested
from portfolio_app.market.contracts import Basis, DailyBars
from portfolio_app.market.fx import HistoricalFX, PurchaseRates
from portfolio_app.performance import personal_market
from portfolio_app.performance.cost_basis import component, freeze_historical


NOW = datetime(2026, 3, 10, 14, tzinfo=timezone.utc)
DAY = NOW.date().isoformat()
KEY = 'purchase-fx-v1:USD:EUR:' + DAY


def history(now, *, zone='UTC', started=None, close=.98):
    index = pd.to_datetime(['2026-03-09', DAY]).tz_localize(zone)
    frame = pd.DataFrame({'Close': [.87, close]}, index=index)
    source = Provenance('synthetic', 'Test FX', Basis.FX, now.isoformat(),
                        started=(started or now).isoformat())
    return DailyBars(frame, 'EUR', source=source)


@pytest.mark.parametrize('zone,now,started', [
    ('UTC', NOW, NOW),
    ('Asia/Tokyo', NOW.replace(hour=21), NOW),
    ('America/New_York', NOW + timedelta(hours=12), NOW + timedelta(hours=11)),
    ('UTC', NOW + timedelta(days=1), NOW),
])
def test_open_date_does_not_enter_costs_or_personal_close_store(monkeypatch, zone, now, started):
    bars = history(now, zone=zone, started=started)
    market = SimpleNamespace(daily=lambda request: bars)
    monkeypatch.setattr(personal_market, 'current_market', lambda factory: market)
    rates = PurchaseRates(market).fetch('USD', '2026-03-03', '2026-03-11')
    assert rates.tolist() == [.87]
    rows = personal_market.fetch_fx('USD', 'EUR', '2026-03-03', DAY)
    assert len(rows) == 1 and rows[0].date == '2026-03-09'


def test_prior_completed_rate_renews_after_midnight_without_changing_user_evidence(tmp_path):
    now = NOW
    calls = []

    def daily(request):
        calls.append(refresh_requested())
        return history(now)

    def reader():
        lookup = HistoricalFX(PurchaseRates(SimpleNamespace(daily=daily)), tmp_path)
        lookup.cache.now = lambda: now
        return lookup

    lookup = reader()
    assert lookup.get('USD', 'EUR', DAY).rate == .87
    assert not lookup.cached('USD', 'EUR', DAY)[1]
    approved = freeze_historical([component(1, 100, 'USD', DAY)], 'EUR', lookup)
    now += timedelta(days=1)
    restarted = reader()
    assert restarted.cached('USD', 'EUR', DAY)[1]
    assert restarted.get('USD', 'EUR', DAY).rate == .98
    assert freeze_historical(approved, 'EUR', restarted) == approved
    assert approved[0]['conversions']['EUR']['observed_on'] == '2026-03-09'
    assert not restarted.cached('USD', 'EUR', DAY)[1]
    assert calls == [False, True]


@pytest.mark.parametrize('delay', [timedelta(hours=1), timedelta(days=35)])
def test_missing_weekday_is_checked_again_after_restart_without_repricing_a_saved_cost(tmp_path, delay):
    wall = NOW + timedelta(days=1)
    calls = []

    def fetch(currency, start, end):
        calls.append(refresh_requested())
        if len(calls) == 1:
            return pd.Series([.85], index=pd.to_datetime(['2026-03-09']))
        return pd.Series([.85, .89], index=pd.to_datetime(['2026-03-09', DAY]))

    def reader():
        service = HistoricalFX(SimpleNamespace(fetch=fetch), tmp_path)
        service.cache.now = lambda: wall
        return service

    saved = freeze_historical([component(1, 100, 'USD', DAY)], 'EUR', reader())
    assert saved[0]['conversions']['EUR']['observed_on'] == '2026-03-09'
    assert reader().get('USD', 'EUR', DAY).rate == .85
    wall += delay
    assert reader().cached('USD', 'EUR', DAY)[1]
    assert reader().get('USD', 'EUR', DAY).rate == .89
    wall += timedelta(days=35)
    assert not reader().cached('USD', 'EUR', DAY)[1]
    assert freeze_historical(saved, 'EUR', reader()) == saved
    assert calls == [False, True]


@pytest.mark.parametrize('event,observation', [
    ('2026-03-08', '2026-03-06'), ('2026-01-01', '2025-12-31'),
])
def test_a_known_fx_closure_does_not_schedule_a_missing_weekday_retry(tmp_path, event, observation):
    wall = datetime.fromisoformat(event + 'T09:00:00+00:00') + timedelta(days=1)
    lookup = HistoricalFX(SimpleNamespace(), tmp_path)
    lookup.cache.now = lambda: wall
    key = 'purchase-fx-v1:USD:EUR:' + event
    lookup.cache.get(key, lambda: dict(rate=.87, observed_on=observation))
    wall += timedelta(days=1)
    result, due = lookup.cached('USD', 'EUR', event)
    assert not due and result.rate == .87


def test_a_delayed_weekday_has_bounded_retries_and_respects_the_failure_cooldown(tmp_path):
    wall = NOW + timedelta(days=1)
    lookup = HistoricalFX(SimpleNamespace(), tmp_path)
    lookup.cache.now = lambda: wall
    lookup.cache.get(KEY, lambda: dict(rate=.87, observed_on='2026-03-09'))
    wall += timedelta(minutes=59)
    assert not lookup.cached('USD', 'EUR', DAY)[1]
    wall += timedelta(minutes=1)
    assert lookup.cached('USD', 'EUR', DAY)[1]
    failed = lookup.get('USD', 'EUR', DAY)
    assert failed.note and failed.rate == .87
    wall += timedelta(minutes=14)
    assert not lookup.cached('USD', 'EUR', DAY)[1]
    wall += timedelta(minutes=1)
    assert lookup.cached('USD', 'EUR', DAY)[1]
    wall += timedelta(days=8)
    lookup.provider = SimpleNamespace(fetch=lambda *_: pd.Series([.87], index=pd.to_datetime(['2026-03-09'])))
    assert lookup.get('USD', 'EUR', DAY).rate == .87
    wall += timedelta(days=30)
    assert not lookup.cached('USD', 'EUR', DAY)[1]


def test_legacy_same_day_value_is_rejected_even_during_an_outage(tmp_path):
    lookup = HistoricalFX(SimpleNamespace(), tmp_path)
    lookup.cache.now = lambda: NOW
    lookup.cache.get(KEY, lambda: dict(rate=.77, observed_on=DAY))
    lookup.cache.now = lambda: NOW + timedelta(days=1)
    assert lookup.cached('USD', 'EUR', DAY)[1]
    assert lookup.get('USD', 'EUR', DAY).rate is None
    cached, due = lookup.cached('USD', 'EUR', DAY)
    assert cached.rate is None and not due
    lookup.provider = PurchaseRates(SimpleNamespace(daily=lambda request: history(NOW + timedelta(days=1))))
    assert lookup.get('USD', 'EUR', DAY, refresh=True).rate == .98


def test_local_source_day_protects_a_naive_fx_index():
    from dataclasses import replace
    when = NOW + timedelta(hours=12)
    bars = replace(history(when, zone=None), zone='America/New_York')
    rates = PurchaseRates(SimpleNamespace(daily=lambda request: bars)).fetch('USD', '2026-03-03', '2026-03-11')
    assert rates.tolist() == [.87]


def test_cross_provider_switch_requires_agreement_of_both_legs_after_restart(tmp_path):
    def conversion(provider, usd, cad):
        def fetch(currency, start, end):
            values = pd.Series([usd if currency == 'USD' else cad], index=pd.to_datetime([DAY]))
            values.attrs['source'] = Provenance(provider, 'Synthetic quotes', Basis.FX, NOW.isoformat())
            return values
        reader = HistoricalFX(SimpleNamespace(fetch=fetch), tmp_path)
        reader.cache.now = lambda: NOW + timedelta(days=1)
        return reader.get('USD', 'CAD', DAY, refresh=True)

    original = conversion('first', .8, .4)
    assert original.rate == 2 and 'first' in original.source
    # A numerically identical ratio can mask two changed inputs.
    failed = conversion('second', .9, .45)
    assert failed.note and failed.source == original.source
    consistent = conversion('second', .8, .4)
    assert not consistent.note and 'second' in consistent.source
    assert conversion('second', .9, .4).rate == 2.25
