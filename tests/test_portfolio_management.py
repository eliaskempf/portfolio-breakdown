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


@pytest.mark.parametrize('bad', [' ', 'Demo portfolio', 'MEIN PORTFOLIO', 'Manage portfolios…',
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


def test_duplicate_is_independent_and_delete_is_scoped(tmp_path):
    launch = create_demo_data(tmp_path / 'personal')
    save_settings(launch, 'GBP', None)
    before = inventory(launch)
    before.pop('.synthetic-demo')
    other = launch / 'other.txt'
    other.write_text('unrelated')
    with WorkspaceActivation(launch) as app:
        app.manage('duplicate', 0, key='My portfolio', name='Trial')
        trial = app.current.active
        assert inventory(trial.directory) == before
        save_settings(trial.directory, 'USD', load_settings(trial.directory).revision)
        assert load_settings(launch).reporting_currency == 'GBP'
        exported = trial.directory / 'saved.portfolio-backup.zip'
        exported.write_bytes(b'example')
        with pytest.raises(DataError):
            app.manage('delete', 1, key=trial.key, name='different')
        app.manage('delete', 1, key=trial.key, name='Trial')
        assert inventory(trial.directory).keys() == {exported.name}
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
