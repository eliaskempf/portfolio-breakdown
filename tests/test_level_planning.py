"""Invented capital and contribution rules. All money in the draft is in cents."""
from dataclasses import replace
from itertools import product

import pandas as pd
import pytest

from portfolio_app.portfolio.allocation import Allocation, Bucket
from portfolio_app.portfolio.level_planning import LevelPlanner, LevelRules
from portfolio_app.portfolio.level_routing import Destination, route_level, sharing_thresholds
from portfolio_app.portfolio.rebalancing import RebalanceError, TargetSplitError


def example():
    config = Allocation((Bucket('a', 'Synthetic Amber', target=.6), Bucket('b', 'Synthetic Birch', target=.4)))
    rows = pd.DataFrame([dict(name=pid, id=pid, position_id=pid, bucket_id=owner, shares=1., account='Synthetic',
                              current_value_reporting=value, within_bucket_target=target)
                         for pid, owner, value, target in [('a1', 'a', 300., .5), ('a2', 'a', 300., .5),
                                                           ('b1', 'b', 250., None), ('b2', 'b', 150., None)]])
    return rows, config


def test_target_plan_membership_uses_units_and_the_account_row_target():
    from portfolio_app.portfolio.allocation import target_plan_positions

    rows, cfg = example()
    rows['shares'] = [0., 0., 0., 1.]
    rows['current_value_reporting'] = [0., 0., 0., 0.]
    rows['within_bucket_target'] = [None, .5, 0., None]
    assert target_plan_positions(rows, cfg).position_id.tolist() == ['a2', 'b1', 'b2']
    flexible = Allocation((replace(cfg.buckets[0], allocation_mode='flexible'), cfg.buckets[1]))
    assert target_plan_positions(rows, flexible).equals(rows)
    for column, value in [('shares', .000001), ('current_value_reporting', 10.), ('fixed_cash', True)]:
        changed = rows.copy()
        changed.loc[0, column] = value
        assert target_plan_positions(changed, cfg).equals(changed)


def test_category_with_only_exited_members_keeps_its_budget_open():
    from portfolio_app.portfolio.allocation import target_plan_positions

    rows, cfg = example()
    rows.loc[rows.bucket_id.eq('b'), ['shares', 'current_value_reporting']] = 0.
    inputs = target_plan_positions(rows, cfg)
    planner = LevelPlanner(inputs, cfg, '', 1000., eligible_ids=inputs.position_id)
    draft, issues = planner.distribute_ready(planner.empty)
    assert set(issues) == {'b'}
    assert ('b', None, draft.budgets()['b']) in draft.breakdown()
    assert sum(value for _, _, value in draft.breakdown()) == 100000


def test_dynamic_plan_breaks_down_complete_branches_and_preserves_partial_budgets():
    rows, _ = example()
    rows['current_value_reporting'] = [120., 80., 60., 40.]
    rows['within_bucket_target'] = [.6, .4, None, None]
    cfg = Allocation((Bucket('open', 'Synthetic open', target=.5), Bucket('b', 'Synthetic B', parent='open', target=1.),
                      Bucket('a', 'Synthetic A', target=.5)))
    planner = LevelPlanner(rows, cfg, '', 900., eligible_ids=rows.position_id)
    draft, issues = planner.distribute_ready(planner.empty)
    assert set(issues) == {'b'}
    assert set(draft.breakdown()) == {('b', None, 50000), ('a','a1',24000), ('a','a2',16000)}
    assert sum(value for _, _, value in draft.breakdown()) == 90000


def test_largest_shortfall_shares_before_solo_parity_and_rounds_by_identity():
    def split(cents, reverse=False):
        entries = [Destination('category', k, k, v, t, .005, 0, cents) for k,v,t in
                   [('a', 0., .3), ('b', 100., .3), ('c', 900., .4)]]
        assert sharing_thresholds(entries, entries[0]) == pytest.approx((100., 300/.7, 1250.))
        return route_level(entries[::-1] if reverse else entries, cents, '', category_limit=3, trade_slots=1)
    assert split(9999) == {('category','a'): 9999}
    assert split(10000) == {('category','a'): 10000}
    assert split(10002) == {('category','a'): 10001, ('category','b'): 1}
    assert split(30001) == split(30001, reverse=True) == {('category','a'): 20001, ('category','b'): 10000}


