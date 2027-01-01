"""Normal application routes using invented positions and local prices."""
from portfolio_app.derivatives.strategy_policy import load_policy
from portfolio_app.ledger.account_journal import load_journal, save_journal
from test_accounts_ui import launch_actual
from test_futures_investments import grouped
from test_ui import activate, by_label


def _purchase_action(app, action, item):
    from list_helpers import list_data
    key = list_data(app, 'Contribution breakdown')['context']
    app.session_state[key+'_action'] = (action, item)
    app.run()
    assert not app.exception
    return key


def test_review_targets_and_preview_does_not_post(tmp_path):
    _, journal, _ = grouped(tmp_path, capital=10000)
    save_journal(tmp_path, journal, None)
    rev = load_journal(tmp_path)[1]
    app = launch_actual(tmp_path)
    activate(app, 'Rebalance', 'Targets')
    by_label(app.get('button_group'), 'Targets to edit').set_value('Futures targets').run()
    assert not app.exception
    by_label(app.multiselect, 'Managed strategies').set_value([journal.investments[0].id]).run()
    from hashlib import sha256
    key = 'futures_editor_'+sha256(repr((tmp_path, None, rev, None, 'Futures targets')).encode()).hexdigest()[:16]
    app.session_state[key+journal.investments[0].id+'selection'] = journal.investments[0].id
    by_label(app.radio, 'Position sizing').set_value('advisory').run()
    by_label(app.number_input, 'Initial margin per contract').set_value(500.).run()
    by_label(app.radio, 'Quantity management').set_value('Optimizer managed').run()
    by_label(app.number_input, 'Target contracts').set_value(1).run()
    by_label(app.button, 'Save contract').click().run()
    assert not app.exception
    policy, version = load_policy(tmp_path)
    assert policy.reserves[0].products[0].target == 1
    activate(app, 'Futures')
    by_label(app.get('button_group'), 'Account workspace').set_value('Collateral').run()
    assert not app.exception
    assert [m.label for m in app.metric] == ['Strategy value', 'Cash collateral', 'Maintenance buffer', 'Planned release']
    assert by_label(app.metric, 'Planned release').value == '€0.00'
    assert by_label(app.metric, 'Maintenance buffer').value == 'Unavailable'
    assert any('Minimum / target / upper' in c.value for c in app.caption)
    by_label(app.button, 'Edit futures targets').click().run()
    assert not app.exception
    activate(app, 'Rebalance', 'Plan')
    assert not app.exception
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception
    assert (policy, version) == load_policy(tmp_path)
    assert any(m.label == 'Final leverage' for m in app.metric), [i.value for i in app.info]
    by_label(app.button, 'Keep target').click().run()
    by_label(app.button, 'Review futures allocation').click().run()
    by_label(app.button, 'Save as target').click().run()
    assert not app.exception
    assert load_policy(tmp_path)[0].reserves[0].products[0].target == 2
    assert rev == load_journal(tmp_path)[1]


