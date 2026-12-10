"""Synthetic offline workflows for plan presentation and target drafts."""
import json
import re

import pandas as pd
import pytest
import yaml

from list_helpers import list_data, list_frame
from test_ui import activate, by_label, launch
from portfolio_app.portfolio.allocation import load_allocation
from portfolio_app.portfolio.positions import read_snapshot


@pytest.fixture
def workspace(tmp_path):
    (tmp_path / 'holdings.csv').write_text(
        'position_key,id,name,ticker,shares,account,bucket_id,within_bucket_target\n'
        'first,a,Invented Asset,SYN-A,2,First,core,1\n'
        'second,b,Invented Asset,SYN-B,1,Second,active,0.5\n'
        'third,c,Invented Third,SYN-C,1,First,active,0.5\n')
    (tmp_path / 'allocation.yaml').write_text(yaml.safe_dump({'version': 2, 'buckets': [
        dict(id='core', name='Core category', target=.5), dict(id='active', name='Active category', target=.5),
        dict(id='empty', name='Planned category', target=0.)]}))
    (tmp_path / 'demo_prices.json').write_text(json.dumps({'prices': {
        symbol: dict(price=value, currency='EUR', observed_at='2026-09-01T12:00:00+00:00')
        for symbol, value in [('SYN-A', 100.), ('SYN-B', 40.), ('SYN-C', 60.)]}, 'fx': {}}))
    return tmp_path


def editor_key(app, prefix):
    return next(key for key in app.session_state.to_dict() if key.startswith(prefix) and re.search(r'_rows_\d+$', key))


def test_split_thresholds_are_structured_results_inside_allocation_details(workspace):
    def open_details():
        app = launch(workspace, tab='Rebalance', subtab='Plan')
        by_label(app.button, 'Calculate plan').click().run()
        assert not app.dataframe
        by_label(app.button, 'Allocation details').click().run()
        assert not app.exception
        return app, app.get('dialog')[0]

    app, details = open_details()
    budgets, thresholds = [grid.value for grid in details.dataframe]
    assert budgets.Budget.sum() == 500
    assert thresholds['Total contribution'].tolist() == [100., 100., 100.]
    assert thresholds.Category.dropna().tolist() == ['Active category']
    assert not any('Active category' in caption.value for caption in app.caption)

    # With no starting capital the solo target weight has no defined denominator.
    path = workspace/'holdings.csv'
    pd.read_csv(path).assign(shares=0).to_csv(path, index=False)
    _, details = open_details()
    assert len(details.dataframe) == 1


def test_category_destination_with_unknown_ancestor_keeps_portfolio_draft(workspace):
    path = workspace/'allocation.yaml'
    config = yaml.safe_load(path.read_text())
    config['buckets'][0]['target'] = None
    path.write_text(yaml.safe_dump(config))
    app = launch(workspace, tab='Rebalance', subtab='Plan')
    by_label(app.button, 'Calculate plan').click().run()
    portfolio = list_frame(app, 'Contribution breakdown')
    assert portfolio.id.tolist() == ['category:'] and portfolio.unassigned.sum() == 500.
    by_label(app.checkbox, 'Show unfunded (3)').check().run()
    assert len(list_frame(app, 'Contribution breakdown')) == 4
    by_label(app.selectbox, 'Invest in').set_value('active').run()
    by_label(app.button, 'Calculate plan').click().run()
    scoped = list_data(app, 'Contribution breakdown')
    assert scoped['rows'][0]['purchase'] == 500. and scoped['initialExpanded'] == ['category:active']
    assert len(scoped['children']['category:active']) == 2
    by_label(app.selectbox, 'Invest in').set_value('').run()
    assert by_label(app.button, 'Update plan')
    assert list_frame(app, 'Contribution breakdown').unassigned.sum() == 500.


def test_sold_untargeted_account_row_does_not_block_plan_or_target_save(workspace):
    path = workspace/'holdings.csv'
    with path.open('a') as f:
        f.write('exited,a,Invented Asset,SYN-A,0,Closed account,core,\n')
    before = path.read_bytes()
    app = launch(workspace, tab='Rebalance', subtab='Plan')
    assert 'exited' not in by_label(app.multiselect, 'Positions eligible for buying').value
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception and not app.error
    purchases = list_frame(app, 'Contribution breakdown')
    assert purchases.purchase.sum() == 500. and purchases.unassigned.isna().all()
    assert path.read_bytes() == before
    activate(app, 'Rebalance', 'Targets')
    by_label(app.selectbox, 'Allocation category').set_value('core').run()
    assert any(item.value == '100% assigned' for item in app.caption)
    app.button(key='targets_edit_capital').click().run()
    assert not any(b.label == 'Save incomplete split' for b in app.button)
    app.button(key='overview_target_save').click().run()
    assert not app.error and not app.exception
    saved = read_snapshot(path).holdings.set_index('position_id')
    assert saved.at['first', 'within_bucket_target'] == 1.
    assert saved.loc[['exited'], 'within_bucket_target'].isna().all()


