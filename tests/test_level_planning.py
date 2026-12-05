"""Invented capital and contribution rules. All money in the draft is in cents."""
from dataclasses import replace
from itertools import product

import pandas as pd
import pytest

from portfolio_app.portfolio.allocation import Allocation, Bucket
from portfolio_app.portfolio.level_planning import LevelPlanner, LevelRules
from portfolio_app.portfolio.level_routing import Destination, route_level
from portfolio_app.portfolio.rebalancing import RebalanceError, TargetSplitError


def example():
    config = Allocation((Bucket('a', 'Synthetic Amber', target=.6), Bucket('b', 'Synthetic Birch', target=.4)))
    rows = pd.DataFrame([dict(name=pid, id=pid, position_id=pid, bucket_id=owner, shares=1., account='Synthetic',
                              current_value_reporting=value, within_bucket_target=target)
                         for pid, owner, value, target in [('a1', 'a', 300., .5), ('a2', 'a', 300., .5),
                                                           ('b1', 'b', 250., None), ('b2', 'b', 150., None)]])
    return rows, config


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


def test_reserved_cap_and_actual_holdings_cap_with_unused_money():
    rows, config = example()
    rows = rows.iloc[:2].copy()
    rows['current_value_reporting'] = [0.,100.]
    opts = dict(eligible_ids=['a1'], minimum_purchase=.01, max_allocations={'a1': .25}, cap_scope='bucket')
    for invest, expected in ((False, 5000), (True, 3333)):
        planner = LevelPlanner(rows, config, 'a', 100., investment_preview=invest, **opts)
        draft = planner.distribute(planner.empty, 'a', LevelRules())
        assert draft.purchases() == {'a1': expected}
        assert not planner.pending(draft)


@pytest.mark.parametrize(('basis', 'expected'), [('bucket', 5000), ('portfolio', 10000)])
def test_flexible_leaf_uses_the_selected_cap_basis(basis, expected):
    rows, cfg = example()
    rows.loc[:1, 'current_value_reporting'] = [0.,100.]
    cfg = Allocation((replace(cfg.buckets[0], allocation_mode='flexible', buy_priority=('a1','a2')), cfg.buckets[1]))
    planner = LevelPlanner(rows, cfg, 'a', 100., eligible_ids=['a1'], minimum_purchase=.01,
                           max_allocations={'a1': .25}, cap_scope=basis)
    draft = planner.distribute(planner.empty, 'a', LevelRules())
    assert draft.purchases() == {'a1': expected}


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
    assert any('short by 50.00' in reason for reason in planner.pending(draft))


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
