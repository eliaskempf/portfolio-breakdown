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
    limits = tuple(active_limits(rules, 0, {}))
    actual = list(combinations(ranges, limits, lambda: False))
    expected = [v for v in product(*ranges.values())
                if all(limit.accepts(dict(zip(ranges, v))) for limit in limits)]
    assert sorted(actual) == expected


def two_products(rules, *, mode='dynamic', upper=5, other_upper=5, policy=POLICY):
    first = replace(PRODUCT, upper=upper)
    extra = replace(PRODUCT, id='other', upper=other_upper)
    reserve = replace(RESERVE, products=(first, extra))
    pool = replace(FUND, reserve=reserve, legs=(
        replace(FUND.legs[0], spec=first), Leg(extra, 'Other', 'b', 0, 1300000)))
    policy = replace(policy, sizing=mode, reserves=(reserve,), rules=rules)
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


@pytest.mark.parametrize('kind,minimum', [('share', 50), ('share', 62.5), ('share', 100), ('ratio', 2)])
def test_relative_limits_match_long_positions_and_exclude_shorts(kind, minimum):
    notionals = {'a': 500, 'b': 300, 'c': 200}
    ranges = {'c': [-1, 0, 1], 'b': [-3, 0, 1, 3], 'a': [-2, 0, 1, 2, 4]}
    rule = Rule(('a', 'b', 'c'), minimum, kind=kind)
    limits = tuple(active_limits([rule], 0, notionals))
    found = list(combinations(ranges, limits, lambda: False))
    expected = []
    for values in product(*ranges.values()):
        c, b, a = (max(0, q) for q in values)
        if kind == 'share':
            valid = a > 0 and a * 500 * 100 >= minimum * (500*a + 300*b + 200*c)
        else:
            valid = a >= minimum * (b + c)
        assert all(limit.accepts(dict(zip(ranges, values))) for limit in limits) == valid
        if valid:
            expected.append(values)
    assert sorted(found) == expected


@pytest.mark.parametrize('mode', ['manual', 'advisory', 'dynamic'])
def test_share_is_required_on_final_quantities_only_when_triggered(mode):
    # Saved holding is World only. Require the other product to reach half.
    rule = Rule(('other', 'world'), 50, '>=', 64000, kind='share')
    engine = two_products((rule,), mode=mode)
    comparison = engine.compare()
    assert comparison.complete and comparison.saved.issues
    assert '50%' in comparison.saved.issues[0]
    assert not engine._rules({'world': 1, 'other': 3})
    assert engine._rules({'world': 1, 'other': 4})
    assert not engine._rules({'world': 0, 'other': 0})
    assert not engine._rules({'other': 1})
    if mode != 'manual':
        assert comparison.recommendation
        for plan in (comparison.recommendation, comparison.fewest_trades, comparison.lowest_collateral):
            if plan:
                assert engine._rules(plan.quantities)
    inactive = two_products((replace(rule, condition='>'),), mode=mode)
    assert not inactive.compare().saved.issues


def test_relative_rule_storage_and_invalid_settings(tmp_path):
    from portfolio_app.derivatives.strategy_policy import load_policy, save_policy, validate
    from portfolio_app.portfolio.holdings import DataError
    share = Rule(('other', 'world'), 52.75, kind='share')
    ratio = Rule(('world', 'other'), 2, kind='ratio')
    policy = two_products((share, ratio)).policy
    save_policy(tmp_path, policy, None)
    assert load_policy(tmp_path)[0] == policy
    for invalid in (replace(share, products=('world',)), replace(share, minimum=101),
                    replace(share, minimum=0), replace(share, direction='gross'),
                    replace(ratio, minimum=1.5), replace(share, kind='other')):
        with pytest.raises(DataError):
            validate(replace(policy, rules=(invalid,)))


@pytest.mark.parametrize('mode', ['advisory', 'dynamic'])
def test_mix_rule_takes_precedence_over_a_closer_leverage_match(mode):
    policy = replace(POLICY, lower=1.2, multiple=1.25, upper=1.3)
    unrestricted = two_products((), mode=mode, policy=policy).compare().recommendation
    assert unrestricted.quantities == {'world': 0, 'other': 3}
    rule = Rule(('world', 'other'), 50, kind='share')
    constrained = two_products((rule,), mode=mode, policy=policy).compare().recommendation
    assert constrained.quantities == {'world': 1, 'other': 0}
    assert unrestricted.multiple == 1.25 and constrained.multiple == 1.26
