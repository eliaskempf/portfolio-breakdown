"""Normal application routes using invented positions and local prices."""
from portfolio_app.derivatives.strategy_policy import load_policy
from portfolio_app.ledger.account_journal import load_journal, save_journal
from test_accounts_ui import launch_actual
from test_futures_investments import grouped
from test_ui import activate, by_label


def test_review_targets_and_preview_does_not_post(tmp_path):
    _, journal, _ = grouped(tmp_path, capital=10000)
    save_journal(tmp_path, journal, None)
    rev = load_journal(tmp_path)[1]
    app = launch_actual(tmp_path)
    activate(app, 'Rebalance', 'Targets')
    by_label(app.get('button_group'), 'Targets to edit').set_value('Futures targets').run()
    assert not app.exception
    by_label(app.multiselect, 'Managed strategies').set_value([journal.investments[0].id]).run()
    by_label(app.selectbox, 'Contribution priority').set_value('target').run()
    by_label(app.selectbox, 'Position sizing').set_value('advisory').run()
    by_label(app.number_input, 'Margin per contract').set_value(500.).run()
    by_label(app.toggle, 'Allow sizing').set_value(True).run()
    by_label(app.number_input, 'Target contracts').set_value(1).run()
    by_label(app.toggle, 'Review futures targets').set_value(True).run()
    by_label(app.button, 'Save futures targets').click().run()
    assert not app.exception
    policy, version = load_policy(tmp_path)
    assert policy.reserves[0].products[0].target == 1
    activate(app, 'Futures')
    by_label(app.get('button_group'), 'Account workspace').set_value('Collateral').run()
    assert not app.exception
    by_label(app.button, 'Edit futures targets').click().run()
    assert not app.exception
    activate(app, 'Rebalance', 'Plan')
    assert not app.exception
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception
    assert (policy, version) == load_policy(tmp_path)
    assert any(m.label == 'Final leverage' for m in app.metric), [i.value for i in app.info]
    by_label(app.toggle, 'Compare plans').set_value(True).run()
    by_label(app.button, 'Keep target').click().run()
    by_label(app.button, 'Reopen recommendation').click().run()
    by_label(app.button, 'Save as target').click().run()
    assert not app.exception
    assert load_policy(tmp_path)[0].reserves[0].products[0].target == 2
    assert rev == load_journal(tmp_path)[1]


def test_dynamic_cash_and_ordinary_purchases_share_one_budget(tmp_path):
    from dataclasses import replace
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy, save_policy
    from portfolio_app.portfolio.allocation import Allocation, Bucket, save_allocation
    from portfolio_app.portfolio.positions import read_snapshot

    _, journal, _ = grouped(tmp_path, capital=4000)
    journal = replace(journal, positions=(replace(journal.positions[0], bucket_id='core'),))
    path = tmp_path/'holdings.csv'
    path.write_text(path.read_text().replace('quantity_unit\n', 'quantity_unit,bucket_id,within_bucket_target\n')
                    .replace('units\n', 'units,core,\n') +
                    'synthetic,Invented stock,,100,equity,equity,100,EUR,2026-01-02,Example,units,core,1\n')
    save_allocation(tmp_path/'allocation.yaml', Allocation((Bucket('core', 'Core', target=1.),)),
                    read_snapshot(path).holdings, None)
    save_journal(tmp_path, journal, None)
    pid = journal.investments[0].id
    reserve = Reserve(pid, (Band('2026-01-03', .2, .25, .3),), (Product(pid, 2, 500, 0, True),))
    save_policy(tmp_path, Policy((reserve,), priority='target', sizing='dynamic'), None)
    app = launch_actual(tmp_path)
    activate(app, 'Rebalance', 'Plan')
    assert not app.exception
    by_label(app.number_input, 'Contribution (EUR)').set_value(2000.).run()
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception
    assert any(m.label == 'Final leverage' for m in app.metric), [i.value for i in app.info]
    by_label(app.toggle, 'Edit purchases').set_value(True).run()
    assert not app.exception
    purchase = by_label(app.number_input, 'Invented stock (EUR)')
    assert purchase.value == 992
    purchase.set_value(500.).run()
    assert by_label(app.metric, 'To assign').value == '€492.00'
    by_label(app.number_input, 'Contribution (EUR)').set_value(2100.).run()
    assert not any(m.label == 'Final leverage' for m in app.metric)
