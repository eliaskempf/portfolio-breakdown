"""Versioned dated valuation evidence and coverage attestations, never cash posts."""
from collections import OrderedDict
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from functools import cached_property, lru_cache
from io import StringIO
import json
from operator import attrgetter
from pathlib import Path
import sys
from threading import Lock
from weakref import WeakValueDictionary

from portfolio_app.derivatives.derivative_types import decimal, identifier
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.ledger.security_history import day, denomination
from portfolio_app.workspace.storage import save_document
from portfolio_app.workspace.workspace_lock import workspace_lock
from portfolio_app.performance import history_confirmations as confirmations

FILE = 'history-observations.json'

# Readers keep a strong reference while building or waiting. The registry
# does not retain a file revision or store after the last reader leaves.
_build_locks = WeakValueDictionary()
_build_locks_guard = Lock()


def _build_lock(key):
    with _build_locks_guard:
        return _build_locks.setdefault(key, Lock())


@dataclass(frozen=True)
class HistoryScope:
    positions: tuple[str, ...] = ()
    accounts: tuple[str, ...] = ()
    unresolved: tuple[str, ...] = ()

    def __post_init__(self):
        for field in ('positions', 'accounts', 'unresolved'):
            values = tuple(sorted(set(getattr(self, field))))
            for value in values:
                identifier(value)
            object.__setattr__(self, field, values)

    @cached_property
    def key(self):
        return sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Observation:
    id: str
    kind: str
    subject: str
    date: str
    amount: Decimal
    currency: str
    target: str = ''
    side: str = 'close'
    boundary: str = ''
    source: str = 'manual'
    basis: str = 'as_traded'
    replaces: str = ''
    listing: str = ''
    calendar: str = ''
    exchange_timezone: str = ''

    def __post_init__(self):
        identifier(self.id); identifier(self.subject); identifier(self.source); day(self.date)
        denomination(self.currency)
        object.__setattr__(self, 'amount', decimal(self.amount, 'Observation'))
        if any(not isinstance(value, str) for value in (self.listing, self.calendar, self.exchange_timezone)):
            raise DataError('Invalid listing provenance.')
        if self.kind not in ('price', 'fx', 'value') or self.side not in ('close', 'before', 'after'):
            raise DataError('Invalid historical observation kind or boundary.')
        if self.kind in ('price', 'fx') and self.amount <= 0:
            raise DataError('Prices and FX rates must be positive.')
        if self.kind == 'fx':
            denomination(self.target)
            if self.target == self.currency:
                raise DataError('An FX observation needs different currencies.')
        if self.kind == 'price' and self.basis != 'as_traded':
            raise DataError('Personal history requires prices in the units traded on that date.')
        if (self.side != 'close') != bool(self.boundary):
            raise DataError('Flow-boundary valuations must identify their cash flow.')

    @property
    def key(self):
        return self.kind, self.subject, self.date, self.currency, self.target, self.side, self.boundary

    @property
    def manual(self):
        return (self.source == 'manual' or self.source.startswith('manual: ')
                or self.source == 'Manual option close' and self.kind == 'price' and self.subject.startswith('option:'))


@dataclass(frozen=True, kw_only=True)
class MarketObservation(Observation):
    """Request time of the latest delivery confirming this close, independent of its date."""
    confirmed: datetime

    def __post_init__(self):
        super().__post_init__()
        if (self.kind not in ('price', 'fx') or self.side != 'close'
                or not isinstance(self.confirmed, datetime) or self.confirmed.tzinfo is None):
            raise DataError('Invalid historical market confirmation.')


@dataclass(frozen=True)
class CoverageReview:
    """Legacy attestation retained for file compatibility, not calculation eligibility."""
    id: str
    scope: HistoryScope
    start: str
    end: str
    journal_fingerprint: str

    def __post_init__(self):
        identifier(self.id); day(self.start); day(self.end)
        if self.start > self.end or not isinstance(self.scope, HistoryScope):
            raise DataError('Invalid coverage interval or scope.')
        if len(self.journal_fingerprint) != 64:
            raise DataError('Coverage review must identify the reviewed journal.')


