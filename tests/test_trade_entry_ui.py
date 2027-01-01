"""Purchase-first form behavior with invented holdings only."""
from datetime import date

import pytest
from streamlit.testing.v1 import AppTest

from portfolio_app.ledger.account_journal import load_journal
from portfolio_app.ledger.security_history import effective_holdings
from portfolio_app.portfolio.positions import read_snapshot
from test_ui import by_label


def assert_review_entry(app):
    assert by_label(app.button, 'Save and review').proto.type == 'primary'
    assert not any('Holding after save' in m.value for m in app.markdown)
    assert not any('Holdings change only after' in c.value for c in app.caption)


def editor(directory):
    app = AppTest.from_string(f'''from pathlib import Path
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.interface.views.positions.position_ui import render_position_editor
path = Path({str(directory / 'holdings.csv')!r})
render_position_editor(path, read_snapshot(path), [])
''', default_timeout=15).run()
    by_label(app.button, 'Add position').click().run()
    return app


def test_new_position_defaults_to_purchase_and_saves_trade(tmp_path):
    app = editor(tmp_path)
    assert not any(item.label == 'Entry method' for item in app.get('button_group'))
    assert by_label(app.button, 'Enter without purchase history')
    assert by_label(app.date_input, 'Trade date').value == date.today()
    by_label(app.button, 'Manual entry').click().run()
    by_label(app.text_input, 'Instrument name').set_value('Invented simple purchase')
    by_label(app.text_input, 'Quantity bought').set_value('2.5')
    by_label(app.text_input, 'Unit price').set_value('100')
    by_label(app.text_input, 'Fees').set_value('3').run()
    assert any('253.00 EUR' in c.value for c in app.caption)
    by_label(app.button, 'Save purchase').click().run()
    assert not app.exception and not app.error
    journal = load_journal(tmp_path)[0]
    holdings = effective_holdings(read_snapshot(tmp_path/'holdings.csv').holdings, journal.securities)
    assert holdings.iloc[0].shares == 2.5
    assert holdings.iloc[0].acquisition_price == 101.2
    assert len(journal.securities[0].active_ids) == 2


def test_snapshot_then_new_trade_is_one_save_without_history_review(tmp_path, monkeypatch):
    from test_instrument_ui import stub_search, search
    stub_search(monkeypatch)
    app = editor(tmp_path)
    by_label(app.button, 'Enter without purchase history').click().run()
    by_label(app.button, 'Manual entry').click().run()
    by_label(app.text_input, 'Instrument name').set_value('Invented starting holding')
    by_label(app.text_input, 'Quantity held (total)').set_value('10')
    by_label(app.text_input, 'Average buy-in per unit (optional)').set_value('90')
    by_label(app.date_input, 'Holding as of').set_value(date(2026, 1, 1)).run()
    by_label(app.button, 'Save position').click().run()
    assert not app.exception and not app.error
    starting, = load_journal(tmp_path)[0].securities
    assert starting.active and [event.kind for event in starting.records] == ['opening']
    by_label(app.button, 'Add position').click().run()
    search(app, 'Invented starting holding')
    by_label(app.button, 'Select Invented starting holding').click().run()
    assert by_label(app.selectbox, 'Purchase destination').value
    assert not any(r.label == 'Trade purpose' for r in app.radio)
    assert by_label(app.button, 'Save purchase').proto.type == 'primary'
    by_label(app.text_input, 'Quantity bought').set_value('2')
    by_label(app.text_input, 'Unit price').set_value('100')
    by_label(app.text_input, 'Fees').set_value('1').run()
    by_label(app.button, 'Save purchase').click().run()
    assert not app.exception and not app.error
    journal = load_journal(tmp_path)[0]
    holdings = effective_holdings(read_snapshot(tmp_path/'holdings.csv').holdings, journal.securities)
    assert len(holdings) == 1 and holdings.iloc[0].shares == 12
    assert holdings.iloc[0].acquisition_price == 1101/12


@pytest.mark.parametrize("opening", [False, True])
def test_cancel_existing_purchase_discards_draft(tmp_path, opening, monkeypatch):
    from test_instrument_ui import stub_search, search
    stub_search(monkeypatch)
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,ticker,shares\nsyn,Synthetic,SYN,2\n')
    app = editor(tmp_path)
    search(app, 'SYN')
    by_label(app.button, 'Select SYN').click().run()
    by_label(app.text_input, 'Quantity bought').set_value('4').run()
    if opening:
        by_label(app.button, 'Record as new purchase').click().run()
        by_label(app.button, 'Set opening balance').click().run()
        assert by_label(app.button, 'Back to trade')
    by_label(app.button, 'Cancel').click().run()
    by_label(app.button, 'Add position').click().run()
    search(app, 'SYN')
    by_label(app.button, 'Select SYN').click().run()
    assert not app.exception
    assert by_label(app.text_input, 'Quantity bought').value == ''
    assert not load_journal(tmp_path)[0].securities


def test_existing_transactions_have_direct_buy_sell_and_review(tmp_path):
    from test_history_ui import fixture, launch
    fixture(tmp_path)
    app = launch(tmp_path)
    by_label(app.button, 'Add buy').click().run()
    by_label(app.text_input, 'Quantity bought').set_value('2')
    by_label(app.text_input, 'Unit price').set_value('20').run()
    by_label(app.button, 'Save purchase').click().run()
    assert not app.exception and not app.error
    journal = load_journal(tmp_path)[0]
    assert len(journal.securities[0].active_ids) == 2
    by_label(app.button, 'Add sell').click().run()
    by_label(app.text_input, 'Quantity sold').set_value('1')
    by_label(app.text_input, 'Unit price').set_value('22').run()
    by_label(app.button, 'Save sale').click().run()
    assert not app.exception and not app.error
    journal = load_journal(tmp_path)[0]
    assert effective_holdings(read_snapshot(tmp_path/'holdings.csv').holdings, journal.securities).iloc[0].shares == 11
    assert by_label(app.button, 'Review against portfolio')
    assert all(b.label not in {'Enter earlier transactions', 'Add starting balance'} for b in app.button)


