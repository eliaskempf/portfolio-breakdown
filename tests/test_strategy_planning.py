"""Invented joint cash, sizing and saved-policy examples."""
from dataclasses import replace
from itertools import product

import pandas as pd
import pytest

from portfolio_app.derivatives.strategy_cash import Account, Leg, Pool, coverage, planned_releases, releases, snapshot
from portfolio_app.derivatives.strategy_planning import Planner
from portfolio_app.derivatives.strategy_policy import Band, Policy, Product, Reserve, Rule, load_policy, save_policy, validate
from portfolio_app.exposure.portfolio_exposure import calculate_portfolio_exposure
from portfolio_app.ledger.account_journal import replay
from portfolio_app.ledger.futures_strategy import combine_investments
from portfolio_app.portfolio.allocation import Allocation, Bucket
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.reserve_planning import Ordinary, route_cash
from test_futures_strategies import FIRST, POOL, pair

BAND = Band('2026-01-01', .2, .25, .3)
KEY = ('synthetic', 'EUR')
PRODUCT = Product('world', margin=2000, eligible=True, upper=5)
RESERVE = Reserve('fund', (BAND,), (PRODUCT,), release='upper')
POLICY = Policy((RESERVE,), priority='target', sizing='dynamic', multiple=1.5, lower=1.45, upper=1.55)
FUND = Pool(RESERVE, BAND, 'Example', KEY, (Leg(PRODUCT, 'World', 'a', 2, 4000000),), 1400000, 1400000)


def test_dated_policy_and_stale_review(tmp_path):
    assert load_policy(tmp_path) == (Policy(), None)
    later = replace(BAND, effective='2026-02-01', target=.28)
    reserve = RESERVE.with_band(later).with_band(replace(BAND, target=.23))
    assert reserve.band('2025-12-30') is None
    assert reserve.band('2026-01-31').target == .23
    assert reserve.band('2026-02-01') == later
    policy = replace(POLICY, reserves=(reserve,), rules=(Rule(('world',), 1, '>', 50000),))
    save_policy(tmp_path, policy, None)
    prior, rev = load_policy(tmp_path)
    assert prior == policy
    save_policy(tmp_path, prior.accept({'world': 3}), rev)
    with pytest.raises(DataError):
        save_policy(tmp_path, prior, rev)
    assert not (tmp_path/'account-journal.json').exists()
    with pytest.raises(DataError):
        validate(replace(policy, rules=(Rule(('world',), 6),)))
    with pytest.raises(DataError):
        validate(replace(policy, reserves=(replace(reserve, bands=(replace(BAND, upper=.1),)),)))


@pytest.mark.parametrize('previous', [False, True])
def test_retired_range_preference_is_read_without_rewriting_policy(tmp_path, previous):
    import json
    from portfolio_app.derivatives.strategy_policy import FILE

    save_policy(tmp_path, POLICY, None)
    path = tmp_path / FILE
    document = json.loads(path.read_text())
    assert 'keep_in_range' not in document
    document['keep_in_range'] = previous
    original = json.dumps(document)
    path.write_text(original)
    policy, revision = load_policy(tmp_path)
    assert policy == POLICY and path.read_text() == original
    save_policy(tmp_path, policy, revision)
    assert 'keep_in_range' not in json.loads(path.read_text())


def test_native_snapshot_includes_unsettled_losses_and_excludes_unposted_gains(tmp_path):
    raw, journal = pair(tmp_path)
    journal = combine_investments(journal, POOL)
    policy = Policy((Reserve(POOL.id, (BAND,), (Product(FIRST, margin=100), Product('second', margin=100))),))
    pools, accounts = snapshot(journal, replay(journal), raw, policy, '2026-01-03')
    pool, = pools
    assert pool.equity == 1589200
    assert pool.cash == 1489200
    assert accounts[pool.account].cash == 1989200
    assert coverage(pool, {}).gross == 2910000


def test_joint_release_and_pending_claims():
    level = coverage(FUND, {})
    assert (level.to_minimum, level.to_target) == (200000, 600000)
    first = replace(FUND, cash=2600000)
    second = replace(first, reserve=replace(RESERVE, id='other'))
    pools = first, second
    levels = {p.reserve.id: coverage(p, {}) for p in pools}
    assert levels['fund'].excess == 200000
    accounts = {KEY: Account(5200000, 4500000, 0, False)}
    assert releases(pools, accounts, levels) == {'fund': 600000, 'other': 100000}
    keep_first = replace(first, reserve=replace(first.reserve, release='keep')), second
    assert planned_releases(keep_first, accounts, levels, 'off') == {'fund': 0, 'other': 0}
    assert planned_releases(keep_first, accounts, levels, 'release') == {'fund': 0, 'other': 600000}
    assert releases(keep_first, accounts, levels, automate=False) == {'fund': 600000, 'other': 100000}
    assert not any(releases(pools, {KEY: replace(accounts[KEY], pending=True)}, levels).values())
    levels['fund'] = coverage(first, {'world': -2})
    assert not any(releases(pools, accounts, levels).values())
    assert releases(pools, accounts, levels, conditional=True)['fund'] == 600000
    assert coverage(first, {'world': 0}).gross == 0


@pytest.mark.parametrize('priority,partial', list(product(
    ('off', 'release', 'target', 'minimum', 'proportional'), ('allow', 'minimum', 'target'))))
