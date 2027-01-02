"""Normal-app futures entry with an explicitly invented portfolio."""
from dataclasses import replace

import pytest
from streamlit.testing.v1 import AppTest
from portfolio_app.ledger.account_journal import load_journal, save_journal
from test_actual_portfolio import invented
from test_ui import by_label, activate


def launch_actual(tmp_path):
    return AppTest.from_string(f'''
from pathlib import Path
from portfolio_app.interface.ui import render_app
from portfolio_app.market.prices import PriceService, StaticProvider
root=Path({str(tmp_path)!r})
render_app(root, demo=False, ignore_selection=True, price_service=PriceService(StaticProvider(root/'demo_prices.json')))
''',default_timeout=20).run()


def test_existing_actual_account_normal_tabs_and_views(tmp_path):
    _,journal,_=invented(tmp_path)
    save_journal(tmp_path,journal,None)
    app=launch_actual(tmp_path)
    assert not app.exception
    assert app.session_state['main_tabs']=='Overview'
    for tab in ['Positions','Exposure','Futures','Overview','Rebalance']:
        activate(app,tab)
        assert not app.exception, [(e.message) for e in app.exception]
    activate(app,'Futures')
    for view in ['Cash & financing','Collateral','Marks & FX','Positions & transactions']:
        by_label(app.get('button_group'),'Account workspace').set_value(view).run()
        assert not app.exception
    assert not (tmp_path/'futures-sandbox.json').exists()


@pytest.mark.parametrize('has_future', [False, True])
def test_positions_and_overview_use_same_equity_and_overdraft_history(tmp_path, monkeypatch, has_future):
    from portfolio_app.analytics.analytics_service import load_risk
    from portfolio_app.derivatives.derivative_market import manual_mark
    from portfolio_app.interface.views.analytics import portfolio_analytics_ui, position_metrics_ui
    from portfolio_app.ledger.account_journal import Event, append_events
    from portfolio_app.ledger.account_observations import bind_mark, save_observations
    from test_actual_risk import SyntheticService
    from test_risk import TODAY, history, market

    _, journal, contract = invented(tmp_path)
    if not has_future:
        journal = replace(journal, positions=(), contracts=(), events=journal.events[:1])
    journal = append_events(journal, [Event('usd', '2026-01-02', 'cash_open',
        account_id='a', currency='USD', amount=-100)])
    save_journal(tmp_path, journal, None)
    if has_future:
        mark = bind_mark(journal, 'p', manual_mark(contract, '2026-01-05', 1010))
        save_observations(tmp_path, {'p': mark}, {}, None)
    prices = history(market())
    estimates = []

    def estimate(positions, directory, demo, benchmark, years, refresh, **kwargs):
        response = load_risk(positions, directory, demo, 'BENCH', years, refresh,
                             service=SyntheticService(prices, fx=prices), today=TODAY, **kwargs)
        estimates.append(response)
        return response

    for module in (portfolio_analytics_ui, position_metrics_ui):
        monkeypatch.setattr(module, 'view_risk', estimate)
    app = launch_actual(tmp_path)
    by_label(app.get('button_group'), 'Overview view').set_value('Analytics').run()
    by_label(app.button, 'Calculate risk').click().run()
    assert not app.exception
    overview, overview_sources = estimates[-1]
    estimates.clear()
    activate(app, 'Positions')
    by_label(app.get('button_group'), 'Position view').set_value('Risk').run()
    assert not app.exception
    positions, sources = estimates[-1]
    equity = (20192 if has_future else 20000) - 90
    assert overview.denominator == equity
    assert positions.denominator == equity
    assert positions.beta == overview.beta == pytest.approx(-90 / equity)
    assert positions.holdings.loc['account-cash:a:USD', 'Weight'] == pytest.approx(-90 / equity)
    for frame in (sources, overview_sources):
        debt = frame.loc[frame.Role.eq('Debt')]
        assert debt.Use.to_list() == ['Included']
        assert debt.Instrument.to_list() == ['USD/EUR']