@pytest.mark.parametrize('action,quantity_label,save', [
    ('Add buy', 'Quantity bought', 'Save purchase'),
    ('Add sell', 'Quantity sold', 'Save sale'),
])
def test_trade_validation_matches_the_field_and_its_zero_rule(tmp_path, action, quantity_label, save):
    from test_history_ui import fixture, launch
    fixture(tmp_path)
    app = launch(tmp_path)
    by_label(app.button, action).click().run()
    before = load_journal(tmp_path)[1]
    for quantity in ('', '0'):
        by_label(app.text_input, quantity_label).set_value(quantity).run()
        by_label(app.button, save).click().run()
        assert [error.value for error in app.error] == [f'{quantity_label}: enter a value greater than zero.']
    by_label(app.text_input, quantity_label).set_value('0.5').run()
    by_label(app.button, save).click().run()
    assert [error.value for error in app.error] == ['Unit price: enter a value (zero is allowed).']
    assert load_journal(tmp_path)[1] == before


def test_new_trade_rejects_changed_journal(tmp_path):
    from test_history_ui import fixture, launch
    from portfolio_app.ledger.account_journal import save_journal
    from dataclasses import replace
    fixture(tmp_path)
    app = launch(tmp_path)
    by_label(app.button, 'Add buy').click().run()
    by_label(app.text_input, 'Quantity bought').set_value('2')
    by_label(app.text_input, 'Unit price').set_value('20').run()
    journal, revision = load_journal(tmp_path)
    save_journal(tmp_path, replace(journal, version=5), revision)
    by_label(app.button, 'Save purchase').click().run()
    assert not app.exception
    assert any('changed' in w.value for w in app.warning)
    assert len(load_journal(tmp_path)[0].securities[0].records) == 1


def test_applied_trade_correction_updates_holding_with_one_save(tmp_path):
    from portfolio_app.ledger.trade_commands import save_trade
    from test_trade_commands import trade
    from test_history_ui import launch, balance_values
    identity = save_trade(tmp_path, trade(), fields=dict(name='Invented correction'),
        expected_holdings_revision=None, expected_journal_revision=None)
    app = launch(tmp_path)
    from portfolio_app.interface.views.history.history_ui import _key
    key = _key(tmp_path, identity)
    app.session_state[key+'screen'] = 'edit'
    app.session_state[key+'edit_record'] = 'buy-1'
    app.run()
    original = load_journal(tmp_path)
    assert not any(w.proto.component_name == 'purchase_review_table' for w in app.get('bidi_component'))
    by_label(app.text_input, 'Unit price').set_value('120').run()
    assert balance_values(app, 'before') == ['2.5', '€253.00', '€101.20']
    assert balance_values(app, 'after') == ['2.5', '€303.00', '€121.20']
    by_label(app.text_input, 'Quantity').set_value('4').run()
    assert balance_values(app, 'after') == ['4', '€483.00', '€120.75']
    assert load_journal(tmp_path) == original
    by_label(app.button, 'Save changes').click().run()
    assert not app.exception and not app.error
    journal = load_journal(tmp_path)[0]
    row = effective_holdings(read_snapshot(tmp_path/'holdings.csv').holdings, journal.securities).iloc[0]
    assert row.shares == 4 and row.acquisition_price == 120.75
    assert 'buy-1' not in journal.securities[0].active_ids
    assert len(journal.securities[0].records) == 3


def test_edit_does_not_save_unseen_or_invalid_balances(tmp_path):
    from test_history_ui import launch, open_transaction_editor, balance_values
    from test_trade_commands import trade, save
    save(tmp_path, trade(), fields=dict(name='Invented purchase'))
    original = load_journal(tmp_path)
    app = launch(tmp_path)
    open_transaction_editor(app, tmp_path)
    by_label(app.text_input, 'Quantity').set_value('4').run()
    assert balance_values(app, 'after')[0] == '4'
    # The field blur and Save click can be delivered together.
    by_label(app.text_input, 'Quantity').set_value('5')
    by_label(app.button, 'Save changes').click().run()
    assert balance_values(app, 'after')[0] == '5'
    assert any('Review the updated balances' in warning.value for warning in app.warning)
    assert load_journal(tmp_path) == original
    by_label(app.text_input, 'Quantity').set_value('-1').run()
    assert not any(w.proto.component_name == 'purchase_review_table' for w in app.get('bidi_component'))
    by_label(app.button, 'Save changes').click().run()
    assert app.error and not app.exception
    by_label(app.button, 'Cancel').click().run()
    assert load_journal(tmp_path) == original


def test_first_purchase_date_correction_moves_only_synthetic_boundary(tmp_path):
    from portfolio_app.ledger.trade_commands import save_trade
    from test_trade_commands import trade
    from test_history_ui import launch, balance_values
    identity = save_trade(tmp_path, trade(), fields=dict(name='Invented dated purchase'),
        expected_holdings_revision=None, expected_journal_revision=None)
    app = launch(tmp_path)
    from portfolio_app.interface.views.history.history_ui import _key
    key = _key(tmp_path, identity)
    app.session_state[key+'screen'] = 'edit'
    app.session_state[key+'edit_record'] = 'buy-1'
    app.run()
    by_label(app.date_input, 'Transaction date').set_value(date(2025, 12, 10)).run()
    assert balance_values(app, 'before') == balance_values(app, 'after')
    by_label(app.button, 'Save changes').click().run()
    assert not app.exception and not app.error
    from portfolio_app.ledger.security_history import selected_events
    events = selected_events(load_journal(tmp_path)[0].securities[0])
    assert [e.date for e in events] == ['2025-12-09', '2025-12-10']


