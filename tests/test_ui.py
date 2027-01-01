from list_helpers import exposure_breakdown, list_frame
from pathlib import Path
import shutil
import sys

import pytest
from streamlit.testing.v1 import AppTest

def theme_results(app):
    """The optional source price table follows the analysis results."""
    return next(table for item in reversed(app.tabs[1].dataframe) if 'Value' in (table := item.value))


def activate(app, tab, subtab=None):
    app.session_state["main_tabs"] = tab
    if subtab:
        app.session_state["rebalance_tabs"] = subtab
    return app.run()


def open_popover(app, label):
    popover = next(item for item in app.get('popover') if item.proto.popover.label == label)
    key = popover.proto.popover.id.split('-', 2)[2]
    app.session_state[key] = True
    return app.run()


def launch(data_dir, tab="Exposure", subtab=None):
    app = AppTest.from_string(
        "from pathlib import Path\n"
        "from portfolio_app.interface.ui import render_app\n"
        f"render_app(Path({str(data_dir)!r}), demo=True)\n",
        default_timeout=15,
    ).run()

    if not app.exception and (data_dir / 'holdings.csv').exists():
        app.session_state['exposure_sources_open'] = True
        app.session_state['exposure_merges_open'] = True
        activate(app, tab, subtab)
    if not (data_dir / 'holdings.csv').exists():
        by_label(app.button, 'Add position').click().run()
        by_label(app.button, 'Enter without purchase history').click().run()
    return app


def display_setting(app, label, value=None):
    by_label(app.button, 'Settings').click().run()
    elements = app.checkbox if label == 'Show sold positions' else app.get('button_group')
    field = by_label(elements, label)
    current = field.value
    if value is not None:
        field.set_value(value).run()
    by_label(app.button, 'Done').click().run()
    assert not app.exception
    return current


def position_action(app, action, position_id='position-0'):
    """Drive the new toolbar or simulate the stable-ID row event boundary."""
    if action == 'Add position':
        activate(app, 'Positions')
        by_label(app.button, 'Add position').click().run()
        return by_label(app.button, 'Enter without purchase history').click().run()
    if action in {'Positions', 'Update balances'}:
        activate(app, 'Positions')
        if app.session_state['positions_workflow'] == action:
            return app
        if app.session_state['positions_workflow'] != 'Positions':
            by_label(app.button, 'Back to positions').click().run()
        return app if action == 'Positions' else by_label(app.button, action).click().run()
    if action == 'Strategic allocation':
        return activate(app, 'Rebalance', 'Targets')
    app.session_state['position_edit_selected'] = position_id
    app.session_state['position_edit_action'] = 'Edit position'
    app.session_state['position_edit_dialog'] = True
    return app.run()


def by_label(elements, label):
    return next(element for element in elements if element.label == label)


def theme_view(app, group='holding'):
    activate(app, 'Exposure')
    by_label(app.get('button_group'), 'Exposure view').set_value('Themes & sectors').run()
    return by_label(app.selectbox, 'Group by').set_value(group).run()


def exposure_value_metric(app):
    if app.session_state['main_tabs'] != 'Exposure':
        activate(app, 'Exposure')
    return next(item for item in app.tabs[1].metric if item.label in ('Current value', 'Priced value'))


def selected_value(app):
    return exposure_value_metric(app).value


def missing_prices(app):
    import re
    return re.search(r'(\d+) missing prices', exposure_value_metric(app).proto.help)[1]


@pytest.fixture
def grouped_data(tmp_path, sample_data_dir):
    import json
    import yaml

    directory = tmp_path / "synthetic-grouping"
    shutil.copytree(sample_data_dir, directory)
    with (directory / "holdings.csv").open("a") as file:
        file.write("fund,Synthetic Fund,VVSM.DE,IE00BMC38736,2,,Core,Demo account A\n")
    prices = json.loads((directory / "demo_prices.json").read_text())
    prices["prices"]["VVSM.DE"] = {"price": 100, "currency": "EUR", "observed_at": "2026-09-04T20:00:00+00:00"}
    (directory / "demo_prices.json").write_text(json.dumps(prices))
    classes = yaml.safe_load((directory / "classifications.yaml").read_text())
    classes["fund"] = {"classifications": {"labels": [["Group A", "Funds"]]}}
    for asset in ("nvda", "tsmc"):
        classes[asset]["classifications"]["labels"] = [["Group A", "Stocks"]]
    (directory / "classifications.yaml").write_text(yaml.safe_dump(classes))
    return directory


