"""Optional securities evidence and Decimal FIFO replay, independent of the UI.

Records are retained once. Only explicitly selected records affect balances;
review receipts retain previous selections. An opening is a boundary, not a buy.
"""
from bisect import bisect_right
from copy import copy, deepcopy
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from decimal import Decimal, localcontext
from hashlib import sha256
from operator import itemgetter
import json

from portfolio_app.derivatives.derivative_types import decimal, identifier, iso_date
from portfolio_app.portfolio.holdings import DataError

ZERO = Decimal(0)
KINDS = {'opening', 'checkpoint', 'inventory_in', 'inventory_out', 'buy', 'sell', 'distribution', 'split', 'transfer', 'fee', 'tax', 'cost', 'note', 'void', 'transfer_in', 'transfer_out', 'swap', 'reward', 'asset_fee'}


def _exact_sum(values):
    """Sum finite recorded decimals without rounding a quantity/remainder."""
    values = tuple(values)
    if not values:
        return ZERO
    with localcontext() as context:
        context.prec = max(context.prec,
            max(value.adjusted() for value in values)
            - min(value.as_tuple().exponent for value in values) + len(str(len(values))) + 2)
        return sum(values, ZERO)


def _difference(total, part):
    return _exact_sum((total, part.copy_negate()))


def number(value, label, *, optional=False, positive=False):
    if value is None and optional:
        return None
    result = decimal(value, label)
    if result < 0 or (positive and result == 0):
        raise DataError(f'{label} must be {"positive" if positive else "nonnegative"}.')
    return result


def day(value, *, optional=False):
    iso_date(value, optional=optional)
    if value and value > date.today().isoformat():
        raise DataError('History cannot be future dated.')
    return value


def denomination(value, *, optional=False):
    import re
    if optional and value == '':
        return
    if not isinstance(value, str) or not re.fullmatch('[A-Z]{3}', value):
        raise DataError('Use a three-letter currency.')


@dataclass(frozen=True)
class Charge:
    amount: Decimal | None
    currency: str
    date: str = ''
    kind: str = 'fee'
    external: bool = False

    def __post_init__(self):
        object.__setattr__(self, 'amount', number(self.amount, 'Charge', optional=True))
        denomination(self.currency); day(self.date, optional=True)
        if self.kind not in ('fee', 'tax') or type(self.external) is not bool:
            raise DataError('Invalid charge kind or funding source.')


@dataclass(frozen=True)
class AssetCharge:
    position_id: str
    quantity: Decimal

    def __post_init__(self):
        identifier(self.position_id)
        object.__setattr__(self, 'quantity', number(self.quantity, 'Asset fee quantity', positive=True))


@dataclass(frozen=True)
class SecurityLot:
    id: str
    quantity: Decimal
    costs: tuple[dict, ...] = ()
    exact: bool = True
    date: str = ''
    sequence: int = 0

    def __post_init__(self):
        from portfolio_app.performance.cost_basis import validate_components
        identifier(self.id)
        object.__setattr__(self, 'quantity', number(self.quantity, 'Lot quantity', positive=True))
        object.__setattr__(self, 'costs', tuple(deepcopy(self.costs)))
        if self.costs:
            validate_components(list(self.costs))
            if _exact_sum(Decimal(p['shares']) for p in self.costs) != self.quantity:
                raise DataError('Purchase cost quantities do not match the recorded shares.')
        day(self.date, optional=True)
        if type(self.exact) is not bool:
            raise DataError('Invalid lot certainty.')


@dataclass(frozen=True)
class TradeLot(SecurityLot):
    """Replay-only origin retained when FIFO partitions, transfers or splits a lot."""
    purchased: bool = False
    estimated: bool = False


