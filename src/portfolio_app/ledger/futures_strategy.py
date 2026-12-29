"""Dated ownership of futures investment histories, without broker postings."""
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from portfolio_app.derivatives.derivative_types import ZERO, identifier, iso_date, money
from portfolio_app.portfolio.holdings import DataError


@dataclass(frozen=True)
class FundingChange:
    date: str
    amount: Decimal
    # Stable one-based index within the append-only pool history.
    replaces: int = 0
    reference: str = ''

    def __post_init__(self):
        iso_date(self.date)
        object.__setattr__(self, 'amount', money(self.amount))
        if type(self.replaces) is not int or self.replaces < 0 or not isinstance(self.reference, str):
            raise DataError('Invalid strategy funding reference.')
        if not self.amount and not self.replaces:
            raise DataError('Enter a nonzero funding change.')


@dataclass(frozen=True)
class FuturesStrategy:
    id: str
    name: str
    members: tuple[str, ...]
    start: str
    bucket_id: str = ''
    end: str = ''
    funding: tuple[FundingChange, ...] = ()
    # Freeze the original principal before standalone allocations can change.
    original_principal: Decimal | None = None
    # Retain the investment's original policy key independently of journal IDs.
    plan_id: str = ''

    @property
    def planning_key(self):
        return self.plan_id or self.id

    def __post_init__(self):
        identifier(self.id)
        identifier(self.name, 'Strategy name')
        if not isinstance(self.bucket_id, str) or not isinstance(self.members, (tuple, list)):
            raise DataError('Invalid strategy membership or category.')
        object.__setattr__(self, 'members', tuple(identifier(i) for i in self.members))
        if len(set(self.members)) != len(self.members) or not self.members:
            raise DataError('Select one or more distinct investments.')
        if not isinstance(self.plan_id, str) or self.plan_id and self.plan_id != self.members[0]:
            raise DataError('Invalid strategy planning identity.')
        iso_date(self.start, optional=bool(self.plan_id))
        iso_date(self.end, optional=True)
        if bool(self.end) != (self.original_principal is not None):
            raise DataError('Only a separated strategy retains its original principal.')
        if self.end:
            object.__setattr__(self, 'original_principal', money(self.original_principal))
            if self.original_principal < 0:
                raise DataError('Invalid original strategy principal.')
        if self.end and self.end < self.start:
            raise DataError('Strategy ends before its start.')
        object.__setattr__(self, 'funding', tuple(self.funding))
        previous = self.start
        replaced = set()
        for index, change in enumerate(self.funding, 1):
            if isinstance(change, FundingChange) and change.replaces:
                ref = change.replaces
                if ref >= index or ref in replaced or self.funding[ref-1].date != change.date:
                    raise DataError('Correct the current funding entry on its original date.')
                replaced.add(ref)
                continue
            if not isinstance(change, FundingChange) or change.date < previous or (self.end and change.date > self.end):
                raise DataError('Funding must be dated in order within the strategy.')
            previous = change.date

    @property
    def effective_funding(self):
        replaced = {item.replaces for item in self.funding}
        return tuple(sorted((item for i, item in enumerate(self.funding, 1)
                             if i not in replaced and item.amount), key=lambda x: x.date))

    @property
    def net_funding(self):
        return sum((item.amount for item in self.effective_funding), ZERO)


def validate_strategies(strategies, investments, positions):
    """Intervals are start-inclusive and end-exclusive. Same-day transitions follow journal order."""
    seen = set(investments) | set(positions)
    owners = {}
    linked = {p.investment_id for p in positions.values()}
    for strategy in strategies:
        if not isinstance(strategy, FuturesStrategy) or strategy.id in seen:
            raise DataError('Invalid or duplicate strategy identity.')
        seen.add(strategy.id)
        if not strategy.start or strategy.start > date.today().isoformat() or strategy.end > date.today().isoformat() or any(
                entry.date > date.today().isoformat() for entry in strategy.funding):
            raise DataError('Strategy dates cannot be in the future.')
        if not set(strategy.members) <= investments.keys() & linked:
            raise DataError('Every strategy member needs an existing contract history.')
        if len({(investments[i].account_id, investments[i].currency) for i in strategy.members}) != 1:
            raise DataError('Choose investments with the same account and settlement currency.')
        for member in strategy.members:
            if member in owners and (not owners[member] or owners[member] > strategy.start):
                raise DataError('This investment already belongs to a strategy on that date.')
            owners[member] = strategy.end


