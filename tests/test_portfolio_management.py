"""Synthetic personal portfolios and launcher-owned lifecycle transitions."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from portfolio_app.demo_data.demo import create_demo_data
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.portfolio_settings import load_settings, save_settings
from portfolio_app.runtime.launcher import workspace_lease
from portfolio_app.workspace.workspace import inventory
from portfolio_app.workspace.workspace_activation import WorkspaceActivation
from portfolio_app.workspace.workspace_lock import workspace_lock, write_context
from portfolio_app.workspace.workspace_selection import Selection, save_selection, selection


def test_catalog_from_remembered_restore_and_restart(tmp_path):
    launch = tmp_path / 'original'
    previous = create_demo_data(tmp_path / 'synthetic')
    save_selection(launch, Selection(previous, 4))
    before = inventory(previous)
    with WorkspaceActivation(launch) as app:
        app.manage('rename', 4, key='My portfolio', name='  Synthetic A  ')
        assert app.current.active.name == 'Synthetic A'
        assert app.current.directory == previous
        app.manage('create', 5, name='Synthetic B')
        second = app.current.directory
        assert second != previous and not inventory(second)
        save_settings(second, 'USD', None)
    with WorkspaceActivation(launch) as app:
        assert app.current.active.name == 'Synthetic B'
        assert load_settings(app.current.directory).reporting_currency == 'USD'
        app.manage('switch', 6, key='My portfolio')
        assert app.current.directory == previous
        assert inventory(previous) == before
        restored = create_demo_data(tmp_path / 'verified restore')
        app.activate(restored, 7, inventory(restored))
        assert app.current.directory == restored and len(app.current.entries) == 3


@pytest.mark.parametrize('bad', [' ', 'Demo portfolio', 'MEIN PORTFOLIO', 'Manage portfolios',
                                 'a' * 81, 'alpha\nbeta'])
def test_names_and_archive_reservations(tmp_path, bad):
    with WorkspaceActivation(tmp_path) as app:
        with pytest.raises(DataError):
            app.manage('create', 0, name=bad)
        assert selection(tmp_path) == Selection(tmp_path)


def test_archive_everything_and_start_again(tmp_path):
    launch = create_demo_data(tmp_path / 'personal')
    before = inventory(launch)
    with WorkspaceActivation(launch) as app:
        app.manage('archive', 0, key='My portfolio')
        assert not app.current.active and app.current.entries[0].archived
    with WorkspaceActivation(launch) as app:
        assert not app.current.active
        with pytest.raises(DataError):
            app.manage('create', 1, name='MY PORTFOLIO')
        app.manage('unarchive', 1, key='My portfolio')
        assert app.current.directory == launch and inventory(launch) == before
        app.manage('delete', 2, key='My portfolio', name='')
        assert not app.current.active and not app.current.entries
    with WorkspaceActivation(launch) as app:
        app.manage('create', 3, name='Fresh')
        assert app.current.directory != launch and not inventory(app.current.directory)


def seed_monitoring_prices(directory):
    from portfolio_app.monitoring.monitoring_service import MonitoringService

    sources = MonitoringService(directory, demo=True)._account_sources(refresh=True)
    assert sources.rate('USD').quote is not None
    assert (directory / '.cache' / 'monitoring-account-prices.json').is_file()
    # Keep distinct legacy and valuation documents alongside the active cache.
    (directory / 'monitoring-account-prices.json').write_text('{}\n')
    (directory / '.cache' / 'prices.json').write_text('{}')
    (directory / '.cache' / 'history-market-confirmations.json').write_text(
        '{"version": 1, "document": "different-revision", "market_confirmations": []}')


def test_monitoring_prices_survive_workspace_copy_and_portable_restore(tmp_path):
    from portfolio_app.workspace.backup import commit_restore, create_backup, inspect_backup
    from portfolio_app.workspace.workspace import copy_workspace

    source = create_demo_data(tmp_path / 'source')
    seed_monitoring_prices(source)
    before = inventory(source)
    copied = copy_workspace(source, tmp_path / 'copy')
    draft = inspect_backup(create_backup(copied))
    try:
        restored = commit_restore(draft, tmp_path / 'restored', copied)
        assert inventory(restored) == inventory(copied) == inventory(source) == before
    finally:
        draft.close()


def test_duplicate_is_independent_and_delete_is_scoped(tmp_path):
    launch = create_demo_data(tmp_path / 'personal')
    seed_monitoring_prices(launch)
    save_settings(launch, 'GBP', None)
    before = inventory(launch)
    before.pop('.synthetic-demo')
    other = launch / 'other.txt'
    other.write_text('unrelated')
    unrelated = '.cache/monitoring-account-prices-other.json'
    (launch / unrelated).write_text('unrelated')
    with WorkspaceActivation(launch) as app:
        app.manage('duplicate', 0, key='My portfolio', name='Trial')
        trial = app.current.active
        assert inventory(trial.directory) == before
        save_settings(trial.directory, 'USD', load_settings(trial.directory).revision)
        assert load_settings(launch).reporting_currency == 'GBP'
        exported = trial.directory / 'saved.portfolio-backup.zip'
        exported.write_bytes(b'example')
        (trial.directory / unrelated).write_text('unrelated')
        with pytest.raises(DataError):
            app.manage('delete', 1, key=trial.key, name='different')
        app.manage('delete', 1, key=trial.key, name='Trial')
        assert inventory(trial.directory).keys() == {exported.name, unrelated}
        assert app.current.directory == launch
        assert other.read_text() == 'unrelated'
        assert all(inventory(launch)[name] == digest for name, digest in before.items())


def test_failed_registry_publication_undoes_delete(tmp_path, monkeypatch):
    launch = create_demo_data(tmp_path / 'original')
    before = inventory(launch)

    def fail(*args):
        raise OSError('synthetic disk error')

    with WorkspaceActivation(launch) as app:
        monkeypatch.setattr('portfolio_app.workspace.workspace_activation.save_selection', fail)
        with pytest.raises(OSError):
            app.manage('delete', 0, key='My portfolio', name='')
        assert inventory(launch) == before and selection(launch) == app.current


def test_concurrent_switch_and_retired_writes(tmp_path):
    launch = create_demo_data(tmp_path / 'personal')
    with WorkspaceActivation(launch) as app:
        app.manage('create', 0, name='Second')
        stale = app.current
        app.manage('create', 1, name='Third')
        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(app.manage, 'switch', 2, key=p.key) for p in app.current.entries[:2]]
        assert sum(isinstance(job.exception(), DataError) for job in jobs) == 1
        assert app.current == selection(launch) and app.current.generation == 3
        with pytest.raises(DataError):
            app.manage('delete', 1, key=stale.active.key, name='Second')
        token = write_context.set((launch, stale))
        try:
            with pytest.raises(DataError, match='active portfolio changed'):
                with workspace_lock(stale.directory):
                    pytest.fail('A stale write entered the transaction')
        finally:
            write_context.reset(token)


def test_preserve_missing_or_busy_portfolio(tmp_path):
    launch = create_demo_data(tmp_path / 'personal')
    with WorkspaceActivation(launch) as app:
        app.manage('create', 0, name='Other')
        other = app.current.active
        app.manage('switch', 1, key='My portfolio')
    with WorkspaceActivation(launch) as app:
        with workspace_lease(other.directory), pytest.raises(DataError):
            app.manage('delete', 2, key=other.key, name=other.name)
        other.directory.rename(tmp_path / 'moved')
        with pytest.raises(DataError):
            app.manage('switch', 2, key=other.key)
        assert app.current.directory == launch and not other.directory.exists()


def test_switch_away_from_missing_active_without_recreating_it(tmp_path):
    launch = create_demo_data(tmp_path / 'personal')
    with WorkspaceActivation(launch) as app:
        app.manage('create', 0, name='Other')
        missing = app.current.directory
        missing.rename(tmp_path / 'moved')
        app.manage('switch', 1, key='My portfolio')
        assert app.current.directory == launch and not missing.exists()


def test_dialog_cannot_write_after_round_trip(tmp_path):
    from portfolio_app.workspace.workspace_lock import bind_workspace
    launch = create_demo_data(tmp_path / 'personal')
    token = write_context.set(None)
    try:
        with WorkspaceActivation(launch) as app:
            stale = launch, app.current
            app.manage('create', 0, name='Other')
            app.manage('switch', 1, key='My portfolio')
            bind_workspace(launch, app.current, session_context=lambda: stale)
            write_context.set(None)
            with pytest.raises(DataError, match='active portfolio changed'):
                save_settings(launch, 'GBP', None)
            assert not (launch / 'portfolio.yaml').exists()
    finally:
        write_context.reset(token)


def test_duplicate_preserves_journal_and_valuation_history(tmp_path):
    from portfolio_app.demo_data.demo_history import create_history_demo
    launch = create_history_demo(tmp_path / 'history')
    with WorkspaceActivation(launch) as app:
        app.manage('duplicate', 0, key='My portfolio', name='Plan')
        copy = app.current.directory
        for name in ('account-journal.json', 'history-observations.json', 'holdings.csv', 'allocation.yaml'):
            assert (launch / name).read_bytes() == (copy / name).read_bytes()
            assert not (launch / name).samefile(copy / name)
        app.manage('delete', 1, key=app.current.active.key, name='Plan')
        assert (launch / 'account-journal.json').is_file()
        assert not (copy / 'account-journal.json').exists()


def test_duplicate_and_delete_match_only_owned_market_cache_layouts(tmp_path):
    from portfolio_app.derivatives.derivative_market import SettlementCache, make_contract
    from portfolio_app.derivatives.derivative_types import PriceObservation
    from portfolio_app.taxes.tax_evidence import cache_path
    from portfolio_app.workspace.storage import revision, save_document

    original = create_demo_data(tmp_path / 'original')
    root = original / '.cache'
    contract = make_contract('FMWN', '2026-03-20')
    day = '2026-01-02'
    cache = SettlementCache(root / 'derivative-settlements')
    evidence = cache._path(contract, day)
    tax = cache_path(original, 2025, 'invented', 'SYNTH')
    for level in (100, 101):
        quote = PriceObservation(contract.id, day, level, kind='daily_settlement', source='Synthetic',
                                 observed_at='2026-01-07T12:00:00+00:00')
        cache.save(contract, quote, revision(evidence))
        save_document(tax, '{"year": 2025}', revision(tax))
    owned = [tax, evidence, *(tax.parent / '.backups').glob('*.json'),
             *(evidence.parent / '.backups').glob('*.json')]
    assert len(owned) == 4
    foreign = [root / 'unrelated' / tax.name, evidence.with_name('2026-02-31.json'),
               evidence.with_name('index.json'), tax.parent / '.backups' / (tax.stem + '-my-copy.json'),
               root / 'derivative-settlements' / 'manual' / evidence.name]
    for path in foreign:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'keep')
    with WorkspaceActivation(original) as app:
        app.manage('duplicate', 0, key='My portfolio', name='Plan')
        clone = app.current.directory
        assert all((clone / p.relative_to(original)).read_bytes() == p.read_bytes() for p in owned)
        assert not any((clone / p.relative_to(original)).exists() for p in foreign)
        assert SettlementCache(clone / '.cache' / 'derivative-settlements').load(contract, day).price == 101
        app.manage('delete', 1, key='My portfolio', name='')
        assert not any(p.exists() for p in owned)
        assert all(p.read_bytes() == b'keep' for p in foreign)


def test_nested_restore_refused_even_inside_inactive_portfolio(tmp_path):
    launch = create_demo_data(tmp_path / 'original')
    with WorkspaceActivation(launch) as app:
        app.manage('create', 0, name='Second')
        prior = app.current
        target = launch / 'nested'
        with pytest.raises(DataError, match='outside all existing'):
            app.activate(target, 1, {})
        assert app.current == prior and not target.exists()


def test_failed_copy_cleans_only_new_directory(tmp_path, monkeypatch):
    launch = create_demo_data(tmp_path / 'original')
    before = inventory(launch)

    def fail(source, target):
        raise OSError('synthetic disk error')

    with WorkspaceActivation(launch) as app:
        monkeypatch.setattr('portfolio_app.workspace.portfolio_files._copy_file', fail)
        with pytest.raises(OSError):
            app.manage('duplicate', 0, key='My portfolio', name='Trial')
        assert not list(tmp_path.glob('portfolio-*'))
        assert inventory(launch) == before and selection(launch) == app.current


def test_delete_rejects_linked_files(tmp_path):
    launch = create_demo_data(tmp_path / 'original')
    unrelated = tmp_path / 'unrelated'
    unrelated.write_text('keep')
    try:
        (launch / 'portfolio.yaml').symlink_to(unrelated)
    except OSError:
        pytest.skip('Creating symbolic links is unavailable')
    with WorkspaceActivation(launch) as app:
        with pytest.raises(DataError, match='symbolic'):
            app.manage('delete', 0, key='My portfolio', name='')
        assert unrelated.read_text() == 'keep' and (launch / 'holdings.csv').is_file()


@pytest.mark.parametrize('published', [False, True])
def test_interrupted_deletion_recovers_at_catalog_commit(tmp_path, published):
    """Simulate abrupt exit on either side of the persistent selection change."""
    import subprocess
    import sys

    launch = create_demo_data(tmp_path / 'personal')
    seed_monitoring_prices(launch)
    unrelated = launch / 'export.zip'
    unrelated.write_bytes(b'keep')
    original = inventory(launch)
    with WorkspaceActivation(launch) as app:
        app.manage('duplicate', 0, key='My portfolio', name='Spare')
        active = app.current.directory
    code = """