@dataclass(frozen=True)
class SecurityEvent:
    id: str
    kind: str
    date: str = ''
    sequence: int = 0
    quantity: Decimal = ZERO
    price: Decimal | None = None
    amount: Decimal | None = None
    currency: str = ''
    charges: tuple[Charge, ...] = ()
    charges_known: bool = False
    lots: tuple[SecurityLot, ...] = ()
    costs: tuple[dict, ...] = ()
    other_position_id: str = ''
    value_date: str = ''
    replaces: str = ''
    source: str = 'manual'
    note: str = ''
    received_quantity: Decimal = ZERO
    valuation_amount: Decimal | None = None
    valuation_currency: str = ''
    asset_charges: tuple[AssetCharge, ...] = ()
    timestamp_utc: str = ''
    group_id: str = ''
    observed_at: str = ''
    flow_classification: str = ''
    valuation_quality: str = 'recorded'
    valuation_source: str = ''
    estimated: bool = False
    order_domain: str = ''
    order_time: str = ''

    def __post_init__(self):
        if not isinstance(self.order_domain, str) or not isinstance(self.order_time, str):
            raise DataError('Invalid transaction ordering metadata.')
        if type(self.estimated) is not bool:
            raise DataError('Invalid transaction estimate flag.')
        if self.kind == 'checkpoint' and (self.charges or self.asset_charges or self.price is not None or self.amount is not None):
            raise DataError('A checkpoint is a balance, not a cash transaction or fee.')
        if self.flow_classification not in ('', 'unresolved', 'external'):
            raise DataError('Invalid inventory flow classification.')
        if self.kind in ('inventory_in', 'inventory_out') and not self.flow_classification:
            raise DataError('Inventory needs an explicit flow classification.')
        if self.kind not in ('inventory_in', 'inventory_out') and self.flow_classification:
            raise DataError('Only inventory movements have a flow classification.')
        if self.valuation_quality not in ('recorded', 'estimated'):
            raise DataError('Invalid valuation quality.')
        if self.valuation_quality == 'estimated' and (self.valuation_amount is None or not self.valuation_source):
            raise DataError('Estimated valuations require an amount and source.')
        if self.observed_at:
            from datetime import datetime
            observed = datetime.fromisoformat(self.observed_at.replace('Z', '+00:00'))
            if self.kind not in ('opening', 'checkpoint') or observed.tzinfo is None or observed.date().isoformat() > self.date:
                raise DataError('Balance observation must precede its reporting boundary.')
        object.__setattr__(self, 'received_quantity', number(self.received_quantity, 'Received quantity'))
        object.__setattr__(self, 'valuation_amount', number(self.valuation_amount, 'Valuation', optional=True))
        denomination(self.valuation_currency, optional=True)
        if self.valuation_amount is not None and not self.valuation_currency:
            raise DataError('A monetary valuation requires its currency.')
        object.__setattr__(self, 'asset_charges', tuple(self.asset_charges))
        if any(not isinstance(c, AssetCharge) for c in self.asset_charges):
            raise DataError('Invalid asset fee.')
        if self.timestamp_utc:
            from datetime import datetime, timezone
            stamp = datetime.fromisoformat(self.timestamp_utc.replace('Z', '+00:00'))
            if stamp.tzinfo is None or stamp.astimezone(timezone.utc).date().isoformat() != self.date:
                raise DataError('Execution timestamp must match the UTC accounting date.')
        identifier(self.id); day(self.date, optional=True); iso_date(self.value_date, optional=True)
        if self.kind not in KINDS or type(self.sequence) is not int or self.sequence < 0:
            raise DataError('Invalid security event kind or order.')
        for name in ('quantity', 'price', 'amount'):
            object.__setattr__(self, name, number(getattr(self, name), name, optional=name != 'quantity'))
        denomination(self.currency, optional=True)
        for name, cls in (('charges', Charge), ('lots', SecurityLot)):
            values = tuple(getattr(self, name))
            if any(not isinstance(item, cls) for item in values):
                raise DataError(f'Invalid {name}.')
            object.__setattr__(self, name, values)
        if type(self.charges_known) is not bool:
            raise DataError('Confirm whether charges are complete.')
        if self.value_date and (not self.date or self.value_date < self.date):
            raise DataError('Settlement date must be on or after the trade date.')
        if self.price is not None and self.amount is not None and self.kind in ('buy', 'sell'):
            if self.quantity * self.price != self.amount:
                raise DataError('Gross total must equal quantity times price; enter fees separately.')
        if self.costs:
            from portfolio_app.performance.cost_basis import validate_components
            validate_components(list(self.costs))
        object.__setattr__(self, 'costs', tuple(deepcopy(self.costs)))
        for name in ('other_position_id', 'replaces', 'source', 'note'):
            if not isinstance(getattr(self, name), str):
                raise DataError(f'{name} must be text.')

    @property
    def gross(self):
        return self.amount if self.amount is not None else self.quantity * self.price if self.price is not None else None


@dataclass(frozen=True)
class HistoryReview:
    id: str
    active_ids: tuple[str, ...]
    date: str
    resolution: str
    # Legacy completeness metadata is preserved on reload, never used as a gate.
    complete_from: str = ''
    complete_through: str = ''
    facts_fingerprint: str = ''

    def __post_init__(self):
        identifier(self.id); day(self.date)
        day(self.complete_from, optional=True); day(self.complete_through, optional=True)
        object.__setattr__(self, 'active_ids', tuple(self.active_ids))
        if self.resolution not in ('accept', 'boundary', 'record'):
            raise DataError('Unknown history resolution.')
        if bool(self.complete_from) != bool(self.complete_through) or self.complete_from > self.complete_through:
            raise DataError('Completeness requires a valid reviewed interval.')


@dataclass(frozen=True)
class SecurityBook:
    position_id: str
    instrument_id: str
    source_summary: tuple[str, ...]
    account_id: str = ''
    records: tuple[SecurityEvent, ...] = ()
    active_ids: tuple[str, ...] = ()
    reviews: tuple[HistoryReview, ...] = ()
    cash_from: str = ''
    custody_id: str = ''
    source_exact: bool = False

    def __post_init__(self):
        identifier(self.position_id); identifier(self.instrument_id)
        if type(self.source_exact) is not bool:
            raise DataError('Invalid holding fingerprint source.')
        object.__setattr__(self, 'source_summary', tuple(self.source_summary))
        if len(self.source_summary) != 3 or any(not isinstance(x, str) for x in self.source_summary):
            raise DataError('History requires the original holding fingerprint.')
        for name, cls in (('records', SecurityEvent), ('reviews', HistoryReview)):
            values = tuple(getattr(self, name))
            if any(not isinstance(item, cls) for item in values):
                raise DataError(f'Invalid history {name}.')
            object.__setattr__(self, name, values)
        object.__setattr__(self, 'active_ids', tuple(self.active_ids))
        ids = [e.id for e in self.records]
        if len(set(ids)) != len(ids) or len(set(self.active_ids)) != len(self.active_ids) or set(self.active_ids) - set(ids):
            raise DataError('Duplicate or missing security record identity.')
        seen = set()
        for event in self.records:
            if event.replaces and event.replaces not in seen:
                raise DataError('Correction must refer to an earlier retained record.')
            seen.add(event.id)
        if any(set(r.active_ids) - set(ids) for r in self.reviews):
            raise DataError('Review refers to missing evidence.')
        day(self.cash_from, optional=True)
        if self.account_id:
            identifier(self.account_id)

    @property
    def active(self):
        selected = set(self.active_ids)
        return any(e.id in selected and e.kind != 'void' for e in self.records)

    @property
    def account_scope(self) -> tuple[str, str] | None:
        """Filter by custody when recorded, even if several depots share cash."""
        if self.custody_id:
            return ('custody', self.custody_id)
        if self.account_id:
            return ('account', self.account_id)
        return None



def book_from_dict(raw):
    fields = dict(raw)
    fields['records'] = tuple(event_from_dict(e) for e in raw.get('records', ()))
    fields['reviews'] = tuple(HistoryReview(**r) for r in raw.get('reviews', ()))
    return SecurityBook(**fields)


