"""First-use choices use isolated, invented workspaces and existing save flows."""
import pytest

from portfolio_app.demo_data.demo import create_demo_data
from portfolio_app.portfolio.positions import read_snapshot
from test_startup import launch_workspaces
from test_ui import activate, by_label


def add_category(app, name, target=None):
    by_label(app.text_input, 'Category name').set_value(name)
    if target is not None:
        by_label(app.number_input, 'Target (%) · optional').set_value(target)
    by_label(app.button, 'Add category').click().run()
    assert not app.exception


def test_welcome_demo_and_manual_save_are_isolated(tmp_path):
    personal = tmp_path / 'invented-personal'
    demo = create_demo_data(tmp_path / 'demo')
    app = launch_workspaces(personal, demo)
    assert not app.exception and not app.tabs
    assert {button.label for button in app.button} >= {'Explore demo', 'Start my portfolio'}
    assert 'Import' not in {button.label for button in app.button}
    by_label(app.button, 'Explore demo').click().run()
    assert not app.exception
    assert by_label(app.selectbox, 'Portfolio workspace').value == 'Demo portfolio'
    assert app.metric[0].value == '€93,184.35'
    assert not (personal / 'holdings.csv').exists()
    by_label(app.selectbox, 'Portfolio workspace').set_value('My portfolio').run()
    by_label(app.button, 'Start my portfolio').click().run()
    by_label(app.button, 'Skip setup').click().run()
    assert app.session_state['main_tabs'] == 'Overview'
    assert not any('planning inputs' in item.value for item in app.info)
    by_label(app.button, 'Add position').click().run()
    assert app.session_state['main_tabs'] == 'Positions'
    by_label(app.button, 'Enter without purchase history').click().run()
    assert not app.exception
    by_label(app.button, 'Manual entry').click().run()
    by_label(app.text_input, 'Instrument name').set_value('Invented first position')
    by_label(app.text_input, 'Quantity held (total)').set_value(str(2.)).run()
    by_label(app.button, 'Save position').click().run()
    assert not app.exception
    assert read_snapshot(personal / 'holdings.csv').holdings.shares.tolist() == [2.]
    assert read_snapshot(demo / 'holdings.csv').holdings.shares.iloc[0] == pytest.approx(449.6327)
    restarted = launch_workspaces(personal, demo)
    assert not restarted.exception and restarted.tabs
    assert 'Explore demo' not in {button.label for button in restarted.button}


def test_import_choice_and_workspace_switch_clear_first_use_state(tmp_path):
    personal = tmp_path / 'invented-personal'
    demo = create_demo_data(tmp_path / 'demo')
    app = launch_workspaces(personal, demo)
    by_label(app.button, 'Start my portfolio').click().run()
    by_label(app.button, 'Skip setup').click().run()
    assert app.session_state['main_tabs'] == 'Overview'
    activate(app, 'Positions')
    by_label(app.button, 'Import').click().run()
    assert not app.exception
    assert app.session_state['main_tabs'] == 'Positions'
    assert app.session_state['positions_workflow'] == 'Import'
    assert app.get('file_uploader')
    assert not (personal / 'holdings.csv').exists()
    by_label(app.selectbox, 'Portfolio workspace').set_value('Demo portfolio').run()
    by_label(app.selectbox, 'Portfolio workspace').set_value('My portfolio').run()
    assert not app.exception and not app.tabs
    assert 'onboarding_started' not in app.session_state.to_dict()
    assert not any(key.startswith('import_') for key in app.session_state.to_dict())


