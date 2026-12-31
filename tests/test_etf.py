from dataclasses import replace
from datetime import date
from pathlib import Path
import shutil
from zipfile import ZipFile
import xml.etree.ElementTree as ET

import pandas as pd
import pytest

from portfolio_app.exposure.aggregation import aggregate, aggregate_dimension
from portfolio_app.funds.etf import (
    FundSnapshot, effective_exposure_table, expand_etfs, fund_breakdown,
    group_fund_positions, load_funds, matching_fund, snapshot_age_days, validate_constituents,
)
from portfolio_app.exposure.exposures import normalize_exposures
from portfolio_app.portfolio.grouping import InstrumentGroup, group_classifications, group_exposures, group_members_table
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.funds.providers.vaneck import parse_holdings, refresh_snapshot


@pytest.fixture
def fund():
    return FundSnapshot(
        "smh_ucits", "VanEck Semiconductor UCITS ETF", "IE00BMC38736", ("VVSM.DE", "SMH.L"),
        date(2026, 9, 4), "https://www.vaneck.com/", pd.DataFrame([
            {"constituent_id": "nvda", "name": "Nvidia Corp", "ticker": "NVDA", "isin": "US67066G1040", "weight": 0.08},
            {"constituent_id": "tsmc", "name": "TSMC", "ticker": "TSM", "isin": "US8740391003", "weight": 0.07},
        ]),
    )


@pytest.fixture
def positions():
    return pd.DataFrame([
        {"position_id": "p1", "id": "my-nvidia", "name": "Nvidia", "ticker": "NVDA", "isin": "US67066G1040", "current_value_reporting": 2000., "portfolio": "AI", "account": "A"},
        {"position_id": "p2", "id": "semis", "name": "SMH UCITS", "ticker": "VVSM.DE", "isin": "IE00BMC38736", "current_value_reporting": 10000., "portfolio": "AI", "account": "B"},
        {"position_id": "p3", "id": "us-smh", "name": "US SMH", "ticker": "SMH", "isin": "US92189F6768", "current_value_reporting": 500., "portfolio": "Core", "account": "B"},
    ])


def test_fund_position_groups_preserve_identifier_priority_order_and_shared_listings(fund):
    first = replace(fund, isin='ISIN-A', wkn='WKN-A', tickers=('SHARED', 'SHARED'))
    second = replace(fund, isin='ISIN-B', wkn='WKN-B', tickers=('SHARED', 'B'))
    funds = [first, second]
    rows = [
        {'isin': ' isin-a ', 'wkn': 'WKN-B', 'ticker': 'B'},
        {'isin': 'UNKNOWN', 'ticker': 'SHARED'},
        {'wkn': ' wkn-b ', 'ticker': 'SHARED'},
        {'wkn': 'UNKNOWN', 'ticker': 'SHARED'},
        {'ticker': ' shared '},
        {},
        {'isin': 'ISIN-A', 'account': 'another synthetic account'},
    ]
    groups = group_fund_positions(funds, iter(rows))
    assert groups == [[rows[0], rows[6]], [rows[2]]]
    assert groups == [[row for row in rows if matching_fund(row, funds) is item] for item in funds]
    assert matching_fund(rows[4], funds) is None


def test_filtering_funds_does_not_make_an_ambiguous_code_unique(fund):
    from portfolio_app.funds.etf import selected_breakdowns

    first = replace(fund, isin='ISIN-A', wkn='TEST99', tickers=('SHARED', 'A'))
    second = replace(fund, isin='ISIN-B', wkn='TEST99', tickers=('SHARED', 'B'))
    funds = [first, second]
    rows = [{'wkn': 'TEST99'}, {'ticker': 'SHARED'}, {'ticker': 'A'}, {'isin': 'ISIN-A'}]
    assert group_fund_positions(funds, rows) == [rows[2:], []]
    selected = selected_breakdowns(funds, {'ISIN-A'})
    assert len(selected) == 1
    assert group_fund_positions(selected, rows) == [rows[2:]]
    for row in rows:
        match = matching_fund(row, selected)
        assert (match is None) == (matching_fund(row, funds) is None)
    assert first.wkn == 'TEST99' and first.tickers == ('SHARED', 'A')