def test_optional_smh_grouping_stock_choice_lookthrough_and_filters(grouped_data):
    before = {name: (grouped_data / name).read_bytes() for name in ("holdings.csv", "classifications.yaml")}
    app = launch(grouped_data)
    theme_view(app, 'holding')
    assert not app.exception
    assert by_label(app.checkbox, "Group SMH with related stocks").value is False
    by_label(app.selectbox, "Group by").set_value("holding").run()
    by_label(app.checkbox, "Group SMH with related stocks").check().run()
    assert not app.exception
    assert set(by_label(app.multiselect, "Stocks in the SMH group").value) == {"nvda", "tsmc"}
    for representation in ("Instruments", "ETF look-through"):
        by_label(app.toggle, "Break down ETFs").set_value(representation == "ETF look-through").run()
        assert not app.exception
        table = theme_results(app)
        assert table["Value"].sum() == 944
        assert table.loc[table.Category == "SMH + related stocks", "Value"].tolist() == [560]
        # This synthetic selection includes an unpriced position.
        assert table["Allocation %"].isna().all()
    by_label(app.get('button_group'), 'Exposure view').set_value('Assets').run()
    effective = list_frame(app, 'Exposure assets')
    assert effective.loc[effective.Asset == "Nvidia", "Total"].tolist() == [256]
    theme_view(app)
    by_label(app.checkbox, "Show tickers").check().run()
    assert theme_results(app).Category.str.contains("view-group").sum() == 0
    by_label(app.multiselect, "Stocks in the SMH group").set_value(["nvda"]).run()
    assert not app.exception
    table = theme_results(app)
    assert table.loc[table.Category == "SMH + related stocks", "Value"].tolist() == [440]
    by_label(app.multiselect, "Holdings").set_value(["nvda"]).run()
    assert not app.exception
    assert theme_results(app)["Value"].tolist() == [240]
    assert theme_results(app)["Allocation %"].tolist() == [100.]
    by_label(app.checkbox, "Group SMH with related stocks").uncheck().run()
    assert not app.exception
    assert theme_results(app).Category.tolist() == ["Nvidia (NVDA)"]
    assert all((grouped_data / name).read_bytes() == content for name, content in before.items())


def test_smh_group_uses_fund_labels_and_shows_original_members(grouped_data):
    from portfolio_app.exposure.label_comparison import Label

    app = launch(grouped_data)
    theme_view(app, 'selected_labels')
    by_label(app.checkbox, "Group SMH with related stocks").check().run()
    by_label(app.toggle, "Break down ETFs").set_value(True).run()
    assert not app.exception
    assert theme_results(app)["Value"].sum() == 944  # Includes Unclassified.
    root = (Label("labels", ("Group A",)).key,)
    by_label(app.selectbox, "Detail view").set_value(root).run()
    assert not app.exception
    assert theme_results(app).Investment.tolist() == ["SMH + related stocks"]
    detail = next(item.value for item in app.dataframe if "Within group (%)" in item.value)
    assert detail["Value"].sum() == 560
    assert set(detail.Investment) == {"Synthetic Fund", "Nvidia", "TSMC"}
    by_label(app.multiselect, "Stocks in the SMH group").set_value([]).run()
    assert not app.exception
    assert theme_results(app)["Value"].sum() == 560  # Fund and stocks separate within Group A.


def test_warm_navigation_reads_the_journal_once_per_render(sample_data_dir, monkeypatch):
    from portfolio_app.ledger import account_journal

    app = launch(sample_data_dir)
    reads = []
    load = account_journal.load_journal

    def count_reads(directory):
        reads.append(directory)
        return load(directory)

    monkeypatch.setattr(account_journal, 'load_journal', count_reads)
    for tab in ('Positions', 'Rebalance', 'Overview'):
        reads.clear()
        activate(app, tab)
        assert not app.exception
        assert reads == [sample_data_dir]


def test_open_dialog_observes_journal_published_during_parent_render(sample_data_dir, monkeypatch):
    from portfolio_app.interface import ui
    from portfolio_app.interface.views.positions import position_ui
    from portfolio_app.ledger.account_journal import Journal, load_journal, save_journal

    app = launch(sample_data_dir, tab='Positions')
    app.session_state['position_edit_selected'] = 'position-0'
    app.session_state['position_edit_action'] = 'Edit position'
    app.session_state['position_edit_dialog'] = True
    render = ui.render_position_dialog
    reload_values = position_ui._reload_dialog_values
    published, displayed = [], []

    def publish_once(*args, **kwargs):
        if not published:
            save_journal(sample_data_dir, Journal(version=2), None)
            published.append(load_journal(sample_data_dir)[1])
        return render(*args, **kwargs)

    def observe_inputs(directory, **kwargs):
        displayed.append(kwargs['inputs'].snapshot.holdings.attrs['history_journal_revision'])
        return reload_values(directory, **kwargs)

    monkeypatch.setattr(ui, 'render_position_dialog', publish_once)
    monkeypatch.setattr(position_ui, '_reload_dialog_values', observe_inputs)
    app.run()
    assert not app.exception
    assert published and displayed == published