@pytest.mark.parametrize('short_name, account', [('', 'First'), ('Custom label', 'First'), ('', 'Second')])
def test_breakdown_and_split_use_allocation_names_per_position(workspace, short_name, account):
    path = workspace / 'holdings.csv'
    rows = pd.read_csv(path)
    rows['short_name'] = ''
    rows.loc[1, 'name'] = 'Invented Holdings, Inc.'
    rows.loc[2, ['name', 'short_name', 'account']] = ['Invented Holdings Corp.', short_name, account]
    rows.to_csv(path, index=False)
    app = launch(workspace, tab='Rebalance', subtab='Plan')
    by_label(app.selectbox, 'Invest in').set_value('active').run()
    by_label(app.button, 'Calculate plan').click().run()
    tree = list_data(app, 'Contribution breakdown')
    purchases = tree['children']['category:active']
    assert {row['id']: (row['name'], row['note']) for row in purchases} == {
        'position:second': ('Invented Holdings, Inc.' if account == 'Second' else 'Invented Holdings', 'Second'),
        'position:third': ('Invented Holdings Corp.' if account == 'Second' else short_name or 'Invented Holdings', account)}
    app.session_state[tree['context']+'_action'] = ('edit', 'active')
    app.run()
    dialog = app.get('dialog')[0]
    for row in purchases:
        assert by_label(dialog.number_input, f"{row['name']} · {row['note']} (EUR)").value == row['purchase']


def test_legacy_migration_preview_counts_only_participating_targets(tmp_path):
    (tmp_path/'holdings.csv').write_text(
        'position_key,id,name,ticker,shares,portfolio,target_allocation\n'
        'open,a,Invented A,SYN-A,1,Synthetic group,1\n'
        'exited,b,Invented B,SYN-B,0,Synthetic group,\n')
    app = launch(tmp_path, tab='Rebalance', subtab='Targets')
    assert not app.exception
    assert any(c.value == 'Position targets total 100% in each category.' for c in app.caption)


def test_skip_cash_redistribute_and_undo_restore_the_displayed_plan(workspace):
    saved = [(path, path.read_bytes()) for path in (workspace/'allocation.yaml', workspace/'holdings.csv')]
    app = launch(workspace, tab='Rebalance', subtab='Plan')
    by_label(app.button, 'Calculate plan').click().run()

    def breakdown():
        assert not app.exception and not app.error
        return list_frame(app, 'Contribution breakdown')

    def row_action(action):
        key = list_data(app, 'Contribution breakdown')['context']
        app.session_state[key+'_action'] = (action, 'active')
        app.run()

    initial = breakdown()
    row_action('edit')
    # AppTest runs the whole script for a dialog control; the real browser reruns just its fragment.
    app.session_state[list_data(app, 'Contribution breakdown')['context']+'_action'] = ('edit', 'active')
    by_label(app.button, 'Skip and keep as cash').click().run()
    kept = breakdown()
    assert kept.kept.sum() == initial.loc[initial.id.eq('category:active'), 'purchase'].sum()
    assert kept.loc[kept.id.eq('category:active'), 'note'].item() == 'Skipped'
    by_label(app.button, 'Undo last skip').click().run()
    assert breakdown().equals(initial)
    row_action('skip')
    moved = breakdown()
    assert moved.loc[moved.id.eq('category:core'), 'purchase'].item() == initial.purchase.sum()
    by_label(app.button, 'Undo last skip').click().run()
    assert breakdown().equals(initial)
    assert all(path.read_bytes() == contents for path, contents in saved)


def edit(app, prefix, changes):
    key = editor_key(app, prefix)
    app.session_state[key] = {'edited_rows': changes, 'added_rows': [], 'deleted_rows': []}
    app.run()
    assert not app.exception


