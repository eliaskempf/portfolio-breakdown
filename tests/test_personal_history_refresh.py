"""Synthetic background jobs; injected downloads and clocks, no network."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from threading import Event

import pytest

from portfolio_app.ledger.account_journal import save_journal, load_journal
from portfolio_app.performance.history_observations import Observation, ObservationStore, load_observations, save_observations
from portfolio_app.performance.history_scope import can_start_history_chart
from portfolio_app.market.market_data import RequestCoordinator
from portfolio_app.performance.personal_history_refresh import HistoryRefresher
from portfolio_app.performance.personal_market import merge_download
from test_history_download import setup
from test_market_data import finish


@pytest.fixture
def jobs():
    instance = RequestCoordinator(workers=2)
    yield instance
    instance.close()


def observation(value=12, identity='download', source='Invented feed'):
    return Observation(identity, 'price', 'position-0', '2024-01-02', D(value), 'EUR', source=source)


def test_background_single_flight_reuses_prices_and_preserves_concurrent_manual_edits(tmp_path, jobs):
    journal, scope = setup(tmp_path)
    save_journal(tmp_path, journal, None)
    started, release = Event(), Event()
    calls = []
    def download(directory, journal, scope, store, start, end, target):
        calls.append((start, end))
        started.set()
        assert release.wait(3)
        return merge_download(store, (observation(),)), []
    refresh = HistoryRefresher(jobs, download=download)
    try:
        assert refresh.request(tmp_path, journal, scope, 'EUR').pending
        assert started.wait(1)
        for _ in range(3):
            assert refresh.request(tmp_path, journal, scope, 'EUR').pending
        manual = observation(15, 'manual', 'manual')
        save_observations(tmp_path, ObservationStore((manual,)), None)
    finally:
        release.set()
    finish(jobs, tmp_path)
    assert not refresh.request(tmp_path, journal, scope, 'EUR').pending
    assert calls == [('2024-01-01', date.today().isoformat())]
    assert load_observations(tmp_path)[0] == ObservationStore((manual,))
    assert load_journal(tmp_path)[0] == journal


def test_failure_keeps_observations_and_retry_bypasses_cooldown(tmp_path, jobs):
    journal, scope = setup(tmp_path)
    saved = ObservationStore((observation(),))
    save_observations(tmp_path, saved, None)
    clock = [datetime(2026, 1, 7, tzinfo=timezone.utc)]
    calls = []
    def fail(*args):
        calls.append(1)
        raise OSError('Invented outage')
    refresh = HistoryRefresher(jobs, download=fail, now=lambda: clock[0])
    assert refresh.request(tmp_path, journal, scope, 'EUR').pending
    finish(jobs, tmp_path)
    state = refresh.request(tmp_path, journal, scope, 'EUR')
    assert state.errors and not state.pending and len(calls) == 1
    assert refresh.request(tmp_path, journal, scope, 'EUR', force=True).pending
    finish(jobs, tmp_path)
    assert len(calls) == 2
    clock[0] += timedelta(minutes=6)
    assert refresh.request(tmp_path, journal, scope, 'EUR').pending
    finish(jobs, tmp_path)
    assert len(calls) == 3 and load_observations(tmp_path)[0] == saved


def test_changed_listing_cannot_receive_old_download_and_next_request_retries(tmp_path, jobs):
    journal, scope = setup(tmp_path)
    started, release = Event(), Event()
    def download(*args):
        started.set()
        assert release.wait(3)
        return ObservationStore((observation(),)), []
    refresh = HistoryRefresher(jobs, download=download)
    try:
        assert refresh.request(tmp_path, journal, scope, 'EUR').pending
        assert started.wait(1)
        path = tmp_path/'holdings.csv'
        path.write_text(path.read_text().replace('FAKE', 'OTHER'))
    finally:
        release.set()
    finish(jobs, tmp_path)
    assert not load_observations(tmp_path)[0].observations
    assert refresh.request(tmp_path, journal, scope, 'EUR').pending
    finish(jobs, tmp_path)
    assert load_observations(tmp_path)[0].observations == (observation(),)


def test_only_reconstructed_scopes_default_to_loading_chart(tmp_path, jobs):
    journal, scope = setup(tmp_path)
    assert can_start_history_chart(journal, scope)
    assert not can_start_history_chart(journal, replace(scope, positions=(*scope.positions, 'unknown')))
    assert not can_start_history_chart(journal, replace(scope, unresolved=('Unknown allocation',)))
    snapshot = replace(journal.securities[0], active_ids=(journal.securities[0].active_ids[0],))
    assert not can_start_history_chart(replace(journal, securities=(snapshot,)), scope)
    draft = replace(journal, securities=(replace(journal.securities[0], active_ids=()),))
    refresh = HistoryRefresher(jobs, download=lambda *a: pytest.fail('Inactive history must not fetch'))
    assert not refresh.request(tmp_path, draft, scope, 'EUR').pending


def test_archive_revision_bypasses_success_cooldown(tmp_path, jobs, monkeypatch):
    from portfolio_app.derivatives.settlement_archive import SettlementArchive
    journal, scope = setup(tmp_path)
    revision = ['first']
    monkeypatch.setattr(SettlementArchive, 'revision', lambda self: revision[0])
    calls = []
    def download(*args):
        calls.append(revision[0])
        return ObservationStore((observation(12 if revision[0] == 'first' else 13, revision[0]),)), []
    refresh = HistoryRefresher(jobs, download=download)
    refresh.request(tmp_path, journal, scope, 'EUR'); finish(jobs, tmp_path)
    assert not refresh.request(tmp_path, journal, scope, 'EUR').pending
    revision[0] = 'corrected'
    assert refresh.request(tmp_path, journal, scope, 'EUR').pending
    finish(jobs, tmp_path)
    from portfolio_app.performance.history_observations import active_observations
    store, _ = load_observations(tmp_path)
    assert calls == ['first', 'corrected']
    assert len(store.observations) == 2 and active_observations(store)[0].amount == 13
    assert not store.reviews


@pytest.mark.parametrize('captured_revisions', [False, True])
def test_journal_change_during_download_is_not_merged(tmp_path, jobs, captured_revisions):
    journal, scope = setup(tmp_path)
    save_journal(tmp_path, journal, None)
    started, release = Event(), Event()
    def download(*args):
        started.set()
        assert release.wait(3)
        return ObservationStore((observation(),)), []
    refresh = HistoryRefresher(jobs, download=download)
    options = {}
    if captured_revisions:
        from portfolio_app.ledger.security_history import history_fingerprint
        from portfolio_app.portfolio.positions import read_snapshot
        options = dict(input_revisions=(read_snapshot(tmp_path / 'holdings.csv').revision, load_journal(tmp_path)[1]),
                       fingerprint=history_fingerprint(journal))
    try:
        refresh.request(tmp_path, journal, scope, 'EUR', **options)
        assert started.wait(1)
        _, revision = load_journal(tmp_path)
        save_journal(tmp_path, replace(journal, securities=()), revision)
    finally:
        release.set()
    finish(jobs, tmp_path)
    assert not load_observations(tmp_path)[0].observations


def test_completed_checklist_request_covers_position_subset(tmp_path,jobs):
    from portfolio_app.ledger.account_journal import Account,Event
    journal,scope=setup(tmp_path)
    journal=replace(journal,accounts=(Account('cash','Invented cash'),),
        events=(Event('opening','2023-12-31','cash_open','cash','EUR',D(100)),))
    save_journal(tmp_path,journal,None)
    combined=replace(scope,accounts=('cash',))
    calls=[]
    def download(*args):
        calls.append(args[2])
        return ObservationStore((observation(),)),[]
    refresh=HistoryRefresher(jobs,download=download)
    assert refresh.request(tmp_path,journal,combined,'EUR').pending
    finish(jobs,tmp_path)
    assert not refresh.request(tmp_path,journal,scope,'EUR').pending
    assert calls==[combined]
    # An explicit retry still bypasses reuse.
    assert refresh.request(tmp_path,journal,scope,'EUR',force=True).pending
    finish(jobs,tmp_path)
    assert calls==[combined,scope]


def test_retention_bounds_prune_both_success_and_failure_metadata(tmp_path, monkeypatch):
    class Jobs:
        def pending(self, *args):
            return False

        def request(self, directory, key, work):
            work()
            return True

    now = [datetime(2026, 1, 7, tzinfo=timezone.utc)]
    calls = []

    def loader(root, journal, scope, before, start, end, target):
        calls.append((root, target))
        return before, ['Synthetic outage'] if target == 'USD' else []

    refresh = HistoryRefresher(Jobs(), download=loader, now=lambda: now[0])
    monkeypatch.setattr(refresh, '_PER_WORKSPACE', 2, raising=False)
    monkeypatch.setattr(refresh, '_TOTAL', 5, raising=False)
    for index in range(3):
        path = tmp_path / str(index)
        path.mkdir()
        journal, scope = setup(path)
        for unit in ('GBP', 'EUR', 'USD'):
            assert refresh.request(path, journal, scope, unit).pending
        assert len(refresh._results) == min(2 * (index + 1), 5)
    assert len(calls) == 9
    assert refresh.request(path, journal, scope, 'USD').errors == ('Synthetic outage',)
    assert not refresh.request(path, journal, scope, 'EUR').pending
    now[0] += timedelta(minutes=5)
    assert refresh.request(path, journal, scope, 'USD').pending and len(calls) == 10
    assert len(refresh._results) == 3  # Two unexpired successes and the new attempt.
    now[0] += timedelta(hours=1)
    assert refresh.request(path, journal, scope, 'GBP').pending
    assert len(refresh._results) == 1 and len(calls) == 11
    now[0] -= timedelta(hours=2)
    assert refresh.request(path, journal, scope, 'GBP').pending
    assert len(refresh._results) == 1 and len(calls) == 12