def test_unselected_funds_read_label_positions_once_and_skip_selected_values(fund, positions, monkeypatch):
    from portfolio_app.interface.views.funds import etf_ui

    second = replace(fund, fund_id='another', isin='SYNTHETIC', tickers=(), name='Example fund')
    selected = positions.iloc[:1]
    reads = []
    labels = []
    original = pd.DataFrame.to_dict

    def records(frame, *args, **kwargs):
        reads.append(id(frame))
        return original(frame, *args, **kwargs)

    def closed(label, choices, key, *, required):
        assert not required
        labels.extend(choices.values())

    monkeypatch.setattr(pd.DataFrame, 'to_dict', records)
    monkeypatch.setattr(etf_ui, 'choose', closed)
    etf_ui.render_fund_details([fund, second], selected, holdings=positions)
    assert labels == ['ETF breakdown: Smh', 'ETF breakdown: Example fund']
    assert reads == [id(positions)]


def test_partial_weights_and_source_values_are_conserved(fund, positions):
    exposures = expand_etfs(normalize_exposures(positions), [fund], positions)
    assert exposures["value"].sum() == pytest.approx(12500)
    source = exposures.loc[exposures["source_instrument"] == "semis"]
    assert source["value"].sum() == pytest.approx(10000)
    assert source["value"].tolist() == pytest.approx([800, 700, 8500])
    assert source["source_position_id"].eq("p2").all()
    assert source["account"].eq("B").all()
    assert source["direct_or_indirect"].eq("indirect").all()
    assert source.loc[source["ticker"] == "NVDA", "asset_id"].iloc[0] == "my-nvidia"
    assert exposures.loc[exposures["asset_id"] == "us-smh", "value"].iloc[0] == 500
    table = effective_exposure_table(exposures)
    nvidia = table.loc[table["Ticker"] == "NVDA"].iloc[0]
    assert nvidia["Direct"] == 2000
    assert nvidia["ETF-derived"] == 800
    assert nvidia["Total"] == 2800
    assert nvidia["Allocation %"] == pytest.approx(22.4)


def test_smh_group_candidates_respect_listing_identity_and_snapshot(fund, positions):
    from portfolio_app.funds.etf import smh_group_candidates

    positions = positions.copy()
    positions.loc[positions.id == "my-nvidia", "ticker"] = "NVD.DE"
    assert smh_group_candidates(positions, [fund]) == ({"semis"}, {"my-nvidia"}, {"my-nvidia"})
    assert smh_group_candidates(positions, []) == (set(), set(), set())
    positions.loc[positions.id == "my-nvidia", ["ticker", "isin"]] = ["NVDA", "US0000000000"]
    assert smh_group_candidates(positions, [fund])[1] == set()
    positions.loc[positions.id == "my-nvidia", "isin"] = ""
    assert smh_group_candidates(positions, [fund])[1] == {"my-nvidia"}
    empty_weights = fund.constituents.copy()
    empty_weights["weight"] = 0.
    assert smh_group_candidates(positions, [replace(fund, constituents=empty_weights)])[1] == set()


@pytest.mark.parametrize("lookthrough", [False, True])
def test_grouping_conserves_values_metadata_and_collapses_residual(fund, positions, lookthrough):
    group = InstrumentGroup("view-group:example", "Synthetic group", frozenset({"semis", "my-nvidia"}), frozenset({"semis"}))
    original = normalize_exposures(positions)
    if lookthrough:
        original = expand_etfs(original, [fund], positions)
    before = original.copy(deep=True)
    result = group_exposures(original, group)
    pd.testing.assert_frame_equal(original, before)
    assert result["value"].sum() == 12500
    assert result.loc[result.asset_id == group.asset_id, "value"].sum() == 12000
    assert result.groupby("account")["value"].sum().to_dict() == {"A": 2000, "B": 10500}
    assert result.source_position_id.tolist() == original.source_position_id.tolist()
    assert result.loc[result.asset_id == group.asset_id, "ticker"].eq("").all()
    nodes = aggregate_dimension(result, "holding", show_tickers=True)
    assert nodes.loc[nodes["label"] == group.name, "value"].tolist() == [12000]
    # Source instruments determine grouping, not the underlying company alone.
    other = original.loc[original.asset_id == "my-nvidia"].iloc[[0]].copy()
    other["source_instrument"] = "another-fund"
    other["direct_or_indirect"] = "indirect"
    extended = group_exposures(pd.concat([original, other], ignore_index=True), group)
    assert extended.loc[extended.source_instrument == "another-fund", "asset_id"].tolist() == ["my-nvidia"]