def test_portfolio_results_are_trades_only_readable_and_display_changes_keep_plan(workspace):
    before = {name: (workspace / name).read_bytes() for name in ['holdings.csv', 'allocation.yaml']}
    app = launch(workspace, tab='Rebalance', subtab='Plan')
    assert not app.exception
    assert len(app.radio) == 0
    assert sum(any(control.label == 'Maximum trades' for control in panel.get('number_input'))
               for panel in app.get('popover')) == 1
    by_label(app.toggle, 'Compare complete plans').set_value(True).run()
    by_label(app.number_input, 'Maximum trades').set_value(1).run()
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception and not app.error
    trades = list_frame(app, 'Suggested trades')
    assert len(trades) == 1
    assert trades['Trade'].ne(0).all()
    assert trades.Category.iloc[0].endswith('category')
    for item in app.dataframe:
        assert not {'position_id', 'id', 'ticker', 'Bucket ID', 'Parent'} & set(item.value.columns)
    full = next(item.value for item in app.dataframe if 'Investment' in item.value and 'After %' in item.value)
    assert len(full) == 3
    assert full.Action.eq('Hold').sum() == 2
    by_label(app.button, 'View impact').click().run()
    html = next(item.proto.body for item in app.get('html') if 'class="impact-table"' in item.proto.body)
    assert 'Unassigned' not in html and 'Planned category' not in html
    assert 'Core category' in html and 'Gap (pp)' in html
    activate(app, 'Rebalance', 'Targets')
    activate(app, 'Rebalance', 'Plan')
    assert any(item.label == 'Trades' for item in app.metric)
    by_label(app.number_input, 'Contribution (EUR)').set_value(600).run()
    assert any(item.label == 'Trades' for item in app.metric)
    assert by_label(app.metric, 'New money').value.endswith('600.00')
    assert list_frame(app, 'Suggested trades').Trade.sum() == 350.
    assert all((workspace / name).read_bytes() == content for name, content in before.items())


def test_scoped_target_edits_save_by_identity_and_reopen_from_overview(workspace):
    app = launch(workspace, tab='Rebalance', subtab='Targets')
    by_label(app.selectbox, 'Allocation category').set_value('active').run()
    app.button(key='targets_edit_capital').click().run()
    key = next(k for k in app.session_state.to_dict() if k.startswith('overview_target_editor_'))
    first, second = app.session_state['overview_target_dialog']['draft'].rows.identity
    app.session_state[key] = dict(edited_rows={0:{'Target':40.},1:{'Target':60.}},added_rows=[],deleted_rows=[])
    app.button(key='overview_target_save').click().run()
    assert not app.exception and not app.error
    assert load_allocation(workspace/'allocation.yaml').version == 2
    activate(app, 'Overview')
    by_label(app.selectbox,'Category').set_value('active').run()
    app.button(key='overview_capital_targets').click().run()
    reopened = app.session_state['overview_target_dialog']['draft'].rows
    assert list(zip(reopened.identity, reopened.Target)) == [(second, 60.), (first, 40.)]
    app.button(key='overview_target_cancel').click().run()
    activate(app, 'Rebalance', 'Targets')
    by_label(app.selectbox, 'Allocation category').set_value('core').run()
    app.button(key='targets_edit_capital').click().run()
    key = next(k for k in app.session_state.to_dict() if k.startswith('overview_target_editor_'))
    app.session_state[key] = dict(edited_rows={0:{'Target':None}},added_rows=[],deleted_rows=[])
    app.run()
    by_label(app.button,'Save incomplete split').click().run()
    assert not app.exception and not app.error
    saved = read_snapshot(workspace/'holdings.csv').holdings.set_index('position_id')
    assert saved.loc['second','within_bucket_target'] == .4 and saved.loc['third','within_bucket_target'] == .6
    assert saved.loc[['first'],'within_bucket_target'].isna().all()


