"""Historical equity, external flows and metric-specific coverage.

All observations are supplied explicitly. No current prices, current ETF weights,
latest FX or interpolation enter this module.
"""
from bisect import bisect_right
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from functools import cached_property
import math

from portfolio_app.ledger.account_journal import effective_events, replay
from portfolio_app.ledger.options import execution_cash
from portfolio_app.performance.history_observations import HistoryScope, Observation, index_observations, lookup, rate
from portfolio_app.ledger.security_history import cash_postings, history_fingerprint, replay_securities, selected_events

from portfolio_app.performance.option_boundaries import OptionGap
from portfolio_app.performance.history_diagnostics import HistoryIssue as Issue
from portfolio_app.performance.history_valuation import (
    ValuationEvidence, option_price_at, price_at, provenance, valuation_fx_quotes,
)

ZERO = Decimal(0)


@dataclass(frozen=True)
class AmountResult:
    amount: Decimal | None
    reasons: tuple[str, ...] = ()
    evidence: tuple[ValuationEvidence, ...] = ()

    def carried_dates(self, kind, stamp):
        return sorted({row.as_of for row in self.evidence if row.kind == kind and row.as_of != stamp})

    @property
    def supplied(self):
        return bool(self.evidence and self.evidence[0].kind == 'value')


@dataclass(frozen=True, slots=True)
class _ResolvedClose:
    amount: Decimal | None
    reasons: tuple[str, ...] = ()
    quotes: tuple[Observation, ...] = ()
    option_gap: OptionGap | None = None

    def carried_dates(self, kind, stamp):
        return sorted({row.date for row in self.quotes if row.kind == kind and row.date != stamp})

    @property
    def supplied(self):
        return bool(self.quotes and self.quotes[0].kind == 'value')

    def detailed(self, stamp):
        return AmountResult(self.amount, self.reasons, tuple(provenance(row, stamp) for row in self.quotes))


@dataclass(frozen=True)
class PeriodCapital:
    opening_value: AmountResult
    opening_capital: AmountResult
    net_contributions: Decimal | None
    invested_capital: Decimal | None
    flow_reasons: tuple[str, ...]
    estimated: bool = False


@dataclass(frozen=True, slots=True)
class _CapitalInterval:
    since: str | None
    until: str | None
    capital: PeriodCapital


@dataclass(frozen=True)
class ExternalFlow:
    id: str
    date: str
    sequence: int
    amount: Decimal | None
    reason: str = ''
    event_id: str = ''
    expense: Decimal = ZERO
    income: Decimal = ZERO
    postings: tuple[str, ...] = ()
    estimated: bool = False


@dataclass(frozen=True)
class PersonalPerformance:
    opening_value: Decimal | None
    ending_value: Decimal | None
    net_contributions: Decimal | None
    invested_capital: Decimal | None
    gain: Decimal | None
    money_weighted: float | None
    time_weighted: float | None
    days: int
    value_reasons: tuple[str, ...]
    flow_reasons: tuple[str, ...]
    money_weighted_reasons: tuple[str, ...]
    time_weighted_reasons: tuple[str, ...]
    opening_capital: Decimal | None = None
    opening_known_gain: Decimal | None = None
    total_gain: Decimal | None = None
    capital_reasons: tuple[str, ...] = ()
    valuation_evidence: tuple[ValuationEvidence, ...] = ()
    time_weighted_method: str = 'daily'
    estimated: bool = False
    twr_option_estimate: bool = False


def _has_estimated_inputs(events):
    return any(e.estimated or e.valuation_quality == 'estimated' for e in events)


def estimated_return_inputs(journal, scope, start, end, *, events_by_position=None, calculation=None, target='EUR'):
    """Whether the selected interval uses supplied estimates for dated payments or flows."""
    if end < start:
        return False
    if calculation is None:
        groups = (selected_events(b) for b in journal.securities) if events_by_position is None else events_by_position.values()
        if not any(_has_estimated_inputs(events) for events in groups):
            return False
        from portfolio_app.performance.history_observations import ObservationStore
        calculation = HistoryCalculation(journal, ObservationStore())
    if not calculation.has_estimated_inputs:
        return False
    if calculation.estimated_account_payments(scope, start, end):
        return True
    totals = calculation.dated_flows(scope, target)
    return totals.total_with_estimates(start, end, amount_needed=False)[2]