def event_from_dict(raw):
    fields = dict(raw)
    fields['charges'] = tuple(Charge(**c) for c in raw.get('charges', ()))
    fields['lots'] = tuple(SecurityLot(**lot) for lot in raw.get('lots', ()))
    fields['asset_charges'] = tuple(AssetCharge(**c) for c in raw.get('asset_charges', ()))
    return SecurityEvent(**fields)


def latest_records(book, *, ignore=()):
    """Latest proposals per lineage, ignoring explicitly rejected proposals."""
    exclusions = {e.id: e.replaces for e in book.records
                  if e.kind == 'void' and e.source == 'review_exclusion' and e.id in book.active_ids}
    ignored = set(ignore) | exclusions.keys() | set(exclusions.values())
    roots, latest = {}, {}
    for event in book.records:
        root = roots[event.replaces] if event.replaces else event.id
        roots[event.id] = root
        if event.id not in ignored:
            latest[root] = event
    return roots, latest


CONFIRMED_SOURCES = {'holding_snapshot', 'holding_confirmation', 'legacy_confirmation', 'holdings_import'}


def current_records(book):
    """Latest retained versions, excluding removed entries and internal boundaries."""
    active = set(book.active_ids)
    # Once replaced by reviewed trades, the automatic holding snapshot is audit
    # evidence only. Keep explicit corrections visible until separately resolved.
    return tuple(event for event in latest_records(book)[1].values()
                 if event.kind != 'void' and event.source != 'confirmed_zero_start'
                 and not (event.source in CONFIRMED_SOURCES and event.id not in active
                          and (not event.replaces or any(event.id in r.active_ids for r in book.reviews))))


def selected_events(book):
    selected = set(book.active_ids)
    records = [e for e in book.records if e.id in selected]
    replaced = {e.replaces for e in records if e.replaces}
    if replaced.intersection(selected):
        raise DataError('Select a correction or its original, not both.')
    # Python's stable sort retains the original record order for ties. Looking
    # each event up in the full tuple made every historical replay quadratic.
    return tuple(sorted((e for e in records if e.kind != 'void'), key=lambda e: (e.date, e.sequence)))


def append_evidence(book, records):
    known = {e.id: e for e in book.records}
    result = list(book.records)
    for record in records:
        if record.id in known:
            if record != known[record.id]:
                raise DataError('Record identity already has different facts.')
            continue
        result.append(record); known[record.id] = record
    return replace(book, records=tuple(result))


@dataclass(frozen=True)
class SecurityBalance:
    quantity: Decimal = ZERO
    lots: tuple[SecurityLot, ...] = ()
    boundary: str = ''
    issues: tuple[str, ...] = ()

    @property
    def has_issues(self):
        return bool(self.issues)

    @property
    def costs(self):
        from portfolio_app.performance.cost_basis import component
        # A lot with no recorded basis still owns its shares. Omitting it
        # would present the known portion of a mixed holding as its total cost.
        return tuple(p for lot in self.lots for p in (lot.costs or (component(lot.quantity, None, ''),)))


@dataclass(frozen=True)
class SecurityCash:
    id: str
    position_id: str
    account_id: str
    date: str
    sequence: int
    currency: str
    amount: Decimal | None
    kind: str
    value_date: str = ''
    external: bool = False
    event_id: str = ''
    estimated: bool = False


@dataclass(frozen=True)
class SecuritiesState:
    positions: dict[str, SecurityBalance]
    cash: tuple[SecurityCash, ...]
    disposals: tuple['SecurityDisposal', ...] = ()


@dataclass(frozen=True)
class SecurityDisposal:
    event_id: str
    position_id: str
    date: str
    kind: str
    lots: tuple[SecurityLot, ...]


def _proportion(amount, quantity, total):
    # Multiply exactly before dividing. Computing quantity / total first loses
    # exact results such as 30 * (1 / 3). Only a nonterminating quotient rounds.
    with localcontext() as context:
        context.prec = max(context.prec, len(amount.as_tuple().digits) + len(quantity.as_tuple().digits))
        product = amount * quantity
    return product / total


def opening_costs(row, quantity):
    """Allocate a proven historical reconciliation to its opening lot's unit weights."""
    from portfolio_app.performance.cost_basis import ReconciledPurchases, active_components

    parts = active_components(row)
    if not isinstance(parts, ReconciledPurchases):
        return tuple(parts)
    count = parts.count_at_reconciliation
    confirmed = parts.confirmed_balance
    later = (Decimal(part['shares']) for part in parts[count:])
    if _exact_sum((confirmed, *later)) != quantity:
        raise DataError('Opening quantity differs from the reconciled purchase balance.')
    return tuple(allocate_opening_units(parts, count, confirmed))


def allocate_opening_units(parts, count, confirmed):
    """Bind proven aggregate unit weights to an opening, retaining original money and FX."""
    units = [Decimal(part['shares']) for part in parts[:count]]
    recorded = _exact_sum(units)
    positive = [i for i, value in enumerate(units) if value]
    if not positive:
        raise DataError('Reconciled purchase records have no units.')

    # The CSV keeps the entered purchase quantities. The aggregate opening lot
    # must total the confirmed balance and preserve each original cost and FX.
    # Use proportional weights and the same last-component remainder as a lot split.
    result = list(parts)
    assigned = ZERO
    with localcontext() as context:
        # Keep a very small final component positive beside a much larger one.
        context.prec = max(context.prec, confirmed.adjusted() - min(units[i].adjusted() for i in positive)
                           + len(str(count)) + 3)
        for i in positive:
            weight = (_difference(confirmed, assigned) if i == positive[-1]
                      else _proportion(units[i], confirmed, recorded))
            result[i] = {**parts[i], 'shares': str(weight)}
            assigned = _exact_sum((assigned, weight))
    return result


def recorded_balance(row, state):
    """Read the current units and dated costs from their authoritative source."""
    if state is not None:
        return state.quantity, state.costs
    from portfolio_app.performance.cost_basis import opening_cost_row
    row = opening_cost_row(row)
    quantity = Decimal(row['shares'])
    price = row.get('acquisition_price')
    with localcontext() as context:
        if price:
            context.prec = max(context.prec, len(quantity.as_tuple().digits) + len(Decimal(price).as_tuple().digits))
        costs = opening_costs(row, quantity)
    return quantity, costs


