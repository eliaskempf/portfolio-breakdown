"""Launcher-owned leases and the durable workspace activation commit point."""
from contextlib import ExitStack, nullcontext
import shutil
from pathlib import Path
from threading import RLock

from portfolio_app.workspace.backup import validate_portable
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.workspace import inventory
from portfolio_app.workspace.portfolio_catalog import plan
from portfolio_app.workspace.portfolio_files import deletion_record, duplicate, recover_deletion, stage_deletion
from portfolio_app.workspace.workspace_lock import workspace_lock
from portfolio_app.workspace.workspace_selection import Selection, save_selection, selection


class WorkspaceActivation:
    def __init__(self, launch: Path, *, ignore_selection=False):
        self.launch = launch.resolve()
        self.ignore_selection = ignore_selection
        self.current = Selection(self.launch) if ignore_selection else selection(self.launch)
        self._leases = ExitStack()
        self._mutex = RLock()
        self._owned = {self.launch}
        self._closed = False
        self.cleanup_pending = False
        self.register = lambda directory: None
        self.unregister = lambda directory: None

    def __enter__(self):
        try:
            if not self.ignore_selection:
                try:
                    recover_deletion(self.launch)
                except (DataError, OSError) as exc:
                    raise DataError(
                        f'Cannot finish the interrupted portfolio deletion. {exc} '
                        'Use --ignore-workspace-selection to open the original folder.'
                    ) from exc
            if self.current.directory != self.launch:
                self._acquire(self.current.directory)
            if self.current.generation and self.current.portfolios is None:
                validate_portable(self.current.directory)
            return self
        except BaseException:
            self._leases.close()
            raise

    def __exit__(self, *args):
        with self._mutex:
            self._closed = True
            self._leases.close()

    def stop(self):
        """Wait for any confirmed activation before discovery aliases disappear."""
        with self._mutex:
            self._closed = True

    def _acquire(self, directory):
        from portfolio_app.runtime.launcher import workspace_lease
        if directory not in self._owned:
            self._leases.enter_context(workspace_lease(directory))
            self._owned.add(directory)

    def status(self):
        # Selection is immutable and replaced as one reference at commit. Status
        # and Stop must stay responsive while activation verifies a large archive.
        current = self.current
        result = dict(directory=str(current.directory), generation=current.generation)
        if self.cleanup_pending:
            result['cleanup_pending'] = True
        return result

    def activate(self, directory: Path, generation: int, digests: dict):
        return self._change('restore', generation, restored=directory.resolve(), digests=digests)

    def manage(self, action, generation, *, key=None, name=None):
        if action == 'restore':
            raise DataError('Review the backup before restoring.')
        return self._change(action, generation, key=key, name=name)

    def _change(self, action, generation, *, key=None, name=None, restored=None, digests=None):
        from portfolio_app.runtime.launcher import workspace_lease
        if self.ignore_selection:
            raise DataError('Relaunch without --ignore-workspace-selection before switching portfolios.')
        with self._mutex, ExitStack() as pending:
            if self._closed:
                raise DataError('The application is stopping. Relaunch before switching.')
            if deletion_record(self.launch).exists():
                raise DataError("Restart the app to finish the interrupted portfolio deletion.")
            current = self.current
            if generation != current.generation:
                if restored == current.directory and generation + 1 == current.generation:
                    return self.status()
                raise DataError('The active portfolio changed. Reopen this view before saving.')
            chosen, item = plan(self.launch, current, action, key=key, name=name, restored=restored)
            creating = action in {'create', 'duplicate'}
            roots = {p.directory for p in (current.active, chosen.active, item) if p}
            # Forget only removes a missing entry, without touching even a dangling link.
            if action == 'forget' and item.directory.exists():
                raise DataError('Portfolio folder changed. Reopen the selector.')
            if current.portfolios is not None:
                required = {item.directory} if action in {'delete', 'duplicate'} else set()
                if chosen.active and (not current.active or chosen.directory != current.directory):
                    required.add(chosen.directory)
                roots = {r for r in roots if r in required or r.exists()}
            new_leases = roots - self._owned
            for root in sorted(roots):
                new_folder = creating and root == chosen.directory
                first_launch = root == self.launch and not current.generation and not root.exists()
                if root.resolve() != root or not (root.is_dir() or new_folder or first_launch):
                    raise DataError('Portfolio folder unavailable. Check its location.')
                if root in new_leases:
                    pending.enter_context(workspace_lease(root))
            if creating:
                chosen.directory.mkdir(mode=0o700)
            try:
                with ExitStack() as locks:
                    for root in sorted(roots):
                        locks.enter_context(workspace_lock(root, check_context=False))
                    if selection(self.launch) != current:
                        raise DataError('Workspace selection changed outside this application.')
                    if restored is not None:
                        if inventory(restored) != digests:
                            raise DataError('Restored files changed since review. Restore again.')
                        validate_portable(restored)
                    elif action == 'duplicate':
                        duplicate(item.directory, chosen.directory)
                    elif chosen.active and chosen.directory != current.directory and not creating:
                        validate_portable(chosen.directory)
                    deletion = stage_deletion(self.launch, item.directory, generation) if action == 'delete' else nullcontext()
                    with deletion as result:
                        self._publish(chosen, new_leases, pending)
                    if result is not None:
                        self.cleanup_pending = result.cleanup_pending
            except BaseException:
                if creating and self.current == current:
                    shutil.rmtree(chosen.directory, ignore_errors=True)
                raise
            return self.status()

    def _publish(self, chosen, new_leases, pending):
        # Keep previous leases until shutdown to fence old tabs and queued work.
        registered = []
        try:
            for directory in new_leases:
                if self.register(directory):
                    registered.append(directory)
            save_selection(self.launch, chosen)
        except BaseException:
            for directory in registered:
                self.unregister(directory)
            raise
        self.current = chosen
        self._owned.update(new_leases)
        self._leases.enter_context(pending.pop_all())