def combine_investments(journal, strategy):
    if strategy.plan_id or strategy.end or strategy.funding or strategy.start > date.today().isoformat():
        raise DataError('Start a strategy with existing capital on or before today.')
    if any(item.date > strategy.start and item.investment_id in strategy.members for item in journal.capital_history):
        raise DataError('Start the strategy on or after the latest member allocation.')
    return replace(journal, version=max(9 if len(strategy.members) == 1 else 8, journal.version),
                   strategies=(*journal.strategies, strategy))


def combine_independent(journal, pool):
    """Close individual strategy intervals and carry their funded principal forward."""
    for current in journal.active_strategies:
        member = current.members[0]
        if len(current.members) == 1 and member in pool.members:
            item = next(i for i in journal.investments if i.id == member)
            journal = split_strategy(journal, current.id, pool.start,
                                     {member: item.allocated_capital + current.net_funding})
    return combine_investments(journal, pool)


def update_strategy(journal, identity, *, name, bucket_id, amount=ZERO, day=None, correction=0, reference=''):
    """Change analytical funding only. A deposit or withdrawal is a separate account event."""
    current = next((s for s in journal.active_strategies if s.id == identity), None)
    if current is None:
        raise DataError('Select an active futures strategy.')
    updated = replace(current, name=name, bucket_id=bucket_id)
    amount = money(amount)
    if amount or correction:
        from portfolio_app.derivatives.futures_investments import attributed_cash
        from portfolio_app.ledger.account_journal import replay
        if not day or day > date.today().isoformat():
            raise DataError('Enter a funding date on or before today.')
        if current.plan_id and any(c.date > day and c.investment_id == current.plan_id
                                   for c in journal.capital_history):
            raise DataError('Choose a date on or after the last capital allocation.')
        updated = replace(updated, funding=(*current.funding, FundingChange(day, amount, correction, reference)))
        if correction and current.funding[correction-1].reference.startswith('transfer:'):
            raise DataError('Reverse a transfer with a transfer in the opposite direction.')
        amount = updated.net_funding - current.net_funding
        investments = {i.id: i for i in journal.investments}
        first = investments[current.members[0]]
        key = first.account_id, first.currency
        checkpoints = {day, *(c.date for c in current.effective_funding if c.date > day)}
        for stamp in [*sorted(t for t in checkpoints if t < date.today().isoformat()), None]:
            state = replay(journal, as_of=stamp)
            if key in state.unknown_cash:
                raise DataError('Reconcile incomplete account cash before changing funding.')
            balances = attributed_cash(journal, state, *key, as_of=stamp)
            if amount > 0 and sum(balances.values(), ZERO) + amount > state.cash.get(key, ZERO):
                raise DataError('Funding exceeds unallocated cash on the selected date.' if stamp else
                                'Funding exceeds unallocated account cash.')
            if amount < 0 and balances[current.id] + amount < 0:
                raise DataError('Reduction exceeds strategy cash on the selected date.' if stamp else
                                'Reduction exceeds strategy cash.')
    return replace(journal, strategies=tuple(updated if s.id == identity else s for s in journal.strategies))