def test_partial_split_preserves_other_branch_and_conserves_capital():
    rows, config = example()
    planner = LevelPlanner(rows, config, '', 1000., eligible_ids=rows.position_id)
    rules = LevelRules()
    draft = planner.distribute(planner.empty, '', rules)
    assert draft.budgets() == {'': 100000, 'a': 60000, 'b': 40000}
    assert not draft.purchases()
    draft = planner.distribute(draft, 'a', rules)
    with pytest.raises(TargetSplitError):
        planner.distribute(draft, 'b', rules)
    draft = planner.distribute(draft, 'b', rules, manual={('position', 'b1'): 15000})
    assert draft.purchases() == {'a1': 30000, 'a2': 30000, 'b1': 15000}
    assert planner.after(draft).current_value_reporting.sum() + 250 == 2000.
    with pytest.raises(RebalanceError):
        planner.distribute(draft, 'b', rules, manual={('position', 'b1'): 45000})
    assert planner.distribute(draft, '', rules).purchases() == draft.purchases()
    updated = planner.distribute(draft, '', rules, manual={('category', 'b'): 40000})
    assert updated.purchases() == {'b1': 15000}
    larger = LevelPlanner(rows, config, '', 1200., eligible_ids=rows.position_id)
    assert larger.distribute(larger.empty, '', rules).budgets()['b'] == 48000


def test_automatic_category_budgets_can_fund_at_least_one_purchase():
    rows, _ = example()
    rows = rows.iloc[[0, 2]].copy()
    rows['current_value_reporting'] = 0.
    rows['within_bucket_target'] = 1.
    cfg = Allocation((Bucket('a', 'Synthetic A', target=.8), Bucket('b', 'Synthetic B', target=.2)))
    planner = LevelPlanner(rows, cfg, '', 300., eligible_ids=rows.position_id, minimum_purchase=75.)
    draft, issues = planner.distribute_ready(planner.empty)
    assert not issues
    assert sum(draft.purchases().values()) == 30000
    assert min(draft.purchases().values()) >= 7500
    assert draft.budgets() == {'': 30000, 'a': 22500, 'b': 7500}
    from portfolio_app.portfolio.scoped_rebalancing import portfolio_contribution
    mixed_config = Allocation((replace(cfg.buckets[0], target=1.), replace(cfg.buckets[1], parent='a')))
    mixed = rows.copy()
    mixed.loc[mixed.bucket_id == 'a', 'within_bucket_target'] = .8
    for frame, comparison in ((rows, cfg), (mixed, mixed_config)):
        plan = portfolio_contribution(frame, comparison, 300., eligible_ids=list(rows.position_id), minimum_purchase=75.)
        assert plan.unallocated_cash == 0
        assert sorted(plan.trades.loc[plan.trades.Trade > 0, 'Trade']) == [75., 225.]
    manual = planner.distribute(planner.empty, '', LevelRules(), manual={('category', 'b'): 6000})
    assert manual.budgets() == {'': 30000, 'b': 6000}
    small = LevelPlanner(rows, cfg, '', 70., eligible_ids=rows.position_id, minimum_purchase=75.)
    draft, _ = small.distribute_ready(small.empty)
    assert draft.budgets() == {'': 7000}
    assert not draft.purchases()


def test_planning_diagnostic_preserves_category_name_and_formats_typed_minimum(monkeypatch):
    from portfolio_app.interface.shared import language
    from portfolio_app.interface.shared.planning_ui import plan_message
    from portfolio_app.localization import PresentationPreferences

    rows, cfg = example()
    name = 'Unassigned · {minimum:,.2f} / Portfolio'
    cfg = replace(cfg, buckets=(replace(cfg.buckets[0], name=name), cfg.buckets[1]))
    planner = LevelPlanner(rows, cfg, '', 2000., eligible_ids=rows.position_id)
    with pytest.raises(RebalanceError) as raised:
        planner.distribute(planner.empty, '', LevelRules(overrides={'a': 123456}),
                           manual={('category', 'a'): 10000})
    expected = f'{name} requires at least 1,234.56.'
    assert str(raised.value) == expected
    assert plan_message(raised.value) == expected
    monkeypatch.setattr(language, 'preferences', lambda: PresentationPreferences('de', 'de-DE'))
    translated = plan_message(raised.value)
    assert name in translated
    assert '1.234,56' in translated
    assert str(raised.value) == expected


def test_category_minimums_and_global_trade_limit():
    rows, config = example()
    planner = LevelPlanner(rows, config, '', 1000., eligible_ids=rows.position_id, max_trades=1)
    rules = LevelRules(1, 20000, {'a': 200000})
    draft = planner.distribute(planner.empty, '', rules)
    assert draft.budgets() == {'': 100000, 'b': 100000}
    draft = planner.distribute(draft, 'b', LevelRules(), manual={('position', 'b1'): 19999})
    assert planner.pending(draft)
    draft = planner.distribute(draft, 'b', LevelRules(), manual={('position', 'b1'): 20000})
    assert not planner.pending(draft)
    with pytest.raises(RebalanceError, match='trade slots'):
        planner.distribute(draft, 'b', LevelRules(), manual={('position', 'b1'): 20000, ('position', 'b2'): 20000})
    blocked = planner.distribute(planner.empty, '', LevelRules(minimum=100001))
    assert blocked.purchases() == {} and blocked.budgets() == {'': 100000}


