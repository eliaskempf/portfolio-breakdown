import json
import pandas as pd
import pytest
from test_ui import position_action
"""Synthetic Streamlit smoke tests for allocation setup and scoped workflows."""
import shutil
from test_ui import launch as launch_app, by_label, activate

def launch(path):
    return launch_app(path, tab="Rebalance", subtab="Targets")
from portfolio_app.portfolio.allocation import Allocation, Bucket, migrate, migration_preview
from portfolio_app.portfolio.positions import read_snapshot


def workspace(tmp_path, sample_data_dir):
    shutil.copy(sample_data_dir / 'demo_prices.json', tmp_path)
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,ticker,shares,portfolio,target_allocation\na,Invented A,NVDA,1,Active,0.6\nb,Invented B,TSM,1,Active,0.4\nc,Invented C,ENR.DE,10,Reserve,1\n')
    return path


@pytest.mark.parametrize('saved_target,has_targets', [(None, False), ('', False), ('0', True), ('0.4', True)])
def test_initial_allocation_review_reflects_saved_targets(tmp_path, sample_data_dir, saved_target, has_targets):
    shutil.copy(sample_data_dir / 'demo_prices.json', tmp_path)
    data = {'id': ['a', 'b'], 'name': ['Invented holding', 'Invented second holding'],
            'ticker': ['NVDA', 'TSM'], 'shares': [1, 1]}
    if saved_target is not None:
        data['target_allocation'] = [saved_target, '']
    pd.DataFrame(data).to_csv(tmp_path / 'holdings.csv', index=False)
    app = launch(tmp_path)
    assert not app.exception
    rows = next(grid.value for grid in app.dataframe if 'within_bucket_target' in grid.value)
    legacy = 'Legacy target (% of portfolio)'
    assert (legacy in rows) == has_targets
    if has_targets:
        assert rows[legacy].iloc[0] == rows.within_bucket_target.iloc[0] == 100 * float(saved_target)
        assert pd.isna(rows[legacy].iloc[1]) and pd.isna(rows.within_bucket_target.iloc[1])
    assert any('Saved whole-portfolio target numbers' in item.value for item in app.info) == has_targets
    assert any('Set up categories' in item.value for item in app.info) != has_targets
    assert not any('Review the proposed categories' in item.value for item in app.caption)


def test_review_enable_and_reopen_allocation(tmp_path, sample_data_dir):
    path = workspace(tmp_path, sample_data_dir)
    app = launch(tmp_path)
    position_action(app, 'Strategic allocation')
    assert not app.exception
    by_label(app.button, 'Enable reviewed allocation').click().run()
    assert not app.exception
    assert (tmp_path / 'allocation.yaml').exists()
    assert 'position_key' in read_snapshot(path).holdings
    reopened = launch(tmp_path)
    assert not reopened.exception
    assert any(item.value == 'Categories and targets' for item in reopened.subheader)


def test_scoped_plans_balance_save_and_macro_overview(tmp_path, sample_data_dir):
    path = workspace(tmp_path, sample_data_dir)
    snap = read_snapshot(path)
    _, preview = migration_preview(snap.holdings)
    config = Allocation((Bucket('bucket-1', 'Active', target=.4), Bucket('bucket-2', 'Reserve', target=.6)))
    migrate(path, config, preview, expected_revision=snap.revision)
    app = launch(tmp_path)
    assert not app.exception
    position_action(app, 'Update balances')
    by_label(app.button, 'Save replacement balances').click().run()
    assert not app.exception
    activate(app, 'Rebalance', 'Plan')
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception
    assert not app.error
    by_label(app.get('button_group'), 'Planning scope').set_value('Within a category').run()
    assert not app.exception
    by_label(app.selectbox, 'Rebalancing mode').set_value('Allocate new money').run()
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception
    assert any(item.label == 'Portfolio impact' for item in app.expander)