def test_category_add_discard_delete_and_block_in_use(workspace):
    app = launch(workspace, tab='Rebalance', subtab='Targets')
    original = (workspace / 'allocation.yaml').read_bytes()
    app.session_state['targets_structure_open'] = True
    app.run()
    by_label(app.text_input, 'Category name').set_value('Invented future')
    by_label(app.button, 'Add to draft').click().run()
    assert not app.exception
    categories = next(item.value for item in app.dataframe if 'ID' in item.value)
    assert len(categories) == 4
    assert categories.Name.tolist()[-1] == 'Invented future'
    assert (workspace / 'allocation.yaml').read_bytes() == original
    by_label(app.button, 'Save categories').click().run()
    assert not app.exception and not app.error
    assert len(load_allocation(workspace / 'allocation.yaml').buckets) == 4
    by_label(app.multiselect, 'Categories to delete').set_value(['core']).run()
    by_label(app.button, 'Remove from draft').click().run()
    assert any('Move positions' in item.value for item in app.error)
    by_label(app.multiselect, 'Categories to delete').set_value(['empty']).run()
    by_label(app.button, 'Remove from draft').click().run()
    assert not app.exception and not app.error
    app.button(key=next(k for k in app.session_state.to_dict() if k.startswith('targets_categories_') and k.endswith('_discard'))).click().run()
    categories = next(item.value for item in app.dataframe if 'ID' in item.value)
    assert 'empty' in categories.ID.tolist()
    by_label(app.multiselect, 'Categories to delete').set_value(['empty']).run()
    by_label(app.button, 'Remove from draft').click().run()
    by_label(app.button, 'Save categories').click().run()
    assert not app.exception and not app.error
    assert 'empty' not in {b.id for b in load_allocation(workspace / 'allocation.yaml').buckets}


def test_german_category_grid_distinguishes_named_and_unassigned_positions(workspace):
    from portfolio_app.localization import catalog, save_choice
    from streamlit.testing.v1 import AppTest

    save_choice('language', 'de')
    path = workspace / 'allocation.yaml'
    path.write_text(path.read_text().replace('Core category', 'Ohne Zuordnung'))
    holdings = workspace / 'holdings.csv'
    holdings.write_text(holdings.read_text().replace('Second,active,0.5', 'Second,,'))
    app = AppTest.from_string("""
from pathlib import Path
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.portfolio.allocation import load_allocation
from portfolio_app.interface.views.portfolio.allocation_ui import render_allocation_editor
path = Path(WORKSPACE) / 'holdings.csv'
render_allocation_editor(path, read_snapshot(path), load_allocation(path.parent / 'allocation.yaml'))
""".replace('WORKSPACE', repr(str(workspace)))).run()
    tr = catalog('de', drafts=True).gettext
    app.session_state['targets_structure_open'] = True
    app.run()
    by_label(app.get('button_group'), tr('Category management')).set_value('Move positions').run()
    grid = next(item for item in app.dataframe if 'within_bucket_target' in item.value)
    options = json.loads(grid.proto.columns)['Category']['type_config']['options']
    wire = {item['label']: item['value'] for item in options}
    edit(app, 'targets_positions_', {0: {'Category': wire['Ohne Zuordnung (Systemoption)']},
                                    1: {'Category': wire['Ohne Zuordnung']}})
    by_label(app.radio, tr('Targets after moving')).set_value('Clear targets').run()
    by_label(app.button, tr('Save assignments')).click().run()
    assert not app.exception and not app.error
    result = read_snapshot(holdings).holdings.set_index('position_id')
    assert result.loc['first', 'bucket_id'] == ''
    assert result.loc['second', 'bucket_id'] == 'core'


def test_target_reassignment_remains_visible_in_draft_and_discard_restores(workspace):
    original = (workspace / 'holdings.csv').read_bytes()
    app = launch(workspace, tab='Rebalance', subtab='Targets')
    assert not any(widget.label == 'Save categories' for widget in app.button)
    app.session_state['targets_structure_open'] = True
    app.run()
    by_label(app.get('button_group'), 'Category management').set_value('Move positions').run()
    by_label(app.selectbox, 'Position category').set_value('active').run()
    edit(app, 'targets_positions_', {0: {'Category': 'Core category'}})
    by_label(app.get('button_group'), 'Category management').set_value('Edit categories').run()
    assert not any(widget.label == 'Save assignments' for widget in app.button)
    by_label(app.get('button_group'), 'Category management').set_value('Move positions').run()
    by_label(app.selectbox, 'Position category').set_value('core').run()
    rows = next(item.value for item in app.dataframe if 'within_bucket_target' in item.value)
    assert rows.name.tolist() == ['Invented Asset', 'Invented Asset']
    assert rows.within_bucket_target.tolist() == [100., 50.]
    key = next(k for k in app.session_state.to_dict() if k.startswith('targets_positions_') and k.endswith('_discard'))
    app.button(key=key).click().run()
    assert not app.exception
    rows = next(item.value for item in app.dataframe if 'within_bucket_target' in item.value)
    assert len(rows) == 3
    assert (workspace / 'holdings.csv').read_bytes() == original
    by_label(app.selectbox,'Position category').set_value('active').run()
    edit(app, 'targets_positions_', {0:{'Category':'Core category'}})
    assert by_label(app.button,'Save assignments').disabled
    by_label(app.radio,'Targets after moving').set_value('Clear targets').run()
    by_label(app.button,'Save assignments').click().run()
    assert not app.exception and not app.error
    saved = read_snapshot(workspace/'holdings.csv').holdings.set_index('position_id')
    assert saved.loc['second','bucket_id'] == 'core'
    assert saved.loc[['second'],'within_bucket_target'].isna().all()
    assert saved.loc['first','within_bucket_target'] == 1. and saved.loc['third','within_bucket_target'] == .5


