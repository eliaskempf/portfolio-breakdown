from streamlit.testing.v1 import AppTest
import pandas as pd
import pytest

from portfolio_app.portfolio.holdings import load_holdings
from portfolio_app.market.instruments import Instrument, catalog_search
from portfolio_app.interface.shared.search_widget import SEARCH_KEY
from test_ui import by_label, position_action


def launch_editor(path, action='Add position', *, manual=False):
    app = AppTest.from_string(
        "from pathlib import Path\n"
        "from portfolio_app.portfolio.positions import read_snapshot\n"
        "from portfolio_app.interface.views.positions.position_ui import render_position_editor\n"
        f"path = Path({str(path)!r})\n"
        "render_position_editor(path, read_snapshot(path), [])\n"
    ).run()
    position_action(app, action)
    if manual and action == 'Add position':
        by_label(app.button, 'Manual entry').click().run()
    return app


def listed_id(app):
    key = 'position_edit_fields_listed_id'
    return app.session_state[key] if key in app.session_state else ''


def selection(app):
    summary, = [item.proto.body for item in app.get('html') if 'class="listing-summary"' in item.proto.body]
    assert not any(w.label in ('Ticker', 'Ticker (optional)', 'ISIN (optional)') for w in app.text_input)
    return summary


def stub_search(monkeypatch):
    class Search:
        calls = []

        def __init__(self, cache_dir):
            pass

        def search(self, query):
            self.calls.append(query)
            if query == "offline":
                raise ConnectionError("unavailable")
            if query == "empty":
                return []
            return [Instrument("NVDA", "NVIDIA", "NASDAQ"), Instrument("NVD.DE", "NVIDIA", "XETRA")]

        def details(self, listing):
            if listing.ticker == "NVDA":
                return Instrument("NVDA", "NVIDIA", "NASDAQ", isin="US67066G1040", currency="USD")
            return listing

    monkeypatch.setattr("portfolio_app.interface.shared.instrument_ui.InstrumentSearch", Search)
    # AppTest does not drive component JavaScript. Exercise the Python boundary
    # with native buttons; browser smoke tests cover the real live component.
    def search_box(query, groups, message, selected=""):
        import streamlit as st

        st.caption(message)
        choice = None
        for group in groups:
            for listing in group["listings"]:
                st.caption(listing["exchange"])
                if st.button("Select " + (listing["ticker"] or group["name"]), key=listing.get("savedId")):
                    choice = {"query": query, **listing}
        return choice

    monkeypatch.setattr("portfolio_app.interface.shared.instrument_ui.render_search_box", search_box)
    return Search


def search(app, query):
    if any(item.label == 'Change investment' for item in app.button):
        by_label(app.button, 'Change investment').click().run()
    app.session_state[SEARCH_KEY] = {"query": query}
    app.run()
    assert not app.exception


def test_search_fill_and_save_preserves_buy_in_currency_and_quantities(monkeypatch, tmp_path):
    provider = stub_search(monkeypatch)
    path = tmp_path / "holdings.csv"
    app = launch_editor(path)
    assert provider.calls == []
    by_label(app.text_input, "Quantity held (total)").set_value(str(2.5)).run()
    by_label(app.selectbox, "Buy-in currency").set_value("GBP")
    search(app, "Nvidia")
    assert any(item.value == "NASDAQ" for item in app.caption)
    by_label(app.button, "Select NVDA").click().run()
    assert not app.exception
    assert "NVDA" in selection(app)
    assert "US67066G1040" in selection(app)
    assert by_label(app.selectbox, "Buy-in currency").value == "GBP"
    assert by_label(app.text_input, "Quantity held (total)").value == '2.5'
    by_label(app.button, "Edit details").click().run()
    by_label(app.text_input, "Instrument name").set_value("Invented display name").run()
    by_label(app.button, "Save position").click().run()
    assert not app.exception
    stored = load_holdings(path).iloc[0]
    assert stored["name"] == "Invented display name"
    assert stored["ticker"] == "NVDA"
    assert stored["isin"] == "US67066G1040"
    assert stored["shares"] == 2.5


def test_default_listing_saves_classification_without_editing_details(monkeypatch, tmp_path):
    stub_search(monkeypatch)
    path = tmp_path / 'holdings.csv'
    app = launch_editor(path)
    search(app, 'Nvidia')
    by_label(app.button, 'Select NVDA').click().run()
    assert not any(box.label in ('Instrument type', 'Underlying exposure') for box in app.selectbox)
    assert not any('name' in box.label.lower() or 'sleeve' in box.label for box in app.text_input)
    by_label(app.text_input, 'Quantity held (total)').set_value('10').run()
    by_label(app.button, 'Save position').click().run()
    assert not app.exception
    saved = load_holdings(path).iloc[0]
    assert (saved['name'], saved.instrument_type, saved.exposure_kind) == ('NVIDIA', 'equity', 'equity')