def test_add_future_from_normal_position_dialog(tmp_path):
    invented(tmp_path)
    app=launch_actual(tmp_path)
    activate(app,'Positions')
    by_label(app.button,'Add position').click().run()
    by_label(app.get('button_group'),'Position type').set_value('Future').run()
    assert by_label(app.selectbox, 'Futures product').value is None
    assert by_label(app.selectbox, 'Exact contract maturity').disabled
    assert by_label(app.button, 'Review changes').disabled
    assert by_label(app.text_input, 'Opening fees').value == '0'
    by_label(app.text_input, 'Fill price').set_value('1000').run()
    assert not app.exception
    by_label(app.selectbox, 'Futures product').set_value('FMWN').run()
    maturity = by_label(app.selectbox, 'Exact contract maturity')
    assert by_label(app.text_input, 'Fill price').value == '1000'
    assert by_label(app.button, 'Review changes').disabled
    maturity.select_index(0).run()
    assert by_label(app.text_input, 'Fill price').value == '1000'
    assert not app.exception
    assert by_label(app.text_input, 'Opening fees').value == '0'
    assert by_label(app.button, 'Cancel')
    assert by_label(app.text_input, 'Fill price').value == '1000'
    by_label(app.get('button_group'), 'Record').set_value('Already-open position snapshot').run()
    assert not any(item.label == 'Account start' for item in app.radio)
    by_label(app.get('button_group'), 'Record').set_value('New opening trade').run()
    assert by_label(app.radio, 'Account start').value == 'Existing balance'
    assert 'No broker connection' in by_label(app.selectbox,'Account').proto.help
    assert 'Actual cash' in by_label(app.text_input,'Cash balance (cash only, not account net liquidation value)').proto.help
    by_label(app.text_input,'Account name').set_value('Invented futures account').run()
    assert 'fixed return denominator' in by_label(app.text_input,'Initial allocated capital (EUR)').proto.help
    proxy_help = by_label(app.selectbox, 'Index holdings proxy (optional)').proto.help
    assert 'overrides the product setting' in proxy_help
    assert 'leaves prices and P&L unchanged' in proxy_help
    by_label(app.selectbox,'Cash source').set_value('position-0').run()
    by_label(app.button,'Review changes').click().run()
    assert not app.exception
    by_label(app.button,'Save reviewed changes').click().run()
    assert not app.exception
    journal,_=load_journal(tmp_path)
    assert len(journal.positions)==1 and len(journal.cash_links)==1
    assert not (tmp_path/'futures-sandbox.json').exists()
    restarted=launch_actual(tmp_path)
    assert not restarted.exception
    assert 'Futures' in [t.label for t in restarted.tabs]


def test_snapshot_trade_fields_available_before_product_or_account(tmp_path):
    from datetime import date, timedelta
    _, journal, _ = invented(tmp_path)
    save_journal(tmp_path, journal, None)
    app = launch_actual(tmp_path)
    activate(app, 'Positions')
    by_label(app.button, 'Add position').click().run()
    by_label(app.get('button_group'), 'Position type').set_value('Future').run()
    by_label(app.get('button_group'), 'Record').set_value('Already-open position snapshot').run()
    assert by_label(app.selectbox, 'Account').value is None
    assert by_label(app.selectbox, 'Futures product').value is None
    by_label(app.number_input, 'Signed contracts (negative for short)').set_value(-2)
    by_label(app.text_input, 'Last settled price / clearing basis').set_value('123').run()
    by_label(app.selectbox, 'Account').set_value('a').run()
    by_label(app.selectbox, 'Futures product').set_value('Manual contract').run()
    by_label(app.text_input, 'Product code').set_value('EXAMPLE')
    by_label(app.text_input, 'Currency per index point').set_value('10').run()
    assert by_label(app.button, 'Review changes').disabled
    by_label(app.date_input, 'Exact contract maturity').set_value(date.today() + timedelta(days=90)).run()
    assert not app.exception
    assert by_label(app.number_input, 'Signed contracts (negative for short)').value == -2
    assert by_label(app.text_input, 'Last settled price / clearing basis').value == '123'
    assert not by_label(app.button, 'Review changes').disabled
    assert load_journal(tmp_path)[0] == journal