def test_saving_recommendation_keeps_reviewed_purchases_until_inputs_change(tmp_path, monkeypatch):
    from portfolio_app.derivatives.strategy_planning import Planner
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy, save_policy
    journal = _contribution_workspace(tmp_path)
    pid = journal.investments[0].id
    reserve = Reserve(pid, (Band('2026-01-03', .2, .25, .3),), (Product(pid, 0, 500, 0, True),))
    save_policy(tmp_path, Policy((reserve,), priority='target', sizing='dynamic'), None)
    comparisons = []
    compare = Planner.compare
    def track(engine):
        comparisons.append(compare(engine))
        return comparisons[-1]
    monkeypatch.setattr(Planner, 'compare', track)
    app = launch_actual(tmp_path)
    activate(app, 'Rebalance', 'Plan')
    by_label(app.number_input, 'Contribution (EUR)').set_value(2000.).run()
    by_label(app.button, 'Calculate plan').click().run()
    assert not any(b.label == 'Review futures allocation' for b in app.button)
    reviewed = comparisons[0].recommendation
    by_label(app.button, 'Save as target').click().run()
    assert not app.exception
    assert len(comparisons) == 1
    assert load_policy(tmp_path)[0].reserves[0].products[0].target == reviewed.quantities[pid]
    for recalculate in (False, True):
        if recalculate:
            by_label(app.button, 'Calculate plan').click().run()
        assert by_label(app.metric, 'Final leverage').value == f'{reviewed.multiple:.3f}×'
        assert not any(r.label == 'Futures allocation' for r in app.radio)
        assert not any(b.label == 'Save as target' and not b.disabled for b in app.button)
    _purchase_action(app, 'edit', 'core')
    purchase = by_label(app.number_input, 'Invented stock · Example (EUR)')
    assert purchase.value == sum(reviewed.purchases.amounts.values()) / 100
    by_label(app.number_input, 'Contribution (EUR)').set_value(0.).run()
    assert not any(m.label == 'Final leverage' for m in app.metric)
    by_label(app.button, 'Calculate plan').click().run()
    assert comparisons[-1].recommendation.quantities != reviewed.quantities
    assert not by_label(app.button, 'Use saved target').disabled
    by_label(app.button, 'Compare alternatives').click().run()
    assert by_label(app.radio, 'Futures allocation').value == 'Recommended'
    assert len(comparisons) == 3
    assert load_journal(tmp_path)[0] == journal


def test_objective_choices_combine_identical_winners_and_omit_saved_quantities():
    from dataclasses import replace
    from portfolio_app.interface.views.derivatives.strategy_review_ui import allocation_choices
    from test_strategy_planning import FUND, POLICY, PRODUCT, RESERVE, planner

    spec = replace(PRODUCT, target=4)
    reserve = replace(RESERVE, products=(spec,), release='keep')
    pool = replace(FUND, reserve=reserve, legs=(replace(FUND.legs[0], spec=spec, unit=1000000),))
    policy = replace(POLICY, reserves=(reserve,), lower=.94, multiple=1.18, upper=1.4)
    result = planner(policy, pool=pool, amount=0).compare()
    assert list(allocation_choices(result)) == ['Recommended', 'Fewest trades', 'Lowest collateral']
    assert list(allocation_choices(replace(result, saved=result.fewest_trades))) == ['Recommended', 'Lowest collateral']
    assert list(allocation_choices(replace(result, saved=result.recommendation))) == ['Fewest trades', 'Lowest collateral']
    combined = planner(replace(policy, lower=1.05), pool=pool, amount=0).compare()
    assert list(allocation_choices(combined)) == ['Recommended', 'Fewest trades & lowest collateral']
    assert list(allocation_choices(replace(combined, saved=combined.lowest_collateral))) == ['Recommended']
    assert not allocation_choices(replace(combined, recommendation=None))


def test_manual_sizing_preserves_optimizer_settings_without_offering_management(tmp_path):
    from hashlib import sha256
    from portfolio_app.derivatives.strategy_policy import Band, Policy, Product, Reserve, save_policy
    _, journal, _ = grouped(tmp_path, capital=10000)
    save_journal(tmp_path, journal, None)
    rev = load_journal(tmp_path)[1]
    product = Product(journal.investments[0].id, target=1, margin=500, eligible=True, upper=4, preference=3)
    reserve = Reserve(product.id, (Band('2026-01-03', .2, .25, .3),), (product,))
    save_policy(tmp_path, Policy((reserve,), priority='target', sizing='advisory'), None)
    policy_rev = load_policy(tmp_path)[1]
    app = launch_actual(tmp_path)
    activate(app, 'Rebalance', 'Targets')
    by_label(app.get('button_group'), 'Targets to edit').set_value('Futures targets').run()
    key = 'futures_editor_'+sha256(repr((tmp_path, policy_rev, rev, None, 'Futures targets')).encode()).hexdigest()[:16]
    app.session_state[key+product.id+'selection'] = product.id
    by_label(app.radio, 'Position sizing').set_value('manual').run()
    assert by_label(app.number_input, 'Target contracts').value == 1
    assert by_label(app.number_input, 'Highest quantity').value == 4
    assert not any(w.label in ('Quantity management', 'Preference rank') for w in [*app.radio, *app.number_input])
    previous = by_label(app.number_input, 'Target contracts')
    previous.set_value(3).run()
    by_label(app.button, 'Cancel').click().run()
    assert load_policy(tmp_path)[1] == policy_rev
    app.session_state[key+product.id+'selection'] = product.id
    app.run()
    reopened = by_label(app.number_input, 'Target contracts')
    assert reopened.key != previous.key and reopened.value == 1
    reopened.set_value(2).run()
    by_label(app.button, 'Save contract').click().run()
    assert not app.exception
    policy, _ = load_policy(tmp_path)
    assert policy.sizing == 'advisory'
    assert by_label(app.radio, 'Position sizing').value == 'manual'
    from dataclasses import replace
    product = replace(product, target=2)
    assert policy.reserves[0].products[0] == product
    by_label(app.button, 'Save futures targets').click().run()
    policy, _ = load_policy(tmp_path)
    assert policy.sizing == 'manual' and policy.reserves[0].products[0] == product
    activate(app, 'Rebalance', 'Plan')
    by_label(app.button, 'Calculate plan').click().run()
    assert by_label(app.metric, 'Final leverage')
    assert not any(b.label == 'Review futures allocation' for b in app.button)
    assert not app.exception