def test_changed_listing_cannot_post_the_old_price_or_save_while_searching(monkeypatch, tmp_path):
    stub_search(monkeypatch)
    app = launch_editor(tmp_path / 'holdings.csv')
    assert by_label(app.button, 'Save position').disabled
    search(app, 'Nvidia')
    by_label(app.button, 'Select NVDA').click().run()
    assert not app.expander
    assert by_label(app.selectbox, 'Valuation method').value == 'Automatic'
    by_label(app.selectbox, 'Valuation method').set_value('Manual pricing').run()
    by_label(app.number_input, 'Manual unit price (optional)').set_value(71.0)
    by_label(app.text_input, 'Quantity unit (optional)').set_value('shares')
    by_label(app.text_input, 'Quantity held (total)').set_value('3').run()
    assert by_label(app.text_input, 'Quantity unit').value == 'shares'
    assert by_label(app.text_input, 'Manual price date').placeholder == 'YYYY-MM-DD'
    assert by_label(app.text_input, 'Manual price currency').value == ''
    by_label(app.button, 'Change investment').click().run()
    assert by_label(app.button, 'Save position').disabled
    assert not any(w.label == 'Ticker' for w in app.text_input)
    by_label(app.button, 'Select NVD.DE').click().run()
    assert 'NVD.DE' in selection(app)
    assert by_label(app.text_input, 'Quantity held (total)').value == '3'
    assert by_label(app.selectbox, 'Valuation method').value == 'Automatic'
    by_label(app.selectbox, 'Valuation method').set_value('Manual pricing').run()
    assert by_label(app.number_input, 'Manual unit price (optional)').value is None


def test_manual_valuation_is_visible_when_editing_and_can_be_removed(tmp_path):
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,ticker,shares,quantity_unit,manual_price,manual_price_currency,manual_price_date\n'
                    'sample,Sample,SYN,2,shares,12,EUR,2026-01-01\n')
    app = launch_editor(path, 'Edit position')
    assert by_label(app.selectbox, 'Valuation method').value == 'Manual pricing'
    assert by_label(app.number_input, 'Manual unit price (optional)').value == 12
    by_label(app.selectbox, 'Valuation method').set_value('Automatic').run()
    assert not any(w.label == 'Manual unit price (optional)' for w in app.number_input)
    by_label(app.button, 'Save position').click().run()
    assert not app.error and not app.exception
    row = load_holdings(path).iloc[0]
    assert row.quantity_unit == 'shares' and row.manual_price_currency == '' and row.manual_price_date == ''
    assert pd.isna(row.manual_price)


def test_selection_without_isin_clears_previous_identifier(monkeypatch, tmp_path):
    stub_search(monkeypatch)
    app = launch_editor(tmp_path / "holdings.csv")
    search(app, "Nvidia")
    by_label(app.button, "Select NVDA").click().run()
    by_label(app.button, "Change investment").click().run()
    by_label(app.button, "Select NVD.DE").click().run()
    assert not app.exception
    assert "NVD.DE" in selection(app)
    assert "US67066G1040" not in selection(app)
    assert not app.exception


def test_existing_exact_listing_reuses_identity(monkeypatch, tmp_path):
    stub_search(monkeypatch)
    path = tmp_path / "holdings.csv"
    path.write_text("id,name,ticker,isin,shares,account\nexisting,NVIDIA,NVDA,US67066G1040,1,Demo A\n")
    app = launch_editor(path)
    by_label(app.text_input, 'Quantity held (total)').set_value('3.125').run()
    by_label(app.text_input, 'Average buy-in per unit (optional)').set_value('20').run()
    by_label(app.text_input, 'Account / broker (optional)').set_value('Synthetic second account').run()
    search(app, "Nvidia")
    by_label(app.button, "Select NVDA").click().run()
    assert not app.exception
    assert not any(box.label == "Existing instrument" for box in app.selectbox)
    assert by_label(app.text_input, 'Quantity held (total)').value == '3.125'
    assert by_label(app.text_input, 'Total buy-in (optional)').value == '62.5'
    assert by_label(app.text_input, 'Account / broker (optional)').value == 'Synthetic second account'
    assert "NVDA" in selection(app)
    by_label(app.text_input, "Account / broker (optional)").set_value("Demo B")
    by_label(app.text_input, "Quantity held (total)").set_value(str(2.)).run()
    by_label(app.button, "Save position").click().run()
    assert not app.exception
    assert load_holdings(path)["id"].tolist() == ["existing", "existing"]


