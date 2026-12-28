"""Session-local, parent-first contribution drafts with fixed sibling budgets."""
from dataclasses import dataclass, field, replace
from collections import deque
from copy import copy
import math
from time import monotonic

import numpy as np
import pandas as pd

from portfolio_app.portfolio.category_rebalancing import category_plan, covered_members
from portfolio_app.interface.shared.display_names import ambiguous_position_labels, instrument_name
from portfolio_app.portfolio.level_routing import Destination, route_level
from portfolio_app.portfolio.rebalancing import (
    PlanMessage, RebalanceError, _positive_cents, CashCandidate, cash_candidates, fixed_cash, prepare_rebalance,
)
from portfolio_app.portfolio.scoped_rebalancing import trade_count_choices
from portfolio_app.portfolio.strategic import bucket_positions


@dataclass(frozen=True)
class LevelRules:
    maximum_categories: int | None = None
    minimum: int = 0
    overrides: dict = field(default_factory=dict)  # Category IDs to cents.

    def floor(self, child):
        return self.overrides.get(child, self.minimum)


@dataclass(frozen=True)
class Split:
    amounts: dict
    rules: LevelRules
    manual: bool = False


@dataclass(frozen=True)
class LevelDraft:
    root: str
    cents: int
    splits: dict = field(default_factory=dict)
    exclusions: dict = field(default_factory=dict)  # Parent IDs to skipped child IDs.
    held_cash: dict = field(default_factory=dict)  # Explicit cash decisions, in cents at each parent.
    category_rules: dict = field(default_factory=dict)  # Custom limits survive changes to ancestor budgets.
    skipped_positions: frozenset = frozenset()

    def budgets(self):
        result = {self.root: self.cents}
        for split in self.splits.values():
            result.update({key: value for (kind, key), value in split.amounts.items() if kind == 'category'})
        return result

    def purchases(self):
        return {key: value for split in self.splits.values()
                for (kind, key), value in split.amounts.items() if kind == 'position'}

    def breakdown(self):
        """One terminal row per purchase or unresolved budget, in tree order."""
        def visit(parent, budget):
            split = self.splits.get(parent)
            amounts = split.amounts if split else {}
            for (kind, key), value in amounts.items():
                if kind == 'category':
                    yield from visit(key, value)
                else:
                    yield parent, key, value
            remaining = budget - sum(amounts.values())
            if remaining:
                yield parent, None, remaining
        yield from visit(self.root, self.cents)


def _funded_combinations(frontiers, slots, open_floors):
    """Keep distinct outside debits and progress toward floors shared with the payer."""
    choices = [(0, 0, 0., {})]
    for frontier in frontiers:
        updated = {}
        for used, invested, error, selected in choices:
            for count, spend, gap, purchases in frontier:
                if used + count > slots:
                    continue
                parts = {**selected, **purchases}
                progress = tuple(min(floor, sum(sum(amounts.values()) for key, amounts in parts.items()
                                                if key in subtree)) for floor, subtree in open_floors)
                state = (used+count, invested+spend, progress)
                if state not in updated or error+gap < updated[state][2]:
                    updated[state] = (used+count, invested+spend, error+gap, parts)
                if len(updated) > 1024:
                    raise RebalanceError('Too many funded purchase combinations to compare. Distribute one branch first.')
        choices = updated.values()
    return choices