def history_holding(holdings, position_id):
    matching = holdings.loc[holdings.position_id.eq(position_id)]
    if len(matching) != 1:
        raise DataError('The selected holding no longer exists. Reload the portfolio.')
    return matching.iloc[0]


def opening_defaults(journal, book, holdings):
    """Exact, aggregate opening balance for a history form's unchanged defaults."""
    row = history_holding(holdings, book.position_id)
    state = replay_securities(journal.securities).positions[book.position_id] if book.active else None
    quantity, costs = recorded_balance(row, state)
    return balance_defaults(quantity, costs)


def balance_defaults(quantity, costs):
    # Zero amounts do not determine the denomination of a nonzero total.
    relevant = [p for p in costs if p['amount'] == '' or Decimal(p['amount'])]
    currencies = {p['currency'] for p in relevant or costs}
    currency = next(iter(currencies)) if len(currencies) == 1 else ''
    amount = None
    if (currency or len(relevant) <= 1) and all(p['amount'] != '' for p in costs):
        amount = _exact_sum(Decimal(p['amount']) for p in costs)
    return dict(quantity=quantity, amount=amount, currency=currency, costs=costs)


def _partition_lot(lot, quantity):
    """Split once; derive the remainder instead of independently scaling it."""
    if quantity == lot.quantity:
        return lot, None
    taken, remaining = deepcopy(lot.costs), deepcopy(lot.costs)
    positive = [i for i, part in enumerate(lot.costs) if Decimal(part['shares'])]
    assigned = ZERO
    for i, (source, used, rest) in enumerate(zip(lot.costs, taken, remaining)):
        units = Decimal(source['shares'])
        # Fees carry zero shares. Give the last quantity-bearing component the
        # exact remainder so component shares total the requested disposal.
        used_units = (_difference(quantity, assigned) if i == positive[-1]
                      else _proportion(units, quantity, lot.quantity)) if units else ZERO
        assigned = _exact_sum((assigned, used_units))
        used['shares'], rest['shares'] = str(used_units), str(_difference(units, used_units))
        if not lot.exact:
            # A partial sale of an aggregate opening still cannot invent FIFO
            # costs or converted costs that were never supplied per lot.
            used['amount'] = rest['amount'] = ''
            used['conversions'], rest['conversions'] = {}, {}
            continue
        if source['amount'] != '':
            amount = Decimal(source['amount'])
            part = _proportion(amount, quantity, lot.quantity)
            used['amount'], rest['amount'] = str(part), str(_difference(amount, part))
        for currency, conversion in source.get('conversions', {}).items():
            amount = Decimal(conversion['amount'])
            part = _proportion(amount, quantity, lot.quantity)
            used['conversions'][currency]['amount'] = str(part)
            rest['conversions'][currency]['amount'] = str(_difference(amount, part))
    return (replace(lot, quantity=quantity, costs=taken),
            replace(lot, quantity=_difference(lot.quantity, quantity), costs=remaining))


def _consume(lots, quantity):
    remaining, moved = list(lots), []
    while quantity:
        if not remaining:
            raise DataError('Sale or transfer exceeds the recorded quantity. Supply missing history.')
        lot = remaining.pop(0)
        take = min(quantity, lot.quantity)
        used, rest = _partition_lot(lot, take)
        moved.append(used)
        if rest is not None:
            remaining.insert(0, rest)
        quantity -= take
    return tuple(remaining), tuple(moved)


@dataclass(frozen=True, slots=True)
class _SecurityClose:
    quantity: Decimal
    boundary: str
    has_issues: bool


class _ClosingHistory:
    """Dated valuation inputs from successful batches of the canonical FIFO replay."""

    def __init__(self):
        self.by_position = {}
        self.offset = 0

    def collect(self, changes, book, event, states):
        for identity in affected_positions(book, event):
            state = states[identity]
            changes[identity, event.date] = _SecurityClose(state.quantity, state.boundary, state.has_issues)

    def commit(self, changes, offset):
        # A timeline advances by whole dates. Same-day changes in this batch
        # already contain the final state, including changes made by other books.
        for (identity, stamp), close in changes.items():
            self.by_position.setdefault(identity, []).append((stamp, close))
        self.offset = offset

    def positions(self, identities, stamp):
        result = {}
        for identity in identities:
            rows = self.by_position.get(identity, ())
            index = bisect_right(rows, stamp, key=itemgetter(0))
            if index:
                result[identity] = rows[index-1][1]
        return result


