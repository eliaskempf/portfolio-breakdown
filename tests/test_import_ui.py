"""Synthetic onboarding UI, including delayed enrichment and workspace isolation."""
from io import BytesIO

from streamlit.testing.v1 import AppTest
from test_ui import activate, by_label

from portfolio_app.demo_data.demo import create_demo_data
from portfolio_app.portfolio.positions import read_snapshot


class Upload(BytesIO):
    name = 'invented-holdings.csv'


def launch(tmp_path, monkeypatch, content=None, *, workspaces=False):
    if content is None:
        content = b'Name;Quantity;WKN;Kurs;Kursdatum;Waehrung\nInvented fund;2,5;000123;12,00;2026-01-02;EUR\n'
    monkeypatch.setattr('portfolio_app.interface.views.ingestion.import_ui.st.file_uploader', lambda *args, **kwargs: [Upload(content)] if kwargs.get('accept_multiple_files') else None)
    directory = tmp_path / 'portfolio'
    suffix = ''
    if workspaces:
        demo = tmp_path / 'demo'
        create_demo_data(demo)
        suffix = f', demo_dir=Path({str(demo)!r})'
    app = AppTest.from_string(
        'from pathlib import Path\n'
        'from portfolio_app.interface.ui import render_app\n'
        'from portfolio_app.market.prices import PriceService, UnavailableProvider\n'
        f'render_app(Path({str(directory)!r}), demo=True, price_service=PriceService(UnavailableProvider()){suffix})\n',
        default_timeout=20,
    ).run()
    if workspaces:
        by_label(app.selectbox, 'Portfolio workspace').set_value('My portfolio').run()
    if workspaces:
        by_label(app.button, 'Start my portfolio').click().run()
        by_label(app.button, 'Skip setup').click().run()
        from test_ui import activate
        activate(app, 'Positions')
    by_label(app.button, 'Import').click().run()
    by_label(app.get('button_group'), 'Import type').set_value('Holdings snapshot').run()
    return app, directory / 'holdings.csv'


def confirm_units(app):
    return next(box for box in app.checkbox if box.label.startswith('Quantities are')).check().run()


def test_import_snapshots_then_allocation_and_live_linking(tmp_path, monkeypatch):
    app, path = launch(tmp_path, monkeypatch)
    assert not app.exception
    assert not path.exists() and not app.error
    assert any('Confirm the quantity and price convention for invented-holdings.csv' in item.value for item in app.caption)
    assert by_label(app.button, 'Import reviewed positions').disabled
    confirm_units(app)
    assert not app.exception
    assert not by_label(app.button, 'Import reviewed positions').disabled
    by_label(app.button, 'Import reviewed positions').click().run()
    assert not app.exception
    stored = read_snapshot(path).holdings
    assert stored.shares.tolist() == [2.5]
    assert stored.manual_price.tolist() == [12.]
    assert app.session_state['main_tabs'] == 'Overview'
    by_label(app.button, 'Set up allocation').click().run()
    assert not app.exception
    assert app.session_state['main_tabs'] == 'Rebalance'
    assert app.session_state['rebalance_tabs'] == 'Targets'
    assert 'Dismiss import tips' not in {button.label for button in app.button}
    activate(app, 'Positions')
    by_label(app.button, 'Connect live prices').click().run()
    assert not app.exception
    by_label(app.text_input, 'Search by ISIN, WKN, ticker or name').set_value('NVDA').run()
    by_label(app.button, 'Search listings').click().run()
    assert by_label(app.radio, 'Price listing').value == 0
    assert by_label(app.button, 'Save listing').disabled
    by_label(app.checkbox, 'Switch to live prices and clear dated manual prices for this instrument').check()
    by_label(app.checkbox, 'I confirm this is the same instrument/share class and intended exchange listing').check().run()
    by_label(app.button, 'Save listing').click().run()
    assert not app.exception
    linked = read_snapshot(path).holdings
    assert linked.ticker.tolist() == ['NVDA']
    assert linked.manual_price.isna().all()
    assert linked.position_key.tolist() == stored.position_key.tolist()