def test_group_classifications_and_filtered_members_preserve_original_data(fund, positions):
    group = InstrumentGroup("view-group:example", "Synthetic group", frozenset({"semis", "my-nvidia"}), frozenset({"semis"}))
    classes = {"semis": {"labels": (("Synthetic category", "Funds"),)}, "my-nvidia": {"labels": (("Synthetic category", "Chips"),)}}
    result = group_classifications(classes, group)
    assert result[group.asset_id] == classes["semis"]
    assert group.asset_id not in classes
    exposures = group_exposures(expand_etfs(normalize_exposures(positions), [fund], positions), group)
    nodes = aggregate(exposures, result, taxonomy="labels")
    assert nodes.loc[nodes.label == "Funds", "value"].tolist() == [12000]
    detail = group_members_table(positions.loc[positions.id == "my-nvidia"], group)
    assert detail["Value"].tolist() == [2000]
    assert detail["Within group (%)"].tolist() == [100]
    # Unvalued positions remain visible and do not turn into zero-valued holdings.
    positions.loc[positions.id == "my-nvidia", "current_value_reporting"] = float("nan")
    detail = group_members_table(positions, group)
    assert detail.iloc[-1]["Investment"] == "Nvidia"
    assert pd.isna(detail.iloc[-1]["Value"])
    with pytest.raises(DataError, match="conflicts"):
        group_exposures(exposures, group)


def test_grouping_multiple_accounts_and_empty_selections(fund, positions):
    group = InstrumentGroup("view-group:example", "Synthetic group", frozenset({"semis", "my-nvidia"}), frozenset({"semis"}))
    extra = positions.iloc[[0]].copy()
    extra["position_id"], extra["account"], extra["current_value_reporting"] = "p4", "C", 500.
    positions = pd.concat([positions, extra], ignore_index=True)
    exposures = expand_etfs(normalize_exposures(positions), [fund], positions)
    result = group_exposures(exposures, group)
    assert result.loc[result.asset_id == group.asset_id, "value"].sum() == 12500
    detail = group_members_table(positions, group)
    assert detail["Value"].tolist() == [10000, 2500]
    assert detail["Within group (%)"].sum() == 100
    assert group_exposures(exposures.iloc[:0], group).empty
    assert group_members_table(positions.iloc[:0], group).empty


def test_target_expansion_conserves_etf_residual_and_direct_targets(fund, positions):
    from portfolio_app.portfolio.targets import target_exposures

    positions["target_allocation"] = [.2, .5, float("nan")]
    targets = target_exposures(positions, [fund], lookthrough=True)
    assert targets.known["value"].sum() == pytest.approx(.7)
    assert targets.known.loc[targets.known.asset_id == "my-nvidia", "value"].sum() == pytest.approx(.24)
    assert targets.known.loc[targets.known.source_type == "etf_other", "value"].sum() == pytest.approx(.425)
    assert targets.missing["value"].sum() == 1
    # Filtering out a direct holding must not change the constituent's identity.
    filtered = target_exposures(positions.loc[positions.id == "semis"], [fund], lookthrough=True, holdings=positions)
    assert "my-nvidia" in set(filtered.known.asset_id)
    group = InstrumentGroup("view-group:example", "Synthetic group", frozenset({"semis", "my-nvidia"}), frozenset({"semis"}))
    grouped = target_exposures(positions, [fund], lookthrough=True, group=group)
    assert grouped.known.loc[grouped.known.asset_id == group.asset_id, "value"].sum() == pytest.approx(.7)
    positions.loc[positions.id == "semis", "target_allocation"] = float("nan")
    missing = target_exposures(positions, [fund], lookthrough=True, group=group)
    assert missing.missing.loc[missing.missing.asset_id == group.asset_id, "value"].sum() == pytest.approx(1)


def test_full_weights_need_no_residual(fund):
    frame = fund.constituents.copy()
    frame["weight"] = [0.6, 0.4]
    assert len(fund_breakdown(replace(fund, constituents=frame))) == 2