def test_sale_taxes_reduce_linked_cash_once_and_remain_editable(tmp_path):
    from dataclasses import replace
    from decimal import Decimal as D
    from portfolio_app.ledger.account_journal import Account, Event, replay, save_journal
    from portfolio_app.ledger.security_history import selected_events
    from portfolio_app.interface.views.history.history_ui import _key
    from test_history_ui import launch, balance_values
    from test_trade_commands import trade, save

    save(tmp_path, trade(stamp='2024-01-02', quantity='10', price='10', fee='0'),
        fields=dict(name='Invented taxed sale'))
    journal, revision = load_journal(tmp_path)
    book = replace(journal.securities[0], account_id='cash')
    save_journal(tmp_path, replace(journal, version=5, securities=(book,),
        accounts=(Account('cash', 'Invented cash account'),),
        events=(Event('opening-cash', '2024-01-01', 'cash_open', 'cash', 'EUR', D(1000)),)), revision)
    app = launch(tmp_path)
    by_label(app.button, 'Add sell').click().run()
    assert by_label(app.text_input, 'Taxes paid / withheld').value == '0'
    by_label(app.text_input, 'Quantity sold').set_value('2')
    by_label(app.text_input, 'Unit price').set_value('20')
    by_label(app.text_input, 'Fees').set_value('1')
    by_label(app.text_input, 'Taxes paid / withheld').set_value('4').run()
    assert any('Net proceeds: 35.00 EUR' in c.value for c in app.caption)
    by_label(app.button, 'Save sale').click().run()
    assert not app.exception and not app.error
    journal = load_journal(tmp_path)[0]
    sale = selected_events(journal.securities[0])[-1]
    assert [(c.kind, c.amount) for c in sale.charges] == [('fee', D(1)), ('tax', D(4))]
    assert replay(journal).cash['cash', 'EUR'] == D(935)
    row = effective_holdings(read_snapshot(tmp_path/'holdings.csv').holdings, journal.securities).iloc[0]
    assert row.shares == 8 and row.acquisition_price == 10
    from portfolio_app.performance.gain_components import security_gain_components
    from portfolio_app.performance.history_observations import ObservationStore
    parts = security_gain_components(journal, book.position_id, ObservationStore(),
        date.today().isoformat(), current_value=D(80))
    assert (parts.remaining_cost, parts.realized, parts.expenses) == (D(80), D(15), D(0))
    key = _key(tmp_path, book.position_id)
    app.session_state[key+'screen'] = 'edit'
    app.session_state[key+'edit_record'] = sale.id
    app.run()
    by_label(app.text_input, 'Quantity').set_value('3').run()
    assert balance_values(app, 'before') == ['8', '€80.00', '€10.00']
    assert balance_values(app, 'after') == ['7', '€70.00', '€10.00']
    assert app.table[0].value.values.tolist() == [['Invented cash account', 'EUR', '935.00', '955.00']]
    by_label(app.text_input, 'Quantity').set_value('2')
    by_label(app.text_input, 'Tax 2').set_value('5').run()
    assert app.table[0].value.values.tolist() == [['Invented cash account', 'EUR', '935.00', '934.00']]
    assert load_journal(tmp_path)[0] == journal
    by_label(app.button, 'Save changes').click().run()
    assert not app.exception and not app.error
    assert replay(load_journal(tmp_path)[0]).cash['cash', 'EUR'] == D(934)


def test_sale_requires_nonnegative_explicit_taxes_and_preserves_zero_for_correction(tmp_path):
    from test_history_ui import fixture, launch
    from portfolio_app.ledger.security_history import selected_events
    fixture(tmp_path)
    app = launch(tmp_path)
    by_label(app.button, 'Add sell').click().run()
    by_label(app.text_input, 'Quantity sold').set_value('1')
    by_label(app.text_input, 'Unit price').set_value('20')
    for invalid in ('-1', '', 'invalid'):
        by_label(app.text_input, 'Taxes paid / withheld').set_value(invalid).run()
        by_label(app.button, 'Save sale').click().run()
        assert app.error
        assert any('tax' in item.value.lower() for item in app.caption) and not app.exception
        assert len(load_journal(tmp_path)[0].securities[0].active_ids) == 1
    by_label(app.text_input, 'Taxes paid / withheld').set_value('0').run()
    by_label(app.button, 'Save sale').click().run()
    assert not app.exception and not app.error
    sale = selected_events(load_journal(tmp_path)[0].securities[0])[-1]
    assert [(c.kind, c.amount) for c in sale.charges] == [('fee', 0), ('tax', 0)]


def test_update_physical_appraisal_after_purchase(tmp_path):
    from test_ui import position_action
    app = editor(tmp_path)
    by_label(app.get('button_group'), 'Position type').set_value('Physical asset').run()
    assert by_label(app.selectbox, 'Valuation method').value == 'Gold spot price'
    by_label(app.selectbox, 'Valuation method').set_value('Manual price').run()
    by_label(app.selectbox, 'Quantity unit').set_value('units').run()
    by_label(app.text_input, 'Instrument name').set_value('Invented sculpture')
    by_label(app.text_input, 'Quantity bought').set_value('1')
    by_label(app.text_input, 'Unit price').set_value('100')
    by_label(app.button, 'Save purchase').click().run()
    assert not app.exception and not app.error
    snapshot = read_snapshot(tmp_path / 'holdings.csv')
    journal, revision = load_journal(tmp_path)
    row = effective_holdings(snapshot.holdings, journal.securities).iloc[0]
    position_action(app, 'Edit position', row.position_id)
    # A second editor updates the appraisal before this draft is submitted.
    from portfolio_app.portfolio.positions import save_position
    save_position(tmp_path / 'holdings.csv', dict(manual_price='115', manual_price_currency='EUR',
                  manual_price_date=date.today().isoformat()), expected_revision=snapshot.revision,
                  position_id=row.position_id)
    app.run()
    by_label(app.button, 'Reload position form').click().run()
    assert by_label(app.number_input, 'Current unit price (optional)').value == 115.
    assert by_label(app.selectbox, 'Quantity unit').disabled
    by_label(app.number_input, 'Current unit price (optional)').set_value(120.)
    by_label(app.button, 'Save valuation').click().run()
    assert not app.exception and not app.error
    assert load_journal(tmp_path)[1] == revision
    saved = effective_holdings(read_snapshot(tmp_path / 'holdings.csv').holdings, journal.securities).iloc[0]
    assert (saved.quantity_unit, saved.shares, saved.acquisition_price, saved.manual_price) == ('units', 1, 100, 120)


def enter_trade(app, kind, day, quantity, price):
    by_label(app.button, 'Add '+kind).click().run()
    by_label(app.date_input, 'Trade date').set_value(day).run()
    by_label(app.text_input, 'Quantity bought' if kind == 'buy' else 'Quantity sold').set_value(quantity).run()
    by_label(app.text_input, 'Unit price').set_value(price).run()


