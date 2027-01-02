import pandas as pd
import pytest

from portfolio_app.portfolio.allocation import Allocation, Bucket
from portfolio_app.performance.performance import position_performance
from portfolio_app.portfolio.strategic import strategic_performance
from portfolio_app.portfolio.holdings import parse_holdings, metadata_dimensions
from portfolio_app.portfolio.positions import read_snapshot, save_position
from portfolio_app.interface.shared.display_names import instrument_name


def test_category_performance_uses_total_cost_and_disjoint_source_rows():
    config = Allocation((Bucket('core', 'Core'), Bucket('active', 'Active')))
    rows = pd.DataFrame([
        dict(position_id='a', name='Invented A', shares=1., bucket_id='core', acquisition_price=100., acquisition_currency='EUR', quote_currency='EUR', current_price=150., current_value_reporting=150.),
        dict(position_id='b', name='Invented B', shares=1., bucket_id='core', acquisition_price=300., acquisition_currency='EUR', quote_currency='EUR', current_price=270., current_value_reporting=270.),
        dict(position_id='c', name='Invented C', shares=1., bucket_id='active', acquisition_price=float('nan'), acquisition_currency='EUR', quote_currency='EUR', current_price=50., current_value_reporting=50.),
        dict(position_id='d', name='Invented D', shares=1., bucket_id='active', acquisition_price=0., acquisition_currency='EUR', quote_currency='EUR', current_price=20., current_value_reporting=20.),
    ])
    table = strategic_performance(position_performance(rows), config).set_index('Category')
    assert table.loc['Core', 'Gain'] == 20
    assert table.loc['Core', 'Return (%)'] == 5
    assert table.loc['Active', 'Gain'] == 20
    assert pd.isna(table.loc['Active', 'Return (%)'])
    assert table.loc['Active', 'Status'] == 'Partial'
    assert table.loc['Active', 'Coverage'] == '1 of 2'
    child = strategic_performance(position_performance(rows), config, 'core')
    assert child['Gain'].sum() == table.loc['Core', 'Gain']


def test_short_name_is_instrument_metadata_and_round_trips_across_accounts(tmp_path):
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,shares,account\na,Invented Global UCITS ETF Acc,1,First\na,Invented Global UCITS ETF Acc,2,Second\n')
    snapshot = read_snapshot(path)
    save_position(path, {'short_name': 'Invented Global'}, expected_revision=snapshot.revision, position_id='position-0')
    stored = read_snapshot(path).holdings
    assert stored.short_name.tolist() == ['Invented Global', 'Invented Global']
    assert 'short_name' not in metadata_dimensions(stored)
    assert instrument_name(stored.iloc[0]) == 'Invented Global'
    assert stored.name.tolist() == ['Invented Global UCITS ETF Acc'] * 2
    assert instrument_name({'name': 'Invented Global UCITS ETF Acc'}) == 'Invented Global'


def test_existing_instrument_inherits_short_name_for_new_account(tmp_path):
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,short_name,shares,account\na,Invented Long Name,Invented,1,First\n')
    snapshot = read_snapshot(path)
    save_position(path, {'id': 'a', 'name': 'Invented Long Name', 'shares': '2', 'account': 'Second'}, expected_revision=snapshot.revision)
    assert read_snapshot(path).holdings.short_name.tolist() == ['Invented', 'Invented']


def test_duplicate_category_labels_and_reserved_names_are_unambiguous():
    from portfolio_app.portfolio.strategic import category_labels
    config = Allocation((Bucket('a', 'Portfolio'), Bucket('b', 'Portfolio'), Bucket('c', 'Unassigned')))
    labels = category_labels(config)
    assert len(set(labels.values())) == 3
    assert not {'Portfolio', 'Unassigned'} & set(labels.values())


def test_sold_positions_hidden_in_allocation_without_changing_gain(tmp_path):
    from test_ui import display_setting, launch, by_label, activate
    from list_helpers import list_frame
    (tmp_path/'holdings.csv').write_text('id,name,ticker,shares,quantity_unit,manual_price,manual_price_currency,manual_price_date,acquisition_price,acquisition_currency\n'
        'open,Invented open,UNQUOTED,2,units,10,EUR,2026-01-01,5,EUR\n'
        'closed,Invented closed,UNQUOTED,0,units,10,EUR,2026-01-01,5,EUR\n')
    app = launch(tmp_path, tab='Overview')
    assert not app.exception
    assert list_frame(app, 'Positions').name.tolist() == ['Invented open']
    before = [(m.label, m.value, m.delta) for m in app.metric]
    display_setting(app, 'Show sold positions', True)
    assert sorted(list_frame(app, 'Positions').name) == ['Invented closed', 'Invented open']
    assert [(m.label, m.value, m.delta) for m in app.metric] == before
    activate(app, 'Positions')
    assert len(list_frame(app, 'Positions')) == 2
    display_setting(app, 'Show sold positions', False)
    assert list_frame(app, 'Positions').name.tolist() == ['Invented open']
    activate(app, 'Overview')
    assert list_frame(app, 'Positions').name.tolist() == ['Invented open']


def test_allocation_members_hide_closed_positions_and_identify_accounts(tmp_path):
    from test_ui import display_setting, launch, by_label
    from list_helpers import list_data
    (tmp_path/'holdings.csv').write_text(
        'position_key,id,name,shares,bucket_id,within_bucket_target,account,quantity_unit,manual_price,manual_price_currency,manual_price_date\n'
        'open,a,Invented open,2,core,.6,Invented account,units,10,EUR,2026-01-01\n'
        'closed,a,Invented open,0,core,.4,Second account,units,10,EUR,2026-01-01\n')
    (tmp_path/'allocation.yaml').write_text('version: 2\nbuckets:\n  - id: core\n    name: Invented core\n    target: 1\n')
    app = launch(tmp_path, tab='Overview')
    assert not app.exception
    def rows():
        data = list_data(app, 'Allocation')
        return data['rows'] + [row for members in data['children'].values() for row in members]
    before = rows()
    assert [r['position_id'] for r in before if r['position_id']] == ['open']
    visible = next(r for r in before if r['position_id'])
    assert visible['Category'] == 'Invented open' and not visible['subtitle']
    assert 'Invented account' in visible['Row details']
    assert 'Account' not in {c['key'] for c in list_data(app, 'Allocation')['columns']}
    totals = [(r['Value'], r['Target (%)']) for r in before if not r['position_id']]
    display_setting(app, 'Show sold positions', True)
    expected = {'open': 'Invented open · Invented account', 'closed': 'Invented open · Second account'}
    assert {r['position_id']: r['Category'] for r in rows() if r['position_id']} == expected
    assert {r['id']: r['name_display'] for r in list_data(app, 'Positions')['rows']} == expected
    assert [(r['Value'], r['Target (%)']) for r in rows() if not r['position_id']] == totals
    by_label(app.checkbox, 'Flatten groups').check().run()
    flat = list_data(app, 'Allocation')['rows']
    assert {r['position_id']: r['Category'] for r in flat} == expected
    assert {r['subtitle'] for r in flat} == {'Invented core'}
    assert 'Account' not in {c['key'] for c in list_data(app, 'Allocation')['columns']}
    display_setting(app, 'Show sold positions', False)
    assert [r['Category'] for r in list_data(app, 'Allocation')['rows']] == ['Invented open']