def test_stale_target_save_keeps_external_update_and_draft(workspace):
    app = launch(workspace, tab='Rebalance', subtab='Targets')
    by_label(app.selectbox,'Allocation category').set_value('active').run()
    app.button(key='targets_edit_capital').click().run()
    key = next(k for k in app.session_state.to_dict() if k.startswith('overview_target_editor_'))
    app.session_state[key] = dict(edited_rows={0:{'Target':75.},1:{'Target':25.}},added_rows=[],deleted_rows=[])
    app.run()
    path = workspace/'holdings.csv'
    external = path.read_text().replace('SYN-A,2,','SYN-A,3,')
    path.write_text(external)
    app.button(key='overview_target_save').click().run()
    assert not app.exception and app.error
    assert path.read_text() == external
    assert app.session_state[key]['edited_rows'][0]['Target'] == 75.


def test_category_plan_respects_ancestor_protection_with_unrelated_missing_prices(workspace):
    path = workspace / 'allocation.yaml'
    config = yaml.safe_load(path.read_text())
    for category in config['buckets']:
        category['parent'] = 'parent'
    config['buckets'].insert(0, dict(id='parent', name='Protected parent', target=1., sell_protected=True))
    path.write_text(yaml.safe_dump(config))
    prices = workspace / 'demo_prices.json'
    data = json.loads(prices.read_text())
    del data['prices']['SYN-A']
    prices.write_text(json.dumps(data))
    app = launch(workspace, tab='Rebalance', subtab='Plan')
    by_label(app.button, 'Calculate plan').click().run()
    assert any('complete, nonnegative capital valuations' in item.value for item in app.error)
    by_label(app.selectbox, 'Invest in').set_value('active').run()
    objective = by_label(app.get('button_group'), 'Objective')
    assert objective.proto.style == objective.proto.SEGMENTED_CONTROL
    assert objective.value == 'Contribution'
    objective.set_value('Rebalance holdings').run()
    by_label(app.number_input, 'Allowed deviation (pp)').set_value(0.).run()
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception
    assert any('feasible' in item.value for item in app.error)
    by_label(app.get('button_group'), 'Objective').set_value('Contribution').run()
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception and not app.error
    tree = list_frame(app, 'Contribution breakdown')
    assert tree.purchase.sum() == 500.
    by_label(app.button, 'View impact').click().run()
    assert by_label(app.selectbox, 'Share of').value == 'active'
    html = next(item.proto.body for item in app.get('html') if 'class="impact-table"' in item.proto.body)
    assert 'Invented Asset' in html and 'Invented Third' in html and 'Protected parent' not in html


@pytest.mark.parametrize('mixed', [False, True])
def test_plan_repairs_nested_target_split_and_resumes(workspace, mixed):
    path = workspace / 'allocation.yaml'
    config = yaml.safe_load(path.read_text())
    for row in config['buckets']:
        row['parent'] = 'parent'
    if mixed:
        holdings = workspace / 'holdings.csv'
        holdings.write_text(holdings.read_text().replace('First,core,1','First,parent,0'))
    config['buckets'][0]['target'] = None
    config['buckets'].insert(0, dict(id='parent', name='Invented group', target=1.))
    path.write_text(yaml.safe_dump(config))

    app = launch(workspace, tab='Rebalance', subtab='Plan')
    by_label(app.number_input, 'Contribution (EUR)').set_value(125.).run()
    by_label(app.button, 'Calculate plan').click().run()
    detail = list_frame(app, 'Contribution breakdown').iloc[0]
    assert detail['name'] == 'Invented group' and detail.unassigned == 125.
    assert detail.note == 'Incomplete targets' and detail.actions['targets'] == 'Set targets'
    # The corresponding real row action is exercised by the browser test.
    app.session_state['targets_allocation_scope'] = 'parent'
    activate(app, 'Rebalance', 'Targets')
    assert by_label(app.selectbox, 'Allocation category').value == 'parent'
    before = path.read_bytes()
    app.button(key='targets_edit_capital').click().run()
    app.button(key='overview_target_cancel').click().run()
    assert path.read_bytes() == before
    app.button(key='targets_edit_capital').click().run()
    key = next(k for k in app.session_state.to_dict() if k.startswith('overview_target_editor_'))
    grid = next(item.value for item in app.dataframe if 'identity' in item.value and 'core' in item.value.identity.values)
    idx = grid.index[grid.identity == 'core'][0]
    app.session_state[key] = dict(edited_rows={idx:{'Target':50.}},added_rows=[],deleted_rows=[])
    app.button(key='overview_target_save').click().run()
    assert not app.error and not app.exception
    activate(app, 'Rebalance', 'Plan')
    assert by_label(app.number_input, 'Contribution (EUR)').value == 125.
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.error and not app.exception
    detail = list_frame(app, 'Contribution breakdown')
    if mixed:
        assert detail.unassigned.sum() > 0
    assert detail.purchase.sum() + detail.unassigned.sum() == 125.