class HistoryCalculation:
    """Reusable facts for one journal/observation snapshot, never a global cache.

    A chart asks for many overlapping intervals. Reuse dated ledger states and
    opening evidence while each interval keeps its own coverage and return gates.
    """

    def __init__(self, journal, observations):
        self.journal, self.observations = journal, index_observations(observations)
        self._account_events = effective_events(journal)
        self._option_scopes = journal.option_scopes
        self._option_series = {c.id: c for c in journal.option_series}
        self._last_cash_openings = last_cash_openings(self._account_events)
        self._books = {book.position_id: book for book in journal.securities}
        self._position_starts = account_position_starts(self._account_events)
        from portfolio_app.ledger.account_inception import account_inceptions
        self._account_inceptions = account_inceptions(journal, self._account_events)
        self._account_starts = account_start_dates(journal, self._account_events, inceptions=self._account_inceptions)
        self._events = {book.position_id: selected_events(book) for book in journal.securities}
        self._coverage_events = {identity: tuple(e for e in events if
            e.kind in ('opening', 'checkpoint', 'note', 'cost', 'inventory_in', 'inventory_out')
            or not e.charges_known) for identity, events in self._events.items()}
        self._cost_dates = {identity: tuple(e.date for e in events if e.kind == 'cost')
                            for identity, events in self._events.items()}
        self._unresolved_receipts = unresolved_receipts(journal)
        events = [event for selected in self._events.values() for event in selected]
        self.has_estimated_inputs = _has_estimated_inputs(events)
        # Holdings change on event dates; separately dated charges also change cash.
        security_dates = {event.date for event in events} | {
            charge.date for event in events for charge in event.charges if charge.date}
        self._flow_dates = sorted(security_dates | {e.date for e in self._account_events})
        self.fingerprint = history_fingerprint(journal)
        self._facts = OrderedDict()
        # Daily chart gains depend on the complete ledger and observation snapshot.
        # Keep these scalar pairs through turnover of the much larger set of member facts.
        self._chart_gains = OrderedDict()
        self._last_chart_member_capitals = None
        # The selected chart owns this compact summary. Comparison series can
        # read it without displacing it with sibling scopes.
        self._validated_history_dates = {}
        self._flows = OrderedDict()
        self._position_flows = {}

    def _get(self, key, load, *, cache=None):
        cache = self._facts if cache is None else cache
        if key not in cache:
            return self._remember(cache, key, load())
        cache.move_to_end(key)
        return cache[key]

    @staticmethod
    def _remember(cache, key, value):
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > 8192:
            cache.popitem(last=False)
        return value

    def event_dates(self, scope):
        from portfolio_app.performance.gain_accounting import ScopeEventDates
        def build():
            books = ((book, self._events[book.position_id]) for book in self.journal.securities)
            return ScopeEventDates(self.journal, self._account_events, books)
        index = self._get(('event_dates_by_component',), build)
        return self._get(('scope_dates', scope), lambda: index.dates(scope))

    def observation_dates(self, scope, target):
        from portfolio_app.performance.history_valuation import scope_observation_dates
        return self._get(('observation_dates', scope, target),
                         lambda: scope_observation_dates(self.journal, scope, self.observations, target))

    @cached_property
    def option_listings(self):
        from portfolio_app.market.option_symbols import automatic_listings
        return automatic_listings(self.journal.option_series)

    @cached_property
    def _security_timeline(self):
        from portfolio_app.ledger.security_history import SecurityTimeline
        return SecurityTimeline(self.journal.securities)

    def securities(self, stamp=None):
        return self._security_timeline.at(stamp)

    def _security_gain_interval(self, identity, stamp):
        self._security_timeline.validate_through(stamp)
        # Scope dates include transfers, swaps, fees paid in other assets and
        # separately dated charges. Another book's independent trade changes none.
        dates = self._get(('security_gain_dates', identity), lambda:
            self.event_dates(HistoryScope((identity,))) if identity in self._books else ())
        return bisect_right(dates, stamp)

    def security_gains(self, identity, stamp, target):
        from portfolio_app.performance.gain_components import recorded_security_gains
        book = self._books[identity]
        interval = self._security_gain_interval(identity, stamp)
        def load():
            return recorded_security_gains(book, self.securities(stamp), self.observations, stamp, target, self._events[identity])
        return self._get(('security_gains', identity, interval, target), load)

    def partial_lot_costs(self, identity, stamp, target):
        from portfolio_app.performance.gain_components import partial_lot_costs
        interval = self._security_gain_interval(identity, stamp)
        return self._get(('partial_lot_costs', identity, interval, target), lambda:
            partial_lot_costs(self.securities(stamp).positions.get(identity), self.observations, target))

    @cached_property
    def _account_postings(self):
        return cash_postings(self.journal, security_cash=self.securities().cash)

    @property
    def _account_timeline(self):
        from portfolio_app.ledger.account_timeline import AccountTimeline
        return self._get(('account_timeline',), lambda: AccountTimeline(self.journal, self._account_postings))

    @cached_property
    def option_trades(self):
        return {e.id: e for e in self._account_events if e.kind == 'option_trade'}

    def accounts(self, stamp):
        return self._account_timeline.at(stamp)

    def accounts_need_daily_marks(self, accounts, end, target):
        """Check the sign of account components only where the canonical ledger changes."""
        def check():
            selected = set(accounts)
            # Futures P&L can change sign between ledger entries. Closing FX
            # can also conflict on a price-only date even when balances are positive.
            if (any(position.account_id in selected for position in self.journal.positions)
                    or any(s.scope_id in selected or s.performance_id in selected for s in self.journal.option_strategies)):
                return True
            reciprocal = {source for source, other in self.observations.reciprocal_closing_pairs if other == target}
            timeline = self._account_timeline
            dates = timeline.retained_prefix(end)
            # Endpoint searches can visit dates in reverse when prices are
            # missing. A longer ledger needs one forward valuation pass.
            if dates is None:
                return True
            for day in dates:
                state = timeline.at(day)
                if (any(owner in selected for owner, currency in state.unknown_cash)
                        or any(owner in selected and (amount < 0 or (amount and currency in reciprocal))
                               for (owner, currency), amount in state.cash.items())
                        or any(owner in selected and amount for (owner, _, _), amount in state.loans.items())
                        or any(claim.account_id in selected and
                               (claim.amount < 0 or (claim.amount and claim.currency in reciprocal))
                               for claim in state.pending.values())):
                    return True
            return False
        return self._get(('accounts_need_daily_marks', accounts, end, target), check)

    def close(self, scope, stamp, target):
        """Resolve equity and its ordered source rows without constructing display evidence."""
        return self._get(('value', scope, stamp, target), lambda: _resolve_close(
            self.journal, scope, self.observations, stamp, target, calculation=self))

    def value(self, scope, stamp, target):
        return self._detailed_value(scope, stamp, target, self.close(scope, stamp, target))

    def _detailed_value(self, scope, stamp, target, close):
        if isinstance(close, AmountResult):
            return close
        # Reuse detailed evidence unless the return calculation still needs
        # the private option subtotal from the original close.
        value = close.detailed(stamp)
        key = ('value', scope, stamp, target)
        if self._facts.get(key) is close and close.option_gap is None:
            self._remember(self._facts, key, value)
        return value

    def value_with_members(self, scope, stamp, target):
        """Value one date with each member subtotal for a fully supported, derived close."""
        close, members = self.close_with_members(scope, stamp, target)
        return self._detailed_value(scope, stamp, target, close), members

    def close_with_members(self, scope, stamp, target):
        cached = self._facts.get(('value', scope, stamp, target))
        if cached is not None and (cached.amount is None or cached.supplied):
            return self.close(scope, stamp, target), ()
        members = []
        close = _resolve_close(self.journal, scope, self.observations, stamp, target,
                               calculation=self, member_amounts=members)
        self.retain_value(scope, stamp, target, close)
        return close, members

    def retain_value(self, scope, stamp, target, value):
        """Reuse an already validated close for gain accounting and overlapping chart ranges."""
        self._get(('value', scope, stamp, target), lambda: value)

    def opening(self, scope, stamp, target):
        return self._get(('opening', scope, stamp, target), lambda: opening_value_at(
            self.journal, scope, self.observations, stamp, target, calculation=self))

    @cached_property
    def _opening_claims(self):
        ordinary = {a: day for a, day in self._account_starts.items() if a not in self._account_inceptions}
        return _opening_security_claims(self.journal, ordinary, calculation=self)

    def capital(self, scope, stamp, target):
        return self._get(('capital', scope, stamp, target), lambda: capital_at_start(
            self.journal, scope, self.observations, stamp, target, calculation=self))

    @cached_property
    def _position_flow_inputs(self):
        from portfolio_app.performance.history_flows import position_flow_inputs
        return position_flow_inputs(self)

    def dated_flows(self, scope, target):
        from portfolio_app.performance.history_flows import DatedFlows
        if len(scope.positions) == 1 and not scope.accounts and not scope.unresolved:
            identity = scope.positions[0]
            if identity in self._events:
                # One currency per recorded security; each retains only its own dated inputs.
                flows = self._position_flows.get(identity)
                if flows is None or flows.target != target:
                    flows = DatedFlows(self, scope, target, position_inputs=self._position_flow_inputs[identity])
                    self._position_flows[identity] = flows
                return flows
        key = scope, target
        if key not in self._flows:
            self._flows[key] = DatedFlows(self, scope, target)
        self._flows.move_to_end(key)
        while len(self._flows) > 32:
            self._flows.popitem(last=False)
        return self._flows[key]

    def flows(self, scope, start, end, target):
        return self.dated_flows(scope, target).interval(start, end)

    @cached_property
    def _receipt_dates_by_position(self):
        dates = defaultdict(set)
        for stamp, affected in self._unresolved_receipts:
            if stamp:
                for identity in affected:
                    dates[identity].add(stamp)
        return dates

    @cached_property
    def _positions_by_account(self):
        positions = defaultdict(list)
        for book in self.journal.securities:
            if book.account_id:
                positions[book.account_id].append(book.position_id)
        return positions

    def _linked_positions(self, scope):
        return {identity for account in scope.accounts for identity in self._positions_by_account.get(account, ())}

    def _scope_capital_dates(self, scope):
        # Include linked books even when their payments precede an ordinary
        # account opening. Their evidence can qualify flows or coverage.
        linked = self._linked_positions(scope).difference(scope.positions)
        boundary = HistoryScope((*scope.positions, *linked), scope.accounts) if linked else scope
        dates = self.event_dates(boundary)
        receipt_dates = {day for identity in boundary.positions for day in self._receipt_dates_by_position.get(identity, ())}
        return sorted(receipt_dates.union(dates)) if receipt_dates else dates

    def _coverage_dates(self, scope):
        members = set(scope.positions)
        dates = {e.date for identity in members for e in self._coverage_events.get(identity, ())}
        if scope.accounts:
            accounts = set(scope.accounts)
            members.update(self._linked_positions(scope))
            # An ordinary cash flow changes contributions. Its conversion is
            # checked separately on its payment date by external_flows.
            dates.update(e.date for e in self._account_events if e.in_scope(accounts) and e.kind != 'cash_flow')
        for identity in members:
            dates.update(self._receipt_dates_by_position.get(identity, ()))
        return sorted(dates)

    def coverage(self, scope, start, end):
        dates = self._get(('coverage_dates', scope), lambda: self._coverage_dates(scope))
        boundary = bisect_right(dates, end)
        latest = self._get(('coverage', scope, start), dict)
        if boundary not in latest:
            result = coverage_reasons(self.journal, scope, self.observations, start, end,
                                      events_by_position=self._events, calculation=self)
            latest.clear()
            latest[boundary] = result
        return latest[boundary]

    @cached_property
    def _estimated_account_payment_dates(self):
        # Combined asset/cash scopes have internal payments which affect closing
        # cash even though they never appear among external contributions.
        payments = [c for c in self.securities().cash if c.estimated and c.account_id and not c.external]
        if not payments:
            return {}
        dates = defaultdict(set)
        for posting in cash_postings(self.journal, security_cash=payments):
            dates[posting.account_id].add(posting.date)
        return {account: sorted(stamps) for account, stamps in dates.items()}

    def estimated_account_payments(self, scope, start, end, *, include_account_start=True):
        if not self.has_estimated_inputs or not scope.accounts:
            return False
        for account in scope.accounts:
            dates = self._estimated_account_payment_dates.get(account, ())
            if bisect_right(dates, start) < bisect_right(dates, end):
                return True
            # Canonical postings before an ordinary settled-cash snapshot are
            # deferred claims. A confirmed inception includes its first-day payments.
            if include_account_start and self._account_starts.get(account) == start and bisect_right(dates, start):
                return True
        return False

    def period_capital(self, scope, start, end, target):
        """Share one basis object within each scoped ledger interval, independently of closing prices."""
        key = ('period_capital', scope, start, target)
        latest = self._facts.get(key)
        if (latest is not None and (latest.since is None or latest.since <= end)
                and (latest.until is None or end < latest.until)):
            self._facts.move_to_end(key)
            return latest.capital
        dates = self._get(('scope_capital_dates', scope), lambda: self._scope_capital_dates(scope))
        boundary = bisect_right(dates, end)
        capital = _period_capital(self, scope, start, end, target)
        since = dates[boundary-1] if boundary else None
        until = dates[boundary] if boundary < len(dates) else None
        self._remember(self._facts, key, _CapitalInterval(since, until, capital))
        return capital

    def flow_inputs(self):
        def load():
            cash, securities, accounts = defaultdict(list), defaultdict(list), defaultdict(list)
            for item in self.securities().cash:
                cash[item.date].append(item)
            for book in self.journal.securities:
                for event in self._events[book.position_id]:
                    securities[event.date].append((book, event))
            for event in self._account_events:
                accounts[event.date].append(event)
            return cash, securities, accounts
        return self._get(('flow_inputs',), load)


