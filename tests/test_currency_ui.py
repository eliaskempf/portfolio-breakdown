"""Currency flows in the release interface, with invented workspaces only."""
import pytest
from portfolio_app.demo_data.demo import create_demo_data
from portfolio_app.portfolio.portfolio_settings import load_settings, save_settings
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.performance.cost_basis import active_components, resolve_cost
from test_startup import launch_workspaces
from test_ui import by_label, launch, position_action, activate
from test_onboarding_ui import add_category


@pytest.mark.parametrize('currency', ['EUR', 'USD', 'GBP'])
def test_manual_setup_skip_persists_currency_and_default(tmp_path, currency):
    personal = tmp_path / 'invented'
    demo = create_demo_data(tmp_path / 'demo')
    app = launch_workspaces(personal, demo)
    by_label(app.button, 'Start my portfolio').click().run()
    app.selectbox(key='onboarding_currency').set_value(currency).run()
    by_label(app.button, 'Skip setup').click().run()
    assert not app.exception
    assert load_settings(personal).reporting_currency == currency
    by_label(app.button, 'Not now').click().run()
    by_label(app.button, 'Settings').click().run()
    assert any(item.value == f'Portfolio currency · {currency}' for item in app.text)
    by_label(app.button, 'Done').click().run()
    activate(app, 'Positions')
    by_label(app.button, 'Add position').click().run()
    assert by_label(app.selectbox, 'Trade currency').value == currency
    by_label(app.button, 'Enter without purchase history').click().run()
    assert by_label(app.selectbox, 'Buy-in currency').value == currency
    by_label(app.button, 'Cancel').click().run()
    assert load_settings(personal).reporting_currency == currency


def test_review_categories_preserves_currency_through_modal_unmount(tmp_path):
    personal = tmp_path / 'invented'
    app = launch_workspaces(personal, create_demo_data(tmp_path / 'demo'))
    by_label(app.button, 'Start my portfolio').click().run()
    app.selectbox(key='onboarding_currency').set_value('GBP').run()
    add_category(app, 'Invented core', 100)
    app.run()
    assert any('Portfolio currency: GBP' in item.value for item in app.caption)
    by_label(app.button, 'Save categories & continue').click().run()
    assert not app.exception
    assert load_settings(personal).reporting_currency == 'GBP'
    assert by_label(app.selectbox, 'Trade currency').value == 'GBP'
    by_label(app.button, 'Enter without purchase history').click().run()
    assert by_label(app.selectbox, 'Buy-in currency').value == 'GBP'
    by_label(app.button, 'Finish later').click().run()
    assert load_settings(personal).reporting_currency == 'GBP'


def change_review(app, target):
    by_label(app.button, 'Settings').click().run()
    by_label(app.button, 'Change currency…').click().run()
    by_label(app.get('button_group'), 'Portfolio currency').set_value(target).run()
    assert not app.exception


def test_currency_change_cancel_then_exclusions_and_roundtrip(tmp_path):
    directory = create_demo_data(tmp_path / 'demo')
    original = (directory / 'holdings.csv').read_bytes()
    app = launch(directory, 'Overview')
    change_review(app, 'USD')
    assert any('excluded from gains' in warning.value for warning in app.warning)
    assert not any('unsaved position edit' in warning.value for warning in app.warning)
    by_label(app.button, 'Cancel currency change').click().run()
    assert load_settings(directory).reporting_currency == 'EUR'
    change_review(app, 'USD')
    by_label(app.button, 'Apply currency change').click().run()
    assert not app.exception
    assert app.metric[0].value == '$103,538.17'
    assert (directory / 'holdings.csv').read_bytes() == original
    for tab in ['Positions', 'Exposure', 'Rebalance', 'Overview']:
        activate(app, tab)
        assert not app.exception
    change_review(app, 'EUR')
    by_label(app.button, 'Apply currency change').click().run()
    assert app.metric[0].value == '€93,184.35'
    assert (directory / 'holdings.csv').read_bytes() == original


def test_currency_estimates_need_review_and_confirmation(tmp_path):
    from datetime import datetime, timezone
    import json

    directory = create_demo_data(tmp_path / 'demo')
    # This test reviews current FX. The static prices use an old example date.
    path = directory / 'demo_prices.json'
    data = json.loads(path.read_text())
    for quote in data['fx'].values():
        quote['observed_at'] = datetime.now(timezone.utc).isoformat()
    path.write_text(json.dumps(data))
    app = launch(directory, 'Overview')
    change_review(app, 'USD')
    app.multiselect(key='currency_estimate_selection').set_value(['position-0']).run()
    assert by_label(app.button, 'Apply currency change').disabled
    by_label(app.button, 'Review FX estimates').click().run()
    assert not app.exception
    assert by_label(app.button, 'Apply currency change').disabled
    by_label(app.checkbox, 'Use these FX estimates for the selected positions').check().run()
    by_label(app.button, 'Apply currency change').click().run()
    assert not app.exception
    assert load_settings(directory).reporting_currency == 'USD'
    row = read_snapshot(directory / 'holdings.csv').holdings.iloc[0]
    assert resolve_cost(active_components(row), 'USD').estimated
    app.session_state['workspace_notifications'] = True
    app.run()
    assert any('estimated FX costs' in item.value for item in app.markdown)
    restarted = launch(directory, 'Overview')
    restarted.session_state['workspace_notifications'] = True
    restarted.run()
    assert any('estimated FX costs' in item.value for item in restarted.markdown)