def test_picker_details_reuse_only_the_same_listing_and_workspace(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from portfolio_app.interface.shared import instrument_ui
    calls = []

    class Search:
        def __init__(self, directory):
            self.directory = directory

        def details(self, item):
            calls.append(item.ticker)
            return Instrument(item.ticker, item.name, isin=item.isin, currency='USD')

    monkeypatch.setattr(instrument_ui, 'InstrumentSearch', Search)
    monkeypatch.setattr(instrument_ui, 'st', SimpleNamespace(session_state={}))
    query = Instrument('SYN', 'Example', 'Example exchange')
    assert instrument_ui.listing_details(query, tmp_path).currency == 'USD'
    held = instrument_ui.held_listing('SYN', 'Saved name', 'stored', 'EQUITY', query)
    result = instrument_ui.listing_details(held, tmp_path)
    assert (result.name, result.isin, result.currency) == ('Saved name', 'stored', 'USD')
    assert calls == ['SYN']
    instrument_ui.listing_details(held, tmp_path/'another')
    instrument_ui.listing_details(Instrument('OTHER', 'Another'), tmp_path/'another')
    assert calls == ['SYN', 'SYN', 'OTHER']


def test_purchase_selection_keeps_fields_and_shows_saved_allocation(monkeypatch, tmp_path):
    stub_search(monkeypatch)
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,ticker,shares,account,target_allocation\nexisting,NVIDIA,NVDA,1,Demo A,0.2\n')
    app = launch_editor(path)
    by_label(app.button, 'Enter a purchase').click().run()
    by_label(app.text_input, 'Quantity bought').set_value('3')
    by_label(app.text_input, 'Unit price').set_value('10')
    by_label(app.text_input, 'Fees').set_value('2').run()
    search(app, 'Nvidia')
    by_label(app.button, 'Select NVDA').click().run()
    assert 'NVDA' in selection(app)
    assert 'NASDAQ · USD' in selection(app)
    account = by_label(app.text_input, 'Account / broker (optional)')
    target = by_label(app.number_input, 'Target allocation % (optional)')
    assert account.disabled and account.value == 'Demo A'
    assert target.disabled and target.value == 20
    by_label(app.button, 'Change investment').click().run()
    assert not app.exception
    assert not by_label(app.text_input, 'Account / broker (optional)').disabled
    assert by_label(app.number_input, 'Target allocation % (optional)').value is None
    by_label(app.button, 'Select NVD.DE').click().run()
    assert 'NVD.DE' in selection(app)
    assert by_label(app.text_input, 'Quantity bought').value == '3'
    assert by_label(app.text_input, 'Unit price').value == '10'
    assert by_label(app.text_input, 'Fees').value == '2'


def test_same_ticker_does_not_bind_to_the_first_saved_instrument(monkeypatch, tmp_path):
    stub_search(monkeypatch)
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,ticker,shares,account\none,First,NVDA,1,Demo A\ntwo,Second,NVDA,2,Demo B\n')
    app = launch_editor(path)
    search(app, 'NVDA')
    choices = [item for item in app.button if item.label == 'Select NVDA']
    assert len(choices) == 3
    choices[-1].click().run()
    assert any('saved instrument' in item.value for item in app.warning)
    app.button(key='two').click().run()
    assert 'Second' in selection(app)


def test_multiple_accounts_need_an_explicit_purchase_destination(monkeypatch, tmp_path):
    stub_search(monkeypatch)
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,ticker,shares,account\nexisting,NVIDIA,NVDA,1,Demo A\nexisting,NVIDIA,NVDA,2,Demo B\n')
    app = launch_editor(path)
    by_label(app.button, 'Enter a purchase').click().run()
    by_label(app.text_input, 'Quantity bought').set_value('3').run()
    search(app, 'Nvidia')
    by_label(app.button, 'Select NVDA').click().run()
    assert not app.exception
    destination = by_label(app.selectbox, 'Purchase destination')
    assert destination.value is None
    assert by_label(app.button, 'Save purchase').disabled
    assert destination.options == ['Demo A', 'Demo B', 'New account / holding']
    destination.set_value(load_holdings(path).iloc[1].position_id).run()
    assert not app.exception
    assert by_label(app.text_input, 'Account / broker (optional)').value == 'Demo B'
    assert by_label(app.text_input, 'Quantity bought').value == '3'
    assert any('balance has no date' in item.value for item in app.caption)
    assert by_label(app.button, 'Save and review')


@pytest.mark.parametrize('broker, existing', [('Demo A', True), ('Demo B', False)])
def test_purchase_selection_keeps_an_explicit_account(monkeypatch, tmp_path, broker, existing):
    stub_search(monkeypatch)
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,ticker,shares,account\nexisting,NVIDIA,NVDA,1,Demo A\n')
    app = launch_editor(path)
    by_label(app.button, 'Enter a purchase').click().run()
    by_label(app.text_input, 'Account / broker (optional)').set_value(broker).run()
    search(app, 'Nvidia')
    by_label(app.button, 'Select NVDA').click().run()
    assert not app.exception
    assert bool(by_label(app.selectbox, 'Purchase destination').value) == existing
    account = by_label(app.text_input, 'Account / broker (optional)')
    assert account.disabled == existing and account.value == broker
    assert 'NVDA' in selection(app)


def test_search_does_not_replace_a_different_exchange_listing(monkeypatch, tmp_path):
    stub_search(monkeypatch)
    path = tmp_path / "holdings.csv"
    path.write_text("id,name,ticker,isin,shares\nxetra,NVIDIA,NVD.DE,US67066G1040,1\n")
    app = launch_editor(path)
    search(app, "Nvidia")
    by_label(app.button, "Select NVDA").click().run()
    assert not any(box.label == "Existing instrument" for box in app.selectbox)
    assert "NVDA" in selection(app)
    by_label(app.text_input, "Quantity held (total)").set_value(str(2.)).run()
    by_label(app.button, "Save position").click().run()
    assert not app.exception
    assert load_holdings(path)["ticker"].tolist() == ["NVD.DE", "NVDA"]


def test_empty_or_failed_search_clears_old_results_and_keeps_manual_form(monkeypatch, tmp_path):
    stub_search(monkeypatch)
    app = launch_editor(tmp_path / "holdings.csv")
    for query in ("empty", "offline", "  "):
        search(app, "Nvidia")
        search(app, query)
        assert not any(item.label.startswith("Select ") for item in app.button)
        assert "leave it blank" in by_label(app.button, "Manual entry").help
    by_label(app.button, "Manual entry").click().run()
    ticker = by_label(app.text_input, "Ticker (optional)")
    assert ticker.value == "" and not ticker.disabled and "quantity unit" in ticker.help
    by_label(app.text_input, "Instrument name").set_value("Manual example")
    by_label(app.text_input, "Quantity held (total)").set_value("0").run()
    by_label(app.button, "Save position").click().run()
    assert not app.exception
    holding = load_holdings(tmp_path / "holdings.csv").iloc[0]
    assert holding["name"] == "Manual example" and holding.ticker == ""


def test_search_cache_filter_and_stale_selection(monkeypatch, tmp_path):
    provider = stub_search(monkeypatch)
    app = launch_editor(tmp_path / "holdings.csv")
    search(app, "Nvidia")
    search(app, "  NVIDIA  ")
    assert provider.calls == ["nvidia"]
    by_label(app.get('button_group'), "Search for").set_value("ETFs").run()
    assert not any(item.label.startswith("Select ") for item in app.button)
    assert provider.calls == ["nvidia"]
    by_label(app.get('button_group'), "Search for").set_value("All").run()
    monkeypatch.setattr("portfolio_app.interface.shared.instrument_ui.render_search_box", lambda *args: {"query": "old query", "ticker": "NVDA"})
    app.run()
    assert not any(item.label == "Ticker" for item in app.text_input)


def test_gold_search_filter_fills_and_saves_non_equity_security(monkeypatch, tmp_path):
    # Public listing metadata with an invented empty position in temporary storage.
    provider = stub_search(monkeypatch)
    monkeypatch.setattr(provider, "search", lambda self, query: catalog_search(query))
    path = tmp_path / "holdings.csv"
    app = launch_editor(path)
    search(app, "Euwax Gold 2")
    by_label(app.get('button_group'), "Search for").set_value("Equities").run()
    assert not any(item.label == "Select EWG2.SG" for item in app.button)
    by_label(app.get('button_group'), "Search for").set_value("ETCs").run()
    by_label(app.button, "Select EWG2.SG").click().run()
    assert not app.exception
    assert "EWG2.SG" in selection(app)
    assert "DE000EWG2LD7" in selection(app)
    assert not any(box.label == "Instrument type" for box in app.selectbox)
    by_label(app.button, "Edit details").click().run()
    assert by_label(app.selectbox, "Instrument type").value == "etc"
    assert by_label(app.selectbox, "Underlying exposure").value == "non_equity"
    by_label(app.text_input, 'Quantity held (total)').set_value('0').run()
    by_label(app.button, "Save position").click().run()
    assert not app.exception
    stored = load_holdings(path).iloc[0]
    assert stored["instrument_type"] == "etc"
    assert stored["exposure_kind"] == "non_equity"
    assert stored["shares"] == 0


def test_selecting_fund_after_gold_resets_underlying_exposure(monkeypatch, tmp_path):
    provider = stub_search(monkeypatch)
    monkeypatch.setattr(provider, "search", lambda self, query: catalog_search(query))
    app = launch_editor(tmp_path / "holdings.csv")
    search(app, "EWG2.SG")
    by_label(app.button, "Select EWG2.SG").click().run()
    search(app, "VVSM.DE")
    by_label(app.button, "Select VVSM.DE").click().run()
    assert not app.exception
    assert not any(box.label == "Instrument type" for box in app.selectbox)
    by_label(app.button, "Edit details").click().run()
    assert by_label(app.selectbox, "Underlying exposure").value == "unknown"


@pytest.mark.parametrize('symbol', ['ETH', 'SOL'])
def test_crypto_search_offers_eur_and_fills_crypto_form(monkeypatch, tmp_path, symbol):
    provider = stub_search(monkeypatch)
    monkeypatch.setattr(provider, "search", lambda self, query: catalog_search(query))
    app = launch_editor(tmp_path / "holdings.csv")
    by_label(app.get('button_group'), "Search for").set_value("Crypto").run()
    search(app, symbol)
    choices = [item.label for item in app.button if item.label.startswith("Select ")]
    assert choices == [f"Select {symbol}-EUR", f"Select {symbol}-USD"]
    by_label(app.button, f"Select {symbol}-EUR").click().run()
    assert not app.exception
    assert f"{symbol}-EUR" in selection(app)
    assert 'EUR</small>' in selection(app)
    assert not any(box.label == "Instrument type" for box in app.selectbox)
    by_label(app.button, "Edit details").click().run()
    assert by_label(app.selectbox, "Instrument type").value == "crypto"
    assert by_label(app.selectbox, "Underlying exposure").value == "non_equity"


def test_crypto_pair_currency_guides_lookup_and_selection_notice(monkeypatch, tmp_path):
    provider = stub_search(monkeypatch)
    pairs = [Instrument('SYNTH-' + unit, 'Invented token', 'Synthetic venue', 'CRYPTOCURRENCY')
             for unit in ('EUR', 'USD')]
    monkeypatch.setattr(provider, 'search', lambda self, query: pairs)
    app = launch_editor(tmp_path / 'holdings.csv')
    app.session_state['reporting_currency'] = 'USD'
    by_label(app.get('button_group'), 'Search for').set_value('Crypto').run()
    search(app, 'SYNTH')
    assert [button.label for button in app.button if button.label.startswith('Select ')] == [
        'Select SYNTH-USD', 'Select SYNTH-EUR']
    by_label(app.button, 'Select SYNTH-USD').click().run()
    assert 'Synthetic venue · USD' in selection(app)


def test_selected_quote_with_a_different_isin_preserves_the_draft(monkeypatch, tmp_path):
    provider = stub_search(monkeypatch)
    candidate = Instrument('SYNTH', 'Invented security')
    monkeypatch.setattr(provider, 'search', lambda self, query: [candidate])
    monkeypatch.setattr(provider, 'details', lambda self, item:
                        Instrument(item.ticker, item.name, isin='US0378331005'))
    path = tmp_path / 'holdings.csv'
    app = launch_editor(path)
    by_label(app.text_input, 'Quantity held (total)').set_value('3').run()
    search(app, 'DE0005933931')
    by_label(app.button, 'Select SYNTH').click().run()
    assert not app.exception
    assert any('SYNTH has ISIN US0378331005, which differs from DE0005933931' in w.value for w in app.warning)
    assert 'position_edit_search_applied' not in app.session_state
    assert by_label(app.text_input, 'Quantity held (total)').value == '3'
    assert not path.exists()


def test_pasted_option_code_explains_where_to_find_contracts(monkeypatch, tmp_path):
    provider = stub_search(monkeypatch)
    monkeypatch.setattr(provider, 'search', lambda self, query: [])
    app = launch_editor(tmp_path / 'holdings.csv')
    search(app, 'SYN331216C00100000')
    assert any('choose Option' in w.value for w in app.caption)
    assert not any(w.label.startswith('Select SYN') for w in app.button)


@pytest.mark.parametrize('saved, supplied, kind, query', [
    ('one,Shared,SYNTH,DE0005933931,etf,1', 'US0378331005', 'ETF', 'SYNTH'),
    ('one,Shared,SYNTH,US0378331005,equity,1', 'US0378331005', 'ETF', 'SYNTH'),
    ('one,Shared,SYNTH,US0378331005,etf,1', '', 'ETF', 'DE0005933931'),
    ('one,Shared,SYNTH,US0378331005,etf,1', '', 'ETF', 'SYNTH'),
    ('one,Shared,SYNTH,INVALID,etf,1', 'US0378331005', 'ETF', 'SYNTH'),
    ('one,Shared,SYNTH,,etf,1\ntwo,Shared,SYNTH,,etf,2', '', 'ETF', 'SYNTH'),
    ('one,Shared,SYNTH,,etf,1\ntwo,Shared,SYNTH,,equity,2', 'US0378331005', 'ETF', 'SYNTH'),
    ('one,Shared,SYNTH,,etf,1\none,Shared,SYNTH,,equity,2', 'US0378331005', 'ETF', 'SYNTH'),
    ('one,Shared,SYNTH,US0378331005,etf,1\ntwo,Shared,SYNTH,US0378331005,etf,2',
     'US0378331005', 'ETF', 'SYNTH'),
])
def test_search_does_not_guess_a_saved_instrument(monkeypatch, tmp_path, saved, supplied, kind, query):
    provider = stub_search(monkeypatch)
    candidate = Instrument('SYNTH', 'Synthetic fund', 'Synthetic venue', kind, supplied, 'USD')
    monkeypatch.setattr(provider, 'search', lambda self, query: [candidate])
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,ticker,isin,instrument_type,shares\n' + saved + '\n')
    original = path.read_bytes()
    app = launch_editor(path)
    by_label(app.text_input, 'Quantity held (total)').set_value('3').run()
    search(app, query)
    [b for b in app.button if b.label == 'Select SYNTH'][-1].click().run()
    assert not app.exception
    assert any('saved instrument' in w.value for w in app.warning)
    assert listed_id(app) == ''
    assert 'position_edit_search_applied' not in app.session_state
    assert by_label(app.text_input, 'Quantity held (total)').value == '3'
    assert path.read_bytes() == original


def test_search_reuses_only_the_exact_saved_identifier_across_accounts(monkeypatch, tmp_path):
    provider = stub_search(monkeypatch)
    candidate = Instrument('SYNTH', 'Synthetic fund', 'Synthetic venue', 'ETF', 'US0378331005', 'GBp')
    monkeypatch.setattr(provider, 'search', lambda self, query: [candidate])
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,ticker,isin,instrument_type,shares,account,acquisition_currency\n'
                    'other,Shared,SYNTH,DE0005933931,etf,1,A,GBP\n'
                    'correct,Shared,synth,US0378331005,etf,1,B,EUR\n'
                    'correct,Shared,synth,US0378331005,etf,1,C,USD\n'
                    'unidentified,Shared,SYNTH,,etf,1,D,GBP\n')
    original = path.read_bytes()
    app = launch_editor(path)
    by_label(app.text_input, 'Quantity held (total)').set_value('2.5').run()
    search(app, 'SYNTH')
    [b for b in app.button if b.label == 'Select SYNTH'][-1].click().run()
    assert not app.exception
    assert listed_id(app) == 'correct'
    assert 'US0378331005' in selection(app)
    assert by_label(app.text_input, 'Quantity held (total)').value == '2.5'
    assert path.read_bytes() == original