def test_standalone_dialog_rechecks_snapshots_captured_before_mount(tmp_path, monkeypatch):
    from portfolio_app.performance import position_summary
    from portfolio_app.portfolio.positions import read_snapshot
    from synthetic_sample import create_sample_data

    create_sample_data(tmp_path)
    # The caller can capture effective rows and a valuation before the dialog
    # exists. A later default baseline cannot certify those earlier reads.
    script = f"""
from pathlib import Path
import streamlit as st
from portfolio_app.interface.shared.input_cache import load_inputs
from portfolio_app.interface.views.positions.position_ui import render_position_dialog
root = Path({str(tmp_path)!r})
before = load_inputs(root).snapshot
if not st.session_state.get('published'):
    path = root/'holdings.csv'
    path.write_text(path.read_text().replace('Nvidia', 'Renamed instrument'))
    st.session_state['published'] = True
st.session_state.update(position_edit_selected='position-0', position_edit_action='Details', position_edit_dialog=True)
render_position_dialog(root/'holdings.csv', before, {{}}, demo=True)
"""
    rendered = []
    def record(row, directory, journal, **kwargs):
        rendered.append((row['name'], kwargs['input_revisions'][0]))
    monkeypatch.setattr(position_summary, 'render_position_summary', record)
    app = AppTest.from_string(script, default_timeout=15).run()
    assert not app.exception
    assert rendered == [('Renamed instrument', read_snapshot(tmp_path/'holdings.csv').revision)]


def test_open_position_keeps_the_last_complete_journal_when_another_source_is_invalid(tmp_path, monkeypatch):
    from portfolio_app.interface import ui
    from portfolio_app.ledger.account_journal import Journal, save_journal
    from portfolio_app.performance import position_summary
    from synthetic_sample import create_sample_data

    create_sample_data(tmp_path)
    app = launch(tmp_path, tab='Positions')
    app.session_state['position_edit_selected'] = 'position-0'
    app.session_state['position_edit_action'] = 'Details'
    app.session_state['position_edit_dialog'] = True
    render = ui.render_position_dialog
    displayed = []

    def publish_after_valuation(*args, **kwargs):
        save_journal(tmp_path, Journal(version=2), None)
        (tmp_path/'allocation.yaml').write_text('buckets: [')
        return render(*args, **kwargs)

    def record(row, directory, journal, **kwargs):
        displayed.append((journal.version, kwargs['input_revisions'][1]))

    monkeypatch.setattr(ui, 'render_position_dialog', publish_after_valuation)
    monkeypatch.setattr(position_summary, 'render_position_summary', record)
    app.run()
    assert not app.exception
    assert displayed == [(Journal().version, None)]
    assert any('last valid position' in warning.value for warning in app.warning)


def test_position_detail_rechecks_a_journal_published_after_row_selection(tmp_path, monkeypatch):
    from portfolio_app.interface.views.positions import position_detail
    from portfolio_app.ledger.account_journal import Journal, load_journal, save_journal
    from portfolio_app.performance import position_summary

    from synthetic_sample import create_sample_data
    create_sample_data(tmp_path)
    app = launch(tmp_path, tab='Positions')
    app.session_state['position_edit_selected'] = 'position-0'
    app.session_state['position_edit_action'] = 'Details'
    app.session_state['position_edit_dialog'] = True
    render = position_detail.render_position_detail
    revisions, rendered = [], []

    def publish_once(*args, **kwargs):
        revisions.append(kwargs['input_revisions'][1])
        if len(revisions) == 1:
            save_journal(tmp_path, Journal(version=2), None)
        return render(*args, **kwargs)

    def summary(*args, **kwargs):
        rendered.append(kwargs['input_revisions'][1])

    monkeypatch.setattr(position_detail, 'render_position_detail', publish_once)
    monkeypatch.setattr(position_summary, 'render_position_summary', summary)
    app.run()
    assert not app.exception
    revision = load_journal(tmp_path)[1]
    assert revisions[0] is None and revisions[-1] == revision
    assert rendered == [revision]


def test_demo_launch_and_subset_selection(sample_data_dir):
    app = launch(sample_data_dir)
    assert not app.exception
    assert selected_value(app) == "€744.00"
    assert missing_prices(app) == "1"
    by_label(app.multiselect, "Portfolio").set_value(["AI Sleeve"]).run()
    assert not app.exception
    assert selected_value(app) == "€520.00"
    assert missing_prices(app) == "0"
    holdings = next(item for item in app.tabs[1].dataframe if "shares" in item.value).value
    assert holdings["portfolio_weight"].sum() == pytest.approx(100)


def test_allocations_and_holdings_default_to_decreasing_weight(sample_data_dir):
    app = launch(sample_data_dir)
    assert not app.exception
    assert by_label(app.checkbox, "Show tickers").value is False
    assert list_frame(app, "Exposure assets")["Allocation %"].dropna().is_monotonic_decreasing
    assert next(item for item in app.tabs[1].dataframe if "shares" in item.value).value["portfolio_weight"].dropna().is_monotonic_decreasing


def test_ticker_display_toggle_preserves_selected_instrument_ids(sample_data_dir):
    app = launch(sample_data_dir)
    by_label(app.multiselect, "Holdings").set_value(["nvda", "tsmc"]).run()
    initial = selected_value(app)
    for enabled in (True, False, True, False):
        by_label(app.checkbox, "Show tickers").set_value(enabled).run()
        assert not app.exception
        assert by_label(app.multiselect, "Holdings").value == ["nvda", "tsmc"]
        assert selected_value(app) == initial
    by_label(app.multiselect, "Portfolio").set_value(["AI Sleeve"]).run()
    assert list_frame(app, "Exposure assets")["Allocation %"].dropna().is_monotonic_decreasing
    assert next(item for item in app.tabs[1].dataframe if "shares" in item.value).value["portfolio_weight"].dropna().is_monotonic_decreasing