def test_live_demo_uses_normal_market_mode_and_preserves_workspace_isolation(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from test_ui import activate
    from portfolio_app.market.history import HistoryResult
    from types import SimpleNamespace
    personal = tmp_path / 'invented-personal'
    live = create_demo_data(tmp_path / 'live', live=True)
    fixture = create_demo_data(tmp_path / 'offline')
    calls = []
    monkeypatch.setattr('portfolio_app.funds.etf_refresh.coordinator.schedule',
                        lambda *a, **kw: calls.append(kw['demo']))
    app = AppTest.from_string(
        'from pathlib import Path\n'
        'from portfolio_app.interface.ui import render_app\n'
        'from portfolio_app.market.prices import PriceService, StaticProvider\n'
        f'prices = PriceService(StaticProvider(Path({str(fixture / "demo_prices.json")!r})))\n'
        f'render_app(Path({str(personal)!r}), demo_dir=Path({str(live)!r}), demo=True, price_service=prices)\n',
        default_timeout=15,
    ).run()
    assert not app.exception and app.tabs
    assert calls and not any(calls)
    assert not by_label(app.button, 'Refresh prices').disabled
    assert any('Public market data' in caption.value for caption in app.caption)
    initial = (live / 'holdings.csv').read_bytes()
    by_label(app.button, 'Refresh prices').click().run()
    assert (live / 'holdings.csv').read_bytes() == initial
    assert not (personal / 'holdings.csv').exists()
    # Opening a live demo position must use the ordinary history path.
    requested = []
    def history(directory):
        requested.append(directory)
        return SimpleNamespace(get=lambda *a, **kw: HistoryResult(note='Injected public-history path'),
                               pending=lambda *a: False)
    monkeypatch.setattr('portfolio_app.interface.views.positions.position_detail.history_for', history)
    snapshot = read_snapshot(live / 'holdings.csv')
    app.session_state['position_edit_selected'] = snapshot.holdings.position_id.iloc[0]
    app.session_state['position_edit_dialog'] = True
    app.session_state['position_edit_action'] = 'Details'
    activate(app, 'Positions')
    assert not app.exception
    assert requested == [live]
    assert any('Injected public-history path' in warning.value for warning in app.warning)
    by_label(app.selectbox, 'Portfolio workspace').set_value('My portfolio').run()
    assert not app.exception and not app.tabs


def test_live_demo_loading_failure_retry_and_ready_preserve_workspace(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from portfolio_app.market.prices import PriceService, StaticProvider, UnavailableProvider
    from portfolio_app.demo_data.demo import live_demo_pending
    import streamlit as st

    personal = tmp_path / 'invented-personal'
    live = create_demo_data(tmp_path / 'live', live=True)
    fixture = create_demo_data(tmp_path / 'offline')
    seed = (live / 'holdings.csv').read_bytes()
    phase = {'pending': True, 'ready': False}
    monkeypatch.setattr('portfolio_app.funds.etf_refresh.coordinator.schedule', lambda *a, **kw: None)
    monkeypatch.setattr('portfolio_app.interface.ui.market_coordinator.pending', lambda *a: phase['pending'])
    monkeypatch.setattr('portfolio_app.interface.ui.prices_for', lambda *a: PriceService(
        StaticProvider(fixture / 'demo_prices.json') if phase['ready'] else UnavailableProvider()))
    monkeypatch.setattr('portfolio_app.interface.ui.render_strategic_overview', lambda *a, **kw: st.write('Invented overview ready'))
    app = AppTest.from_string(
        'from pathlib import Path\nfrom portfolio_app.interface.ui import render_app\n'
        f'render_app(Path({str(personal)!r}), demo_dir=Path({str(live)!r}))\n', default_timeout=15).run()
    by_label(app.button, 'Explore demo').click().run()
    assert not app.exception and not app.tabs
    assert app.status[0].label == 'Preparing your demo…'
    assert app.status[0].state == 'running'
    assert not any('Saved quotes' in caption.value for caption in app.caption)
    assert (live / 'holdings.csv').read_bytes() == seed

    phase['pending'] = False
    app.run()
    assert not app.exception and not app.status
    assert any('Refresh prices' in warning.value for warning in app.warning)
    assert not by_label(app.button, 'Refresh prices').disabled
    assert live_demo_pending(live)

    phase.update(pending=True, ready=False)
    by_label(app.button, 'Refresh prices').click().run()
    assert app.status[0].state == 'running'
    phase.update(pending=False, ready=True)
    app.run()
    assert not app.exception and not app.status
    assert app.tabs and app.tabs[0].label == 'Overview'
    assert not live_demo_pending(live)
    assert not (personal / 'holdings.csv').exists()


def test_recovery_controls_remain_available_with_invalid_holdings(tmp_path):
    from streamlit.testing.v1 import AppTest
    (tmp_path / 'holdings.csv').write_text('id,name,shares\ninvented,Invented broken input,invalid\n', encoding='utf-8')
    app = AppTest.from_string(
        'from pathlib import Path\nfrom portfolio_app.interface.ui import render_app\n'
        f'render_app(Path({str(tmp_path)!r}), demo=True)\n', default_timeout=15,
    ).run()
    assert not app.exception and app.error
    assert 'Open portfolio folder' in {button.label for button in app.button}
    assert 'Stop application' not in {button.label for button in app.button}


def test_guided_categories_targets_and_first_physical_position(tmp_path):
    from portfolio_app.portfolio.allocation import load_allocation
    from portfolio_app.market.prices import PriceService, UnavailableProvider
    from portfolio_app.portfolio.valuation import value_holdings
    personal = tmp_path / 'invented-personal'
    app = launch_workspaces(personal, create_demo_data(tmp_path / 'demo'))
    by_label(app.button, 'Start my portfolio').click().run()
    assert by_label(app.text_input, 'Category name').value == ''
    add_category(app, 'Invented equities', 80.)
    add_category(app, 'Invented gold', 30.)
    by_label(app.button, 'Save categories & continue').click().run()
    assert app.error and not (personal / 'allocation.yaml').exists()
    by_label(app.number_input, 'Target 2 (%)').set_value(20.).run()
    assert not (personal / 'allocation.yaml').exists()
    by_label(app.button, 'Keep editing').click().run()
    assert by_label(app.text_input, 'Category 1').value == 'Invented equities'
    assert by_label(app.number_input, 'Target 2 (%)').value == 20.
    by_label(app.button, 'Save categories & continue').click().run()
    assert not app.exception
    config = load_allocation(personal / 'allocation.yaml')
    assert [b.target for b in config.buckets] == [.8, .2]
    assert by_label(app.text_input, 'Quantity bought')
    by_label(app.button, 'Enter without purchase history').click().run()
    by_label(app.get('button_group'), 'Position type').set_value('Physical asset').run()
    assert by_label(app.selectbox, 'Valuation method').value == 'Gold spot price'
    by_label(app.selectbox, 'Valuation method').set_value('Manual price').run()
    by_label(app.selectbox, 'Quantity unit').set_value('units').run()
    by_label(app.text_input, 'Instrument name').set_value('Invented gold coins')
    by_label(app.text_input, 'Quantity held (total)').set_value(str(2.5)).run()
    by_label(app.number_input, 'Current unit price (optional)').set_value(2000.)
    gold = next(b.id for b in config.buckets if b.name == 'Invented gold')
    by_label(app.selectbox, 'Category (optional)').set_value(gold)
    by_label(app.button, 'Save position').click().run()
    assert not app.exception and not app.error
    saved = read_snapshot(personal / 'holdings.csv').holdings
    row = saved.iloc[0]
    assert row.quantity_unit == 'units' and row.instrument_type == 'physical'
    assert row.ticker == '' and row.bucket_id == gold
    assert row.manual_price == 2000.
    assert value_holdings(saved, PriceService(UnavailableProvider())).current_value_reporting.iloc[0] == 5000.
    assert app.session_state['onboarding_step'] == 'done'
    from portfolio_app.ledger.account_journal import load_journal
    book, = load_journal(personal)[0].securities
    assert book.position_id == row.position_id and book.active
    assert book.records[0].kind == 'opening' and book.records[0].quantity == 2.5


def test_guided_first_purchase_can_use_original_date(tmp_path):
    from datetime import date
    from portfolio_app.ledger.account_journal import load_journal

    personal = tmp_path / 'invented-personal'
    app = launch_workspaces(personal, create_demo_data(tmp_path / 'demo'))
    by_label(app.button, 'Start my portfolio').click().run()
    add_category(app, 'Invented core')
    by_label(app.button, 'Save categories & continue').click().run()
    by_label(app.button, 'Manual entry').click().run()
    by_label(app.text_input, 'Instrument name').set_value('Invented investment')
    by_label(app.date_input, 'Trade date').set_value(date(2021, 4, 6))
    by_label(app.text_input, 'Quantity bought').set_value('10')
    by_label(app.text_input, 'Unit price').set_value('25').run()
    by_label(app.button, 'Save purchase').click().run()
    assert not app.exception and not app.error
    opening, purchase = load_journal(personal)[0].securities[0].records
    assert opening.quantity == 0
    assert (purchase.kind, purchase.date, purchase.quantity) == ('buy', '2021-04-06', 10)


@pytest.mark.parametrize('started', [False, True])
def test_guided_entry_opens_transaction_import_and_keeps_purchase_draft(tmp_path, started):
    personal = tmp_path / 'invented-personal'
    app = launch_workspaces(personal, create_demo_data(tmp_path / 'demo'))
    by_label(app.button, 'Start my portfolio').click().run()
    add_category(app, 'Invented core')
    by_label(app.button, 'Save categories & continue').click().run()
    if started:
        by_label(app.text_input, 'Quantity bought').set_value('10').run()
    by_label(app.button, 'Import transaction CSV').click().run()
    assert not app.exception
    assert app.session_state['main_tabs'] == 'Positions'
    assert app.session_state['positions_workflow'] == 'Import'
    assert by_label(app.get('file_uploader'), 'Transaction CSV')
    assert not (personal / 'holdings.csv').exists()
    by_label(app.button, 'Back to positions').click().run()
    if started:
        by_label(app.button, 'Resume unsaved edit').click().run()
        assert by_label(app.text_input, 'Quantity bought').value == '10'
    else:
        assert by_label(app.button, 'Add position')
        assert not any(b.label == 'Resume unsaved edit' for b in app.button)


def test_guided_optional_targets_and_finish_later(tmp_path):
    from portfolio_app.portfolio.allocation import load_allocation
    personal = tmp_path / 'invented-personal'
    app = launch_workspaces(personal, create_demo_data(tmp_path / 'demo'))
    by_label(app.button, 'Start my portfolio').click().run()
    add_category(app, 'Invented reserve')
    by_label(app.button, 'Save categories & continue').click().run()
    assert not app.exception
    assert all(b.target is None for b in load_allocation(personal / 'allocation.yaml').buckets)
    by_label(app.get('button_group'), 'Position type').set_value('Physical asset').run()
    by_label(app.text_input, 'Instrument name').set_value('Invented unfinished holding').run()
    by_label(app.button, 'Finish later').click().run()
    assert not app.exception and not (personal / 'holdings.csv').exists()
    from test_ui import activate
    if any(button.label == 'Not now' for button in app.button):
        by_label(app.button, 'Not now').click().run()
    activate(app, 'Positions')
    assert by_label(app.button, 'Discard draft & add position')
    by_label(app.button, 'Resume unsaved edit').click().run()
    assert by_label(app.text_input, 'Instrument name').value == 'Invented unfinished holding'
    # Saved categories survive restarting an empty workspace; they are not overwritten.
    before = (personal / 'allocation.yaml').read_bytes()
    app = launch_workspaces(personal, create_demo_data(tmp_path / 'second-demo'))
    by_label(app.button, 'Start my portfolio').click().run()
    assert not app.exception and by_label(app.selectbox, 'Category (optional)')
    assert (personal / 'allocation.yaml').read_bytes() == before


def test_physical_unit_change_clears_amounts_and_edit_keeps_unit(tmp_path):
    from test_ui import position_action
    from portfolio_app.market.prices import PriceService, UnavailableProvider
    from portfolio_app.portfolio.valuation import value_holdings
    personal = tmp_path / 'invented-personal'
    app = launch_workspaces(personal, create_demo_data(tmp_path / 'demo'))
    by_label(app.button, 'Start my portfolio').click().run()
    by_label(app.button, 'Skip setup').click().run()
    assert app.session_state['main_tabs'] == 'Overview'
    activate(app, 'Positions')
    by_label(app.button, 'Add position').click().run()
    by_label(app.button, 'Enter without purchase history').click().run()
    by_label(app.get('button_group'), 'Position type').set_value('Physical asset').run()
    by_label(app.selectbox, 'Valuation method').set_value('Manual price').run()
    by_label(app.text_input, 'Instrument name').set_value('Invented silver sample')
    by_label(app.text_input, 'Quantity held (total)').set_value(str(2.)).run()
    by_label(app.number_input, 'Current unit price (optional)').set_value(2000.).run()
    by_label(app.selectbox, 'Quantity unit').set_value('grams').run()
    assert by_label(app.text_input, 'Quantity held (total)').value == ''
    assert by_label(app.number_input, 'Current unit price (optional)').value is None
    by_label(app.text_input, 'Quantity held (total)').set_value(str(10.)).run()
    by_label(app.number_input, 'Current unit price (optional)').set_value(60.)
    by_label(app.button, 'Save position').click().run()
    assert not app.exception and not app.error
    saved = read_snapshot(personal / 'holdings.csv').holdings
    assert value_holdings(saved, PriceService(UnavailableProvider())).current_value_reporting.iloc[0] == 600.
    position_action(app, 'Edit position')
    assert by_label(app.selectbox, 'Quantity unit').disabled
    assert by_label(app.selectbox, 'Quantity unit').value == 'grams'
    by_label(app.button, 'Save valuation').click().run()
    assert not app.exception
    assert read_snapshot(personal / 'holdings.csv').holdings.manual_price.iloc[0] == 60.


def test_existing_physical_holding_with_unknown_unit_is_not_assigned_ounces(tmp_path):
    from streamlit.testing.v1 import AppTest
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,shares,instrument_type\nmetal,Invented unspecified metal,10,physical\n', encoding='utf-8')
    app = AppTest.from_string(
        'from pathlib import Path\nimport streamlit as st\n'
        'from portfolio_app.portfolio.positions import read_snapshot\n'
        'from portfolio_app.interface.views.positions.position_ui import render_position_form\n'
        f'path=Path({str(path)!r})\n'
        'st.session_state["position_edit_selected"]="position-0"\n'
        'render_position_form(path,read_snapshot(path),[],action="Edit position")\n', default_timeout=15,
    ).run()
    assert not app.exception
    assert by_label(app.text_input, 'Quantity unit (optional)').value == ''
    by_label(app.button, 'Save position').click().run()
    assert not app.exception
    row = read_snapshot(path).holdings.iloc[0]
    assert row.quantity_unit == '' and row.shares == 10.


def test_guided_confirmation_saves_only_after_continue(tmp_path):
    from portfolio_app.portfolio.allocation import load_allocation
    personal = tmp_path / 'invented-personal'
    app = launch_workspaces(personal, create_demo_data(tmp_path / 'demo'))
    by_label(app.button, 'Start my portfolio').click().run()
    add_category(app, 'Invented core', 100.)
    assert not (personal / 'allocation.yaml').exists()
    by_label(app.button, 'Save categories & continue').click().run()
    assert not app.exception
    assert load_allocation(personal / 'allocation.yaml').buckets[0].target == 1.


def test_guided_duplicate_remove_partial_targets_and_skip(tmp_path):
    personal = tmp_path / 'invented-personal'
    app = launch_workspaces(personal, create_demo_data(tmp_path / 'demo'))
    by_label(app.button, 'Start my portfolio').click().run()
    add_category(app, 'Invented core', 60.)
    add_category(app, ' invented CORE ')
    assert app.error and len(app.session_state['onboarding_rows']) == 1
    add_category(app, 'Invented reserve')
    app.button(key='onboarding_remove_0').click().run()
    assert by_label(app.text_input, 'Category 1').value == 'Invented reserve'
    by_label(app.button, 'Skip setup').click().run()
    assert app.session_state['main_tabs'] == 'Overview'
    assert not app.exception and not (personal / 'allocation.yaml').exists()


def test_physical_gold_spot_save_edit_and_explicit_manual_switch(tmp_path):
    from portfolio_app.market.prices import PriceService
    from portfolio_app.portfolio.valuation import value_holdings
    from test_ui import position_action
    from datetime import datetime, timezone
    from types import SimpleNamespace
    personal = tmp_path / 'invented-gold'
    app = launch_workspaces(personal, create_demo_data(tmp_path / 'demo'))
    by_label(app.button, 'Start my portfolio').click().run()
    by_label(app.button, 'Skip setup').click().run()
    assert app.session_state['main_tabs'] == 'Overview'
    activate(app, 'Positions')
    by_label(app.button, 'Add position').click().run()
    by_label(app.button, 'Enter without purchase history').click().run()
    by_label(app.get('button_group'), 'Position type').set_value('Physical asset').run()
    assert by_label(app.selectbox, 'Valuation method').value == 'Gold spot price'
    assert by_label(app.selectbox, 'Quantity unit').value == 'troy oz'
    assert by_label(app.text_input, 'Instrument name').value == ''
    assert set(by_label(app.selectbox, 'Quantity unit').options) == {'troy oz', 'grams', 'kg'}
    by_label(app.selectbox, 'Quantity unit').set_value('kg').run()
    by_label(app.text_input, 'Quantity held (total)').set_value(str(.1)).run()
    by_label(app.text_input, 'Instrument name').set_value('Invented gold weight')
    by_label(app.button, 'Save position').click().run()
    assert not app.exception and not app.error
    row = read_snapshot(personal / 'holdings.csv').holdings.iloc[0]
    assert row.price_source == 'gold_spot' and row.quantity_unit == 'kg'
    assert row.shares == .1 and row.ticker == ''
    position_action(app, 'Edit position')
    assert by_label(app.selectbox, 'Valuation method').value == 'Gold spot price'
    assert by_label(app.selectbox, 'Quantity unit').disabled
    by_label(app.selectbox, 'Valuation method').set_value('Manual price').run()
    by_label(app.number_input, 'Current unit price (optional)').set_value(60000.)
    by_label(app.button, 'Save valuation').click().run()
    assert not app.exception and not app.error
    saved = read_snapshot(personal / 'holdings.csv').holdings
    assert saved.price_source.tolist() == ['']
    prices = PriceService(SimpleNamespace(price=lambda _: None), now=lambda: datetime.now(timezone.utc))
    assert value_holdings(saved, prices).current_value_reporting.tolist() == [6000.]
    position_action(app, 'Edit position')
    assert by_label(app.selectbox, 'Valuation method').value == 'Manual price'
    by_label(app.selectbox, 'Valuation method').set_value('Gold spot price').run()
    by_label(app.button, 'Save valuation').click().run()
    assert not app.exception and not app.error
    saved = read_snapshot(personal / 'holdings.csv').holdings
    assert saved.price_source.tolist() == ['gold_spot'] and saved.manual_price.isna().all()


def test_new_manual_units_cannot_be_reinterpreted_as_gold_ounces(tmp_path):
    app = launch_workspaces(tmp_path / 'invented-gold', create_demo_data(tmp_path / 'demo'))
    by_label(app.button, 'Start my portfolio').click().run()
    by_label(app.button, 'Skip setup').click().run()
    assert app.session_state['main_tabs'] == 'Overview'
    activate(app, 'Positions')
    by_label(app.button, 'Add position').click().run()
    by_label(app.button, 'Enter without purchase history').click().run()
    by_label(app.get('button_group'), 'Position type').set_value('Physical asset').run()
    by_label(app.selectbox, 'Valuation method').set_value('Manual price').run()
    by_label(app.selectbox, 'Quantity unit').set_value('units').run()
    by_label(app.text_input, 'Quantity held (total)').set_value(str(10.)).run()
    by_label(app.selectbox, 'Valuation method').set_value('Gold spot price').run()
    assert not app.exception
    assert by_label(app.text_input, 'Quantity held (total)').value == ''
    assert by_label(app.selectbox, 'Quantity unit').value == 'troy oz'
    by_label(app.selectbox, 'Quantity unit').set_value('grams').run()
    by_label(app.text_input, 'Quantity held (total)').set_value('12').run()
    by_label(app.selectbox, 'Valuation method').set_value('Manual price').run()
    assert by_label(app.selectbox, 'Quantity unit').value == 'grams'
    by_label(app.selectbox, 'Valuation method').set_value('Silver spot price').run()
    assert by_label(app.selectbox, 'Quantity unit').value == 'grams'
    assert by_label(app.text_input, 'Quantity held (total)').value == '12'
    by_label(app.text_input, 'Instrument name').set_value('Invented fine silver')
    by_label(app.button, 'Save position').click().run()
    assert not app.exception and not app.error
    row = read_snapshot(tmp_path / 'invented-gold' / 'holdings.csv').holdings.iloc[0]
    assert (row.price_source, row.quantity_unit, row.shares) == ('silver_spot', 'grams', 12)