class _SecurityReplay:
    """Advance the canonical FIFO replay, committing only a successful batch."""

    def __init__(self, books):
        books = tuple(books)
        self.owners = {b.position_id: b for b in books}
        self.state = SecuritiesState({b.position_id: SecurityBalance() for b in books if b.active}, (), ())
        self.events = [(b, e) for b in books for e in selected_events(b)]
        self.events.sort(key=lambda pair: (pair[1].date, pair[1].sequence, pair[0].position_id))
        self.offset = 0
        self._latest_cash_date = ''

    def advance(self, as_of=None, sequence=None, *, closings=None):
        from portfolio_app.performance.cost_basis import component
        owners = self.owners
        states = dict(self.state.positions)
        new_cash, new_disposals = [], []
        changes = {}
        offset = self.offset
        with localcontext() as context:
            context.prec = 60
            for index in range(self.offset, len(self.events)):
                book, e = self.events[index]
                if not e.date:
                    raise DataError('An undated record can be saved as evidence but cannot be activated.')
                if as_of and (e.date > as_of or (e.date == as_of and sequence is not None and e.sequence > sequence)):
                    break
                offset = index + 1
                # Charges in units are consumed before the main movement, once.
                for charge in e.asset_charges:
                    payer = states.get(charge.position_id)
                    if payer is None or not payer.boundary:
                        raise DataError('An asset fee needs an activated paying position and opening inventory.')
                    remaining, paid = _consume(payer.lots, charge.quantity)
                    states[charge.position_id] = replace(payer, lots=remaining, quantity=payer.quantity-charge.quantity)
                    new_disposals.append(SecurityDisposal(e.id, charge.position_id, e.date, 'asset_fee', paid))
                state = states[book.position_id]
                if e.kind not in ('opening', 'checkpoint') and not state.boundary:
                    raise DataError('Start history with an explicit opening snapshot, including zero.')
                lots, issues = state.lots, list(state.issues)
                if e.kind in ('opening', 'checkpoint'):
                    if not e.quantity and (e.amount or any(p['amount'] and Decimal(p['amount']) for p in e.costs)):
                        raise DataError('Positive acquisition cost requires positive opening quantity.')
                    if e.lots:
                        if sum((lot.quantity for lot in e.lots), ZERO) != e.quantity:
                            raise DataError('Opening lots must total the snapshot quantity.')
                        if any(not lot.date or lot.date > e.date for lot in e.lots):
                            raise DataError('Opening lots cannot be acquired after the snapshot.')
                        lots = tuple(sorted(e.lots, key=lambda lot: (lot.date, lot.sequence)))
                    else:
                        costs = e.costs or (component(e.quantity, e.amount, e.currency),)
                        # A supplied aggregate estimate may be apportioned, still
                        # labelled estimated. It does not establish original lots.
                        estimated = any(p.get('quality') == 'estimated' for p in costs)
                        lots = (SecurityLot(e.id, e.quantity, costs, estimated),) if e.quantity else ()
                    states[book.position_id] = SecurityBalance(e.quantity, lots, e.date)
                    if closings is not None and index >= closings.offset:
                        closings.collect(changes, book, e, states)
                    continue
                if e.kind in ('buy', 'sell', 'split', 'transfer', 'transfer_in', 'transfer_out', 'inventory_in', 'inventory_out', 'swap', 'reward', 'asset_fee') and not e.quantity:
                    raise DataError('Trade, split and transfer quantities must be positive.')
                if e.kind in ('transfer_in', 'inventory_in'):
                    if e.lots:
                        if sum((lot.quantity for lot in e.lots), ZERO) != e.quantity:
                            raise DataError('Transferred lots must equal transferred units.')
                        incoming = e.lots
                    else:
                        costs = e.costs or (component(e.quantity, None, e.currency),)
                        estimated = any(p.get('quality') == 'estimated' for p in costs)
                        origin = costs[0].get('purchase_origin')
                        if origin in ('exchange_receipt', 'unpaid_receipt'):
                            purchased = origin == 'exchange_receipt'
                            incoming = (TradeLot(e.id, e.quantity, costs, purchased or estimated,
                                                 e.date, e.sequence, purchased=purchased, estimated=estimated),)
                        else:
                            incoming = (SecurityLot(e.id, e.quantity, costs, estimated, e.date, e.sequence),)
                    lots = tuple(sorted((*lots, *incoming), key=lambda lot: (lot.date, lot.sequence)))
                elif e.kind == 'reward':
                    costs = (component(e.quantity, e.valuation_amount, e.valuation_currency, e.date),)
                    if e.valuation_quality == 'estimated':
                        costs[0].update(quality='estimated', source=e.valuation_source)
                    lots = (*lots, TradeLot(e.id, e.quantity, costs, True, e.date, e.sequence))
                elif e.kind == 'buy':
                    costs = [component(e.quantity, e.gross, e.currency, e.date)]
                    # Cost components partition quantity. Additional charges carry zero units.
                    costs.extend(component(0, c.amount, c.currency, c.date or e.date) for c in e.charges if c.kind == 'fee')
                    if not e.charges_known:
                        costs.append(component(0, None, e.currency, e.date))
                    lots = (*lots, TradeLot(e.id, e.quantity, tuple(costs), True, e.date, e.sequence,
                                           purchased=True, estimated=e.estimated))
                elif e.kind == 'transfer' and e.other_position_id == book.position_id and book.custody_id.startswith('aggregate:'):
                    # Explicit aggregate scope: owned principal never leaves this
                    # asset's inventory. Asset/fiat charges still apply once.
                    pass
                elif e.kind in ('sell', 'transfer', 'transfer_out', 'inventory_out', 'swap', 'asset_fee'):
                    lots, moved = _consume(lots, e.quantity)
                    new_disposals.append(SecurityDisposal(e.id, book.position_id, e.date, e.kind, moved))
                    if e.kind == 'swap':
                        destination = owners.get(e.other_position_id)
                        other = states.get(e.other_position_id)
                        if destination is None or other is None or not other.boundary or destination.instrument_id == book.instrument_id or not e.received_quantity:
                            raise DataError('A swap needs another asset with an activated opening and received quantity.')
                        costs = (component(e.received_quantity, e.valuation_amount, e.valuation_currency, e.date),)
                        if e.valuation_quality == 'estimated':
                            costs[0].update(quality='estimated', source=e.valuation_source)
                        received = TradeLot(e.id+':received', e.received_quantity, costs, True, e.date, e.sequence,
                                            purchased=True, estimated=e.valuation_quality == 'estimated' or e.estimated)
                        states[destination.position_id] = replace(other, quantity=other.quantity+e.received_quantity,
                            lots=tuple(sorted((*other.lots, received), key=lambda lot: (lot.date, lot.sequence))))
                    if e.kind == 'transfer':
                        destination = owners.get(e.other_position_id)
                        other = states.get(e.other_position_id)
                        if destination is None or other is None or not other.boundary or destination.instrument_id != book.instrument_id or destination == book:
                            raise DataError('A transfer needs another activated holding of the same instrument with an opening snapshot.')
                        states[destination.position_id] = replace(other, quantity=other.quantity+e.quantity,
                            lots=tuple(sorted((*other.lots, *moved), key=lambda lot: (lot.date, lot.sequence))))
                elif e.kind == 'split':
                    lots = tuple(replace(lot, quantity=lot.quantity * e.quantity,
                        costs=tuple({**deepcopy(p), 'shares': str(Decimal(p['shares']) * e.quantity)} for p in lot.costs)) for lot in lots)
                elif e.kind == 'cost':
                    if not state.quantity and e.amount:
                        raise DataError('Positive remaining cost requires a positive holding.')
                    costs = e.costs or (component(state.quantity, e.amount, e.currency),)
                    lots = (SecurityLot(e.id, state.quantity, costs, False),) if state.quantity else ()
                elif e.kind == 'note':
                    issues.append(e.note or 'Unresolved historical event')
                quantity = sum((lot.quantity for lot in lots), ZERO)
                states[book.position_id] = replace(state, quantity=quantity, lots=tuple(lots), issues=tuple(issues))
                if e.kind in ('buy', 'sell', 'distribution', 'fee', 'tax'):
                    denomination(e.currency)
                    gross = e.gross if e.kind in ('buy', 'sell') else e.amount
                    sign = -1 if e.kind in ('buy', 'fee', 'tax') else 1
                    new_cash.append(SecurityCash(e.id, book.position_id, book.account_id, e.date, e.sequence,
                        e.currency, None if gross is None else sign*gross, e.kind, e.value_date, event_id=e.id,
                        estimated=e.estimated and gross is not None))
                for i, c in enumerate(e.charges):
                    new_cash.append(SecurityCash(f'{e.id}:charge:{i}', book.position_id, book.account_id,
                        c.date or e.date, e.sequence, c.currency, None if c.amount is None else -c.amount,
                        c.kind, external=c.external, event_id=e.id, estimated=e.estimated and bool(c.amount)))
                if e.kind in ('buy', 'sell', 'distribution') and not e.charges_known:
                    new_cash.append(SecurityCash(f'{e.id}:unknown-charges', book.position_id, book.account_id,
                        e.date, e.sequence, e.currency, None, 'fee', event_id=e.id))
                if closings is not None and index >= closings.offset:
                    closings.collect(changes, book, e, states)
        cash = self.state.cash + tuple(new_cash)
        disposals = self.state.disposals + tuple(new_disposals)
        latest = max((posting.date for posting in new_cash), default='')
        latest = max(self._latest_cash_date, latest)
        # Only a separately dated posting can still be pending after its event.
        visible_cash = tuple(p for p in cash if p.date <= as_of) if as_of and as_of < latest else cash
        snapshot = SecuritiesState(dict(states), visible_cash, disposals)
        self.state = SecuritiesState(states, cash, disposals)
        self.offset = offset
        self._latest_cash_date = latest
        if changes:
            closings.commit(changes, offset)
        return snapshot


