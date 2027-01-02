"""Only explicitly invented positions and purchase inputs in temporary workspaces."""
from decimal import Decimal

import pandas as pd
import pytest

from portfolio_app.portfolio.holdings import DataError, load_holdings
from portfolio_app.portfolio.position_entry import compact_decimal, decimal_input, linked_costs
from test_instrument_ui import launch_editor
from test_ui import by_label, position_action


@pytest.mark.parametrize('text,expected', [('12,5', '12.5'), ('.125', '0.125'), ('0', '0'), ('0.000000000123456789', '0.000000000123456789')])
def test_decimal_precision_and_display(text, expected):
    amount = decimal_input(text, 'Quantity')
    assert amount == Decimal(expected)
    assert compact_decimal(amount) == expected


@pytest.mark.parametrize('text', ['', '-1', 'NaN', 'inf', '1,000.5', '1e3', '1000000000000000001'])
def test_invalid_decimal_rejected(text):
    with pytest.raises(DataError):
        decimal_input(text, 'Quantity')


def test_optional_blank_and_cost_authority():
    assert decimal_input('', 'Cost', optional=True) is None
    assert linked_costs(Decimal(3), Decimal(10), 'average') == (Decimal(10), Decimal(30))
    assert linked_costs(Decimal(4), Decimal(30), 'total') == (Decimal('7.5'), Decimal(30))
    assert linked_costs(Decimal(0), Decimal(10), 'average') == (Decimal(10), Decimal(0))
    assert linked_costs(None, Decimal(30), 'total') == (None, Decimal(30))
    with pytest.raises(DataError, match='greater than zero'):
        linked_costs(Decimal(0), Decimal(30), 'total')


def test_linked_costs_switch_authority_clear_and_validation(tmp_path):
    app = launch_editor(tmp_path / 'holdings.csv', manual=True)
    field = lambda label: by_label(app.text_input, label)
    assert field('Quantity held (total)').value == ''
    field('Quantity held (total)').set_value('2,5').run()
    field('Average buy-in per unit (optional)').set_value('12.34').run()
    assert field('Total buy-in (optional)').value == '30.85'
    field('Quantity held (total)').set_value('5').run()
    assert field('Total buy-in (optional)').value == '61.7'
    field('Total buy-in (optional)').set_value('100').run()
    assert field('Average buy-in per unit (optional)').value == '20'
    field('Quantity held (total)').set_value('4').run()
    assert field('Average buy-in per unit (optional)').value == '25'
    field('Total buy-in (optional)').set_value('bad').run()
    assert any('nonnegative decimal' in error.value for error in app.error)
    by_label(app.button, 'Clear buy-in').click().run()
    assert field('Average buy-in per unit (optional)').value == ''
    assert field('Total buy-in (optional)').value == ''
    assert not app.exception


@pytest.mark.parametrize('label', [
    'Quantity held (total)', 'Average buy-in per unit (optional)',
    'Total buy-in (optional)', 'Clear buy-in',
])
def test_closed_position_ignores_delayed_cost_callback(tmp_path, monkeypatch, label):
    path = tmp_path / 'holdings.csv'
    app = launch_editor(path, manual=True)
    widget = by_label(app.button if label == 'Clear buy-in' else app.text_input, label)
    metadata = app.session_state._state._state._new_widget_state.widget_metadata[widget.proto.id]
    by_label(app.button, 'Cancel').click().run()
    # A queued field event may arrive after the dialog cleared all its draft state.
    closed_state = {}
    monkeypatch.setattr('portfolio_app.interface.views.positions.position_entry_ui.st.session_state', closed_state)
    metadata.callback(*(metadata.callback_args or ()), **(metadata.callback_kwargs or {}))
    assert closed_state == {}
    assert not path.exists()


def test_unchanged_edit_retains_exact_csv_decimal_and_unlabelled_cost(tmp_path):
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,shares,acquisition_price\na,Invented precision,1.234567890123456789,2.34567890123456789\n')
    app = launch_editor(path, action='Edit position')
    by_label(app.button, 'Save position').click().run()
    assert not app.exception and not app.error
    row = pd.read_csv(path, dtype=str, keep_default_na=False).iloc[0]
    assert row.shares == '1.234567890123456789'
    assert row.acquisition_price == '2.34567890123456789'
    assert row.acquisition_currency == ''