def test_normal_lifecycle_settlement_partial_close_roll_and_manual_tax(tmp_path):
    from datetime import date
    from portfolio_app.ledger.account_journal import replay
    _, journal, _ = invented(tmp_path)
    save_journal(tmp_path, journal, None)
    app = launch_actual(tmp_path)
    activate(app, 'Futures')

    def post():
        by_label(app.button, 'Review changes').click().run()
        assert not app.exception
        by_label(app.button, 'Save reviewed changes').click().run()
        assert not app.exception
        return replay(load_journal(tmp_path)[0])

    assert not any('finite decimal' in message.value for message in app.info)
    by_label(app.text_input, 'Settlement price').set_value('invalid').run()
    assert any('finite decimal' in message.value for message in app.info)
    by_label(app.text_input, 'Settlement price').set_value('1010').run()
    state = post()
    assert state.cash['a', 'EUR'] == 20192
    by_label(app.selectbox, 'Action').set_value('Increase / reduce position').run()
    by_label(app.number_input, 'Signed trade quantity').set_value(-1).run()
    by_label(app.text_input, 'Execution price').set_value('1020').run()
    state = post()
    assert state.positions['p'].quantity == 1 and state.cash['a', 'EUR'] == 20292
    by_label(app.selectbox, 'Action').set_value('Roll position').run()
    by_label(app.date_input, 'New contract maturity').set_value(date(2027, 6, 18)).run()
    by_label(app.text_input, 'New contract execution price').set_value('1030').run()
    state = post()
    assert state.positions['p'].quantity == 0 and sum(p.quantity for p in state.positions.values()) == 1
    assert state.cash['a', 'EUR'] == 20392
    by_label(app.selectbox, 'Action').set_value('Tax payment / withholding').run()
    by_label(app.text_input, 'Amount (EUR)').set_value('25').run()
    state = post()
    assert state.cash['a', 'EUR'] == 20367
    restarted = launch_actual(tmp_path)
    assert not restarted.exception


def test_normal_list_opens_actual_position_in_shared_popup(tmp_path):
    from portfolio_app.portfolio.positions import read_snapshot
    from portfolio_app.interface.views.positions.position_list import list_context, position_rows
    from portfolio_app.portfolio.actual_portfolio import journal_positions
    from portfolio_app.portfolio.portfolio import prepare_portfolio
    service, journal, _ = invented(tmp_path)
    save_journal(tmp_path, journal, None)
    snapshot = read_snapshot(tmp_path/'holdings.csv')
    valued = journal_positions(prepare_portfolio(snapshot.holdings, service),journal,service)
    assert next(row for row in position_rows(valued) if row['id']=='p')['quantity'] == 2
    app = launch_actual(tmp_path)
    activate(app, 'Positions')
    app.session_state['position_edit_open_request'] = dict(id='p',context=list_context(tmp_path/'holdings.csv'),revision=snapshot.revision,action='edit')
    app.run()
    assert not app.exception
    assert app.session_state['positions_workflow'] == 'Positions'
    assert app.session_state['position_edit_dialog']
    assert len(app.get('dialog')) == 1
    assert by_label(app.get('button_group'), 'Futures position view').value == 'Chart'