def test_connect_prices_suggests_only_matching_identity_and_resets_consent(tmp_path):
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,isin,shares,instrument_type\n'
                    'sample,Invented holding,IE00BMC38736,2,etf\n')
    before = path.read_bytes()
    app = AppTest.from_string(
        'from pathlib import Path\n'
        'from portfolio_app.portfolio.positions import read_snapshot\n'
        'from portfolio_app.interface.views.ingestion.import_ui import render_listing_link\n'
        f'path = Path({str(path)!r})\n'
        'render_listing_link(path, read_snapshot(path), [], demo=True)\n'
    ).run()
    by_label(app.button, 'Search listings').click().run()
    choices = by_label(app.radio, 'Price listing')
    assert choices.format_func(choices.value).split(' · ')[1] == 'VVSM.DE'
    confirmation = 'I confirm this is the same instrument/share class and intended exchange listing'
    by_label(app.checkbox, confirmation).check().run()
    assert not by_label(app.button, 'Save listing').disabled
    choices = by_label(app.radio, 'Price listing')
    alternative = next(i for i, label in enumerate(choices.options) if 'SMH.L' in label)
    choices.set_value(alternative).run()
    assert not by_label(app.checkbox, confirmation).value
    query = 'Search by ISIN, WKN, ticker or name'
    by_label(app.text_input, query).set_value('NVDA').run()
    assert not any(box.label == 'Price listing' for box in app.radio)
    by_label(app.button, 'Search listings').click().run()
    assert by_label(app.radio, 'Price listing').value is None
    assert not app.exception and path.read_bytes() == before


def test_cancel_leaves_no_holdings_and_clears_private_draft(tmp_path, monkeypatch):
    app, path = launch(tmp_path, monkeypatch)
    confirm_units(app)
    by_label(app.button, 'Cancel import').click().run()
    assert not app.exception and not path.exists()
    assert not any(key.startswith('import_') for key in app.session_state.to_dict())
    assert not any(key.startswith('import_') for key in app.session_state['view_editor_drafts'])


def test_cancel_snapshot_preserves_transaction_review_and_listing_search(tmp_path, monkeypatch):
    app, path = launch(tmp_path, monkeypatch)
    app.session_state['import_tx_content'] = b'synthetic transaction draft'
    app.session_state['import_link_search'] = 'SYNTH'
    app.session_state['import_controls']['import_tx_start'] = 'Zero holdings'
    by_label(app.button, 'Cancel import').click().run()
    assert not app.exception and not path.exists()
    assert app.session_state['import_tx_content'] == b'synthetic transaction draft'
    assert app.session_state['import_link_search'] == 'SYNTH'
    assert app.session_state['import_controls'] == {'import_tx_start': 'Zero holdings'}
    assert 'import_files' not in app.session_state.to_dict()


def test_workspace_switch_clears_import_state(tmp_path, monkeypatch):
    app, path = launch(tmp_path, monkeypatch, workspaces=True)
    confirm_units(app)
    assert any(key.startswith('import_') for key in app.session_state.to_dict())
    by_label(app.selectbox, 'Portfolio workspace').set_value('Demo portfolio').run()
    assert not app.exception and not path.exists()
    assert not any(key.startswith('import_') for key in app.session_state.to_dict())


def test_optional_prices_and_costs_do_not_block_minimal_import(tmp_path, monkeypatch):
    app, path = launch(tmp_path, monkeypatch, b'Name;Quantity\nInvented asset;0,125\n')
    confirm_units(app)
    by_label(app.button, 'Import reviewed positions').click().run()
    assert not app.exception
    stored = read_snapshot(path).holdings
    assert stored.shares.tolist() == [.125]
    assert stored.manual_price.isna().all()
    assert stored.acquisition_price.isna().all()
    original = path.read_bytes()
    activate(app, 'Positions')
    by_label(app.button, 'Import').click().run()
    assert not app.exception
    by_label(app.get('button_group'), 'Import type').set_value('Holdings snapshot').run()
    assert any('Holdings snapshots initialize an empty portfolio' in item.value for item in app.info)
    by_label(app.button, 'Update balances').click().run()
    assert app.session_state['positions_workflow'] == 'Update balances'
    assert original == path.read_bytes()