def test_shared_routing_gates(priority, partial):
    pools = tuple(replace(FUND, reserve=replace(RESERVE, id=i, partial=partial)) for i in ('a', 'b'))
    levels = {p.reserve.id: coverage(p, {}) for p in pools}
    added, rejected = route_cash(pools, levels, priority, 300000, 400000)
    assert sum(added.values()) <= 300000
    if priority in ('off', 'release') or partial == 'target':
        assert not sum(added.values())
    elif partial == 'allow':
        assert added['a'] == added['b'] == (112500 if priority == 'proportional' else 150000)
    elif priority != 'proportional':
        assert added['a'] >= 200000 and not added['b'] and tuple(rejected) == ('b',)
        assert (rejected['b'].share, rejected['b'].required) == (150000, 200000)


def planner(policy=POLICY, amount=1000000, pool=FUND, capital=76000, source=''):
    config = Allocation((Bucket('a', 'Equities', target=.7), Bucket('b', 'Other', target=.3)))
    rows = pd.DataFrame([dict(name=k, id=k, position_id=k, bucket_id=k, shares=1., account='Example',
                             instrument_type='equity', exposure_kind='equity', fixed_cash=False,
                             within_bucket_target=1., current_value_reporting=capital*f)
                         for k, f in [('a', .7), ('b', .3)]])
    if source:
        rows.loc[1, ['position_id','instrument_type','fixed_cash']] = [source, 'cash', True]
    rows.attrs['reporting_currency'] = 'EUR'
    result = calculate_portfolio_exposure(rows, allocation=config)
    result = replace(result, net_equity=capital + pool.equity/100)
    ordinary = Ordinary(rows, config, dict(eligible_ids=('a',) if source else ('a', 'b')),
                        source=source, amount=amount)
    return Planner(policy, (pool,), {KEY: Account(pool.cash, 0, 0, False)}, result, ordinary, amount)


@pytest.mark.parametrize('mode', ['advisory', 'dynamic'])
def test_funded_contribution_can_seek_preferred_leverage_inside_range(mode):
    policy = replace(POLICY, sizing=mode, lower=1.3, upper=1.8, multiple=1.65)
    closer = planner(policy, amount=5000000).compare()
    assert closer.recommendation.quantities == {'world': 3}
    assert not closer.recommendation.issues
    assert policy.lower <= closer.saved.multiple < closer.recommendation.multiple <= policy.multiple
    capped = planner(replace(policy, maximum=1.65), amount=5000000).compare()
    assert capped.recommendation.multiple <= 1.65


@pytest.mark.parametrize('priority', ['minimum', 'proportional'])
@pytest.mark.parametrize('order', [('b', 'a'), ('b',), ()])
def test_shared_routing_respects_flexible_buy_order(priority, order):
    engine = planner(replace(POLICY, priority=priority, sizing='manual'))
    rows = engine.ordinary.rows.assign(bucket_id='flex', within_bucket_target=float('nan'))
    config = Allocation((Bucket('flex', 'Flexible', target=1., allocation_mode='flexible', buy_priority=order),), 3)
    engine.ordinary = Ordinary(rows, config, dict(eligible_ids=('a', 'b')))
    plan = engine.compare().saved
    assert plan.additions == {'fund': 600000}
    if order:
        assert plan.purchases.amounts == {'b': 400000}
    else:
        assert not plan.purchases.amounts
        assert plan.purchases.issues
        assert plan.remainder == 400000


def test_proportional_budget_for_nested_flexible_category_and_explicit_edits():
    rows = planner().ordinary.rows.assign(bucket_id='flex', within_bucket_target=float('nan'),
                                          current_value_reporting=100.)
    # The ordinary position and its sibling category deliberately share an ID.
    rows.loc[2] = dict(rows.iloc[0], position_id='flex', id='flex', bucket_id='other',
                       within_bucket_target=1., current_value_reporting=200.)
    config = Allocation((Bucket('group', 'Group', target=.5),
                         Bucket('flex', 'Flexible', 'group', 1., allocation_mode='flexible', buy_priority=('b', 'a')),
                         Bucket('other', 'Other', target=.5)), 3)
    ordinary = Ordinary(rows, config, dict(eligible_ids=('a', 'b', 'flex')))
    assert ordinary.buy(10000, 60000, True, 60000).amounts == {'b': 5000, 'flex': 5000}
    edits = {'a': 5000, 'flex': 5000}
    assert ordinary.manual(10000, edits, 60000).amounts == edits


def test_saved_residual_budget_and_dynamic_reference():
    engine = planner()
    result = engine.compare()
    plan = result.saved
    assert plan.reserve == 2000000
    assert plan.additions == {'fund': 600000}
    assert plan.purchases.amounts == {'a': 280000, 'b': 120000}
    assert plan.equity == 10000000 and plan.exposure == 16000000
    candidates = [engine.evaluate({'world': i}) for i in range(6)]
    assert result.recommendation == min((p for p in candidates if not p.issues), key=lambda p:p.score)
    for p in candidates:
        assert sum(p.additions.values()) + sum(p.purchases.amounts.values()) + p.remainder == 1000000 + sum(p.released.values())
    assert not engine.compare(limit=3).complete
    internal = planner(source='bank').compare().saved
    assert internal.equity == 9000000
    assert internal.additions == plan.additions


