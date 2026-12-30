"""Synthetic evidence, provider pinning and alert histories across restarts."""
from dataclasses import asdict, replace
from datetime import timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.market.acquisition import Capability, Coverage, Failure, Provenance, Source
from portfolio_app.market.contracts import Basis, DailyBars
from portfolio_app.market.service import Market
from portfolio_app.monitoring.monitoring import Evaluation, evaluate_series
from portfolio_app.monitoring.monitoring_market import (
    MonitoringMarket, MonitoringProvider, SyntheticMonitoringProvider, select_series, series_cache_key,
)
from portfolio_app.monitoring.monitoring_service import MonitoringService
from portfolio_app.monitoring.monitoring_store import (
    load_monitoring, mark_events, record_evaluations, save_rule,
)
from test_index_sources import WORLD
from test_monitoring import NOW, history, rule
from test_monitoring_service import account_workspace


YAHOO = Provenance('yahoo', 'Yahoo Finance', Basis.ACTIONS, NOW.isoformat(), Coverage(currency='EUR'))
OTHER = replace(YAHOO, provider='alternate', origin='Invented exchange', fallback=Failure.MISSING)
DATES = ('2026-10-02', '2026-10-05', '2026-10-06', '2026-10-07', '2026-10-08', '2026-10-09')


def test_gateway_respects_saved_listing_provider_and_adjusted_basis(tmp_path):
    calls = []

    def selected(request):
        calls.append(request)
        frame = pd.DataFrame({'Close': [100., 110., 120.], 'Adj Close': [50., 55., 120.]},
                             index=pd.to_datetime(DATES[-3:]))
        return DailyBars(frame, 'EUR', zone='UTC', instrument=request.instrument, basis=request.basis)

    def unexpected(request):
        pytest.fail('A different provider received a pinned query')

    gateway = Market(adapters={'other': SimpleNamespace(daily=unexpected),
                               'alternate': SimpleNamespace(daily=selected)},
                     priorities={Capability.MONITOR: (Source('other', 'Other'), Source('alternate', 'Listing'))})
    market = MonitoringMarket(tmp_path, provider=MonitoringProvider(gateway), now=lambda: NOW)
    spec = replace(rule().series, source='alternate', basis='adjusted')
    series = market.get(spec)
    assert series.closes == (50., 55., 120.)
    assert (series.source.provider, series.source.origin) == ('alternate', 'Listing')
    request, = calls
    assert request.instrument == spec.symbol and request.currency == spec.currency
    assert request.include_session and 'Adj Close' in request.required
    assert market.get(replace(spec, source='manual')).quality == 'unavailable'
    assert len(calls) == 1


def test_pin_reaches_provider_and_conflicting_refresh_preserves_cache(tmp_path):
    spec = replace(rule().series, source='alternate')
    bars = SimpleNamespace(frame=pd.DataFrame({'Close': [100., 100., 70.]}, index=pd.to_datetime(DATES[-3:])),
                           currency='EUR', zone='UTC', regular_end=None, price=None, price_time=None, source=OTHER)
    calls = []

    def daily(request):
        calls.append(request.pin)
        return bars

    provider = MonitoringProvider(SimpleNamespace(daily=daily))
    market = MonitoringMarket(tmp_path, provider=provider, now=lambda: NOW)
    first = market.get(spec)
    assert first.source == OTHER and first.quality == 'valid'
    assert MonitoringMarket(tmp_path, provider=provider, now=lambda: NOW).get(spec) == first
    assert calls == ['alternate']
    for rejected in (None, YAHOO, replace(OTHER, origin='')):
        bars.source = rejected
        stale = market.get(spec, refresh=True)
        assert stale.source == OTHER and stale.quality == 'stale'
        assert stale.closes == first.closes
    bars.source = OTHER
    bars.instrument = 'OTHER'
    assert market.get(spec, refresh=True).quality == 'stale'
    bars.instrument, bars.currency = spec.symbol, 'USD'
    assert market.get(spec, refresh=True).quality == 'stale'


def test_cached_source_must_match_pin_and_legacy_evidence_survives(tmp_path):
    market = MonitoringMarket(tmp_path, now=lambda: NOW)
    spec = rule().series
    legacy = asdict(history())
    del legacy['source'], legacy['proxy_ticker']
    key = series_cache_key(spec)
    market.cache.get(key, lambda: legacy)
    path = market.cache._path(key)
    original = path.read_bytes()
    assert market.get(spec).source.provider == 'yahoo'
    assert path.read_bytes() == original
    market.cache.get(key, lambda: dict(legacy, source=asdict(OTHER)), refresh=True)
    assert market.get(spec).quality == 'unavailable'
    manual = replace(spec, source='manual')
    market.cache.get(series_cache_key(manual), lambda: legacy)
    assert market.get(manual).quality == 'unavailable'