def convert(amount, source, target, stamp, observations):
    if amount is None:
        return None
    if amount == 0:
        return ZERO
    fx = rate(observations, source, target, stamp)
    return amount*fx if fx is not None else None


def confirmed_empty_before(book, stamp, *, events=None):
    events = selected_events(book) if events is None else events
    return bool(events and events[0].kind == 'opening' and not events[0].quantity
                and events[0].source == 'confirmed_zero_start' and stamp < events[0].date)


def last_cash_openings(events):
    # Effective events are ordered by economic date after corrections and voids.
    return {event.account_id: event.date for event in events if event.kind == 'cash_open'}


def account_start_dates(journal, events=None, *, inceptions=None):
    """An explicit empty account starts before its first-day postings in every currency."""
    from portfolio_app.ledger.account_inception import account_inceptions
    if events is None:
        events = effective_events(journal)
    if inceptions is None:
        events = tuple(events)
        inceptions = account_inceptions(journal, events)
    owners = {p.id: p.account_id for p in journal.positions}
    first, openings = {}, {}
    for event in events:
        for account in {event.account_id, event.other_account_id, owners.get(event.position_id)} - {'', None}:
            first[account] = min(first.get(account, event.date), event.date)
            if event.kind == 'cash_open':
                openings.setdefault(account, set()).add(event.date)
    return {account: stamp for account, stamp in first.items() if openings.get(account) == {stamp}} | inceptions


def account_starts_on(journal, account, stamp):
    return account_start_dates(journal).get(account) == stamp


def _portfolio_bank_starts(journal, scope, calculation):
    """A bank account enters a combined scope on its first recorded opening.

    The account's own statement has no valuation before that date.
    """
    if not scope.accounts or len(scope.accounts) + len(scope.positions) < 2:
        return {}
    def load():
        starts = calculation._account_starts if calculation else account_start_dates(journal)
        banks = {a.id: starts[a.id] for a in journal.accounts if a.cash_type and a.id in starts}
        if any(book.active and book.account_id in banks for book in journal.securities):
            # An earlier outstanding securities payment is evidence of account
            # activity before the opening. Keep the ordinary coverage checks.
            for posting in calculation._account_postings if calculation else cash_postings(journal):
                if posting.date < banks.get(posting.account_id, ''):
                    del banks[posting.account_id]
        return banks
    return calculation._get(('portfolio_bank_starts',), load) if calculation else load()


def account_position_starts(events):
    starts = {}
    for event in events:
        if event.position_id and event.kind in {'trade', 'snapshot'}:
            starts.setdefault(event.position_id, event)
    return starts


def initial_security_positions(journal, scope, stamp, *, calculation=None):
    """Linked securities share an included new account's zero opening boundary."""
    from portfolio_app.ledger.account_inception import account_inceptions
    inceptions = calculation._account_inceptions if calculation else account_inceptions(journal)
    accounts = {a for a in scope.accounts if inceptions.get(a) == stamp}
    return {b.position_id for b in journal.securities if b.account_id in accounts} if accounts else set()