@pytest.mark.parametrize('priority', ['release', 'target', 'proportional', 'off'])
@pytest.mark.parametrize('factors', [(1., 1.), (-1.75, .35), (0., 2.5)])
@pytest.mark.parametrize('ceiling', [False, True])
def test_dynamic_bounds_match_exhaustive_search(priority, factors, ceiling):
    extra = Product('other', margin=200, fee=3, eligible=True, lower=-2, upper=4)
    first = replace(PRODUCT, fee=5, upper=4)
    reserve = replace(RESERVE, products=(first, extra))
    pool = replace(FUND, reserve=reserve, cash=2900000, equity=2900000,
                   legs=(replace(FUND.legs[0], spec=first), Leg(extra, 'Other', 'b', 0, 1300000)))
    policy = replace(POLICY, reserves=(reserve,), priority=priority, ceiling=ceiling,
                     rules=(Rule(('world', 'other'), 1),))
    engine = planner(policy, pool=pool, amount=513789)
    engine.factors = dict(zip(('a', 'b'), factors))
    result = engine.compare()
    assert result.complete
    plans = []
    for q, r in product(range(5), range(-2, 5)):
        quantities = {'world': q, 'other': r}
        if engine._rules(quantities):
            plan = engine.evaluate(quantities)
            if not ceiling or plan.multiple <= policy.multiple + 1e-10:
                plans.append(plan)
    plans.sort(key=lambda plan: plan.score)
    assert result.ideal == plans[0]
    feasible = [plan for plan in plans if not plan.issues]
    assert_objectives(result, feasible, policy)


def assert_objectives(result, ranked, policy):
    assert result.recommendation == next(iter(ranked), None)
    in_band = [p for p in ranked if policy.lower <= p.multiple <= policy.upper]
    assert result.fewest_trades == min(in_band, key=lambda p: p.trades, default=None)
    assert result.lowest_collateral == min(in_band, key=lambda p: p.reserve, default=None)


@pytest.mark.parametrize('mode', ['dynamic', 'advisory'])
def test_distinct_objectives_use_held_contracts_and_funded_leverage(mode):
    spec = replace(PRODUCT, target=4)
    reserve = replace(RESERVE, products=(spec,), release='keep')
    pool = replace(FUND, reserve=reserve, legs=(replace(FUND.legs[0], spec=spec, unit=1000000),))
    policy = replace(POLICY, reserves=(reserve,), sizing=mode, lower=.94, multiple=1.18, upper=1.4)
    result = planner(policy, pool=pool, amount=0).compare()
    assert result.saved.quantities == {'world': 4}
    assert result.recommendation.quantities == {'world': 3}
    assert result.fewest_trades.quantities == {'world': 2}
    assert result.fewest_trades.trades == 0
    assert result.lowest_collateral.quantities == {'world': 1}
    assert result.lowest_collateral.reserve == 250000
    narrow = planner(replace(policy, lower=1.15, upper=1.2), pool=pool, amount=0).compare()
    assert narrow.recommendation == narrow.fewest_trades == narrow.lowest_collateral


def test_dynamic_skips_provably_worse_splits_and_retains_ties(monkeypatch):
    engine = planner(replace(POLICY, multiple=1.4, lower=1., upper=2.), amount=0,
                     pool=replace(FUND, cash=5000000))
    seen = []
    evaluate = engine.evaluate

    def track(quantities, **kwargs):
        seen.append(quantities['world'])
        return evaluate(quantities, **kwargs)

    monkeypatch.setattr(engine, 'evaluate', track)
    result = engine.compare()
    assert result.complete and result.recommendation and result.fewest_trades and result.lowest_collateral
    assert len(seen) < 6 and seen.count(2) == 1
    # A short search can fit within one tick on Windows.
    monkeypatch.setattr('portfolio_app.derivatives.strategy_planning.monotonic', lambda: 10.)
    seen.clear()
    stopped = engine.compare(seconds=0)
    assert not stopped.complete and stopped.saved == result.saved
    assert stopped.recommendation is None and seen == [2]


def test_advisory_trigger_equality_and_unfunded_ideal():
    for op, minimum in [('>', 0), ('>=', 1)]:
        policy = replace(POLICY, sizing='advisory', rules=(Rule(('world',), 1, op, 64000),))
        engine = planner(policy)
        result = engine.compare()
        assert result.trigger == 6400000
        assert engine._rules({'world': 0}) == (minimum == 0)
    high = replace(POLICY, multiple=3., lower=2.95, upper=3.05)
    result = planner(high).compare()
    assert result.ideal.quantities['world'] > result.recommendation.quantities['world']
    assert result.ideal.issues
    assert result.saved.quantities['world'] == 2
    assert result.recommendation.quantities['world'] <= 3


def test_period_uses_dated_actual_quantities_and_fx(tmp_path):
    from portfolio_app.performance.history_observations import Observation, ObservationStore
    from portfolio_app.performance.strategy_performance import strategy_performance
    from test_futures_strategies import observations
    _, journal = pair(tmp_path)
    journal = combine_investments(journal, POOL)
    store = observations([('2026-01-03', 1000, 800), ('2026-01-04', 1050, 800), ('2026-01-05', 1100, 810)])
    reserve = replace(RESERVE, id=POOL.id, bands=(BAND, replace(BAND, effective='2026-01-05', target=.2)))
    result = strategy_performance(journal, POOL, store, '2026-01-05', reserve=reserve)
    assert result.products[0].average_target == (5000 + 4200)/2
    assert sum(c.gain for c in result.contracts) == result.gain
    partial = strategy_performance(journal, POOL, store, '2026-01-05', opening_date='2026-01-04')
    assert partial.products[0].average_target is None
    assert partial.gain == 900
    assert partial.xirr == result.xirr
    fx = tuple(Observation('fx'+d, 'fx', 'EUR', d, rate, 'EUR', 'USD') for d, rate in (
        ('2026-01-03', 1), ('2026-01-04', 1.1), ('2026-01-05', 1.2)))
    store = ObservationStore((*store.observations, *fx))
    converted = strategy_performance(journal, POOL, store, '2026-01-05', reserve=reserve, reporting='USD')
    assert converted.gain == sum(p.gain for p in converted.products) + converted.fx_gain
    assert float(converted.gain) == pytest.approx(16892*1.2 - 14992)