def replay_securities(books, *, as_of=None, sequence=None):
    """Replay activated facts; unknown money never substitutes for zero."""
    return _SecurityReplay(books).advance(as_of, sequence)


class SecurityTimeline:
    """Dated snapshots from resumable forward replay, for queries in any order.

    Charges can settle on another date, so snapshots filter cash by its own date
    while the cursor retains future cash postings. Recent snapshots retain a
    resumable cursor at the same date. Each visible snapshot owns its positions
    mapping and never sees subsequent advances.
    """

    MAX_SNAPSHOTS = 64

    def __init__(self, books):
        from collections import OrderedDict
        self._closings = _ClosingHistory()
        self._validated_index = 0
        self.books = tuple(books)
        self.replay = _SecurityReplay(self.books)
        self.dates = sorted({e.date for _, e in self.replay.events} |
                            {c.date for _, e in self.replay.events for c in e.charges if c.date})
        self._initial = copy(self.replay)
        self.snapshots = OrderedDict({0: replace(self.replay.state, positions=dict(self.replay.state.positions))})
        self._cursors = {}
        self._cursor_index = 0
        self._complete = None

    def at(self, stamp=None):
        index = len(self.dates) if stamp is None else bisect_right(self.dates, stamp)
        if index == len(self.dates) and self._complete is not None:
            return self._complete
        if index in self.snapshots:
            self.snapshots.move_to_end(index)
            return self.snapshots[index]
        cursor = self.replay
        if index != self._cursor_index + 1:
            # A visible snapshot can omit future-dated charges. Resume the closest
            # preceding private state, including pending postings and event offset.
            prior = max((i for i in self._cursors if i < index), default=0)
            if index < self._cursor_index or prior > self._cursor_index:
                cursor = copy(self._cursors.get(prior, self._initial))
        snapshot = (cursor.advance(self.dates[index-1], closings=self._closings) if index else
                    replace(cursor.state, positions=dict(cursor.state.positions)))
        self._validated_index = max(self._validated_index, index)
        self.replay, self._cursor_index = cursor, index
        if index == len(self.dates):
            self._complete = snapshot
        self.snapshots[index] = snapshot
        # advance replaces its state and never mutates a previously saved one.
        self._cursors[index] = copy(cursor)
        while len(self.snapshots) > self.MAX_SNAPSHOTS:
            evicted, _ = self.snapshots.popitem(last=False)
            self._cursors.pop(evicted, None)
        return snapshot

    def validate_through(self, stamp):
        """Validate the whole ledger prefix before reusing facts about an individual book."""
        if bisect_right(self.dates, stamp) > self._validated_index:
            self.at(stamp)

    def closing_positions(self, identities, stamp):
        self.validate_through(stamp)
        return self._closings.positions(identities, stamp)


@dataclass(frozen=True)
class Reconciliation:
    recorded_quantity: Decimal
    reconstructed_quantity: Decimal
    recorded_cost: Decimal | None
    reconstructed_cost: Decimal | None
    currency: str
    quantity_matches: bool
    cost_matches: bool | None
    estimated: bool = False
    estimate_dates: tuple[str, ...] = ()


