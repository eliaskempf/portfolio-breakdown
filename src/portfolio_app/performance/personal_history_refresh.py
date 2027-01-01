"""Background market evidence for personal history; never edits transactions."""
from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from threading import RLock

from portfolio_app.performance.gain_accounting import scope_dates
from portfolio_app.performance.history_observations import (
    HistoryScope, MarketObservation, active_observations, load_observations, same_observation, save_observations,
)
from portfolio_app.workspace.locking import write_lock
from portfolio_app.market.market_data import Refreshable, coordinator
from portfolio_app.performance.personal_market import merge_download
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.ledger.security_history import history_fingerprint
from portfolio_app.derivatives.settlement_archive import SettlementArchive
from portfolio_app.workspace.workspace_lock import workspace_lock


@dataclass(frozen=True)
class RefreshStatus:
    pending: bool = False
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Completed:
    scope: HistoryScope
    start: str
    facts: tuple
    errors: tuple[str, ...]
    stamp: datetime
    until: datetime


def _merge_after_edit(before, updated, latest):
    """Rebase new rows and confirmations only if the workspace changed during acquisition."""
    original = {o.id: o for o in before.observations}
    incoming, confirmed = [], {}
    for row in active_observations(updated):
        if row.id not in original:
            incoming.append(replace(row, replaces=''))
        elif isinstance(row, MarketObservation) and row != original[row.id]:
            confirmed[row.id] = row
    # A manual edit or a concurrent correction can have retired the old ID.
    if confirmed:
        incoming.extend(confirmed[o.id] for o in active_observations(latest)
                        if o.id in confirmed and same_observation(o, original[o.id]))
    return merge_download(latest, incoming)


class HistoryRefresher:
    _PER_WORKSPACE = 32
    _TOTAL = 256

    def __init__(self, jobs=coordinator, *, download=None, now=None):
        self.jobs, self.download = jobs, download
        self.now = now or (lambda: datetime.now(timezone.utc))
        self._lock, self._results = RLock(), OrderedDict()

    def _prune(self, now):
        for key, entry in tuple(self._results.items()):
            if not entry.stamp <= now < entry.until:
                del self._results[key]

    def _remember(self, identity, scope, start, facts, errors):
        # Only completed work consumes a slot. Pending request identity
        # belongs to the queue and survives eviction of finished results.
        with self._lock:
            now = self.now()
            self._prune(now)
            self._results.pop(identity, None)
            cooldown = timedelta(minutes=5) if errors else timedelta(hours=1)
            self._results[identity] = _Completed(scope, start, facts, tuple(errors), now, now + cooldown)
            local = [key for key in self._results if key[0] == identity[0]]
            for key in local[:-self._PER_WORKSPACE]:
                del self._results[key]
            while len(self._results) > self._TOTAL:
                self._results.popitem(last=False)

    def pending(self, directory):
        return self.jobs.pending(Path(directory).resolve(), 'personal-history')

    def request(self, directory, journal, scope, target, *, force=False, today=None, input_revisions=None, fingerprint=None):
        directory = Path(directory).resolve()
        active = {b.position_id for b in journal.securities if b.active}
        scope = HistoryScope(tuple(active.intersection(scope.positions)), scope.accounts)
        dates = scope_dates(journal, scope)
        if not dates:
            return RefreshStatus()
        if not force and self.pending(directory):
            return RefreshStatus(pending=True)
        start, end = dates[0], (today or date.today()).isoformat()
        if input_revisions is None:
            from portfolio_app.ledger.account_journal import load_journal
            holdings_revision = read_snapshot(directory/'holdings.csv').revision
            _, journal_revision = load_journal(directory)
        else:
            holdings_revision, journal_revision = input_revisions
        facts = fingerprint or history_fingerprint(journal), holdings_revision, SettlementArchive(directory).revision(), end, target
        signature = sha256(repr((scope, start, facts)).encode()).hexdigest()
        identity = str(directory), signature
        with self._lock:
            if self.pending(directory):
                if force:
                    self.jobs.refresh_pending(directory, 'personal-history', identity)
                return RefreshStatus(pending=True)
            self._prune(self.now())
            if not force:
                if previous := self._results.get(identity):
                    self._results.move_to_end(identity)
                    return RefreshStatus(errors=previous.errors)
                for key, previous in reversed(self._results.items()):
                    if (key[0] == identity[0] and not previous.errors and previous.facts == facts
                            and previous.start <= start and set(scope.positions) <= set(previous.scope.positions)
                            and set(scope.accounts) <= set(previous.scope.accounts)):
                        self._results.move_to_end(key)
                        return RefreshStatus()

            def work(_refresh):
                errors = self._run(directory, journal, scope, start, end, target, holdings_revision, journal_revision)
                self._remember(identity, scope, start, facts, errors)

            started = self.jobs.request(directory, 'personal-history', Refreshable(work, force, identity))
            return RefreshStatus(pending=started, errors=() if started else ('Market-data queue is busy. Try again shortly.',))

    def _run(self, directory, journal, scope, start, end, target, holdings_revision, journal_revision):
        try:
            with write_lock(directory/'.personal-history-refresh.lock', blocking=False):
                from portfolio_app.performance.personal_market import download_scope_observations
                before, _ = load_observations(directory)
                updated, errors = (self.download or download_scope_observations)(
                    directory, journal, scope, before, start, end, target)
                with workspace_lock(directory):
                    from portfolio_app.ledger.account_journal import load_journal
                    _, current_revision = load_journal(directory)
                    if (read_snapshot(directory/'holdings.csv').revision != holdings_revision
                            or current_revision != journal_revision):
                        errors = ('Positions or journal changed during loading. Refresh history again.',)
                    elif updated is not before:
                        # The normal download already checked the complete batch.
                        # Only replay it when the base changed or a custom reader
                        # supplied a store without passing through the merger.
                        latest, revision = load_observations(directory)
                        merged = (updated if latest is before and self.download is None
                                  else _merge_after_edit(before, updated, latest))
                        if merged != latest:
                            save_observations(directory, merged, revision)
        except Exception:
            errors = ('Historical market data could not be refreshed. Try again later.',)
        return errors


refresher = HistoryRefresher()