def test_existing_holding_saves_direct_cost_and_metadata_without_purchases(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal
    path = tmp_path / 'holdings.csv'
    app = launch_editor(path, manual=True)
    by_label(app.text_input, 'Instrument name').set_value('Invented holding')
    by_label(app.text_input, 'Account / broker (optional)').set_value('Synthetic account')
    by_label(app.number_input, 'Target allocation % (optional)').set_value(25.)
    by_label(app.text_input, 'Quantity held (total)').set_value('7').run()
    by_label(app.text_input, 'Average buy-in per unit (optional)').set_value('50').run()
    assert not any(item.label == 'Calculate from purchases' for item in app.checkbox)
    assert by_label(app.text_input, 'Total buy-in (optional)').value == '350'
    by_label(app.button, 'Save position').click().run()
    assert not app.exception and not app.error
    saved = load_holdings(path).iloc[0]
    assert saved.shares == 7 and saved.acquisition_price == 50
    assert saved.account == 'Synthetic account' and saved.target_allocation == .25
    assert not saved.get('purchase_history')
    book, = load_journal(tmp_path)[0].securities
    event, = book.records
    assert book.active and event.kind == 'opening' and event.quantity == 7
    assert Decimal(event.costs[0]['amount']) == 350


@pytest.mark.parametrize('shares,should_save', [('2', True), ('-1', False)])
def test_summary_unknown_cost_and_invalid_quantity(tmp_path, shares, should_save):
    path = tmp_path / 'holdings.csv'
    app = launch_editor(path, manual=True)
    by_label(app.text_input, 'Instrument name').set_value('Invented holding')
    by_label(app.text_input, 'Quantity held (total)').set_value(shares).run()
    by_label(app.button, 'Save position').click().run()
    assert not app.exception
    assert path.exists() == should_save
    if should_save:
        saved = load_holdings(path).iloc[0]
        assert pd.isna(saved.acquisition_price)
        assert not saved.get('purchase_history')
    else:
        assert app.error


def test_summary_save_rejects_stale_draft(tmp_path):
    path = tmp_path / 'holdings.csv'
    app = launch_editor(path, manual=True)
    by_label(app.text_input, 'Instrument name').set_value('Invented stale holding')
    by_label(app.text_input, 'Quantity held (total)').set_value('2').run()
    external = 'id,name,shares\nexternal,Invented external change,3\n'
    path.write_text(external)
    by_label(app.button, 'Save position').click().run()
    assert path.read_text() == external
    assert any('Holdings changed' in item.value for item in app.warning)


def test_quantity_and_total_in_one_edit_use_the_entered_total(tmp_path):
    app = launch_editor(tmp_path / 'holdings.csv', manual=True)
    by_label(app.text_input, 'Quantity held (total)').set_value('5')
    by_label(app.text_input, 'Total buy-in (optional)').set_value('563').run()
    assert by_label(app.text_input, 'Total buy-in (optional)').value == '563'
    assert by_label(app.text_input, 'Average buy-in per unit (optional)').value == '112.6'
    by_label(app.text_input, 'Quantity held (total)').set_value('10')
    by_label(app.text_input, 'Average buy-in per unit (optional)').set_value('5').run()
    assert by_label(app.text_input, 'Total buy-in (optional)').value == '50'


@pytest.mark.parametrize('average,total', [('112.6', '563'), ('', '')])
def test_dismissal_keeps_last_rendered_buy_in_even_if_widgets_revert(monkeypatch, average, total):
    from types import SimpleNamespace
    from portfolio_app.interface.views.positions import position_ui

    fields = {'position_edit_fields_shares': '5', 'position_edit_fields_cost_source': 'total',
              'position_edit_fields_buy_in': average, 'position_edit_fields_total_buy_in': total}
    state = dict(fields, position_edit_action='Add position', position_edit_dialog=True)
    monkeypatch.setattr(position_ui, 'st', SimpleNamespace(session_state=state))
    position_ui._remember_draft()
    # Native dismissal may send the previous browser values after a linked edit.
    state.update(position_edit_fields_buy_in='' if average else '10',
                 position_edit_fields_total_buy_in='' if total else '50')
    position_ui._dismiss()
    assert state['position_draft'] == fields
    assert not state['position_edit_dialog']


def test_new_position_does_not_inherit_summary_draft(tmp_path):
    app = launch_editor(tmp_path / 'holdings.csv', manual=True)
    by_label(app.text_input, 'Quantity held (total)').set_value('2').run()
    by_label(app.text_input, 'Total buy-in (optional)').set_value('20').run()
    by_label(app.button, 'Cancel').click().run()
    position_action(app, 'Add position')
    assert by_label(app.text_input, 'Quantity held (total)').value == ''
    assert by_label(app.text_input, 'Total buy-in (optional)').value == ''


def test_new_buy_in_offers_reporting_currencies_and_saves(tmp_path):
    currency = 'EUR'
    path = tmp_path / 'holdings.csv'
    app = launch_editor(path, manual=True)
    assert by_label(app.selectbox, 'Buy-in currency').value == 'EUR'
    assert not any(item.label == 'Buy-in currency' for item in app.text_input)
    by_label(app.text_input, 'Instrument name').set_value('Invented foreign cost')
    by_label(app.text_input, 'Quantity held (total)').set_value('2').run()
    by_label(app.text_input, 'Average buy-in per unit (optional)').set_value('12.5').run()
    assert by_label(app.selectbox, 'Buy-in currency').options == ['EUR', 'USD', 'GBP']
    assert by_label(app.text_input, 'Average buy-in per unit (optional)').value == '12.5'
    assert by_label(app.text_input, 'Total buy-in (optional)').value == '25'
    by_label(app.button, 'Save position').click().run()
    assert not app.exception and not app.error
    saved = load_holdings(path).iloc[0]
    assert saved.acquisition_currency == currency
    assert saved.acquisition_price == 12.5


@pytest.mark.parametrize('currency', ['GBP', 'ISK', ''])
def test_existing_cost_currency_is_preserved_even_outside_picker_defaults(tmp_path, currency):
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,shares,acquisition_price,acquisition_currency\n'
                    f'a,Invented historical holding,2,12.5,{currency}\n')
    app = launch_editor(path, action='Edit position')
    assert by_label(app.selectbox, 'Buy-in currency').value == currency
    if currency:
        assert not by_label(app.selectbox, 'Buy-in currency').disabled
        assert any('excluded from gains' in item.value for item in app.warning)
    by_label(app.button, 'Save position').click().run()
    assert not app.exception and not app.error
    saved = load_holdings(path).iloc[0]
    assert saved.acquisition_currency == currency
    assert saved.acquisition_price == 12.5