def test_pinned_rule_cannot_resolve_from_a_different_provider(tmp_path):
    saved = rule()
    save_rule(tmp_path, saved)
    service = MonitoringService(tmp_path, now=lambda: NOW)
    series = history((100., 100., 70.), source=YAHOO)
    service.market.get = lambda *a, **k: series
    service.evaluate()
    original, = load_monitoring(tmp_path)[0]['events']
    assert original['evaluation']['inputs']['provider'] == 'yahoo'
    assert original['evaluation']['inputs']['origin'] == 'Yahoo Finance'
    series = history(source=OTHER)
    service.evaluate()
    doc, _ = load_monitoring(tmp_path)
    state = doc['states'][saved.id]
    assert state['quality'] == 'unavailable' and state['condition'] == 'triggered'
    assert state['last_valid'] == original['evaluation']
    assert doc['events'] == [original]


@pytest.mark.parametrize('replacement', [OTHER, replace(YAHOO, origin='Different publisher')])
def test_switch_skips_catchup_and_maintains_one_episode_until_recovery(tmp_path, replacement):
    saved = replace(rule(), series=replace(rule().series, source=''))
    save_rule(tmp_path, saved)
    service = MonitoringService(tmp_path, now=lambda: NOW)
    series = history((100., 100., 70.), DATES[:3], source=YAHOO)
    service.market.get = lambda *a, **k: series
    service.evaluate()
    first, = load_monitoring(tmp_path)[0]['events']
    mark_events(tmp_path, [first['id']], acknowledge=True)
    series = history((100., 100., 110.), DATES[:3], source=replacement)
    service.evaluate()
    state = load_monitoring(tmp_path)[0]['states'][saved.id]
    assert state['quality'] == 'stale' and state['last_valid'] == first['evaluation']
    # The intervening normal close would wrongly rearm a triggered rule.
    series = history((100., 100., 70., 120., 60.), DATES[:5], source=replacement)
    service.evaluate()
    series = replace(series, source=replace(replacement, retrieved=(NOW+timedelta(minutes=1)).isoformat()))
    service.evaluate(refresh=True)
    doc, _ = load_monitoring(tmp_path)
    event, = doc['events']
    assert event['acknowledged'] and not event['resolved'] and event['id'] == first['id']
    assert len(doc['observations']) == 3 and not any(o['recovered'] for o in doc['observations'])
    # A subsequent gap on the same route can again recover a normal close.
    series = history((120., 60., 130., 60.), (*DATES[3:], '2026-10-12'), source=replacement)
    service.evaluate()
    doc, _ = load_monitoring(tmp_path)
    first, second = doc['events']
    assert first['resolved'] and first['episode'] != second['episode']
    assert second['evaluation']['inputs']['provider'] == replacement.provider
    assert doc['observations'][-2]['recovered']


@pytest.mark.parametrize('mode', ['auto', 'etf'])
def test_authorized_proxy_change_does_not_replay_the_old_listing(tmp_path, mode):
    saved = replace(rule(), series=WORLD, source_mode=mode)
    save_rule(tmp_path, saved)
    old = Evaluation(DATES[2], 0., inputs={'currency': 'EUR', 'basis': 'close', 'proxy_ticker': 'OLD'})
    record_evaluations(tmp_path, saved, [old], now=NOW)
    service = MonitoringService(tmp_path, now=lambda: NOW)
    calls = []

    def fetch(spec, **kwargs):
        calls.append((spec.symbol, spec.provider_pin))
        return history((100., 100., 100., 70., 100., 120.), DATES, source=YAHOO)

    service.market.get = fetch
    service.evaluate()
    doc, _ = load_monitoring(tmp_path)
    assert not doc['events'] and len(doc['observations']) == 2
    assert doc['states'][saved.id]['last_valid']['inputs']['proxy_ticker'] == 'EUNL.DE'
    assert select_series(replace(WORLD, source='manual'), fetch, mode=mode).quality == 'unavailable'
    assert calls == [('EUNL.DE', 'yahoo'), ('EUNL.DE', 'manual')]


def test_intraday_and_synthetic_sources_are_identified_without_guessing():
    intraday = rule(cadence='intraday')
    synthetic = SyntheticMonitoringProvider().fetch(intraday.series, now=NOW)
    assert evaluate_series(intraday, synthetic, now=NOW).inputs['provider'] == 'synthetic'
    legacy = history(quote=90., quote_at=NOW.isoformat())
    assert 'provider' not in evaluate_series(intraday, legacy, now=NOW).inputs
    manual = replace(intraday, series=replace(intraday.series, source='manual'))
    assert evaluate_series(manual, legacy, now=NOW).quality == 'unavailable'
    assert evaluate_series(manual, replace(legacy, source=YAHOO), now=NOW).quality == 'unavailable'


def test_legacy_yahoo_closes_recover_without_rewriting_history(tmp_path):
    saved = rule()
    save_rule(tmp_path, saved)
    old = Evaluation(DATES[2], 0., inputs={'currency': 'EUR', 'basis': 'close'})
    record_evaluations(tmp_path, saved, [old], now=NOW)
    service = MonitoringService(tmp_path, now=lambda: NOW)
    service.market.get = lambda *a, **k: history((100., 100., 100., 70., 100., 120.), DATES, source=YAHOO)
    service.evaluate()
    doc, _ = load_monitoring(tmp_path)
    assert doc['observations'][0]['evaluation'] == asdict(old)
    event, = doc['events']
    assert event['resolved'] and event['recovered']
    assert event['evaluation']['inputs']['provider'] == 'yahoo'