def test_backfill_reopens_review_and_applies_once(tmp_path):
    from test_history_ui import launch, balance_values
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,shares,acquisition_price,acquisition_currency,holdings_confirmed_on\n'
                    'sample,Invented fund,30,10,EUR,2025-02-01\n')
    app = launch(tmp_path)
    enter_trade(app, 'buy', date(2024, 1, 2), '20', '9')
    assert not app.error and not load_journal(tmp_path)[0].securities
    by_label(app.button, 'Save and review').click().run()
    assert not app.exception and not app.error
    assert balance_values(app, 'before') == ['30', '€300.00', '€10.00']
    assert balance_values(app, 'after')[0] == '20'
    by_label(app.button, 'Add sell').click().run()
    by_label(app.button, 'Back to review').click().run()
    assert balance_values(app, 'after')[0] == '20'
    enter_trade(app, 'buy', date(2025, 2, 1), '10', '12')
    by_label(app.button, 'Save and review').click().run()
    assert balance_values(app, 'before') == balance_values(app, 'after')
    book, = load_journal(tmp_path)[0].securities
    assert not book.active and len(book.records) == 2
    by_label(app.button, 'Apply history').click().run()
    assert not app.error and not app.exception
    book, = load_journal(tmp_path)[0].securities
    row = effective_holdings(read_snapshot(path).holdings, (book,)).iloc[0]
    assert (row.shares, row.acquisition_price) == (30, 10)
    assert len(book.active_ids) == 3
    enter_trade(app, 'sell', date.today(), '2', '20')
    assert by_label(app.button, 'Save sale').proto.type == 'primary'
    assert any('30 → 28' in m.value for m in app.markdown)
    by_label(app.text_input, 'Taxes paid / withheld').set_value('3').run()
    by_label(app.button, 'Record as existing history').click().run()
    assert_review_entry(app)
    assert by_label(app.text_input, 'Taxes paid / withheld').value == '3'
    by_label(app.button, 'Record as new sale').click().run()
    assert by_label(app.text_input, 'Quantity sold').value == '2'
    assert by_label(app.text_input, 'Taxes paid / withheld').value == '3'
    by_label(app.button, 'Save sale').click().run()
    assert not app.exception and not app.error
    journal = load_journal(tmp_path)[0]
    assert effective_holdings(read_snapshot(path).holdings, journal.securities).iloc[0].shares == 28


def test_sell_side_survives_other_widget_cleanup_and_review(tmp_path):
    from portfolio_app.interface.views.history.history_ui import _key
    from test_history_ui import launch, balance_values
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,shares,acquisition_price,acquisition_currency,holdings_confirmed_on\n'
                    'sample,Invented fund,8,10,EUR,2025-02-01\n')
    app = launch(tmp_path)
    by_label(app.button, 'Other transaction').click().run()
    other_key = by_label(app.selectbox, 'Transaction').key
    by_label(app.button, 'Back to transactions').click().run()
    by_label(app.button, 'Add sell').click().run()
    assert other_key == _key(tmp_path, 'position-0') + 'new_kind'
    # Removing a detached dropdown's state must not change the open trade.
    if other_key in app.session_state:
        del app.session_state[other_key]
    by_label(app.date_input, 'Trade date').set_value(date(2025, 2, 1)).run()
    for field, value in [('Quantity sold', '2'), ('Unit price', '14'), ('Fees', '1'), ('Taxes paid / withheld', '2')]:
        by_label(app.text_input, field).set_value(value).run()
        assert not any(t.label == 'Quantity bought' for t in app.text_input)
    by_label(app.button, 'Save and review').click().run()
    book, = load_journal(tmp_path)[0].securities
    sale, = book.records
    assert not book.active and sale.kind == 'sell'
    assert [(charge.kind, charge.amount) for charge in sale.charges] == [('fee', 1), ('tax', 2)]
    assert not any(b.label.startswith('Apply history') for b in app.button)
    enter_trade(app, 'buy', date(2024, 1, 2), '10', '10')
    by_label(app.button, 'Save and review').click().run()
    assert balance_values(app, 'after') == ['8', '€80.00', '€10.00']
    assert not app.exception


def test_backfill_after_new_trade_does_not_double_count_generated_opening(tmp_path):
    from test_history_ui import launch, balance_values
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,shares,acquisition_price,acquisition_currency,holdings_confirmed_on\n'
                    'sample,Invented fund,10,10,EUR,2024-02-01\n')
    app = launch(tmp_path)
    enter_trade(app, 'buy', date(2024, 2, 2), '1', '10')
    by_label(app.button, 'Save purchase').click().run()
    from test_history_ui import transaction_rows, edit_selection
    assert list(transaction_rows(tmp_path).Transaction) == ['Opening position', 'Buy']
    by_label(app.button, 'Review against portfolio').click().run()
    assert balance_values(app, 'after') == ['11', '€110.00', '€10.00']
    edit_selection(app)
    assert list(app.dataframe[0].value.Transaction) == ['Opening position', 'Buy']
    by_label(app.button, 'Back to transactions').click().run()
    enter_trade(app, 'buy', date(2024, 2, 1), '10', '10')
    by_label(app.button, 'Save and review').click().run()
    assert any('saved opening balance excluded' in w.value for w in app.warning)
    assert not any(b.label == 'Apply history' for b in app.button)
    by_label(app.checkbox, 'Zero holdings before the first transaction').check().run()
    assert balance_values(app, 'before') == balance_values(app, 'after') == ['11', '€110.00', '€10.00']
    edit_selection(app)
    grid = next(item for item in app.dataframe if 'Include' in item.value)
    assert list(grid.value.Include) == [False, True, True]
    app.session_state[grid.proto.id.split('-', 2)[2]] = {
        'edited_rows': {0: {'Include': True}, 2: {'Include': False}}, 'added_rows': [], 'deleted_rows': []}
    app.run()
    by_label(app.button, 'Review against portfolio').click().run()
    assert balance_values(app, 'after') == ['11', '€110.00', '€10.00']
    by_label(app.button, 'Back to transactions').click().run()
    by_label(app.button, 'Review against portfolio').click().run()
    by_label(app.checkbox, 'Zero holdings before the first transaction').check().run()
    by_label(app.button, 'Apply history').click().run()
    assert not app.exception and not app.error
    book, = load_journal(tmp_path)[0].securities
    from portfolio_app.ledger.security_history import current_records
    assert {e.kind for e in current_records(book)} == {'buy'}
    assert all(e.id not in book.active_ids for e in book.records if e.source == 'holding_snapshot')
    by_label(app.button, 'Review against portfolio').click().run()
    assert balance_values(app, 'after')[0] == '11'