@dataclass(frozen=True)
class ObservationStore:
    observations: tuple[Observation, ...] = ()
    reviews: tuple[CoverageReview, ...] = ()
    classifications: tuple[tuple[str, str], ...] = ()
    version: int = 1

    def __post_init__(self):
        if type(self.version) is not int or self.version != 1:
            raise DataError('Unsupported historical observations version.')
        for name, cls in (('observations', Observation), ('reviews', CoverageReview)):
            values = tuple(getattr(self, name))
            if any(not isinstance(v, cls) for v in values) or len({v.id for v in values}) != len(values):
                raise DataError('Invalid or duplicate historical evidence.')
            object.__setattr__(self, name, values)
        values = tuple(tuple(v) for v in self.classifications)
        if any(len(v) != 2 or v[1] not in ('external', 'income', 'expense', 'boundary') for v in values):
            raise DataError('Invalid cash adjustment classification.')
        if len({v[0] for v in values}) != len(values):
            raise DataError('Duplicate cash adjustment classification.')
        object.__setattr__(self, 'classifications', values)
        active_observations(self)

    @cached_property
    def active(self):
        """Validate the correction chain once and retain its surviving rows in saved order."""
        seen, replaced = set(), set()
        for observation in self.observations:
            if observation.replaces:
                if observation.replaces not in seen or observation.replaces in replaced:
                    raise DataError('Observation correction must replace one active observation.')
                replaced.add(observation.replaces)
            seen.add(observation.id)
        values = tuple(o for o in self.observations if o.id not in replaced) if replaced else self.observations
        if len({o.key for o in values}) != len(values):
            raise DataError('Correct the existing observation instead of adding a competing valuation.')
        return values

    @cached_property
    def index(self):
        # cached_property can enter concurrently on its first access. Publish
        # inside the lock so both callers receive the very same derived tables.
        with _build_lock(id(self)):
            fields = vars(self)
            if 'index' not in fields:
                fields['index'] = _ObservationIndex(self)
            return fields['index']


def active_observations(store):
    return store.active


class _ObservationIndex:
    """Derived lookup tables shared by consumers of one immutable store."""
    def __init__(self, store):
        self.observations, self.reviews, self.classifications = store.observations, store.reviews, store.classifications
        self.active = active_observations(store)
        self.closing_prices, self.values, self.fx = {}, {}, {}
        for observation in self.active:
            if observation.kind == 'price' and observation.side == 'close':
                series = self.closing_prices.setdefault(observation.subject, {})
                # Most dates have one close. Allocate a group only when another
                # active row competes for the same subject and date.
                previous = series.get(observation.date)
                if previous is None:
                    series[observation.date] = observation
                elif isinstance(previous, list):
                    previous.append(observation)
                else:
                    series[observation.date] = [previous, observation]
                continue
            key = observation.kind, observation.subject, observation.date, observation.side, observation.boundary
            self.values.setdefault(key, []).append(observation)
            if observation.kind == 'fx':
                self.fx.setdefault(observation.date, []).append(observation)

        self.price_dates = {subject: tuple(sorted(series)) for subject, series in self.closing_prices.items()}

    @cached_property
    def scope_rows(self):
        """Active row offsets by price subject, currency pair, or valuation scope."""
        groups = {}
        for offset, observation in enumerate(self.active):
            key = ((observation.kind, observation.currency, observation.target) if observation.kind == 'fx'
                   else (observation.kind, observation.subject))
            groups.setdefault(key, []).append(offset)
        return groups

    @cached_property
    def reciprocal_closing_pairs(self):
        """Either conversion direction needs validation when multiple closes exist."""
        reciprocal = set()
        for observations in self.fx.values():
            if len(observations) < 2:
                continue
            seen = set()
            for row in observations:
                if row.side != 'close':
                    continue
                pair = row.currency, row.target
                reverse = row.target, row.currency
                if pair in seen or reverse in seen:
                    reciprocal.update((pair, reverse))
                seen.add(pair)
        return frozenset(reciprocal)


def _existing_index(store):
    # A running session can keep an index built before Streamlit reloaded this module.
    return store if hasattr(store, 'closing_prices') else vars(store).get('index')


def index_observations(store):
    index = _existing_index(store)
    return index if index is not None else store.index