def test_mixed_siblings_use_distinct_ids_and_one_shared_trade_limit():
    rows, config = example()
    cfg = Allocation((replace(config.buckets[0], target=1.),
                      replace(config.buckets[1], parent='a', target=.5)))
    rows = rows.iloc[[0, 2]].copy()
    rows['within_bucket_target'] = [.5, 1.]
    rows['current_value_reporting'] = 100.
    # Position and category may have the same ID.
    rows.loc[rows.bucket_id.eq('a'), 'position_id'] = 'b'
    planner = LevelPlanner(rows, cfg, 'a', 100., eligible_ids=rows.position_id, max_trades=1)
    draft = planner.distribute(planner.empty, 'a', LevelRules(1))
    assert draft.splits['a'].amounts == {('category','b'): 5000, ('position','b'): 5000}
    assert planner.distribute(draft, 'b', LevelRules()).purchases() == {'b': 5000}


def test_distribute_ready_shares_slots_and_keeps_reviewed_buys():
    rows, config = example()
    rows.loc[rows.bucket_id.eq('b'), 'within_bucket_target'] = [.5, .5]
    planner = LevelPlanner(rows, config, '', 1000., eligible_ids=rows.position_id, max_trades=1)
    root = planner.distribute(planner.empty, '', LevelRules())
    combined, issues = planner.distribute_ready(root)
    assert sum(combined.purchases().values()) == 60000 and len(combined.purchases()) == 1
    assert 'b' in issues
    pinned = planner.distribute(root, 'b', LevelRules(), manual={('position','b1'): 40000})
    unchanged, issues = planner.distribute_ready(pinned)
    assert unchanged.purchases() == {'b1': 40000} and 'a' in issues


def test_local_cap_uses_actual_capital_with_unused_money():
    rows, config = example()
    rows = rows.iloc[:2].copy()
    rows['current_value_reporting'] = [0.,100.]
    opts = dict(eligible_ids=['a1'], minimum_purchase=.01, max_allocations={'a1': .25}, cap_scope='bucket')
    for invest in (False, True):
        planner = LevelPlanner(rows, config, 'a', 100., investment_preview=invest, **opts)
        draft = planner.distribute(planner.empty, 'a', LevelRules())
        assert draft.purchases() == {'a1': 3333}
        assert not planner.pending(draft)


@pytest.mark.parametrize(('basis', 'expected'), [('bucket', 3333), ('portfolio', 10000)])
def test_flexible_leaf_uses_the_selected_cap_basis(basis, expected):
    rows, cfg = example()
    rows.loc[:1, 'current_value_reporting'] = [0.,100.]
    cfg = Allocation((replace(cfg.buckets[0], allocation_mode='flexible', buy_priority=('a1','a2')), cfg.buckets[1]))
    planner = LevelPlanner(rows, cfg, 'a', 100., eligible_ids=['a1'], minimum_purchase=.01,
                           max_allocations={'a1': .25}, cap_scope=basis)
    draft = planner.distribute(planner.empty, 'a', LevelRules())
    assert draft.purchases() == {'a1': expected}


@pytest.mark.parametrize(('funding','cents'), [(None, 3333), ('a2', 2500)])
def test_mixed_parent_caps_direct_buy_on_executed_subtree(funding, cents):
    rows, cfg = example()
    cfg = Allocation((replace(cfg.buckets[0], target=1.),
                      replace(cfg.buckets[1], parent='a', target=0.)))
    rows['current_value_reporting'] = [0.,100.,0.,0.]
    rows['within_bucket_target'] = [1.,float('nan'),.5,.5]
    rows['fixed_cash'] = [False,True,False,False]
    planner = LevelPlanner(rows, cfg, 'a', 100., eligible_ids=['a1'], minimum_purchase=.01,
                           max_allocations={'a1':.25}, cap_scope='bucket', funding=funding)
    draft, _ = planner.distribute_ready(planner.empty)
    assert draft.purchases() == {'a1':cents}
    assert not planner.pending(draft)
    assert sum(value for _, _, value in draft.breakdown()) == 10000
    recalculated = planner.distribute(draft, 'a', LevelRules())
    updated, _ = planner.distribute_ready(recalculated, reviewed={})
    assert updated.purchases() == draft.purchases()
    assert not planner.pending(updated)