@pytest.fixture(params=[None, 'version: 2\nbuckets: []\n'], ids=['no-file', 'empty-hierarchy'])
def flat_workspace(workspace, request):
    categories = workspace / 'allocation.yaml'
    if request.param is None:
        categories.unlink()
    else:
        categories.write_text(request.param)
    return workspace


def test_flat_portfolio_target_repair_reopens_planning_without_migration(flat_workspace):
    workspace = flat_workspace
    categories = workspace / 'allocation.yaml'
    original_config = categories.read_bytes() if categories.exists() else None
    holdings = workspace / 'holdings.csv'
    holdings.write_text(
        'position_key,id,name,ticker,shares,target_allocation\n'
        'first,a,Invented First,SYN-A,2,1\n'
        'second,b,Invented Second,SYN-B,1,\n')
    app = launch(workspace, tab='Rebalance', subtab='Plan')
    assert any('Portfolio · Set a target for every held investment' in notice.value for notice in app.info)
    by_label(app.button, 'Review targets').click().run()
    app.button(key='targets_edit_capital').click().run()
    key = next(k for k in app.session_state.to_dict() if k.startswith('overview_target_editor_'))
    grid = next(item.value for item in app.dataframe if 'identity' in item.value)
    row = grid.index[grid.identity == 'second'][0]
    app.session_state[key] = dict(edited_rows={row: {'Target': 0.}}, added_rows=[], deleted_rows=[])
    app.button(key='overview_target_save').click().run()
    assert not app.error and not app.exception
    activate(app, 'Rebalance', 'Plan')
    assert (categories.read_bytes() if categories.exists() else None) == original_config
    assert read_snapshot(holdings).holdings.target_allocation.tolist() == [1., 0.]
    assert not any(b.label == 'Review targets' for b in app.button)
    by_label(app.selectbox, 'Rebalancing mode').set_value('Allocate new money').run()
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.error and not app.exception
    trades = list_frame(app, 'Suggested trades')
    assert trades.Investment.tolist() == ['Invented First']
    assert trades.Trade.tolist() == [500.]


def test_flat_portfolio_with_no_target_column_can_open_purchase_caps(flat_workspace):
    workspace = flat_workspace
    (workspace / 'holdings.csv').write_text('id,name,ticker,shares\na,Invented First,SYN-A,2\n')
    app = launch(workspace, tab='Rebalance', subtab='Plan')
    by_label(app.selectbox, 'Rebalancing mode').set_value('Allocate new money').run()
    by_label(app.toggle, 'Limit buys to selected positions').set_value(True).run()
    by_label(app.toggle, 'Limit allocations for this rebalance').set_value(True).run()
    assert not app.exception
    assert by_label(app.button, 'Review targets')


@pytest.mark.parametrize('amount', [100., .01])
def test_saved_minimum_is_also_the_widget_default_after_remount(workspace, amount):
    from portfolio_app.workspace.display_preferences import save_minimum_purchase
    save_minimum_purchase(workspace, 'EUR', amount)
    app = launch(workspace, tab='Rebalance', subtab='Plan')
    field = by_label(app.number_input, 'Minimum purchase (EUR)')
    assert field.value == field.proto.default == amount
    activate(app, 'Rebalance', 'Targets')
    activate(app, 'Rebalance', 'Plan')
    field = by_label(app.number_input, 'Minimum purchase (EUR)')
    assert field.value == field.proto.default == amount
    assert field.proto.required
