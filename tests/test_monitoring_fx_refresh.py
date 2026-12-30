"""Synthetic alarm and cost histories after losing the in-memory gateway."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.market.acquisition import Gateway
from portfolio_app.market.contracts import DailyBars
from portfolio_app.market.fx import HistoricalFX, PurchaseRates
from portfolio_app.market.service import Market
from portfolio_app.monitoring.monitoring import Rule, SeriesSpec, evaluate_series
from portfolio_app.monitoring.monitoring_market import MonitoringMarket, MonitoringProvider


NOW = datetime(2026, 3, 5, 12, tzinfo=timezone.utc)
DAYS = ('2026-03-02', '2026-03-03', '2026-03-04')
SPEC = SeriesSpec('SYNTHETIC')


def market(values, days=DAYS, **kwargs):
    def daily(request):
        frame = pd.DataFrame({'Close': values, 'Adj Close': values}, index=pd.to_datetime(days))
        bars = DailyBars(frame, 'EUR', zone='UTC', instrument=request.instrument, basis=request.basis)
        return replace(bars, **kwargs)

    return Market(gateway=Gateway(now=lambda: NOW), adapters={'yahoo': SimpleNamespace(daily=daily)})


def monitoring(path, *args, **kwargs):
    provider = MonitoringProvider(market(*args, **kwargs))
    return MonitoringMarket(path, provider=provider, now=lambda: NOW)


@pytest.mark.parametrize('basis', ['close', 'adjusted'])
def test_missing_session_cannot_trigger_an_alarm_after_restart(tmp_path, basis):
    spec = replace(SPEC, basis=basis)
    rule = Rule('sma', 'Synthetic rule', series=spec, window=2)
    original = monitoring(tmp_path, [100., 80., 90.]).get(spec)
    assert evaluate_series(rule, original, now=NOW).condition == 'normal'
    # Losing 80 would change the reference from 85 to 95 and trigger a false alert.
    result = monitoring(tmp_path, [100., 90.], DAYS[::2]).get(spec, refresh=True)
    reopened = monitoring(tmp_path, []).get(spec)
    for series in (result, reopened):
        assert series.closes == original.closes and series.source == original.source
        evaluation = evaluate_series(rule, series, now=NOW)
        assert evaluation.quality == 'stale' and evaluation.value is None
    correction = monitoring(tmp_path, [100., 81., 90.]).get(spec, refresh=True)
    assert correction.quality == 'valid' and correction.closes[1] == 81.


@pytest.mark.parametrize('change', [dict(currency='USD'), dict(zone='Europe/London'),
                                    dict(price_time=NOW - timedelta(minutes=10)),
                                    dict(price_time=NOW + timedelta(hours=2))])
def test_known_currency_zone_and_intraday_timestamp_are_protected(tmp_path, change):
    original = monitoring(tmp_path, [100., 80., 90.], price=95., price_time=NOW).get(SPEC)
    options = dict(price=70., price_time=NOW)
    options.update(change)
    result = monitoring(tmp_path, [100., 80., 90.], **options).get(SPEC, refresh=True)
    assert result.quality == 'stale' and result.quote == original.quote == 95.
    assert result.quote_at == original.quote_at


def test_new_source_cannot_change_existing_completed_values(tmp_path):
    spec = replace(SPEC, source='')
    original = monitoring(tmp_path, [100., 80., 90.]).get(spec)
    other_source = replace(original.source, provider='other', origin='Invented exchange')
    other = replace(original, closes=(100., 75., 90.), source=other_source)
    reader = MonitoringMarket(tmp_path, provider=SimpleNamespace(fetch=lambda *a, **k: other), now=lambda: NOW)
    stale = reader.get(spec, refresh=True)
    assert stale.quality == 'stale' and stale.source == original.source
    other = replace(other, closes=original.closes)
    assert reader.get(spec, refresh=True) == other


def test_monitoring_preserves_a_concurrent_correction_during_a_failed_fetch(tmp_path):
    monitoring(tmp_path, [100., 80., 90.]).get(SPEC)

    def delayed(*args, **kwargs):
        monitoring(tmp_path, [100., 81., 90.]).get(SPEC, refresh=True)
        raise TimeoutError

    reader = MonitoringMarket(tmp_path, provider=SimpleNamespace(fetch=delayed), now=lambda: NOW)
    result = reader.get(SPEC, refresh=True)
    assert result.quality == 'valid' and result.closes[1] == 81.
    assert monitoring(tmp_path, []).get(SPEC) == result


def purchase(path, values, days):
    lookup = HistoricalFX(PurchaseRates(market(values, days)), path)
    lookup.cache.now = lambda: NOW
    return lookup


def test_older_purchase_fx_cannot_replace_better_evidence_across_restarts(tmp_path):
    args = 'USD', 'EUR', DAYS[-1]
    saved = purchase(tmp_path, [.9, .8], DAYS[1:]).get(*args)
    assert saved.observed_on == DAYS[-1] and saved.rate == .8
    result = purchase(tmp_path, [.9], DAYS[1:2]).get(*args, refresh=True)
    assert result.note and replace(result, note='') == saved
    assert purchase(tmp_path, [], []).cached(*args) == (result, False)
    corrected = purchase(tmp_path, [.81], DAYS[-1:]).get(*args, refresh=True)
    assert not corrected.note and corrected.rate == .81


def test_legacy_provisional_purchase_fx_does_not_block_completed_prior_day(tmp_path):
    lookup = purchase(tmp_path, [.9], DAYS[1:2])
    lookup.cache.now = lambda: NOW - timedelta(days=1)
    lookup.cache.get('purchase-fx-v1:USD:EUR:' + DAYS[-1], lambda: dict(rate=.8, observed_on=DAYS[-1]))
    result = purchase(tmp_path, [.9], DAYS[1:2]).get('USD', 'EUR', DAYS[-1])
    assert result.observed_on == DAYS[1] and result.rate == .9 and not result.note
