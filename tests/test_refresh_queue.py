"""One occupied worker keeps synthetic requests queued until a second window joins."""
from datetime import date
from threading import Event
from unittest.mock import Mock

import pandas as pd
import pytest

from portfolio_app.analytics.fundamental_refresh import BackgroundFundamentals
from portfolio_app.analytics.fundamentals import FundamentalsService, normalize_info
from portfolio_app.market.acquisition import Capability, Coverage, Gateway, Request, Route, Source, refresh_requested
from portfolio_app.market.contracts import Basis
from portfolio_app.market.history import HistoryResult
from portfolio_app.market.market_data import BackgroundHistory, BackgroundPrices, RequestCoordinator
from portfolio_app.market.prices import PriceService, Quote
from portfolio_app.monitoring import monitoring_service
from portfolio_app.monitoring.monitoring import SeriesSpec
from portfolio_app.performance.personal_history_refresh import HistoryRefresher
from portfolio_app.taxes import firds, tax_evidence
from test_history_download import setup
from test_market_data import finish
from test_tax_evidence import observations
from test_tax_firds import DAY, ISIN


@pytest.fixture
def queue():
    jobs = RequestCoordinator(workers=1)
    release = Event()
    try:
        assert jobs.request('other', 'busy', lambda: release.wait(5))
        yield jobs, release
    finally:
        release.set()
        jobs.close()


@pytest.mark.parametrize('grouped, reuse', [(False, False), (True, False), (True, True)])
def test_queued_refresh_uses_a_live_read_once_and_preserves_the_original_snapshot(queue, tmp_path, now, grouped, reuse):
    jobs, release = queue
    gateway = Gateway(now=lambda: now)
    key = Request(Capability.QUOTE, 'SYN', Basis.CLOSE)
    source = Source('test', 'synthetic')
    load = Mock(side_effect=[43, 77])

    def quote(_):
        result = gateway.acquire(key, [Route(source, load)], ttl=60, validate=lambda _: Coverage(), size=lambda _: 8)
        return Quote(result.require(), 'EUR', now, result.source)

    assert quote('SYN').price == 43
    provider = Mock(price=quote)
    service = PriceService(provider, now=lambda: now)
    original = BackgroundPrices(service, jobs, tmp_path)
    for index, refresh in enumerate([False, True, True, False]):
        reader = original if reuse or not index else BackgroundPrices(service, jobs, tmp_path)
        if grouped:
            with reader.collect_requests():
                result = reader.price('SYN', refresh=refresh)
        else:
            result = reader.price('SYN', refresh=refresh)
        assert not result.quote
    release.set()
    finish(jobs, tmp_path)
    refreshed, due = service.cached('price:SYN')
    assert not due and refreshed.quote.price == 77
    assert refreshed.quote.source.basis == Basis.CLOSE
    assert load.call_count == 2 and jobs.revision(tmp_path) == 1
    assert not original.still_current()


def test_upgrading_one_queued_history_leaves_other_periods_alone(queue, tmp_path):
    jobs, release = queue
    service = Mock()
    service.cached.return_value = HistoryResult(), True
    flags = []
    service.get.side_effect = lambda _, period, refresh: flags.append((period, refresh, refresh_requested()))
    for period, force in [('1Y', False), ('1M', False), ('1Y', True)]:
        BackgroundHistory(service, jobs, tmp_path).get('SYN', period, refresh=force)
    release.set()
    finish(jobs, tmp_path)
    assert flags == [('1Y', True, True), ('1M', False, False)]


def test_a_forced_fundamentals_reader_upgrades_only_the_queued_listing(queue, tmp_path):
    jobs, release = queue
    flags = []
    provider = Mock()
    def fetch(ticker):
        flags.append((ticker, refresh_requested()))
        return normalize_info(ticker, {'quoteType': 'EQUITY', 'trailingPE': 9.})
    provider.fetch.side_effect = fetch
    manager = BackgroundFundamentals(tmp_path, FundamentalsService(provider, tmp_path), jobs)
    rows = pd.DataFrame([dict(id=ticker, ticker=ticker, instrument_type='equity') for ticker in ('ONE', 'TWO')])
    _, first = manager.read(rows)
    _, second = manager.read(rows.iloc[:1], refresh=True)
    assert first() is second() is None
    release.set()
    finish(jobs, manager.workspace)
    assert first() and second()
    assert sorted(flags) == [('ONE', True), ('TWO', False)]


@pytest.mark.parametrize('other_scope', [False, True])
def test_personal_history_only_promotes_the_same_scope_and_currency(queue, tmp_path, other_scope):
    jobs, release = queue
    journal, scope = setup(tmp_path)
    flags = []
    def fetch(directory, journal, scope, store, start, end, target):
        flags.append((target, refresh_requested()))
        return store, []
    refresher = HistoryRefresher(jobs, download=fetch)
    assert refresher.request(tmp_path, journal, scope, 'EUR').pending
    assert refresher.request(tmp_path, journal, scope, 'USD' if other_scope else 'EUR', force=True).pending
    release.set()
    finish(jobs, tmp_path)
    assert flags == [('EUR', not other_scope)]


def test_monitoring_promotes_existing_browse_and_evaluation(queue, tmp_path, monkeypatch):
    jobs, release = queue
    monkeypatch.setattr(monitoring_service, 'coordinator', jobs)
    service = monitoring_service.MonitoringService(tmp_path)
    attempts = []
    def series(spec, get, **_):
        get(spec)
        return 'synthetic'
    monkeypatch.setattr(monitoring_service, 'select_series', series)
    service.market.get = lambda spec, refresh: attempts.append(('browse', refresh, refresh_requested()))
    service.evaluate = lambda refresh: attempts.append(('evaluation', refresh, refresh_requested()))
    for refresh in (False, True):
        service.browse(SeriesSpec('SYN'), refresh=refresh)
        service.schedule(refresh=refresh)
    release.set()
    finish(jobs, tmp_path)
    assert attempts == [('browse', True, True), ('evaluation', True, True)]


def test_tax_and_reference_publications_keep_the_force_signal(queue, tmp_path):
    jobs, release = queue
    today = date.today().isoformat()
    attempts = []
    def reference(day):
        attempts.append(('reference', refresh_requested()))
        return {ISIN: 'Accumulating'}

    def quote(ticker, year):
        attempts.append(('listing', refresh_requested()))
        return observations(ticker, today)

    for force in (False, True):
        assert firds.request_snapshot(tmp_path, 2025, firds.Snapshot(), today=DAY,
                                      jobs=jobs, force=force, fetch=reference)
        assert tax_evidence.request_market(tmp_path, 2025, 'invented', 'SYN', force=force,
                                           download=quote, jobs=jobs)
    release.set()
    finish(jobs, tmp_path)
    assert attempts == [('reference', True), ('listing', True)]
    assert firds.read_snapshot(tmp_path, 2025).as_of == DAY
    assert tax_evidence.read_market(tmp_path, 2025, 'invented', 'SYN')['fetched_on'] == today