def _opening_security_claims(journal, ordinary, *, calculation=None):
    """Canonical postings already owed at an ordinary settled-cash snapshot."""
    accounts = set()
    for book in journal.securities:
        start = ordinary.get(book.account_id)
        if start and book.account_id not in accounts:
            events = calculation._events[book.position_id] if calculation else selected_events(book)
            if any(e.date <= start and e.value_date > e.date for e in events):
                accounts.add(book.account_id)
    if not accounts:
        return {}
    if calculation:
        postings = calculation._account_postings
    else:
        # Standalone opening queries only require the relevant ledger prefix.
        state = replay_securities(journal.securities, as_of=max(ordinary[a] for a in accounts))
        postings = cash_postings(journal, security_cash=(c for c in state.cash if c.account_id in accounts
                                                         and c.date <= ordinary[c.account_id]))
    claims = defaultdict(list)
    for event in postings:
        if event.account_id in accounts and event.date <= ordinary[event.account_id]:
            claims[event.account_id].append(event)
    return {account: tuple(entries) for account, entries in claims.items()}


def opening_value_at(journal, scope, observations, stamp, target, *, calculation=None):
    """Account cash openings precede same-day account trades/fees/flows.

    Security openings normally remain end-of-day snapshots. Explicit new account
    inception precedes its linked positions' first-day transactions instead.
    Ordinary derived cash postings
    already omit payments covered by a same-day account cash opening. Do not
    apply that omission to separately recorded account fees or external funding.
    """
    def value_for(members):
        return (calculation.value(members, stamp, target) if calculation else
                value_at(journal, members, observations, stamp, target))
    events = calculation._account_events if calculation else effective_events(journal)
    starts = calculation._account_starts if calculation else account_start_dates(journal, events)
    if not any(starts.get(a) == stamp for a in scope.accounts):
        return value_for(scope)
    total, reasons = ZERO, list(scope.unresolved)
    initial_positions = initial_security_positions(journal, scope, stamp, calculation=calculation)
    positions = tuple(p for p in scope.positions if p not in initial_positions)
    if positions:
        value = value_for(HistoryScope(positions))
        reasons.extend(value.reasons)
        if value.amount is not None:
            total += value.amount
    bank_starts = _portfolio_bank_starts(journal, scope, calculation)
    from portfolio_app.ledger.account_inception import account_inceptions
    inceptions = calculation._account_inceptions if calculation else account_inceptions(journal, events)
    ordinary = {a: stamp for a in scope.accounts if starts.get(a) == stamp and a not in inceptions}
    claims = {}
    if ordinary:
        claims = calculation._opening_claims if calculation else _opening_security_claims(journal, ordinary)
    rates = {}
    declarations = defaultdict(list)
    for event in events:
        if event.date == stamp and event.kind in ('cash_open', 'debt_open'):
            declarations[event.account_id].append(event)
    for account in scope.accounts:
        if stamp < bank_starts.get(account, ''):
            continue
        if starts.get(account) == stamp:
            for event in (*declarations[account], *claims.get(account, ())):
                if event.kind == 'security_unknown':
                    reasons.append(Issue(f'{account}: unknown opening {event.currency} security payment on {stamp}', 'transaction'))
                    continue
                if not event.amount:
                    continue
                if event.currency not in rates:
                    rates[event.currency], _ = valuation_fx_quotes(observations, event.currency, target, stamp)
                fx = rates[event.currency]
                if fx is None:
                    reasons.append(Issue(f'{account}: missing opening {event.currency}/{target} FX on {stamp}', 'fx'))
                else:
                    amount = -event.amount if event.kind == 'debt_open' else event.amount
                    total += amount * fx
        else:
            value = value_for(HistoryScope(accounts=(account,)))
            reasons.extend(value.reasons)
            if value.amount is not None:
                total += value.amount
    return AmountResult(None if reasons else total, tuple(dict.fromkeys(reasons)))


def _security_positions_at(journal, scope, stamp, calculation):
    if not scope.positions:
        return {}
    if calculation:
        return calculation._security_timeline.closing_positions(scope.positions, stamp)
    return replay_securities(journal.securities, as_of=stamp).positions


def capital_at_start(journal, scope, observations, stamp, target, *, calculation=None):
    """Snapshot cost seeds known gain; it is never a return-opening valuation.

    Account equity already includes cash, debt and claims. Only securities whose
    explicit opening is on this date replace market value with recorded cost.
    Saved cost conversions are evidence; latest-FX estimates are not history.
    """
    from portfolio_app.performance.cost_basis import resolve_cost, uses_latest_fx_estimate
    from portfolio_app.performance.history_observations import ObservationFX
    total, reasons = ZERO, list(scope.unresolved)
    states = _security_positions_at(journal, scope, stamp, calculation)
    inventory = None if calculation else states
    books = calculation._books if calculation else {b.position_id: b for b in journal.securities}
    initial_positions = initial_security_positions(journal, scope, stamp, calculation=calculation)
    for identity in scope.positions:
        if identity in initial_positions:
            continue
        book, state = books.get(identity), states.get(identity)
        if book and confirmed_empty_before(book, stamp, events=calculation._events[book.position_id] if calculation else None):
            continue
        if state and state.boundary == stamp:
            if not state.quantity:
                continue
            if inventory is None:
                inventory = calculation.securities(stamp).positions
            costs = inventory[identity].costs
            if any(uses_latest_fx_estimate(part, target) for part in costs):
                reasons.append(Issue(f'{identity}: estimated FX is not historical acquisition evidence', 'fx'))
                continue
            cost = resolve_cost(list(costs), target, ObservationFX(observations))
            if cost.amount is None:
                reasons.append(Issue(f'{identity}: {cost.note}', cost.reason_kind))
            else:
                total += cost.exact_amount
        else:
            members = HistoryScope((identity,))
            value = (calculation.close(members, stamp, target) if calculation else
                     value_at(journal, members, observations, stamp, target))
            reasons.extend(value.reasons)
            if value.amount is not None:
                total += value.amount
    bank_starts = _portfolio_bank_starts(journal, scope, calculation)
    tracked = tuple(a for a in scope.accounts if stamp >= bank_starts.get(a, ''))
    if tracked:
        members = HistoryScope(accounts=tracked)
        value = (calculation.opening(members, stamp, target) if calculation else
                 opening_value_at(journal, members, observations, stamp, target))
        reasons.extend(value.reasons)
        if value.amount is not None:
            total += value.amount
    return AmountResult(None if reasons else total, tuple(dict.fromkeys(reasons)))


def value_at(journal, scope, observations, stamp, target, *, calculation=None, member_amounts=None):
    """Dated equity with supported closing-price and FX closure conventions."""
    close = _resolve_close(journal, scope, observations, stamp, target, calculation=calculation,
                           member_amounts=member_amounts)
    return close.detailed(stamp)