def test_position_search_expires_failures_earlier_and_bounds_success(monkeypatch, tmp_path):
    provider = stub_search(monkeypatch)
    now = [1000.]
    monkeypatch.setattr('portfolio_app.interface.shared.instrument_ui.monotonic', lambda: now[0])
    app = launch_editor(tmp_path / 'holdings.csv')
    search(app, 'nvidia')
    search(app, 'offline')
    now[0] += 14.9
    app.run()
    assert provider.calls == ['nvidia', 'offline']
    now[0] = 1015
    app.run()
    assert provider.calls[-2:] == ['offline', 'offline']
    by_label(app.button, 'Retry search').click().run()
    assert provider.calls == ['nvidia', 'offline', 'offline', 'offline']
    now[0] = 1119
    search(app, 'nvidia')
    assert provider.calls.count('nvidia') == 1
    now[0] = 1120
    app.run()
    assert provider.calls.count('nvidia') == 2


def test_search_scope_change_drops_query_before_lookup(monkeypatch, tmp_path):
    provider = stub_search(monkeypatch)
    app = AppTest.from_string(f"""
import streamlit as st
from pathlib import Path
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.interface.shared.instrument_ui import render_instrument_search
folder = Path({str(tmp_path)!r}) / st.session_state.get('workspace', 'first')
snapshot = read_snapshot(folder / 'holdings.csv')
render_instrument_search('test_', snapshot.holdings, folder/'.cache'/'yahoo',
                         disabled=st.session_state.get('local_only', False))
""").run()
    search(app, 'Nvidia')
    for key, value in [('workspace', 'second'), ('local_only', True), ('local_only', False)]:
        calls = list(provider.calls)
        app.session_state[key] = value
        app.run()
        assert not app.exception
        assert provider.calls == calls
        assert not app.session_state['position_edit_search_cache']
        assert not any(b.label.startswith('Select ') for b in app.button)
        search(app, 'Nvidia')
    assert provider.calls == ['nvidia', 'nvidia', 'nvidia']