def test_generic_classification_and_missing_constituents(fund, positions):
    exposures = expand_etfs(normalize_exposures(positions), [fund], positions)
    classification = {"my-nvidia": {"ai": (("AI", "Compute", "GPUs"),)}}
    nodes = aggregate(exposures, classification, taxonomy="ai")
    assert nodes.iloc[0]["value"] == 12500
    assert nodes.loc[nodes["label"] == "GPUs", "value"].iloc[0] == 2800
    assert nodes.loc[nodes["label"] == "Unclassified", "value"].iloc[0] == 9700
    holdings = aggregate_dimension(exposures, "holding", show_tickers=True)
    assert len(holdings.loc[holdings["label"] == "Nvidia (NVDA)"]) == 1


def test_fund_table_uses_same_resolved_classifications_as_exposure_pipeline(fund, positions):
    from portfolio_app.interface.views.funds.etf_ui import classified_fund_table

    classifications = {"my-nvidia": {"sector": (("Synthetic sector", "Synthetic branch"),)}}
    positions = positions.copy()
    # Exchange-qualified direct listing is linked through ISIN, even when the
    # provider's ticker and constituent ID differ from the direct position.
    positions.loc[positions.id == "my-nvidia", "ticker"] = "NVD.DE"
    table = classified_fund_table(fund, positions, classifications)
    assert table.weight.is_monotonic_decreasing
    assert table.loc[table.ticker == "NVDA", "classification:sector"].iloc[0] == "Synthetic sector > Synthetic branch"
    assert table.loc[table.constituent_id.str.startswith("etf-other:"), "classification:sector"].iloc[0] == "Unclassified"
    assert table.weight.sum() == pytest.approx(1)


def test_selected_label_comparison_combines_direct_and_fund_exposures(fund, positions):
    from portfolio_app.exposure.label_comparison import Label, compare_labels

    classifications = {
        "my-nvidia": {"labels": (("Synthetic group", "Branch A"),)},
        "tsmc": {"labels": (("Synthetic group", "Branch B"),)},
        "semis": {"labels": (("Synthetic group", "Fund"),)},
    }
    label = Label("labels", ("Synthetic group",))
    direct = compare_labels(normalize_exposures(positions), classifications, [label], overlap="split")
    expanded = expand_etfs(normalize_exposures(positions), [fund], positions)
    indirect = compare_labels(expanded, classifications, [label], overlap="split")
    assert direct.matched_value == 12000
    assert indirect.matched_value == 3500  # Direct 2000 plus named constituents 800+700.
    assert indirect.table.iloc[0]["Assets"] == 2
    assert indirect.unmatched_value == 9000  # Residual + unrelated instrument, no guessed labels.
    assert indirect.table.iloc[0]["Selected labels %"] == 100
    assert indirect.table.iloc[0]["Portfolio %"] == 28


@pytest.mark.parametrize("weights", [[0.7, 0.4], [-0.1, 0.2], [float("nan"), 0.2], [float("inf"), 0.2]])
def test_invalid_weights_are_rejected(fund, weights):
    frame = fund.constituents.copy()
    frame["weight"] = weights
    with pytest.raises(DataError):
        validate_constituents(frame)


def test_duplicate_constituents_are_rejected(fund):
    frame = fund.constituents.copy()
    frame["constituent_id"] = "duplicate"
    with pytest.raises(DataError):
        validate_constituents(frame)


def test_only_ucits_listings_match(fund):
    assert matching_fund({"ticker": "SMH"}, [fund]) is None
    assert matching_fund({"ticker": "smh.l"}, [fund]) is fund
    assert matching_fund({"isin": "IE00BMC38736", "ticker": "SMH.MI"}, [fund]) is fund
    assert matching_fund({"isin": "US92189F6768", "ticker": "SMH.L"}, [fund]) is None


def test_multiple_etf_positions_merge_exposure(fund, positions):
    extra = positions.iloc[[1]].copy()
    extra["position_id"] = "p4"
    extra["current_value_reporting"] = 5000.
    extra["account"] = "C"
    positions = pd.concat([positions, extra], ignore_index=True)
    exposures = expand_etfs(normalize_exposures(positions), [fund], positions)
    table = effective_exposure_table(exposures)
    assert table.loc[table["Ticker"] == "NVDA", "Total"].iloc[0] == 3200
    assert table["Total"].sum() == 17500


def test_zero_unvalued_and_unsupported_positions(fund, positions):
    positions["current_value_reporting"] = 0.
    result = expand_etfs(normalize_exposures(positions), [fund], positions)
    assert effective_exposure_table(result)["Allocation %"].isna().all()
    positions["current_value_reporting"] = float("nan")
    result = expand_etfs(normalize_exposures(positions), [fund], positions)
    assert result.empty
    assert effective_exposure_table(result).empty