def reconcile_balances(row, current_state, state, *, target, historical):
    from portfolio_app.performance.cost_basis import resolve_cost
    original, costs = recorded_balance(row, current_state)
    tolerance = min(Decimal('1e-9'), abs(original)*Decimal('1e-9'))
    old = resolve_cost(costs, target, historical)
    remaining = state.costs
    new = resolve_cost(remaining, target, historical)
    old_cost = old.exact_amount if costs or not original else None
    new_cost = new.exact_amount if remaining or not state.quantity else None
    dates = ()
    if old.estimated or new.estimated:
        from portfolio_app.performance.cost_basis import uses_latest_fx_estimate
        dates = tuple(sorted({part['date'] for parts in (costs, remaining) for part in parts
                              if part.get('date') and (part.get('quality') == 'estimated'
                                                      or uses_latest_fx_estimate(part, target))}))
    return Reconciliation(original, state.quantity, old_cost, new_cost, target,
        abs(state.quantity-original) <= tolerance,
        abs(old_cost-new_cost) <= Decimal('.01') if old_cost is not None and new_cost is not None else None,
        old.estimated or new.estimated, dates)


def reconcile(book, row, *, other_books=(), target='EUR', historical=None, current_state=None):
    state = replay_securities((*other_books, book)).positions[book.position_id]
    return reconcile_balances(row, current_state, state, target=target, historical=historical)


def validate_books(books, accounts):
    event_ids = [e.id for b in books for e in b.records]
    if len(event_ids) != len(set(event_ids)):
        raise DataError('Security event IDs must be unique across positions.')
    ids = [b.position_id for b in books]
    if len(ids) != len(set(ids)):
        raise DataError('A holding can have only one history owner.')
    for book in books:
        if book.account_id and book.account_id not in accounts:
            raise DataError('Security history refers to an unknown account.')
    replay_securities(books)


def effective_holdings(holdings, books, *, security_state=None):
    """Materialize managed balances without writing competing CSV summaries."""
    from portfolio_app.performance.cost_basis import encode_components, component
    result = holdings.copy(deep=True)
    if 'acquisition_currency' not in result:
        result['acquisition_currency'] = ''
    if security_state is None:
        security_state = replay_securities(books)
    states = security_state.positions
    if states and 'cost_basis_details' not in result:
        result['cost_basis_details'] = ''
    indices = dict(zip(result.position_id, result.index))
    projected = set()
    for book in books:
        index = indices.get(book.position_id)
        if index is None and (not book.active or not states[book.position_id].quantity):
            # Retained evidence and fully closed histories still contribute to
            # performance without manufacturing another current holding row.
            continue
        if index is None or len(indices) != len(result):
            raise DataError('A history-linked holding is missing. Restore or reconcile its identity.')
        row = result.loc[index]
        if not book.active:
            continue
        if row.id != book.instrument_id:
            raise DataError('A history-linked holding refers to a different instrument. Restore or reconcile its identity.')
        state = states[book.position_id]
        costs = state.costs or (component(0, 0, ''),)
        currencies = {p['currency'] for p in costs if not p['amount'] or Decimal(p['amount'])}
        if not currencies and state.quantity:
            currencies = {p['currency'] for p in costs}
        known = len(currencies) == 1 and all(p['amount'] != '' for p in costs)
        amount = _exact_sum(Decimal(p['amount']) for p in costs) if known else None
        boundaries = [e for e in selected_events(book) if e.kind in ('opening', 'checkpoint')]
        if boundaries:
            if 'holdings_confirmed_on' not in result:
                result['holdings_confirmed_on'] = ''
            last = boundaries[-1]
            confirmed = last.date
            if last.kind == 'checkpoint' and last.source != 'confirmed_replacement':
                confirmed = last.observed_at[:10]
            result.at[index, 'holdings_confirmed_on'] = '' if last.source == 'confirmed_zero_start' else confirmed
        values = {'shares': float(state.quantity), 'acquisition_price': float(amount/state.quantity) if amount is not None and state.quantity else float('nan'),
            'acquisition_currency': next(iter(currencies)) if known else ''}
        for key, value in values.items():
            result.at[index, key] = value
        result.at[index, 'cost_basis_details'] = encode_components(list(costs), values)
        projected.add(book.position_id)
    from portfolio_app.portfolio.csv_summary import ATTRIBUTE, CsvSummaries
    if projected and isinstance(result.attrs.get(ATTRIBUTE), CsvSummaries):
        # These rows now carry ledger quantities and freshly encoded costs.
        result.attrs[ATTRIBUTE] = result.attrs[ATTRIBUTE].without(projected)
    return result


def assert_security_editable(path, position_ids, fields=None):
    from portfolio_app.ledger.account_journal import load_journal
    if fields is not None and not set(fields).intersection({'shares', 'acquisition_price', 'acquisition_currency', 'cost_basis_details', 'purchase_history', 'holdings_confirmed_on'}):
        return
    books = load_journal(path.parent)[0].securities
    if set(position_ids).intersection(b.position_id for b in books if b.active):
        raise DataError('This holding is maintained in History. Use Fix history or Replace balance there.')


def history_fingerprint(journal):
    from portfolio_app.ledger.account_journal import journal_to_dict
    return sha256(json.dumps(journal_to_dict(journal), default=str, sort_keys=True).encode()).hexdigest()