def test_manual_review_is_frozen_and_rechecks_caps():
    engine = planner()
    prior = engine.compare().saved
    manual = engine.evaluate(prior.quantities, manual={'a': 250000, 'b': 100000})
    assert manual.remainder == 50000
    assert manual.quantities == prior.quantities
    assert manual.exposure == prior.exposure - 50000
    with pytest.raises(DataError):
        engine.evaluate(prior.quantities, manual={'a': 500000})
    engine.ordinary.options.update(max_allocations={'a': .54})
    with pytest.raises(DataError):
        engine.evaluate(prior.quantities, manual={'a': 100000})


@pytest.mark.parametrize('priority', ['minimum', 'proportional', 'target'])
def test_reviewed_purchases_keep_the_original_collateral_and_budget(priority, monkeypatch):
    engine = planner(replace(POLICY, priority=priority))
    plan = engine.compare().saved
    draft = plan.purchases.draft
    assert draft.purchases() == plan.purchases.amounts
    assert 0 < draft.cents < engine.amount
    assert draft.cents + sum(plan.additions.values()) == engine.amount
    monkeypatch.setattr(engine.ordinary, 'buy', lambda *args: pytest.fail('Reran automatic purchases'))
    monkeypatch.setattr('portfolio_app.derivatives.strategy_planning.route_cash',
                        lambda *args: pytest.fail('Rerouted collateral'))
    cleared = engine.with_purchase_draft(plan, replace(draft, splits={}), {})
    assert cleared.additions == plan.additions
    assert cleared.released == plan.released
    assert cleared.quantities == plan.quantities
    assert cleared.remainder == draft.cents
    assert cleared.allocated + cleared.remainder == engine.amount
    assert cleared.exposure == plan.exposure - sum(draft.purchases().values())
    with pytest.raises(DataError):
        engine.with_purchase_draft(plan, replace(draft, cents=draft.cents+1), {})


def test_pausing_a_strategy_keeps_its_dated_rates(tmp_path):
    old = Policy().preserve_history(POLICY)
    save_policy(tmp_path, old, None)
    stored, _ = load_policy(tmp_path)
    assert stored.history('fund').bands == (BAND,)
    assert not stored.reserves


def test_planning_only_short_and_fees():
    extra = Product('planned', margin=100, fee=8, eligible=True, lower=-2, upper=0,
                    product='Invented', expiry='2027-01-02', multiplier=10, mark=1000, bucket='b')
    reserve = replace(RESERVE, products=(PRODUCT, extra))
    pool = replace(FUND, reserve=reserve, legs=(*FUND.legs, Leg(extra, extra.product, 'b', 0, 1000000)))
    policy = replace(POLICY, reserves=(reserve,), rules=(Rule(('planned',), 1, direction='short'),))
    result = planner(policy, pool=pool).compare()
    plan = result.recommendation
    assert plan.quantities['planned'] < 0
    assert plan.equity == 10000000 - plan.fees
    assert plan.levels['fund'].gross > 0
    assert plan.fees == 800 * abs(plan.quantities['planned'])


def test_correct_funding_keeps_lineage_and_restores_workspace(tmp_path):
    from portfolio_app.ledger.futures_strategy import update_strategy
    from portfolio_app.ledger.account_journal import save_journal, load_journal
    from portfolio_app.workspace.workspace import copy_workspace
    source = tmp_path/'synthetic'
    source.mkdir()
    raw, journal = pair(source)
    journal = combine_investments(journal, POOL)
    def fund(journal, amount, date, correction=0):
        return update_strategy(journal, POOL.id, name=POOL.name, bucket_id='one',
                               amount=amount, day=date, correction=correction)
    journal = fund(journal, 125, '2026-01-04')
    journal = fund(journal, 350, '2026-01-05')
    corrected = fund(journal, 105, '2026-01-04', 1)
    pool = corrected.active_strategies[0]
    assert pool.net_funding == 455
    assert len(pool.funding) == 3 and pool.funding[0].amount == 125
    with pytest.raises(DataError):
        fund(corrected, 25, '2026-01-04', 1)
    save_journal(source, corrected, None)
    policy = Policy((Reserve(POOL.id, (BAND,), (Product(FIRST, 1), Product('second'))),))
    save_policy(source, policy, None)
    backup = copy_workspace(source, tmp_path/'backup')
    restored = copy_workspace(backup, tmp_path/'restored')
    assert load_journal(restored)[0] == corrected
    assert load_policy(restored)[0] == policy


def test_stricter_broker_floor_is_funded_once_and_no_overshoot():
    spec = replace(PRODUCT, margin=11000)
    engine = planner(pool=replace(FUND, legs=(replace(FUND.legs[0], spec=spec),)))
    result = engine.compare()
    assert result.saved.additions['fund'] == 800000
    assert result.saved.reserve == 2200000
    assert not result.saved.issues
    hard = planner(replace(POLICY, ceiling=True)).compare()
    assert hard.recommendation.multiple <= POLICY.multiple


def test_higher_collateral_minimum_does_not_hide_uncovered_margin():
    from portfolio_app.derivatives.strategy_planning import CollateralShortfall
    spec = replace(PRODUCT, margin=7500)
    pool = replace(FUND, legs=(replace(FUND.legs[0], spec=spec),))
    plan = planner(amount=0, pool=pool).compare().saved
    assert CollateralShortfall('fund', minimum_gap=200000, margin_gap=100000) in plan.issues


