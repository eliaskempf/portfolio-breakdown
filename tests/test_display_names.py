import pandas as pd
import pytest

from portfolio_app.exposure.aggregation import aggregate_dimension
from portfolio_app.interface.shared.charts import hierarchy_table
from portfolio_app.interface.shared.display_names import display_name, compact_fund_name, instrument_name, named_holdings
from portfolio_app.market.instruments import Instrument, result_groups


@pytest.mark.parametrize("raw,expected", [
    ("  NVIDIA   CORPORATION ", "Nvidia"),
    ("ARISTA NETWORKS INC", "Arista Networks"),
    ("SYNTHETIC ROBOTICS CO LTD", "Synthetic Robotics"),
    ("SYNTHETIC SYSTEMS, INC. - CLASS A", "Synthetic Systems - Class A"),
    ("SYNTHETIC SYSTEMS LTD ADR", "Synthetic Systems ADR"),
    ("VANECK SEMICONDUCTOR UCITS ETF USD ACC", "VanEck Semiconductor UCITS ETF USD Acc"),
    ("ASML", "ASML"), ("TSMC ADR", "TSMC ADR"), ("AT&T INC.", "AT&T"),
    ("iShares Core MSCI World UCITS ETF", "iShares Core MSCI World UCITS ETF"),
    ("My custom investment", "My custom investment"),
    ("SYNTHETIC COMPANY RESEARCH", "Synthetic Company Research"),
    ("SYNTHETIC UCITS ETF EUR HEDGED DIST", "Synthetic UCITS ETF EUR Hedged Dist"),
    ("", ""),
    ("Taiwan Semiconductor Manufacturing Company Limited", "TSMC"),
    ("Taiwan Semiconductor Manufacturing Co L", "TSMC"),
    ("Taiwan Semiconductor Manufacturing Company ADR", "TSMC ADR"),
    ("Taiwan Synthetic Manufacturing", "Taiwan Synthetic Manufacturing"),
    ("Amazon.com, Inc.", "Amazon"),
    ("Amazon.com Inc Class A", "Amazon Class A"),
    ("Advanced Micro Devices Inc", "AMD"),
    ("Asml Holding Nv", "ASML"),
    ("Kla Corp", "KLA"),
    ("ON Semiconductor Corp", "onsemi"),
    ("STMicroelectronics NV", "STMicroelectronics"),
])
def test_readable_names_preserve_instrument_qualifiers(raw, expected):
    assert display_name(raw) == expected
    assert display_name(expected) == expected


@pytest.mark.parametrize('raw,expected', [
    ('Invented Global UCITS ETF 1C', 'Invented Global'),
    ('Invented Global UCITS ETF USD (Acc)', 'Invented Global'),
    ('Invented Global UCITS ETF (USD Acc)', 'Invented Global'),
    ('Invented Global UCITS ETF-C', 'Invented Global'),
    ('Invented Global UCITS ETF USD Distributing', 'Invented Global'),
    ('Amundi Index Solutions - Amundi Invented Momentum UCITS ETF-C', 'Amundi Invented Momentum'),
    ('INVENTED GLOBAL UCITS ETF EUR HEDGED ACC', 'Invented Global EUR Hedged'),
    ('Invented Global 2x Leveraged UCITS ETF USD Acc', 'Invented Global 2x Leveraged'),
    ('Invented Short Global UCITS ETF', 'Invented Short Global'),
    ('Invented MSCI Europe Momentum Factor UCITS ETF', 'Invented MSCI Europe Momentum'),
    ('Invented MSCI Europe Multi Factor UCITS ETF', 'Invented MSCI Europe Multi Factor'),
    ('Invented Global (UCITS ETF)', 'Invented Global'),
    ('Invented Index Solutions - Other Fund UCITS ETF', 'Invented Index Solutions - Other Fund'),
    ('Synthetic Class A', 'Synthetic Class A'),
    ('My custom USD', 'My custom USD'),
    ('', ''),
])
def test_compact_fund_labels_remove_boilerplate_only(raw, expected):
    assert compact_fund_name(raw) == expected
    assert compact_fund_name(expected) == expected


