"""Allocate reporting-currency cents across one sibling partition."""
from dataclasses import dataclass
import math
from time import monotonic

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

from portfolio_app.portfolio.rebalancing import RebalanceError, TargetSplitError
from portfolio_app.portfolio.scoped_rebalancing import _route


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


def route_level(entries, budget, parent, *, category_limit, trade_slots):
    if not entries:
        return {}
    if len(entries) > 100:
        raise RebalanceError('Automatic distribution supports up to 100 destinations at one level. Enter amounts for this split.')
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
    if ((upper < floors) & required).any() or floors[required].sum() > budget:
        raise RebalanceError('The available budget cannot cover the required minimum amounts.')
    if (category_limit >= categories.sum() and trade_slots >= (~categories).sum()
            and ((floors <= 1) | required | (upper == 0)).all()):
        amounts = _route(values, targets, budget, np.where(required, floors, 0), upper, margin)
    else:
        amounts = _constrained_split(values, targets, margin, budget, floors, upper,
                                     required, categories, category_limit, trade_slots)
    return {entry.key: int(value) for entry, value in zip(entries, amounts) if value}


def _constrained_split(values, targets, margin, budget, floors, upper, required, categories, category_limit, trade_slots):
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
        LinearConstraint(np.r_[np.ones(n), np.zeros(3*n)], -np.inf, budget),
        LinearConstraint(np.r_[np.zeros(n), categories, np.zeros(2*n)], -np.inf, category_limit),
        LinearConstraint(np.r_[np.zeros(n), ~categories, np.zeros(2*n)], -np.inf, trade_slots),
    ]
    bounds = Bounds(np.r_[np.zeros(n), required, np.zeros(2*n)],
                    np.r_[upper, np.ones(n), np.full(2*n, np.inf)])
    deadline = monotonic() + 10.
    for group, sign in ((0, -1), (2, 1), (3, 1), (1, 1)):
        objective = np.zeros(4*n)
        objective[group*n:(group+1)*n] = sign
        result = milp(objective, bounds=bounds, constraints=constraints,
                      integrality=np.r_[np.ones(2*n), np.zeros(2*n)],
                      options={'time_limit': max(.001, deadline-monotonic()), 'mip_rel_gap': 0.})
        if not result.success:
            if result.status == 1:
                raise RebalanceError('The split calculation reached its time limit. Enter amounts or simplify the limits.')
            raise RebalanceError('No verified split under these limits. Review the minimums or enter amounts.')
        constraints.append(LinearConstraint(objective, -np.inf, result.fun + 1e-6))
    return np.rint(result.x[:n]).astype(int)