def test_source_row_correction_and_explicit_subtotal_exclusion(tmp_path, monkeypatch):
    app, path = launch(tmp_path, monkeypatch, b'Name;Quantity\nInvented asset;not-a-number\nTotal;2,5\n')
    confirm_units(app)
    assert by_label(app.button, 'Import reviewed positions').disabled
    key = next(key for key in app.session_state.to_dict() if key.startswith('import_') and key.endswith('_rows'))
    app.session_state[key] = {'edited_rows': {0: {'Quantity': '2,5'}, 1: {'Include': False}},
                              'added_rows': [], 'deleted_rows': []}
    app.run()
    assert not app.exception
    assert not by_label(app.button, 'Import reviewed positions').disabled
    by_label(app.button, 'Import reviewed positions').click().run()
    assert not app.exception
    stored = read_snapshot(path).holdings
    assert stored.shares.tolist() == [2.5]
    assert stored.name.tolist() == ['Invented asset']


def test_review_controls_and_rows_survive_navigation_without_uploader(tmp_path, monkeypatch):
    app, path = launch(tmp_path, monkeypatch, b'Name;Quantity;Adjusted\nInvented asset;1;2\n')
    by_label(app.selectbox, 'Quantity (required)').set_value('Adjusted').run()
    by_label(app.text_input, 'Account / depot for this file').set_value('Synthetic account').run()
    confirm_units(app)
    key = next(key for key in app.session_state.to_dict() if key.startswith('import_') and key.endswith('_rows'))
    app.session_state[key] = {'edited_rows': {0: {'Adjusted': '3'}}, 'added_rows': [], 'deleted_rows': []}
    app.run()
    # A remounted uploader does not restore its UploadedFile widgets. The draft
    # must retain bytes separately; this also exercises a genuine unmount.
    monkeypatch.setattr('portfolio_app.interface.shared.import_state.st.file_uploader', lambda *a, **kw: [])
    activate(app, 'Overview')
    activate(app, 'Positions')
    assert not app.exception
    assert by_label(app.selectbox, 'Quantity (required)').value == 'Adjusted'
    assert by_label(app.text_input, 'Account / depot for this file').value == 'Synthetic account'
    assert next(box for box in app.checkbox if box.label.startswith('Quantities are')).value
    by_label(app.button, 'Import reviewed positions').click().run()
    assert not app.exception
    stored = read_snapshot(path).holdings
    assert stored.shares.tolist() == [3.]
    assert stored.account.tolist() == ['Synthetic account']
    assert 'import_files' not in app.session_state.to_dict()
    assert 'import_controls' not in app.session_state.to_dict()


def test_replacement_upload_requires_fresh_review(tmp_path, monkeypatch):
    app, path = launch(tmp_path, monkeypatch, b'Name;Quantity\nInvented first;1\n')
    confirm_units(app)
    monkeypatch.setattr('portfolio_app.interface.shared.import_state.st.file_uploader',
                        lambda *a, **kw: [Upload(b'Name;Quantity\nInvented replacement;7\n')])
    app.run()
    assert not app.exception
    assert by_label(app.button, 'Import reviewed positions').disabled
    confirm_units(app)
    by_label(app.button, 'Import reviewed positions').click().run()
    assert read_snapshot(path).holdings.name.tolist() == ['Invented replacement']


def test_import_completion_overrides_stale_workflow_on_remount(tmp_path, monkeypatch):
    app, path = launch(tmp_path, monkeypatch)
    confirm_units(app)
    by_label(app.button, 'Import reviewed positions').click().run()
    assert app.session_state['main_tabs'] == 'Overview'
    saved = path.read_bytes()
    # Simulate the old browser selection arriving when the Positions tab mounts.
    app.session_state['positions_workflow'] = 'Import'
    activate(app, 'Positions')
    assert not app.exception
    assert app.session_state['positions_workflow'] == 'Positions'
    assert not any('empty portfolio' in item.value for item in app.info)
    assert read_snapshot(path).holdings.shares.tolist() == [2.5]
    assert path.read_bytes() == saved