def _read_rows(rows, runs, updates, previous):
    validate_day = lru_cache(maxsize=4096)(day)
    initial = confirmations.times(runs, len(rows))
    checked = confirmations.times(updates, len(rows))
    for i, (row, old, new) in enumerate(zip(rows, initial, checked, strict=True)):
        stamp = new if new and (not old or new > old) else old
        if i < len(previous):
            observation = _saved_observation(row, previous[i], validate_day, stamp)
        elif stamp is not None:
            observation = MarketObservation(**row, confirmed=stamp)
        else:
            observation = Observation(**row)
        if stamp is not None and observation.manual:
            raise DataError('A manual value cannot be confirmed by a market download.')
        yield observation


def from_dict(raw, *, previous=(), updates=()):
    rows = raw.get('observations', ())
    runs = raw.get('market_confirmations', ())
    if previous or runs != () or updates != ():
        observations = tuple(_read_rows(rows, runs, updates, previous))
    else:
        observations = tuple(Observation(**row) for row in rows)
    return ObservationStore(
        observations,
        tuple(CoverageReview(**{**r, 'scope': HistoryScope(**r['scope'])}) for r in raw.get('reviews', ())),
        tuple(raw.get('classifications', ())), raw['version'])


_parsed_stores = OrderedDict()
_parsed_stores_lock = Lock()


def _decode_observations(content, *, previous=(), updates=()):
    # JSON shares object keys, but each close otherwise owns new copies of its
    # subject, date, currency and provenance. Keep the pool local to this read.
    @lru_cache(maxsize=8192)
    def shared_text(value):
        return value

    def share_row_text(row):
        if 'kind' in row:
            for name in ('kind', 'subject', 'date', 'currency', 'target', 'side', 'source', 'basis',
                         'listing', 'calendar', 'exchange_timezone'):
                value = row.get(name)
                if isinstance(value, str) and value:
                    row[name] = shared_text(value)
        return row

    raw = json.loads(content, object_hook=share_row_text)
    if updates != ():
        return from_dict(raw, previous=previous, updates=updates)
    return from_dict(raw, previous=previous) if previous else from_dict(raw)


def _store_for_revision(revision, load):
    """Retain two validated snapshots by the SHA-256 of their file bytes."""
    with _build_lock(revision):
        with _parsed_stores_lock:
            if revision in _parsed_stores:
                _parsed_stores.move_to_end(revision)
                return _parsed_stores[revision]
        store = load()
        with _parsed_stores_lock:
            _parsed_stores[revision] = store
            evicted = _parsed_stores.popitem(last=False) if len(_parsed_stores) > 2 else None
    # Releasing the last reference may tear down a large store and its indices.
    del evicted
    return store


def load_observations(directory):
    path = Path(directory) / FILE
    if not path.exists():
        return ObservationStore(), None
    try:
        content = path.read_bytes()
        revision = sha256(content).hexdigest()
        # A damaged optional cache must not hide otherwise valid saved valuations.
        try:
            key, updates = confirmations.read(directory, revision)
            if updates:
                return _store_for_revision(key, lambda: _decode_observations(content, updates=updates)), revision
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            pass
        return _store_for_revision(revision, lambda: _decode_observations(content)), revision
    except (ValueError, TypeError, KeyError, OSError) as exc:
        raise DataError(f'Invalid historical observations; file retained: {exc}') from exc


_observation_fields = tuple(field.name for field in fields(Observation))
_observation_values = attrgetter(*_observation_fields)
_scalar_field_types = frozenset({str, Decimal})
_text_types = frozenset({str})


def _observation_record(row):
    if type(row) in (Observation, MarketObservation):
        values = _observation_values(row)
        if _scalar_field_types.issuperset(map(type, values)):
            return dict(zip(_observation_fields, values))
    # Preserve recursive dataclass conversion for legacy or extended records.
    record = asdict(row)
    if type(row) is MarketObservation:
        record.pop('confirmed')
    return record


def _observation_records(store):
    if type(store) is ObservationStore and store.observations:
        document = asdict(replace(store, observations=()))
        document['observations'] = [_observation_record(row) for row in store.observations]
        runs = confirmations.runs(store.observations)
        if runs:
            document['market_confirmations'] = runs
        return document
    return asdict(store)


def _observation_document(store):
    encoder = json.JSONEncoder(default=str, indent=2, allow_nan=False)
    if sys.version_info >= (3, 13):
        # The accelerated encoder gained indentation support in CPython 3.13.
        return encoder.encode(_observation_records(store)) + '\n'
    # On 3.12 encode() collects millions of small indentation tokens before
    # joining them. Accumulate the same tokens directly in a text buffer.
    with StringIO() as output:
        output.writelines(encoder.iterencode(_observation_records(store)))
        output.write('\n')
        return output.getvalue()


