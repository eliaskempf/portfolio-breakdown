"""Compare converted listings locally, without sharing any tax events with a public cache."""
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from threading import Lock
from uuid import uuid4

from portfolio_app.market.acquisition import Failure, Provenance, Unavailable, read_source
from portfolio_app.market.feeds import ECB_XML
from portfolio_app.market.fixings import SavedFixings, can_correct_fixing
from portfolio_app.taxes.vorabpauschale import number
from portfolio_app.workspace.atomic_file import read_optional_bytes, staged_text
from portfolio_app.workspace.workspace_lock import workspace_lock


def _per_date(saved):
    """Only the effective date is shared. Different events may use that same rate."""
    dates = {}
    for event, stamp, rate in saved.uses:
        if stamp not in dates or event > dates[stamp][1]:
            dates[stamp] = rate, event
    return dates


def confirmed_fixings(record, saved: SavedFixings) -> SavedFixings | None:
    """An earlier XML receipt resolves older conflicts, never newer ones.

    The optional proof is separate from the actual delivery. Discard invalid
    proofs without losing the underlying comparison against the delivered rate.
    """
    if not record or saved.source.provider == ECB_XML.id:
        return None
    try:
        official = read_source(record['source'])
        if (not official or official.provider != ECB_XML.id or official.origin != ECB_XML.origin
                or official.origin != saved.source.origin or official.basis != saved.source.basis
                or official.coverage.currency != saved.source.coverage.currency
                or official.request_time > saved.source.request_time
                or official.request_time > datetime.fromisoformat(official.retrieved)):
            return None
        for day in (official.coverage.first, official.coverage.last):
            if day and date.fromisoformat(day).isoformat() != day:
                return None
        current = _per_date(saved)
        uses = []
        for stamp, item in record['dates'].items():
            rate, last = current[stamp]
            through = item['through']
            if (rate != number(item['units_per_eur']) or date.fromisoformat(through).isoformat() != through
                    or not stamp <= through <= last or stamp < official.coverage.first
                    or through > (official.coverage.last or stamp)):
                return None
            uses.append((through, stamp, rate))
        return SavedFixings(official, tuple(uses)) if uses else None
    except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError):
        return None


def retain_confirmation(previous: SavedFixings, proof, current: SavedFixings) -> dict | None:
    """Retain the original request time only for facts that still agree."""
    if current.source.provider == ECB_XML.id:
        return None
    official = previous if previous.source.provider == ECB_XML.id else confirmed_fixings(proof, previous)
    if not official or official.source.basis != current.source.basis:
        return None
    matches = {}
    prior = _per_date(official)
    for stamp, (value, last) in _per_date(current).items():
        if stamp in prior and prior[stamp][0] == value:
            # Only days already covered by the official lookback are known
            # gaps. A later event or a mirror may not widen that interval.
            through = min(last, prior[stamp][1], official.source.coverage.last or stamp)
            matches[stamp] = dict(units_per_eur=str(value), through=through)
    return dict(source=asdict(official.source), dates=matches) if matches else None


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


def _marker(directory):
    return directory / '.cache' / 'tax' / '.fixings-revision'


def _revision(directory):
    marker = _marker(directory)
    try:
        info = marker.parent.stat()
    except FileNotFoundError:
        return directory, None
    return (directory, info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns,
            read_optional_bytes(marker))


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
                current = True
                try:
                    self._compared.check(selected)
                except Unavailable:
                    selected = None
                    accepted = False
            else:
                current = self._revision is not None and self._revision == _revision(directory)
            # Two atomic renames can share a directory timestamp on Windows.
            # Invalidate other batches under the workspace lock before writing.
            # A failed save then only costs a rescan on the next comparison.
            marker = _marker(directory)
            marker.parent.mkdir(parents=True, exist_ok=True)
            with staged_text(marker, lambda handle: handle.write(uuid4().hex)) as temporary:
                temporary.replace(marker)
            yield accepted
            if current:
                if selected:
                    self._compared.add(selected)
                self._revision = _revision(directory)
