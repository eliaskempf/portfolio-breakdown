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