def test_local_filter_cannot_change_identity_and_explicit_choice_keeps_draft(monkeypatch, tmp_path):
    provider = stub_search(monkeypatch)
    monkeypatch.setattr(provider, 'search', lambda self, query: [Instrument('DUPE', 'Shared')])
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,ticker,isin,shares\n'
                    'first,Shared,DUPE,US0378331005,1\n'
                    'second,Shared,DUPE,DE0005933931,1\n'
                    'third,Shared,DUPE,DE0005933931,2\n'
                    + ''.join(f'item{i},Other {i},FAKE{i},,1\n' for i in range(6)))
    original = path.read_bytes()
    app = launch_editor(path)
    amount = '3.25'
    by_label(app.text_input, 'Quantity held (total)').set_value(amount).run()
    search(app, 'dupe')
    [b for b in app.button if b.label == 'Select DUPE'][-1].click().run()
    assert any('saved instrument' in w.value for w in app.warning)
    for query in ('no matches', 'Other 4', 'DE0005933931'):
        search(app, query)
        assert not listed_id(app)
        assert by_label(app.text_input, 'Quantity held (total)').value == amount
    choices = [b for b in app.button if b.label == 'Select DUPE' and b.key]
    assert [b.key for b in choices] == ['second', 'third']
    app.button(key='second').click().run()
    assert app.session_state.position_edit_fields_listed_id == 'second'
    assert by_label(app.text_input, 'Quantity held (total)').value == amount
    assert 'DE0005933931' in selection(app)
    assert path.read_bytes() == original