def split_strategy(journal, identity, day, allocations):
    """Return principal to individual members. No trade, gain or external flow."""
    from portfolio_app.ledger.security_history import CapitalAllocation
    current = next((s for s in journal.active_strategies if s.id == identity), None)
    if (current is None or day > date.today().isoformat() or set(allocations) != set(current.members)
            or any(a.date > day and a.investment_id in allocations for a in journal.capital_history)):
        raise DataError('Review the strategy, date and allocations for all members.')
    principal = sum((i.allocated_capital for i in journal.investments if i.id in allocations), ZERO)
    closed = replace(current, end=day, original_principal=principal)
    amounts = {i: money(v) for i, v in allocations.items()}
    if principal + current.net_funding < 0:
        raise DataError('Reallocate recovered principal before separating positions. Standalone allocations cannot be negative.')
    if sum(amounts.values(), ZERO) != principal + current.net_funding:
        raise DataError('Member allocations must add up to the strategy principal.')
    history = list(journal.capital_history)
    investments = []
    for item in journal.investments:
        if item.id in amounts and item.allocated_capital != amounts[item.id]:
            item = replace(item, allocated_capital=amounts[item.id])
            history.append(CapitalAllocation(f'split:{identity}:{item.id}', item.id, day, item.allocated_capital))
        investments.append(item)
    return replace(journal, investments=tuple(investments), capital_history=tuple(history),
                   strategies=tuple(closed if s.id == identity else s for s in journal.strategies))


def add_new_member(journal, parent, member, day, pool_id, name):
    """Attach a brand new, zero-principal history or form a pool with one standalone."""
    from portfolio_app.ledger.account_journal import effective_events
    positions = {p.id for p in journal.positions if p.investment_id == member}
    item = next(i for i in journal.investments if i.id == member)
    current = next((s for s in journal.active_strategies if s.id == parent), None)
    if (item.allocated_capital or any(e.date < day and e.position_id in positions for e in effective_events(journal))
            or current and day < current.start):
        raise DataError('Only a new product opened during this strategy can join without a capital transfer.')
    if current:
        updated = replace(current, members=(*current.members, member))
        return replace(journal, strategies=tuple(updated if s.id == parent else s for s in journal.strategies))
    pool = investment_strategy(journal, parent)
    if pool.start and day < pool.start:
        raise DataError('Only a new product opened during this strategy can join without a capital transfer.')
    pool = replace(pool, id=pool_id, name=name or pool.name, start=pool.start or day,
                   members=(parent, member))
    return replace(journal, version=max(9, journal.version), strategies=(*journal.strategies, pool))


def transfer_funding(journal, source, destination, amount, day):
    """One reviewed reallocation. Identical broker balances before and after."""
    amount = money(amount)
    pools = {p.id: p for p in journal.active_strategies}
    if source == destination or amount <= 0 or {source, destination} - pools.keys():
        raise DataError('Choose two different active strategies and a positive amount.')
    items = {i.id: i for i in journal.investments}
    if len({(items[pools[i].members[0]].account_id, items[pools[i].members[0]].currency)
            for i in (source, destination)}) != 1:
        raise DataError('Choose investments with the same account and settlement currency.')
    link = f'transfer:{source}:{len(pools[source].funding)+1}'
    for i, value in ((source, -amount), (destination, amount)):
        pool = pools[i]
        journal = update_strategy(journal, i, name=pool.name, bucket_id=pool.bucket_id,
                                  amount=value, day=day, reference=link)
    return journal


def _allocations(journal, member):
    """Effective totals in journal order for ties, excluding replaced evidence."""
    replaced = {a.replaces for a in journal.capital_history if a.replaces}
    return sorted((a for a in journal.capital_history if a.investment_id == member
                   and a.id not in replaced), key=lambda a: a.date)


def first_trade_date(journal, positions):
    """Only an effective opening trade establishes a pre-trade starting point."""
    from portfolio_app.ledger.account_journal import effective_events
    opening = ''
    for event in effective_events(journal):
        if opening and event.date > opening:
            break
        if event.position_id in positions:
            if event.kind == 'snapshot':
                return ''
            if event.kind == 'trade':
                opening = event.date
    return opening