def test_mixed_parent_reallocates_cap_excess_to_eligible_direct_peer():
    rows, cfg = example()
    cfg = Allocation((replace(cfg.buckets[0], target=1.),
                      replace(cfg.buckets[1], parent='a', target=0.)))
    rows['bucket_id'] = ['a','a','a','b']
    rows['current_value_reporting'] = [0.,100.,0.,0.]
    rows['within_bucket_target'] = [.5,float('nan'),.5,1.]
    rows['fixed_cash'] = [False,True,False,False]
    planner = LevelPlanner(rows, cfg, 'a', 100., eligible_ids=['a1','b1'], minimum_purchase=.01,
                           max_allocations={'a1':.25}, cap_scope='bucket', funding='a2')
    draft, _ = planner.distribute_ready(planner.empty)
    assert draft.purchases() == {'a1':2500, 'b1':7500}
    assert not planner.pending(draft)


def test_route_limits_match_independent_cent_enumeration():
    entries = [Destination('category', str(i), str(i), v, target, 0., minimum, 12)
               for i, (v, target, minimum) in enumerate(((.05, .5, 5), (0., .3, 3), (.03, .2, 4)))]
    for budget in (2, 5, 9, 12):
        result = route_level(entries, budget, '', category_limit=2, trade_slots=0)
        def score(amounts):
            total = 8 + budget
            return -sum(amounts), round(sum(abs(100*e.current + x - total*e.target) for e, x in zip(entries, amounts)), 6)
        feasible = [x for x in product(range(budget+1), repeat=3) if sum(x) <= budget
                    and sum(bool(v) for v in x) <= 2 and all(v == 0 or v >= e.minimum for v, e in zip(x, entries))]
        assert score([result.get(e.key, 0) for e in entries]) == min(map(score, feasible))


def test_scoped_cap_uses_whole_portfolio_and_buy_all_is_global():
    rows, config = example()
    planner = LevelPlanner(rows.iloc[:2], config, 'a', 100., portfolio=rows, eligible_ids=['a1'],
                           max_allocations={'a1': .3})
    draft = planner.distribute(planner.empty, 'a', LevelRules())
    assert draft.purchases() == {'a1': 3000}
    with pytest.raises(RebalanceError, match='required purchase'):
        LevelPlanner(rows, config, '', 50., eligible_ids=rows.position_id, buy_all=True)


@pytest.mark.parametrize('inside', [True, False])
def test_investment_caps_use_actual_funded_capital(inside):
    rows, config = example()
    rows['fixed_cash'] = False
    rows.loc[2, ['position_id','bucket_id','fixed_cash','current_value_reporting']] = [
        'payer', 'a' if inside else 'b', True, 400.]
    planner = LevelPlanner(rows, config, 'a', 500., eligible_ids=['a1','a2'],
                           purchase_ids=['a1','a2'], investment_preview=True, funding='payer', cap_scope='bucket')
    draft = planner.distribute(planner.empty, 'a', LevelRules(), manual={('position','a1'): 30000})
    assert not planner.pending(draft)
    after = planner.after(draft)
    assert after.loc[after.position_id.eq('payer'), 'current_value_reporting'].item() == 100.
    assert after.current_value_reporting.sum() == rows.current_value_reporting.sum()
    draft = planner.distribute(planner.empty, 'a', LevelRules(), manual={('position','a1'): 45000})
    assert 'Funding shortfall · 50.00' in planner.pending(draft)


@pytest.mark.parametrize('automatic', [True, False])
def test_parent_replacement_releases_only_invalidated_trades(automatic):
    rows, _ = example()
    rows = rows.iloc[[0, 2]].copy()
    rows['within_bucket_target'] = [1., 1.]
    cfg = Allocation((Bucket('a', 'Synthetic parent', target=1.),
                      Bucket('b', 'Synthetic child', parent='a', target=0.)))
    planner = LevelPlanner(rows, cfg, 'a', 100., eligible_ids=rows.position_id, max_trades=1)
    rules = LevelRules()
    before = planner.distribute(planner.empty, 'a', rules, manual={('category', 'b'): 10000})
    before = planner.distribute(before, 'b', rules)
    assert before.purchases() == {'b1': 10000}
    after = planner.distribute(before, 'a', rules, manual=None if automatic else {('position', 'a1'): 10000})
    assert after.purchases() == {'a1': 10000}
    assert before.purchases() == {'b1': 10000}