def test_compact_labels_preserve_source_identity_and_explicit_override():
    holdings = pd.DataFrame([
        dict(id='fund-a', name='Invented Global UCITS ETF 1C', short_name='', ticker='SYNTH-A'),
        dict(id='fund-b', name='Invented Global UCITS ETF 1D', short_name='', ticker='SYNTH-B'),
    ])
    original = holdings.copy(deep=True)
    labels = named_holdings(holdings)
    assert labels.name.tolist() == ['Invented Global', 'Invented Global']
    assert labels.id.tolist() == ['fund-a', 'fund-b']
    assert labels.ticker.tolist() == ['SYNTH-A', 'SYNTH-B']
    pd.testing.assert_frame_equal(holdings, original)
    assert instrument_name(dict(name='Invented Global UCITS ETF 1C', short_name='My Fund (Acc)')) == 'My Fund (Acc)'


def test_position_names_distinguish_classes_and_same_name_listings_without_editing_sources():
    from portfolio_app.interface.shared.display_names import position_names

    rows = pd.DataFrame([
        ('a', 'Invented Global UCITS ETF 1C', '', 'A', 'One'),
        ('b', 'Invented Global UCITS ETF 1D', '', 'B', 'One'),
        ('c', 'Invented Sector UCITS ETF', 'My sector', 'C', 'One'),
        ('d', 'Invented Sector UCITS ETF', 'My sector', 'C', 'Two'),
        ('e', 'Example PLC', '', 'E', 'One'),
        ('f', 'Example PLC', '', 'F', 'One'),
    ], columns=['position_id', 'name', 'short_name', 'ticker', 'account'])
    original = rows.copy()
    names = position_names(rows)
    assert names == {'a': rows.name[0], 'b': rows.name[1], 'c': 'My sector · One', 'd': 'My sector · Two',
                     'e': 'Example · E', 'f': 'Example · F'}
    assert position_names(rows, account='separate')['c'] == 'My sector'
    assert position_names(rows, account='always')['c'] == 'My sector · One'
    pd.testing.assert_frame_equal(rows, original)


def test_display_names_do_not_merge_distinct_instrument_identities():
    instruments = [Instrument("SYN-A", "SYNTHETIC INC"), Instrument("SYN-B", "SYNTHETIC CORP")]
    groups = result_groups(instruments)
    assert len(groups) == 2
    assert [group["name"] for group in groups] == ["Synthetic", "Synthetic"]
    assert instruments[0].name == "SYNTHETIC INC"
    exposures = pd.DataFrame([
        {"asset_id": item.ticker, "ticker": item.ticker, "asset_name": display_name(item.name), "value": 10.}
        for item in instruments
    ])
    nodes = aggregate_dimension(exposures, "holding")
    assert len(nodes) == 3
    assert len(set(nodes.node_id)) == 3
    assert nodes.iloc[0].value == 20
    assert nodes.loc[nodes.depth == 1, "label"].tolist() == ["Synthetic", "Synthetic"]
    detailed = aggregate_dimension(exposures, "holding", show_tickers=True)
    assert detailed.node_id.tolist() == nodes.node_id.tolist()
    assert detailed.loc[detailed.depth == 1, "label"].tolist() == ["Synthetic (SYN-A)", "Synthetic (SYN-B)"]


def test_allocation_total_never_participates_in_table_sorting():
    exposures = pd.DataFrame([
        {"asset_id": "a", "asset_name": "Synthetic Alpha", "ticker": "SYN-A", "value": 10.},
        {"asset_id": "b", "asset_name": "Synthetic Beta", "ticker": "SYN-B", "value": 20.},
    ])
    nodes = aggregate_dimension(exposures, "holding")
    table = hierarchy_table(nodes)
    assert len(table) == 2
    assert "Path" not in table and "Classification path" not in table
    assert table["Value"].sum() == nodes.iloc[0].value
    for column in table:
        for ascending in (True, False):
            assert "holding" not in table.sort_values(column, ascending=ascending)["Category"].tolist()
    assert "Classification path" in hierarchy_table(nodes, show_paths=True)