def test_names_are_cleaned_for_display_without_changing_saved_holdings(tmp_path, sample_data_dir):
    shutil.copy(sample_data_dir / "demo_prices.json", tmp_path)
    path = tmp_path / "holdings.csv"
    source = "id,name,shares,ticker\nsynthetic,SYNTHETIC SYSTEMS INC,2,NVDA\n"
    path.write_text(source)
    app = launch(tmp_path)
    assert not app.exception
    assert next(item for item in app.tabs[1].dataframe if "shares" in item.value).value.iloc[0]["name"] == "Synthetic Systems"
    assert list_frame(app, "Exposure assets").iloc[0]["Asset"] == "Synthetic Systems"
    by_label(app.checkbox, "Show tickers").check().run()
    assert list_frame(app, "Exposure assets").iloc[0]["Ticker"] == "NVDA"
    position_action(app, "Edit position")
    assert by_label(app.text_input, "Instrument name").value == "SYNTHETIC SYSTEMS INC"
    assert path.read_text() == source


def test_hierarchy_controls_charts_and_branch_filters(sample_data_dir):
    app = launch(sample_data_dir)
    theme_view(app, 'holding')
    by_label(app.selectbox, "Group by").set_value("taxonomy:ai").run()
    assert not app.exception
    by_label(app.selectbox, "Hierarchy root").set_value(("AI", "AI Infrastructure")).run()
    assert not app.exception
    by_label(app.selectbox, "View depth").set_value(1).run()
    assert not app.exception
    table = theme_results(app)
    assert table["Value"].sum() == 384
    assert set(table["Category"].str.strip()) == {"Energy", "Networking"}
    assert "Classification path" not in table
    by_label(app.checkbox, "Show classification paths").check().run()
    assert "Classification path" in theme_results(app)
    by_label(app.checkbox, "Show individual assets beneath labels").check().run()
    for kind in ("Sunburst", "Bar", "Treemap", "Pie"):
        by_label(app.selectbox, "Chart").set_value(kind).run()
        assert not app.exception
        assert len(app.tabs[1].get("plotly_chart")) == 1
    by_label(app.multiselect, "ai branches").set_value([("AI", "AI Infrastructure", "Energy")]).run()
    assert not app.exception
    assert selected_value(app) == "€224.00"
    assert set(next(item for item in app.tabs[1].dataframe if "shares" in item.value).value["id"]) == {"enr", "vst"}
    # A changed taxonomy must not retain an invalid root from the previous view.
    by_label(app.selectbox, "Group by").set_value("taxonomy:sector").run()
    assert not app.exception


def test_empty_subset_and_all_missing_are_usable(sample_data_dir):
    app = launch(sample_data_dir)
    by_label(app.multiselect, "Holdings").set_value([]).run()
    assert not app.exception
    assert any("No holdings match" in item.value for item in app.info)
    by_label(app.multiselect, "Holdings").set_value(["unpriced"]).run()
    assert not app.exception
    assert selected_value(app) == "€0.00"
    assert missing_prices(app) == "1"
    assert len(app.tabs[1].get("plotly_chart")) == 0
    assert len(next(item for item in app.tabs[1].dataframe if "shares" in item.value).value) == 1


def test_invalid_data_is_actionable(tmp_path):
    (tmp_path / "holdings.csv").write_text("id,name,shares\na,Asset,-5\n")
    app = launch(tmp_path)
    assert not app.exception
    assert "nonnegative" in app.error[0].value


def test_empty_holdings(tmp_path):
    (tmp_path / "holdings.csv").write_text("id,name,shares\n")
    (tmp_path / "classifications.yaml").write_text("")
    app = launch(tmp_path)
    assert not app.exception
    activate(app, 'Positions')
    assert any(item.value == 'No positions' for item in app.caption)
    assert by_label(app.button, 'Import')


@pytest.mark.parametrize("analytics", [False, True])
def test_provider_failures_do_not_crash_app(sample_data_dir, monkeypatch, analytics):
    from threading import Event

    from portfolio_app.analytics import fundamental_refresh
    from portfolio_app.market.market_data import RequestCoordinator
    from portfolio_app.workspace.display_preferences import save_overview_view

    requested = Event()

    class OfflineMetrics:
        def fetch(self, ticker):
            requested.set()
            raise ConnectionError("test fundamentals offline")

    if analytics:
        save_overview_view(sample_data_dir, "Analytics")
    workers = RequestCoordinator()
    monkeypatch.setattr(fundamental_refresh, "coordinator", workers)
    monkeypatch.setattr(fundamental_refresh, "MetricsReader", lambda market: OfflineMetrics())
    app = AppTest.from_string(
        "from pathlib import Path\n"
        "from portfolio_app.interface.ui import render_app\n"
        "from portfolio_app.market.prices import PriceService\n"
        "class OfflineProvider:\n"
        "    def price(self, ticker):\n"
        "        raise ConnectionError('test provider offline')\n"
        "    def fx(self, currency):\n"
        "        raise ConnectionError('test provider offline')\n"
        f"render_app(Path({str(sample_data_dir)!r}), price_service=PriceService(OfflineProvider()))\n",
        default_timeout=15,
    )
    try:
        app.run()
    finally:
        workers.close()
    assert requested.is_set() == analytics
    assert not app.exception
    app.session_state['exposure_sources_open'] = True
    assert missing_prices(app) == "7"
    assert len(next(item for item in app.tabs[1].dataframe if "shares" in item.value).value) == 7


