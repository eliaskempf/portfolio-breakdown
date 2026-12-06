"""Parent-first contribution routing, followed by isolated position optimizers."""
from dataclasses import dataclass
import math

import numpy as np
import pandas as pd

from portfolio_app.portfolio.allocation import Allocation
from portfolio_app.portfolio.level_routing import route_budgets
from portfolio_app.portfolio.rebalancing import (fixed_cash, RebalanceError, TargetSplitError, prepare_rebalance,
                                       cash_candidates, _positive_cents)


@dataclass
class ScopedPlan:
    budgets: pd.DataFrame
    trades: pd.DataFrame
    after: pd.DataFrame
    unallocated_cash: float
    new_money: float
    priority_notes: tuple[str, ...] = ()


def sleeve_positions(valued: pd.DataFrame, config: Allocation, bucket: str) -> pd.DataFrame:
    if bucket not in config.leaves():
        raise RebalanceError('Choose a leaf bucket for a position-level calculation.')
    result = valued.loc[valued.bucket_id == bucket].copy()
    result['target_allocation'] = result.within_bucket_target
    return result


def trade_count_choices(frontiers, max_trades):
    """Best invested amount, error and selected plans at each attainable trade count."""
    states = {0: (0., 0., [])}
    for frontier in frontiers:
        updated = {}
        for used, (invested, error, selected) in states.items():
            for count, spend, gap, plan in frontier:
                key = used + count
                if key > max_trades:
                    continue
                candidate = (invested + spend, error + gap, selected + ([plan] if plan is not None else []))
                if key not in updated or (-candidate[0], candidate[1]) < (-updated[key][0], updated[key][1]):
                    updated[key] = candidate
        states = updated
    return states


def combine_trade_candidates(frontiers, max_trades):
    """Maximize invested money, then minimize error and trade count."""
    states = trade_count_choices(frontiers, max_trades)
    if not states:
        raise RebalanceError('No plan fits the shared trade limit and purchase intent.')
    _, (_, _, selected) = min(states.items(), key=lambda item: (-item[1][0], item[1][1], item[0]))
    return selected


def portfolio_contribution(valued: pd.DataFrame, config: Allocation, amount: float, **options) -> ScopedPlan:
    return _portfolio_plans(valued, config, amount, compare=False, **options)[0]


def portfolio_tradeoffs(valued: pd.DataFrame, config: Allocation, amount: float, *, max_trades: int, **options):
    return _portfolio_plans(valued, config, amount, compare=True, max_trades=max_trades, **options)