def _saved_observation(raw, cached, validate_day, confirmed=None):
    # Compare against the actual JSON read back from the encoder. Only ordinary
    # immutable rows can be shared. Decimal bounds depend on the active context.
    expected = MarketObservation if confirmed is not None else Observation
    if type(cached) is expected and type(raw) is dict and _text_types.issuperset(map(type, raw.values())):
        values = vars(cached) | {'amount': str(cached.amount)}
        if values.pop('confirmed', None) == confirmed and raw == values:
            validate_day(raw['date'])
            decimal(raw['amount'], 'Observation')
            return cached
    if confirmed is not None:
        return MarketObservation(**raw, confirmed=confirmed)
    return Observation(**raw)


def _validated_update(content, store, expected_revision):
    with _parsed_stores_lock:
        prior = _parsed_stores.get(expected_revision)
    if (type(store) is ObservationStore and prior is not None and prior.observations
            and len(store.observations) >= len(prior.observations)
            and all(saved is current for saved, current in zip(prior.observations, store.observations))):
        return _decode_observations(content, previous=prior.observations)
    return _decode_observations(content)


def _write_history(directory, store, expected_revision, cache_key):
    content = _observation_document(store)
    validated = _validated_update(content, store, cache_key)
    revision = sha256(content.encode('utf-8')).hexdigest()
    save_document(Path(directory) / FILE, content, expected_revision)
    # Publish only after the guarded write succeeds. Readers of a different
    # file version continue to use the revision of the bytes they actually read.
    _store_for_revision(revision, lambda: validated)


def same_observation(old, new):
    """Compare every persisted field, including the exact decimal scale."""
    return (old is new or (type(old) in (Observation, MarketObservation)
            and type(new) in (Observation, MarketObservation)
            and _observation_values(old) == _observation_values(new)
            and old.amount.as_tuple() == new.amount.as_tuple()))


def _reconcile_checks(previous, store):
    """Merge checks of identical rows. A new confirmation can race an earlier correction."""
    unchanged = (len(previous.observations) == len(store.observations)
                 and previous.reviews == store.reviews and previous.classifications == store.classifications)
    advances = False
    kept = {}
    for i, (old, new) in enumerate(zip(previous.observations, store.observations)):
        if old is new:
            continue
        if not same_observation(old, new):
            unchanged = False
            continue
        if isinstance(old, MarketObservation) and (
                not isinstance(new, MarketObservation) or old.confirmed > new.confirmed):
            kept[i] = old
        elif isinstance(new, MarketObservation) and (
                not isinstance(old, MarketObservation) or old.confirmed < new.confirmed):
            advances = True
    if kept:
        rows = list(store.observations)
        for i, old in kept.items():
            rows[i] = old
        store = replace(store, observations=tuple(rows))
    if unchanged and (kept or advances):
        return store if advances else previous, True
    if kept:
        latest = {row.id: row.confirmed for row in kept.values()}
        for row in store.observations[len(previous.observations):]:
            if (row.replaces in latest and not row.manual
                    and (not isinstance(row, MarketObservation) or row.confirmed < latest[row.replaces])):
                raise DataError('Downloaded history conflicts with previously verified observations.')
    return store, False


def _comparison_base(path, expected_revision, store):
    def saved(updates=()):
        content = path.read_bytes()
        if sha256(content).hexdigest() != expected_revision:
            raise DataError('Data changed since this editor was opened. Reload before saving.')
        return _decode_observations(content, updates=updates)

    try:
        key, updates = confirmations.read(path.parent, expected_revision)
        with _parsed_stores_lock:
            previous = _parsed_stores.get(key)
        if previous is None and (updates or any(isinstance(row, MarketObservation) for row in store.observations)):
            previous = saved(updates)
        return previous, key
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        # A broken receipt cannot authorize a price change. Independent
        # manual additions and classification edits remain available.
        original = saved()
        length = len(original.observations)
        if (store.observations[:length] != original.observations
                or any(not row.manual for row in store.observations[length:])):
            raise DataError('Invalid market confirmation cache.') from None
        return original, expected_revision