def test_zero_positions_and_missing_classifications(tmp_path, sample_data_dir):
    shutil.copy(sample_data_dir / "demo_prices.json", tmp_path)
    (tmp_path / "holdings.csv").write_text("id,name,shares,ticker\na,Asset,0,NVDA\n")
    (tmp_path / "classifications.yaml").write_text("")
    app = launch(tmp_path)
    assert not app.exception
    assert any(item.value == "No open positions" for item in app.info)
    display_setting(app, 'Show sold positions', True)
    assert selected_value(app) == "€0.00"
    assert len(app.tabs[1].get("plotly_chart")) == 0


def test_actual_streamlit_entrypoint(monkeypatch, sample_data_dir):
    import portfolio_app.interface.ui

    script = Path(portfolio_app.interface.ui.__file__)
    monkeypatch.setattr(sys, "argv", [str(script), "--data-dir", str(sample_data_dir), "--demo", "--skip-intro"])
    app = AppTest.from_file(script, default_timeout=15).run()
    assert not app.exception
    assert selected_value(app) == "€744.00"


def test_target_column_is_optional_and_not_a_filter(tmp_path, sample_data_dir):
    shutil.copy(sample_data_dir / "demo_prices.json", tmp_path)
    (tmp_path / "holdings.csv").write_text(
        "id,name,shares,ticker,target_allocation,portfolio\n"
        "a,Asset,1,nvda,15%,AI\nb,Other,2,tsm,,Core\n"
    )
    (tmp_path / "classifications.yaml").write_text("")
    app = launch(tmp_path)
    assert not app.exception
    assert all(item.label != "Target Allocation" for item in app.multiselect)
    table = next(item for item in app.tabs[1].dataframe if "shares" in item.value).value
    assert table["ticker"].tolist() == ["NVDA", "TSM"]
    assert table["target_allocation"].iloc[0] == 15
    assert table["target_allocation"].isna().sum() == 1
    by_label(app.multiselect, "Portfolio").set_value(["AI"]).run()
    assert next(item for item in app.tabs[1].dataframe if "shares" in item.value).value["target_allocation"].iloc[0] == 15
    by_label(app.multiselect, "Portfolio").set_value(["Core"]).run()
    assert "target_allocation" not in next(item for item in app.tabs[1].dataframe if "shares" in item.value).value


def test_etf_breakdown_and_look_through(tmp_path, sample_data_dir):
    import json
    from portfolio_app.funds.etf import load_funds

    shutil.copytree(sample_data_dir / "etfs", tmp_path / "etfs")
    constituents = load_funds(tmp_path / "etfs")[0].constituents
    nvidia_indirect = 1000 * constituents.loc[constituents["ticker"] == "NVDA", "weight"].iloc[0]
    shutil.copy(sample_data_dir / "classifications.yaml", tmp_path)
    prices = json.loads((sample_data_dir / "demo_prices.json").read_text())
    prices["prices"]["VVSM.DE"] = {"price": 100, "currency": "EUR", "observed_at": "2026-09-04T15:30:00+00:00"}
    (tmp_path / "demo_prices.json").write_text(json.dumps(prices))
    (tmp_path / "holdings.csv").write_text(
        "id,name,shares,ticker,isin,portfolio,account\n"
        "nvda,Nvidia,10,nvda,US67066G1040,AI,Main\n"
        "semis,Semiconductor UCITS,10,vvsm.de,IE00BMC38736,AI,Main\n"
    )
    app = launch(tmp_path)
    assert not app.exception
    activate(app, 'Overview')
    assert by_label(app.metric, 'Current value').value == "€1,800.00"
    activate(app, 'Exposure')
    assert not any(item.label == 'Fund breakdowns' for item in app.radio)
    by_label(app.button, 'ETF sources').click().run()
    assert not app.exception
    by_label(app.segmented_control, 'ETF sources').set_value('Saved breakdowns').run()
    assert any(item.label == 'Fund breakdowns' for item in app.radio)
    assert not any(item.label == 'Breakdown view' for item in app.segmented_control)
    app.session_state['etf_setup_open'] = None
    app.run()
    by_label(app.toggle, "Break down ETFs").set_value(True).run()
    assert not app.exception
    effective = list_frame(app, 'Exposure assets')
    breakdown = exposure_breakdown(app)
    nvidia = breakdown.loc[breakdown.Ticker.eq('NVDA')].iloc[0]
    assert nvidia["Direct"] == 800
    assert nvidia["ETF-derived"] == pytest.approx(nvidia_indirect)
    assert effective["Total"].sum() == pytest.approx(1800)
    assert selected_value(app) == "€1,800.00"
    theme_view(app, "taxonomy:ai")
    by_label(app.selectbox, "Hierarchy root").set_value(("AI", "Compute", "GPUs")).run()
    assert not app.exception
    assert theme_results(app).empty  # The selected leaf is shown as the separate total.
    by_label(app.checkbox, "Show individual assets beneath labels").check().run()
    assert theme_results(app).iloc[0]["Value"] == pytest.approx(800 + nvidia_indirect)
    by_label(app.selectbox, "Chart").set_value("Pie").run()
    assert not app.exception
    by_label(app.toggle, "Break down ETFs").set_value(False).run()
    assert not app.exception
    assert not any("ETF-derived" in table.value.columns for table in app.dataframe)