@pytest.mark.parametrize('purchase', [False, True])
def test_picking_a_saved_physical_asset_cannot_transfer_share_amounts(monkeypatch, tmp_path, purchase):
    stub_search(monkeypatch)
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,ticker,shares,instrument_type,quantity_unit,price_source\n'
                    'metal,Invented fine gold,,1,physical,grams,gold_spot\n')
    original = path.read_bytes()
    app = launch_editor(path)
    if purchase:
        by_label(app.button, 'Enter a purchase').click().run()
    quantity = 'Quantity bought' if purchase else 'Quantity held (total)'
    price = 'Unit price' if purchase else 'Average buy-in per unit (optional)'
    by_label(app.text_input, quantity).set_value('3').run()
    by_label(app.text_input, price).set_value('42').run()
    by_label(app.get('button_group'), 'Position type').set_value('Physical asset').run()
    by_label(app.selectbox, 'Saved physical asset').set_value('metal').run()
    assert not app.exception
    assert by_label(app.text_input, quantity).value == ''
    assert by_label(app.text_input, price).value == ''
    assert path.read_bytes() == original


@pytest.mark.parametrize('changed, failure', [
    ({'isin': 'DE0005933931'}, False), ({'kind': 'ETF'}, False), ({'currency': 'GBp'}, True),
    ({'exchange': 'Second venue'}, True), ({}, False),
])
def test_click_is_bound_to_the_listing_visible_before_expiry(monkeypatch, tmp_path, changed, failure):
    from dataclasses import replace
    import streamlit as st

    provider = stub_search(monkeypatch)
    original = Instrument('SAME', 'Shared', 'First venue', 'EQUITY', 'US0378331005', 'GBP')
    replies = iter((original, replace(original, **changed)))
    now = [0.]

    def lookup(self, query):
        self.last_error = 'Synthetic outage' if failure else ''
        return [next(replies)]

    def search_box(query, groups, message, applied):
        if groups:
            row = next(r for group in groups for r in group['listings'] if 'receipt' in r and 'savedId' not in r)
            shown = st.session_state.setdefault('displayed', {
                'ticker': row['ticker'], 'query': query, 'receipt': row.get('receipt')})
            if st.button('Use displayed listing'):
                return shown

    monkeypatch.setattr(provider, 'search', lookup)
    monkeypatch.setattr('portfolio_app.interface.shared.instrument_ui.render_search_box', search_box)
    monkeypatch.setattr('portfolio_app.interface.shared.instrument_ui.monotonic', lambda: now[0])
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,ticker,isin,shares\n'
                    'one,Shared,SAME,US0378331005,1\n'
                    'two,Shared,SAME,DE0005933931,1\n')
    app = launch_editor(path)
    search(app, 'SAME')
    now[0] = 15 if failure else 120
    by_label(app.button, 'Use displayed listing').click().run()
    assert not app.exception
    assert listed_id(app) == ('' if changed else 'one')
    if changed:
        assert any('listing changed' in w.value for w in app.warning)