def test_synthetic_provider_snapshot(sample_data_dir):
    funds = load_funds(sample_data_dir / "etfs")
    assert len(funds) == 1
    fund = funds[0]
    assert fund.isin == "IE00BMC38736"
    assert fund.as_of <= date.today()
    assert len(fund.constituents) == 2
    assert fund.constituents["weight"].sum() <= 1 + 1e-12
    assert fund_breakdown(fund)["weight"].sum() == pytest.approx(1)


@pytest.fixture
def provider_xlsx(tmp_path):
    # Synthetic provider-shaped XLSX: no dependency on live downloads or Excel libraries.
    rows = [
        ["All Holdings  09/04/2026"], [],
        ["Number", "Holding Name", "Ticker", "ISIN", "Shares", "Market Value", "% of Net Assets"],
        ["1", "Nvidia", "NVDA US", "US67066G1040", "10", "$ 100", "8.20%"],
        ["2", "Taiwan Semiconductor", "TSM US", "US8740391003", "10", "$ 100", "7.10%"],
        ["3", "Other/Cash", " -- ", " -- ", " -- ", "$ 100", "84.70%"],
    ]
    namespace = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    strings = ET.Element("sst", xmlns=namespace)
    sheet = ET.Element("worksheet", xmlns=namespace)
    data = ET.SubElement(sheet, "sheetData")
    index = 0
    for row_index, values in enumerate(rows, start=1):
        row = ET.SubElement(data, "row", r=str(row_index))
        for column, value in enumerate(values):
            ET.SubElement(ET.SubElement(strings, "si"), "t").text = value
            cell = ET.SubElement(row, "c", r=f"{chr(65 + column)}{row_index}", t="s")
            ET.SubElement(cell, "v").text = str(index)
            index += 1
    path = tmp_path / "provider.xlsx"
    with ZipFile(path, "w") as archive:
        archive.writestr("xl/sharedStrings.xml", ET.tostring(strings))
        archive.writestr("xl/worksheets/sheet1.xml", ET.tostring(sheet))
    return path


def test_vaneck_export_parser(provider_xlsx):
    as_of, constituents = parse_holdings(provider_xlsx)
    assert as_of == "2026-09-04"
    assert constituents["ticker"].tolist() == ["NVDA", "TSM"]
    assert constituents["constituent_id"].tolist() == ["nvda", "tsmc"]
    assert constituents["weight"].tolist() == [0.082, 0.071]


@pytest.fixture
def configured_fund(tmp_path, sample_data_dir):
    import yaml

    directory = tmp_path / "etfs"
    shutil.copytree(sample_data_dir / "etfs", directory)
    manifest = directory / "smh_ucits.yaml"
    raw = yaml.safe_load(manifest.read_text())
    raw["as_of"] = "2026-09-01"
    manifest.write_text(yaml.safe_dump(raw))
    return load_funds(directory)[0]


def test_snapshot_recency(fund):
    assert snapshot_age_days(fund, date(2026, 9, 5)) == 1
    assert snapshot_age_days(fund, date(2026, 9, 12)) == 8
    assert snapshot_age_days(fund, date(2026, 9, 3)) == -1


def test_snapshot_update_preserves_ids_and_reloads(configured_fund, provider_xlsx):
    frame = configured_fund.constituents.copy()
    frame.loc[frame["ticker"] == "NVDA", "constituent_id"] = "custom-nvidia"
    fund = replace(configured_fund, constituents=frame)
    refreshed = refresh_snapshot(fund, fetch=provider_xlsx.read_bytes, today=date(2026, 9, 5))
    assert refreshed.as_of == date(2026, 9, 4)
    assert refreshed.constituents["constituent_id"].tolist() == ["custom-nvidia", "tsmc"]
    reloaded = load_funds(fund.manifest_path.parent)[0]
    assert reloaded.as_of == refreshed.as_of
    pd.testing.assert_frame_equal(refreshed.constituents, reloaded.constituents)