def test_companies_only_and_manual_position_entry(tmp_path, sample_data_dir):
    workspace(tmp_path, sample_data_dir)
    app = launch(tmp_path)
    activate(app, 'Exposure')
    by_label(app.checkbox, 'Companies only').check().run()
    assert not app.exception
    assert any('stock-universe percentages unavailable' in item.value for item in app.caption)
    position_action(app, 'Add position')
    by_label(app.button, 'No match? Enter investment details').click().run()
    by_label(app.text_input, 'Instrument name').set_value('Invented physical holding')
    by_label(app.text_input, 'Quantity held (total)').set_value(str(2.5)).run()
    by_label(app.selectbox, 'Instrument type').set_value('physical')
    by_label(app.text_input, 'Quantity unit').set_value('grams')
    by_label(app.number_input, 'Manual unit price (optional)').set_value(12.)
    by_label(app.text_input, 'Manual price currency').set_value('EUR')
    by_label(app.text_input, 'Manual price date (YYYY-MM-DD)').set_value('2026-01-01')
    by_label(app.button, 'Save position').click().run()
    assert not app.exception
    assert not app.error
    assert read_snapshot(tmp_path / 'holdings.csv').holdings.shares.iloc[-1] == 2.5


def test_strategic_drill_down_planned_bucket_and_bulk_assignment(tmp_path, sample_data_dir):
    path = workspace(tmp_path, sample_data_dir)
    snap = read_snapshot(path)
    _, preview = migration_preview(snap.holdings)
    config = Allocation((Bucket('bucket-1', 'Active', target=.4),
                         Bucket('bucket-2', 'Reserve', target=.5),
                         Bucket('planned', 'Planned', target=.1)))
    migrate(path, config, preview, expected_revision=snap.revision)
    before = read_snapshot(path).holdings.copy()
    app = launch(tmp_path)
    assert not app.exception
    assert [tab.label for tab in app.tabs][:4] == ['Overview', 'Exposure', 'Positions', 'Rebalance']
    activate(app, 'Overview')
    by_label(app.selectbox, 'Category').set_value('bucket-1').run()
    strategic_positions = next(json.loads(item.proto.json)['rows'] for item in app.tabs[0].get('bidi_component')
                               if item.proto.component_name == 'portfolio_data_list' and json.loads(item.proto.json)['title'] == 'Positions')
    assert [row['name'] for row in strategic_positions] == ['Invented A', 'Invented B']
    assert sum(row['allocation'] for row in strategic_positions) == 100
    by_label(app.selectbox, 'Category').set_value('planned').run()
    assert any('No current holdings' in item.value for item in app.info)
    by_label(app.button, 'Up one level').click().run()
    assert by_label(app.selectbox, 'Category').value == ''
    position_action(app, 'Strategic allocation')
    app.session_state['targets_structure_open'] = True
    app.run()
    by_label(app.get('button_group'), 'Category management').set_value('Move positions').run()
    assert by_label(app.button, 'Clear selection').disabled
    assert by_label(app.button, 'Assign 0 positions').disabled
    by_label(app.selectbox, 'Destination category').set_value('bucket-1').run()
    by_label(app.multiselect, 'Positions to assign').set_value(
        before.loc[before.bucket_id.eq('bucket-1'), 'position_id'].tolist()).run()
    assert by_label(app.button, 'Assign 0 positions').disabled
    assert 'already in this category' in by_label(app.button, 'Assign 0 positions').help
    by_label(app.button, 'Select all').click().run()
    assert by_label(app.button, 'Select all').disabled
    assert by_label(app.button, 'Assign 1 position').disabled
    by_label(app.radio,'Targets after moving').set_value('Keep percentages').run()
    assert not by_label(app.button, 'Assign 1 position').disabled
    assert len(by_label(app.multiselect, 'Positions to assign').value) == 3
    by_label(app.selectbox, 'Destination category').set_value('planned').run()
    assert by_label(app.button,'Assign 3 positions').disabled
    by_label(app.radio,'Targets after moving').set_value('Keep percentages').run()
    by_label(app.button, 'Assign 3 positions').click().run()
    assert not app.exception
    after = read_snapshot(path).holdings
    assert after.bucket_id.eq('planned').all()
    from pandas.testing import assert_frame_equal
    assert_frame_equal(before.drop(columns='bucket_id'), after.drop(columns='bucket_id'))