def save_observations(directory, store, expected_revision):
    if expected_revision is None:
        return _write_history(directory, store, None, None)
    path = Path(directory) / FILE
    with workspace_lock(directory):
        previous, key = _comparison_base(path, expected_revision, store)
        if previous is not None and type(store) is ObservationStore:
            store, only_checks = _reconcile_checks(previous, store)
            if only_checks:
                if store is not previous:
                    checked_key = confirmations.publish(path, expected_revision, store.observations)
                    _store_for_revision(checked_key, lambda: store)
                return
        return _write_history(directory, store, expected_revision, key)


def add_observation(store, observation):
    existing = next((o for o in store.observations if o.id == observation.id), None)
    if existing:
        if existing != observation:
            raise DataError('Observation ID already has different evidence.')
        return store
    return replace(store, observations=(*store.observations, observation))


def _rate_evidence(store, source, target, stamp, side):
    if source == target:
        return Decimal(1), ()
    index = _existing_index(store)
    values = (index.fx.get(stamp, ()) if index is not None else
              [o for o in active_observations(store) if o.kind == 'fx' and o.date == stamp])
    direct, inverse = [], []
    for row in values:
        if row.side != side:
            continue
        if row.currency == source and row.target == target:
            direct.append(row)
        elif row.currency == target and row.target == source:
            inverse.append(row)
    # Legacy subjects can differ even when the economic pair is identical.
    for rows in (direct, inverse):
        if len(rows) > 1 and any(row.amount != rows[0].amount for row in rows[1:]):
            raise DataError('Conflicting historical FX observations for the same currency pair.')
    if direct and inverse and abs(direct[0].amount*inverse[0].amount-1) > Decimal('1e-8'):
        raise DataError('Conflicting direct and inverse historical FX observations.')
    if direct:
        return direct[0].amount, direct
    return (1/inverse[0].amount, inverse) if inverse else (None, ())


def rate(store, source, target, stamp, *, side='close'):
    """Flow-specific before and after values never supply a dated conversion."""
    return _rate_evidence(store, source, target, stamp, side)[0]


def lookup(store, kind, subject, stamp, *, side='close', boundary='', currency=None):
    index = _existing_index(store)
    if index is None:
        # A single manual correction or supplied valuation need not index the entire history.
        matches = [o for o in active_observations(store) if o.kind == kind and o.subject == subject
                   and o.date == stamp and o.side == side and o.boundary == boundary
                   and (currency is None or o.currency == currency)]
        return matches[0] if len(matches) == 1 else None
    if kind == 'price' and side == 'close':
        series = index.closing_prices.get(subject)
        values = series.get(stamp, ()) if series is not None else ()
    else:
        values = index.values.get((kind, subject, stamp, side, boundary), ())
    if not isinstance(values, (list, tuple)):
        row = values
    elif len(values) == 1:
        row = values[0]
    elif not values:
        return None
    else:
        matches = [o for o in values if o.boundary == boundary and (currency is None or o.currency == currency)]
        return matches[0] if len(matches) == 1 else None
    return row if row.boundary == boundary and (currency is None or row.currency == currency) else None


class ObservationFX:
    """Adapt explicit dated FX to the existing acquisition-cost interface."""
    def __init__(self, store, fallback=None):
        self.store, self.fallback = index_observations(store), fallback

    def get(self, source, target, stamp):
        from portfolio_app.market.fx import DatedRate
        from portfolio_app.market.observation_sources import saved_origin
        value, rows = _rate_evidence(self.store, source, target, stamp, 'close')
        if value is not None:
            if not rows:
                return DatedRate(1., stamp, 'Same currency')
            pair = f'{rows[0].currency}/{rows[0].target}'
            label = f'Saved {pair} close' if rows[0].currency == source else f'Inverse of saved {pair} close'
            # Keep free-form notes in the original record. Only attribute
            # the automatic download label when every selected row agrees.
            if all(row.source == 'manual' or row.source.startswith('manual: ') for row in rows):
                label += ' · Manual'
            elif all(row.source == rows[0].source for row in rows):
                if publisher := saved_origin('fx', rows[0].source):
                    label += ' · ' + publisher
            return DatedRate(float(value), stamp, label)
        return self.fallback.get(source, target, stamp) if self.fallback else DatedRate(note='Supply dated FX for cost comparison.')