@pytest.mark.parametrize('manual', [True, False])
def test_account_evidence_uses_only_the_actual_valuation_source(tmp_path, manual):
    saved = account_workspace(tmp_path, manual=manual)
    service = MonitoringService(tmp_path, now=lambda: NOW)
    calls = []

    def fetch(spec, **kwargs):
        calls.append(spec.symbol)
        return history(quote=100., quote_at=NOW.isoformat(), source=YAHOO)

    service.market.get = fetch
    service.evaluate()
    service.evaluate()
    doc, _ = load_monitoring(tmp_path)
    assert calls == ([] if manual else ['INVENTED'])
    event, = doc['events']
    assert doc['states'][saved.id]['quality'] == 'valid'
    expected = dict(provider='manual', origin='Manual') if manual else dict(provider='yahoo', origin='Yahoo Finance')
    assert event['evaluation']['inputs']['price_sources'] == {'security': expected}
    assert len(doc['observations']) == 1


def test_legacy_missing_source_is_still_pinned_and_new_automatic_rules_use_current_order(tmp_path):
    from portfolio_app.monitoring.monitoring_store import rule_from_dict

    old = asdict(rule())
    old['series'].pop('source')
    assert rule_from_dict(old).series.provider_pin == 'yahoo'
    old['series']['source'] = ''
    automatic = rule_from_dict(old)
    assert automatic.series.provider_pin == ''
    save_rule(tmp_path, automatic)
    saved = rule_from_dict(load_monitoring(tmp_path)[0]['rules'][0])
    assert not saved.series.provider_pin
    requests = []

    def daily(request):
        requests.append(request)
        return DailyBars(pd.DataFrame({'Close': [100., 110., 120.]}, index=pd.to_datetime(DATES[-3:])),
                         'EUR', zone='UTC', instrument=request.instrument, basis=request.basis)

    gateway = Market(adapters={'alternate': SimpleNamespace(daily=daily)},
                     priorities={Capability.MONITOR: (Source('alternate', 'Listing'),)})
    market = MonitoringMarket(tmp_path, provider=MonitoringProvider(gateway), now=lambda: NOW)
    assert market.get(saved.series).source.provider == 'alternate'
    assert market.get(rule().series).quality == 'unavailable'
    assert len(requests) == 1 and not requests[0].pin


def test_new_account_reads_are_automatic_and_reuse_the_actual_delivery(tmp_path):
    saved = account_workspace(tmp_path, manual=False)
    calls = []

    def fetch(spec, **kwargs):
        calls.append((spec.symbol, spec.provider_pin))
        return history(quote=100., quote_at=NOW.isoformat(), source=OTHER)

    for _ in range(2):
        service = MonitoringService(tmp_path, now=lambda: NOW)
        service.market.get = fetch
        service.evaluate()
        doc = load_monitoring(tmp_path)[0]
        latest = doc['states'][saved.id]['latest']
        assert latest['quality'] == 'valid'
        assert latest['inputs']['price_sources']['security'] == dict(provider='alternate', origin='Invented exchange')
    assert calls == [('INVENTED', '')]


def test_account_read_rejects_an_incompatible_basis_even_for_automatic_selection(tmp_path):
    saved = account_workspace(tmp_path, manual=False)
    service = MonitoringService(tmp_path, now=lambda: NOW)
    service.market.get = lambda *a, **k: history(quote=101., quote_at=NOW.isoformat(),
                                                  source=replace(OTHER, basis=Basis.ADJUSTED))
    service.evaluate()
    state = load_monitoring(tmp_path)[0]['states'][saved.id]
    assert state['quality'] != 'valid'


def test_account_and_named_series_share_one_forced_delivery_per_pass(tmp_path):
    from portfolio_app.market.market_data import Refreshable
    from portfolio_app.monitoring.monitoring import SeriesSpec

    calls = []

    def daily(request):
        calls.append(request)
        frame = pd.DataFrame({'Close': [100. * len(calls)] * 3}, index=pd.to_datetime(DATES[-3:]))
        return DailyBars(frame, 'EUR', zone='UTC', instrument=request.instrument, basis=request.basis)

    gateway = Market(adapters={'yahoo': SimpleNamespace(daily=daily)})
    gateway.gateway.now = lambda: NOW
    market = MonitoringMarket(tmp_path, provider=MonitoringProvider(gateway), now=lambda: NOW)

    def evaluate(force):
        return [market.get(SeriesSpec('SYN', name, source=''), refresh=force) for name in ('SYN', '')]

    for count in (1, 2):
        rule_series, account = Refreshable(evaluate, True)()
        assert account.quality == rule_series.quality == 'valid'
        assert account.closes == rule_series.closes == (100. * count,) * 3
        assert len(calls) == count
