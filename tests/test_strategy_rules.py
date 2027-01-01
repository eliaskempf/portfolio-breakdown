"""Synthetic futures quantity search and constraint checks."""
from dataclasses import replace
from itertools import product

import pytest

from portfolio_app.derivatives.strategy_cash import Leg
from portfolio_app.derivatives.strategy_policy import Rule
from portfolio_app.derivatives.strategy_rules import combinations, quantity_limits
from test_strategy_planning import FUND, POLICY, PRODUCT, RESERVE, planner


@pytest.mark.parametrize('direction', ['long', 'short', 'gross'])
def test_projected_signed_ranges_match_exhaustive_search(direction):
    ranges = {'x': [-2, 0, 3], 'free': [0, 1], 'y': [-4, -2, 0, 2, 4], 'fixed': [-1]}
    rules = (Rule(('x', 'y'), 4, direction=direction), Rule(('y', 'fixed'), 3, direction='gross'))
    limits = tuple(quantity_limits(rules, {}, {}))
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
    limits = tuple(quantity_limits([rule], notionals, {}))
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


@pytest.mark.parametrize('cap', [0, 25, 50, 62.5, 100])
def test_maximum_share_allows_zero_and_exact_boundary(cap):
    rule = Rule(('a', 'b', 'c'), kind='max_share', maximum=cap)
    limits = tuple(quantity_limits([rule], {'a': 500, 'b': 300, 'c': 200}, {}))
    ranges = {'c': [-1, 0, 1], 'b': [-3, 0, 1, 3], 'a': [-2, 0, 1, 2, 4]}
    actual = list(combinations(ranges, limits, lambda: False))
    expected = []
    for values in product(*ranges.values()):
        c, b, a = (max(0, q) for q in values)
        valid = a * 500 * 100 <= cap * (500*a + 300*b + 200*c)
        assert all(limit.accepts(dict(zip(ranges, values))) for limit in limits) == valid
        if valid:
            expected.append(values)
    assert sorted(actual) == expected


@pytest.mark.parametrize('cap', [0, 1, 3, 4, 5, 8])
def test_turnover_counts_both_sides_including_fixed_targets_shorts_and_size_gaps(cap):
    current = {'a': 1, 'b': 0, 'c': -2}
    ranges = {'b': [0, 3, 4], 'a': [-2, 0, 2], 'c': [-1]}
    rules = [Rule((), kind='turnover', maximum=cap), Rule(('b', 'a'), 1, direction='gross')]
    limits = tuple(quantity_limits(rules, {}, current))
    actual = list(combinations(ranges, limits, lambda: False))
    expected = [(b, a, c) for b, a, c in product(*ranges.values())
                if b + abs(a-1) + abs(c+2) <= cap and b + abs(a) >= 1]
    assert sorted(actual) == sorted(expected)
    assert limits[0].accepts({'a': 0, 'b': 3, 'c': -2}) == (cap >= 4)


@pytest.mark.parametrize('mode', ['dynamic', 'advisory'])
def test_turnover_prunes_before_search_limit_and_blocks_corrections_above_cap(mode):
    rules = (Rule((), kind='turnover', maximum=1),)
    engine = two_products(rules, mode=mode, upper=10000, other_upper=10000)
    assert engine.compare(limit=4).complete
    assert not engine.compare(limit=3).complete
    assert engine._rules({'world': 1, 'other': 0})
    assert not engine._rules({'world': 1, 'other': 1})
    rules += (Rule(('world', 'other'), kind='max_share', maximum=0),
              Rule((), 100, kind='improvement'))
    blocked = two_products(rules, mode=mode).compare()
    assert blocked.complete and blocked.recommendation is None
    assert '0%' in blocked.saved.issues[0]


@pytest.mark.parametrize('mode', ['dynamic', 'advisory'])
def test_funded_leverage_improvement_equality_and_alternatives(mode):
    # Keeping holdings yields 1.60x with the contribution. The best funded
    # choice reaches 1.495x against 1.50x, improving by 9.5 percentage points.
    policy = replace(POLICY, lower=1.2, upper=1.9)
    rule = Rule((), 9.5, kind='improvement')
    engine = two_products((rule,), mode=mode, policy=policy)
    result = engine.compare()
    assert result.saved.multiple == 1.6
    assert result.recommendation.multiple == 1.495
    for plan in (result.recommendation, result.fewest_trades, result.lowest_collateral):
        if plan and plan.trades:
            assert abs(plan.multiple - policy.multiple) <= .0050000001
    # In advisory the estimated ranking alone would select a different plan.
    stricter = two_products((replace(rule, minimum=9.51),), mode=mode, policy=policy).compare()
    assert stricter.recommendation == stricter.saved
    assert not stricter.saved.issues
    draft = result.recommendation.purchases.draft
    assert draft
    reviewed = two_products((rule,), mode=mode, policy=policy)
    reviewed.trigger = result.trigger
    edited = reviewed.with_purchase_draft(result.recommendation, replace(draft, splits={}), {})
    assert any('9.5 percentage points' in issue for issue in edited.issues if isinstance(issue, str))


@pytest.mark.parametrize('mode', ['dynamic', 'advisory'])
def test_improvement_allows_repair_only_if_current_holdings_are_infeasible(mode):
    improvement = Rule((), 50, kind='improvement')
    hold = two_products((improvement,), mode=mode, upper=10000, other_upper=10000).compare(limit=1)
    assert hold.complete and hold.recommendation == hold.saved
    repair = two_products((improvement, Rule(('other',), 1)), mode=mode).compare()
    assert repair.saved.issues and not repair.recommendation.issues
    assert repair.recommendation.quantities['other'] >= 1


def test_manual_target_is_compared_to_actual_holdings_and_not_itself():
    spec = replace(PRODUCT, target=1)
    reserve = replace(RESERVE, products=(spec,))
    pool = replace(FUND, reserve=reserve, legs=(replace(FUND.legs[0], spec=spec),))
    rules = (Rule((), 1, '>=', 64000, kind='improvement'), Rule((), kind='turnover', maximum=0))
    policy = replace(POLICY, reserves=(reserve,), sizing='manual', rules=rules)
    saved = planner(policy, pool=pool).compare().saved
    assert any('percentage points' in issue for issue in saved.issues)
    assert any('contracts traded' in issue for issue in saved.issues)
    inactive = tuple(replace(rule, condition='>', threshold=64000) for rule in rules)
    assert not planner(replace(policy, rules=inactive), pool=pool).compare().saved.issues


def test_new_rules_round_trip_and_reject_mixed_bounds(tmp_path):
    from portfolio_app.derivatives.strategy_policy import load_policy, save_policy, validate
    from portfolio_app.portfolio.holdings import DataError
    maximum = Rule(('other', 'world'), kind='max_share', maximum=33.33)
    cap = Rule((), kind='turnover', maximum=0)
    improvement = Rule((), .5, kind='improvement')
    policy = two_products((maximum, cap, improvement, Rule(('world',), 1))).policy
    save_policy(tmp_path, policy, None)
    assert load_policy(tmp_path)[0] == policy
    for invalid in (replace(maximum, maximum=101), replace(maximum, minimum=5),
                    replace(cap, maximum=1.2), replace(cap, maximum=-1), replace(cap, products=('world',)),
                    replace(improvement, minimum=0), replace(improvement, maximum=12)):
        with pytest.raises(DataError):
            validate(replace(policy, rules=(invalid,)))