def test_explicit_trade_type_switch_keeps_inputs_and_only_taxes_sales(tmp_path):
    from test_history_ui import launch, fixture
    from portfolio_app.ledger.security_history import selected_events
    fixture(tmp_path)
    app = launch(tmp_path)
    enter_trade(app, 'buy', date(2024, 4, 3), '2', '16')
    by_label(app.text_input, 'Fees').set_value('1').run()
    by_label(app.selectbox, 'Transaction').select('sell').run()
    by_label(app.text_input, 'Taxes paid / withheld').set_value('3').run()
    assert any('28.00 EUR' in c.value for c in app.caption)
    by_label(app.selectbox, 'Transaction').select('buy').run()
    assert not any(t.label == 'Taxes paid / withheld' for t in app.text_input)
    assert any('33.00 EUR' in c.value for c in app.caption)
    by_label(app.selectbox, 'Transaction').select('split').run()
    assert by_label(app.text_input, 'New units per old unit').value == ''
    by_label(app.selectbox, 'Transaction').select('sell').run()
    assert by_label(app.date_input, 'Trade date').value == date(2024, 4, 3)
    assert by_label(app.text_input, 'Taxes paid / withheld').value == '3'
    assert by_label(app.text_input, 'Quantity sold').value == '2'
    by_label(app.selectbox, 'Transaction').select('buy').run()
    by_label(app.button, 'Save purchase').click().run()
    assert not app.exception and not app.error
    trade = selected_events(load_journal(tmp_path)[0].securities[0])[-1]
    assert trade.kind == 'buy' and trade.gross == 32
    assert [(c.kind, c.amount) for c in trade.charges] == [('fee', 1)]


@pytest.mark.parametrize('kind, action, result', [('buy', 'Save purchase', 1600), ('sell', 'Save sale', 1400)])
def test_trade_after_dated_holding_updates_it_once_without_review(tmp_path, kind, action, result):
    from test_history_ui import launch
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,shares,acquisition_price,acquisition_currency,holdings_confirmed_on\n'
                    'sample,Invented fund,1500,100,EUR,2024-02-01\n')
    app = launch(tmp_path)
    enter_trade(app, kind, date(2024, 2, 2), '100', '125')
    assert by_label(app.button, action).proto.type == 'primary'
    for day in (date(2024, 1, 31), date(2024, 2, 1)):
        by_label(app.date_input, 'Trade date').set_value(day).run()
        assert_review_entry(app)
        assert not any(b.label in {action, 'Record as new purchase', 'Record as new sale'} for b in app.button)
    by_label(app.date_input, 'Trade date').set_value(date(2024, 2, 2)).run()
    assert any(f'1,500 → {result:,}' in m.value for m in app.markdown)
    assert not load_journal(tmp_path)[0].securities
    by_label(app.button, action).click().run()
    assert not app.exception and not app.error
    book, = load_journal(tmp_path)[0].securities
    opening, trade = book.records
    assert (opening.date, opening.quantity, trade.kind) == ('2024-02-01', 1500, kind)
    assert effective_holdings(read_snapshot(path).holdings, (book,)).iloc[0].shares == result
    enter_trade(app, 'sell', date(2024, 2, 3), '10', '125')
    assert by_label(app.button, 'Save sale').proto.type == 'primary'
    by_label(app.button, 'Save sale').click().run()
    book, = load_journal(tmp_path)[0].securities
    assert effective_holdings(read_snapshot(path).holdings, (book,)).iloc[0].shares == result - 10


def test_today_can_be_explicitly_recorded_as_existing_history(tmp_path):
    from test_history_ui import launch, balance_values
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,shares,acquisition_price,acquisition_currency,holdings_confirmed_on\n'
                    'sample,Invented fund,1500,100,EUR,2024-02-01\n')
    app = launch(tmp_path)
    enter_trade(app, 'buy', date.today(), '1000', '94')
    assert not any(r.label == 'Trade purpose' for r in app.radio)
    assert by_label(app.button, 'Save purchase').proto.type == 'primary'
    assert any('1,500 → 2,500' in m.value for m in app.markdown)
    by_label(app.selectbox, 'Transaction').select('sell').run()
    assert any('1,500 → 500' in m.value for m in app.markdown)
    by_label(app.selectbox, 'Transaction').select('buy').run()
    by_label(app.date_input, 'Trade date').set_value(date(2024, 2, 1)).run()
    assert by_label(app.button, 'Save and review')
    assert not any(b.label in {'Save purchase', 'Record as new purchase'} for b in app.button)
    by_label(app.date_input, 'Trade date').set_value(date.today()).run()
    by_label(app.button, 'Record as existing history').click().run()
    assert by_label(app.text_input, 'Quantity bought').value == '1000'
    assert not load_journal(tmp_path)[0].securities
    by_label(app.button, 'Save and review').click().run()
    assert not app.exception and not app.error
    assert balance_values(app, 'before')[0] == '1,500'
    assert balance_values(app, 'after')[0] == '1,000'
    assert [w.value for w in app.warning] == ['Quantity mismatch · 1,500 → 1,000']
    assert not by_label(app.button, 'Apply history').disabled
    by_label(app.button, 'Back to transactions').click().run()
    enter_trade(app, 'buy', date(2025, 6, 16), '500', '112')
    assert not any(r.label == 'Trade purpose' for r in app.radio)
    assert_review_entry(app)
    by_label(app.button, 'Save and review').click().run()
    assert balance_values(app, 'before') == balance_values(app, 'after')
    assert not any('Quantity mismatch' in w.value for w in app.warning)
    assert not by_label(app.button, 'Apply history').disabled
    by_label(app.button, 'Back to transactions').click().run()
    book, = load_journal(tmp_path)[0].securities
    assert not book.active and len(book.records) == 2
    assert effective_holdings(read_snapshot(path).holdings, (book,)).iloc[0].shares == 1500