def test_batch_uses_actual_sibling_purchases_for_payer_leaf_targets():
    rows, cfg = example()
    rows['within_bucket_target'] = [.6, .4, 1., None]
    rows['current_value_reporting'] = [600., 400., 500., 1000.]
    rows.loc[3, 'bucket_id'] = 'a'
    rows['fixed_cash'] = [False, False, False, True]
    planner = LevelPlanner(rows, cfg, '', 1000., eligible_ids=['a1','a2','b1'], investment_preview=True,
                           funding='b2', max_trades=3)
    root = planner.distribute(planner.empty, '', LevelRules(),
                              manual={('category','a'): 50000, ('category','b'): 50000})
    final, issues = planner.distribute_ready(root)
    assert not issues and not planner.pending(final)
    assert final.purchases() == {'a1': 30000, 'a2': 20000, 'b1': 50000}
    assert planner.after(final).current_value_reporting.tolist() == [900.,600.,1000.,0.]


def test_batch_prefers_an_executable_category_over_a_larger_subminimum_purchase():
    rows, cfg = example()
    rows = rows.iloc[[0,2]].copy()
    rows['current_value_reporting'] = 0.
    rows['within_bucket_target'] = 1.
    planner = LevelPlanner(rows, cfg, '', 230., eligible_ids=rows.position_id, max_trades=1,
                           max_allocations={'a1': 100/230, 'b1': 90/230})
    draft = planner.distribute(planner.empty, '', LevelRules(overrides={'a': 12000}),
                               manual={('category', 'a'): 12000, ('category', 'b'): 11000})
    final, issues = planner.distribute_ready(draft)
    assert final.purchases() == {'b1': 9000} and not planner.pending(final)
    assert set(issues) == {'a'}


def test_managed_future_counts_in_its_parent_category_and_leaves_member_split():
    from portfolio_app.portfolio.category_rebalancing import category_plan

    rows, cfg = example()
    cfg = Allocation((Bucket('parent', 'Synthetic parent', target=1.),
                      *(replace(b, parent='parent', target=.5) for b in cfg.buckets)))
    rows = rows.iloc[:3].copy()
    rows['current_value_reporting'] = [100.,800.,900.]
    rows['within_bucket_target'] = [1., None, 1.]
    options = dict(eligible_ids=['a1','b1'], purchase_ids=['a1','b1'], investment_preview=True)
    planner = LevelPlanner(rows, cfg, 'parent', 200., **options)
    draft = planner.distribute(planner.empty, 'parent', LevelRules())
    assert draft.budgets() == {'parent': 20000, 'a': 10000, 'b': 10000}
    batch, issues = planner.distribute_ready(draft)
    assert not issues and batch.purchases() == {'a1': 10000, 'b1': 10000}
    joint = category_plan(rows, cfg, 'parent', amount=200., **options)
    assert joint.table.Trade.tolist() == [100., 0., 100.]
    assert joint.table['After %'].iloc[[0,2]].tolist() == [100.,100.]
    assert joint.target_rms == pytest.approx(0.)


def test_payer_sibling_can_complete_a_nested_category_minimum():
    rows, _ = example()
    rows['bucket_id'] = ['a', 'p', 'p', 'h']
    rows['current_value_reporting'] = [1., 1., 250., 1.]
    rows['fixed_cash'] = [False, False, True, False]
    rows['within_bucket_target'] = [1., 1., None, 1.]
    cfg = Allocation((Bucket('g', 'Synthetic group', target=.6), Bucket('h', 'Synthetic H', target=.4),
                      Bucket('p', 'Synthetic payer', parent='g', target=.5),
                      Bucket('a', 'Synthetic A', parent='g', target=.5)))
    planner = LevelPlanner(rows, cfg, '', 250., eligible_ids=['a1','a2','b2'], investment_preview=True,
                           funding='b1', max_trades=2)
    draft = planner.distribute(planner.empty, '', LevelRules(overrides={'g': 12000}),
                               manual={('category','g'): 15000, ('category','h'): 10000})
    draft = planner.distribute(draft, 'g', LevelRules(), manual={('category','a'): 7000, ('category','p'): 8000})
    final, issues = planner.distribute_ready(draft)
    assert final.purchases() == {'a1': 7000, 'a2': 8000}
    assert set(issues) == {'h'} and not planner.pending(final)


