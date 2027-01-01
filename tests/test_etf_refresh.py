"""Automatic refresh tests use invented snapshots and injected offline workers."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from threading import Event

import pandas as pd
import pytest
import yaml

from portfolio_app.funds.etf import load_funds
from portfolio_app.funds.etf_refresh import RefreshCoordinator, due, preferences, read_json, save_preferences
from portfolio_app.funds.etf_sources import SOURCES


@pytest.fixture
def refresh_workspace(tmp_path, monkeypatch):
    directory = tmp_path / 'etfs'
    directory.mkdir()
    (directory / 'invented.csv').write_text('constituent_id,name,ticker,isin,weight\na,Invented company,SYNTH,ZZ1111111111,1\n')
    (directory / 'invented.yaml').write_text(yaml.safe_dump(dict(
        fund_id='invented', name='Invented ETF', isin='ZZ9999999999', tickers=['SYNTH-FUND'],
        as_of='2026-01-01', source='https://example.invalid', holdings_file='invented.csv')))
    monkeypatch.setitem(SOURCES, 'ZZ9999999999', None)
    holdings = pd.DataFrame([dict(isin='ZZ9999999999', ticker='SYNTH-FUND')])
    return tmp_path, holdings, load_funds(directory)


def join(service, path):
    service._workers[str(path.resolve())].join(timeout=3)
    assert not service.running(path)


@pytest.mark.parametrize('status', ['refreshing', 'discovering'])
def test_interrupted_attempt_uses_failure_retry_window(refresh_workspace, status):
    from portfolio_app.funds.etf_refresh import write_json, ADAPTER_REVISION

    path, holdings, funds = refresh_workspace
    if status == 'discovering':
        funds = []
        holdings = pd.DataFrame([dict(isin='ZZ2222222222', shares=1, instrument_type='etf')])
    start = datetime(2026, 1, 10, tzinfo=timezone.utc)
    record = dict(status=status, attempted_at=start.isoformat(), adapter_revision=ADAPTER_REVISION)
    write_json(path / '.cache/etf-refresh/status.json', {holdings['isin'][0]: record})
    calls = []

    def observe(item):
        calls.append(item)
        raise ValueError('Invented provider outage')

    now = [start + timedelta(minutes=4, seconds=59)]
    service = RefreshCoordinator(now=lambda: now[0], discover=observe, refresh=observe)
    assert not service.schedule(path, holdings, funds)
    now[0] += timedelta(seconds=1)
    assert service.schedule(path, holdings, funds)
    join(service, path)
    assert len(calls) == 1
    assert not service.schedule(path, holdings, funds)


def test_refresh_is_nonblocking_single_writer_and_persists_throttle(refresh_workspace):
    path, holdings, funds = refresh_workspace
    started, release = Event(), Event()
    calls = []
    def refresh(fund):
        calls.append(fund.isin)
        started.set()
        assert release.wait(3)
        return fund  # Same provider date, as can happen on weekends.
    now = [datetime(2026, 1, 10, tzinfo=timezone.utc)]
    service = RefreshCoordinator(refresh=refresh, now=lambda: now[0])
    assert service.schedule(path, holdings, funds)
    try:
        assert started.wait(2)
        assert service.running(path)
        assert not service.schedule(path, holdings, funds)
        # A second app process/coordinator shares the persistent writer lock.
        other = RefreshCoordinator(refresh=lambda _: pytest.fail('Concurrent download'), now=lambda: now[0])
        assert other.schedule(path, holdings, funds, force=True)
        join(other, path)
        assert not other.error(path)
    finally:
        release.set()
        join(service, path)
    assert calls == ['ZZ9999999999']
    records = read_json(path / '.cache/etf-refresh/status.json')
    assert records[funds[0].isin]['status'] == 'checked'
    assert records[funds[0].isin]['as_of'] == '2026-01-01'
    restarted = RefreshCoordinator(refresh=refresh, now=lambda: now[0])
    assert not restarted.schedule(path, holdings, funds)
    now[0] += timedelta(days=1)
    assert restarted.schedule(path, holdings, funds)
    join(restarted, path)
    assert len(calls) == 2


def test_discovery_reuses_constituents_across_candidates(refresh_workspace, monkeypatch):
    path, _, _ = refresh_workspace
    holdings = pd.DataFrame([dict(isin=f'ZZ000000000{i}', shares=1, instrument_type='etf')
                             for i in range(3)])
    reads = []
    read = pd.read_csv

    def count(path, **kwargs):
        reads.append(path.name)
        return read(path, **kwargs)

    def unavailable(row):
        raise ValueError('Invented provider has no breakdown')

    monkeypatch.setattr(pd, 'read_csv', count)
    service = RefreshCoordinator(discover=unavailable)
    assert service.schedule(path, holdings, [])
    join(service, path)
    assert not service.error(path)
    records = read_json(path / '.cache/etf-refresh/status.json')
    assert {key: record['status'] for key, record in records.items()} == {
        key: 'unavailable' for key in holdings['isin']}
    assert reads == ['invented.csv']


def test_failures_keep_snapshots_and_are_throttled_with_manual_retry(refresh_workspace):
    path, holdings, funds = refresh_workspace
    before = {p.name: p.read_bytes() for p in (path / 'etfs').iterdir()}
    def fail(_):
        raise ValueError('Invented invalid download')
    service = RefreshCoordinator(refresh=fail, now=lambda: datetime(2026, 1, 10, tzinfo=timezone.utc))
    assert service.schedule(path, holdings, funds)
    join(service, path)
    status = read_json(path / '.cache/etf-refresh/status.json')[funds[0].isin]
    assert status['status'] == 'failed' and 'invalid download' in status['error']
    assert not service.schedule(path, holdings, funds)
    assert service.schedule(path, holdings, funds, force=True)
    join(service, path)
    assert {p.name: p.read_bytes() for p in (path / 'etfs').iterdir()} == before


def test_demo_disabled_fresh_and_unheld_funds_never_download(refresh_workspace):
    path, holdings, funds = refresh_workspace
    now = datetime(2026, 1, 2, tzinfo=timezone.utc)
    service = RefreshCoordinator(refresh=lambda _: pytest.fail('Unexpected download'), now=lambda: now)
    assert not service.schedule(path, holdings, funds, demo=True, force=True)
    assert not service.schedule(path, holdings.iloc[:0], funds)
    assert not service.schedule(path, holdings.assign(shares=0), funds)
    assert not service.schedule(path, holdings, [replace(funds[0], as_of=now.date())])
    save_preferences(path, enabled=True, minimum_age_days=7)
    assert not service.schedule(path, holdings, funds)
    save_preferences(path, enabled=False, minimum_age_days=1)
    assert not service.schedule(path, holdings, funds)
    assert preferences(path) == dict(enabled=False, minimum_age_days=1)


def test_due_uses_attempt_time_and_tolerates_invalid_timestamp(refresh_workspace):
    _, _, funds = refresh_workspace
    now = datetime(2026, 1, 10, tzinfo=timezone.utc)
    assert due(funds[0], {}, now)
    assert due(funds[0], {'attempted_at': 'bad date'}, now)
    assert not due(funds[0], {'attempted_at': (now - timedelta(hours=23)).isoformat()}, now)
    assert due(funds[0], {'attempted_at': (now - timedelta(days=1)).isoformat()}, now)


def test_refresh_import_does_not_require_unix_fcntl():
    import subprocess
    import sys

    # Simulate the absent Unix module without changing platform identity or
    # reading a workspace. Native Windows lock behavior is checked in CI.
    result = subprocess.run([sys.executable, '-c',
        "import sys; sys.modules['fcntl'] = None; import portfolio_app.funds.etf_refresh"],
        capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize('old_status', ['failed', 'unavailable'])
def test_old_adapter_failure_retries_immediately_then_uses_short_backoff(refresh_workspace, old_status):
    from portfolio_app.funds.etf_refresh import ADAPTER_REVISION, write_json
    path, holdings, funds = refresh_workspace
    now = [datetime(2026, 1, 10, tzinfo=timezone.utc)]
    status_path = path / '.cache/etf-refresh/status.json'
    write_json(status_path, {funds[0].isin: dict(status=old_status, attempted_at=now[0].isoformat(),
                                               error='Invented old parser failure')})
    save_preferences(path, enabled=True, minimum_age_days=30)
    calls = []
    def refresh(fund):
        calls.append(fund.isin)
        raise ValueError('Invented continuing outage')
    service = RefreshCoordinator(refresh=refresh, now=lambda: now[0])
    assert service.schedule(path, holdings, funds)
    join(service, path)
    assert len(calls) == 1
    assert read_json(status_path)[funds[0].isin]['adapter_revision'] == ADAPTER_REVISION
    assert not service.schedule(path, holdings, funds)
    now[0] += timedelta(minutes=4)
    assert not service.schedule(path, holdings, funds)
    now[0] += timedelta(minutes=1)
    assert service.schedule(path, holdings, funds)
    join(service, path)
    assert len(calls) == 2
    save_preferences(path, enabled=False, minimum_age_days=1)
    now[0] += timedelta(minutes=5)
    assert not service.schedule(path, holdings, funds)


def test_recent_unavailable_discovery_recovers_without_manual_refresh(tmp_path):
    from portfolio_app.funds.etf_refresh import write_json
    from portfolio_app.funds.etf_discovery import Discovery
    from portfolio_app.funds.etf_sources import install_snapshot
    from test_etf_discovery import Provider, FUND
    now = datetime(2026, 1, 3, tzinfo=timezone.utc)
    holdings = pd.DataFrame([dict(isin=FUND, shares=1., name='Invented fund')])
    status_path = tmp_path / '.cache/etf-refresh/status.json'
    write_json(status_path, {FUND: dict(status='unavailable', attempted_at=now.isoformat(),
                                      error='Invented obsolete failure')})
    provider = Provider()
    service = RefreshCoordinator(discover=Discovery(provider).resolve,
        install=lambda directory, isin, **kw: install_snapshot(directory, isin, fetch=provider, **kw), now=lambda: now)
    assert service.schedule(tmp_path, holdings, [])
    join(service, tmp_path)
    funds = load_funds(tmp_path / 'etfs')
    assert len(funds) == 1 and read_json(status_path)[FUND]['status'] == 'checked'
    assert not service.schedule(tmp_path, holdings, funds)


@pytest.mark.parametrize('failure', ['serialize', 'write', 'replace'])
def test_status_write_failure_preserves_destination_and_removes_temporary(tmp_path, monkeypatch, failure):
    from pathlib import Path
    from portfolio_app.funds import etf_refresh
    path = tmp_path / 'status.json'
    path.write_text('{"invented": "original"}')
    if failure == 'write':
        def fail_dump(value, stream):
            stream.write('{')
            raise OSError('Invented write failure')
        monkeypatch.setattr(etf_refresh.json, 'dump', fail_dump)
    elif failure == 'replace':
        def fail_replace(*args):
            raise OSError('Invented replace failure')
        monkeypatch.setattr(Path, 'replace', fail_replace)
    with pytest.raises((TypeError, OSError)):
        etf_refresh.write_json(path, {'invented': object() if failure == 'serialize' else 'new'})
    assert path.read_text() == '{"invented": "original"}'
    assert not list(tmp_path.glob('*.tmp'))


def test_unowned_index_proxy_can_be_discovered_and_refreshed(refresh_workspace):
    path, holdings, funds = refresh_workspace
    holdings = holdings.iloc[:0]
    calls = []
    def unavailable(row):
        calls.append(row)
        raise ValueError('Invented provider outage')
    service = RefreshCoordinator(discover=unavailable, refresh=lambda fund: calls.append(fund.isin) or fund)
    assert not service.schedule(path, holdings, funds, proxy_isins={'DE0002635307'}, demo=True)
    assert service.schedule(path, holdings, funds, proxy_isins={'DE0002635307', funds[0].isin}, force=True)
    join(service, path)
    assert calls == [funds[0].isin, {'isin': 'DE0002635307'}]
    assert not service.schedule(path, holdings, funds, force=True)

def test_only_the_checked_publication_receives_a_success_or_failure(refresh_workspace):
    from portfolio_app.funds.etf_refresh import current_record
    from portfolio_app.interface.views.funds.etf_refresh_ui import refresh_notices
    path, holdings, funds = refresh_workspace
    fund, = funds
    now = datetime(2026, 1, 10, tzinfo=timezone.utc)
    records = path / '.cache/etf-refresh/status.json'
    attempts = []

    def refresh(value):
        if attempts:
            raise ValueError('Invented issuer unavailable')
        attempts.append(value.isin)
        return value

    service = RefreshCoordinator(refresh=refresh, now=lambda: now)
    assert service.schedule(path, holdings, funds)
    join(service, path)
    success = read_json(records)[fund.isin]
    assert current_record(fund, success).get('checked_at') == now.isoformat()
    assert service.schedule(path, holdings, funds, force=True)
    join(service, path)
    failed = read_json(records)[fund.isin]
    assert current_record(fund, failed)['checked_at'] == now.isoformat()
    assert not due(fund, failed, now)
    assert any('failed' in line for line in refresh_notices(path, funds)[0])
    for replacement in [
        replace(fund, provider='manual'),
        replace(fund, provider='Another issuer', product_url='https://example.invalid/another'),
        replace(fund, source='Different approved source'),
        replace(fund, manifest_revision='replacement'),
        replace(fund, holdings_revision='replacement'),
        replace(fund, basket_revision='replacement'),
        replace(fund, retrieved_at=now.isoformat()),
        replace(fund, as_of=fund.as_of + timedelta(days=1)),
    ]:
        assert not current_record(replacement, success)
        assert not current_record(replacement, failed)
        assert not any('failed' in line for line in refresh_notices(path, [replacement])[0])
        if replacement.provider != 'manual':
            assert due(replacement, failed, now)
    # A legacy attempt is still throttled. Its delivery cannot be inferred.
    legacy = dict(failed)
    del legacy['snapshot']
    assert not current_record(fund, legacy) and not due(fund, legacy, now)


def test_discovery_errors_follow_the_original_identifier_and_clear_after_setup(refresh_workspace):
    from portfolio_app.funds.etf_refresh import write_json
    from portfolio_app.interface.views.funds.etf_refresh_ui import refresh_notices
    path, _, funds = refresh_workspace
    manual = replace(funds[0], provider='manual', wkn='ABCDEF')
    status = path / '.cache/etf-refresh/status.json'
    keys = [manual.isin, 'wkn:ABCDEF', 'ticker:SYNTH-FUND', 'ticker:UNKNOWN']
    write_json(status, {key: {'status': 'unavailable', 'error': 'Missing'} for key in keys})
    prior = status.read_bytes()

    def unresolved(active):
        return {key for kind, key, error in refresh_notices(path, active)[1] if kind == 'unavailable'}

    assert unresolved([]) == set(keys)
    assert unresolved([manual]) == {'ticker:UNKNOWN'}
    ambiguous = replace(manual, isin='ZZ0000000000', wkn='')
    assert unresolved([manual, ambiguous]) == {'ticker:UNKNOWN', 'ticker:SYNTH-FUND'}
    assert status.read_bytes() == prior


def test_a_failed_check_of_a_different_source_never_inherits_a_success(refresh_workspace):
    from portfolio_app.funds.etf_refresh import current_record
    path, holdings, funds = refresh_workspace
    now = datetime(2026, 1, 10, tzinfo=timezone.utc)
    service = RefreshCoordinator(refresh=lambda f: f, now=lambda: now)
    assert service.schedule(path, holdings, funds)
    join(service, path)
    manifest = funds[0].manifest_path
    raw = yaml.safe_load(manifest.read_bytes())
    raw['source'] = 'Changed issuer source'
    manifest.write_text(yaml.safe_dump(raw))
    replacement = load_funds(path / 'etfs')

    def unavailable(fund):
        raise ValueError('Invented parser failure')

    service = RefreshCoordinator(refresh=unavailable, now=lambda: now)
    assert service.schedule(path, holdings, replacement)
    join(service, path)
    failed = read_json(path / '.cache/etf-refresh/status.json')[funds[0].isin]
    assert failed['status'] == 'failed' and 'checked_at' not in failed
    assert current_record(replacement[0], failed) == failed
    assert not current_record(funds[0], failed)

def test_only_active_fund_or_index_proxy_discovery_gaps_reach_notifications(refresh_workspace):
    from portfolio_app.funds.etf_refresh import write_json
    from portfolio_app.interface.views.funds.etf_refresh_ui import refresh_notices
    path, _, funds = refresh_workspace
    keys = ['ticker:PRIOR', 'ticker:ACTIVE', 'ticker:REMOVED', 'ticker:OPTION', 'UNLISTED', 'PROXY']
    write_json(path / '.cache/etf-refresh/status.json',
               {k: {'status': 'unavailable', 'error': 'Missing'} for k in keys})
    positions = pd.DataFrame([
        dict(ticker='PRIOR', isin=funds[0].isin, shares=1, instrument_type='etf'),
        dict(ticker='ACTIVE', shares=1, instrument_type='etf'),
        dict(ticker='REMOVED', shares=0, instrument_type='etf'),
        dict(ticker='OPTION', shares=1, instrument_type='option'),
        dict(isin='UNLISTED', shares=1, instrument_type='liability'),
        dict(index_proxy_isin='PROXY', shares=1, instrument_type='future'),
    ])
    _, issues = refresh_notices(path, funds, holdings=positions.fillna(''))
    assert {key for kind, key, *_ in issues if kind == 'unavailable'} == {'ticker:ACTIVE', 'PROXY'}

@pytest.mark.parametrize('bad', [None, [], False, {'status': []}])
def test_one_unreadable_status_does_not_disable_a_held_fund(refresh_workspace, bad):
    from portfolio_app.funds.etf_refresh import write_json
    from portfolio_app.interface.views.funds.etf_refresh_ui import refresh_revision
    path, holdings, funds = refresh_workspace
    key = funds[0].isin
    file = path / '.cache/etf-refresh/status.json'
    write_json(file, {key: bad})
    assert not refresh_revision(path).failures
    service = RefreshCoordinator(refresh=lambda f: f, now=lambda: datetime(2026, 1, 10, tzinfo=timezone.utc))
    assert service.schedule(path, holdings, funds)
    join(service, path)
    assert read_json(file)[key]['status'] == 'checked'