def test_later_trade_defaults_to_direct_save_after_setting_opening_date(tmp_path):
    from test_history_ui import launch
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,shares,acquisition_price,acquisition_currency\n'
                    'sample,Invented fund,1500,100,EUR\n')
    app = launch(tmp_path)
    enter_trade(app, 'buy', date.today(), '1000', '94')
    by_label(app.button, 'Record as new purchase').click().run()
    assert [field.label for field in app.date_input] == ['Trade date']
    assert not any(b.label == 'Save purchase' for b in app.button)
    assert any('1,500 units' in w.value and 'already included' in w.value for w in app.warning)
    by_label(app.button, 'Set opening balance').click().run()
    assert any('**Opening balance** · 1,500 units' in m.value for m in app.markdown)
    assert by_label(app.button, 'Save opening balance').disabled
    by_label(app.date_input, f'Balance date (before {date.today()})').set_value(date(2024, 2, 1)).run()
    by_label(app.button, 'Save opening balance').click().run()
    row, = read_snapshot(path).holdings.itertuples()
    assert (row.holdings_confirmed_on, row.shares, row.acquisition_price) == ('2024-02-01', 1500, 100)
    starting, = load_journal(tmp_path)[0].securities
    assert starting.active and [event.kind for event in starting.records] == ['opening']
    assert any('1,500 → 2,500' in m.value for m in app.markdown)
    by_label(app.button, 'Save purchase').click().run()
    assert not app.exception and not app.error
    book, = load_journal(tmp_path)[0].securities
    opening, purchase = book.records
    assert (opening.kind, opening.date, opening.quantity) == ('opening', '2024-02-01', 1500)
    assert purchase.kind == 'buy' and book.active_ids == (opening.id, purchase.id)
    assert effective_holdings(read_snapshot(path).holdings, (book,)).iloc[0].acquisition_price == 97.6
    enter_trade(app, 'buy', date.today(), '500', '112')
    assert not any(r.label == 'Trade purpose' for r in app.radio)
    assert by_label(app.button, 'Save purchase').proto.type == 'primary'
    assert not any(b.label == 'Set opening balance' for b in app.button)
    assert not by_label(app.button, 'Save purchase').disabled
    assert any('2,500 → 3,000' in m.value for m in app.markdown)
    by_label(app.button, 'Record as existing history').click().run()
    by_label(app.button, 'Save and review').click().run()
    book, = load_journal(tmp_path)[0].securities
    assert book.records[-1].id not in book.active_ids
    assert effective_holdings(read_snapshot(path).holdings, (book,)).iloc[0].shares == 2500


def test_opening_must_precede_sale_without_switching_to_history(tmp_path):
    from test_history_ui import launch
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,shares,acquisition_price,acquisition_currency\n'
                    'sample,Invented fund,1500,100,EUR\n')
    app = launch(tmp_path)
    enter_trade(app, 'sell', date(2024, 2, 1), '100', '125')
    by_label(app.text_input, 'Fees').set_value('2').run()
    by_label(app.text_input, 'Taxes paid / withheld').set_value('5').run()
    assert [field.label for field in app.date_input] == ['Trade date']
    by_label(app.button, 'Record as new sale').click().run()
    assert not any(b.label == 'Save sale' for b in app.button)
    by_label(app.button, 'Set opening balance').click().run()
    action = 'Save opening balance'
    balance = 'Balance date (before 2024-02-01)'
    for day in (date(2024, 2, 1), date(2024, 2, 2)):
        by_label(app.date_input, balance).set_value(day).run()
        assert by_label(app.button, action).disabled
        assert not any(b.label == 'Save and review' for b in app.button)
        assert [e.value for e in app.error] == ['Choose a balance date before the trade date.']
    by_label(app.button, 'Back to trade').click().run()
    assert not read_snapshot(path).holdings.iloc[0].get('holdings_confirmed_on')
    assert by_label(app.text_input, 'Quantity sold').value == '100'
    by_label(app.date_input, 'Trade date').set_value(date(2024, 2, 3)).run()
    by_label(app.button, 'Set opening balance').click().run()
    by_label(app.date_input, 'Balance date (before 2024-02-03)').set_value(date(2024, 2, 2)).run()
    by_label(app.button, action).click().run()
    assert any('1,500 → 1,400' in m.value for m in app.markdown)
    by_label(app.button, 'Record as existing history').click().run()
    assert_review_entry(app)
    assert len(app.date_input) == 1
    by_label(app.button, 'Record as new sale').click().run()
    assert not any(b.label == 'Set opening balance' for b in app.button)
    starting, = load_journal(tmp_path)[0].securities
    assert starting.active and [event.kind for event in starting.records] == ['opening']
    by_label(app.button, 'Save sale').click().run()
    assert not app.exception and not app.error
    book, = load_journal(tmp_path)[0].securities
    opening, sale = book.records
    assert opening.date == '2024-02-02' and sale.kind == 'sell'
    assert [charge.amount for charge in sale.charges] == [2, 5]
    assert effective_holdings(read_snapshot(path).holdings, (book,)).iloc[0].shares == 1400


def test_pending_opening_is_reviewed_with_purchase_without_second_opening(tmp_path):
    from test_history_ui import launch, open_initial_position, balance_values
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,shares,acquisition_price,acquisition_currency\n'
                    'sample,Invented fund,1500,100,EUR\n')
    app = launch(tmp_path)
    open_initial_position(app)
    by_label(app.date_input, 'Balance date').set_value(date(2024, 1, 1)).run()
    by_label(app.button, 'Save and review').click().run()
    by_label(app.button, 'Back to transactions').click().run()
    enter_trade(app, 'buy', date(2024, 2, 1), '100', '125')
    assert [field.label for field in app.date_input] == ['Trade date']
    assert any(c.value == 'Opening balance pending review' for c in app.caption)
    assert not any(b.label == 'Record as new purchase' for b in app.button)
    by_label(app.button, 'Save and review').click().run()
    assert balance_values(app, 'after')[0] == '1,600'
    assert not load_journal(tmp_path)[0].securities[0].active
    by_label(app.button, 'Apply history').click().run()
    assert not app.exception and not app.error
    book, = load_journal(tmp_path)[0].securities
    assert [e.kind for e in book.records] == ['opening', 'buy']
    assert book.records[0].date == '2024-01-01'
    assert effective_holdings(read_snapshot(path).holdings, (book,)).iloc[0].shares == 1600