@pytest.mark.parametrize("failure", ["network", "invalid_file", "older", "future", "disk"])
def test_failed_update_preserves_previous_snapshot(configured_fund, provider_xlsx, monkeypatch, failure):
    from zipfile import BadZipFile

    fund = configured_fund
    old_manifest = fund.manifest_path.read_bytes()
    old_files = {path: path.read_bytes() for path in fund.manifest_path.parent.glob("*.csv")}

    def fetch():
        if failure == "network":
            raise ConnectionError("offline")
        return b"not an XLSX" if failure == "invalid_file" else provider_xlsx.read_bytes()

    if failure == "older":
        fund = replace(fund, as_of=date(2026, 9, 6))
    if failure == "disk":
        original_replace = Path.replace

        def fail_manifest_replace(source, destination):
            if destination == fund.manifest_path:
                raise OSError("read-only manifest")
            return original_replace(source, destination)

        monkeypatch.setattr(Path, "replace", fail_manifest_replace)
    today = date(2026, 9, 3) if failure == "future" else date(2026, 9, 7)
    with pytest.raises((DataError, OSError, BadZipFile)):
        refresh_snapshot(fund, fetch=fetch, today=today)
    assert fund.manifest_path.read_bytes() == old_manifest
    assert all(path.read_bytes() == content for path, content in old_files.items())
    assert load_funds(fund.manifest_path.parent)[0].as_of == date(2026, 9, 1)


def test_ambiguous_company_identity_is_rejected(fund, positions):
    extra = positions.iloc[[0]].copy()
    extra["id"] = "another-nvidia-id"
    positions = pd.concat([positions, extra], ignore_index=True)
    with pytest.raises(DataError, match="Several asset IDs"):
        expand_etfs(normalize_exposures(positions), [fund], positions)


def test_vaneck_rejects_newer_manifest_published_during_download(configured_fund, provider_xlsx):
    import yaml
    fund = configured_fund
    newer = yaml.safe_load(fund.manifest_path.read_text())
    newer['as_of'] = '2026-09-05'
    newer['notes'] = 'Invented concurrent review'
    def fetch():
        fund.manifest_path.write_text(yaml.safe_dump(newer))
        return provider_xlsx.read_bytes()  # September 4 must not replace September 5.
    with pytest.raises(DataError, match='changed during'):
        refresh_snapshot(fund, fetch=fetch, today=date(2026, 9, 6))
    assert yaml.safe_load(fund.manifest_path.read_text()) == newer
    assert not list(fund.manifest_path.parent.glob('*.tmp'))


def test_vaneck_refresh_preserves_reviewed_metadata(configured_fund, provider_xlsx):
    fund = replace(configured_fund, notes='Invented reviewed note', proxy_source='Invented proxy',
                   basket=configured_fund.constituents.copy(), summaries={'invented': 1})
    updated = refresh_snapshot(fund, fetch=provider_xlsx.read_bytes, today=date(2026, 9, 5))
    reloaded = load_funds(fund.manifest_path.parent)[0]
    assert reloaded.notes == updated.notes == fund.notes
    assert reloaded.proxy_source == fund.proxy_source and reloaded.summaries == fund.summaries
    pd.testing.assert_frame_equal(reloaded.basket, fund.basket)


def test_vaneck_legacy_manifest_gains_a_verified_delivery_on_refresh(configured_fund, provider_xlsx, monkeypatch, now):
    from portfolio_app.funds import issuer_data
    from portfolio_app.funds.providers import vaneck
    from portfolio_app.market.acquisition import Gateway
    from portfolio_app.market.feeds import Feeds

    def workbook(url, **options):
        assert url == vaneck.SOURCE and not options['redirects']
        return provider_xlsx.read_bytes()

    assert not configured_fund.retrieved_at
    monkeypatch.setattr(issuer_data, 'get_bytes', workbook)
    monkeypatch.setattr(issuer_data, 'public_feeds', lambda: Feeds(Gateway(now=lambda: now)))
    updated = refresh_snapshot(configured_fund, today=now.date())
    reloaded = load_funds(updated.manifest_path.parent)[0]
    assert updated.retrieved_at == reloaded.retrieved_at == now.isoformat()
    assert reloaded.provider == 'VanEck'