@pytest.mark.parametrize('purchase', [False, True])
def test_unresolved_search_blocks_stale_submission_and_overrides_follow_the_listing(monkeypatch, tmp_path, purchase):
    stub_search(monkeypatch)
    path = tmp_path / 'holdings.csv'
    app = launch_editor(path)
    if purchase:
        by_label(app.button, 'Enter a purchase').click().run()
    amount = 'Quantity bought' if purchase else 'Quantity held (total)'
    save = 'Save purchase' if purchase else 'Save position'
    by_label(app.text_input, amount).set_value('3').run()
    search(app, 'nvidia')
    by_label(app.button, 'Select NVDA').click().run()
    by_label(app.selectbox, 'Valuation method').set_value('Manual pricing').run()
    by_label(app.text_input, 'Quantity unit (optional)').set_value('shares')
    by_label(app.number_input, 'Manual unit price (optional)').set_value(42.).run()
    by_label(app.text_input, 'Manual price currency').set_value('GBP')
    by_label(app.text_input, 'Manual price date').set_value('2026-01-02').run()
    search(app, 'DE0005933931')
    by_label(app.button, 'Select NVDA').click().run()
    assert not app.exception
    assert any('differs from DE0005933931' in w.value for w in app.warning)
    assert by_label(app.button, save).disabled
    by_label(app.button, 'Keep NVDA').click().run()
    assert not by_label(app.button, save).disabled
    assert by_label(app.number_input, 'Manual unit price (optional)').value == 42.
    search(app, 'nvidia')
    by_label(app.button, 'Select NVDA').click().run()
    assert by_label(app.text_input, 'Manual price date').value == '2026-01-02'
    search(app, 'nvidia')
    by_label(app.button, 'Select NVD.DE').click().run()
    assert not app.exception
    assert not by_label(app.button, save).disabled
    assert 'NVD.DE' in selection(app)
    assert by_label(app.selectbox, 'Valuation method').value == 'Automatic'
    by_label(app.selectbox, 'Valuation method').set_value('Manual pricing').run()
    assert by_label(app.text_input, 'Quantity unit (optional)').value == ''
    assert by_label(app.number_input, 'Manual unit price (optional)').value is None
    assert by_label(app.text_input, 'Manual price currency (optional)').value == ''
    assert by_label(app.text_input, 'Manual price date (optional)').value == ''
    assert by_label(app.text_input, amount).value == '3'
    assert not path.exists()


def test_manual_entry_from_replacement_search_drops_the_old_listing(monkeypatch, tmp_path):
    stub_search(monkeypatch)
    app = launch_editor(tmp_path / 'holdings.csv')
    search(app, 'nvidia')
    by_label(app.button, 'Select NVDA').click().run()
    by_label(app.text_input, 'Quantity held (total)').set_value('2.5').run()
    by_label(app.selectbox, 'Valuation method').set_value('Manual pricing').run()
    by_label(app.number_input, 'Manual unit price (optional)').set_value(42.).run()
    search(app, 'empty')
    by_label(app.button, 'Manual entry').click().run()
    assert not app.exception
    for label in ('Instrument name', 'Ticker (optional)', 'ISIN (optional)'):
        field = by_label(app.text_input, label)
        assert not field.disabled and not field.value
    assert by_label(app.number_input, 'Manual unit price (optional)').value is None
    assert by_label(app.text_input, 'Quantity held (total)').value == '2.5'


