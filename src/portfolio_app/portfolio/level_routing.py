"""Allocate reporting-currency cents across one sibling partition."""
from dataclasses import dataclass
import math
from time import monotonic

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, linprog, milp

from portfolio_app.portfolio.capped_contributions import bounded_projection
from portfolio_app.portfolio.rebalancing import RebalanceError, TargetSplitError


@dataclass(frozen=True)
class Destination:
    kind: str
    id: str
    name: str
    current: float  # Reporting-currency value before contributing.
    target: float | None
    margin: float
    minimum: int  # If selected, in cents.
    maximum: int
    required: bool = False
    untargeted_cash: bool = False

    @property
    def key(self):
        return self.kind, self.id


def unrestricted_categories(entries, budget, category_limit):
    return (bool(entries) and category_limit >= len(entries)
            and all(e.kind == 'category' and not e.required and e.minimum <= 1
                    and e.maximum == budget and e.margin == entries[0].margin for e in entries))


def sharing_thresholds(entries, recipient):
    """Total outside contributions for sharing, hypothetical solo parity, and full parity.

    Assumes a complete unrestricted category split, fixed prices and one recipient.
    Continuous amounts precede the router's final cent rounding.
    """
    total = sum(e.current for e in entries)
    target, current = recipient.target, recipient.current
    crossovers = [((target-e.target)*total + e.current-current)/(1-target+e.target)
                  for e in entries if e.key != recipient.key and e.target > 0]
    parity = (target*total-current)/(1-target) if target < 1 else None
    full_parity = None
    if not any(e.target == 0 and e.current > 0 for e in entries):
        full_parity = max(0., max(e.current/e.target for e in entries if e.target > 0) - total)
    sharing = max(0., min(crossovers)) if crossovers else None
    return sharing, max(0., parity) if parity is not None else None, full_parity


def route_budgets(values, targets, budget, lower, upper, margin, *, available=None, minimum=1):
    """Minimize outside-band reporting-currency distance, then target distance, with cent rounding."""
    n = len(values)
    final = sum(values) + budget
    # Variables: contribution, band error, absolute target error.
    desired = targets * final - values
    band_low = np.maximum(0, targets - margin) * final - values
    band_high = np.minimum(1, targets + margin) * final - values
    rows, rhs = [], []
    for i in range(n):
        for coefficient, aux, bound in [(-1, n+i, -band_low[i]), (1, n+i, band_high[i]),
                                         (-1, 2*n+i, -desired[i]), (1, 2*n+i, desired[i])]:
            row = np.zeros(3*n)
            row[i], row[aux] = coefficient, -1
            rows.append(row)
            rhs.append(bound)
    bounds = list(zip(lower, upper)) + [(0, None)] * (2*n)
    eq = np.zeros((1, 3*n))
    eq[0, :n] = 1
    # Cash beyond all capacities stays unallocated at this parent.
    spend = min(budget if available is None else available, sum(upper))
    if spend < sum(lower):
        raise RebalanceError('Contribution cannot satisfy Buy every selected position and minimum purchases.')
    objective = np.r_[np.zeros(n), np.ones(n), np.zeros(n)]
    first = linprog(objective, A_ub=np.array(rows), b_ub=rhs, A_eq=eq, b_eq=[spend], bounds=bounds, method='highs')
    if not first.success:
        raise RebalanceError('No feasible bucket budgets under the selected restrictions.')
    rows.append(objective)
    rhs.append(float(first.fun) + 1e-7)
    second = linprog(np.r_[np.zeros(2*n), np.ones(n)], A_ub=np.array(rows), b_ub=rhs,
                     A_eq=eq, b_eq=[spend], bounds=bounds, method='highs')
    if not second.success:
        raise RebalanceError('Could not verify bucket budgets.')
    lower, upper = np.asarray(lower), np.asarray(upper)
    amounts = bounded_projection(second.x[:n], int(spend), lower, upper)
    if np.any((amounts > 0) & (amounts < minimum)):
        # Optional destinations can receive zero or a whole minimum purchase.
        # Keep the original solution whenever its rounded budgets already qualify.
        return _constrained_split(values, targets, np.broadcast_to(margin, n), budget,
                                  np.maximum(lower, minimum), upper, lower > 0,
                                  np.ones(n, dtype=bool), n, n, spend)
    return amounts