def _contribution_workspace(tmp_path):
    from dataclasses import replace
    from portfolio_app.portfolio.allocation import Allocation, Bucket, save_allocation
    from portfolio_app.portfolio.positions import read_snapshot

    _, journal, _ = grouped(tmp_path, capital=4000)
    journal = replace(journal, positions=(replace(journal.positions[0], bucket_id='core'),))
    path = tmp_path/'holdings.csv'
    path.write_text(path.read_text().replace('quantity_unit\n', 'quantity_unit,bucket_id,within_bucket_target\n')
                    .replace('units\n', 'units,core,\n') +
                    'synthetic,Invented stock UCITS ETF-C,,100,equity,equity,100,EUR,2026-01-02,Example,units,core,1\n')
    save_allocation(tmp_path/'allocation.yaml', Allocation((Bucket('core', 'Core', target=1.),)),
                    read_snapshot(path).holdings, None)
    save_journal(tmp_path, journal, None)
    return journal


def test_coverage_and_plan_distinguish_releasable_cash_from_planned_funding(tmp_path):
    from dataclasses import replace
    from list_helpers import list_frame
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy, save_policy

    journal = _contribution_workspace(tmp_path)
    pid = journal.investments[0].id
    reserve = Reserve(pid, (Band('2026-01-03', .01, .02, .03),), (Product(pid, margin=500),))
    save_policy(tmp_path, Policy((reserve,), priority='release'), None)
    app = launch_actual(tmp_path)

    def coverage():
        activate(app, 'Futures')
        by_label(app.get('button_group'), 'Account workspace').set_value('Collateral').run()
        assert not app.exception
        return by_label(app.metric, 'Planned release').value

    assert coverage() == '€0.00'
    assert list_frame(app, 'Strategy collateral').release.tolist() == [2992.]
    assert any('Excess cash' in c.value and 'Keep' in c.value for c in app.caption)
    by_label(app.button, 'Funding settings').click().run()
    by_label(app.selectbox, 'Excess cash').set_value('upper').run()
    by_label(app.button, 'Save funding settings').click().run()
    assert coverage() == '€2,992.00'
    assert any('Above upper, restore target' in c.value for c in app.caption)
    activate(app, 'Rebalance', 'Plan')
    for contribution, total in [(0., '€2,992.00'), (500., '€3,492.00')]:
        by_label(app.number_input, 'Contribution (EUR)').set_value(contribution).run()
        by_label(app.button, 'Calculate plan').click().run()
        assert not app.exception
        summary, = [m for m in app.caption if 'Released collateral' in m.value]
        assert summary.value == 'Released collateral · **€2,992.00**'
        assert f'Contribution · €{contribution:.2f}' in summary.proto.help
        assert f'Available to allocate · {total}' in summary.proto.help
        assert 'Invented index investment' in summary.proto.help
        assert by_label(app.metric, 'Allocated').value == total
        assert by_label(app.metric, 'Unallocated').value == '€0.00'
        assert not any('Released collateral' in m.value for m in app.markdown)

    policy, rev = load_policy(tmp_path)
    save_policy(tmp_path, policy.accept({pid: 1}), rev)
    assert coverage() == '€0.00'
    assert any('Waiting for target quantities' in c.value for c in app.caption)
    activate(app, 'Rebalance', 'Plan')
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception
    assert not any('Released collateral' in m.value for m in app.caption)

    save_policy(tmp_path, replace(policy, priority='off'), load_policy(tmp_path)[1])
    assert coverage() == '€0.00'
    assert any('Funding off' in c.value for c in app.caption)