def test_backdated_cash_reconciliation_preserves_later_deposit_and_settlement(tmp_path):
    from datetime import date
    from portfolio_app.ledger.account_journal import Event, append_events, replay

    _, journal, _ = invented(tmp_path)
    journal = append_events(journal, (
        Event('later-deposit', '2026-01-04', 'cash_adjust', account_id='a', currency='EUR', amount=200),
        Event('later-settlement', '2026-01-05', 'settlement', account_id='a', position_id='p', price=1010),
    ))
    save_journal(tmp_path, journal, None)
    app = launch_actual(tmp_path)
    activate(app, 'Futures')
    by_label(app.get('button_group'), 'Account workspace').set_value('Cash & financing').run()
    by_label(app.selectbox, 'Cash action').set_value('Reconcile cash balance').run()
    by_label(app.date_input, 'Balance / financing date').set_value(date(2026, 1, 3)).run()
    by_label(app.text_input, 'Amount (signed for deposits, withdrawals and interest)').set_value('19000').run()
    by_label(app.button, 'Review changes').click().run()
    assert not app.exception
    by_label(app.button, 'Save reviewed changes').click().run()
    assert not app.exception

    saved, _ = load_journal(tmp_path)
    assert saved.events[:-1] == journal.events
    assert saved.events[-1].amount == -992
    assert replay(saved, as_of='2026-01-03').cash['a', 'EUR'] == 19000
    assert replay(saved).cash['a', 'EUR'] == 19400
    assert replay(saved).positions['p'] == replay(journal).positions['p']


def test_cash_deposit_keeps_prior_settlements_eligible(tmp_path):
    from datetime import date
    from portfolio_app.ledger.account_journal import replay
    from portfolio_app.derivatives.settlement_backfill import settlement_days

    _, journal, _ = invented(tmp_path)
    save_journal(tmp_path, journal, None)
    app = launch_actual(tmp_path)
    activate(app, 'Futures')
    by_label(app.get('button_group'), 'Account workspace').set_value('Cash & financing').run()
    by_label(app.selectbox, 'Cash action').set_value('Deposit / withdrawal').run()
    by_label(app.date_input, 'Balance / financing date').set_value(date(2026, 1, 5)).run()
    by_label(app.text_input, 'Amount (signed for deposits, withdrawals and interest)').set_value('200').run()
    by_label(app.button, 'Review changes').click().run()
    assert not app.exception
    by_label(app.button, 'Save reviewed changes').click().run()
    assert not app.exception

    saved, _ = load_journal(tmp_path)
    assert saved.events[-1].kind == 'cash_flow'
    assert replay(saved).cash['a', 'EUR'] == 20192
    assert all(day.status == 'Ready to retrieve'
               for day in settlement_days(saved, 'p', '2026-01-02', '2026-01-05'))



def test_empty_account_setup_and_scoped_actions(tmp_path, monkeypatch):
    from portfolio_app.ledger import account_journal as ledger
    from portfolio_app.monitoring.monitoring_service import monitoring_for
    from portfolio_app.monitoring.monitoring_market import SyntheticMonitoringProvider

    # The initial Browse view can start acquisition before the user switches
    # to account alerts. Isolate that worker as well as portfolio quotes.
    monkeypatch.setattr(monitoring_for(tmp_path).market, 'provider', SyntheticMonitoringProvider())
    _, journal, _ = invented(tmp_path)
    app = launch_actual(tmp_path)
    activate(app, 'Positions')
    by_label(app.button, 'Accounts & futures').click().run()
    assert not any(b.label == 'Create account alert' for b in app.button)
    by_label(app.button, 'Create account').click().run()
    assert by_label(app.text_input, 'Account name')
    assert not (tmp_path/'account-journal.json').exists()
    activate(app, 'Monitoring')
    by_label(app.get('button_group'), 'Monitoring view').set_value('Account alerts').run()
    by_label(app.button, 'Create account').click().run()
    assert app.session_state['main_tabs'] == 'Positions'
    assert by_label(app.text_input, 'Account name')
    assert not (tmp_path/'account-journal.json').exists()

    journal = ledger.add_account(journal, ledger.Account('second', 'Second invented account'))
    save_journal(tmp_path, journal, None)
    app = launch_actual(tmp_path)
    activate(app, 'Futures')
    by_label(app.get('button_group'), 'Account workspace').set_value('Cash & financing').run()
    by_label(app.selectbox, 'Cash action').set_value('Create account').run()
    assert not any(widget.label == 'Account' for widget in app.selectbox)
    assert not any(b.label == 'Review changes' for b in app.button)
    by_label(app.get('button_group'), 'Account workspace').set_value('Marks & FX').run()
    assert by_label(app.button, 'Save mark only').disabled
    assert by_label(app.button, 'Save FX observation').disabled
    assert not any('finite decimal' in item.value for item in app.caption)
    by_label(app.text_input, 'Manual mark price').set_value('invalid').run()
    assert any('finite decimal' in item.value for item in app.caption)
    mark = by_label(app.selectbox, 'Position to value')
    assert mark.options == ['SYNTH 2027-03-19 · Invented account']
    by_label(app.get('button_group'), 'Account workspace').set_value('Collateral').run()
    assert by_label(app.get('button_group'), 'Collateral view').value == 'Account margin'
    by_label(app.get('button_group'), 'Collateral view').set_value('Contract margins').run()
    assert not app.exception
    by_label(app.get('button_group'), 'Collateral view').set_value('Account margin').run()
    by_label(app.selectbox, 'Collateral account').set_value('second').run()
    assert len([b for b in app.button if b.label == 'Create account alert']) == 1
    by_label(app.button, 'Create account alert').click().run()
    assert by_label(app.selectbox, 'Monitored account').value == 'second'
    assert load_journal(tmp_path)[0] == journal