@pytest.mark.parametrize('entered, expected', [('', None), ('Second', 'position-1'), ('Third', '')])
def test_listing_match_does_not_assign_a_purchase_to_the_first_account(monkeypatch, tmp_path, entered, expected):
    stub_search(monkeypatch)
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,ticker,isin,shares,account\n'
                    'existing,NVIDIA,NVDA,US67066G1040,1,First\n'
                    'existing,NVIDIA,NVDA,US67066G1040,2,Second\n')
    original = path.read_bytes()
    app = launch_editor(path)
    by_label(app.button, 'Enter a purchase').click().run()
    by_label(app.text_input, 'Account / broker (optional)').set_value(entered)
    by_label(app.text_input, 'Quantity bought').set_value('2.5')
    by_label(app.text_input, 'Unit price').set_value('42').run()
    search(app, 'nvidia')
    by_label(app.button, 'Select NVDA').click().run()
    assert not app.exception
    destination = by_label(app.selectbox, 'Purchase destination')
    assert destination.value == expected
    if expected is None:
        assert by_label(app.button, 'Save purchase').disabled
        destination.set_value('position-1').run()
    if expected == '':
        assert by_label(app.text_input, 'Account / broker (optional)').value == entered
    assert by_label(app.text_input, 'Quantity bought').value == '2.5'
    assert by_label(app.text_input, 'Unit price').value == '42'
    assert path.read_bytes() == original

def test_a_positive_details_conflict_stops_saved_position_selection(monkeypatch, tmp_path):
    from portfolio_app.market.acquisition import Failure, Unavailable

    provider = stub_search(monkeypatch)
    candidate = Instrument('SYNTH', 'Synthetic', 'Synthetic venue', isin='US0378331005')
    monkeypatch.setattr(provider, 'search', lambda self, query: [candidate])
    def conflicting(self, listing):
        raise Unavailable(Failure.CONFLICT)
    monkeypatch.setattr(provider, 'details', conflicting)
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,ticker,isin,instrument_type,shares\nfirst,Shared,SYNTH,US0378331005,equity,1\n')
    original = path.read_bytes()
    app = launch_editor(path)
    by_label(app.text_input, 'Quantity held (total)').set_value('3').run()
    search(app, 'SYNTH')
    [b for b in app.button if b.label == 'Select SYNTH'][-1].click().run()
    assert not app.exception
    assert any('conflict' in w.value.lower() for w in app.warning)
    assert listed_id(app) == ''
    assert 'position_edit_search_applied' not in app.session_state
    assert by_label(app.text_input, 'Quantity held (total)').value == '3'
    assert path.read_bytes() == original


def test_a_new_unverified_name_cannot_inherit_a_manual_price(monkeypatch, tmp_path):
    provider = stub_search(monkeypatch)
    monkeypatch.setattr(provider, 'search', lambda self, query: [Instrument('SAME', query.title(), 'Venue')])
    app = launch_editor(tmp_path / 'holdings.csv')
    search(app, 'alpha')
    by_label(app.button, 'Select SAME').click().run()
    by_label(app.selectbox, 'Valuation method').set_value('Manual pricing').run()
    by_label(app.number_input, 'Manual unit price (optional)').set_value(42.).run()
    by_label(app.text_input, 'Manual price currency').set_value('GBP')
    by_label(app.text_input, 'Manual price date').set_value('2026-01-02').run()
    search(app, 'beta')
    by_label(app.button, 'Select SAME').click().run()
    assert not app.exception
    assert 'SAME' in selection(app)
    assert by_label(app.selectbox, 'Valuation method').value == 'Automatic'
    by_label(app.selectbox, 'Valuation method').set_value('Manual pricing').run()
    assert by_label(app.number_input, 'Manual unit price (optional)').value is None
    assert by_label(app.text_input, 'Manual price currency (optional)').value == ''
    assert by_label(app.text_input, 'Manual price date (optional)').value == ''


def test_listing_enrichment_verifies_type_identifier_and_quote_unit(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from dataclasses import replace
    from portfolio_app.interface.shared import instrument_ui as ui
    from portfolio_app.market.acquisition import Unavailable

    original = Instrument('SYN', 'First', kind='EQUITY', currency='GBp')
    enriched = replace(original, isin='US0378331005')
    calls = []

    def details(item):
        calls.append(item)
        return enriched if item == original else item

    monkeypatch.setattr(ui, 'st', SimpleNamespace(session_state={}))
    monkeypatch.setattr(ui, 'InstrumentSearch', lambda _: SimpleNamespace(details=details))
    assert ui.listing_details(original, tmp_path) == enriched
    assert ui.listing_details(replace(original, currency='GBX'), tmp_path).isin == enriched.isin
    with pytest.raises(Unavailable):
        ui.listing_details(original, tmp_path, 'DE0005933931')
    assert not ui.listing_details(replace(original, currency='GBP'), tmp_path).isin
    assert ui.listing_details(original, tmp_path) == enriched
    assert not ui.listing_details(replace(original, kind='ETF'), tmp_path).isin
    assert len(calls) == 4