def test_dynamic_uses_residual_investment_and_cache():
    engine = planner()
    comparison = engine.compare()
    assert engine.evaluate({'world': 2}).exposure < comparison.baseline + 2 * FUND.legs[0].unit
    count = len(engine.ordinary.cache)
    assert count < 7
    assert engine.compare() == comparison
    assert len(engine.ordinary.cache) == count


def test_paired_transfer_keeps_posted_cash_and_funding_constant(tmp_path):
    from portfolio_app.ledger.futures_strategy import transfer_funding, add_new_member
    from portfolio_app.ledger.account_journal import InvestmentSpec, PositionSpec
    from portfolio_app.derivatives.futures_investments import assign_investment, attributed_cash
    _, journal = pair(tmp_path)
    for i, (parent, identity) in enumerate(((FIRST, 'left'), ('second', 'right'))):
        position = PositionSpec(identity, 'a', journal.contracts[i].id)
        journal = replace(journal, positions=(*journal.positions, position))
        item = InvestmentSpec('item-'+identity, 'Invented '+identity, 'a', 'EUR', 0, 0)
        journal = assign_investment(journal, item, [identity])
        journal = add_new_member(journal, parent, item.id, '2026-01-03', 'pool-'+identity, identity)
    before = replay(journal)
    changed = transfer_funding(journal, 'pool-left', 'pool-right', 150, '2026-01-04')
    assert before.cash == replay(changed).cash
    assert [s.net_funding for s in changed.active_strategies] == [-150, 150]
    assert attributed_cash(changed, before, 'a', 'EUR')['pool-right'] == 5150


def test_category_with_whole_broker_includes_account_once(tmp_path):
    from portfolio_app.performance.history_scope import category_history_scope
    from portfolio_app.derivatives.futures_investments import investment_positions
    raw, journal = pair(tmp_path)
    journal = combine_investments(journal, POOL)
    display = investment_positions(raw, journal)
    config = Allocation((Bucket('all', 'All'), Bucket('one', 'First', parent='all'), Bucket('two', 'Second', parent='all')))
    holdings = pd.DataFrame([dict(position_id='position-0', bucket_id='one')])
    scope = category_history_scope(journal, holdings, config, 'all', displayed=display)
    assert scope.accounts == ('a',) and not scope.positions and not scope.unresolved
    assert category_history_scope(journal, holdings, config, 'one', displayed=display).unresolved


def test_advisory_only_funds_finalists_and_unfunded_ideal(monkeypatch):
    # No feasible candidate reaches the range. No need to fund a runner-up.
    spec = replace(PRODUCT, upper=35, fee=2)
    reserve = replace(RESERVE, products=(spec,))
    pool = replace(FUND, reserve=reserve, legs=(replace(FUND.legs[0], spec=spec, unit=240000),), cash=200000)
    policy = replace(POLICY, reserves=(reserve,), sizing='advisory', multiple=1.6,
                     lower=1.58, upper=1.62, priority='minimum')
    engine = planner(policy, amount=1700000, pool=pool)
    funded = []
    evaluate = engine.evaluate

    def track(quantities, *, fixed=None):
        if fixed is None:
            funded.append(quantities['world'])
        return evaluate(quantities, fixed=fixed)

    monkeypatch.setattr(engine, 'evaluate', track)
    result = engine.compare()
    assert result.complete
    assert funded == [2, 33, 9]
    assert result.ideal.issues
    assert result.recommendation == evaluate({'world': 9})
    assert result.fewest_trades is result.lowest_collateral is None


@pytest.mark.parametrize('ceiling', [False, True])
@pytest.mark.parametrize('amount', [0, 1000000, 3000000])
def test_advisory_matches_exhaustive_funding(ceiling, amount):
    engine = planner(replace(POLICY, sizing='advisory', ceiling=ceiling), amount=amount)
    fixed = engine.ordinary.buy(amount, engine.equity, False, engine.equity)
    estimates = [engine.evaluate({'world': q}, fixed=fixed) for q in range(6)]
    ranked = sorted((p for p in estimates if not ceiling or p.multiple <= engine.preferred),
                    key=lambda p: p.score)
    funded = [engine.evaluate(p.quantities) for p in ranked if not p.issues]
    feasible = [p for p in funded if not p.issues]
    result = engine.compare()
    assert result.complete
    assert result.ideal == engine.evaluate(ranked[0].quantities)
    assert_objectives(result, feasible, engine.policy)


def test_advisory_rechecks_funding_and_honors_deadline(monkeypatch):
    engine = planner(replace(POLICY, sizing='advisory'))
    original = engine.evaluate
    now = 0

    def reject_best(quantities, *, fixed=None):
        nonlocal now
        plan = original(quantities, fixed=fixed)
        if fixed is None and quantities['world'] == 2:
            return replace(plan, issues=('Funding blocked',))
        if fixed is None:
            now += 1
        return plan

    monkeypatch.setattr(engine, 'evaluate', reject_best)
    monkeypatch.setattr('portfolio_app.derivatives.strategy_planning.monotonic', lambda: now)
    result = engine.compare()
    assert result.ideal == result.saved
    assert result.recommendation.quantities == {'world': 1}
    assert result.fewest_trades is result.lowest_collateral is None
    timed_out = engine.compare(seconds=.5)
    assert not timed_out.complete
    assert timed_out.saved == result.saved
    assert timed_out.recommendation is timed_out.fewest_trades is timed_out.lowest_collateral is None