import os, sys
from pathlib import Path
import portfolio_app.workspace.workspace_activation as manager

def interrupted(launch, chosen):
    if sys.argv[2] == 'True':
        manager.save_selection_original(launch, chosen)
    os._exit(79)

manager.save_selection_original = manager.save_selection
manager.save_selection = interrupted
with manager.WorkspaceActivation(Path(sys.argv[1])) as app:
    app.manage('delete', 1, key='My portfolio', name='')
"""
    result = subprocess.run([sys.executable, '-c', code, str(launch), str(published)], timeout=30)
    assert result.returncode == 79
    assert list(launch.glob('.deleting-*'))
    with WorkspaceActivation(launch) as restarted:
        assert restarted.current.directory == active
        assert len(restarted.current.entries) == (1 if published else 2)
        preserved = {name: original[name] for name in ('export.zip', '.synthetic-demo')}
        assert inventory(launch) == (preserved if published else original)
        assert not list(launch.glob('.deleting-*'))
        assert (active / 'holdings.csv').is_file()


def test_selection_cleanup_failure_cannot_undo_publication(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from portfolio_app.workspace.atomic_file import staged_text

    @contextmanager
    def denied_cleanup(*args, **kwargs):
        with staged_text(*args, **kwargs) as temporary:
            yield temporary
        raise PermissionError('synthetic temporary file cleanup failure')

    monkeypatch.setattr('portfolio_app.workspace.workspace_selection.staged_text', denied_cleanup)
    launch = create_demo_data(tmp_path / 'personal')
    with WorkspaceActivation(launch) as app:
        result = app.manage('delete', 0, key='My portfolio', name='')
        assert not result.get('cleanup_pending')
        assert selection(launch) == app.current and not app.current.active
        assert not (launch / 'holdings.csv').exists()


def test_invalid_deletion_record_preserved_in_recovery_mode(tmp_path):
    from portfolio_app.workspace.portfolio_files import deletion_record
    launch = create_demo_data(tmp_path / 'personal')
    record = deletion_record(launch)
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_bytes(b'{}')
    before = inventory(launch)
    with pytest.raises(DataError, match='--ignore-workspace-selection'):
        with WorkspaceActivation(launch):
            pytest.fail('Ambiguous recovery must stop normal startup')
    with WorkspaceActivation(launch, ignore_selection=True) as app:
        assert app.current.directory == launch
        with pytest.raises(DataError, match='Relaunch'):
            app.manage('create', 0, name='New')
    assert record.read_bytes() == b'{}' and inventory(launch) == before


@pytest.mark.parametrize('operation,error', [('shutil.rmtree', PermissionError), ('selection', DataError)])
def test_cleanup_failure_after_commit_is_retried_on_restart(tmp_path, monkeypatch, operation, error):
    from portfolio_app.workspace.portfolio_files import deletion_record
    launch = create_demo_data(tmp_path / 'personal')

    def busy(path):
        raise error('synthetic file in use')

    with WorkspaceActivation(launch) as app, monkeypatch.context() as patch:
        patch.setattr('portfolio_app.workspace.portfolio_files.' + operation, busy)
        result = app.manage('delete', 0, key='My portfolio', name='')
        assert result['cleanup_pending'] and not selection(launch).active
        assert deletion_record(launch).exists()
        with pytest.raises(DataError, match='Restart'):
            app.manage('create', 1, name='New')
    with WorkspaceActivation(launch) as app:
        assert not app.current.active and not deletion_record(launch).exists()
        assert not list(launch.glob('.deleting-*'))
        app.manage('create', 1, name='New')


def test_missing_folder_after_restart_can_be_forgotten_without_deleting(tmp_path):
    launch = create_demo_data(tmp_path / 'initial')
    with WorkspaceActivation(launch) as app:
        app.manage('duplicate', 0, key='My portfolio', name='Spare')
        spare = app.current.active
    moved = tmp_path / 'moved'
    spare.directory.rename(moved)
    with WorkspaceActivation(launch) as app:
        app.manage('rename', 1, key='My portfolio', name='Original')
        assert not spare.directory.exists()
        moved.rename(spare.directory)
        with pytest.raises(DataError, match='folder changed'):
            app.manage('forget', 2, key=spare.key, name=spare.name)
        spare.directory.rename(moved)
        app.manage('forget', 2, key=spare.key, name=spare.name)
        assert app.current.directory == launch and len(app.current.entries) == 1
        assert not spare.directory.exists() and (moved / 'holdings.csv').exists()
        app.manage('create', 3, name='Spare')
        empty = app.current.active
        app.manage('switch', 4, key='My portfolio')
        app.manage('switch', 5, key=empty.key)
        assert not inventory(empty.directory)


def test_forget_dangling_link_leaves_link_and_moved_files_untouched(tmp_path):
    launch = create_demo_data(tmp_path / 'personal')
    with WorkspaceActivation(launch) as app:
        app.manage('duplicate', 0, key='My portfolio', name='Spare')
        spare = app.current.active
        app.manage('switch', 1, key='My portfolio')
        moved = tmp_path / 'moved'
        spare.directory.rename(moved)
        try:
            spare.directory.symlink_to(tmp_path / 'missing', target_is_directory=True)
        except OSError:
            pytest.skip('Creating symbolic links is unavailable')
        app.manage('forget', 2, key=spare.key, name=spare.name)
        assert spare.directory.is_symlink() and (moved / 'holdings.csv').exists()
        assert len(app.current.entries) == 1


def test_lifecycle_skips_unrelated_folders(tmp_path, monkeypatch):
    from pathlib import Path
    launch = create_demo_data(tmp_path / 'personal')
    unrelated = launch / 'exports'
    unrelated.mkdir()
    external = unrelated / 'archive.zip'
    external.write_bytes(b'keep')
    original = Path.rglob

    def scoped(path, *args, **kwargs):
        assert path not in (launch, unrelated)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'rglob', scoped)
    with WorkspaceActivation(launch) as app:
        app.manage('duplicate', 0, key='My portfolio', name='Copy')
        assert not (app.current.directory / 'exports').exists()
        app.manage('delete', 1, key='My portfolio', name='')
        assert external.read_bytes() == b'keep'


def test_portfolio_files_cover_saved_documents_and_snapshots(tmp_path):
    from portfolio_app.workspace.portfolio_files import _portfolio_paths
    from portfolio_app.derivatives import settlement_archive, strategy_policy
    from portfolio_app.studies import futures_workspace
    from portfolio_app.taxes import tax_evidence
    from portfolio_app.monitoring import monitoring_store
    from portfolio_app.demo_data.demo_history import create_history_demo

    folder = create_history_demo(tmp_path / 'synthetic')
    for name in (settlement_archive.FILE, strategy_policy.FILE, futures_workspace.SANDBOX_FILE,
                 futures_workspace.COMPARISON_FILE, futures_workspace.HISTORICAL_FILE,
                 tax_evidence.FILE, monitoring_store.FILE, '.cache/etf-refresh/status.json',
                 'etfs/synthetic-holdings_file-2020-01-01-aabbcc112233.csv'):
        path = folder / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.touch()
    assert _portfolio_paths(folder) == set(inventory(folder)) - {'.synthetic-demo', '.history-demo'}


@pytest.mark.parametrize('language,prefix', [('en', 'Restored'), ('de', 'Wiederhergestellt')])
def test_restore_disambiguates_user_names(tmp_path, language, prefix):
    from portfolio_app.localization import save_choice
    save_choice('language', language)
    launch = create_demo_data(tmp_path / 'original')
    target = create_demo_data(tmp_path / 'restore')
    with WorkspaceActivation(launch) as app:
        app.manage('rename', 0, key='My portfolio', name=prefix.lower() + ' 1')
        app.activate(target, 1, inventory(target))
        assert app.current.active.name == prefix + ' 2'