def test_contract_alert_opens_the_selected_contract_account(tmp_path):
    from portfolio_app.ledger import account_journal as ledger
    _, journal, contract = invented(tmp_path)
    journal = ledger.add_account(journal, ledger.Account('second', 'Second invented account'))
    journal = ledger.add_position(journal, ledger.PositionSpec('second-position', 'second', contract.id))
    save_journal(tmp_path, journal, None)
    app = launch_actual(tmp_path)
    activate(app, 'Futures')
    by_label(app.selectbox, 'Contract position').set_value('second-position').run()
    alert = by_label(app.button, 'Create account alert')
    assert 'Second invented account' in alert.help
    alert.click().run()
    assert by_label(app.selectbox, 'Monitored account').value == 'second'
    assert not app.exception and load_journal(tmp_path)[0] == journal


def test_ftaw_method_and_review_before_posting(tmp_path, monkeypatch):
    from portfolio_app.derivatives.derivative_market import make_contract
    from portfolio_app.interface.views.derivatives import contract_maturity_ui

    monkeypatch.setattr(contract_maturity_ui, 'listed_contracts', lambda code: (make_contract(code, '2099-03-20'),))
    invented(tmp_path)
    app = launch_actual(tmp_path)
    activate(app, 'Positions')
    by_label(app.button, 'Add position').click().run()
    by_label(app.get('button_group'), 'Position type').set_value('Future').run()
    by_label(app.selectbox, 'Futures product').set_value('FTAW').run()
    by_label(app.selectbox, 'Exact contract maturity').select_index(0).run()
    assert any('TAWNT01U' in caption.value for caption in app.caption)
    assert by_label(app.get('button_group'), 'Execution method').value == 'order_book'
    by_label(app.text_input, 'Account name').set_value('Invented futures account').run()
    by_label(app.text_input, 'Fill price').set_value('1000.01').run()
    assert any('tick of 0.5' in message.value for message in app.info)
    assert not any(b.label == 'Save reviewed changes' for b in app.button)
    by_label(app.get('button_group'), 'Execution method').set_value('trade_entry').run()
    by_label(app.button, 'Review changes').click().run()
    assert any('T7 Trade Entry' in str(frame.value) for frame in app.dataframe)
    by_label(app.button, 'Save reviewed changes').click().run()
    assert not app.exception
    saved, _ = load_journal(tmp_path)
    assert [event.execution_method for event in saved.events if event.kind == 'trade'] == ['trade_entry']