def test_plain_smh_with_ucits_isin_is_actionable(tmp_path, sample_data_dir):
    shutil.copytree(sample_data_dir / "etfs", tmp_path / "etfs")
    (tmp_path / "holdings.csv").write_text("id,name,shares,ticker,isin\nsmh,UCITS,1,SMH,IE00BMC38736\n")
    (tmp_path / "classifications.yaml").write_text("")
    app = launch(tmp_path)
    assert not app.exception
    assert "SMH.L" in app.error[0].value


def test_incomplete_investment_chart_displays_ticker_once(tmp_path, sample_data_dir):
    import json

    shutil.copy(sample_data_dir / "demo_prices.json", tmp_path)
    (tmp_path / "holdings.csv").write_text(
        "id,name,shares,ticker\npriced,Synthetic Supplier,1,NVDA\nunpriced,Pending Quote,1,\n"
    )
    app = launch(tmp_path)
    theme_view(app, "holding")
    by_label(app.checkbox, "Show tickers").check().run()
    assert not app.exception
    assert missing_prices(app) == "1"
    trace = json.loads(app.tabs[1].get("plotly_chart")[0].proto.spec)["data"][0]
    assert [name for name in trace["labels"] if "NVDA" in name] == ["Synthetic Supplier (NVDA)"]


def test_show_tickers_preserves_merged_hierarchy_leaf_across_exchanges(tmp_path, sample_data_dir):
    import json
    from portfolio_app.funds.etf import load_funds

    shutil.copytree(sample_data_dir / "etfs", tmp_path / "etfs")
    weight = load_funds(tmp_path / "etfs")[0].constituents.set_index("ticker").loc["NVDA", "weight"]
    prices = json.loads((sample_data_dir / "demo_prices.json").read_text())
    prices["prices"]["NVD.DE"] = prices["prices"]["NVDA"]
    prices["prices"]["VVSM.DE"] = {"price": 100, "currency": "EUR", "observed_at": "2026-09-04T15:30:00+00:00"}
    (tmp_path / "demo_prices.json").write_text(json.dumps(prices))
    (tmp_path / "holdings.csv").write_text(
        "id,name,shares,ticker,isin\n"
        "supplier,Synthetic Supplier,1,NVD.DE,US67066G1040\n"
        "fund,Synthetic Fund Position,10,VVSM.DE,IE00BMC38736\n"
    )
    (tmp_path / "classifications.yaml").write_text("supplier:\n  classifications:\n    test:\n      - [Synthetic, Branch]\n")
    app = launch(tmp_path)
    theme_view(app, 'holding')
    by_label(app.toggle, "Break down ETFs").set_value(True).run()
    by_label(app.selectbox, "Group by").set_value("taxonomy:test").run()
    by_label(app.checkbox, "Show individual assets beneath labels").check().run()
    by_label(app.checkbox, "Show tickers").check().run()
    assert not app.exception
    table = theme_results(app)
    leaf = table.loc[table.Category.str.strip() == "Synthetic Supplier (NVD.DE)"]
    assert len(leaf) == 1
    assert leaf.iloc[0]["Value"] == pytest.approx(80 + 1000 * weight)


def test_stale_snapshot_warning_and_update_failure(monkeypatch, sample_data_dir):
    import portfolio_app.interface.views.funds.etf_ui as etf_ui

    monkeypatch.setattr(etf_ui, "snapshot_age_days", lambda fund: 10)

    def failed_update(fund):
        raise ConnectionError("provider offline")

    monkeypatch.setattr(etf_ui, "refresh_snapshot", failed_update)
    app = AppTest.from_string(
        "from pathlib import Path\n"
        "from portfolio_app.funds.etf import load_funds\n"
        "from portfolio_app.interface.views.funds.etf_ui import render_snapshot_controls\n"
        f"render_snapshot_controls(load_funds(Path({str(sample_data_dir / 'etfs')!r})))\n"
    ).run()
    assert not app.exception
    assert any("10 days old" in warning.value for warning in app.warning)
    by_label(app.button, "Update from VanEck").click().run()
    assert not app.exception
    assert any("keeping the snapshot" in warning.value for warning in app.warning)