def test_bounded_batch_keeps_reservations_available_for_manual_completion(monkeypatch):
    from portfolio_app.portfolio import level_planning

    def stop_comparison(*args):
        raise RebalanceError('Distribute one branch first.')

    monkeypatch.setattr(level_planning, '_funded_combinations', stop_comparison)
    rows, cfg = example()
    rows['within_bucket_target'] = [.6, .4, 1., None]
    rows.loc[3, 'bucket_id'] = 'a'
    rows['fixed_cash'] = [False, False, False, True]
    rows.loc[3, 'current_value_reporting'] = 1000.
    planner = LevelPlanner(rows, cfg, '', 1000., eligible_ids=['a1','a2','b1'],
                           investment_preview=True, funding='b2', max_trades=1)
    draft, issues = planner.distribute_ready(planner.empty)
    assert set(draft.budgets()) == {'', 'a', 'b'} and not draft.purchases()
    assert set(issues) == {'a','b'}
    draft = planner.distribute(draft, 'b', LevelRules(), manual={('position','b1'): 5000})
    assert draft.purchases() == {'b1': 5000}


def test_sharing_requires_complete_targets_and_excludes_zero_target_siblings():
    rows = [Destination('category', str(i), str(i), v, t, .005, 0, 1000)
            for i, (v, t) in enumerate(((0., .4), (0., .6), (50., 0.)))]
    assert sharing_thresholds(rows, rows[1])[2] is None
    assert ('category', '2') not in route_level(rows, 1000, '', category_limit=3, trade_slots=3)
    with pytest.raises(TargetSplitError):
        route_level([replace(r, target=.3333) for r in rows], 1000, '', category_limit=3, trade_slots=3)


def test_category_skips_protect_existing_cash_holdings_and_sibling_budgets():
    rows, _ = example()
    rows['bucket_id'] = ['a', 'b', 'c', 'd']
    rows['current_value_reporting'] = [500., 300., 200., 0.]
    rows['within_bucket_target'] = 1.
    cfg = Allocation(tuple(Bucket(k, k, target=t) for k, t in zip('abcd', (.5, .3, .2, 0.))))
    planner = LevelPlanner(rows, cfg, '', 1000., eligible_ids=rows.position_id)
    original, issues = planner.distribute_ready(planner.empty)
    assert not issues and sum(original.purchases().values()) == 100000
    kept = planner.skip_category(original, '', 'b', redistribute=False)
    assert kept.purchases() == {'a1': 50000, 'b1': 20000}
    assert ('', None, 30000) in kept.breakdown()
    other, issues = planner.distribute_ready(planner.skip_category(kept, '', 'c', redistribute=True))
    assert not issues and other.purchases() == {'a1': 70000}
    assert ('', None, 30000) in other.breakdown()
    all_skipped = planner.skip_category(other, '', 'a', redistribute=True)
    assert all_skipped.budgets() == {'': 100000} and not all_skipped.purchases()
    moved, issues = planner.distribute_ready(planner.skip_category(original, '', 'b', redistribute=True))
    assert not issues and moved.purchases() == {'a1': 65000, 'b1': 35000}
    with pytest.raises(RebalanceError, match='capacity'):
        planner.distribute(moved, '', LevelRules(), manual={('category','b'): 1})
    assert original.exclusions == {} and original.purchases()['a2'] == 30000
    assert planner.after(moved).current_value_reporting.tolist() == [1150., 300., 550., 0.]


def test_required_purchase_prevents_skipping_its_category():
    rows, cfg = example()
    planner = LevelPlanner(rows, cfg, '', 1000., eligible_ids=rows.position_id, buy_all=True)
    draft = planner.distribute(planner.empty, '', LevelRules())
    with pytest.raises(RebalanceError, match='required purchase'):
        planner.skip_category(draft, '', 'a', redistribute=True)
    assert not draft.exclusions


def test_position_skip_preserves_sibling_budget_and_stays_excluded_after_reallocating():
    rows, cfg = example()
    rows['within_bucket_target'] = .5
    planner = LevelPlanner(rows, cfg, '', 1000., eligible_ids=rows.position_id, minimum_purchase=100.)
    original, issues = planner.distribute_ready(planner.empty)
    assert not issues and len(original.purchases()) == 4
    skipped = planner.skip_position(original, 'a1')
    assert skipped.budgets() == original.budgets()
    assert skipped.purchases() == {**{pid: cents for pid, cents in original.purchases().items() if pid.startswith('b')},
                                   'a2': original.budgets()['a']}
    empty = planner.skip_position(skipped, 'a2')
    assert ('a', None, original.budgets()['a']) in empty.breakdown()
    updated = planner.distribute(empty, '', LevelRules(), manual={('category', 'a'): 80000, ('category', 'b'): 20000})
    new, _ = planner.distribute_ready(updated)
    assert new.skipped_positions == {'a1', 'a2'} and new.purchases().keys().isdisjoint(new.skipped_positions)
    with pytest.raises(RebalanceError, match='is skipped'):
        planner.distribute(new, 'a', LevelRules(), manual={('position', 'a1'): 10000})