def _portfolio_plans(valued: pd.DataFrame, config: Allocation, amount: float, *,
                           compare: bool, eligible_ids: list[str], minimum_purchase: float = .01,
                           buy_all: bool = False, no_new_positions: bool = False,
                           max_trades: int | None = None, macro_tolerance: float = .5,
                           position_tolerance: float = .5, max_allocations: dict | None = None,
                           cap_scope: str = 'portfolio') -> list[ScopedPlan]:
    joint_caps = bool(max_allocations) and cap_scope == 'bucket'
    mixed = any(b.allocation_mode == 'flexible' or (config.children(b.id) and valued.bucket_id.eq(b.id).any())
                for b in config.buckets)
    if joint_caps or mixed:
        # These solvers can change the category budgets when the trade limit changes.
        plans = []
        for limit in (range(1, max_trades + 1) if compare else [max_trades]):
            try:
                if joint_caps:
                    from portfolio_app.portfolio.category_rebalancing import category_plan
                    candidate = category_plan(valued, config, amount=amount, eligible_ids=eligible_ids,
                        minimum_purchase=minimum_purchase, buy_all=buy_all, no_new_positions=no_new_positions,
                        max_trades=limit, category_tolerance=macro_tolerance, position_tolerance=position_tolerance,
                        max_allocations=max_allocations, cap_scope=cap_scope, investment_preview=True)
                    after = valued.copy()
                    after['current_value_reporting'] = after.position_id.map(candidate.table.set_index('position_id').After)
                    plan = ScopedPlan(pd.DataFrame(columns=['Bucket ID', 'Budget']), candidate.table, after,
                                      candidate.unallocated_cash, amount, candidate.priority_notes)
                else:
                    from portfolio_app.portfolio.mixed_contributions import mixed_contribution
                    plan = mixed_contribution(valued, config, amount, eligible_ids=eligible_ids,
                        minimum_purchase=minimum_purchase, buy_all=buy_all, no_new_positions=no_new_positions,
                        max_trades=limit, macro_tolerance=macro_tolerance, position_tolerance=position_tolerance,
                        max_allocations=max_allocations, cap_scope=cap_scope)
                plans.append(plan)
            except RebalanceError:
                if limit == max_trades:
                    raise
        return plans
    cents = _positive_cents(amount, 'contribution')
    minimum = _positive_cents(minimum_purchase, 'minimum purchase')
    if valued.current_value_reporting.isna().any():
        raise RebalanceError('Portfolio routing needs complete reporting-currency valuations. A sleeve-local calculation may still be available.')
    if (valued.bucket_id == '').any():
        raise RebalanceError('Assign positions to strategic buckets before routing a portfolio contribution.')
    if not set(eligible_ids) <= set(valued.position_id):
        raise RebalanceError('Selected positions changed; select them again.')
    if cap_scope not in {'portfolio', 'bucket'}:
        raise RebalanceError('Choose portfolio or bucket cap scope.')
    if not math.isfinite(macro_tolerance) or not 0 <= macro_tolerance <= 100:
        raise RebalanceError('Macro tolerance must be between 0 and 100 percentage points.')
    max_allocations = max_allocations or {}
    if set(max_allocations) - set(eligible_ids) or any(not math.isfinite(v) or not 0 <= v <= 1 for v in max_allocations.values()):
        raise RebalanceError('Caps must be fractions between zero and one for selected positions.')
    max_trades = len(eligible_ids) if max_trades is None else max_trades
    if not isinstance(max_trades, int) or max_trades < 1:
        raise RebalanceError('Maximum trades must be positive.')
    allowed = valued.position_id.isin(eligible_ids) & ~fixed_cash(valued)
    if no_new_positions:
        if buy_all and (allowed & valued.shares.eq(0)).any():
            raise RebalanceError('Buy every selected position conflicts with No new positions.')
        allowed &= valued.shares > 0
    if not allowed.any():
        raise RebalanceError('Select at least one eligible source position.')
    if buy_all and int(allowed.sum()) > max_trades:
        raise RebalanceError('Maximum trades is smaller than the selected position count.')
    total = float(valued.current_value_reporting.sum()) + amount
    capacities, floors = {}, {}
    for leaf in config.leaves():
        rows = valued.loc[valued.bucket_id.eq(leaf) & allowed]
        capacity = 0
        for r in rows.itertuples():
            cap = max_allocations.get(r.position_id)
            upper = cents if cap is None else min(cents, max(0, math.floor((cap * total - r.current_value_reporting) * 100 + 1e-7)))
            if buy_all and upper < minimum:
                raise RebalanceError('A selected position cap cannot accommodate its minimum purchase.')
            capacity += upper if upper >= minimum else 0
        capacities[leaf] = min(cents, capacity)
        floors[leaf] = len(rows) * minimum if buy_all else 0
    budgets = {}
    def route(parent, budget):
        children = config.children(parent)
        if not children:
            budgets[parent] = budget
            return
        targets = [b.target for b in children]
        if any(t is None for t in targets) or not math.isclose(sum(targets), 1., abs_tol=1e-9):
            raise TargetSplitError('Set a target for each category. Together they must total 100%.', parent)
        subsets = [config.leaves(b.id) for b in children]
        values = np.array([valued.loc[valued.bucket_id.isin(leaves), 'current_value_reporting'].sum() * 100 for leaves in subsets])
        lower = [sum(floors[k] for k in leaves) for leaves in subsets]
        upper = [min(cents, sum(capacities[k] for k in leaves)) for leaves in subsets]
        split = route_budgets(values, np.array(targets), budget, lower, upper, macro_tolerance / 100, minimum=minimum)
        for child, cash in zip(children, split):
            route(child.id, int(cash))
    route('', cents)
    # Keep each bucket's macro budget fixed while comparing its position plans.
    frontiers = []
    budget_rows = []
    for leaf, cash in sorted(budgets.items()):
        budget_rows.append({'Bucket ID': leaf, 'Budget': cash / 100})
        if cash == 0:
            continue
        positions = sleeve_positions(valued, config, leaf)
        ids = positions.loc[positions.position_id.isin(valued.loc[allowed, 'position_id']), 'position_id'].tolist()
        if cash < minimum and not buy_all:
            continue
        problem = prepare_rebalance(positions, tolerance=position_tolerance, target_scope=leaf)
        caps = {key: min(1., value * total / (problem.total + cash / 100))
                for key, value in max_allocations.items() if key in ids}
        plans = cash_candidates(problem, cash / 100, eligible_position_ids=ids,
                                        minimum_purchase=minimum_purchase, buy_all=buy_all,
                                        no_new_positions=no_new_positions, max_trades=min(max_trades, len(positions)),
                                        max_allocations=caps)
        if not buy_all:
            # Skipping a bucket is permitted under the global trade limit; its
            # reserved contribution remains cash and is shown as such.
            frontiers.append([(0, 0., 0., None), *[(p.trade_count, cash / 100 - p.unallocated_cash, p.target_rms**2, p) for p in plans]])
        else:
            frontiers.append([(p.trade_count, cash / 100 - p.unallocated_cash, p.target_rms**2, p) for p in plans])
    states = trade_count_choices(frontiers, max_trades)
    if not states:
        raise RebalanceError('No plan fits the shared trade limit and purchase intent.')
    # The per-leaf budgets are independent of trade count. Prefix winners retain
    # the same spend, gap and fewer-trades tie breaks as individual comparisons.
    minimum_limit = int(allowed.sum()) if buy_all else 1
    limits = range(minimum_limit, max_trades + 1) if compare else [max_trades]
    results = []
    tables = {}
    for limit in limits:
        feasible = (n for n in states if n <= limit)
        count = min(feasible, key=lambda n: (-states[n][0], states[n][1], n), default=None)
        if count is None:
            continue
        selected = states[count][2]
        for candidate in selected:
            if candidate not in tables:
                tables[candidate] = candidate.as_plan().table
        trades = (pd.concat([tables[c] for c in selected], ignore_index=True) if selected
                  else pd.DataFrame(columns=['position_id', 'Trade']))
        after = valued.copy()
        delta = trades.set_index('position_id')['Trade'] if not trades.empty else pd.Series(dtype=float)
        after['current_value_reporting'] += after.position_id.map(delta).fillna(0)
        leftover = round(amount - float(trades['Trade'].sum()), 2)
        results.append(ScopedPlan(pd.DataFrame(budget_rows), trades, after, leftover, amount))
    return results