def route_level(entries, budget, parent, *, category_limit, trade_slots, available=None):
    if not entries:
        return {}
    if len(entries) > 100:
        raise RebalanceError('Automatic distribution supports up to 100 destinations at one level. Enter amounts for this split.')
    entries = sorted(entries, key=lambda e: e.key)
    targets = np.array([0. if e.untargeted_cash else e.target for e in entries], dtype=float)
    total = targets.sum()
    has_cash = any(e.untargeted_cash for e in entries)
    if (not np.isfinite(targets).all() or (targets < 0).any() or (targets > 1).any()
            or not (math.isclose(total, 1., abs_tol=1e-9) or (has_cash and total < 1))):
        raise TargetSplitError.for_group(parent, untargeted_cash=has_cash)
    values = np.array([e.current * 100 for e in entries])
    margin = np.array([e.margin for e in entries])
    categories = np.array([e.kind == 'category' for e in entries])
    floors = np.array([max(1, e.minimum) for e in entries])
    upper = np.array([e.maximum if e.maximum >= lo else 0 for e, lo in zip(entries, floors)])
    required = np.array([e.required for e in entries])
    available = budget if available is None else available
    if ((upper < floors) & required).any() or floors[required].sum() > available:
        raise RebalanceError('The available budget cannot cover the required minimum amounts.')
    if categories.any() and math.isclose(total, 1., abs_tol=1e-9) and (margin == margin[0]).all():
        # Equalize remaining shortfalls within the eligible capacities. With
        # equal bands this minimizes total excess outside the bands as well.
        desired = targets * (values.sum() + budget) - values
        lower = np.where(required, floors, 0)
        amounts = bounded_projection(desired, min(available, int(upper.sum())), lower, upper)
        funded = amounts > 0
        if (np.count_nonzero(funded & categories) <= category_limit
                and np.count_nonzero(funded & ~categories) <= trade_slots
                and ((~funded) | (amounts >= floors)).all()):
            return {e.key: int(value) for e, value in zip(entries, amounts) if value}
    if (category_limit >= categories.sum() and trade_slots >= (~categories).sum()
            and ((floors <= 1) | required | (upper == 0)).all()):
        amounts = route_budgets(values, targets, budget, np.where(required, floors, 0), upper, margin, available=available)
    else:
        amounts = _constrained_split(values, targets, margin, budget, floors, upper,
                                     required, categories, category_limit, trade_slots, available)
    return {entry.key: int(value) for entry, value in zip(entries, amounts) if value}


def _constrained_split(values, targets, margin, budget, floors, upper, required, categories, category_limit, trade_slots, available):
    # Four columns per destination: cents, chosen, distance outside band, exact gap.
    n = len(values)
    eye = np.eye(n)
    zeros = np.zeros_like(eye)
    final = values.sum() + budget
    desired = targets * final - values
    constraints = [
        LinearConstraint(np.c_[eye, -np.diag(upper), zeros, zeros], -np.inf, 0),
        LinearConstraint(np.c_[-eye, np.diag(floors), zeros, zeros], -np.inf, 0),
        LinearConstraint(np.c_[eye, zeros, -eye, zeros], -np.inf, np.minimum(1, targets + margin)*final - values),
        LinearConstraint(np.c_[-eye, zeros, -eye, zeros], -np.inf, values - np.maximum(0, targets - margin)*final),
        LinearConstraint(np.c_[eye, zeros, zeros, -eye], -np.inf, desired),
        LinearConstraint(np.c_[-eye, zeros, zeros, -eye], -np.inf, -desired),
        LinearConstraint(np.r_[np.ones(n), np.zeros(3*n)], -np.inf, available),
        LinearConstraint(np.r_[np.zeros(n), categories, np.zeros(2*n)], -np.inf, category_limit),
        LinearConstraint(np.r_[np.zeros(n), ~categories, np.zeros(2*n)], -np.inf, trade_slots),
    ]
    # A shared worst-shortfall variable resolves absolute-error ties when a
    # category count or purchase minimum prevents the unconstrained split.
    constraints = [LinearConstraint(np.c_[c.A, np.zeros(c.A.shape[0])], c.lb, c.ub) for c in constraints]
    eligible = upper > 0
    if eligible.any():
        worst = np.c_[-eye, zeros, zeros, zeros, -np.ones(n)]
        constraints.append(LinearConstraint(worst[eligible], -np.inf, -desired[eligible]))
    bounds = Bounds(np.r_[np.zeros(n), required, np.zeros(2*n+1)],
                    np.r_[upper, np.ones(n), np.full(2*n+1, np.inf)])
    deadline = monotonic() + 10.
    for group, sign in ((0, -1), (2, 1), (3, 1), (4, 1), (1, 1)):
        objective = np.zeros(4*n+1)
        objective[group*n:(group+1)*n] = sign
        result = milp(objective, bounds=bounds, constraints=constraints,
                      integrality=np.r_[np.ones(2*n), np.zeros(2*n+1)],
                      options={'time_limit': max(.001, deadline-monotonic()), 'mip_rel_gap': 0.})
        if not result.success:
            if result.status == 1:
                raise RebalanceError('The split calculation reached its time limit. Enter amounts or simplify the limits.')
            raise RebalanceError('No verified split under these limits. Review the minimums or enter amounts.')
        constraints.append(LinearConstraint(objective, -np.inf, result.fun + 1e-6))
    return np.rint(result.x[:n]).astype(int)