def test_position_skip_does_not_spend_a_freed_trade_slot_outside_the_edited_category():
    rows, cfg = example()
    rows['within_bucket_target'] = .5
    planner = LevelPlanner(rows, cfg, '', 1000., eligible_ids=['a1', 'b1'], max_trades=1)
    original, _ = planner.distribute_ready(planner.empty)
    pid, = original.purchases()
    group = planner.owner[pid]
    new = planner.skip_position(original, pid)
    new, _ = planner.distribute_ready(new, reviewed=original.purchases(), within=cfg.descendants(group))
    assert new.budgets() == original.budgets() and not new.purchases()


@pytest.mark.parametrize('flexible', [False, True])
def test_skip_on_manual_incomplete_split_preserves_unassigned_cash_and_other_purchase(flexible):
    rows, cfg = example()
    if flexible:
        cfg = replace(cfg, buckets=(cfg.buckets[0], replace(cfg.buckets[1], allocation_mode='flexible')))
        rows.loc[len(rows)] = {**rows.iloc[-1].to_dict(), 'id': 'b3', 'position_id': 'b3'}
    planner = LevelPlanner(rows, cfg, 'b', 500., eligible_ids=rows.position_id)
    draft = planner.distribute(planner.empty, 'b', LevelRules(), manual={('position', 'b1'): 20000, ('position', 'b2'): 10000})
    skipped = planner.skip_position(draft, 'b2')
    assert skipped.purchases() == {'b1': 20000} and ('b', None, 30000) in skipped.breakdown()


@pytest.mark.parametrize('mode,targets,expected', [
    ('targets', [1., 0., 0.], {'a2': 5000}),
    ('targets', [.3, .65, .05], {'a2': 5600, 'a3': 4400}),
    # This retained purchase can absorb the rest without opening a second trade.
    ('flexible', [None]*3, {'a2': 10000})])
def test_position_skip_preserves_manual_siblings_zero_targets_and_priority(mode, targets, expected):
    rows, _ = example()
    rows = rows.iloc[:3].copy()
    rows['bucket_id'] = 'a'
    rows['position_id'] = ['a1', 'a2', 'a3']
    rows['current_value_reporting'] = [100., 500., 0.]
    rows['within_bucket_target'] = targets
    config = Allocation((Bucket('a', 'Synthetic', target=1., allocation_mode=mode,
                                buy_priority=('a3', 'a2', 'a1') if mode == 'flexible' else ()),))
    planner = LevelPlanner(rows, config, 'a', 200., eligible_ids=rows.position_id)
    draft = planner.distribute(planner.empty, 'a', LevelRules(), manual={('position', 'a1'): 5000, ('position', 'a2'): 5000})
    assert planner.skip_position(draft, 'a1').purchases() == expected


def test_flexible_skip_uses_remaining_capacity_in_retained_trade_slots():
    rows, _ = example()
    rows['bucket_id'] = 'a'
    rows['current_value_reporting'] = 100.
    rows['within_bucket_target'] = None
    config = Allocation((Bucket('a', 'Synthetic', target=1., allocation_mode='flexible',
                                buy_priority=('b1', 'b2', 'a2', 'a1')),))
    planner = LevelPlanner(rows, config, 'a', 175., eligible_ids=rows.position_id, max_trades=2,
                           max_allocations={'b1': 150/575, 'b2': 225/575, 'a2': 225/575})
    draft = planner.distribute(planner.empty, 'a', LevelRules(), manual={('position', 'a1'): 7500, ('position', 'a2'): 10000})
    assert planner.skip_position(draft, 'a1').purchases() == {'a2': 12500, 'b1': 5000}


@pytest.mark.parametrize('positive_sibling', [True, False])
def test_nested_skip_survives_an_increase_to_the_parent_budget(positive_sibling):
    rows, _ = example()
    rows = rows.iloc[:3].copy()
    rows['bucket_id'] = ['a', 'b', 'h']
    rows['within_bucket_target'] = 1.
    rows['current_value_reporting'] = 0.
    cfg = Allocation((Bucket('p', 'P', target=.5), Bucket('h', 'H', target=.5),
                      Bucket('a', 'A', parent='p', target=.5 if positive_sibling else 1.),
                      Bucket('b', 'B', parent='p', target=.5 if positive_sibling else 0.)))
    planner = LevelPlanner(rows, cfg, '', 200., eligible_ids=rows.position_id)
    original, _ = planner.distribute_ready(planner.empty)
    kept = planner.skip_category(original, 'p', 'a', redistribute=not positive_sibling)
    more, _ = planner.distribute_ready(planner.skip_category(kept, '', 'h', redistribute=True))
    expected = {'a2': 15000} if positive_sibling else {}
    assert more.purchases() == expected
    assert ('p', None, 20000-sum(expected.values())) in more.breakdown()
    # Rejecting the parent also preserves cash deliberately held below it.
    removed, _ = planner.distribute_ready(planner.skip_category(kept, '', 'p', redistribute=True))
    assert removed.purchases() == {'b1': 15000 if positive_sibling else 20000}
    limited = planner.distribute(original, 'p', LevelRules(maximum_categories=1))
    reallocated, _ = planner.distribute_ready(planner.skip_category(limited, '', 'h', redistribute=True))
    assert reallocated.splits['p'].rules.maximum_categories == 1
    assert len(reallocated.splits['p'].amounts) == 1