def _link_editor(path):
    return AppTest.from_string(
        'from pathlib import Path\n'
        'import streamlit as st\n'
        'from portfolio_app.portfolio.positions import read_snapshot\n'
        'from portfolio_app.interface.views.ingestion.import_ui import render_listing_link\n'
        f'path = Path({str(path)!r})\n'
        'render_listing_link(path, read_snapshot(path), [], demo=st.session_state.get("local", False))\n'
    )


def test_review_does_not_cross_duplicate_labels_or_local_search_scope(tmp_path):
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,isin,shares,instrument_type\n'
                    'sample,Duplicate,IE00BMC38736,2,etf\n'
                    'other,Duplicate,DE0005933931,2,etf\n')
    app = _link_editor(path)
    app.session_state['local'] = True
    app.run()
    assert not app.exception
    control = by_label(app.radio, 'Instrument to link')
    assert len(set(control.options)) == 2
    assert 'IE00BMC38736' in control.options[0]
    control.set_value('sample').run()
    by_label(app.button, 'Search listings').click().run()
    confirm = 'I confirm this is the same instrument/share class and intended exchange listing'
    by_label(app.checkbox, confirm).check().run()
    assert not by_label(app.button, 'Save listing').disabled
    app.session_state['local'] = False
    app.run()
    assert not app.exception
    assert not any(b.label == 'Save listing' for b in app.button)
    app.session_state['local'] = True
    app.run()
    assert not any(b.label == 'Save listing' for b in app.button)


def test_conflicting_listing_detail_does_not_clear_manual_prices_or_leave_consent(tmp_path, monkeypatch):
    from portfolio_app.market.acquisition import Failure, Unavailable
    from portfolio_app.market.instruments import Instrument, InstrumentSearch

    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,isin,shares,instrument_type,manual_price,manual_price_currency,manual_price_date,quantity_unit\n'
                    'sample,Invented,IE00BMC38736,2,etf,12,EUR,2026-01-02,shares\n')
    before = path.read_bytes()
    listings = [Instrument('SYN', 'Synthetic', 'Synthetic venue', 'ETF', 'IE00BMC38736')]
    monkeypatch.setattr(InstrumentSearch, 'search', lambda *_: listings)
    def conflict(*_):
        raise Unavailable(Failure.CONFLICT)
    monkeypatch.setattr(InstrumentSearch, 'details', conflict)
    app = _link_editor(path).run()
    assert not app.exception
    by_label(app.button, 'Search listings').click().run()
    assert not app.exception
    by_label(app.checkbox, 'Switch to live prices and clear dated manual prices for this instrument').check()
    by_label(app.checkbox, 'I confirm this is the same instrument/share class and intended exchange listing').check().run()
    by_label(app.button, 'Save listing').click().run()
    assert path.read_bytes() == before and not app.exception
    assert any('conflict' in w.value.lower() for w in app.warning)
    assert not any(b.label == 'Save listing' for b in app.button)
    by_label(app.button, 'Search listings').click().run()
    assert by_label(app.button, 'Save listing').disabled
    assert all(not box.value for box in app.checkbox)


def test_known_product_type_conflict_cannot_be_suggested_or_relinked(tmp_path, monkeypatch):
    from portfolio_app.market.instruments import Instrument, InstrumentSearch

    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,isin,shares,instrument_type\n'
                    'sample,Invented,IE00BMC38736,2,etf\n')
    before = path.read_bytes()
    listings = [Instrument('SYN', 'Synthetic', 'Venue', 'EQUITY', 'IE00BMC38736', 'EUR')]
    monkeypatch.setattr(InstrumentSearch, 'search', lambda *_: listings)
    app = _link_editor(path).run()
    by_label(app.button, 'Search listings').click().run()
    choices = by_label(app.radio, 'Price listing')
    assert choices.value is None
    choices.set_value(0).run()
    assert not app.exception and any('instrument type' in w.value for w in app.warning)
    assert not any(b.label == 'Save listing' for b in app.button)
    assert path.read_bytes() == before
