"""Synthetic futures quantity search and constraint checks."""
from dataclasses import replace
from itertools import product

import pytest

from portfolio_app.derivatives.strategy_cash import Leg
from portfolio_app.derivatives.strategy_policy import Rule
from portfolio_app.derivatives.strategy_rules import active_limits, combinations
from test_strategy_planning import FUND, POLICY, PRODUCT, RESERVE, planner


@pytest.mark.parametrize('direction', ['long', 'short', 'gross'])
def test_projected_signed_ranges_match_exhaustive_search(direction):
    ranges = {'x': [-2, 0, 3], 'free': [0, 1], 'y': [-4, -2, 0, 2, 4], 'fixed': [-1]}
    rules = (Rule(('x', 'y'), 4, direction=direction), Rule(('y', 'fixed'), 3, direction='gross'))
    limits = tuple(active_limits(rules, 0))
    actual = list(combinations(ranges, limits, lambda: False))
    expected = [v for v in product(*ranges.values())
                if all(limit.accepts(dict(zip(ranges, v))) for limit in limits)]
    assert sorted(actual) == expected


def two_products(rules, *, mode='dynamic', upper=5, other_upper=5):
    first = replace(PRODUCT, upper=upper)
    extra = replace(PRODUCT, id='other', upper=other_upper)
    reserve = replace(RESERVE, products=(first, extra))
    pool = replace(FUND, reserve=reserve, legs=(
        replace(FUND.legs[0], spec=first), Leg(extra, 'Other', 'b', 0, 1300000)))
    policy = replace(POLICY, sizing=mode, reserves=(reserve,), rules=rules)
    return planner(policy, pool=pool)


@pytest.mark.parametrize('mode', ['dynamic', 'advisory'])
def test_rules_prune_before_combination_limit_and_funding(mode, monkeypatch):
    # 40,000 raw pairs. Only three satisfy the minimum.
    engine = two_products((Rule(('world', 'other'), 397),), mode=mode, upper=199, other_upper=199)
    visited = []

    def expired():
        visited.append(True)
        return False

    pairs = list(combinations(engine._ranges(), engine.limits, expired))
    assert pairs == [(198, 199), (199, 198), (199, 199)]
    assert len(visited) <= 5
    evaluated = []
    evaluate = engine.evaluate

    def track(quantities, **options):
        evaluated.append(tuple(quantities.values()))
        return evaluate(quantities, **options)

    monkeypatch.setattr(engine, 'evaluate', track)
    assert engine.compare(limit=3).complete
    assert evaluated[0] == (2, 0)  # Saved plan always gets its own diagnostics.
    assert sorted(set(evaluated[1:])) == pairs
    assert not engine.compare(limit=2).complete