def test_foreign_buy_in_controls_supplied_rate_and_restart(tmp_path):
    directory = create_demo_data(tmp_path / 'demo')
    save_settings(directory, 'GBP', None)
    app = launch(directory, 'Positions')
    position_action(app, 'Add position')
    by_label(app.button, 'Manual entry').click().run()
    by_label(app.text_input, 'Instrument name').set_value('Invented currency test')
    by_label(app.text_input, 'Quantity held (total)').set_value('2')
    by_label(app.text_input, 'Average buy-in per unit (optional)').set_value('100')
    by_label(app.selectbox, 'Buy-in currency').set_value('USD').run()
    assert any('excluded from gains' in w.value for w in app.warning)
    by_label(app.selectbox, 'Purchase conversion').set_value('Exchange rate').run()
    by_label(app.number_input, '1 USD in GBP').set_value(.75).run()
    by_label(app.button, 'Save position').click().run()
    assert not app.exception
    row = read_snapshot(directory / 'holdings.csv').holdings.iloc[-1]
    assert resolve_cost(active_components(row), 'GBP').amount == 150
    assert row.acquisition_currency == 'USD' and row.acquisition_price == 100


@pytest.mark.parametrize('target,rate,expected', [('USD', '1.2', 300), ('GBP', '0.8', 200)])
def test_linked_total_cost_conversion_and_metadata_edit_preserve_evidence(tmp_path, target, rate, expected):
    directory = create_demo_data(tmp_path / 'demo')
    save_settings(directory, target, None)
    app = launch(directory, 'Positions')
    position_action(app, 'Add position')
    by_label(app.button, 'Manual entry').click().run()
    by_label(app.text_input, 'Instrument name').set_value('Invented linked cost')
    by_label(app.text_input, 'Quantity held (total)').set_value('2.5').run()
    by_label(app.text_input, 'Total buy-in (optional)').set_value('250').run()
    by_label(app.selectbox, 'Buy-in currency').set_value('EUR').run()
    by_label(app.selectbox, 'Purchase conversion').set_value('Exchange rate').run()
    by_label(app.number_input, f'1 EUR in {target}').set_value(float(rate)).run()
    by_label(app.button, 'Save position').click().run()
    assert not app.exception and not app.error, [item.value for item in app.error]
    row = read_snapshot(directory / 'holdings.csv').holdings.iloc[-1]
    parts = active_components(row)
    assert resolve_cost(parts, target).amount == expected
    assert row.shares == 2.5 and row.acquisition_price == 100
    # Open this exact synthetic position through the same editor request state.
    app.session_state['position_edit_selected'] = row.position_id
    app.session_state['position_edit_action'] = 'Edit position'
    app.session_state['position_edit_dialog'] = True
    app.run()
    by_label(app.get('button_group'), 'Edit position').set_value('Details').run()
    assert not any(field.label == 'Quantity held (total)' for field in app.text_input)
    by_label(app.text_input, 'Instrument name').set_value('Invented renamed cost').run()
    by_label(app.button, 'Save position').click().run()
    assert not app.exception and not app.error, [item.value for item in app.error]
    saved = read_snapshot(directory / 'holdings.csv').holdings.iloc[-1]
    assert active_components(saved) == parts
    from portfolio_app.portfolio.holdings import load_holdings
    current = load_holdings(directory / 'holdings.csv').iloc[-1]
    assert current['name'] == 'Invented renamed cost' and active_components(current) == parts


@pytest.mark.parametrize('rate,expected', [('0.75', 225), ('', None)])
def test_legacy_purchase_costs_keep_original_currency_and_rates_on_edit(tmp_path, rate, expected):
    from legacy_purchase_fixtures import seed_legacy_batch
    path = tmp_path / 'holdings.csv'
    save_settings(tmp_path, 'GBP', None)
    rows = [dict(date='', shares='2.5', price='100', fees='0', fx_rate=rate),
            dict(date='', shares='0.5', price='100', fees='0', fx_rate=rate)]
    seed_legacy_batch(path, dict(name='Invented converted purchases'), rows,
                      currency='USD', reporting_currency='GBP', expected_revision=None)
    app = launch(tmp_path, 'Positions')
    position_action(app, 'Edit position')
    by_label(app.text_input, 'Instrument name').set_value('Renamed converted purchases').run()
    by_label(app.button, 'Save position').click().run()
    assert not app.exception and not app.error
    row = read_snapshot(path).holdings.iloc[0]
    assert row['name'] == 'Renamed converted purchases'
    parts = active_components(row)
    assert len(parts) == 2
    assert all(part['currency'] == 'USD' for part in parts)
    assert resolve_cost(parts, 'GBP').amount == expected
    assert row.shares == 3 and row.acquisition_price == 100