def test_one_category_limit_prefers_the_larger_remaining_gap():
    entries = [Destination('category', name, name, value, target, 0., 0, upper) for name, value, target, upper
               in [('a', 0., .35, 6000), ('b', 20., .35, 6000), ('c', 180., .2, 6000), ('d', 0., .1, 0)]]
    for order in (entries, entries[::-1]):
        assert route_level(order, 6000, '', category_limit=1, trade_slots=1) == {('category','a'): 6000}


def test_level_candidate_comparison_keeps_cent_amounts_without_display_tables(monkeypatch):
    from portfolio_app.portfolio import rebalancing

    rows, config = example()
    rows['within_bucket_target'] = .5
    rows['current_value_reporting'] = 100.
    def unexpected_result(*args, **kwargs):
        pytest.fail('A by-level candidate built a display table')
    monkeypatch.setattr(rebalancing, '_result', unexpected_result)
    planner = LevelPlanner(rows, config, '', 400., eligible_ids=rows.position_id)
    draft, issues = planner.distribute_ready(planner.empty)
    assert not issues
    assert draft.purchases() == {'a1': 14000, 'a2': 14000, 'b1': 6000, 'b2': 6000}


@pytest.mark.parametrize('options', [{}, {'buy_all': True}, {'max_allocations': {'a1': .17}}])
def test_complete_plan_comparison_shares_leaf_candidates_and_matches_each_limit(monkeypatch, options):
    from portfolio_app.portfolio import scoped_rebalancing as scoped

    rows, config = example()
    rows['within_bucket_target'] = .5
    rows['current_value_reporting'] = 100.
    # The required position must fit its cap in the buy-all case.
    settings = dict(eligible_ids=list(rows.position_id), minimum_purchase=25., **options)
    expected = []
    for limit in range(1, 5):
        try:
            expected.append(scoped.portfolio_contribution(rows, config, 400., max_trades=limit, **settings))
        except RebalanceError:
            assert options.get('buy_all') and limit < 4
    calls = []
    original = scoped.cash_candidates
    def counted(problem, *args, **kwargs):
        calls.append(tuple(problem.positions.position_id))
        return original(problem, *args, **kwargs)
    monkeypatch.setattr(scoped, 'cash_candidates', counted)
    actual = scoped.portfolio_tradeoffs(rows, config, 400., max_trades=4, **settings)
    assert len(calls) == len(set(calls)) == 2
    assert len(actual) == len(expected)
    for result, previous in zip(actual, expected):
        pd.testing.assert_frame_equal(result.trades, previous.trades)
        pd.testing.assert_frame_equal(result.budgets, previous.budgets)
        pd.testing.assert_frame_equal(result.after, previous.after)
        assert result.unallocated_cash == previous.unallocated_cash


def test_budget_changes_reuse_member_inputs_without_reusing_limits(monkeypatch):
    rows, config = example()
    rows['fixed_cash'] = [False, False, False, True]
    planner = LevelPlanner(rows, config, 'b', 80., eligible_ids=('b1',),
                           max_allocations={'b1': .25}, funding='b2', purchase_ids=('b1',))

    def unexpected_scan(*args, **kwargs):
        pytest.fail('A new budget should not reread valuation rows')

    monkeypatch.setattr(pd.DataFrame, 'itertuples', unexpected_scan)
    for amount, equity, headroom in [(80., 1100., 2500), (40., 1200., 4000)]:
        candidate = planner.with_budget(amount, portfolio_final=equity)
        position, cash = candidate.destinations(candidate.empty, 'b', LevelRules())
        assert position.id == 'b1' and position.maximum == headroom
        assert cash.untargeted_cash and cash.current == 150 - amount
        assert cash.maximum == 0
        skipped = replace(candidate.empty, skipped_positions=frozenset({'b1'}))
        assert candidate.destinations(skipped, 'b', LevelRules())[0].maximum == 0