def test_repeated_fund_positions_share_only_snapshot_facts(fund, positions, monkeypatch):
    from portfolio_app.funds import etf
    second_account = positions.loc[[1]].assign(position_id='p4', account='C', current_value_reporting=-500.)
    positions = pd.concat([positions, second_account], ignore_index=True)
    exposures = normalize_exposures(positions)
    checked = []
    def checked_breakdown(snapshot):
        checked.append(snapshot.fund_id)
        return fund_breakdown(snapshot)
    monkeypatch.setattr(etf, 'fund_breakdown', checked_breakdown)

    rows = expand_etfs(exposures, [fund], positions)
    assert checked == [fund.fund_id]
    assert rows.source_position_id.tolist() == ['p1', 'p2', 'p2', 'p2', 'p3', 'p4', 'p4', 'p4']
    second = rows.loc[rows.source_position_id.eq('p4')]
    assert second.account.eq('C').all()
    assert second.value.tolist() == pytest.approx([-40., -35., -425.])
    assert second.asset_id.tolist() == rows.loc[rows.source_position_id.eq('p2'), 'asset_id'].tolist()
    assert second.source_type.tolist() == ['etf_constituent', 'etf_constituent', 'etf_other']

    fund.constituents.loc[0, 'weight'] = 2.
    with pytest.raises(DataError, match='finite fractions'):
        expand_etfs(exposures, [fund], positions)


def test_expansion_preserves_source_metadata_and_clears_fund_only_fields(fund, positions):
    key = object()
    exposures = normalize_exposures(positions)
    exposures['desk'] = pd.array([1, 2, None], dtype='Int64')
    exposures['shares'] = [20, 100, 5]
    exposures['wkn'] = ['direct-wkn', 'fund-wkn', 'other-wkn']
    exposures[key] = [0., -10., float('nan')]

    rows = expand_etfs(exposures, [fund], positions, additional_measures=(key,))
    assert rows.columns.tolist() == [*exposures.columns, 'instrument_type', 'exposure_kind']
    assert rows.desk.iloc[:4].tolist() == [1, 2, 2, 2]
    assert pd.isna(rows.desk.iloc[-1])
    assert rows.wkn.tolist() == ['direct-wkn', '', '', '', 'other-wkn']
    assert rows.shares.dropna().tolist() == [20, 5]
    assert rows[key].iloc[:4].tolist() == pytest.approx([0., -.8, -.7, -8.5])
    assert pd.isna(rows[key].iloc[-1])
    assert rows.exposure_kind.isna().tolist() == [True, False, False, False, True]


def test_revision_scoped_fund_components_are_shared_across_amounts(fund, positions, monkeypatch):
    from portfolio_app.exposure.exposure_analysis import project_measures
    from portfolio_app.exposure.exposures import project_contributions
    from portfolio_app.funds import etf

    amounts = pd.Series([0., -10., float("nan")], index=positions.index)
    changed = pd.Series([12., 30., 4.], index=positions.index)
    source = project_contributions(positions, amounts)
    expected = expand_etfs(project_contributions(positions, changed), [fund], positions)
    calls = []
    original = etf._component_columns
    def observed(snapshot, resolve):
        calls.append(snapshot.isin)
        return original(snapshot, resolve)
    monkeypatch.setattr(etf, "_component_columns", observed)

    components = {}
    expand_etfs(source, [fund], positions, resolved_components=components)
    # The session can hand each rerun a fresh copy of the same snapshot.
    copied = replace(fund, constituents=fund.constituents.copy())
    (actual,) = project_measures(positions, [changed], [copied], positions,
                                 lookthrough=True, resolved_components=components)
    pd.testing.assert_frame_equal(actual, expected, check_exact=True)
    assert calls == [fund.isin]


def test_related_measures_share_expansion_and_keep_separate_coverage(fund, positions, monkeypatch):
    from portfolio_app.exposure.exposure_analysis import project_measures
    from portfolio_app.exposure.exposures import project_contributions
    from portfolio_app.funds import etf
    positions = positions.set_axis([8, 2, 5])
    positions['source_ordinal'] = ['Invented metadata A', 'Invented metadata B', 'Invented metadata C']
    measures = [pd.Series(amounts, index=positions.index)
                for amounts in [(1., -100., float('nan')), (0., 0., float('nan')), (6., float('nan'), 4.)]]
    expected = [expand_etfs(project_contributions(positions, value), [fund], positions) for value in measures]
    checked = []
    def breakdown(snapshot):
        checked.append(snapshot.fund_id)
        return fund_breakdown(snapshot)
    monkeypatch.setattr(etf, 'fund_breakdown', breakdown)
    actual = project_measures(positions, measures, [fund], positions, lookthrough=True)
    assert checked == [fund.fund_id]
    for result, reference in zip(actual, expected):
        pd.testing.assert_frame_equal(result, reference)

    checked.clear()
    project_measures(positions, [measures[2]], [fund], positions, lookthrough=True)
    assert checked == []