def test_allocation_warns_once_with_reason_and_optional_funding_change(tmp_path):
    from dataclasses import replace
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy, save_policy

    journal = _contribution_workspace(tmp_path)
    pid = journal.investments[0].id
    reserve = Reserve(pid, (Band('2026-01-03', .4, .5, .6),), (Product(pid, margin=500),))
    save_policy(tmp_path, Policy((reserve,), priority='target'), None)
    app = launch_actual(tmp_path)
    activate(app, 'Rebalance', 'Plan')
    by_label(app.number_input, 'Contribution (EUR)').set_value(5000.).run()
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception
    assert by_label(app.metric, 'Allocated').value == '€5,000.00'
    assert by_label(app.metric, 'Unallocated').value == '€0.00'
    assert not any('collateral minimum' in m.value for m in app.warning)
    from list_helpers import list_frame
    assert list_frame(app, 'Contribution breakdown').purchase.tolist() == [5000.]

    for partial, rule in [('minimum', 'Require minimum'), ('target', 'Require target')]:
        policy = Policy((replace(reserve, partial=partial),), priority='proportional')
        save_policy(tmp_path, policy, load_policy(tmp_path)[1])
        by_label(app.button, 'Calculate plan').click().run()
        assert not app.exception
        assert by_label(app.metric, 'Allocated').value == '€5,000.00'
        assert by_label(app.metric, 'Unallocated').value == '€0.00'
        assert 'collateral:'+pid not in list_frame(app, 'Contribution breakdown').id.tolist()
        notice, = app.warning
        assert 'No collateral added' in notice.value
        assert 'Invented index investment' in notice.value and 'proposed' in notice.value
        assert ('€4,008.00' if partial == 'minimum' else '€6,008.00') in notice.value
        assert rule in notice.value and 'Partial funding → Allow' in notice.value

    covered = replace(reserve, bands=(Band('2026-01-03', .1, .5, .6),), partial='target')
    save_policy(tmp_path, Policy((covered,), priority='proportional'), load_policy(tmp_path)[1])
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception
    note, = app.warning
    assert 'No collateral added' in note.value
    assert 'Require target' in note.value and '€6,008.00' in note.value
    assert 'below its collateral minimum' not in note.value

    margin = replace(covered, products=(Product(pid, margin=5000),), partial='allow')
    save_policy(tmp_path, Policy((margin,), priority='target'), load_policy(tmp_path)[1])
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception
    notice, = [m.value for m in app.warning]
    assert 'initial margin' in notice and '€1,008.00' in notice and 'skipped' not in notice


def test_missing_priority_explains_no_purchases_and_offers_help(tmp_path):
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy, save_policy
    from portfolio_app.portfolio.allocation import Allocation, Bucket, save_allocation
    from portfolio_app.portfolio.positions import read_snapshot
    from portfolio_app.workspace.storage import revision

    journal = _contribution_workspace(tmp_path)
    path = tmp_path / 'holdings.csv'
    with path.open('a') as f:
        f.write('other,Other investment,,100,equity,equity,100,EUR,2026-01-02,Example,units,core,\n')
    config = Allocation((Bucket('core', 'Example group', target=1., allocation_mode='flexible'),), 3)
    config_path = tmp_path / 'allocation.yaml'
    save_allocation(config_path, config, read_snapshot(path).holdings, revision(config_path))
    pid = journal.investments[0].id
    reserve = Reserve(pid, (Band('2026-01-03', .1, .15, .3),), (Product(pid, margin=500),))
    save_policy(tmp_path, Policy((reserve,), priority='target'), None)
    app = launch_actual(tmp_path)
    activate(app, 'Rebalance', 'Plan')
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception
    note, = app.warning
    assert note.value.startswith('No purchases in Example group because no buy priority is set.')
    assert by_label(app.metric, 'Unallocated').value == '€500.00'
    by_label(app.button, 'Set buy priority').click().run()
    assert not app.exception
    assert by_label(app.selectbox, 'Allocation category').value == 'core'
    assert by_label(app.button, 'Save priorities')


