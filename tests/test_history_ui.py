"""UI tests use only a generated synthetic workspace."""
from decimal import Decimal as D
from dataclasses import replace
import pytest
from streamlit.testing.v1 import AppTest

from portfolio_app.ledger.account_journal import save_journal, Journal
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.ledger.security_history import SecurityBook, SecurityEvent as E
from portfolio_app.performance.history_observations import Observation, ObservationStore, HistoryScope, CoverageReview,save_observations
from portfolio_app.ledger.security_history import history_fingerprint


def fixture(tmp_path):
    (tmp_path/'holdings.csv').write_text('id,name,shares,acquisition_price,acquisition_currency\ninvented,Invented,10,10,EUR\n')
    events=(E('opening','opening','2024-01-01',quantity=D(10),amount=D(100),currency='EUR'),)
    b=SecurityBook('position-0','invented',('10','10','EUR'),records=events,active_ids=('opening',))
    journal=Journal(version=2,securities=(b,))
    save_journal(tmp_path,journal,None)
    scope=HistoryScope(('position-0',))
    store=ObservationStore((Observation('a','price','position-0','2024-01-01',D(10),'EUR'),
                            Observation('b','price','position-0','2025-01-01',D(12),'EUR')),
        (CoverageReview('r',scope,'2024-01-01','2025-01-01',history_fingerprint(journal)),))
    save_observations(tmp_path,store,None)


def expand_transactions(app, count):
    name = f'Transactions ({count})'
    section = label(app.expander, name)
    assert not section.proto.expanded and not section.table
    app.session_state[section.key] = True
    app.run()
    assert not app.exception
    return [t.value for t in label(app.expander, name).table]


def balance_table(app):
    import json
    from xml.etree import ElementTree
    widget = next(item for item in app.get('bidi_component') if item.proto.component_name == 'purchase_review_table')
    return ElementTree.fromstring(json.loads(widget.proto.json)['table'])


def balance_values(app, side):
    cells = balance_table(app).findall('.//tbody/tr/td')
    if side == 'change':
        return [cell.findtext('span[@class="change"]', '') for cell in cells]
    assert side in ('before', 'after')
    return [cell.findtext(f'span[@class="{side}"]', cell.findtext('span[@class="after"]')) for cell in cells]


def edit_selection(app, omitted=()):
    label(app.button, 'Edit selection').click().run()
    if omitted:
        grid = next(item for item in app.dataframe if 'Include' in item.value)
        key = grid.proto.id.split('-', 2)[2]
        app.session_state[key] = {'edited_rows': {i: {'Include': False} for i in omitted},
                                  'added_rows': [], 'deleted_rows': []}
        app.run()


def test_managed_balance_reaches_its_transactions(tmp_path):
    from test_ui import launch as open_app, by_label, position_action
    fixture(tmp_path)
    (tmp_path / 'demo_prices.json').write_text('{"prices": {}, "fx": {}}')
    app = open_app(tmp_path, tab='Positions')
    position_action(app, 'Update balances')
    by_label(app.button, 'Open transactions').click().run()
    assert not app.exception
    assert app.session_state['position_edit_selected'] == 'position-0'
    assert app.session_state['position_edit_detail_view_position-0'] == 'Transactions'
    assert not {'Replace balance', 'Correct balance'} & {b.label for b in app.button}
    assert by_label(app.button, 'Review against portfolio').proto.type == 'secondary'
    assert not any(e.label == 'Transaction details' for e in app.expander)


def launch(tmp_path, *, editing_position=False):
    return AppTest.from_string(f'''from pathlib import Path
from portfolio_app.interface.views.history.history_ui import render_position_history
from portfolio_app.portfolio.positions import read_snapshot
path=Path({str(tmp_path)!r})
render_position_history(path,read_snapshot(path/'holdings.csv').holdings.iloc[0], editing_position={editing_position})
''',default_timeout=15).run()


def label(elements,value):
    return next(e for e in elements if e.label==value)


def open_initial_position(app):
    label(app.button, 'Other transaction').click().run()
    label(app.selectbox, 'Transaction').select('opening').run()


def transaction_rows(directory):
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.interface.views.history.history_ui import _transaction_table
    from portfolio_app.ledger.security_history import current_records
    journal, _ = load_journal(directory)
    if not journal.securities:
        return _transaction_table([], None)
    book = journal.securities[0]
    return _transaction_table(current_records(book), book)


def open_transaction_editor(app, directory):
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.interface.views.history.history_ui import _key
    from portfolio_app.ledger.security_history import current_records
    book = load_journal(directory)[0].securities[0]
    records = current_records(book)
    event = next((e for e in records if e.kind != 'opening'), records[0])
    key = _key(directory, book.position_id)
    app.session_state[key+'edit_record'] = event.id
    app.session_state[key+'screen'] = 'edit'
    app.run()


def test_history_views_and_incomplete_new_transaction_render(tmp_path):
    fixture(tmp_path)
    app=launch(tmp_path)
    assert not app.exception
    label(app.button,'Other transaction').click().run()
    assert not app.exception
    label(app.text_input,'Quantity').set_value('1').run()
    label(app.button,'Save and review').click().run()
    assert not app.exception
    from portfolio_app.ledger.account_journal import load_journal
    book=load_journal(tmp_path)[0].securities[0]
    assert len(book.records)==2 and book.active_ids==('opening',)
    assert any(h.value == 'Review against portfolio' for h in app.subheader)
    assert not app.exception
    assert any(e.label=='Apply history' for e in app.button)


def test_snapshot_only_history_has_no_empty_chart(tmp_path):
    (tmp_path/'holdings.csv').write_text('id,name,shares\ninvented,Invented,10\n')
    app=launch(tmp_path)
    assert not app.exception
    assert not app.get('plotly_chart')
    open_initial_position(app)
    assert not app.exception
    assert any(e.label=='Save and review' for e in app.button)
    assert not app.get('data_editor')
    assert not app.toggle