def _resolve_close(journal, scope, observations, stamp, target, *, calculation=None, member_amounts=None):
    if scope.unresolved:
        return _ResolvedClose(None, scope.unresolved)
    supplied = lookup(observations, 'value', scope.key, stamp, currency=target)
    if supplied:
        return _ResolvedClose(supplied.amount, quotes=(supplied,))
    states = _security_positions_at(journal, scope, stamp, calculation)
    accounts = (calculation.accounts(stamp) if calculation else replay(journal, as_of=stamp)) if scope.accounts else None
    books = calculation._books if calculation else {b.position_id: b for b in journal.securities}
    total, reasons, quotes = ZERO, [], []
    option_listings = None

    # Every component of this close uses the same dated evidence for its currency.
    rates = {}

    def add(amount, denomination, identity):
        nonlocal total
        if amount == 0:
            return ZERO
        if denomination not in rates:
            rates[denomination] = valuation_fx_quotes(observations, denomination, target, stamp)
        fx, fx_quotes = rates[denomination]
        value = amount*fx if amount is not None and fx is not None else None
        if value is None:
            reasons.append(Issue(f'{identity}: missing value or {denomination}/{target} FX on {stamp}', 'fx'))
        else:
            total += value
            if member_amounts is not None:
                member_amounts[-1] += value
            quotes.extend(fx_quotes)
        return value

    for identity in scope.positions:
        if member_amounts is not None:
            member_amounts.append(ZERO)
        book = books.get(identity)
        state = states.get(identity)
        if book and confirmed_empty_before(book, stamp, events=calculation._events[book.position_id] if calculation else None):
            continue
        if book is None or state is None or not state.boundary:
            reasons.append(Issue(f'{identity}: no opening quantity on {stamp}', 'transaction'))
            continue
        if state.has_issues:
            reasons.append(Issue(f'{identity}: resolve historical events before valuing the reconstructed holding', 'transaction'))
            continue
        if not state.quantity:
            continue
        price = price_at(observations, (identity, book.instrument_id), stamp,
                         events=calculation._events[identity] if calculation else selected_events(book))
        if price is None:
            reasons.append(Issue(f'{identity}: missing price on {stamp}', 'price'))
        else:
            quotes.append(price)
            add(state.quantity * price.amount, price.currency, identity)
    events = calculation._account_events if calculation else effective_events(journal)
    from portfolio_app.ledger.account_inception import account_inceptions
    inceptions = calculation._account_inceptions if calculation else account_inceptions(journal, events)
    position_starts = calculation._position_starts if calculation else account_position_starts(events)
    bank_starts = _portfolio_bank_starts(journal, scope, calculation)
    openings = calculation._last_cash_openings if calculation else last_cash_openings(events)
    option_scopes = calculation._option_scopes if calculation else journal.option_scopes
    missing_options, priced_options = {}, {}
    for account in scope.accounts:
        if member_amounts is not None:
            member_amounts.append(ZERO)
        if stamp < bank_starts.get(account, '') or (account in inceptions and stamp < inceptions[account]):
            continue
        if account not in option_scopes and (account not in openings or stamp < openings[account]):
            reasons.append(Issue(f'{account}: missing opening cash coverage on {stamp}', 'transaction'))
        for (owner, currency), amount in accounts.cash.items():
            if owner == account:
                add(None if (owner, currency) in accounts.unknown_cash else amount, currency, account)
        for (owner, currency, loan), amount in accounts.loans.items():
            if owner == account:
                add(-amount, currency, loan)
        for identity, balance in accounts.positions.items():
            if balance.spec.account_id != account:
                continue
            first = position_starts.get(identity)
            if first and first.kind == 'snapshot' and stamp < first.date:
                reasons.append(Issue(f'{identity}: contract history before the {first.date} snapshot is unknown', 'transaction'))
                continue
            if not balance.quantity:
                continue
            price = price_at(observations, (identity, balance.contract.id), stamp, contract=balance.contract)
            if price is None or price.currency != balance.contract.currency:
                reasons.append(Issue(f'{identity}: missing exact-contract mark on {stamp}', 'price'))
            else:
                quotes.append(price)
                add(balance.unsettled_pnl(price.amount), balance.contract.currency, identity)
        for key, leg in accounts.options.items():
            if account not in (leg.strategy.scope_id, leg.strategy.performance_id) or not leg.quantity:
                continue
            series = leg.contract
            if stamp > series.expiry:
                reasons.append(Issue(f'{series.label}: confirm the expiry outcome', 'transaction'))
                continue
            if option_listings is None:
                from portfolio_app.market.option_symbols import automatic_listings
                option_listings = calculation.option_listings if calculation else automatic_listings(journal.option_series)
            price = option_price_at(observations, series, stamp, option_listings)
            if price is None:
                reasons.append(Issue(f'{series.label}: missing option mark on {stamp}', 'price'))
                if price is None and account == leg.strategy.performance_id:
                    missing_options[key] = leg
            else:
                quotes.append(price)
                value = add(leg.market_value(price.amount), series.currency, leg.id)
                if account == leg.strategy.performance_id and value is not None:
                    priced_options[key] = leg.quantity, value
        for identity, claim in accounts.pending.items():
            if claim.account_id == account:
                add(claim.amount, claim.currency, identity)
    if reasons and member_amounts:
        member_amounts.clear()
    # Keep the supported subtotal private to the return calculation. Any
    # other gap (including FX, expiry or broker equity) rules out this estimate.
    gap = (OptionGap(total, missing_options, priced_options)
           if missing_options and len(missing_options) == len(reasons) else None)
    return _ResolvedClose(None if reasons else total, tuple(reasons), tuple(quotes), gap)


def unresolved_receipts(journal):
    active_ids = {i for b in journal.securities for i in b.active_ids}
    for book in journal.securities:
        by_id = {e.id: e for e in book.records}
        for event in book.records:
            if event.id in book.active_ids:
                ancestor = event.replaces
                while ancestor and ancestor not in active_ids:
                    active_ids.add(ancestor)
                    ancestor = by_id[ancestor].replaces
    superseded = {r.replaces for r in journal.transaction_imports if r.replaces}
    receipts = {r.id: r for r in journal.transaction_imports}
    unresolved = []
    for receipt in journal.transaction_imports:
        if receipt.id in superseded or receipt.id in active_ids:
            continue
        stamp = receipt.facts.get('effective_date') or receipt.facts.get('timestamp_utc', '')[:10]
        affected = {p for _, _, p in receipt.positions}
        ancestor = receipt.replaces
        while ancestor:
            previous = receipts[ancestor]
            affected.update(p for _, _, p in previous.positions)
            ancestor = previous.replaces
        unresolved.append((stamp, frozenset(affected)))
    return tuple(unresolved)