class LevelPlanner:
    def __init__(self, valued, config, root, amount, *, eligible_ids, minimum_purchase=25.,
                 max_trades=100, buy_all=False, no_new_positions=False, max_allocations=None,
                 cap_scope='portfolio', macro_tolerance=.5, position_tolerance=.5,
                 portfolio=None, purchase_ids=None, investment_preview=False, funding=None, relative=False):
        self.config = config
        self.empty = LevelDraft(root, _positive_cents(amount, 'contribution'))
        self.rows = bucket_positions(valued, config, root)
        self.portfolio = valued if portfolio is None else portfolio
        self.purchase_ids = purchase_ids
        self.relative = relative
        if not root and purchase_ids is not None:
            unassigned_overlay = self.rows.bucket_id.eq('') & ~self.rows.position_id.isin(purchase_ids)
            self.rows = self.rows.loc[~unassigned_overlay]
        self.covered = covered_members(self.rows, purchase_ids)
        # Use the actual-capital solver when its coverage, funding or cap equations matter.
        self.investment_preview = (investment_preview or funding is not None or relative
                                   or (bool(max_allocations) and cap_scope == 'bucket')
                                   or not self.covered.all())
        if self.rows.position_id.duplicated().any() or not set(self.rows.bucket_id) <= config.descendants():
            raise RebalanceError('Assign each source position to one saved category before planning.')
        values = self.rows.current_value_reporting
        if not np.isfinite(values).all() or (values < 0).any():
            raise RebalanceError('This scope needs complete, nonnegative capital valuations.')
        cash = fixed_cash(self.rows)
        selected = self.rows.position_id.isin(eligible_ids) & ~cash
        if purchase_ids is not None:
            selected &= self.rows.position_id.isin(purchase_ids)
        if buy_all and no_new_positions and (selected & self.rows.shares.eq(0)).any():
            raise RebalanceError('Buying every selected position conflicts with existing positions only.')
        if no_new_positions:
            selected &= self.rows.shares.gt(0)
        self.eligible = set(self.rows.loc[selected, 'position_id'])
        self.trade_limit = max_trades
        if type(max_trades) is not int or max_trades < 1:
            raise RebalanceError('Maximum trades must be a positive whole number.')
        self.minimum = _positive_cents(minimum_purchase, 'minimum purchase')
        self.required = self.eligible if buy_all else set()
        self._check_required_budget()
        self.caps = max_allocations or {}
        self.cap_scope = cap_scope
        if cap_scope not in {'portfolio', 'bucket'} or any(
                not math.isfinite(cap) or not 0 <= cap <= 1 for cap in self.caps.values()):
            raise RebalanceError('Choose a cap basis and maximum allocations between zero and 100%.')
        if not all(math.isfinite(v) and 0 <= v <= 100 for v in (macro_tolerance, position_tolerance)):
            raise RebalanceError('Category and position tolerances must be between zero and 100%.')
        self.funding = funding
        self.posted = None
        if funding is not None:
            account = self.portfolio.loc[self.portfolio.position_id.eq(funding)]
            if len(account) != 1 or not fixed_cash(account).all() or not math.isfinite(account.current_value_reporting.iloc[0]):
                raise RebalanceError('Funding requires a known posted account balance in the reporting currency.')
            self.posted = float(account.current_value_reporting.iloc[0])
            if self.posted < 0:
                raise RebalanceError('The selected funding account has a negative balance.')
        self.portfolio_final = self.portfolio.current_value_reporting.sum(skipna=False) + (amount if funding is None else 0)
        self._check_cap_basis()
        self.macro_margin = macro_tolerance / 100
        self.member_margin = position_tolerance / 100
        self.owner = self.rows.set_index('position_id').bucket_id.to_dict()
        self.direct = {key: group for key, group in self.rows.groupby('bucket_id', sort=False)}
        # Budget variants share the same validated positions and target bands.
        self._leaf_inputs = {}
        self.names = {}
        # Read each wide valuation row once for all visits to its category.
        # Funding debits, exclusions and caps still depend on the current draft.
        self._members = {}
        for row, covered, fixed in zip(self.rows.itertuples(), self.covered, cash):
            self.names[row.position_id] = instrument_name(row)
            if covered:
                self._members.setdefault(row.bucket_id, []).append((
                    row.position_id, row.current_value_reporting, row.within_bucket_target,
                    getattr(row, 'account', ''), fixed))
        # Account labels already distinguish locations in the tree and split editor.
        for _, group in self.rows.groupby(['bucket_id', 'account'] if 'account' in self.rows else 'bucket_id', dropna=False):
            self.names.update(ambiguous_position_labels(
                (r.position_id, self.names[r.position_id], r.name, '') for r in group.itertuples()))
        self.values = values.groupby(self.rows.bucket_id).sum().to_dict()

        self.required_count = {key: len(self.required.intersection(group.position_id)) for key, group in self.direct.items()}
        self.buyable_count = {key: len(self.eligible.intersection(group.position_id)) for key, group in self.direct.items()}
        # Aggregate over the tree once. Categories without holdings retain their identity.
        children = {}
        for bucket in config.buckets:
            children.setdefault(bucket.parent, []).append(bucket.id)
        def rollup(parent):
            value = self.values.get(parent, 0.)
            count = self.required_count.get(parent, 0)
            buyable = self.buyable_count.get(parent, 0)
            for child in children.get(parent, ()):
                rollup(child)
                value += self.values[child]
                count += self.required_count[child]
                buyable += self.buyable_count[child]
            self.values[parent], self.required_count[parent] = value, count
            self.buyable_count[parent] = buyable
        rollup(root)

    def _check_required_budget(self):
        if len(self.required) > self.trade_limit or len(self.required)*self.minimum > self.empty.cents:
            raise RebalanceError('The contribution or trade limit cannot cover every required purchase.')

    def with_budget(self, amount, *, portfolio_final):
        """Share the validated portfolio tree across drafts of the same search."""
        candidate = copy(self)
        candidate.empty = LevelDraft(self.empty.root, _positive_cents(amount, 'contribution'))
        candidate._check_required_budget()
        candidate.portfolio_final = portfolio_final
        candidate._check_cap_basis()
        return candidate

    def _check_cap_basis(self):
        if self.caps and self.cap_scope == 'portfolio' and not math.isfinite(self.portfolio_final):
            raise RebalanceError('Whole-portfolio caps need complete portfolio valuations.')

    def _expected_debit(self, owners):
        if self.funding is None or self.owner.get(self.funding) not in owners:
            return 0.
        return min(self.posted, self.empty.cents / 100)

    def _margin(self, margin, target):
        return margin * target if self.relative and pd.notna(target) else margin

    def destinations(self, draft, parent, rules, *, automatic=False):
        budgets = draft.budgets()
        budget = budgets[parent]
        children = self.config.children(parent)
        if ((rules.maximum_categories is not None and rules.maximum_categories < 0)
                or min([rules.minimum, *rules.overrides.values()]) < 0
                or set(rules.overrides) - {child.id for child in children}):
            raise RebalanceError('Review the limits for these categories.')
        entries = []
        for child in children:
            required = self.required_count.get(child.id, 0)
            subtree = self.config.descendants(child.id)
            held = sum(value for node, value in draft.held_cash.items() if node in subtree)
            minimum = max(rules.floor(child.id), required*self.minimum + held)
            if automatic and not held:
                minimum = max(minimum, self.minimum)
            current = self.values[child.id] - self._expected_debit(subtree)
            maximum = 0 if child.id in draft.exclusions.get(parent, ()) else budget
            if automatic and draft.skipped_positions and self.buyable_count[child.id] and (
                    sum(self.owner[pid] in subtree for pid in draft.skipped_positions) == self.buyable_count[child.id]):
                maximum = min(maximum, budgets.get(child.id, 0))
            entries.append(Destination('category', child.id, child.name, current, child.target,
                                       self._margin(self.macro_margin, child.target), minimum,
                                       maximum, bool(required or held)))
        # A reservation bounds possible capital. Final caps use executed subtree purchases and funding.
        denominator = self.portfolio_final if self.cap_scope == 'portfolio' else self.values[parent] + budget/100
        for pid, current, target, account, cash in self._members.get(parent, ()):
            upper = budget if pid in self.eligible and pid not in draft.skipped_positions else 0
            if pid in self.caps:
                headroom = self.caps[pid]*denominator - current
                upper = min(upper, max(0, math.floor(headroom*100 + 1e-7)))
            name = self.names[pid]
            if isinstance(account, str) and account:
                name = f'{name} · {account}'
            if pid == self.funding:
                current -= self._expected_debit({parent})
            entries.append(Destination('position', pid, name, current,
                                       target, self._margin(self.member_margin, target), self.minimum, upper,
                                       pid in self.required, cash and pd.isna(target)))
        return entries

    def slots(self, draft, parent):
        direct = set(self.direct[parent].position_id) if parent in self.direct else set()
        outside = (set(draft.purchases()) | self.required) - direct
        return self.trade_limit - len(outside)

    def skip_category(self, draft, parent, child, *, redistribute):
        """Release one branch. Earlier cash remainders and sibling budgets stay protected."""
        split = draft.splits.get(parent)
        key = ('category', child)
        if split is None or not split.amounts.get(key):
            raise RebalanceError('Choose a category with a positive budget.')
        if self.required_count[child]:
            raise RebalanceError('This category contains a required purchase. Change the purchase rules to skip it.')
        excluded = draft.exclusions.get(parent, frozenset()) | {child}
        subtree = self.config.descendants(child)
        held = {node: value for node, value in draft.held_cash.items() if node not in subtree}
        inherited_cash = sum(draft.held_cash.values()) - sum(held.values())
        reserve = inherited_cash if redistribute else split.amounts[key]
        if reserve:
            held[parent] = held.get(parent, 0) + reserve
        draft = replace(draft, exclusions={**draft.exclusions, parent: excluded}, held_cash=held)
        rules = split.rules
        amounts = {k: v for k, v in split.amounts.items() if k != key}
        released = self.distribute(draft, parent, rules, manual=amounts)
        if not redistribute:
            return released
        return self._redistribute_skip(released, parent, rules, amounts, sum(split.amounts.values()) - inherited_cash)

    def skip_position(self, draft, pid):
        if pid not in draft.purchases() or pid in self.required:
            raise RebalanceError('Choose an optional proposed purchase to skip.')
        parent = self.owner[pid]
        split = draft.splits[parent]
        remaining = {k: v for k, v in split.amounts.items() if k != ('position', pid)}
        draft = replace(draft, skipped_positions=draft.skipped_positions | {pid})
        released = self.distribute(draft, parent, split.rules, manual=remaining)
        available = sum(split.amounts.values())
        try:
            if not self.config.flexible(parent):
                return self._redistribute_skip(released, parent, split.rules, remaining, available)
            # Flexible leaves follow their saved buy priority. Keep reviewed
            # purchases as lower bounds and offer only the rejected amount.
            entries = self.destinations(released, parent, split.rules)
            slots = self.slots(released, parent)
            retained = {pid: cents for (_, pid), cents in remaining.items()}
            plans = self._leaf_candidates(released, parent, available, entries, slots, retained_cents=retained)
            if not plans:
                return released
            return self.distribute(released, parent, split.rules, manual=self._buys(plans[-1]))
        except RebalanceError:
            # The removal is valid even when missing targets, priorities or limits
            # prevent the solver from verifying a replacement purchase.
            return released

    def _redistribute_skip(self, released, parent, rules, amounts, available):
        entries = self.destinations(released, parent, rules, automatic=True)
        # Already assigned money is a lower bound. Only the rejected allocation's
        # money competes for extra capacity, on the original target denominator.
        entries = [replace(e, maximum=amounts.get(e.key, 0)) if e.target == 0 or e.untargeted_cash else e
                   for e in entries]
        entries = [replace(e, minimum=amounts[e.key], required=True) if e.key in amounts else e
                   for e in entries]
        limit = rules.maximum_categories if rules.maximum_categories is not None else len(entries)
        amounts = route_level(entries, released.budgets()[parent], parent, category_limit=limit,
                              trade_slots=self.slots(released, parent), available=available)
        return self.distribute(released, parent, rules, manual=amounts)

    def distribute(self, draft, parent, rules, manual=None):
        """Return a verified replacement. Failures leave the accepted draft intact."""
        budget = draft.budgets()[parent]
        available = budget - draft.held_cash.get(parent, 0)
        entries = self.destinations(draft, parent, rules, automatic=manual is None)
        limit = len(entries) if rules.maximum_categories is None else rules.maximum_categories
        slots = self.slots(draft, parent)
        if manual is not None:
            amounts = {key: value for key, value in manual.items() if value}
        elif self.config.children(parent):
            # A changed reservation releases the reviewed trades beneath it.
            if draft.exclusions.get(parent):
                entries = [replace(e, maximum=0) if (e.target == 0 or e.untargeted_cash) and not e.required else e
                           for e in entries]
            subtree = self.config.descendants(parent)
            outside = {pid for pid in draft.purchases() if self.owner[pid] not in subtree}
            required_elsewhere = {pid for pid in self.required if self.owner[pid] != parent}
            potential = self.trade_limit - len(outside | required_elsewhere)
            amounts = route_level(entries, budget, parent, category_limit=limit, trade_slots=potential, available=available)
            retained = self._retained(draft, parent, amounts)
            if sum(kind == 'position' for kind, _ in amounts) > self.slots(retained, parent):
                amounts = route_level(entries, budget, parent, category_limit=limit, trade_slots=slots, available=available)
        elif entries:
            candidates = self._leaf_candidates(draft, parent, budget, entries, slots)
            amounts = self._buys(candidates[-1]) if candidates else {}
        else:
            amounts = {}
        by_key = {entry.key: entry for entry in entries}
        if sum(amounts.values()) > available and available < budget:
            raise RebalanceError('The split would spend cash set aside for this contribution. Undo the skip or reset the plan.')
        if set(amounts) - set(by_key) or sum(amounts.values()) > budget:
            raise RebalanceError('The split exceeds its budget or contains an unknown destination.')
        if sum(kind == 'category' for kind, _ in amounts) > limit:
            raise RebalanceError('This split exceeds the maximum number of funded categories.')
        retained = self._retained(draft, parent, amounts)
        if sum(kind == 'position' for kind, _ in amounts) > self.slots(retained, parent):
            raise RebalanceError('This split exceeds the remaining trade slots.')
        for key, entry in by_key.items():
            value = amounts.get(key, 0)
            if value and entry.kind == 'position' and entry.id in draft.skipped_positions:
                raise RebalanceError('{name} is skipped. Undo the skip or clear the split to buy it again.', name=entry.name)
            if not isinstance(value, int) or value < 0 or value > entry.maximum:
                raise RebalanceError('{name} exceeds its purchase capacity or has an invalid amount.', name=entry.name)
            if (value or entry.required) and value < max(1, entry.minimum):
                raise RebalanceError('{name} requires at least {minimum:,.2f}.', name=entry.name, minimum=entry.minimum / 100)
        category_rules = draft.category_rules.copy()
        if rules != LevelRules():
            category_rules[parent] = rules
        else:
            category_rules.pop(parent, None)
        return replace(draft, splits={**retained.splits, parent: Split(amounts, rules, manual is not None)},
                       category_rules=category_rules)

    def _retained(self, draft, parent, amounts):
        splits = draft.splits.copy()
        old = splits.pop(parent, None)
        if old is not None:
            for child in self.config.children(parent):
                key = ('category', child.id)
                if old.amounts.get(key) != amounts.get(key):
                    for descendant in self.config.descendants(child.id):
                        splits.pop(descendant, None)
        return replace(draft, splits=splits)

    @staticmethod
    def _buys(plan):
        if isinstance(plan, CashCandidate):
            return plan.purchases()
        return {('position', r.position_id): round(100*r.Trade) for r in plan.table.itertuples() if r.Trade > 0}

    def _leaf_candidates(self, draft, parent, budget, entries, slots, *, retained_cents=None):
        positions = self.direct[parent]
        flexible = self.config.flexible(parent)
        if not flexible and not self.investment_preview:
            if parent not in self._leaf_inputs:
                self._leaf_inputs[parent] = prepare_rebalance(
                    positions.assign(target_allocation=positions.within_bucket_target),
                    tolerance=self.member_margin*100, target_scope=parent)
            problem = self._leaf_inputs[parent]
        ids = [e.id for e in entries if e.id in self.eligible and e.id not in draft.skipped_positions]
        if not slots or not any(e.maximum >= self.minimum for e in entries):
            return []
        caps = {pid: self.caps[pid] for pid in ids if pid in self.caps}
        final = self.values[parent] + budget/100
        if self.cap_scope == 'portfolio' and not self.investment_preview:
            caps = {pid: min(1., cap*self.portfolio_final/final) for pid, cap in caps.items()}
        options = dict(minimum_purchase=self.minimum/100, buy_all=bool(self.required),
                       max_trades=min(slots, len(positions)), max_allocations=caps)
        if retained_cents:
            options['retained_cents'] = retained_cents
        if self.investment_preview:
            if self.funding in set(positions.position_id):
                positions = positions.copy()
                other = sum(v for pid, v in draft.purchases().items() if self.owner[pid] != parent)
                positions.loc[positions.position_id.eq(self.funding), 'current_value_reporting'] -= other/100
            plan = category_plan(positions, self.config, parent, amount=budget/100, eligible_ids=ids,
                                 position_tolerance=self.member_margin*100, relative=self.relative,
                                 investment_preview=True, purchase_ids=self.purchase_ids, funding_position=self.funding,
                                 portfolio_value=self.portfolio_final - (budget/100 if self.funding is None else 0),
                                 cap_scope=self.cap_scope, **options)
        elif flexible:
            plan = category_plan(positions, self.config, parent, amount=budget/100, eligible_ids=ids,
                                 cap_scope='bucket', **options)
        else:
            return cash_candidates(problem, budget/100, eligible_position_ids=ids, **options)
        return [plan]

    def distribute_ready(self, draft, *, reviewed=None, within=None):
        """Keep reviewed splits pinned; compare newly funded leaves under one trade limit."""
        reviewed = draft.purchases() if reviewed is None else reviewed
        issues = {}
        todo = deque(key for key in draft.budgets() if within is None or key in within)
        leaves = []
        while todo:
            parent = todo.popleft()
            if parent in draft.splits:
                continue
            if not self.config.children(parent):
                leaves.append(parent)
                continue
            try:
                draft = self.distribute(draft, parent, draft.category_rules.get(parent, LevelRules()))
                todo.extend(key for kind, key in draft.splits[parent].amounts if kind == 'category')
            except RebalanceError as error:
                issues[parent] = error.with_traceback(None)

        budgets = draft.budgets()
        buys = draft.purchases()
        occupied = set(buys) | {pid for pid in self.required if self.owner[pid] not in leaves}
        free = self.trade_limit - len(occupied)
        payer = self.owner.get(self.funding)
        dependent = payer if payer in leaves else None
        floors = {child: split.rules.floor(child) for split in draft.splits.values()
                  for kind, child in split.amounts if kind == 'category' and split.rules.floor(child)}
        owners = {child: self.config.descendants(child) for child in floors}
        pinned = {child: sum(value for pid, value in buys.items() if self.owner[pid] in subtree)
                  for child, subtree in owners.items()}
        entries = {key: self.destinations(draft, key, LevelRules()) for key in leaves}
        independent_plans = {}
        payer_plans = {}

        def options(key, slots, current, *, compare=False):
            """Spend, error and buys, with reduced-count alternatives only on request."""
            available = min(slots, self.slots(current, key))
            plans = []
            if available > 0 and entries[key]:
                try:
                    if key != dependent and key in independent_plans:
                        plans = independent_plans[key].copy()
                    elif key == dependent:
                        debit = sum(value for pid, value in current.purchases().items() if self.owner[pid] != key)
                        basis = (available, debit)
                        if basis not in payer_plans:
                            payer_plans[basis] = self._leaf_candidates(current, key, budgets[key], entries[key], available)
                        plans = payer_plans[basis].copy()
                    else:
                        plans = self._leaf_candidates(current, key, budgets[key], entries[key], available)
                        independent_plans[key] = plans.copy()
                except RebalanceError as error:
                    issues[key] = error.with_traceback(None)
            if compare and plans and (self.investment_preview or self.config.flexible(key)):
                for count in range(max(1, self.required_count[key]), plans[-1].trade_count):
                    try:
                        plans.extend(self._leaf_candidates(current, key, budgets[key], entries[key], count))
                    except RebalanceError:
                        continue
            result = [(p.trade_count, sum(amounts.values()), p.target_rms**2, {key: amounts})
                      for p in plans for amounts in [self._buys(p)]]
            if not self.required_count[key] or not result:
                result.append((0, 0, 0., {}))
            return result

        def trial(selected):
            splits = {key: Split(amounts, LevelRules()) for key, amounts in selected.items() if amounts}
            return replace(draft, splits={**draft.splits, **splits})

        def meets_floors(selected):
            for child, floor in floors.items():
                spend = sum(sum(amounts.values()) for key, amounts in selected.items() if key in owners[child])
                if spend and pinned[child] + spend < floor:
                    return False
            return True

        # The payer leaf depends on actual purchases outside it, including pins.
        independent = [key for key in leaves if key != dependent]
        def best(choices):
            return min(choices, key=lambda x: (-x[1], x[2], x[0]))
        selected = {}
        for key in independent:
            selected.update(best(options(key, free, draft))[3])
        used = sum(map(len, selected.values()))
        if dependent and used <= free:
            selected.update(best(options(dependent, free-used, trial(selected)))[3])
        payer_contends = dependent and used and free-used < sum(e.id in self.eligible for e in entries[dependent])
        if used > free or not meets_floors(selected) or payer_contends:
            deadline = monotonic() + 10.
            # Collapse independent subtrees bottom-up. Enforce each category's
            # aggregate minimum before it competes with siblings for trade slots.
            def frontier(key):
                if key == dependent:
                    return [(0, 0, 0., {})]
                if key in entries:
                    choices = options(key, free, draft, compare=True)
                else:
                    children = [child.id for child in self.config.children(key) if child.id in budgets]
                    branches = [frontier(child) for child in children]
                    if dependent:
                        open_floors = [(max(0, floor-pinned[node]), owners[node]) for node, floor in floors.items()
                                       if dependent in owners[node]]
                        choices = _funded_combinations(branches, free, open_floors)
                    else:
                        states = trade_count_choices(branches, free)
                        choices = [(count, spend, error, {k: v for group in groups for k, v in group.items()})
                                   for count, (spend, error, groups) in states.items()]
                if key in floors and dependent not in owners[key]:
                    choices = [item for item in choices if not item[1] or pinned[key]+item[1] >= floors[key]]
                return choices

            alternatives = []
            try:
                combinations = frontier(draft.root)
            except RebalanceError as error:
                # The category reservations are valid even when a joint purchase
                # comparison cannot finish. Keep them available for manual review.
                return draft, {**dict.fromkeys(leaves, str(error)), **issues}
            for count, spend, error, parts in combinations:
                if dependent and monotonic() >= deadline:
                    message = 'The funded purchase comparison reached its time limit. Distribute one branch first.'
                    return draft, {**dict.fromkeys(leaves, message), **issues}
                payer_options = options(dependent, free-count, trial(parts)) if dependent else [(0, 0, 0., {})]
                for n, value, gap, payer_part in payer_options:
                    combined = {**parts, **payer_part}
                    if meets_floors(combined):
                        alternatives.append((count+n, spend+value, error+gap, combined))
            selected = best(alternatives)[3] if alternatives else {}

        for key in leaves:
            amounts = selected.get(key)
            if amounts:
                try:
                    draft = self.distribute(draft, key, LevelRules(), manual=amounts)
                    issues.pop(key, None)
                except RebalanceError as error:
                    issues[key] = error.with_traceback(None)
            elif budgets[key]:
                issues.setdefault(key, 'No purchases under the remaining budget, minimums and trade limit.')
        if self.cap_scope == 'bucket' and self.caps:
            draft = self._fit_actual_caps(draft, reviewed, issues)
        return draft, issues

    def _fit_actual_caps(self, draft, reviewed, issues):
        """Refit automatic direct orders to actual caps after child spending is known."""
        from scipy.optimize import Bounds, LinearConstraint, milp

        buys = draft.purchases()
        capped = buys.keys() & self.caps.keys()
        if not capped:
            return draft
        after = self.after(draft)
        values = after.set_index('position_id').current_value_reporting
        owners = {self.owner[pid]: self.config.descendants(self.owner[pid]) for pid in capped}
        totals = {group: after.loc[after.bucket_id.isin(subtree), 'current_value_reporting'].sum(skipna=False)
                  for group, subtree in owners.items()}
        affected = {self.owner[pid] for pid in capped if buys[pid] > reviewed.get(pid, 0)
                    and values[pid] > self.caps[pid]*totals[self.owner[pid]] + 1e-7}
        if not affected:
            return draft
        # A funded child keeps its reservation. Within a corrected split, an
        # eligible direct sibling can absorb the cents released by a capped buy.
        targets = self.rows.set_index('position_id').within_bucket_target
        alternatives = sorted(pid for pid in self.eligible - buys.keys() - draft.skipped_positions
                              if self.owner[pid] in affected and targets[pid] > 0)
        ids = [*buys, *alternatives]
        n = len(ids)
        sizes = np.array([buys.get(pid, 0) for pid in ids], dtype=float)
        groups = np.array([self.owner[pid] for pid in ids])
        direct_budgets = {group: sizes[groups == group].sum() for group in affected}
        maximum = np.array([direct_budgets.get(self.owner[pid], size) for pid, size in zip(ids, sizes)])
        # A positive change releases money, a negative change adds to an order.
        max_cut = np.array([max(0, size - reviewed.get(pid, 0)) if self.owner[pid] in affected else 0
                            for pid, size in zip(ids, sizes)])
        capped = set(ids) & self.caps.keys()
        floors = [(self.config.descendants(child), split.rules.floor(child))
                  for split in draft.splits.values() for kind, child in split.amounts
                  if kind == 'category' and split.rules.floor(child)]
        flags = n+len(floors)
        changes_start = n+flags
        width = changes_start+n
        rows, lows, highs = [], [], []
        def constrain(row, low, high):
            rows.append(row)
            lows.append(low)
            highs.append(high)

        for group in affected:
            row = np.zeros(width)
            row[:n] = groups == group
            constrain(row, 0, np.inf)
        row = np.zeros(width)
        row[n:2*n] = 1
        constrain(row, 0, self.trade_limit)

        for i, size in enumerate(sizes):
            row = np.zeros(width)
            row[i], row[changes_start+i] = 1, -1
            constrain(row, -np.inf, 0)
            row = row.copy()
            row[i] = -1
            constrain(row, -np.inf, 0)
            row = np.zeros(width)
            row[i], row[n+i] = 1, maximum[i]
            constrain(row, size, np.inf)  # Dropped order releases its full amount.
            row = row.copy()
            row[n+i] = self.minimum
            constrain(row, -np.inf, size)  # Kept order still meets the purchase minimum.
        for i, pid in enumerate(ids):
            if pid not in capped:
                continue
            group, cap = self.owner[pid], self.caps[pid]
            subtree = owners[group]
            payer_inside = self.owner.get(self.funding) in subtree
            change = np.array([int(payer_inside) - int(self.owner[k] in subtree) for k in ids])
            row = np.zeros(width)
            # final holding - cut <= cap * (final category + net change from cuts)
            row[:n] = -cap*change
            row[i] -= 1
            excess = 100*(values[pid] - cap*totals[group])
            relax = max(0., excess) + 2*sizes.sum() + 1
            row[n+i] = relax
            constrain(row, -np.inf, relax-excess)

        for j, (subtree, floor) in enumerate(floors):
            mask = np.array([self.owner[k] in subtree for k in ids])
            reserved = sizes[mask].sum()
            row = np.zeros(width)
            row[:n] = mask
            flag = 2*n+j
            row[flag] = reserved
            constrain(row, reserved, np.inf)
            row = row.copy()
            row[flag] = floor
            constrain(row, -np.inf, reserved)

        lower = np.r_[sizes-maximum, [int(pid in self.required) for pid in ids], np.zeros(len(floors)+n)]
        bounds = Bounds(lower, np.r_[max_cut, np.ones(flags), np.maximum(sizes, maximum)])
        objective = np.r_[np.ones(n), np.zeros(flags+n)]
        def solve(cost):
            return milp(cost, integrality=np.ones(width), bounds=bounds,
                        constraints=LinearConstraint(np.array(rows), lows, highs),
                        options={'time_limit': 3., 'mip_rel_gap': 0.})
        result = solve(objective)
        if not result.success:
            for group in affected:
                issues.setdefault(group, 'Review purchase caps and category minimums')
            return draft  # pending() keeps this draft provisional.
        # Among equally funded solutions, stay as close as possible to the gap-based split.
        released = round(result.fun)
        constrain(objective, released, released)
        # A cent of avoidable displacement costs more than opening all possible new trades.
        closest = solve(np.r_[np.zeros(n), sizes == 0, np.zeros(len(floors)), np.full(n, n+1)])
        if closest.success:
            result = closest
        splits = draft.splits.copy()
        for pid, cut in zip(ids, np.rint(result.x[:n]).astype(int)):
            if not cut:
                continue
            group = self.owner[pid]
            split = splits[group]
            amounts = split.amounts.copy()
            remaining = buys.get(pid, 0) - int(cut)
            if remaining:
                amounts['position', pid] = remaining
            else:
                amounts.pop(('position', pid))
            splits[group] = replace(split, amounts=amounts)
            issues.setdefault(group, 'Final category cap')
        return replace(draft, splits=splits)

    def pending(self, draft):
        """Explain minimums that still need purchases before the draft is actionable."""
        buys = draft.purchases()
        missing = self.required - set(buys)
        reasons = [PlanMessage('{count} required purchases outstanding.', count=len(missing))] if missing else []
        spent = sum(buys.values()) / 100
        if self.posted is not None and spent > self.posted + 1e-7:
            reasons.append(PlanMessage('Funding shortfall · {amount:,.2f}', amount=spent-self.posted))
        if self.investment_preview and self.cap_scope == 'bucket' and self.caps:
            after = self.after(draft)
            balances = after.set_index('position_id').current_value_reporting
            for pid, cap in self.caps.items():
                if pid in buys:
                    owners = self.config.descendants(self.owner[pid])
                    final_value = after.loc[after.bucket_id.isin(owners), 'current_value_reporting'].sum(skipna=False)
                    if balances[pid] > final_value*cap + 1e-7:
                        reasons.append('A purchase exceeds its cap on actual final category capital.')
                        break
        for split in draft.splits.values():
            for (kind, key), amount in split.amounts.items():
                if kind != 'category' or not split.rules.floor(key):
                    continue
                owners = self.config.descendants(key)
                invested = sum(value for pid, value in buys.items() if self.owner[pid] in owners)
                if 0 < invested < split.rules.floor(key):
                    name = next(b.name for b in self.config.buckets if b.id == key)
                    reasons.append(PlanMessage('Category minimum shortfall · {name} · {amount:,.2f}',
                                               name=name, amount=(split.rules.floor(key)-invested)/100))
        return reasons

    def after(self, draft):
        after = self.portfolio.copy()
        buys = draft.purchases()
        after['current_value_reporting'] += after.position_id.map(buys).fillna(0)/100
        if self.funding is not None:
            after.loc[after.position_id.eq(self.funding), 'current_value_reporting'] -= sum(buys.values())/100
        return after
