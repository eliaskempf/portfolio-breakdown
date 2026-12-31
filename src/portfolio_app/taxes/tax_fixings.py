"""Compare converted listings locally, without sharing any tax events with a public cache."""
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from threading import Lock

from portfolio_app.market.acquisition import Failure, Provenance, Unavailable
from portfolio_app.market.feeds import ECB_XML
from portfolio_app.market.fixings import SavedFixings, can_correct_fixing
from portfolio_app.workspace.workspace_lock import workspace_lock


@dataclass
class _Day:
    # Preserve conflicting copies until the original publication resolves them.
    rates: dict[Decimal | None, Provenance] = field(default_factory=dict)
    official: Provenance | None = None

    def remember(self, source, rate):
        if self.official and source.request_time < self.official.request_time:
            return
        if source.provider == ECB_XML.id:
            self.official = source
            self.rates = {value: previous for value, previous in self.rates.items()
                          if previous.request_time >= source.request_time}
        if rate not in self.rates or self.rates[rate].request_time < source.request_time:
            self.rates[rate] = source

    def disagrees(self, rate, correction):
        return any(value != rate and (not correction or not can_correct_fixing(previous, correction))
                   for value, previous in self.rates.items())


def _following(stamp, event):
    if event <= stamp:
        return
    first = date.fromisoformat(stamp)
    for offset in range(1, (date.fromisoformat(event) - first).days + 1):
        yield (first + timedelta(days=offset)).isoformat()


class ComparedFixings:
    """Only dated comparisons survive within a refresh, never a reusable answer."""
    def __init__(self):
        self._days = defaultdict(_Day)

    def add(self, saved: SavedFixings):
        source = saved.source
        currency = source.coverage.currency
        for event, stamp, rate in saved.uses:
            self._days[currency, stamp].remember(source, rate)
            # An open publication window cannot establish a gap.
            if source.provider == ECB_XML.id:
                for day in _following(stamp, min(event, source.coverage.last)):
                    self._days[currency, day].remember(source, None)

    def conflicts(self, selected: SavedFixings, *, updating=False):
        currency = selected.source.coverage.currency
        for event, stamp, rate in selected.uses:
            known = self._days.get((currency, stamp))
            if known and known.disagrees(rate, selected.source if updating else None):
                yield event, Failure.CONFLICT
                continue
            for day in _following(stamp, event):
                later = self._days.get((currency, day))
                if later and any(value is not None for value in later.rates):
                    yield event, Failure.INCOMPLETE
                    break

    def check(self, selected: SavedFixings):
        for _, reason in self.conflicts(selected, updating=True):
            raise Unavailable(reason)


def _revision(directory):
    # Every workspace writer publishes by atomic rename. Limit reuse to
    # one batch, invalidating on another process's write or restore.
    try:
        info = (directory / '.cache' / 'tax').stat()
    except FileNotFoundError:
        return directory, None
    return directory, info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns


class WorkspaceFixings:
    """Keep local checks out of the public delivery and serialize only the commit."""
    def __init__(self, retained):
        self._retained = retained
        self._lock = Lock()
        self._revision = None
        self._compared = ComparedFixings()

    def _load(self, directory):
        revision = _revision(directory)
        if self._revision != revision:
            retained = ComparedFixings()
            for saved in self._retained(directory):
                retained.add(saved)
            self._compared = retained
            self._revision = revision

    def check(self, directory, selected):
        with workspace_lock(directory), self._lock:
            self._load(directory)
            self._compared.check(selected)

    @contextmanager
    def publishing(self, directory, selected):
        # A different listing could have completed after provider selection.
        with workspace_lock(directory), self._lock:
            accepted = True
            if selected:
                self._load(directory)
                try:
                    self._compared.check(selected)
                except Unavailable:
                    selected = None
                    accepted = False
            current = self._revision is not None and self._revision == _revision(directory)
            yield accepted
            if current:
                if selected:
                    self._compared.add(selected)
                self._revision = _revision(directory)