def test_german_partial_history_shows_exact_replacement_and_applies_once(tmp_path):
    from portfolio_app.localization import PresentationPreferences
    from test_history_ui import launch, balance_table, balance_values
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,shares,acquisition_price,acquisition_currency,holdings_confirmed_on\n'
                    'sample,Invented fund,1500,100,EUR,2024-02-01\n')
    app = launch(tmp_path)
    enter_trade(app, 'buy', date(2024, 1, 15), '1000.125', '94')
    by_label(app.button, 'Save and review').click().run()
    app.session_state['app_presentation'] = PresentationPreferences('de', 'de-DE')
    app.run()
    assert not load_journal(tmp_path)[0].securities[0].active
    assert [cell.text for cell in balance_table(app).findall('.//thead/tr/th')] == [
        'Position', 'Stückzahl', 'Verbleibende Anschaffungskosten', 'Durchschnittskosten je Einheit']
    assert balance_values(app, 'before')[0] == '1.500'
    assert balance_values(app, 'after')[0] == '1.000,125'
    assert [w.value for w in app.warning] == ['Abweichende Stückzahl · 1.500 → 1.000,125']
    assert balance_values(app, 'change') == ['(-499,875)', '(-55.988,25 €)', '(-6,00 €)']
    section = by_label(app.expander, 'Transaktionen (1)')
    app.session_state[section.key] = True
    app.run()
    entries, summary = by_label(app.expander, 'Transaktionen (1)').table
    assert entries.value.values.tolist() == [['15.01.2024', 'Kauf', '+1.000,125', '94,00 €']]
    assert summary.value.columns.tolist() == ['Anfangssaldo', 'Nettoänderung', 'Endbestand']
    assert summary.value.values.tolist() == [['0', '+1.000,125', '1.000,125']]
    by_label(app.button, 'Verlauf übernehmen').click().run()
    assert not app.exception and not app.error
    journal = load_journal(tmp_path)[0]
    assert effective_holdings(read_snapshot(path).holdings, journal.securities).iloc[0].shares == 1000.125


@pytest.mark.parametrize('confirmed', ['', '2024-02-01'])
def test_german_trade_actions_and_preview(tmp_path, confirmed):
    from portfolio_app.localization import PresentationPreferences
    from test_history_ui import launch
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,shares,acquisition_price,acquisition_currency,holdings_confirmed_on\n'
                    f'sample,Invented fund,1500,100,EUR,{confirmed}\n')
    app = launch(tmp_path)
    enter_trade(app, 'buy', date.today(), '1000', '94')
    app.session_state['app_presentation'] = PresentationPreferences('de', 'de-DE')
    app.run()
    assert not any('Der Bestand ändert sich erst' in c.value for c in app.caption)
    if not confirmed:
        assert not any('Bestand nach dem Speichern' in m.value for m in app.markdown)
        assert by_label(app.button, 'Speichern und abgleichen')
        by_label(app.button, 'Als neuen Kauf erfassen').click().run()
        assert any('1.500 Stück' in w.value for w in app.warning)
        by_label(app.button, 'Anfangsbestand festlegen').click().run()
        assert by_label(app.button, 'Anfangsbestand speichern').disabled
        assert any('**Anfangsbestand** · 1.500 Stück' in m.value for m in app.markdown)
        by_label(app.date_input, f'Bestandsstichtag (vor dem {date.today():%d.%m.%Y})').set_value(date(2024, 2, 1)).run()
        by_label(app.button, 'Anfangsbestand speichern').click().run()
    assert any('1.500 → 2.500' in m.value for m in app.markdown)
    by_label(app.button, 'Kauf speichern').click().run()
    assert not app.exception and not app.error
    journal = load_journal(tmp_path)[0]
    assert effective_holdings(read_snapshot(path).holdings, journal.securities).iloc[0].shares == 2500


def test_established_history_cannot_directly_save_before_its_start(tmp_path):
    from test_history_ui import launch
    from test_trade_commands import trade, save
    save(tmp_path, trade(stamp='2024-02-02'), fields=dict(name='Invented position'))
    app = launch(tmp_path)
    by_label(app.button, 'Add buy').click().run()
    assert by_label(app.button, 'Save purchase').proto.type == 'primary'
    by_label(app.date_input, 'Trade date').set_value(date(2024, 2, 1)).run()
    assert by_label(app.button, 'Save and review').proto.type == 'primary'
    assert not any(b.label in {'Record as new purchase', 'Save purchase'} for b in app.button)
    by_label(app.date_input, 'Trade date').set_value(date(2024, 2, 3)).run()
    by_label(app.button, 'Record as existing history').click().run()
    by_label(app.text_input, 'Quantity bought').set_value('1')
    by_label(app.text_input, 'Unit price').set_value('50').run()
    by_label(app.button, 'Save and review').click().run()
    by_label(app.button, 'Back to transactions').click().run()
    by_label(app.button, 'Add sell').click().run()
    assert by_label(app.button, 'Save and review').proto.type == 'primary'
    assert by_label(app.button, 'Record as new sale')
    assert not app.exception and not app.error


def test_add_another_saves_two_purchases_with_one_review(tmp_path):
    from test_history_ui import launch, balance_values, expand_transactions
    path = tmp_path/'holdings.csv'
    path.write_text('id,name,shares,acquisition_price,acquisition_currency\n'
                    'sample,Invented fund,1500,100,EUR\n')
    app = launch(tmp_path)
    enter_trade(app, 'buy', date(2024, 1, 12), '1000', '94')
    another = by_label(app.button, 'Save and add another')
    assert another.proto.type == 'secondary'
    another.click().run()
    assert not app.exception and not app.error and not app.warning
    assert_review_entry(app)
    assert by_label(app.button, 'Review transactions (1)')
    assert not any(b.label in ('Apply history', 'Record as new purchase') for b in app.button)
    assert by_label(app.date_input, 'Trade date').value == date.today()
    assert by_label(app.text_input, 'Quantity bought').value == ''
    assert by_label(app.text_input, 'Unit price').value == ''
    book, = load_journal(tmp_path)[0].securities
    assert not book.active and len(book.records) == 1
    assert effective_holdings(read_snapshot(path).holdings, (book,)).iloc[0].shares == 1500
    by_label(app.date_input, 'Trade date').set_value(date(2025, 6, 15)).run()
    by_label(app.text_input, 'Quantity bought').set_value('500').run()
    by_label(app.text_input, 'Unit price').set_value('112').run()
    by_label(app.button, 'Save and review').click().run()
    assert not app.exception and not app.error and not app.warning
    assert balance_values(app, 'before') == balance_values(app, 'after')
    entries, summary = expand_transactions(app, 2)
    assert entries.Shares.tolist() == ['+1,000', '+500']
    assert summary.values.tolist() == [['0', '+1,500', '1,500']]
    book, = load_journal(tmp_path)[0].securities
    assert not book.active and len({e.id for e in book.records}) == 2
    by_label(app.button, 'Apply history').click().run()
    book, = load_journal(tmp_path)[0].securities
    assert len(book.active_ids) == 3
    assert effective_holdings(read_snapshot(path).holdings, (book,)).iloc[0].shares == 1500
    by_label(app.button, 'Add buy').click().run()
    assert by_label(app.button, 'Save purchase')
    assert not any(b.label == 'Save and add another' for b in app.button)