def cash_postings(journal, *, security_cash=None):
    """Derived postings are never persisted as duplicate transactions.

    An existing cash opening already contains earlier payments. Its end-of-day
    boundary excludes earlier securities postings, not the retained evidence.
    Confirmed zero inception instead precedes that day's transactions.
    """
    from portfolio_app.ledger.account_journal import Event, effective_events
    events = effective_events(journal)
    openings = {(e.account_id, e.currency): e for e in events if e.kind == 'cash_open'}
    inceptions = {(e.account_id, e.date) for e in events
                  if e.kind == 'cash_open' and not e.amount and e.source == 'confirmed_zero_start'}
    result = []
    roots = {}
    for book in journal.securities:
        for event in book.records:
            roots[event.id] = roots.get(event.replaces, event.id)
    def posting_id(identity):
        # Find the longest event-ID prefix without scanning every retained record.
        # IDs may themselves contain colons (including imported statement IDs).
        key = identity
        while key not in roots and ':' in key:
            key = key.rsplit(':', 1)[0]
        key = key if key in roots else identity
        return 'security:'+roots.get(key, key)+identity[len(key):]
    if security_cash is None:
        security_cash = replay_securities(journal.securities).cash
    for c in security_cash:
        if not c.account_id or c.external:
            continue
        opening = openings.get((c.account_id, c.currency))
        if not opening:
            raise DataError(f'Supply an opening {c.currency} cash balance before activating linked transactions.')
        covered = c.date < opening.date or (c.date == opening.date and (c.account_id, c.date) not in inceptions)
        if covered and (not c.value_date or c.value_date == c.date):
            continue
        result.append(Event(id=posting_id(c.id), date=c.date, sequence=c.sequence,
            kind='security_unknown' if c.amount is None else 'security_cash', account_id=c.account_id,
            currency=c.currency, amount=c.amount or ZERO, holding_id=c.position_id,
            source='security_history', note=c.kind, value_date=c.value_date))
    return tuple(result)


@dataclass(frozen=True)
class CapitalAllocation:
    id: str
    investment_id: str
    date: str
    amount: Decimal
    replaces: str = ''

    def __post_init__(self):
        identifier(self.id); identifier(self.investment_id); day(self.date)
        object.__setattr__(self, 'amount', number(self.amount, 'Allocated capital'))


def allocated_capital_at(journal, investment_id, stamp):
    replaced = {e.replaces for e in journal.capital_history if e.replaces}
    eligible = [e for e in journal.capital_history if e.investment_id == investment_id and e.date <= stamp and e.id not in replaced]
    return max(eligible, key=lambda e: (e.date, journal.capital_history.index(e))).amount if eligible else None


def duplicate_candidates(book):
    """Economic matches need acknowledgment, not automatic removal."""
    from dataclasses import asdict
    seen, latest, duplicates = {}, {}, []
    for event in selected_events(book):
        if event.kind not in ('buy', 'sell', 'distribution', 'fee', 'tax', 'transfer', 'transfer_in', 'transfer_out', 'inventory_in', 'inventory_out', 'swap', 'reward', 'asset_fee'):
            continue
        facts = asdict(event)
        for key in ('id', 'sequence', 'source', 'replaces', 'note', 'timestamp_utc', 'group_id',
                    'observed_at', 'valuation_quality', 'valuation_source', 'estimated', 'order_domain', 'order_time'):
            facts.pop(key)
        for part in facts['costs']:
            part.pop('quality', None)
            part.pop('source', None)
            for field in ('shares', 'amount'):
                if part[field] != '':
                    part[field] = Decimal(part[field])
        if event.kind in ('buy','sell'):
            facts.pop('price')
            facts['amount'] = event.gross
        facts['charges'] = [c for c in facts['charges'] if c['amount'] != ZERO]
        def canonical(value):
            if isinstance(value, Decimal):
                text = format(value, 'f')
                return text.rstrip('0').rstrip('.') if '.' in text else text
            return str(value)
        signature = json.dumps(facts, default=canonical, sort_keys=True)
        # Distinct recorded execution times distinguish otherwise equal fills.
        # Date-only evidence can still match a timestamped CSV/PDF transaction.
        executions = seen.setdefault(signature, {})
        previous = (executions.get(event.timestamp_utc) or executions.get('')) if event.timestamp_utc else latest.get(signature)
        if previous:
            duplicates.append((previous, event.id))
        executions[event.timestamp_utc] = event.id
        latest[signature] = event.id
    return tuple(duplicates)


def accounting_fingerprint(journal):
    """Fingerprint accounting facts without including review receipts."""
    from portfolio_app.ledger.account_journal import journal_to_dict
    raw = journal_to_dict(journal)
    for book in raw.get('securities', ()):
        book.pop('reviews', None)
    return sha256(json.dumps(raw, default=str, sort_keys=True).encode()).hexdigest()


def review_dependencies(journal):
    """Index all retained links once for a batch, including unapplied transfers."""
    books = {book.position_id: book for book in journal.securities}
    adjacent = {}
    for book in books.values():
        for event in book.records:
            for identity in affected_positions(book, event):
                adjacent.setdefault(identity, set()).add(book.position_id)
                adjacent.setdefault(book.position_id, set()).add(identity)
    return books, adjacent


def security_history_fingerprint(journal, position_id, *, dependencies=None):
    """Bind the review to the connected books, including pending evidence."""
    books, adjacent = dependencies or review_dependencies(journal)
    members = {position_id}
    pending = [position_id]
    while pending:
        for other in adjacent.get(pending.pop(), ()):
            if other not in members:
                members.add(other)
                pending.append(other)
    facts = []
    for identity in sorted(members & books.keys()):
        book = books[identity]
        raw = asdict(book)
        if not book.source_exact:
            raw.pop('source_exact')
        raw.pop('reviews', None)
        # Keep existing PDF/manual review hashes stable when CSV-only fields
        # have their backward-compatible defaults. Actual new evidence binds
        # the review, including all connected swap and asset-charge legs.
        if not raw['custody_id']:
            raw.pop('custody_id')
        defaults = dict(received_quantity=ZERO, valuation_amount=None, valuation_currency='',
                        asset_charges=(), timestamp_utc='', group_id='', observed_at='',
                        flow_classification='', valuation_quality='recorded', valuation_source='', estimated=False, order_domain='', order_time='')
        for event in raw['records']:
            for field, default in defaults.items():
                if event[field] == default:
                    event.pop(field)
            for lot in event['lots']:
                if lot['sequence'] == 0:
                    lot.pop('sequence')
        facts.append(raw)
    return sha256(json.dumps({'security_scope_v1': position_id, 'books': facts},
                             default=str, sort_keys=True).encode()).hexdigest()


def affected_positions(book, event):
    """All positions touched by one atomic economic event."""
    result = {book.position_id, *(c.position_id for c in event.asset_charges)}
    if event.kind in ('swap', 'transfer'):
        result.add(event.other_position_id)
    return result