def test_snapshot_update_button_success(monkeypatch, sample_data_dir):
    import portfolio_app.interface.views.funds.etf_ui as etf_ui

    monkeypatch.setattr(etf_ui, "refresh_snapshot", lambda fund: fund)
    app = AppTest.from_string(
        "from pathlib import Path\n"
        "from portfolio_app.funds.etf import load_funds\n"
        "from portfolio_app.interface.views.funds.etf_ui import render_snapshot_controls\n"
        f"render_snapshot_controls(load_funds(Path({str(sample_data_dir / 'etfs')!r})))\n"
    ).run()
    by_label(app.button, "Update from VanEck").click().run()
    assert not app.exception
    assert "holdings checked" in app.success[0].value


def test_create_position_from_empty_app_and_reopen(tmp_path, sample_data_dir):
    from portfolio_app.portfolio.holdings import load_holdings

    # No holdings or classifications file is needed to create the first position.
    app = launch(tmp_path)
    assert not app.exception
    by_label(app.button, "Manual entry").click().run()
    by_label(app.text_input, "Instrument name").set_value("New asset")
    by_label(app.text_input, "Quantity held (total)").set_value(str(1.23456789)).run()
    assert not any("sleeve" in box.label for box in app.text_input)
    by_label(app.text_input, "Account / broker (optional)").set_value("Broker")
    by_label(app.text_input, "Average buy-in per unit (optional)").set_value(str(42.50)).run()
    by_label(app.number_input, "Target allocation % (optional)").set_value(10.0)
    by_label(app.button, "Save position").click().run()
    assert not app.exception
    assert any("Saved New asset" in item.value for item in app.success)
    frame = load_holdings(tmp_path / "holdings.csv")
    assert len(frame) == 1
    assert frame.iloc[0]["shares"] == pytest.approx(1.23456789)
    assert frame.iloc[0]["acquisition_currency"] == "EUR"
    assert frame.iloc[0]["target_allocation"] == 0.1
    shutil.copy(sample_data_dir / "demo_prices.json", tmp_path)
    reopened = launch(tmp_path)
    assert not reopened.exception
    assert next(item for item in reopened.tabs[1].dataframe if "shares" in item.value).value.iloc[0]["name"] == "New asset"
    assert next(item for item in reopened.tabs[1].dataframe if "shares" in item.value).value.iloc[0]["acquisition_price"] == 42.5


def test_edit_position_updates_total_shares_buy_in_and_currency(tmp_path, sample_data_dir):
    from portfolio_app.portfolio.holdings import load_holdings

    shutil.copy(sample_data_dir / "demo_prices.json", tmp_path)
    (tmp_path / "holdings.csv").write_text(
        "id,name,ticker,shares,portfolio,account,acquisition_price,acquisition_currency\n"
        "nvda,Nvidia,NVDA,10,AI,Broker,100,EUR\n"
    )
    app = launch(tmp_path)
    position_action(app, "Edit position")
    by_label(app.text_input, "Quantity held (total)").set_value(str(15.0)).run()
    by_label(app.text_input, "Average buy-in per unit (optional)").set_value(str(106.666667)).run()
    by_label(app.button, "Save position").click().run()
    assert not app.exception
    frame = load_holdings(tmp_path / "holdings.csv")
    assert len(frame) == 1
    assert frame.iloc[0]["shares"] == 15
    assert frame.iloc[0]["acquisition_price"] == pytest.approx(106.666667)
    assert selected_value(app) == "€1,200.00"
    assert (tmp_path / ".backups").exists()


def test_create_position_validation_error_does_not_save(tmp_path):
    app = launch(tmp_path)
    by_label(app.text_input, "Quantity held (total)").set_value(str(1.0)).run()
    assert by_label(app.button, "Save position").disabled
    by_label(app.button, "Manual entry").click().run()
    by_label(app.button, "Save position").click().run()
    assert not app.exception
    assert any("nonempty name" in item.value for item in app.error)
    assert not (tmp_path / "holdings.csv").exists()


def test_edit_stale_file_prompts_reload_without_overwrite(tmp_path, sample_data_dir):
    shutil.copy(sample_data_dir / "demo_prices.json", tmp_path)
    path = tmp_path / "holdings.csv"
    path.write_text("id,name,ticker,shares\nnvda,Nvidia,NVDA,10\n")
    app = launch(tmp_path)
    position_action(app, "Edit position")
    changed = "id,name,ticker,shares\nnvda,Nvidia,NVDA,20\n"
    path.write_text(changed)
    by_label(app.text_input, "Quantity held (total)").set_value(str(15.0))
    by_label(app.button, "Save position").click().run()
    assert not app.exception
    assert any("Holdings changed" in item.value for item in app.warning)
    assert path.read_text() == changed
    by_label(app.button, "Reload position form").click().run()
    assert not app.exception