def coverage_reasons(journal, scope, observations, start, end, *, events_by_position=None, calculation=None):
    """Check concrete gaps in the applied ledger; no separate completeness attestation."""
    def events_for(book):
        return events_by_position[book.position_id] if events_by_position is not None else selected_events(book)
    reasons = list(scope.unresolved)
    books = calculation._books if calculation else {b.position_id: b for b in journal.securities}
    initial_positions = initial_security_positions(journal, scope, start, calculation=calculation)
    for identity in scope.positions:
        book = books.get(identity)
        if book is None or not book.active:
            reasons.append(Issue(f'{identity}: history is not activated', 'transaction'))
            continue
        events = events_for(book)
        if not any(e.kind in ('opening', 'checkpoint') and e.date <= start for e in events) and not confirmed_empty_before(book, start, events=events):
            reasons.append(Issue(f'{identity}: missing opening snapshot', 'transaction'))
        if calculation:
            events = calculation._coverage_events[identity]
        def inside(stamp):
            return start < stamp <= end or identity in initial_positions and stamp == start
        if any(e.kind in ('opening', 'checkpoint', 'note') and inside(e.date)
               and not (e.kind == 'opening' and not e.quantity and e.source == 'confirmed_zero_start') for e in events):
            reasons.append(Issue(f'{identity}: unresolved event or replacement boundary in interval', 'transaction'))
        if any(e.kind in ('inventory_in','inventory_out') and e.flow_classification == 'unresolved'
               and inside(e.date) for e in events):
            reasons.append(Issue(f'{identity}: inventory origin or purpose unresolved', 'transaction'))
        opening = next((e for e in reversed(events)
                        if e.kind in ('opening', 'checkpoint') and e.date <= start), None)
        if opening and opening.kind == 'checkpoint' and not opening.observed_at and opening.source != 'confirmed_replacement':
            reasons.append(Issue(f'{identity}: checkpoint observation date unknown', 'transaction'))
        if any(e.kind in ('buy', 'sell', 'distribution', 'swap', 'reward') and inside(e.date) and not e.charges_known for e in events):
            reasons.append(Issue(f'{identity}: charges have not been confirmed', 'transaction'))
    unresolved = calculation._unresolved_receipts if calculation else unresolved_receipts(journal)
    members = set(scope.positions) | {b.position_id for b in journal.securities if b.account_id in scope.accounts}
    for stamp, affected in unresolved:
        # Unmapped uploads have no authority over unrelated position histories.
        if (not stamp or start <= stamp <= end) and affected.intersection(members):
            reasons.append(Issue('Unapplied transaction evidence requires review', 'transaction'))
    classes = dict(observations.classifications)
    account_events = calculation._account_events if calculation else effective_events(journal)
    from portfolio_app.ledger.account_inception import account_inceptions
    inceptions = calculation._account_inceptions if calculation else account_inceptions(journal, account_events)
    starts = calculation._account_starts if calculation else account_start_dates(journal, account_events, inceptions=inceptions)
    boundary_reason = 'linked movement crosses different opening boundaries; choose a period starting before or after this day'
    bank_starts = _portfolio_bank_starts(journal, scope, calculation)
    for book in journal.securities if initial_positions else ():
        for event in events_for(book):
            linked = {fee.position_id for fee in event.asset_charges}
            if event.kind in {'transfer', 'swap'}:
                linked.add(event.other_position_id)
            if (event.date == start and book.position_id in scope.positions
                    and any(other in scope.positions and ((book.position_id in initial_positions) !=
                            (other in initial_positions)) for other in linked)):
                reasons.append(Issue(f'{event.id}: {boundary_reason}', 'boundary'))
    for e in account_events:
        if e.account_id not in scope.accounts:
            continue
        if (e.date == start and e.kind in {'transfer', 'fx'} and e.other_account_id in scope.accounts
                and ((starts.get(e.account_id) == start) != (starts.get(e.other_account_id) == start))):
            reasons.append(Issue(f'{e.id}: {boundary_reason}', 'boundary'))
        if start < e.date <= end or (e.date == start and starts.get(e.account_id) == start):
            if (e.kind in ('cash_open', 'debt_open', 'snapshot') and e.date > start
                    and not (e.kind == 'cash_open' and bank_starts.get(e.account_id) == e.date)
                    and not (e.kind == 'cash_open' and not e.amount and inceptions.get(e.account_id) == e.date)):
                reasons.append(Issue(f'{e.id}: account opening boundary inside interval', 'transaction'))
            if e.kind == 'cash_adjust' and classes.get(e.id, 'boundary') == 'boundary':
                reasons.append(Issue(f'{e.id}: classify or resolve the cash adjustment', 'transaction'))
    return tuple(dict.fromkeys(reasons))