def test_add_another_keeps_side_and_currency_but_clears_charges_and_supports_switching(tmp_path):
    from test_history_ui import launch, balance_values
    path = tmp_path/'holdings.csv'
    path.write_text('id,name,shares\nsample,Invented fund,8\n')
    app = launch(tmp_path)
    enter_trade(app, 'sell', date(2024, 1, 3), '2', '15')
    by_label(app.selectbox, 'Trade currency').set_value('USD').run()
    by_label(app.text_input, 'Fees').set_value('1').run()
    by_label(app.text_input, 'Taxes paid / withheld').set_value('2').run()
    by_label(app.button, 'Save and add another').click().run()
    assert not app.error and not app.exception
    assert by_label(app.selectbox, 'Transaction').value == 'sell'
    assert by_label(app.selectbox, 'Trade currency').value == 'USD'
    assert by_label(app.text_input, 'Quantity sold').value == ''
    assert by_label(app.date_input, 'Trade date').value == date.today()
    assert by_label(app.text_input, 'Fees').value == '0'
    assert by_label(app.text_input, 'Taxes paid / withheld').value == '0'
    by_label(app.selectbox, 'Transaction').select('buy').run()
    by_label(app.text_input, 'Quantity bought').set_value('10').run()
    by_label(app.text_input, 'Unit price').set_value('11').run()
    by_label(app.date_input, 'Trade date').set_value(None).run()
    by_label(app.button, 'Save and add another').click().run()
    assert app.error and by_label(app.text_input, 'Quantity bought').value == '10'
    assert len(load_journal(tmp_path)[0].securities[0].records) == 1
    by_label(app.date_input, 'Trade date').set_value(date(2024, 1, 2)).run()
    by_label(app.button, 'Save and add another').click().run()
    assert not app.exception and not app.error
    assert by_label(app.selectbox, 'Transaction').value == 'buy'
    assert by_label(app.selectbox, 'Trade currency').value == 'USD'
    saved = load_journal(tmp_path)
    sale, buy = saved[0].securities[0].records
    assert sale.kind == 'sell' and [c.amount for c in sale.charges] == [1, 2]
    assert buy.kind == 'buy' and not buy.charges and buy.currency == 'USD'
    by_label(app.button, 'Review transactions (2)').click().run()
    assert not app.error and not app.exception
    assert balance_values(app, 'after')[0] == '8'
    assert load_journal(tmp_path) == saved


def test_add_another_retains_review_selection(tmp_path):
    from test_history_ui import launch, edit_selection, expand_transactions
    path = tmp_path/'holdings.csv'
    path.write_text('id,name,shares\nsample,Invented fund,8\n')
    app = launch(tmp_path)
    for count in ('8', '4'):
        enter_trade(app, 'buy', date(2024, 1, 1), count, '12')
        by_label(app.button, 'Save and review').click().run()
    edit_selection(app, omitted=(0,))
    by_label(app.button, 'Review against portfolio').click().run()
    enter_trade(app, 'buy', date(2024, 1, 2), '4', '20')
    by_label(app.button, 'Save and add another').click().run()
    by_label(app.button, 'Review transactions (2)').click().run()
    entries, summary = expand_transactions(app, 2)
    assert entries.Shares.tolist() == ['+4', '+4']
    assert summary.values.tolist() == [['0', '+8', '8']]
    assert not load_journal(tmp_path)[0].securities[0].active


def test_other_transaction_can_continue_historical_trades(tmp_path):
    from test_history_ui import launch, balance_values
    path = tmp_path/'holdings.csv'
    path.write_text('id,name,shares\nsample,Invented fund,8\n')
    app = launch(tmp_path)
    by_label(app.button, 'Other transaction').click().run()
    by_label(app.date_input, 'Transaction date').set_value(date(2024, 1, 1)).run()
    by_label(app.text_input, 'Quantity').set_value('8').run()
    by_label(app.text_input, 'Unit price').set_value('20').run()
    by_label(app.text_input, 'Currency').set_value('USD').run()
    by_label(app.button, 'Save and add another').click().run()
    assert not app.error and not app.exception
    assert by_label(app.text_input, 'Currency').value == 'USD'
    assert by_label(app.text_input, 'Quantity').value == ''
    assert by_label(app.date_input, 'Transaction date').value == date.today()
    by_label(app.button, 'Review transactions (1)').click().run()
    assert balance_values(app, 'after')[0] == '8'


def test_add_another_in_german_leaves_applied_balance_unchanged(tmp_path):
    from test_history_ui import launch, fixture
    from portfolio_app.localization import PresentationPreferences

    fixture(tmp_path)
    book, = load_journal(tmp_path)[0].securities
    app = launch(tmp_path)
    enter_trade(app, 'buy', date(2024, 1, 2), '2', '15')
    assert not any(b.label == 'Save and add another' for b in app.button)
    by_label(app.button, 'Record as existing history').click().run()
    app.session_state['app_presentation'] = PresentationPreferences('de', 'de-DE')
    app.run()
    by_label(app.button, 'Speichern und weitere erfassen').click().run()
    assert not app.exception and not app.error
    assert by_label(app.button, 'Speichern und abgleichen').proto.type == 'primary'
    saved, revision = load_journal(tmp_path)
    assert saved.securities[0].active_ids == book.active_ids
    assert len(saved.securities[0].records) == 2
    assert effective_holdings(read_snapshot(tmp_path/'holdings.csv').holdings, saved.securities).iloc[0].shares == 10
    by_label(app.button, 'Transaktionen abgleichen (1)').click().run()
    assert not app.exception and not app.error
    assert by_label(app.button, 'Verlauf übernehmen')
    assert load_journal(tmp_path)[1] == revision