def test_new_ucits_position_rejects_bare_smh_before_save(tmp_path, sample_data_dir):
    shutil.copytree(sample_data_dir / "etfs", tmp_path / "etfs")
    app = launch(tmp_path)
    by_label(app.button, "Manual entry").click().run()
    by_label(app.text_input, "Instrument name").set_value("VanEck UCITS")
    by_label(app.text_input, "Ticker (optional)").set_value("smh")
    by_label(app.text_input, "ISIN (optional)").set_value("IE00BMC38736")
    by_label(app.text_input, "Quantity held (total)").set_value(str(1.0)).run()
    by_label(app.button, "Save position").click().run()
    assert not app.exception
    assert any("SMH.L" in item.value for item in app.error)
    assert not (tmp_path / "holdings.csv").exists()


def test_new_position_is_visible_after_filters_were_cleared(tmp_path, sample_data_dir):
    shutil.copy(sample_data_dir / "demo_prices.json", tmp_path)
    (tmp_path / "holdings.csv").write_text("id,name,ticker,shares,portfolio\nnvda,Nvidia,NVDA,10,AI\n")
    app = launch(tmp_path)
    by_label(app.multiselect, "Holdings").set_value([]).run()
    position_action(app, 'Add position')
    by_label(app.button, "Manual entry").click().run()
    by_label(app.text_input, "Instrument name").set_value("Arista")
    by_label(app.text_input, "Ticker (optional)").set_value("anet")
    by_label(app.text_input, "Quantity held (total)").set_value(str(1.0)).run()
    by_label(app.button, "Save position").click().run()
    assert not app.exception
    activate(app, 'Exposure')
    assert len(next(item for item in app.tabs[1].dataframe if "shares" in item.value).value) == 2
    assert "ANET" in next(item for item in app.tabs[1].dataframe if "shares" in item.value).value["ticker"].tolist()


def test_new_buy_in_requires_currency_but_legacy_amount_is_not_guessed(tmp_path, sample_data_dir):
    from portfolio_app.portfolio.holdings import load_holdings

    shutil.copy(sample_data_dir / "demo_prices.json", tmp_path)
    path = tmp_path / "holdings.csv"
    path.write_text("id,name,ticker,shares,acquisition_price\nnvda,Nvidia,NVDA,10,100\n")
    app = launch(tmp_path)
    position_action(app, "Edit position")
    assert by_label(app.selectbox, "Buy-in currency").value == ""
    by_label(app.text_input, "Average buy-in per unit (optional)").set_value(str(110.)).run()
    by_label(app.button, "Save position").click().run()
    assert not app.exception
    assert any("Enter the currency" in item.value for item in app.error)
    assert load_holdings(path)["acquisition_price"].iloc[0] == 100
    by_label(app.text_input, "Average buy-in per unit (optional)").set_value(str(100.)).run()
    by_label(app.text_input, "Quantity held (total)").set_value(str(11.)).run()
    by_label(app.button, "Save position").click().run()
    assert not app.exception
    assert load_holdings(path)["shares"].iloc[0] == 11
    assert load_holdings(path)["acquisition_currency"].iloc[0] == ""


def test_inactive_leverage_skips_portfolio_exposure_cache_key(sample_data_dir, monkeypatch):
    from portfolio_app.interface import ui
    def unexpected_signature(*args):
        pytest.fail('An inactive leverage calculation must not serialize the ledger and fund universe')
    monkeypatch.setattr(ui, 'analytical_signature', unexpected_signature)
    app = launch(sample_data_dir, tab='Overview')
    assert not app.exception
    activate(app, 'Positions')
    assert not app.exception


def test_exposure_reuses_loaded_fund_revision_and_displays_same_day_corrections(tmp_path, monkeypatch):
    import pandas as pd
    etfs = tmp_path / 'etfs'
    etfs.mkdir()
    (etfs / 'invented.yaml').write_text(
        'fund_id: sample\nname: Invented fund\nisin: ZZ1234567890\ntickers: []\n'
        'as_of: 2026-01-01\nsource: synthetic\nholdings_file: rows.csv\n')
    header = 'constituent_id,name,ticker,isin,weight\n'
    csv = etfs / 'rows.csv'
    csv.write_text(header + 'company,Invented company,ZZZ,,0.4\n')
    (tmp_path / 'holdings.csv').write_text(
        'id,name,isin,shares,instrument_type,manual_price,manual_price_currency,manual_price_date,quantity_unit\n'
        'sample,Invented fund,ZZ1234567890,2,etf,100,EUR,2026-01-01,units\n')
    serialize = pd.DataFrame.to_json
    def check(frame, *args, **kwargs):
        assert 'constituent_id' not in frame.columns, 'The loaded fund already has a source revision'
        return serialize(frame, *args, **kwargs)
    monkeypatch.setattr(pd.DataFrame, 'to_json', check)
    app = launch(tmp_path)
    assert not app.exception and not list(app.error), [item.value for item in app.error]
    by_label(app.toggle, 'Break down ETFs').set_value(True).run()
    def indirect():
        assert not app.exception
        rows = exposure_breakdown(app)
        return rows.loc[rows.Ticker.eq('ZZZ'), 'ETF-derived'].item()
    assert indirect() == 80
    app.run()
    assert indirect() == 80
    csv.write_text(header + 'company,Invented company,ZZZ,,0.6\n')
    app.run()
    assert indirect() == 120