def test_fund_catalog_reuses_only_unchanged_validated_files(tmp_path, monkeypatch):
    from portfolio_app.funds.etf import FundCatalog
    header = 'constituent_id,name,ticker,isin,weight\n'
    for i in (1, 2):
        (tmp_path / f'f{i}.yaml').write_text(
            f'fund_id: f{i}\nname: Invented {i}\nisin: ZZ000000000{i}\ntickers: []\n'
            f'as_of: 2025-01-01\nsource: synthetic\nholdings_file: h{i}.csv\n')
        (tmp_path / f'h{i}.csv').write_text(header + f'c{i},Invented,,,.5\n')
    read = pd.read_csv
    reads = []
    def track(path, **kwargs):
        reads.append(path.name)
        return read(path, **kwargs)
    monkeypatch.setattr(pd, 'read_csv', track)
    catalog = FundCatalog()
    funds = catalog.load(tmp_path)
    funds[0].constituents.loc[0, 'weight'] = .9
    assert catalog.load(tmp_path)[0].constituents.weight.item() == .5
    assert reads == ['h1.csv', 'h2.csv']

    (tmp_path / 'h2.csv').write_text(header + 'c2,Invented,,,.625\n')
    assert catalog.load(tmp_path)[1].constituents.weight.item() == .625
    assert reads == ['h1.csv', 'h2.csv', 'h2.csv']
    (tmp_path / 'h2.csv').write_text(header + 'c2,Invented,,,2\n')
    with pytest.raises(DataError, match='finite fractions'):
        catalog.load(tmp_path)
    # A cached substitute basket can never bypass the holdings sign restriction.
    (tmp_path / 'h2.csv').write_text(header + 'c2,Invented,,,.5\n')
    (tmp_path / 'basket.csv').write_text(header + 'long,Long,,,.6\nshort,Short,,,-.2\n')
    manifest = tmp_path / 'f1.yaml'
    original = manifest.read_text()
    manifest.write_text(original + 'basket_file: basket.csv\n')
    assert catalog.load(tmp_path)[0].basket.weight.tolist() == [.6, -.2]
    manifest.write_text(original.replace('h1.csv', 'basket.csv'))
    with pytest.raises(DataError, match='finite fractions'):
        catalog.load(tmp_path)


def test_constituent_records_preserve_normalized_and_provider_specific_values():
    from decimal import Decimal
    from portfolio_app.funds.etf import constituent_records
    frame = pd.DataFrame({'name': ['Invented', None], 'weight': [.75, float('nan')]})
    for snapshot in (frame, frame.assign(quantity=pd.array([1, pd.NA], dtype='Int64'),
                                         published=pd.to_datetime(['2025-01-01', None], utc=True),
                                         metadata=[{'weight': Decimal('0.75')}, None])):
        rows = list(constituent_records(snapshot))
        expected = snapshot.to_dict('records')
        assert list(rows[0]) == list(expected[0])
        pd.testing.assert_frame_equal(pd.DataFrame(rows), pd.DataFrame(expected))
        if 'quantity' in snapshot:
            assert rows[1]['quantity'] is None

def test_vaneck_does_not_override_an_explicit_manual_source(configured_fund):
    fund = replace(configured_fund, provider='manual')
    with pytest.raises(DataError, match='manual'):
        refresh_snapshot(fund, fetch=lambda: pytest.fail('A manual fund must not request issuer prices'))


def test_vaneck_preserves_concurrent_csv_edit(configured_fund, provider_xlsx):
    import yaml
    fund = configured_fund
    prior = fund.manifest_path.read_bytes()
    path = fund.manifest_path.parent / yaml.safe_load(prior)['holdings_file']
    changed = path.read_bytes() + b'\n'

    def fetch():
        path.write_bytes(changed)
        return provider_xlsx.read_bytes()

    with pytest.raises(DataError, match='changed'):
        refresh_snapshot(fund, fetch=fetch, today=date(2026, 9, 5))
    assert fund.manifest_path.read_bytes() == prior and path.read_bytes() == changed