def test_dynamic_reuses_tree_but_rechecks_budgets_and_caps(monkeypatch):
    from portfolio_app.portfolio.level_planning import LevelPlanner
    builds = []
    init = LevelPlanner.__init__

    def count(self, *args, **kwargs):
        builds.append(self)
        init(self, *args, **kwargs)

    monkeypatch.setattr(LevelPlanner, '__init__', count)
    engine = planner()
    ordinary = engine.ordinary
    ordinary.options.update(buy_all=True, minimum_purchase=25., max_allocations={'a': .55})
    cases = [(400000, 10000000), (4999, 10000000), (400000, 9600000), (600000, 11000000)]
    results = [ordinary.buy(budget, equity, False, equity) for budget, equity in cases]
    assert len(builds) == 1
    assert results[0].amounts and results[1].issues and not results[1].amounts
    assert results[0] != results[2]
    for (budget, equity), result in zip(cases, results):
        fresh = Ordinary(ordinary.rows, ordinary.allocation, ordinary.options)
        assert fresh.buy(budget, equity, False, equity) == result


def test_dynamic_budgets_share_only_static_inputs(monkeypatch):
    from portfolio_app.portfolio import level_planning

    engine = planner()
    rows = engine.ordinary.rows.assign(unused_quote_data='unused')
    rows.attrs['valuation_history'] = ['synthetic'] * 100
    inputs = []
    prepare = level_planning.prepare_rebalance

    def observe(positions, **kwargs):
        assert not positions.attrs and 'unused_quote_data' not in positions
        inputs.append(kwargs['target_scope'])
        return prepare(positions, **kwargs)

    monkeypatch.setattr(level_planning, 'prepare_rebalance', observe)
    ordinary = Ordinary(rows, engine.ordinary.allocation, engine.ordinary.options)
    for budget in (100000, 200000, 300000):
        purchases = ordinary.buy(budget, engine.equity, False, engine.equity)
        assert purchases.amounts == {'a': round(.7*budget), 'b': round(.3*budget)}
    assert sorted(inputs) == ['a', 'b']
    assert 'valuation_history' in rows.attrs


def test_hard_maximum_is_independent_of_preferred_range(tmp_path):
    capped = replace(POLICY, maximum=1.58)
    save_policy(tmp_path, capped, None)
    assert load_policy(tmp_path)[0] == capped
    engine = planner(capped)
    assert engine.evaluate({'world': 2}).issues == ('This plan exceeds the leverage ceiling.',)
    assert engine.compare().recommendation.multiple <= 1.58
    assert planner(replace(capped, maximum=1.62)).compare().recommendation.multiple == 1.6
    with pytest.raises(DataError):
        validate(replace(capped, maximum=1.49))
    with pytest.raises(DataError):
        validate(replace(capped, ceiling=True))


@pytest.mark.parametrize('source', ['', 'bank'])
def test_combined_impact_conserves_capital_and_fees(source):
    from portfolio_app.portfolio.reserve_planning import projected_capital
    engine = planner()
    plan = engine.compare().saved
    frame = pd.DataFrame({'position_id': ['fund', 'a', 'b', 'bank'],
                          'current_value_reporting': [14000., 53000., 23000., 12000.]})
    original = frame.copy()
    plan = replace(plan, levels={'fund': replace(plan.levels['fund'], fees=300)},
                   purchases=replace(plan.purchases, amounts={'a': 250000, 'b': 100000}),
                   remainder=50000)
    after, extra = projected_capital(frame, plan, 1000000, source)
    assert list(after.current_value_reporting) == [19997., 55500., 24000., 2500. if source else 12000.]
    assert extra == (0 if source else 500.)
    assert after.current_value_reporting.sum()+extra == frame.current_value_reporting.sum() + (0 if source else 10000) - 3
    pd.testing.assert_frame_equal(frame, original)
    with pytest.raises(DataError):
        projected_capital(frame.iloc[1:], plan, 1000000, source)


def test_combined_impact_routes_released_collateral_once():
    from portfolio_app.portfolio.reserve_planning import projected_capital
    engine = planner(amount=0, pool=replace(FUND, cash=2600000, equity=2600000))
    plan = engine.compare().saved
    assert plan.released['fund'] == 600000
    assert plan.allocated + plan.remainder == 600000
    frame = pd.DataFrame({'position_id': ['fund', 'a', 'b'], 'current_value_reporting': [26000., 53000., 23000.]})
    after, extra = projected_capital(frame, plan, 0, '')
    assert after.current_value_reporting.iloc[0] == 20000.
    assert after.current_value_reporting.sum()+extra == frame.current_value_reporting.sum()


def test_maintenance_buffer_uses_held_sides_and_cash_once(tmp_path):
    from portfolio_app.derivatives.contract_margin import Margins
    from portfolio_app.derivatives.strategy_cash import maintenance_buffer

    raw, journal = pair(tmp_path)
    journal = combine_investments(journal, POOL)
    state = replay(journal)
    products = (Product(FIRST, target=0, margin=900), Product('second', target=3, margin=600))
    policy = Policy((Reserve(POOL.id, (BAND,), products),))
    pools, _ = snapshot(journal, state, raw, policy, '2026-01-03')
    pool, = pools

    class Book:
        def lookup(self, contract, quantity):
            return {('SYNTH', 2): Margins(2000, 1500), ('OTHER', -1): Margins(1100, 800)}.get(
                (contract.product, quantity))

    # Cash excludes the unsettled gain, and both sides use actual quantities.
    assert maintenance_buffer(pool, state, Book()) == 14892-3800
    assert maintenance_buffer(replace(pool, cash=380000), state, Book()) == 0
    assert maintenance_buffer(replace(pool, cash=100000), state, Book()) == -2800
    assert maintenance_buffer(pool, state, None) is None
    assert maintenance_buffer(replace(pool, legs=()), state, None) == 14892
    assert maintenance_buffer(replace(pool, legs=(replace(pool.legs[0], expired=True),)), state, Book()) is None