def external_flows(journal, scope, observations, start, end, target, *, security_cash=None, calculation=None,
                   security_events=None, account_events=None, include_account_start=True, dated_issues=None):
    flows, reasons = [], []
    members, accounts = set(scope.positions), set(scope.accounts)
    from portfolio_app.ledger.account_inception import account_inceptions
    inceptions = calculation._account_inceptions if calculation else account_inceptions(journal)
    initial_positions = initial_security_positions(journal, scope, start, calculation=calculation) & members if include_account_start else set()
    bank_starts = _portfolio_bank_starts(journal, scope, calculation)

    def issue(reason, stamp):
        reasons.append(reason)
        if dated_issues is not None:
            dated_issues[stamp].append(reason)

    def add(identity, stamp, sequence, amount, currency, *, include_start=False, event_id='', expense=ZERO, income=ZERO, estimated=False):
        if not (start < stamp <= end or (include_start and start == stamp)):
            return
        value = convert(amount, currency, target, stamp, observations)
        reason = ''
        if value is None:
            if amount is None:
                reason = Issue(f'{identity}: missing cash amount on {stamp}', 'transaction')
            elif not currency:
                reason = Issue(f'{identity}: missing cash currency on {stamp}', 'transaction')
            else:
                reason = Issue(f'{identity}: missing {currency}/{target} FX on {stamp}', 'fx')
        flows.append(ExternalFlow(identity, stamp, sequence, value, reason, event_id,
            convert(expense, currency, target, stamp, observations) or ZERO,
            convert(income, currency, target, stamp, observations) or ZERO, (identity,), estimated))
        if reason:
            issue(reason, stamp)

    for c in replay_securities(journal.securities).cash if security_cash is None else security_cash:
        asset_inside = c.position_id in members
        cash_inside = c.account_id in accounts and not c.external
        bank_start = bank_starts.get(c.account_id)
        if bank_start and (c.date < bank_start or
                (c.date == bank_start and inceptions.get(c.account_id) != bank_start
                 and (not c.value_date or c.value_date == c.date))):
            # Settled security payments already in the opening balance crossed
            # the tracked security boundary before the cash account joined.
            cash_inside = False
        if asset_inside == cash_inside:
            continue
        # Asset-only purchases are contributions; account-only payments out are withdrawals.
        amount = None if c.amount is None else -c.amount if asset_inside else c.amount
        add('security:'+c.id, c.date, c.sequence, amount, c.currency, event_id='security:'+(c.event_id or c.id), estimated=c.estimated,
            include_start=include_account_start and (c.position_id in initial_positions
                or cash_inside and inceptions.get(c.account_id) == start),
            expense=-c.amount if asset_inside and c.kind in ('fee', 'tax') and c.amount is not None else ZERO,
            income=c.amount if asset_inside and c.kind == 'distribution' and c.amount is not None else ZERO)
    entries = ((book, e) for book in journal.securities for e in selected_events(book)) if security_events is None else security_events
    for book, e in entries:
        initial = include_account_start and (book.position_id in initial_positions or e.other_position_id in initial_positions)
        inside_interval = start < e.date <= end or initial and e.date == start
        if e.kind in ('inventory_in', 'inventory_out') and book.position_id in members and inside_interval:
            if e.flow_classification == 'external':
                add(e.id, e.date, e.sequence,
                    None if e.valuation_amount is None else e.valuation_amount*(1 if e.kind == 'inventory_in' else -1),
                    e.valuation_currency, include_start=initial,
                    estimated=e.valuation_amount is not None and (e.estimated or e.valuation_quality == 'estimated'))
            else:
                issue(f'{e.id}: inventory origin or purpose unresolved', e.date)
        if e.kind in ('transfer_in', 'transfer_out') and book.position_id in members and inside_interval:
            price = price_at(observations, (book.position_id, book.instrument_id), e.date, events=selected_events(book))
            amount = e.amount if e.amount is not None else e.quantity*price.amount if price else None
            denomination = e.currency if e.amount is not None else price.currency if price else e.currency
            add(e.id, e.date, e.sequence, None if amount is None else amount*(1 if e.kind == 'transfer_in' else -1), denomination, include_start=initial,
                estimated=e.amount is not None and e.estimated)
        if e.kind == 'swap' and inside_interval:
            source_inside, dest_inside = book.position_id in members, e.other_position_id in members
            if source_inside != dest_inside:
                add(e.id, e.date, e.sequence,
                    None if e.valuation_amount is None else e.valuation_amount*(-1 if source_inside else 1),
                    e.valuation_currency, include_start=initial,
                    estimated=e.valuation_amount is not None and (e.estimated or e.valuation_quality == 'estimated'))
        if e.kind != 'transfer' or not inside_interval:
            continue
        source_inside, dest_inside = book.position_id in members, e.other_position_id in members
        if source_inside == dest_inside:
            continue
        price = price_at(observations, (book.position_id, book.instrument_id), e.date, events=selected_events(book))
        if price is None:
            issue(Issue(f'{e.id}: supply transfer-date market value', 'transaction'), e.date)
            flows.append(ExternalFlow(e.id, e.date, e.sequence, None))
        else:
            add(e.id, e.date, e.sequence, e.quantity * price.amount * (-1 if source_inside else 1), price.currency, include_start=initial)
    classes = dict(observations.classifications)
    if account_events is None:
        account_events = calculation._account_events if calculation else effective_events(journal)
    starts = calculation._account_starts if calculation else account_start_dates(journal, account_events, inceptions=inceptions)
    option_series = calculation._option_series if calculation else {c.id: c for c in journal.option_series}
    for e in account_events:
        option_only = e.kind == 'option_trade' and e.performance_id in accounts
        owner = e.performance_id if option_only else e.account_id
        inside, other = owner in accounts, e.other_account_id in accounts
        initial = include_account_start and (inside and starts.get(owner) == start
                   or other and starts.get(e.other_account_id) == start)
        if option_only:
            if e.fills[0].effect != 'replace_out':
                # A pending delivery records the actual strike settlement. Only
                # the combined stock and option result is known until attribution.
                if e.transfer_pending and not any(
                    b.position_id in members and any(r.id == e.delivery_id for r in b.records)
                    for b in journal.securities
                ):
                    issue(Issue(f'{e.id}: missing share transfer price on {e.date}', 'transaction'), e.date)
                amount = -execution_cash(e, option_series)
                if amount:
                    add(e.id, e.date, e.sequence, amount, e.currency, include_start=initial,
                        expense=sum(f.fee + f.tax for f in e.fills))
        elif e.kind == 'cash_open' and inside and bank_starts.get(e.account_id) == e.date:
            # An opening on the range's first day is already in opening equity.
            if e.amount:
                add(e.id, e.date, e.sequence, e.amount, e.currency)
        elif e.kind == 'cash_flow' and inside:
            add(e.id, e.date, e.sequence, e.amount, e.currency, include_start=initial)
        elif e.kind == 'cash_adjust' and inside:
            classification = classes.get(e.id, 'boundary')
            if classification == 'external':
                add(e.id, e.date, e.sequence, e.amount, e.currency, include_start=initial)
            elif (start < e.date <= end or initial and e.date == start) and (classification == 'boundary' or classification == 'income' and e.amount < 0 or classification == 'expense' and e.amount > 0):
                issue(Issue(f'{e.id}: unresolved cash adjustment', 'transaction'), e.date)
        elif e.kind in ('transfer', 'fx') and inside != (other or (e.kind == 'fx' and not e.other_account_id and inside)):
            if inside:
                add(e.id, e.date, e.sequence, -e.amount, e.currency, include_start=initial)
            elif other:
                add(e.id, e.date, e.sequence, e.other_amount if e.kind == 'fx' else e.amount,
                    e.other_currency if e.kind == 'fx' else e.currency, include_start=initial)
    grouped = {}
    for flow in flows:
        key = (flow.event_id or flow.id, flow.date)
        if key not in grouped:
            grouped[key] = replace(flow, id=key[0])
        else:
            previous = grouped[key]
            grouped[key] = replace(previous,
                amount=previous.amount+flow.amount if previous.amount is not None and flow.amount is not None else None,
                expense=previous.expense+flow.expense, income=previous.income+flow.income,
                estimated=previous.estimated or flow.estimated,
                reason=previous.reason or flow.reason, postings=(*previous.postings, *flow.postings))
    return tuple(sorted(grouped.values(), key=lambda f: (f.date, f.sequence, f.id))), tuple(sorted(set(reasons)))


def xirr(opening, ending, flows, start, end):
    """Compatibility interface for structured, globally isolated XIRR results."""
    from portfolio_app.performance.history_irr import solve_xirr
    result = solve_xirr(opening, ending, flows, start, end)
    return result.value, result.reason


def execution_boundary(journal, scope, flow, observations, target):
    """Standalone trade-time quantity × execution price, never a daily close."""
    if scope.accounts or len(scope.positions) != 1 or scope.unresolved:
        return None
    book = next((b for b in journal.securities if b.position_id == scope.positions[0]), None)
    if book is None:
        return None
    events = selected_events(book)
    event = next((e for e in events if 'security:'+e.id == flow.event_id and e.date == flow.date), None)
    if event is None or event.kind not in ('buy', 'sell') or not event.charges_known or event.gross is None:
        return None
    if sum((e.date, e.sequence) == (event.date, event.sequence) and e.kind != 'opening' for e in events) != 1:
        return None
    earlier = tuple(e.id for e in events if (e.date, e.sequence) < (event.date, event.sequence)
                    or e.kind == 'opening' and e.date <= event.date)
    state = replay_securities((replace(book, active_ids=earlier),)).positions.get(book.position_id)
    if state is None or not state.boundary or state.issues:
        return None
    price = convert(event.gross/event.quantity, event.currency, target, event.date, observations)
    if price is None:
        return None
    before = state.quantity*price
    after = (state.quantity + event.quantity*(1 if event.kind == 'buy' else -1))*price
    return AmountResult(before), AmountResult(after)