def test_priority_notices_distinguish_directions_and_require_a_destination():
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_string("""
from types import SimpleNamespace
from portfolio_app.interface.views.derivatives.strategy_review_ui import plan_notices
from portfolio_app.portfolio.category_rebalancing import MISSING_PRIORITY
from portfolio_app.portfolio.rebalancing import PlanMessage

issues = [PlanMessage(template, category='Group', scope='group') for template in MISSING_PRIORITY.values()]
issues.append(PlanMessage(MISSING_PRIORITY['buy'], category='Unknown'))
plan_notices(SimpleNamespace(issues=issues, purchases=SimpleNamespace(issues=())), [], 'EUR')
""").run()
    assert not app.exception
    assert len(app.warning) == 3
    assert {button.label for button in app.button} == {'Set buy priority', 'Set sell priority'}


def test_combined_plan_disambiguates_share_classes_and_uses_short_names(tmp_path):
    import pandas as pd
    from list_helpers import list_data
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy, save_policy

    journal = _contribution_workspace(tmp_path)
    path = tmp_path / 'holdings.csv'
    holdings = pd.read_csv(path, keep_default_na=False)
    funds = pd.concat([holdings.iloc[1:]] * 3, ignore_index=True)
    funds['id'] = ['class-a', 'class-c', 'custom']
    funds['name'] = ['Invented stock UCITS ETF-A', 'Invented stock UCITS ETF-C', 'Other Fund UCITS ETF']
    funds['short_name'] = ['', '', 'My fund']
    funds['shares'] = [30, 30, 40]
    funds['within_bucket_target'] = [.3, .3, .4]
    pd.concat([holdings.iloc[:1], funds]).to_csv(path, index=False)
    pid = journal.investments[0].id
    reserve = Reserve(pid, (Band('2026-01-03', .2, .25, .3),), (Product(pid, margin=500),))
    save_policy(tmp_path, Policy((reserve,), priority='target'), None)
    app = launch_actual(tmp_path)
    activate(app, 'Rebalance', 'Plan')
    by_label(app.number_input, 'Contribution (EUR)').set_value(5000.).run()
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception
    breakdown = list_data(app, 'Contribution breakdown')
    assert breakdown['defaultSort'] == 'purchase'
    assert breakdown['sortChildrenOnly']
    leaves = breakdown['children']['category:core']
    assert {row['name'] for row in leaves} == {'Invented stock UCITS ETF-A', 'Invented stock UCITS ETF-C', 'My fund'}


def test_dynamic_cash_and_ordinary_purchases_share_one_budget(tmp_path):
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy, save_policy
    journal = _contribution_workspace(tmp_path)
    pid = journal.investments[0].id
    reserve = Reserve(pid, (Band('2026-01-03', .2, .25, .3),), (Product(pid, 1, 500, 0, True),))
    save_policy(tmp_path, Policy((reserve,), priority='target', sizing='dynamic'), None)
    app = launch_actual(tmp_path)
    activate(app, 'Rebalance', 'Plan')
    assert not app.exception
    by_label(app.number_input, 'Contribution (EUR)').set_value(2000.).run()
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception
    assert any(m.label == 'Final leverage' for m in app.metric), [i.value for i in app.info]
    from list_helpers import list_data
    tree = list_data(app, 'Contribution breakdown')
    assert tree['initialExpanded'] == ['category:core']
    leaf, = tree['children']['category:core']
    assert (leaf['name'], leaf['note']) == ('Invented stock', 'Example')
    assert by_label(app.metric, 'Allocated').value == '€2,000.00'
    assert leaf['actions'] == {'edit': 'Edit purchase', 'skip': 'Skip purchase'}
    position = leaf['id'].removeprefix('position:')
    key = _purchase_action(app, 'edit_position', position)
    assert not app.exception
    purchase = by_label(app.number_input, 'Invented stock · Example (EUR)')
    assert purchase.value == 992
    app.session_state[key+'_action'] = ('edit_position', position)
    purchase.set_value(500.)
    by_label(app.button, 'Apply amounts').click().run()
    assert not app.exception
    assert by_label(app.metric, 'Allocated').value == '€1,508.00'
    assert by_label(app.metric, 'Unallocated').value == '€492.00'
    by_label(app.button, 'Use saved target').click().run()
    assert not app.exception
    assert by_label(app.metric, 'Allocated').value == '€2,000.00'
    assert by_label(app.metric, 'Unallocated').value == '€0.00'
    assert load_policy(tmp_path)[0].reserves[0].products[0].target == 1
    assert load_journal(tmp_path)[0] == journal
    by_label(app.number_input, 'Contribution (EUR)').set_value(2100.).run()
    assert not any(m.label == 'Final leverage' for m in app.metric)