@pytest.mark.parametrize('mode', ['dynamic', 'advisory'])
def test_optional_upper_bound_preserves_fundable_choices(tmp_path, mode):
    def make(upper):
        spec = replace(PRODUCT, upper=upper, lower=-2, minimum_size=2)
        reserve = replace(RESERVE, products=(spec,))
        pool = replace(FUND, reserve=reserve, legs=(replace(FUND.legs[0], spec=spec, unit=1000000),))
        return planner(replace(POLICY, reserves=(reserve,), sizing=mode), pool=pool)

    auto, explicit = make(None), make(25)
    save_policy(tmp_path, auto.policy, None)
    assert load_policy(tmp_path)[0] == auto.policy
    assert auto._ranges()['world'] == [-2, 0, *range(2, 13)]
    result, exhaustive = auto.compare(), explicit.compare()
    assert result.complete and result.recommendation.quantities['world'] > 5
    assert result.recommendation == exhaustive.recommendation
    assert result.fewest_trades == exhaustive.fewest_trades
    assert result.lowest_collateral == exhaustive.lowest_collateral


@pytest.mark.parametrize('priority', ['minimum', 'proportional', 'target'])
def test_collateral_override_preserves_contracts_and_reprices_purchases(priority, monkeypatch):
    from portfolio_app.derivatives.strategy_planning import CollateralShortfall
    engine = planner(replace(POLICY, priority=priority))
    plan = engine.compare().saved
    monkeypatch.setattr(engine, 'compare', lambda: pytest.fail('Reran sizing'))
    monkeypatch.setattr('portfolio_app.derivatives.strategy_planning.route_cash',
                        lambda *args: pytest.fail('Rerouted a fixed top-up'))
    for amount in (0, 123456, 400000, 1000000):
        edited = engine.with_collateral(plan, {'fund': amount})
        assert edited.quantities == plan.quantities and edited.levels == plan.levels
        assert edited.reserve == plan.reserve and edited.released == plan.released
        assert edited.fees == plan.fees and edited.equity == plan.equity
        assert edited.additions == {'fund': amount}
        assert sum(edited.purchases.amounts.values()) == engine.amount - amount
        assert edited.allocated + edited.remainder == engine.amount
        assert edited.exposure - plan.exposure == plan.additions['fund'] - amount
        assert any(isinstance(i, CollateralShortfall) for i in edited.issues) == (amount < 200000)
    assert plan.additions['fund'] > 0
    for changes in ({'fund': -1}, {'fund': 1.5}, {'fund': engine.amount+1}, {'invalid': 0}):
        with pytest.raises(DataError):
            engine.with_collateral(plan, changes)


def test_collateral_change_respects_purchase_exclusions_and_protected_cash():
    engine = planner()
    plan = engine.compare().saved
    draft = plan.purchases.draft
    level = engine.ordinary.level_planner(draft.cents, plan.equity)
    protected = level.skip_category(draft, '', 'b', redistribute=False)
    held = sum(protected.held_cash.values())
    assert held > 0
    adjusted = engine.with_collateral(plan, {'fund': 0}, draft=protected)
    assert adjusted.remainder == held
    assert adjusted.purchases.amounts == {'a': engine.amount-held}
    with pytest.raises(DataError):
        engine.with_collateral(plan, {'fund': engine.amount}, draft=protected)
    skipped = level.skip_position(draft, 'b')
    assert engine.with_collateral(plan, {'fund': 0}, draft=skipped).purchases.amounts == {'a': engine.amount}


def test_override_only_changes_the_selected_strategy_and_uses_released_cash_once():
    from portfolio_app.derivatives.strategy_planning import CollateralShortfall

    def pool(name, cash):
        spec = replace(PRODUCT, id=name+'-leg', margin=9000 if name == 'second' else 2000)
        reserve = replace(RESERVE, id=name, products=(spec,))
        return replace(FUND, reserve=reserve, cash=cash, equity=cash,
                       legs=(replace(FUND.legs[0], spec=spec),))

    pools = (pool('first', 1400000), pool('second', 1400000), pool('third', 2600000))
    policy = replace(POLICY, reserves=tuple(p.reserve for p in pools), sizing='manual')
    ordinary = planner().ordinary
    rows = ordinary.rows.assign(instrument_type='equity', exposure_kind='equity')
    rows.attrs['reporting_currency'] = 'EUR'
    result = calculate_portfolio_exposure(rows, allocation=ordinary.allocation)
    cash = sum(p.cash for p in pools)
    result = replace(result, net_equity=76000+cash/100)
    engine = Planner(policy, pools, {KEY: Account(cash, 0, 0, False)}, result, ordinary, 1000000)
    base = engine.compare().saved
    assert base.additions == {'first': 600000, 'second': 600000, 'third': 0}
    assert base.released['third'] == 600000
    edited = engine.with_collateral(base, {'second': 0})
    assert edited.released == base.released
    assert edited.additions == {'first': 600000, 'second': 0, 'third': 0}
    assert edited.allocated + edited.remainder == 1600000
    assert CollateralShortfall('second', 200000, 400000) in edited.issues
    with pytest.raises(DataError):
        engine.with_collateral(base, {'third': 1})
    with pytest.raises(DataError):
        engine.with_collateral(base, {'first': 1000001})