def starts_before_trading(journal, pool):
    """An investment can start before its first fill. Grouping and splits use closing balances."""
    if not pool.plan_id or not pool.start:
        return False
    if any(s.end and s.end <= pool.start and pool.plan_id in s.members for s in journal.strategies):
        return False
    positions = {p.id for p in journal.positions if p.investment_id in pool.members}
    return first_trade_date(journal, positions) == pool.start


def investment_strategy(journal, member):
    """Resolve an owner without migrating the journal or inventing an inception."""
    for pool in journal.active_strategies:
        if member in pool.members:
            return pool
    item = next(i for i in journal.investments if i.id == member)
    previous = next((s for s in reversed(journal.strategies) if member in s.members), None)
    history = _allocations(journal, member)
    start = previous.end if previous else (history[0].date if history else '')
    # Legacy records can have signed changes recorded as new totals without
    # a dated opening. Never substitute today's principal for original capital.
    reference = item.reference_capital
    reconciled = item.allocated_capital == (history[-1].amount if history else reference)
    if not previous and reference > 0 and reconciled and (not history or history[0].amount != reference):
        trade = first_trade_date(journal, {p.id for p in journal.positions if p.investment_id == member})
        if trade and (not start or trade < start):
            start = trade
    # The journal enforces one category across an investment's expiries.
    category = next((p.bucket_id for p in journal.positions if p.investment_id == member), '')
    return FuturesStrategy(item.id, item.name, (item.id,), start, category, plan_id=item.id)


def record_strategy(journal, pool, identity, start):
    """Prepare a reviewed first strategy edit. Its planner key remains unchanged."""
    if pool in journal.active_strategies:
        return journal, pool
    if (not start or pool != investment_strategy(journal, pool.members[0])
            or pool.start and start != pool.start):
        raise DataError('Review the opening date and strategy membership.')
    recorded = replace(pool, id=identity, start=start)
    return replace(journal, version=max(journal.version, 9),
                   strategies=(*journal.strategies, recorded)), recorded


def funding_history(journal, pool):
    """Return opening principal and signed changes, including pre-upgrade allocations.

    Stored principal already includes the legacy changes. Reconstruct the
    opening basis for historical use only. Never post those changes again.
    """
    items = {i.id: i for i in journal.investments}
    principal = pool.original_principal if pool.end else sum(
        (items[i].allocated_capital for i in pool.members), ZERO)
    changes = pool.effective_funding
    if not pool.plan_id:
        return principal, changes
    history = _allocations(journal, pool.plan_id)
    if pool.end:
        # A separation may reallocate capital on the closing date.
        boundary = next((n for n, a in enumerate(history)
                         if a.id == f'split:{pool.id}:{pool.plan_id}'), len(history))
        history = [a for a in history[:boundary] if a.date <= pool.end]
    if not history:
        return principal, changes
    if history[-1].amount != principal:
        raise DataError('Reconcile dated allocations with the recorded principal.')
    prior = []
    if history[0].date > pool.start:
        reference = items[pool.plan_id].reference_capital
        if not reference or not starts_before_trading(journal, pool):
            raise DataError('Set a dated opening allocation to calculate returns.')
        if history[0].amount != reference:
            prior.append(FundingChange(history[0].date, history[0].amount - reference))
    same_day = len(history) > 1 and history[1].date == pool.start and starts_before_trading(journal, pool)
    for before, after in zip(history, history[1:]):
        if (after.date > pool.start or same_day and after.date == pool.start) and before.amount != after.amount:
            prior.append(FundingChange(after.date, after.amount - before.amount))
    return (principal - sum((c.amount for c in prior), ZERO),
            tuple(sorted((*prior, *changes), key=lambda c: c.date)))


def accounting_key(journal, planning_key):
    """Resolve a saved reserve to the current account cash owner."""
    return next((s.id for s in journal.active_strategies if s.planning_key == planning_key), planning_key)