def test_portfolio_leverage_and_funding_are_separate_from_contracts(tmp_path):
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy, save_policy
    _, journal, _ = grouped(tmp_path)
    save_journal(tmp_path, journal, None)
    pid = journal.investments[0].id
    reserve = Reserve(pid, (Band('2026-01-03', .2, .25, .3),), (Product(pid, 2, 500, 0, True),))
    save_policy(tmp_path, Policy((reserve,), priority='target', sizing='advisory'), None)
    app = launch_actual(tmp_path)
    activate(app, 'Rebalance', 'Targets')
    by_label(app.get('button_group'), 'Targets to edit').set_value('Futures targets').run()
    assert not app.exception
    assert not any(w.label in ('Contribution priority', 'Preferred leverage', 'Target contracts') for w in [*app.selectbox, *app.number_input])
    by_label(app.get('button_group'), 'Strategy settings').set_value('Collateral').run()
    by_label(app.number_input, 'Target (%)').set_value(27.).run()
    by_label(app.button, 'Save futures targets').click().run()
    assert load_policy(tmp_path)[0].reserves[0].bands[-1].target == .27
    by_label(app.get('button_group'), 'Targets to edit').set_value('Funding').run()
    by_label(app.selectbox, 'Contribution priority').set_value('release').run()
    by_label(app.button, 'Save funding settings').click().run()
    by_label(app.get('button_group'), 'Targets to edit').set_value('Portfolio leverage').run()
    by_label(app.number_input, 'Upper leverage').set_value(1.6).run()
    by_label(app.number_input, 'Preferred leverage').set_value(1.5).run()
    by_label(app.number_input, 'Hard maximum').set_value(1.55).run()
    assert not any(w.label == 'Within the leverage range' for w in app.selectbox)
    by_label(app.button, 'Save leverage').click().run()
    assert not app.exception
    policy, _ = load_policy(tmp_path)
    assert (policy.multiple, policy.maximum, policy.priority) == (1.5, 1.55, 'release')
    assert policy.reserves[0].products == reserve.products
    assert load_journal(tmp_path)[0] == journal


def test_contract_limits_show_allowed_quantities():
    from dataclasses import replace
    from portfolio_app.derivatives.strategy_policy import Product
    from portfolio_app.interface.views.derivatives.strategy_policy_ui import _quantity_limits

    product = Product('synthetic', eligible=True, upper=3)
    assert _quantity_limits(product) == 'Up to 3'
    assert _quantity_limits(replace(product, upper=None)) == '0 or more'
    assert _quantity_limits(replace(product, upper=None, minimum_size=2)) == '0 or at least 2'
    assert _quantity_limits(replace(product, lower=1)) == '1 to 3'
    assert _quantity_limits(replace(product, lower=3)) == '3'
    assert _quantity_limits(replace(product, lower=-2)) == '-2 to 3'
    assert _quantity_limits(replace(product, eligible=False)) == '—'
    assert _quantity_limits(replace(product, minimum_size=2)) == '0 or 2 to 3'
    assert _quantity_limits(replace(product, lower=-3, upper=0, minimum_size=3)) == '-3 or 0'
    assert _quantity_limits(replace(product, minimum_size=4)) == '0'