def time_weighted(opening, ending, flows, observations, scope, target, *, journal=None):
    ordered = [(flow.date, flow.sequence) for flow in flows if flow.amount or flow.expense or flow.income]
    if len(ordered) != len(set(ordered)):
        return None, Issue('Assign distinct ordering to same-day external flows before calculating exact time-weighted returns', 'ordering')
    previous, factor = opening, Decimal(1)
    invested = opening > 0
    if previous < 0 or ending < 0:
        return None, 'Time-weighted return is unavailable across negative equity'
    for flow in flows:
        if flow.amount == 0 and not flow.expense and not flow.income:
            continue
        before = lookup(observations, 'value', scope.key, flow.date, side='before', boundary=flow.id, currency=target)
        after = lookup(observations, 'value', scope.key, flow.date, side='after', boundary=flow.id, currency=target)
        if (before is None or after is None) and journal is not None:
            derived = execution_boundary(journal, scope, flow, observations, target)
            if derived is not None:
                before, after = before or derived[0], after or derived[1]
        if before is None or after is None:
            return None, Issue(f'{flow.id}: supply exact before/after flow valuations', 'boundary')
        if before.amount < 0 or after.amount < 0 or abs(after.amount-before.amount-flow.amount+flow.expense-flow.income) > Decimal('.01'):
            return None, Issue(f'{flow.id}: flow valuations do not reconcile with nonnegative equity', 'boundary')
        if previous:
            factor *= before.amount/previous
        elif before.amount:
            return None, f'{flow.id}: value appeared without recorded funding'
        denominator = before.amount + max(flow.amount, ZERO)
        numerator = after.amount + max(-flow.amount, ZERO)
        if denominator:
            factor *= numerator/denominator
        elif numerator:
            return None, Issue('Event has income without a supported funded interval', 'funding')
        invested |= denominator > 0
        previous = after.amount
        invested |= previous > 0
    if not invested or (not previous and ending):
        return None, 'Time-weighted return needs a funded interval with supported boundaries'
    result = float(factor * (ending/previous if previous else 1)-1)
    return (result, '') if math.isfinite(result) else (None, 'Return exceeds supported numeric range')


def known_negative_equity_dates(journal, scope, observations, start, end, target='EUR', *, valuations=None, calculation=None):
    """Known total equity at recorded dates, not individual negative balances.

    Check event-day closes as well as supplied valuations and price/FX dates.
    Missing valuations stay unknown; never fill them to establish eligibility.
    Callers rendering many prefixes can reuse these dates and existing values.
    """
    calculation = calculation or HistoryCalculation(journal, observations)
    recorded = calculation.observation_dates(scope, target)
    dates = recorded.chart_dates.union(recorded.boundary_dates, calculation.event_dates(scope))
    negative = {day for day in recorded.negative_equity_dates if start <= day <= end}
    for stamp in sorted(dates):
        if not start <= stamp <= end or stamp in negative:
            continue
        value = (valuations[stamp] if valuations is not None and stamp in valuations else
                 calculation.close(scope, stamp, target))
        if value.amount is not None and value.amount < 0:
            negative.add(stamp)
    return tuple(sorted(negative))


def calculate_history(journal, scope, observations, start, end, target='EUR', *, returns=True, annualized=True, negative_dates=None, calculation=None, method='daily'):
    calculation = calculation or HistoryCalculation(journal, observations)
    negative_dates = None if negative_dates is None else tuple(negative_dates)
    key = ('calculated_history', scope, start, end, target, returns, annualized, negative_dates, method)
    return calculation._get(key, lambda: _calculate_history(journal, scope, observations, start, end, target,
        returns=returns, annualized=annualized, negative_dates=negative_dates, calculation=calculation, method=method))


def _period_capital(calculation, scope, start, end, target):
    opening = calculation.opening(scope, start, target)
    coverage = calculation.coverage(scope, start, end)
    net, missing_flows, estimated = calculation.dated_flows(scope, target).total_with_estimates(start, end, amount_needed=not coverage)
    estimated = estimated or calculation.estimated_account_payments(scope, start, end)
    flow_reasons = tuple(dict.fromkeys((*coverage, *missing_flows)))
    capital = calculation.capital(scope, start, target)
    # A remaining-cost correction changes neither inventory nor cash. It cannot
    # invalidate market-value returns, but the old opening cost no longer proves
    # lifetime capital/gain across the correction. Keep that limitation local.
    cost_boundaries = tuple(Issue(f'{identity}: acquisition-cost basis changed inside interval', 'cost_basis')
        for identity in scope.positions
        if bisect_right(calculation._cost_dates.get(identity, ()), start)
           < bisect_right(calculation._cost_dates.get(identity, ()), end))
    if cost_boundaries:
        capital = AmountResult(None, (*capital.reasons, *cost_boundaries))
    invested = capital.amount + net if capital.amount is not None and net is not None else None
    return PeriodCapital(opening, capital, net, invested, flow_reasons, estimated)


def _calculate_history(journal, scope, observations, start, end, target='EUR', *, returns=True, annualized=True, negative_dates=None, calculation=None, method='daily'):
    if method not in ('daily', 'exact'):
        raise ValueError('Unknown time-weighted return method')
    days = (date.fromisoformat(end)-date.fromisoformat(start)).days
    if days < 0:
        from portfolio_app.portfolio.holdings import DataError
        raise DataError('History end must not precede its start.')
    calculation = calculation or HistoryCalculation(journal, observations)
    observations = calculation.observations
    basis = calculation.period_capital(scope, start, end, target)
    opening, capital = basis.opening_value, basis.opening_capital
    net, invested, flow_reasons = basis.net_contributions, basis.invested_capital, basis.flow_reasons
    ending = calculation.value(scope, end, target)
    gain = ending.amount - opening.amount - net if ending.amount is not None and opening.amount is not None and net is not None else None
    total_gain = ending.amount - invested if ending.amount is not None and invested is not None else None
    opening_gain = opening.amount - capital.amount if opening.amount is not None and capital.amount is not None else None
    reasons = tuple(dict.fromkeys((*opening.reasons, *ending.reasons, *flow_reasons)))
    mwr = twr = None
    option_estimate = False
    mwr_reasons = twr_reasons = reasons
    if gain is not None and returns:
        # Empty inception and liquidation are legitimate. Negative equity remains
        # outside this return contract; zeroes are handled by each method.
        if negative_dates is None:
            negative_dates = known_negative_equity_dates(journal, scope, observations, start, end, target, calculation=calculation)
        negative = any(start <= stamp <= end for stamp in negative_dates)
        flows, _ = calculation.flows(scope, start, end, target)
        # A writer can receive premium before any debit. Even with no intervening
        # marks, solving the reversed cash stream as an investment would be misleading.
        unfunded_credit = (not opening.amount and flows and flows[0].amount < 0
                           and not scope.positions and scope.accounts
                           and all(key in calculation._option_scopes for key in scope.accounts))
        if unfunded_credit:
            mwr_reasons = twr_reasons = (Issue('A net credit does not establish invested capital.', 'funding'),)
        elif negative or opening.amount < 0 or ending.amount < 0:
            mwr_reasons = twr_reasons = (Issue('Percentage return is unavailable across negative equity', 'negative_equity'),)
        else:
            if annualized:
                mwr, reason = xirr(opening.amount, ending.amount, flows, start, end)
                mwr_reasons = (reason,) if reason else ()
            if method == 'exact':
                twr, reason = time_weighted(opening.amount, ending.amount, flows, observations, scope, target, journal=journal)
            else:
                from portfolio_app.performance.history_twr import daily_time_weighted
                twr, reason, option_estimate = daily_time_weighted(
                    calculation, scope, start, end, target, opening.amount, ending.amount, flows)
            twr_reasons = (reason,) if reason else ()
    return PersonalPerformance(opening.amount, ending.amount, net, invested, gain, mwr, twr, days,
        tuple(dict.fromkeys((*opening.reasons, *ending.reasons))), flow_reasons, mwr_reasons, twr_reasons,
        capital.amount, opening_gain, total_gain, capital.reasons, ending.evidence, method, basis.estimated, option_estimate)