def test_advisory_alternative_timeout_preserves_only_the_verified_winner(monkeypatch):
    spec = replace(PRODUCT, target=4)
    reserve = replace(RESERVE, products=(spec,), release='keep')
    pool = replace(FUND, reserve=reserve, legs=(replace(FUND.legs[0], spec=spec, unit=1000000),))
    policy = replace(POLICY, sizing='advisory', reserves=(reserve,), lower=.94, multiple=1.18, upper=1.4)
    engine = planner(policy, pool=pool, amount=0)
    reference = engine.compare()
    assert reference.alternatives_complete and reference.fewest_trades != reference.recommendation
    original = engine.evaluate
    now = 0

    def slow_alternative(quantities, *, fixed=None):
        nonlocal now
        if fixed is None and quantities == reference.fewest_trades.quantities:
            now += 2
        return original(quantities, fixed=fixed)

    monkeypatch.setattr(engine, 'evaluate', slow_alternative)
    monkeypatch.setattr('portfolio_app.derivatives.strategy_planning.monotonic', lambda: now)
    timed = engine.compare()
    assert timed.complete and not timed.alternatives_complete
    assert timed.recommendation == reference.recommendation
    assert timed.saved == reference.saved
    assert timed.lowest_collateral is timed.fewest_trades is None


def test_advisory_orders_alternatives_before_solving_purchase_splits(monkeypatch):
    products = tuple(replace(PRODUCT, id=str(i), margin=200, upper=24, fee=1) for i in range(3))
    reserve = replace(RESERVE, products=products)
    pool = replace(FUND, reserve=reserve, legs=tuple(
        Leg(spec, spec.id, 'a', 2, unit) for spec, unit in zip(products, (251700, 194300, 219900))))
    policy = replace(POLICY, reserves=(reserve,), sizing='advisory', multiple=1.500013,
                     lower=1.450013, upper=1.550013)
    engine = planner(policy, pool=pool, amount=5000000)
    original = engine.evaluate
    funded = []

    def track(quantities, *, fixed=None):
        if fixed is None:
            funded.append(quantities)
        return original(quantities, fixed=fixed)

    monkeypatch.setattr(engine, 'evaluate', track)
    monkeypatch.setattr('portfolio_app.derivatives.strategy_planning.monotonic', lambda: 0.)
    result = engine.compare()
    assert result.complete and result.alternatives_complete
    assert len(funded) < 10
    assert [tuple(p.quantities.values()) for p in (result.recommendation, result.fewest_trades,
                                                   result.lowest_collateral)] == [(8, 17, 14), (2, 18, 20), (20, 6, 10)]


@pytest.mark.parametrize('priority', ['minimum', 'target', 'proportional', 'release'])
@pytest.mark.parametrize('factors', [(1., 1.), (-1.75, .35), (0., 2.5)])
def test_advisory_alternatives_match_exhaustive_mixed_purchases(priority, factors):
    extra = Product('other', margin=200, fee=3, eligible=True, lower=-2, upper=4)
    first = replace(PRODUCT, fee=5, upper=4)
    reserve = replace(RESERVE, products=(first, extra))
    pool = replace(FUND, reserve=reserve, cash=2900000, equity=2900000,
                   legs=(replace(FUND.legs[0], spec=first), Leg(extra, 'Other', 'b', 0, 1300000)))
    policy = replace(POLICY, reserves=(reserve,), priority=priority, sizing='advisory', lower=1.2, upper=1.7)
    engine = planner(policy, pool=pool, amount=513789)
    engine.factors = dict(zip(('a', 'b'), factors))
    result = engine.compare()
    frozen = engine.ordinary.buy(engine.amount, engine.equity, False, engine.equity)
    estimates = [engine.evaluate({'world': q, 'other': r}, fixed=frozen)
                 for q, r in product(range(5), range(-2, 5))]
    ranked = sorted((p for p in estimates if not p.issues), key=lambda p: p.score)
    funded = [engine.evaluate(p.quantities) for p in ranked]
    assert result.complete and result.alternatives_complete
    assert_objectives(result, [plan for plan in funded if not plan.issues], policy)


def test_portfolio_copy_and_restore_preserve_strategy_and_funding_policy(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal, save_journal
    from portfolio_app.workspace.backup import create_backup, inspect_backup, commit_restore
    from portfolio_app.workspace.portfolio_files import duplicate

    original = tmp_path / 'original'
    original.mkdir()
    _, standalone = pair(original)
    standalone = replace(standalone, version=7)
    save_journal(original, standalone, None)
    baseline = load_journal(original)
    clone = tmp_path / 'duplicate'
    duplicate(original, clone)
    journal, revision = load_journal(clone)
    assert journal == standalone and not journal.strategies
    assert load_policy(clone) == (Policy(), None)

    combined = combine_investments(journal, POOL)
    assert combined.version == 8 and combined.events == standalone.events
    save_journal(clone, combined, revision)
    policy = Policy((Reserve(POOL.id, (BAND,), (Product(FIRST, 1), Product('second'))),),
                    priority='target')
    save_policy(clone, policy, None)
    assert load_journal(original) == baseline and load_policy(original) == (Policy(), None)

    duplicate(clone, tmp_path / 'with-strategy')
    draft = inspect_backup(create_backup(clone))
    try:
        restored = commit_restore(draft, tmp_path / 'restored', clone)
    finally:
        draft.close()
    for directory in (tmp_path / 'with-strategy', restored):
        assert load_journal(directory)[0] == combined
        assert load_policy(directory)[0] == policy