def test_skip_collateral_from_fully_reserved_plan_shows_shortfalls_and_resets(tmp_path):
    from list_helpers import list_frame
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy, save_policy

    journal = _contribution_workspace(tmp_path)
    pid = journal.investments[0].id
    reserve = Reserve(pid, (Band('2026-01-03', .4, .5, .6),), (Product(pid, margin=4400),))
    save_policy(tmp_path, Policy((reserve,), priority='target'), None)
    original = load_policy(tmp_path), load_journal(tmp_path)[1]
    app = launch_actual(tmp_path)
    activate(app, 'Rebalance', 'Plan')
    by_label(app.number_input, 'Contribution (EUR)').set_value(5000.).run()
    by_label(app.button, 'Calculate plan').click().run()

    def collateral():
        table = list_frame(app, 'Contribution breakdown')
        return table.loc[table.id.eq('collateral:'+pid)].iloc[0]

    assert collateral().purchase == 5000
    assert collateral().actions == {'edit': 'Edit collateral', 'skip': 'Skip and redistribute'}
    _purchase_action(app, 'skip_collateral', pid)
    assert collateral().purchase == 0
    assert by_label(app.metric, 'Allocated').value == '€5,000.00'
    assert any('short of initial margin' in w.value and 'below its collateral minimum' in w.value
               and 'Edit collateral' in w.value for w in app.warning)
    by_label(app.button, 'Undo last skip').click().run()
    assert collateral().purchase == 5000
    assert not app.warning
    _purchase_action(app, 'skip_collateral', pid)
    by_label(app.number_input, 'Contribution (EUR)').set_value(5500.).run()
    by_label(app.button, 'Calculate plan').click().run()
    assert collateral().purchase == 5500
    assert not any(b.label == 'Undo last skip' for b in app.button)
    assert (load_policy(tmp_path), load_journal(tmp_path)[1]) == original


def test_leverage_range_survives_without_managed_strategies(tmp_path):
    from dataclasses import replace
    from portfolio_app.exposure.exposure_targets import ExposureTargets, save_exposure_targets, load_exposure_targets
    from portfolio_app.portfolio.allocation import load_allocation

    journal = _contribution_workspace(tmp_path)
    config = load_allocation(tmp_path/'allocation.yaml')
    mix = ExposureTargets(1.2, 'composition', {'core': 1.}, version=2, universe='market')
    save_exposure_targets(tmp_path, mix, config, None)

    def open_range():
        app = launch_actual(tmp_path)
        activate(app, 'Rebalance', 'Targets')
        by_label(app.get('button_group'), 'Targets to edit').set_value('Portfolio leverage').run()
        assert not app.exception
        return app

    app = open_range()
    assert by_label(app.number_input, 'Lower leverage').value == 1.15
    assert by_label(app.number_input, 'Upper leverage').value == 1.25
    by_label(app.number_input, 'Lower leverage').set_value(1.1).run()
    by_label(app.number_input, 'Upper leverage').set_value(1.4).run()
    by_label(app.button, 'Save leverage').click().run()
    assert by_label(app.number_input, 'Upper leverage').value == 1.4
    save_exposure_targets(tmp_path, replace(mix, multiple=1.3), config, load_exposure_targets(tmp_path, config)[1])
    app = open_range()
    assert by_label(app.number_input, 'Lower leverage').value == 1.1
    assert by_label(app.number_input, 'Preferred leverage').disabled
    by_label(app.number_input, 'Hard maximum').set_value(1.5).run()
    by_label(app.button, 'Save leverage').click().run()
    policy = load_policy(tmp_path)[0]
    assert (policy.lower, policy.multiple, policy.upper, policy.maximum) == (1.1, 1.3, 1.4, 1.5)
    assert not policy.reserves
    by_label(app.get('button_group'), 'Targets to edit').set_value('Futures targets').run()
    by_label(app.multiselect, 'Managed strategies').set_value([journal.investments[0].id]).run()
    by_label(app.button, 'Save futures targets').click().run()
    saved = load_policy(tmp_path)[0]
    assert saved.reserves and replace(saved, reserves=()) == policy