def test_save_rejects_concurrent_history_change_and_retains_draft(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal
    fixture(tmp_path)
    app = launch(tmp_path)
    label(app.button, 'Other transaction').click().run()
    label(app.text_input, 'Quantity').set_value('3').run()
    label(app.text_input, 'Unit price').set_value('12').run()
    journal, revision = load_journal(tmp_path)
    other = E('concurrent-buy', 'buy', '2024-02-01', quantity=D(1), price=D(11), currency='EUR')
    changed = replace(journal, securities=(replace(journal.securities[0], records=(*journal.securities[0].records, other)),))
    save_journal(tmp_path, changed, revision)
    label(app.button, 'Save and review').click().run()
    assert not app.exception
    assert any('History or holdings changed' in error.value for error in app.error)
    assert label(app.text_input, 'Quantity').value == '3'
    assert label(app.text_input, 'Unit price').value == '12'
    assert load_journal(tmp_path)[0] == changed


def test_opening_form_saves_evidence_without_changing_balances(tmp_path):
    (tmp_path/'holdings.csv').write_text('id,name,shares,acquisition_price,acquisition_currency\ninvented,Invented,10,10,EUR\n')
    app=launch(tmp_path)
    open_initial_position(app)
    label(app.button,'Save and review').click().run()
    assert not app.exception
    from portfolio_app.ledger.account_journal import load_journal
    book=load_journal(tmp_path)[0].securities[0]
    assert not book.active and book.records[0].quantity == 10
    assert any(h.value == 'Review against portfolio' for h in app.subheader)
    assert balance_values(app, 'after')[0] == '10'
    label(app.button,'Apply history').click().run()
    assert not app.exception
    assert load_journal(tmp_path)[0].securities[0].active
    assert read_snapshot(tmp_path/'holdings.csv').holdings.iloc[0].shares == 10


def test_buys_and_sells_save_before_starting_balance_and_review_from_zero(tmp_path):
    from datetime import date
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.ledger.security_history import effective_holdings
    (tmp_path/'holdings.csv').write_text('id,name,shares,acquisition_price,acquisition_currency\ninvented,Invented,10,15.5,EUR\n')
    app=launch(tmp_path)
    assert transaction_rows(tmp_path).empty
    assert not app.checkbox and not app.date_input
    for kind,quantity,price,fee,stamp in [('buy','10','10','10',date(2024,1,2)),
                                        ('buy','5','20','',date(2024,2,1)),
                                        ('sell','5','22','',date(2024,3,1))]:
        label(app.button,'Other transaction').click().run()
        label(app.selectbox,'Transaction').select(kind).run()
        assert label(app.selectbox,'Transaction').value == kind
        assert label(app.text_input,'Quantity').value == ''
        label(app.date_input,'Transaction date').set_value(stamp).run()
        label(app.text_input,'Quantity').set_value(quantity).run()
        label(app.text_input,'Unit price').set_value(price).run()
        label(app.text_input,'Fees').set_value(fee or '0').run()
        label(app.button,'Save and review').click().run()
        label(app.button, 'Back to transactions').click().run()
        assert not app.exception
    journal,revision=load_journal(tmp_path)
    assert [e.kind for e in journal.securities[0].records] == ['buy','buy','sell']
    assert not journal.securities[0].active
    label(app.button,'Review against portfolio').click().run()
    assert any(e.label=='Apply history' for e in app.button)
    assert load_journal(tmp_path)[1] == revision  # Merely reviewing writes nothing.
    assert not app.exception
    assert balance_values(app, 'before') == ['10','€155.00','€15.50']
    assert balance_values(app, 'after') == ['10','€155.00','€15.50']
    assert not any('Starts at zero' in c.value for c in app.caption)
    entries, summary = expand_transactions(app, 3)
    assert entries.values.tolist() == [
        ['2024-01-02', 'Buy', '+10', '€10.00'],
        ['2024-02-01', 'Buy', '+5', '€20.00'],
        ['2024-03-01', 'Sell', '-5', '€22.00']]
    assert summary.columns.tolist() == ['Opening balance', 'Net change', 'Resulting balance']
    assert summary.values.tolist() == [['0', '+10', '10']]
    assert load_journal(tmp_path)[1] == revision
    label(app.button,'Apply history').click().run()
    assert not app.exception
    journal,_=load_journal(tmp_path)
    current=effective_holdings(read_snapshot(tmp_path/'holdings.csv').holdings,journal.securities).iloc[0]
    assert current.shares == 10 and current.acquisition_price == 15.5
    assert len(journal.securities[0].records) == 4  # Three trades plus the reviewed default zero boundary.
    label(app.button,'Review against portfolio').click().run()
    assert not any('zero shares beforehand' in e.label for e in app.checkbox)
    assert any(e.label=='Apply history' for e in app.button)


@pytest.mark.parametrize('kind', ['buy', 'sell'])
@pytest.mark.parametrize('explicit_fee', [False, True])
def test_manual_fee_defaults_follow_trade_and_explicit_details_survive_edits(tmp_path, kind, explicit_fee):
    from datetime import date
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.ledger.security_history import Charge
    fixture(tmp_path)
    app = launch(tmp_path)
    label(app.button, 'Other transaction').click().run()
    label(app.selectbox, 'Transaction').select(kind).run()
    if explicit_fee:
        label(app.text_input, 'Fee currency').set_value('GBP').run()
        label(app.date_input, 'Fee date').set_value(date(2024, 2, 5)).run()
    # Change both defaults after the fee widgets have already been created.
    label(app.date_input, 'Transaction date').set_value(date(2024, 2, 1)).run()
    label(app.text_input, 'Currency').set_value('USD').run()
    label(app.text_input, 'Quantity').set_value('1').run()
    label(app.text_input, 'Unit price').set_value('10').run()
    label(app.text_input, 'Fees (GBP)' if explicit_fee else 'Fees').set_value('1').run()
    assert not any('Holding after save' in m.value for m in app.markdown)
    assert not any('Holdings change only after' in c.value for c in app.caption)
    label(app.button, 'Save and review').click().run()
    assert not app.exception
    event = load_journal(tmp_path)[0].securities[0].records[-1]
    expected = Charge(D(1), 'GBP', '2024-02-05') if explicit_fee else Charge(D(1), 'USD')
    assert event.date == '2024-02-01' and event.currency == 'USD'
    assert event.charges == (expected,)

    open_transaction_editor(app, tmp_path)
    assert label(app.text_input, 'Fees (GBP)' if explicit_fee else 'Fees').value == '1'
    if explicit_fee:
        label(app.text_input, 'Fee currency').set_value('EUR').run()
        assert label(app.text_input, 'Fees (EUR)').value == '1'
        label(app.text_input, 'Fee currency').set_value('GBP').run()
    label(app.date_input, 'Transaction date').set_value(date(2024, 2, 2)).run()
    label(app.button, 'Save changes').click().run()
    assert not app.exception
    correction = load_journal(tmp_path)[0].securities[0].records[-1]
    assert correction.replaces == event.id and correction.date == '2024-02-02'
    assert correction.charges == (expected,)


def test_review_can_leave_portfolio_unchanged(tmp_path):
    fixture(tmp_path)
    app=launch(tmp_path)
    label(app.button,'Review against portfolio').click().run()
    label(app.button,'Back to transactions').click().run()
    assert not app.exception
    assert transaction_rows(tmp_path).Status.tolist()==['Applied']


def test_fee_confirmation_repairs_old_draft_without_changing_holding(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.ledger.security_history import Charge, effective_holdings
    (tmp_path/'holdings.csv').write_text('id,name,shares,acquisition_price,acquisition_currency\ninvented,Invented,10,10.5,EUR\n')
    event=E('old-buy','buy','2024-01-02',quantity=D(10),price=D(10),currency='EUR',charges=(Charge(D(5),'EUR'),))
    book=SecurityBook('position-0','invented',('10','10.5','EUR'),records=(event,))
    save_journal(tmp_path,Journal(version=2,securities=(book,)),None)
    app=launch(tmp_path)
    label(app.button,'Review against portfolio').click().run()
    assert not app.exception
    assert balance_values(app, 'after')==['10','Unknown','Unknown']
    assert balance_values(app, 'change') == ['', '', '']
    assert not label(app.button,'Apply history').disabled
    assert any(e.value.startswith('Cost unavailable · ') for e in app.caption)
    assert any(w.value == 'Units match · cost becomes unknown' for w in app.warning)
    assert not app.success
    assert label(app.text_input,'Fees (EUR)').value=='5'
    label(app.button,'Save fees').click().run()
    assert not app.exception
    saved,_=load_journal(tmp_path)
    assert not saved.securities[0].active
    assert saved.securities[0].records[0]==event
    assert saved.securities[0].records[-1].replaces==event.id
    assert balance_values(app, 'after')==['10','€105.00','€10.50']
    label(app.button,'Apply history').click().run()
    saved,_=load_journal(tmp_path)
    assert effective_holdings(read_snapshot(tmp_path/'holdings.csv').holdings,saved.securities).iloc[0].acquisition_price==10.5


def test_cost_only_change_has_no_quantity_warning(tmp_path):
    (tmp_path/'holdings.csv').write_text('id,name,shares,acquisition_price,acquisition_currency\ninvented,Invented,10,10,EUR\n')
    trade = E('buy', 'buy', '2024-01-02', quantity=D(10), price=D(12), currency='EUR', charges_known=True)
    book = SecurityBook('position-0', 'invented', ('10', '10', 'EUR'), records=(trade,))
    save_journal(tmp_path, Journal(version=2, securities=(book,)), None)
    app = launch(tmp_path)
    label(app.button, 'Review against portfolio').click().run()
    assert [''.join(cell.itertext()) for cell in balance_table(app).findall('.//tbody/tr/td')] == [
        '10', '€100.00 → €120.00 (+€20.00)', '€10.00 → €12.00 (+€2.00)']
    assert not any('Quantity mismatch' in w.value for w in app.warning)
    assert any(i.value == 'Units match · cost changes' for i in app.info)
    assert not app.success


def test_review_cash_names_and_one_explicit_apply_action(tmp_path):
    from portfolio_app.ledger.account_journal import Account, Event, load_journal, replay
    (tmp_path/'holdings.csv').write_text('id,name,shares,acquisition_price,acquisition_currency\ninvented,Invented,10,10,EUR\n')
    account='synthetic-internal-account-id'
    trade=E('buy','buy','2024-01-02',quantity=D(5),price=D(12),currency='EUR',charges_known=True)
    book=SecurityBook('position-0','invented',('10','10','EUR'),account_id=account,records=(trade,))
    journal=Journal(version=2,accounts=(Account(account,'Invented brokerage'),Account('other','Unrelated account')),
        events=(Event('cash','2024-01-01','cash_open',account,'EUR',D(1000)),
                Event('other-cash','2024-01-01','cash_open','other','EUR',D(200))),securities=(book,))
    save_journal(tmp_path,journal,None)
    app=launch(tmp_path)
    label(app.button,'Review against portfolio').click().run()
    assert not app.exception and not app.checkbox
    assert balance_values(app, 'after')==['5','€60.00','€12.00']
    cash=app.table[0].value
    assert cash.Account.tolist()==['Invented brokerage']
    assert cash['After applying'].tolist()==['940.00']
    label(app.button,'Apply history').click().run()
    assert not app.exception
    saved,_=load_journal(tmp_path)
    assert replay(saved).cash[account,'EUR']==940
    assert not saved.securities[0].reviews[-1].complete_from  # Applying needs no completeness declaration.
    assert read_snapshot(tmp_path/'holdings.csv').holdings.iloc[0].shares==10


def test_unknown_fees_stay_unknown_until_explicit_zero(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal
    (tmp_path/'holdings.csv').write_text('id,name,shares,acquisition_price,acquisition_currency\ninvented,Invented,1,10,EUR\n')
    app=launch(tmp_path)
    label(app.button,'Other transaction').click().run()
    label(app.text_input,'Quantity').set_value('1').run()
    label(app.text_input,'Unit price').set_value('10').run()
    label(app.button,'Save and review').click().run()
    assert not load_journal(tmp_path)[0].securities[0].records[0].charges_known
    assert any(h.value == 'Review against portfolio' for h in app.subheader)
    assert not label(app.button,'Apply history').disabled
    assert label(app.button,'Save fees').disabled
    label(app.text_input,'Fees (EUR)').set_value('0').run()
    label(app.button,'Save fees').click().run()
    assert not app.exception
    assert balance_values(app, 'after')==['1','€10.00','€10.00']
    assert not label(app.button,'Apply history').disabled


def test_gross_and_cash_total_entry_do_not_double_count_fees(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal
    for kind,mode,amount in [('buy','Trade value (excluding fees)','100'),
                             ('buy','Total paid (including fees)','105'),
                             ('sell','Trade value (excluding fees)','100'),
                             ('sell','Total received (after fees)','95')]:
        directory=tmp_path/(kind+str(amount));directory.mkdir()
        (directory/'holdings.csv').write_text('id,name,shares\ninvented,Invented,1\n')
        app=launch(directory)
        label(app.button,'Other transaction').click().run()
        label(app.selectbox,'Transaction').select(kind).run()
        label(app.text_input,'Quantity').set_value('10').run()
        label(app.selectbox,'Amount entry').select(mode).run()
        label(app.text_input,mode).set_value(amount).run()
        label(app.text_input,'Fees').set_value('5').run()
        label(app.button,'Save and review').click().run()
        assert not app.exception
        event=load_journal(directory)[0].securities[0].records[0]
        assert event.gross==100 and event.charges[0].amount==5 and event.charges_known


def test_review_can_supply_missing_historical_fx_before_activation(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal
    (tmp_path/'holdings.csv').write_text('id,name,shares,acquisition_price,acquisition_currency\ninvented,Invented,10,9,EUR\n')
    trade=E('buy','buy','2024-01-02',quantity=D(10),price=D(10),currency='USD',charges_known=True)
    book=SecurityBook('position-0','invented',('10','9','EUR'),records=(trade,))
    save_journal(tmp_path,Journal(version=2,securities=(book,)),None)
    app=launch(tmp_path)
    label(app.button,'Review against portfolio').click().run()
    assert not label(app.button,'Apply history').disabled
    assert balance_values(app, 'after')==['10','Unknown','Unknown']
    assert balance_values(app, 'change') == ['', '', '']
    label(app.text_input,'2024-01-02 · EUR per 1 USD').set_value('0.9').run()
    label(app.button,'Save exchange rate').click().run()
    assert not app.exception
    assert balance_values(app, 'after')==['10','€90.00','€9.00']
    assert not load_journal(tmp_path)[0].securities[0].active
    assert not label(app.button,'Apply history').disabled


def test_internal_boundary_is_not_a_selectable_transaction(tmp_path):
    from portfolio_app.ledger.history_commands import reconstruction_candidate
    from portfolio_app.ledger.account_journal import load_journal
    (tmp_path/'holdings.csv').write_text('id,name,shares,acquisition_price,acquisition_currency\ninvented,Invented,2,10,EUR\n')
    trades=(E('a','buy','2024-01-02',quantity=D(1),price=D(10),currency='EUR',charges_known=True),
            E('b','buy','2024-02-02',quantity=D(1),price=D(10),currency='EUR',charges_known=True))
    book=SecurityBook('position-0','invented',('2','10','EUR'),records=trades)
    book=reconstruction_candidate(book,('a','b'),starts_at_zero=True)
    save_journal(tmp_path,Journal(version=2,securities=(book,)),None)
    app=launch(tmp_path)
    assert len(transaction_rows(tmp_path))==2
    label(app.button,'Review against portfolio').click().run()
    edit_selection(app)
    assert app.dataframe[0].value.Include.tolist() == [True, True]
    label(app.button, 'Review against portfolio').click().run()
    label(app.button,'Apply history').click().run()
    assert not app.exception
    assert len(load_journal(tmp_path)[0].securities[0].records)==3


def test_direct_editor_preserves_precision_and_retains_original(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.ledger.security_history import Charge
    (tmp_path/'holdings.csv').write_text('id,name,shares,acquisition_price,acquisition_currency\ninvented,Invented,10,10,EUR\n')
    trade=E('a','buy','2024-01-02',quantity=D(10),amount=D('1326.999906'),currency='EUR',charges=(Charge(D(1),'EUR'),),charges_known=True)
    book=SecurityBook('position-0','invented',('10','10','EUR'),records=(trade,))
    save_journal(tmp_path,Journal(version=2,securities=(book,)),None)
    app=launch(tmp_path)
    assert transaction_rows(tmp_path)['Trade value'].tolist()==['1326.999906 EUR']
    assert transaction_rows(tmp_path).Charges.tolist()==['Fee 1.00 EUR']
    open_transaction_editor(app, tmp_path)
    assert not app.exception
    assert label(app.text_input,'Trade value (excluding fees)').value=='1326.999906'
    before=load_journal(tmp_path)[1]
    label(app.button,'Save changes').click().run()
    assert load_journal(tmp_path)[1]==before
    open_transaction_editor(app, tmp_path)
    label(app.text_input,'Trade value (excluding fees)').set_value('1426.999906').run()
    label(app.button,'Save changes').click().run()
    assert not app.exception
    saved=load_journal(tmp_path)[0].securities[0]
    assert saved.records[0]==trade and saved.records[-1].amount==D('1426.999906')
    assert not saved.active
    assert len(transaction_rows(tmp_path))==1
    assert transaction_rows(tmp_path)['Trade value'].tolist()==['1426.999906 EUR']
    open_transaction_editor(app, tmp_path)
    assert label(app.text_input,'Trade value (excluding fees)').value=='1426.999906'
    label(app.text_input,'Trade value (excluding fees)').set_value('42').run()
    label(app.button,'Cancel').click().run()
    assert len(load_journal(tmp_path)[0].securities[0].records)==2


def test_trade_editor_names_account_and_reviews_only_the_saved_record(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal

    (tmp_path/'holdings.csv').write_text(
        'position_key,id,name,account,shares,acquisition_price,acquisition_currency\n'
        'first,asset,Invented share,Account A,2,10,EUR\n'
        'second,asset,Invented share,Account B,2,10,EUR\n')
    opening = E('opening', 'opening', '2024-01-01', quantity=D(2), amount=D(20), currency='EUR')
    trade = E('buy', 'buy', '2024-01-02', quantity=D(1), price=D(10), currency='EUR', charges_known=True)
    book = SecurityBook('first', 'asset', ('2', '10', 'EUR'), records=(opening, trade),
                        active_ids=('opening', 'buy'))
    save_journal(tmp_path, Journal(version=2, securities=(book,)), None)
    revision = load_journal(tmp_path)[1]
    app = launch(tmp_path)
    open_transaction_editor(app, tmp_path)
    assert any('Invented share · Account A' in item.value for item in app.caption)
    guidance = ' '.join(item.value for item in app.markdown)
    assert 'Other transaction' in guidance and 'Cash settles later' in guidance and 'Order within date' in guidance
    label(app.text_input, 'Quantity').set_value('9').run()
    label(app.button, 'Review removal').click().run()
    assert not app.exception
    reviewed = next(item.value for item in app.dataframe if 'Transaction' in item.value)
    assert reviewed[['Holding', 'Shares']].values.tolist() == [['Invented share · Account A', '1']]
    assert balance_table(app).find('.//tbody/tr/th').text == 'Invented share · Account A'
    label(app.button, 'Keep transactions').click().run()
    assert load_journal(tmp_path)[1] == revision


def test_transfer_entry_uses_holding_names_and_preserves_destination_identity(tmp_path):
    fixture(tmp_path)
    with (tmp_path/'holdings.csv').open('a') as handle:
        handle.write('invented,Invented,0,0,EUR\n')
    app = launch(tmp_path)
    label(app.button, 'Other transaction').click().run()
    label(app.selectbox, 'Transaction').set_value('transfer').run()
    destination = label(app.selectbox, 'Receiving holding')
    assert len(destination.options) == 1 and 'Invented' in destination.options[0]
    assert not any('position ID' in field.label for field in app.text_input)
    destination.set_value('position-1').run()
    label(app.text_input, 'Quantity').set_value('1').run()
    label(app.text_input, 'Fee').set_value('0').run()
    label(app.button, 'Save transaction').click().run()
    assert not app.exception
    from portfolio_app.ledger.account_journal import load_journal
    event = load_journal(tmp_path)[0].securities[0].records[-1]
    assert event.kind == 'transfer' and event.other_position_id == 'position-1'


def test_prepared_history_reuses_results_and_invalidates_financial_inputs(tmp_path, monkeypatch):
    from dataclasses import replace
    from test_history_view import fixture as chart_fixture
    import portfolio_app.performance.history_view as charts
    import portfolio_app.interface.shared.input_cache as cache
    from portfolio_app.interface.views.history.history_ui import prepared_history_view
    monkeypatch.setattr(cache.st, 'session_state', {})
    journal, scope, store = chart_fixture()
    calls = []
    calculate = charts.history_view
    def counted(*args, **kwargs):
        calls.append(True)
        return calculate(*args, **kwargs)
    monkeypatch.setattr(charts, 'history_view', counted)
    def view(journal=journal, scope=scope, store=store, revision='first', **kw):
        return prepared_history_view(tmp_path, journal, scope, store, revision, 'All', **kw)
    first = view()
    assert view() == first and len(calls) == 1
    first.points[-1]['Value'] = -1
    assert view().points[-1]['Value'] != -1  # Caller cannot mutate the cached chart.
    corrected = replace(store, observations=(*store.observations[:-1], replace(store.observations[-1], amount=D(20))))
    assert view(store=corrected, revision='corrected').result.ending_value == 200
    unreviewed = replace(corrected, reviews=())
    assert view(store=unreviewed, revision='unreviewed').result.money_weighted is not None
    book = replace(journal.securities[0], active_ids=())
    changed = replace(journal, securities=(book,))
    assert view(journal=changed).result.ending_value != view().result.ending_value
    assert view(target='USD').result.ending_value is None
    assert view(scope=HistoryScope(('missing',))).result.ending_value is None


def test_summary_cache_does_not_replace_chart_cache(tmp_path, monkeypatch):
    from portfolio_app.interface.shared import input_cache
    from portfolio_app.interface.views.history.history_ui import prepared_history_view
    from test_history_view import fixture
    monkeypatch.setattr(input_cache.st, 'session_state', {})
    journal, scope, store = fixture()
    chart = prepared_history_view(tmp_path, journal, scope, store, 'synthetic')
    summary = prepared_history_view(tmp_path, journal, scope, store, 'synthetic', include_points=False)
    assert summary == replace(chart, points=())
    assert prepared_history_view(tmp_path, journal, scope, store, 'synthetic') == chart


def test_twr_only_summary_cache_cannot_replace_annualized_results(tmp_path, monkeypatch):
    from portfolio_app.interface.shared import input_cache; from portfolio_app.performance import personal_performance
    from portfolio_app.interface.views.history.history_ui import prepared_history_view
    from test_history_view import fixture
    monkeypatch.setattr(input_cache.st, 'session_state', {})
    journal, scope, store = fixture()
    calls = []
    original = personal_performance.xirr
    def counted(*args, **kwargs):
        calls.append(True)
        return original(*args, **kwargs)
    monkeypatch.setattr(personal_performance, 'xirr', counted)
    def view(annualized):
        return prepared_history_view(tmp_path, journal, scope, store, 'synthetic', 'All',
                                     include_points=False, annualized=annualized)
    twr = view(False)
    assert not calls and twr.all_result.money_weighted is None
    annualized = view(True)
    assert len(calls) == 1 and annualized.all_result.money_weighted is not None
    assert annualized.all_result.time_weighted == twr.all_result.time_weighted
    assert annualized.all_result.time_weighted_reasons == twr.all_result.time_weighted_reasons
    assert view(False) == twr and view(True) == annualized
    assert len(calls) == 1


def test_direct_editor_keeps_concurrent_revision_guard(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal
    fixture(tmp_path)
    app = launch(tmp_path)
    open_transaction_editor(app, tmp_path)
    label(app.text_input, 'Quantity').set_value('11').run()
    journal, revision = load_journal(tmp_path)
    other = E('other', 'buy', '2024-02-01', quantity=1, price=10, currency='EUR')
    changed = replace(journal, securities=(replace(journal.securities[0], records=(*journal.securities[0].records, other)),))
    save_journal(tmp_path, changed, revision)
    label(app.button, 'Save changes').click().run()
    assert not app.exception
    assert any('History or holdings changed' in error.value for error in app.error)
    assert label(app.text_input, 'Quantity').value == '11'
    assert load_journal(tmp_path)[0] == changed


def test_automatic_history_consumes_prepared_summary_and_rebuilds_on_new_evidence(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import portfolio_app.interface.views.history.history_ui as ui
    import portfolio_app.performance.gain_accounting as gains
    import portfolio_app.performance.personal_history_refresh as refresh
    fixture(tmp_path)
    calls, rendered = [], []
    original = gains.summarize_known_gain
    def counted(*args, **kwargs):
        if kwargs.get('current_values') is not None:
            calls.append(True)
        return original(*args, **kwargs)
    monkeypatch.setattr(gains, 'summarize_known_gain', counted)
    monkeypatch.setattr(refresh.refresher, 'request', lambda *args: SimpleNamespace(pending=False))
    monkeypatch.setattr(ui, '_render_history_results', lambda *args, **kwargs: rendered.append(kwargs['prepared']))
    monkeypatch.setattr(ui, '_history_inputs', lambda *args: None)
    app = AppTest.from_string(f'''
from pathlib import Path
from dataclasses import replace
import pandas as pd
import streamlit as st
from portfolio_app.portfolio.allocation import Allocation, Bucket
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.interface.views.history.history_ui import prepare_portfolio_history, render_portfolio_history
from portfolio_app.performance.history_observations import save_observations
root = Path({str(tmp_path)!r})
holdings = read_snapshot(root / 'holdings.csv').holdings.assign(bucket_id='core')
current = holdings.assign(current_value_reporting=120, unrealized_gain_reporting=20)
prepared = prepare_portfolio_history(root, holdings, config=Allocation((Bucket('core', 'Core'),)),
    displayed=current, current_valued=current)
render_portfolio_history(root, prepared, automatic=True)
# Simulate an actual revision arriving from the background worker between
# page preparation and fragment rendering; old facts must not survive it.
store = prepared['observations']
changed = replace(store, observations=(*store.observations[:-1], replace(store.observations[-1], amount=15)))
save_observations(root, changed, prepared['revision'])
render_portfolio_history(root, prepared, automatic=True)
''').run()
    assert not app.exception
    assert len(calls) == 2  # One initial summary; one after the observation revision.
    assert len(rendered) == 2
    assert rendered[0]['view'].all_known.value == 120
    assert rendered[1]['view'].all_known.value == 150
    assert rendered[0]['calculation'] is not rendered[1]['calculation']


def test_interval_switches_reuse_ledgers_and_previous_points(tmp_path, monkeypatch):
    from datetime import date
    from test_history_view import fixture as chart_fixture
    import portfolio_app.interface.views.history.history_ui as ui
    import portfolio_app.performance.history_view as charts
    import portfolio_app.performance.personal_performance as performance
    import portfolio_app.interface.shared.input_cache as cache
    monkeypatch.setattr(cache.st, 'session_state', {})
    class FixedDate(date):
        @classmethod
        def today(cls): return cls(2024, 6, 16)
    monkeypatch.setattr(ui, 'date', FixedDate)
    journal, scope, store = chart_fixture()
    calls, replays = [], []
    # Observe cache misses at the calculation itself, including calls from other views.
    calculate, replay = performance._calculate_history, performance.replay_securities
    def counted(*args, **kwargs):
        calls.append((args[3], args[4], kwargs.get('annualized', True)))
        return calculate(*args, **kwargs)
    def replayed(*args, **kwargs):
        replays.append(kwargs.get('as_of'))
        return replay(*args, **kwargs)
    monkeypatch.setattr(performance, '_calculate_history', counted)
    monkeypatch.setattr(performance, 'replay_securities', replayed)
    def view(period): return ui.prepared_history_view(tmp_path, journal, scope, store, 'synthetic', period)
    all_view = view('All')
    before_replays, before_calls = len(replays), len(calls)
    month = view('1M')
    assert len(replays) == before_replays  # Range changes never reconstruct the same ledger state.
    assert len(calls) == before_calls + 1  # Only the new interval; hover points share one sequence.
    assert view('All') == all_view
    assert len(calls) == before_calls + 1
    assert month == charts.history_view(journal, scope, store, '1M', today=FixedDate.today(), period_annualized=False)


def test_reused_context_expires_for_workspace_currency_date_and_evidence(tmp_path, monkeypatch):
    from datetime import date
    from test_history_view import fixture as chart_fixture
    import portfolio_app.interface.views.history.history_ui as ui
    import portfolio_app.interface.shared.input_cache as cache
    monkeypatch.setattr(cache.st, 'session_state', {})
    journal, scope, store = chart_fixture()
    def context(directory=tmp_path, journal=journal, revision='synthetic', target='EUR'):
        return ui.prepared_history_calculation(directory, journal, store, revision, target=target)
    first = context()
    assert context() is first
    assert context(directory=tmp_path/'other-workspace') is not first
    first = context()
    assert context(target='USD') is not first
    first = context()
    assert context(revision='changed-observations') is not first
    first = context()
    changed = replace(journal, securities=(replace(journal.securities[0], active_ids=()),))
    assert context(journal=changed) is not first
    first = context()
    class Tomorrow(date):
        @classmethod
        def today(cls): return date.today().fromordinal(date.today().toordinal()+1)
    monkeypatch.setattr(ui, 'date', Tomorrow)
    assert context() is not first


def test_apply_uses_the_comparison_visible_before_the_click(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal

    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,shares,acquisition_price,acquisition_currency\ninvented,Invented,10,10,EUR\n')
    app = launch(tmp_path)
    open_initial_position(app)
    label(app.button, 'Save and review').click().run()
    draft, revision = load_journal(tmp_path)
    assert any(h.value == 'Review against portfolio' for h in app.subheader)
    assert balance_values(app, 'after')[0] == '10'

    # A second writer changes the source after the user has seen the comparison.
    path.write_text(path.read_text().replace('Invented,10,', 'Invented,15,'))
    label(app.button, 'Apply history').click().run()
    assert not app.exception
    assert load_journal(tmp_path) == (draft, revision)

    # After seeing the new balance the user can accept the original ten units.
    label(app.button, 'Apply history').click().run()
    assert not app.exception
    accepted = load_journal(tmp_path)[0].securities[0]
    assert accepted.active and D(accepted.source_summary[0]) == 15
    assert accepted.records[0].quantity == 10


@pytest.mark.parametrize('before,after,change', [
    ('0.10000000001', '0.10000000002', ''),
    ('0.0000005', '0.000000501', '(+0.000000001)'),
])
def test_history_review_displays_distinct_small_quantities(tmp_path, before, after, change):
    from portfolio_app.ledger.history_commands import book_for
    path = tmp_path / 'holdings.csv'
    path.write_text(f'position_key,id,name,shares,acquisition_price,acquisition_currency\np,a,Invented,{before},1,EUR\n')
    row = read_snapshot(path).holdings.iloc[0]
    opening = E('opening', 'opening', '2024-01-01', quantity=D(after), amount=1, currency='EUR')
    book = replace(book_for(Journal(), row), records=(opening,))
    save_journal(tmp_path, Journal(version=5, securities=(book,)), None)
    app = launch(tmp_path)
    label(app.button, 'Review against portfolio').click().run()
    assert not app.exception
    assert balance_values(app, 'before')[0] == before and balance_values(app, 'after')[0] == after
    assert balance_values(app, 'change')[0] == change
    assert any('Quantity mismatch' in w.value for w in app.warning) == bool(change)


def test_apply_waits_for_the_selected_similar_transactions_to_be_displayed(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal

    (tmp_path/'holdings.csv').write_text('id,name,shares,acquisition_price,acquisition_currency\ninvented,Invented,2,10,EUR\n')
    first = E('one', 'buy', '2024-01-05', quantity=D(1), price=D(10), currency='EUR', charges_known=True)
    second = replace(first, id='two', sequence=1)
    book = SecurityBook('position-0', 'invented', ('2', '10', 'EUR'), records=(first, second))
    save_journal(tmp_path, Journal(version=5, securities=(book,)), None)
    app = launch(tmp_path)
    label(app.button, 'Review against portfolio').click().run()
    old_apply = label(app.button, 'Apply history').proto.id
    edit_selection(app, omitted=(1,))
    next(item for item in app.checkbox if item.label.startswith('Remember entry 2')).check().run()
    assert not any(b.label.startswith('Apply history') for b in app.button)
    label(app.button, 'Review against portfolio').click().run()
    assert balance_values(app, 'after')[0] == '1'
    assert label(app.button, 'Apply history').proto.id != old_apply
    assert not load_journal(tmp_path)[0].securities[0].active
    label(app.button, 'Apply history').click().run()
    saved = load_journal(tmp_path)[0].securities[0]
    assert 'one' in saved.active_ids and 'two' not in saved.active_ids


def test_deferring_opening_correction_keeps_accepted_balance_and_prior_removal(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal

    fixture(tmp_path)
    journal, revision = load_journal(tmp_path)
    book, = journal.securities
    opening, = book.records
    corrected = replace(opening, id='revised', quantity=D(20), amount=D(200), replaces=opening.id)
    purchase = E('purchase', 'buy', '2024-06-01', quantity=D(1), price=D(10), currency='EUR', charges_known=True)
    removed = replace(purchase, id='removed-purchase')
    void = E('removal', 'void', removed.date, replaces=removed.id)
    revised = replace(book, records=(*book.records, corrected, purchase, removed, void),
                      active_ids=(opening.id, void.id))
    save_journal(tmp_path, replace(journal, version=5, securities=(revised,)), revision)
    app = launch(tmp_path)
    label(app.button, 'Review against portfolio').click().run()
    edit_selection(app, omitted=(0,))
    label(app.button, 'Review against portfolio').click().run()
    assert balance_values(app, 'after')[0] == '11'
    entries, summary = expand_transactions(app, 1)
    assert entries.Shares.tolist() == ['+1']
    assert summary.columns[0] == 'Opening balance · 2024-01-01'
    assert summary.values.tolist() == [['10', '+1', '11']]
    label(app.button, 'Apply history').click().run()
    saved, = load_journal(tmp_path)[0].securities
    assert set(saved.active_ids) == {opening.id, purchase.id, void.id}


def test_save_only_duplicate_decisions_preserves_existing_balance(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.ledger.security_history import current_records

    holdings = tmp_path/'holdings.csv'
    holdings.write_text('position_key,id,name,shares,instrument_type\nposition-0,invented,Invented,2,equity\n')
    before = holdings.read_bytes()
    first = E('one', 'buy', '2024-01-05', quantity=D(1), price=D(10), currency='EUR', charges_known=True)
    book = SecurityBook('position-0', 'invented', ('2', '', ''), records=(first, replace(first, id='two', sequence=1)))
    save_journal(tmp_path, Journal(version=5, securities=(book,)), None)
    app = launch(tmp_path)
    label(app.button, 'Review against portfolio').click().run()
    edit_selection(app, omitted=(0, 1))
    next(item for item in app.checkbox if item.label.startswith('Remember entry 2')).check().run()
    label(app.button, 'Save exclusions').click().run()
    saved, = load_journal(tmp_path)[0].securities
    assert not app.exception and not saved.active and holdings.read_bytes() == before
    assert [event.id for event in current_records(saved)] == ['one']


@pytest.mark.parametrize('kind,value_label', [('buy', 'Unit price'), ('reward', 'Monetary value')])
def test_invalid_transaction_retains_inputs_and_can_be_corrected_or_cancelled(tmp_path, kind, value_label):
    from portfolio_app.ledger.account_journal import load_journal
    fixture(tmp_path)
    original_revision = load_journal(tmp_path)[1]
    app = launch(tmp_path)
    label(app.button, 'Other transaction').click().run()
    label(app.selectbox, 'Transaction').select(kind).run()
    label(app.text_input, 'Quantity').set_value('1').run()
    label(app.text_input, value_label).set_value('123.45').run()
    label(app.text_input, 'Quantity').set_value('oops').run()
    assert label(app.text_input, value_label).value == '123.45'
    assert any('Quantity' in item.value for item in app.caption)
    label(app.button, 'Save and review' if kind == 'buy' else 'Save transaction').click().run()
    assert any('Quantity' in item.value for item in app.error)
    assert load_journal(tmp_path)[1] == original_revision
    label(app.text_input, 'Quantity').set_value('2').run()
    label(app.button, 'Save and review' if kind == 'buy' else 'Save transaction').click().run()
    journal, saved_revision = load_journal(tmp_path)
    record = journal.securities[0].records[-1]
    assert record.quantity == D(2)
    assert (record.price if kind == 'buy' else record.valuation_amount) == D('123.45')

    open_transaction_editor(app, tmp_path)
    label(app.text_input, value_label).set_value('77').run()
    label(app.text_input, 'Quantity').set_value('oops').run()
    label(app.button, 'Save changes').click().run()
    assert any('Quantity' in item.value for item in app.error)
    assert label(app.text_input, value_label).value == '77'
    label(app.button, 'Cancel').click().run()
    assert not app.exception
    assert label(app.button, 'Other transaction')
    assert load_journal(tmp_path)[1] == saved_revision


def test_transaction_details_keep_csv_reference_after_manual_corrections(tmp_path):
    from portfolio_app.ingestion.csv_transaction_imports import prepare_import
    from portfolio_app.ingestion.transaction_csv import read_csv
    from portfolio_app.ledger.history_commands import correct_transaction, replace_book
    from portfolio_app.ledger.account_journal import load_journal
    fixture(tmp_path)
    holdings = read_snapshot(tmp_path/'holdings.csv').holdings
    journal, revision = load_journal(tmp_path)
    rows = read_csv('reference,date,type,asset,quantity,amount,currency\n'
                    'BROKER-42,2024-02-02,buy,Invented,1,9,USD\n')
    applied = prepare_import(journal, holdings, rows, {('Portfolio', 'Invented'): holdings.iloc[0].position_id},
                             selected_ids=[rows[0].identity], starts_at_zero=True).journal
    book = correct_transaction(applied.securities[0], rows[0].identity, note='First edit')
    book = correct_transaction(book, book.records[-1].id, note='Second edit')
    save_journal(tmp_path, replace_book(applied, book), revision)
    app = launch(tmp_path)
    assert not app.exception
    assert not any('Source' in table.value.columns for table in app.dataframe)
    assert label(app.button, 'Review against portfolio').proto.type == 'primary'
    open_transaction_editor(app, tmp_path)
    assert not app.exception
    assert label(app.text_input, 'Note').value == 'Second edit'
    assert any('CSV reference · BROKER-42' in item.value for item in app.text)
    from portfolio_app.interface.views.history.history_ui import _key
    app.session_state[_key(tmp_path, book.position_id)+'edit_record'] = 'opening'
    app.run()
    assert not any('BROKER-42' in item.value for item in app.text)


def test_balance_replacement_requires_review_and_explicit_application(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.ledger.security_history import replay_securities
    fixture(tmp_path)
    original, revision = load_journal(tmp_path)
    app = launch(tmp_path, editing_position=True)
    label(app.button, 'Replace balance').click().run()
    label(app.text_input, 'Total quantity').set_value('').run()
    assert not any(b.label == 'Review replacement' for b in app.button)
    label(app.text_input, 'Total quantity').set_value('12')
    label(app.text_input, 'Total acquisition cost').set_value('144').run()
    label(app.button, 'Review replacement').click().run()
    assert not app.exception and not app.error
    assert balance_values(app, 'after') == ['12', '€144.00', '€12.00']
    assert not any('Quantity mismatch' in w.value for w in app.warning)
    label(app.button, 'Keep portfolio unchanged').click().run()
    assert load_journal(tmp_path)[1] == revision
    label(app.button, 'Replace balance').click().run()
    assert label(app.text_input, 'Total quantity').value == '10'
    assert not any(button.label == 'Apply replacement' for button in app.button)
    label(app.text_input, 'Total quantity').set_value('12')
    label(app.text_input, 'Total acquisition cost').set_value('144').run()
    label(app.button, 'Review replacement').click().run()
    label(app.button, 'Apply replacement').click().run()
    assert not app.exception and not app.error
    book, = load_journal(tmp_path)[0].securities
    assert book.records[:-1] == original.securities[0].records
    assert replay_securities((book,)).positions[book.position_id].quantity == 12
    assert list(transaction_rows(tmp_path).Transaction) == ['Opening position', 'Balance checkpoint']


def test_distribution_gross_net_and_charge_evidence():
    from dataclasses import replace
    from decimal import Decimal as D
    from portfolio_app.ledger.security_history import Charge, SecurityBook, SecurityEvent
    from portfolio_app.interface.views.history.history_ui import _transaction_table
    distribution = SecurityEvent('payout', 'distribution', '2026-03-16', amount=D(18), currency='EUR',
        charges=(Charge(D('1.50'), 'EUR'), Charge(D('2.25'), 'EUR', kind='tax')), charges_known=True)
    book = SecurityBook('position', 'instrument', ('1', '10', 'EUR'))
    def row(event):
        return _transaction_table([event], book).iloc[0]
    single = row(distribution)
    assert single['Trade value'] == 'Gross 18.00 EUR · Net 14.25 EUR'
    assert single['Charges'] == 'Fee 1.50 EUR / Tax 2.25 EUR'
    alternatives = (
        (replace(distribution, charges_known=False), 'Additional charges unknown'),
        (replace(distribution, charges=(Charge(None, 'USD'),)), 'Fee Unknown USD'),
        (replace(distribution, charges=(Charge(D(1), 'EUR', external=True),)), 'paid externally'),
        (replace(distribution, charges=(Charge(D(1), 'USD', '2026-03-17'),)), 'Fee 1.00 USD · 2026-03-17'),
        (replace(distribution, value_date='2026-03-17'), 'Tax 2.25 EUR'))
    for event, evidence in alternatives:
        result = row(event)
        assert result['Trade value'] == 'Gross 18.00 EUR'
        assert evidence in result['Charges']


def test_transaction_evidence_keeps_subcent_recorded_amounts():
    from portfolio_app.interface.views.history.history_ui import _transaction_table
    from portfolio_app.ledger.security_history import Charge

    events = (E('buy', 'buy', '2025-03-03', quantity=D('1.23456789'), amount=D('99.0080'), currency='EUR',
                charges=(Charge(D('.1250'), 'EUR'), Charge(D('.0300'), 'USD')), charges_known=True),
              E('gross', 'buy', '2025-03-04', quantity=D('.2'), price=D('2.015'), currency='EUR', charges_known=True),
              E('income', 'distribution', '2025-03-05', amount=D('1.5550'), currency='GBP',
                charges=(Charge(D('.005'), 'GBP'),), charges_known=True),
              E('pending', 'buy', '2025-03-06', quantity=D(1), currency='EUR'))
    book = SecurityBook('position-0', 'invented', ('0','',''), records=events, active_ids=tuple(e.id for e in events))
    table = _transaction_table(events, book)
    assert table['Shares'][0] == '1.23456789'
    assert list(table['Trade value']) == ['99.008 EUR', '0.40 EUR', 'Gross 1.555 GBP · Net 1.55 GBP', 'Unknown']
    assert list(table['Charges']) == ['Fee 0.125 EUR / Fee 0.03 USD', '0.00 EUR', 'Fee 0.005 GBP', 'Unknown']


def test_transaction_list_summarizes_only_confirmed_zero_charges():
    from dataclasses import replace
    from portfolio_app.interface.views.history.history_ui import _recorded_charges, _transaction_table
    from portfolio_app.ledger.security_history import AssetCharge, Charge

    trade = E('trade', 'sell', '2025-03-03', quantity=D(1), price=D(10), currency='EUR', charges_known=True)
    fee = Charge(D(0), 'EUR', '2025-03-04')
    tax = Charge(D(0), 'EUR', kind='tax')
    dated = replace(trade, charges=(fee,))
    events = [trade, dated, replace(trade, charges=(fee, tax)),
              replace(dated, charges_known=False),
              replace(dated, asset_charges=(AssetCharge('invented-payer', D('.25')),))]
    book = SecurityBook('position', 'instrument', ('1', '10', 'EUR'))
    assert list(_transaction_table(events, book)['Charges']) == [
        '0.00 EUR', '0.00 EUR', '0.00 EUR',
        'Fee 0.00 EUR · 2025-03-04 / Additional charges unknown',
        'Fee 0.00 EUR · 2025-03-04 / Fee 0.25 asset units',
    ]
    assert _recorded_charges(dated) == 'Fee 0.00 EUR · 2025-03-04'


def test_starting_balance_detour_restores_selection_and_does_not_apply(tmp_path):
    from datetime import date
    from portfolio_app.ledger.account_journal import Account, load_journal

    (tmp_path/'holdings.csv').write_text('id,name,shares,acquisition_price,acquisition_currency\ninvented,Invented,2,10,EUR\n')
    trades = tuple(E(key, 'buy', day, quantity=D(1), price=D(10), currency='EUR', charges_known=True)
                   for key, day in [('a', '2024-01-02'), ('b', '2024-02-02')])
    book = SecurityBook('position-0', 'invented', ('2','10','EUR'), records=trades)
    save_journal(tmp_path, Journal(version=2, accounts=(Account('cash', 'Invented cash'),), securities=(book,)), None)
    app = launch(tmp_path)
    label(app.button, 'Review against portfolio').click().run()
    edit_selection(app, omitted=(1,))
    label(app.selectbox, 'Linked cash account').set_value('cash').run()
    label(app.button, 'Edit transactions, starting lots and fees').click().run()
    assert not app.exception
    assert not any(b.label.startswith('Apply history') for b in app.button)
    label(app.button, 'Back to review').click().run()
    assert app.dataframe[0].value.Date.tolist() == ['2024-01-02', '2024-02-02']
    assert app.dataframe[0].value.Include.tolist() == [True, False]
    assert label(app.selectbox, 'Linked cash account').value == 'cash'
    label(app.button, 'Record opening position').click().run()
    label(app.button, 'Back to review').click().run()
    assert app.dataframe[0].value.Date.tolist() == ['2024-01-02', '2024-02-02']
    assert app.dataframe[0].value.Include.tolist() == [True, False]
    assert label(app.selectbox, 'Linked cash account').value == 'cash'
    assert len(load_journal(tmp_path)[0].securities[0].records) == 2
    label(app.button, 'Record opening position').click().run()
    label(app.date_input, 'Balance date').set_value(date(2024, 1, 1)).run()
    label(app.button, 'Save and review').click().run()
    assert not app.exception
    saved = load_journal(tmp_path)[0].securities[0]
    opening, = (event for event in saved.records if event.kind == 'opening')
    assert app.dataframe[0].value.Include.tolist() == [True, False, True]
    assert label(app.selectbox, 'Linked cash account').value == 'cash'
    assert not saved.account_id and not saved.active


def test_detour_rechecks_new_records_and_missing_cash_destination(tmp_path):
    from portfolio_app.ledger.account_journal import Account, load_journal

    (tmp_path/'holdings.csv').write_text('id,name,shares\ninvented,Invented,2\n')
    trade = E('first', 'buy', '2024-01-02', quantity=D(1), price=D(10), currency='EUR', charges_known=True)
    book = SecurityBook('position-0', 'invented', ('2','',''), records=(trade,))
    save_journal(tmp_path, Journal(version=2, accounts=(Account('old', 'Invented cash'),), securities=(book,)), None)
    app = launch(tmp_path)
    label(app.button, 'Review against portfolio').click().run()
    edit_selection(app, omitted=(0,))
    label(app.selectbox, 'Linked cash account').set_value('old').run()
    label(app.button, 'Record opening position').click().run()
    journal, revision = load_journal(tmp_path)
    later = replace(trade, id='new', date='2024-02-02')
    save_journal(tmp_path, replace(journal, accounts=(), securities=(replace(book, records=(trade, later)),)), revision)
    label(app.button, 'Back to review').click().run()
    assert not app.exception
    assert app.dataframe[0].value.Include.tolist() == [False, True]
    cash = label(app.selectbox, 'Linked cash account')
    assert cash.value is None and not any(b.label.startswith('Apply history') for b in app.button)
    cash.set_value('').run()
    label(app.button, 'Review against portfolio').click().run()
    assert not label(app.button, 'Apply history').disabled


def test_advanced_review_applies_the_selection_carried_from_the_holding(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.ledger.security_history import replay_securities

    fixture(tmp_path)
    journal, revision = load_journal(tmp_path)
    book, = journal.securities
    pending = E('pending', 'buy', '2024-02-01', quantity=D(1), price=D(10), currency='EUR', charges_known=True)
    save_journal(tmp_path, replace(journal, securities=(replace(book, records=(*book.records, pending)),)), revision)
    app = launch(tmp_path)
    label(app.button, 'Review against portfolio').click().run()
    edit_selection(app, omitted=(0,))
    label(app.button, 'Edit transactions, starting lots and fees').click().run()
    grid = app.dataframe[0].value
    assert grid.loc[grid.Use, 'record'].tolist() == [pending.id]
    assert load_journal(tmp_path)[0].securities[0].active_ids == book.active_ids
    label(app.button, 'Review history').click().run()
    label(app.button, 'Apply history').click().run()
    assert not app.exception
    saved, = load_journal(tmp_path)[0].securities
    active = [event for event in saved.records if event.id in saved.active_ids]
    assert {event.id for event in active if event.source != 'confirmed_zero_start'} == {pending.id}
    assert replay_securities((saved,)).positions[saved.position_id].quantity == 1


def test_german_opening_position_and_balance_replacement(tmp_path):
    import json
    from portfolio_app.localization import PresentationPreferences
    from portfolio_app.ledger.account_journal import load_journal

    fixture(tmp_path)
    app = launch(tmp_path, editing_position=True)
    app.session_state['app_presentation'] = PresentationPreferences('de', 'de-DE')
    app.run()
    table = next(item for item in app.get('bidi_component') if item.proto.component_name == 'portfolio_transaction_list')
    assert json.loads(table.proto.json)['rows'][0]['cells'][1] == 'Einbuchung (Anfangsbestand)'
    label(app.button, 'Bestand ersetzen').click().run()
    label(app.text_input, 'Gesamtmenge').set_value('11').run()
    label(app.button, 'Ersatzbestand prüfen').click().run()
    label(app.button, 'Ersatzbestand übernehmen').click().run()
    assert not app.exception and not app.error
    assert load_journal(tmp_path)[0].securities[0].records[-1].quantity == 11


def test_breakdown_excludes_unselected_trades_and_warns_about_omitted_opening(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal
    (tmp_path/'holdings.csv').write_text('id,name,shares,acquisition_price,acquisition_currency\n'
                                        'fund,Invented fund,1500,100,EUR\n')
    opening = E('open', 'opening', '2024-01-01', quantity=D(1000), amount=D(94000), currency='EUR')
    buy = E('buy', 'buy', '2024-02-01', quantity=D(500), price=D(112), currency='EUR', charges_known=True)
    other = replace(buy, id='other', date='2024-03-01', quantity=D(123))
    book = SecurityBook('position-0', 'fund', ('1500','100','EUR'), records=(opening, other, buy))
    save_journal(tmp_path, Journal(version=5, securities=(book,)), None)
    original = load_journal(tmp_path)
    app = launch(tmp_path)
    label(app.button, 'Review against portfolio').click().run()
    edit_selection(app, omitted=(1,))
    label(app.button, 'Review against portfolio').click().run()
    entries, summary = expand_transactions(app, 1)
    assert entries.values.tolist() == [['2024-02-01', 'Buy', '+500', '€112.00']]
    assert summary.values.tolist() == [['1,000', '+500', '1,500']]
    assert not app.warning
    edit_selection(app, omitted=(0, 1))
    label(app.button, 'Review against portfolio').click().run()
    assert any(w.value == 'Starts at zero · saved opening balance excluded' for w in app.warning)
    assert balance_values(app, 'change')[0] == '(-1,000)'
    _, summary = expand_transactions(app, 1)
    assert summary.values.tolist() == [['0', '+500', '500']]
    assert load_journal(tmp_path) == original


def test_breakdown_after_checkpoint_uses_replayed_balance_and_split_factor(tmp_path):
    (tmp_path/'holdings.csv').write_text('id,name,shares\nfund,Invented fund,20\n')
    events = (E('start', 'opening', '2024-01-01', quantity=D(1)),
              E('early', 'buy', '2024-01-02', quantity=D(3), price=D('0.0125'), currency='EUR', charges_known=True),
              E('reset', 'checkpoint', '2024-02-01', quantity=D(10)),
              E('split', 'split', '2024-03-01', quantity=D(2)))
    book = SecurityBook('position-0', 'fund', ('20','',''), records=events)
    save_journal(tmp_path, Journal(version=5, securities=(book,)), None)
    app = launch(tmp_path)
    label(app.button, 'Review against portfolio').click().run()
    entries, summary = expand_transactions(app, 2)
    assert entries.Shares.tolist() == ['+3', '= 10', '×2']
    assert entries['Unit price'].tolist() == ['0.0125 EUR', '—', '—']
    assert summary.columns[0] == 'Opening balance · 2024-02-01'
    assert summary.values.tolist() == [['10', '+10', '20']]


@pytest.mark.parametrize('problem', ['missing', 'undated', 'undated_trade', 'balance_only', 'mixed'])
def test_incomplete_review_never_assumes_an_opening_or_allows_apply(problem):
    # Bypass replay deliberately to exercise the review's defensive rendering.
    app = AppTest.from_string("""
from types import SimpleNamespace
from decimal import Decimal
import streamlit as st
from portfolio_app.interface.views.history.history_review_ui import ReviewPreview, render_history_review
from portfolio_app.ledger.security_history import SecurityBook, SecurityEvent

problem = st.session_state.problem
events = []
if problem not in ('missing', 'mixed'):
    stamp = '' if problem in ('undated', 'balance_only') else '2024-01-01'
    events.append(SecurityEvent('open', 'opening', stamp, quantity=Decimal(2)))
if problem != 'balance_only':
    stamp = '' if problem == 'undated_trade' else '2024-01-02'
    events.append(SecurityEvent('buy', 'buy', stamp, quantity=Decimal(1), price=Decimal(10), currency='EUR'))
book = SecurityBook('p', 'fund', ('3', '10', 'EUR'), records=events, active_ids=[e.id for e in events])
item = dict(position_id='p', name='Invented fund', account='', currency='EUR',
            before_quantity='3', after_quantity='3', before_cost=Decimal(30), after_cost=Decimal(30))
books, items = [book], [item]
if problem == 'mixed':
    opening = SecurityEvent('other-open', 'opening', '2024-01-01', quantity=Decimal(3))
    books.append(SecurityBook('q', 'other', ('3', '10', 'EUR'), records=[opening], active_ids=[opening.id]))
    items.append(dict(item, position_id='q', name='Second fund'))
preview = ReviewPreview(SimpleNamespace(securities=books), tuple(items), known_positions={'p', 'q'})
render_history_review(lambda _: preview, key='demo_', apply=lambda _: st.error('Unexpected apply'), keep=lambda: None)
""")
    app.session_state.problem = problem
    app.run()
    assert not app.exception and not app.success
    issue = 'Check transaction dates' if problem == 'undated_trade' else 'Missing dated opening balance'
    assert [w.value for w in app.warning] == [issue + ' · Invented fund']
    assert not app.info
    assert label(app.button, 'Apply history').disabled
    assert not label(app.button, 'Keep portfolio unchanged').disabled
    if problem != 'balance_only':
        rows, *totals = expand_transactions(app, 1)
        if problem == 'mixed':
            valid, = totals
            assert valid.values.tolist() == [['3', '0', '3']]
        else:
            assert not totals
        assert rows.Shares.tolist() == (['+1', '= 2'] if problem == 'undated' else ['+1'])
        if problem in ('undated', 'undated_trade'):
            assert rows.Date.iloc[-1] == 'Undated'
        assert label(app.button, 'Apply history').disabled
