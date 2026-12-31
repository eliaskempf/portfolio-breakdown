"""Cent-exact cash routing and the ordinary part of a combined contribution."""
from collections import defaultdict
from dataclasses import dataclass, field, replace
from math import isfinite

from portfolio_app.derivatives.strategy_cash import cents
from portfolio_app.portfolio.level_planning import LevelDraft, LevelPlanner, LevelRules
from portfolio_app.portfolio.rebalancing import PlanMessage, RebalanceError


def shares(amount, gaps):
    """Largest remainders with stable input order at exact ties."""
    total = sum(gaps.values())
    if amount >= total:
        return gaps.copy()
    result = {k: amount * v // total for k, v in gaps.items()}
    ranked = sorted(gaps, key=lambda k: -(amount * gaps[k] % total))
    for k in ranked[:amount - sum(result.values())]:
        result[k] += 1
    return result


@dataclass(frozen=True)
class FundingShortfall:
    """Provisional share and required top-up in cents before redistribution."""
    share: int
    required: int


def route_cash(pools, levels, priority, budget, ordinary_gap):
    """Reject underfunded gates and repeat the split without those destinations."""
    blocked = {}
    ids = [p.reserve.id for p in pools]
    if priority in ('off', 'release'):
        return dict.fromkeys(ids, 0), blocked
    required = {p.reserve.id: (levels[p.reserve.id].to_minimum if p.reserve.partial == 'minimum'
                               else levels[p.reserve.id].to_target)
                for p in pools if p.reserve.partial != 'allow'}
    while True:
        available = budget
        added = dict.fromkeys(ids, 0)
        active = [k for k in ids if k not in blocked]
        if priority in ('minimum', 'target'):
            tier = shares(available, {k: levels[k].to_minimum for k in active})
            added.update(tier)
            available -= sum(tier.values())
        gaps = {k: levels[k].to_target - added[k] for k in active}
        if priority != 'target':
            gaps[None] = ordinary_gap
        for k, value in shares(available, gaps).items():
            if k is not None:
                added[k] += value
        rejected = next((k for k in reversed(active) if added[k] < required.get(k, 0)), None)
        if rejected is None:
            return added, blocked
        blocked[rejected] = FundingShortfall(added[rejected], required[rejected])


@dataclass(frozen=True)
class Purchases:
    amounts: dict
    issues: tuple = ()
    draft: LevelDraft | None = field(default=None, compare=False, repr=False)
    problems: dict = field(default_factory=dict, compare=False, repr=False)

    @classmethod
    def from_draft(cls, draft, problems):
        messages = tuple(PlanMessage(v.template, **v.values) if isinstance(v, RebalanceError) else v
                         for v in problems.values())
        return cls(draft.purchases(), messages, draft, problems)


def ordinary_allocation(allocation, positions):
    """Infer a sole child's share before filtering any ordinary holdings.

    Include fixed cash and dormant positions in the structure. Account-backed
    futures were already removed by capital_plan_positions.
    """
    if positions.empty or not allocation or not allocation.buckets:
        return allocation, ()
    if all(c.target is not None for c in allocation.buckets):
        return allocation, ()
    occupied = set(positions.bucket_id)
    children = defaultdict(list)
    for category in allocation.buckets:
        children[category.parent].append(category)
    inferred = tuple(c.id for c in allocation.buckets if c.target is None
                     and c.parent not in occupied and len(children[c.parent]) == 1)
    if not inferred:
        return allocation, ()
    updated = tuple(replace(c, target=1.) if c.id in inferred else c for c in allocation.buckets)
    return replace(allocation, buckets=updated), inferred


def missing_targets(allocation, positions, eligible):
    """Group missing ancestors of purchase candidates by their editor scope."""
    if positions.empty:
        return {}
    categories = {c.id: c for c in allocation.buckets}
    pending = set(positions.loc[positions.position_id.isin(eligible), 'bucket_id'])
    visited = set()
    while pending:
        key = pending.pop()
        if not key or key in visited or key not in categories:
            continue
        visited.add(key)
        pending.add(categories[key].parent)
    missing = defaultdict(list)
    for c in allocation.buckets:
        if c.id in visited and c.target is None:
            missing[c.parent].append(c.id)
    return dict(missing)


class Ordinary:
    """Value tracked funding once, then use the same validated tree for every candidate."""
    def __init__(self, rows, allocation, options, *, source='', amount=0):
        # Candidate calculations need only the capital inputs and display labels.
        # Pandas otherwise deep-copies valuation metadata on every column access.
        self.rows = rows.filter(items=['position_id', 'id', 'name', 'short_name', 'account', 'ticker',
                                       'portfolio', 'bucket_id', 'within_bucket_target', 'shares',
                                       'current_value_reporting', 'fixed_cash']).copy()
        self.rows.attrs.clear()
        allocation, _ = ordinary_allocation(allocation, self.rows)
        self.allocation = allocation
        self.options = options
        self.cache = {}
        self._planner = None
        self.source = source
        if source:
            mask = self.rows.position_id.eq(source)
            if mask.sum() != 1 or not self.rows.loc[mask, 'fixed_cash'].all():
                raise RebalanceError('Choose a posted cash account for internal funding.')
            balance = cents(self.rows.loc[mask, 'current_value_reporting'].item())
            if balance < amount:
                raise RebalanceError('The selected account cannot cover this amount.')
            self.rows.loc[mask, 'current_value_reporting'] = (balance - amount) / 100
        self.total = cents(self.rows.current_value_reporting.sum(skipna=False))
        self.base = {}
        self.weights = {}
        self.shared_targets = set()
        self.flexible = defaultdict(list)
        self.fixed = defaultdict(int)
        eligible = set(options['eligible_ids'])
        for row in self.rows.itertuples():
            key = row.bucket_id
            value = cents(row.current_value_reporting)
            target = row.within_bucket_target
            if row.position_id in eligible and key not in self.weights:
                fraction = allocation.global_target(key) if key else 1.
                if not isfinite(fraction):
                    raise RebalanceError('Set category targets before combining ordinary purchases and collateral.')
                self.weights[key] = fraction
                if key and allocation.flexible(key):
                    self.shared_targets.add(key)
            if row.position_id not in eligible or (options.get('no_new_positions') and not row.shares):
                self.fixed[key] += value
            elif target is None or key in self.shared_targets or not isfinite(float(target)):
                self.flexible[key].append((row.position_id, value))
            else:
                self.base[row.position_id] = (key, target, value)

    def deficits(self, capital, purchases=None):
        buys = purchases or {}
        result = {}
        remaining = defaultdict(int)
        for key in self.flexible:
            remaining[key] = round(capital * self.weights[key]) - self.fixed[key]
        for pid, (key, target, value) in self.base.items():
            desired = round(capital * self.weights[key] * target)
            remaining[key] -= desired
            result['position', pid] = max(0, desired - value - buys.get(pid, 0))
        for key, group in self.flexible.items():
            gap = max(0, remaining[key] - sum(v + buys.get(pid, 0) for pid, v in group))
            if key in self.shared_targets:
                # Reserve one budget. Only the leaf planner can choose its purchases.
                result['category', key] = gap
                continue
            for i, (pid, _) in enumerate(group):
                result['position', pid] = gap // len(group) + int(i < gap % len(group))
        return result

    def level_planner(self, budget, equity):
        if self._planner is None:
            self._planner = LevelPlanner(self.rows, self.allocation, '', budget / 100,
                                         purchase_ids=tuple(self.rows.position_id), **self.options)
        return self._planner.with_budget(budget / 100, portfolio_final=equity / 100)

    def buy(self, budget, capital, proportional, equity, *, restrictions=None):
        if not budget or not self.options['eligible_ids']:
            return Purchases({})
        if restrictions is not None:
            # A changed budget replaces the split, but never spends cash explicitly
            # held back or reintroduces a category or investment the user skipped.
            planner = self.level_planner(budget, equity)
            draft = replace(restrictions, cents=budget, splits={})
            draft, issues = planner.distribute_ready(draft)
            return Purchases.from_draft(draft, issues)
        key = budget, capital if proportional else None, equity if self.options.get('max_allocations') else None
        if key in self.cache:
            return self.cache[key]
        try:
            planner = self.level_planner(budget, equity)
            draft = planner.empty
            if proportional:
                gaps = self.deficits(capital)
                amounts = shares(budget, gaps)
                if sum(amounts.values()) == budget:
                    try:
                        draft = self._split(planner, draft, '', amounts)
                    except RebalanceError:
                        draft = planner.empty
            draft, issues = planner.distribute_ready(draft)
            result = Purchases.from_draft(draft, issues)
        except RebalanceError as error:
            result = Purchases({}, (PlanMessage(error.template, **error.values),))
        # Drafts include every funded branch. Keep a bounded set during large searches.
        if len(self.cache) >= 128:
            self.cache.pop(next(iter(self.cache)))
        self.cache[key] = result
        return result

    def manual(self, budget, amounts, equity):
        """Pass edits through the same trade limits, eligibility and category caps."""
        if set(amounts) - set(self.options['eligible_ids']) or any(
                type(v) is not int or v < 0 for v in amounts.values()) or sum(amounts.values()) > budget:
            raise RebalanceError('The split exceeds its budget or contains an unknown destination.')
        if not budget:
            return Purchases({})
        planner = LevelPlanner(self.rows, self.allocation, '', budget / 100,
                               purchase_ids=tuple(self.rows.position_id), **self.options)
        planner.portfolio_final = equity / 100
        positions = {('position', pid): amount for pid, amount in amounts.items()}
        draft = self._split(planner, planner.empty, '', positions)
        if planner.required - draft.purchases().keys():
            raise RebalanceError('The contribution or trade limit cannot cover every required purchase.')
        if planner.cap_scope == 'bucket':
            values = dict(planner.values)
            for pid, value in draft.purchases().items():
                for owner in values:
                    if planner.owner[pid] in self.allocation.descendants(owner):
                        values[owner] += value / 100
            for pid, value in draft.purchases().items():
                total = self.rows.loc[self.rows.position_id.eq(pid), 'current_value_reporting'].item() + value/100
                if pid in planner.caps and total > planner.caps[pid] * values[planner.owner[pid]] + 1e-8:
                    raise RebalanceError('This split exceeds the final category cap.')
        return Purchases(draft.purchases())

    def _split(self, planner, draft, parent, amounts):
        split = {dest: value for dest, value in amounts.items()
                 if dest[0] == 'position' and planner.owner[dest[1]] == parent}
        children = {}
        for child in self.allocation.children(parent):
            dest = ('category', child.id)
            if dest in amounts:
                split[dest] = amounts[dest]
                continue
            owners = self.allocation.descendants(child.id)
            children[child.id] = {(kind, key): value for (kind, key), value in amounts.items()
                                  if value and (key if kind == 'category' else planner.owner[key]) in owners}
            split[dest] = sum(children[child.id].values())
        draft = planner.distribute(draft, parent, LevelRules(), manual=split)
        for key, buys in children.items():
            if buys:
                draft = self._split(planner, draft, key, buys)
        return draft


def projected_capital(display, plan, amount, source):
    """Apply a combined plan once to capital rows, including shared strategies.

    Unassigned cash stays in the source account for an internal draw. An
    external remainder is shown as unallocated cash in the impact table.
    """
    moves = defaultdict(int, plan.purchases.amounts)
    for identity, level in plan.levels.items():
        moves[identity] += plan.additions[identity] - plan.released[identity] - level.fees
    if source:
        moves[source] -= amount - plan.remainder
    if display.position_id.duplicated().any() or moves.keys() - set(display.position_id):
        raise RebalanceError('Portfolio positions changed. Calculate the plan again.')
    after = display.copy()
    after['current_value_reporting'] = (display.current_value_reporting
                                        + display.position_id.map(dict(moves)).fillna(0) / 100)
    return after, 0. if source else plan.remainder / 100
