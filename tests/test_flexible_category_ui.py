"""Synthetic UI acceptance for mixed categories, flat views and shared targets."""
import json

import pytest

from portfolio_app.portfolio.allocation import allocation_content
from test_flexible_categories import example
from test_ui import launch, activate, by_label
from list_helpers import list_frame


@pytest.fixture
def workspace(tmp_path):
    config, positions = example()
    rows = positions.rename(columns={'position_id':'position_key'}).drop(columns='current_value_reporting')
    rows['ticker'] = ['SYNTH-A','SYNTH-B','SYNTH-C']
    rows.to_csv(tmp_path/'holdings.csv',index=False)
    (tmp_path/'allocation.yaml').write_text(allocation_content(config))
    (tmp_path/'demo_prices.json').write_text(json.dumps({'prices':{ticker:dict(price=value,currency='EUR',observed_at='2026-09-01T12:00:00+00:00') for ticker,value in zip(rows.ticker,[20,20,60])},'fx':{}}))
    return tmp_path


def test_category_grids_show_short_names_without_changing_source_values(workspace):
    import pandas as pd
    from streamlit.dataframe_util import convert_arrow_bytes_to_pandas_df

    path = workspace/'holdings.csv'
    rows = pd.read_csv(path)
    rows['name'] = ['Invented A UCITS ETF EUR Acc', 'Example Robotics PLC', 'Invented World UCITS ETF USD Acc']
    rows['short_name'] = ['My fund', '', '']
    rows.to_csv(path, index=False)

    def displayed(grid):
        return convert_arrow_bytes_to_pandas_df(grid.proto.arrow_data.styler.display_values).Investment.tolist()

    app = launch(workspace, tab='Rebalance', subtab='Targets')
    by_label(app.selectbox, 'Allocation category').set_value('sleeve').run()
    grid = list_frame(app, 'Category targets')
    assert grid.name.tolist() == ['Example chips', 'Invented World']
    assert grid.actions[0] == {'priorities': 'Buy and sell priorities'}
    assert 'Buy first · My fund' in grid.note[0]
    by_label(app.button, 'Edit targets').click().run()
    editor = next(g for g in app.dataframe if 'Investment' in g.value and 'overview_target_editor_' in g.proto.id)
    assert displayed(editor) == grid.name.tolist()
    app.button(key='overview_target_save').click().run()
    assert not app.exception and not app.error

    by_label(app.selectbox, 'Allocation category').set_value('group').run()
    priorities = next(g for g in app.dataframe if 'Buy' in g.value)
    assert displayed(priorities) == ['My fund', 'Example Robotics']
    assert priorities.value.Investment.tolist() == rows.name.tolist()[:2]
    by_label(app.button, 'Save priorities').click().run()
    assert not app.exception and not app.error
    assert pd.read_csv(path).name.tolist() == rows.name.tolist()
    assert pd.read_csv(path).short_name[0] == 'My fund'
    assert pd.read_csv(path).position_key.tolist() == rows.position_key.tolist()


def test_closed_top_buy_stays_available_in_category_targets(workspace):
    from portfolio_app.portfolio.positions import save_position
    from portfolio_app.workspace.storage import revision

    holdings = workspace/'holdings.csv'
    save_position(holdings, {'shares': 0}, position_id='p1', expected_revision=revision(holdings))
    app = launch(workspace, tab='Rebalance', subtab='Targets')
    by_label(app.selectbox, 'Allocation category').set_value('sleeve').run()
    assert not app.exception and not app.error
    assert 'Buy first · Invented investment 0' in list_frame(app, 'Category targets').note[0]
    by_label(app.selectbox, 'Allocation category').set_value('group').run()
    assert next(g.value for g in app.dataframe if 'Buy' in g.value).Buy.tolist() == [1, 2]
    assert not by_label(app.button, 'Save priorities').disabled


def test_category_management_restores_the_selected_task(workspace):
    app = launch(workspace, tab='Rebalance', subtab='Targets')
    by_label(app.button, 'Manage categories').click().run()
    task = by_label(app.get('button_group'), 'Category management')
    assert task.value == 'Edit categories'
    task.set_value('Move positions').run()
    by_label(app.button, 'Back to targets').click().run()
    by_label(app.button, 'Manage categories').click().run()
    assert not app.exception
    assert by_label(app.get('button_group'), 'Category management').value == 'Move positions'
    assert by_label(app.multiselect, 'Positions to assign') is not None


def test_chart_toggle_keeps_unsaved_category_draft(workspace):
    from portfolio_app.portfolio.allocation import load_allocation

    app = launch(workspace, tab='Rebalance', subtab='Targets')
    by_label(app.selectbox, 'Allocation category').set_value('group').run()
    by_label(app.button, 'Manage categories').click().run()
    by_label(app.text_input, 'Category name').set_value('Invented draft')
    by_label(app.button, 'Add to draft').click().run()
    by_label(app.button, 'Back to targets').click().run()
    assert by_label(app.selectbox, 'Allocation category').value == 'group'
    app.session_state['targets_settings_open'] = True
    app.run()
    by_label(app.toggle, 'Show members individually in parent charts').set_value(True).run()
    by_label(app.toggle, 'Protect from selling').set_value(True).run()
    stored = load_allocation(workspace / 'allocation.yaml')
    assert next(b for b in stored.buckets if b.id == 'group').show_chart_members
    assert 'Invented draft' not in {b.name for b in stored.buckets}
    by_label(app.button, 'Manage categories').click().run()
    by_label(app.button, 'Save categories').click().run()
    stored = load_allocation(workspace / 'allocation.yaml')
    assert 'Invented draft' in {b.name for b in stored.buckets}
    assert next(b for b in stored.buckets if b.id == 'group').sell_protected
    assert next(b for b in stored.buckets if b.id == 'group').show_chart_members


def test_overview_flat_view_keeps_scope_and_persists(workspace):
    app = launch(workspace, tab='Overview')
    by_label(app.selectbox,'Category').set_value('sleeve').run()
    assert not app.exception
    grouped = list_frame(app, 'Allocation')
    assert len(grouped) == 2 and grouped.Value.sum() == 100
    by_label(app.checkbox,'Flatten groups').set_value(True).run()
    assert not app.exception
    flat = list_frame(app,'Allocation')
    assert len(flat) == 3 and flat.Value.sum() == 100
    assert flat['Target (%)'].isna().sum() == 2
    assert by_label(app.selectbox,'Category').value == 'sleeve'
    reloaded = launch(workspace, tab='Overview')
    assert by_label(reloaded.checkbox,'Flatten groups').value is True


def test_mixed_editor_and_all_planning_modes(workspace):
    app = launch(workspace, tab='Rebalance', subtab='Targets')
    by_label(app.selectbox,'Allocation category').set_value('sleeve').run()
    assert not app.exception
    frame = list_frame(app, 'Category targets')
    assert frame.id.tolist() == ['category:group','position:p3']
    assert frame.target.sum() == 100
    by_label(app.selectbox,'Allocation category').set_value('group').run()
    assert by_label(app.button, 'Save priorities')
    assert not any(b.label == 'Edit targets' for b in app.button)
    by_label(app.button, 'Edit parent split').click().run()
    assert app.session_state['overview_target_dialog']['draft'].scope == 'sleeve'
    app.button(key='overview_target_cancel').click().run()
    assert not app.exception
    activate(app,'Rebalance','Plan')
    by_label(app.button,'Calculate plan').click().run()
    assert not app.exception and not app.error
    by_label(app.selectbox,'Invest in').set_value('sleeve').run()
    by_label(app.get('button_group'),'Objective').set_value('Rebalance holdings').run()
    for mode in ['Fewest trades (buys and sells)','Minimum new money (no sells)']:
        by_label(app.selectbox,'Rebalancing mode').set_value(mode).run()
        by_label(app.button,'Calculate plan').click().run()
        assert not app.exception and not app.error
        assert any(item.label == 'Trades' for item in app.metric)
        by_label(app.button, 'View impact').click().run()
        assert by_label(app.selectbox, 'Share of').value == 'sleeve'


def test_partial_buy_and_sell_preferences_save_independently(workspace):
    from portfolio_app.portfolio.allocation import load_allocation

    app = launch(workspace, tab='Rebalance', subtab='Targets')
    by_label(app.selectbox, 'Allocation category').set_value('group').run()

    def save(changes):
        key = next(k for k in app.session_state.to_dict() if k.startswith('targets_member_editor_'))
        app.session_state[key] = {'edited_rows': changes, 'added_rows': [], 'deleted_rows': []}
        app.run()
        by_label(app.button, 'Save priorities').click().run()
        assert not app.exception
        return load_allocation(workspace/'allocation.yaml').buckets[1]

    assert save({0: {'Buy': None}}).buy_priority == ('p1', 'p2')
    assert 'Buy priority' in app.error[0].value
    assert save({0: {'Sell': 1}}).sell_priority == ('p2', 'p1')
    assert 'Sell priority' in app.error[0].value
    saved = save({0: {'Sell': None}, 1: {'Buy': None}})
    assert not app.error
    assert saved.buy_priority == ('p1',) and saved.sell_priority == ('p2',)
    saved = save({1: {'Sell': None}})
    assert not app.error
    assert saved.buy_priority == ('p1',) and saved.sell_priority == ()


def test_create_category_in_legacy_workspace_and_edit_priorities(workspace):
    from portfolio_app.portfolio.allocation import Allocation, Bucket, load_allocation
    import pandas as pd
    rows = pd.read_csv(workspace/'holdings.csv')
    rows['bucket_id'] = 'sleeve'
    rows['within_bucket_target'] = [.2,.3,.5]
    rows.to_csv(workspace/'holdings.csv',index=False)
    (workspace/'allocation.yaml').write_text(allocation_content(Allocation((Bucket('sleeve','Example sleeve',target=1.),))))
    app = launch(workspace, tab='Rebalance',subtab='Targets')
    by_label(app.selectbox,'Allocation category').set_value('sleeve').run()
    by_label(app.multiselect,'Investments to combine').set_value(['p1','p2']).run()
    by_label(app.text_input,'New category name').set_value('Invented combined').run()
    assert by_label(app.number_input,'Combined target (% of parent)').value == 50.
    by_label(app.button,'Create category').click().run()
    assert not app.exception and not app.error
    config = load_allocation(workspace/'allocation.yaml')
    group = next(b for b in config.buckets if b.name == 'Invented combined')
    assert by_label(app.selectbox,'Allocation category').value == group.id
    editor = next(key for key in app.session_state.to_dict() if key.startswith('targets_member_editor_'))
    app.session_state[editor] = {'edited_rows':{0:{'Buy':1,'Sell':2},1:{'Buy':2,'Sell':1}},'added_rows':[],'deleted_rows':[]}
    app.run()
    by_label(app.button,'Save priorities').click().run()
    assert not app.exception and not app.error
    saved = next(b for b in load_allocation(workspace/'allocation.yaml').buckets if b.id == group.id)
    assert saved.buy_priority == ('p1','p2') and saved.sell_priority == ('p2','p1')
    # Retained member targets use the old denominator; switching to fixed needs review.
    app.session_state['targets_settings_open'] = True
    app.run()
    by_label(app.button,'Review member targets').click().run()
    app.button(key='overview_target_save').click().run()
    assert any('100%' in item.value for item in app.error)
    assert not any(button.label == 'Save incomplete split' for button in app.button)
    editor = next(key for key in app.session_state.to_dict() if key.startswith('overview_target_editor_'))
    app.session_state[editor] = {'edited_rows':{0:{'Target':40},1:{'Target':60}},'added_rows':[],'deleted_rows':[]}
    app.run()
    app.button(key='overview_target_save').click().run()
    assert not app.exception and not app.error
    assert not load_allocation(workspace/'allocation.yaml').flexible(group.id)


def test_view_switch_does_not_invoke_trade_optimizer(workspace, monkeypatch):
    from portfolio_app.portfolio import category_rebalancing
    def unexpected(*args, **kwargs):
        raise AssertionError('Browsing allocation must not calculate trades')
    monkeypatch.setattr(category_rebalancing, 'category_plan', unexpected)
    app = launch(workspace, tab='Overview')
    by_label(app.selectbox,'Category').set_value('sleeve').run()
    for view in (True, False):
        by_label(app.checkbox,'Flatten groups').set_value(view).run()
        assert not app.exception
    activate(app,'Rebalance','Plan')
    by_label(app.selectbox,'Invest in').set_value('sleeve').run()
    by_label(app.get('button_group'),'Objective').set_value('Rebalance holdings').run()
    assert not app.exception


def test_priority_cancel_and_explicit_allocation_changes(workspace):
    from portfolio_app.portfolio.allocation import load_allocation

    path = workspace/'allocation.yaml'
    original = path.read_bytes()
    app = launch(workspace, tab='Overview')
    by_label(app.selectbox, 'Category').set_value('group').run()
    by_label(app.button, 'Buy and sell priorities').click().run()
    assert by_label(app.selectbox, 'Allocation category').value == 'group'
    key = next(k for k in app.session_state.to_dict() if k.startswith('targets_member_editor_'))
    app.session_state[key] = dict(edited_rows={0: {'Buy': None}}, added_rows=[], deleted_rows=[])
    app.run()
    assert by_label(app.button, 'Edit parent split').disabled
    app.button(key='targets_cancel_members_group').click().run()
    assert path.read_bytes() == original
    assert next(g.value for g in app.dataframe if 'Buy' in g.value).Buy.tolist() == [1, 2]

    activate(app, 'Overview')
    by_label(app.button, 'Category settings').click().run()
    by_label(app.toggle, 'Protect from selling').set_value(True).run()
    assert load_allocation(path).buckets[1].sell_protected
    by_label(app.button, 'Review member targets').click().run()
    app.button(key='overview_target_cancel').click().run()
    assert load_allocation(path).flexible('group')
    by_label(app.button, 'Review member targets').click().run()
    app.button(key='overview_target_save').click().run()
    assert not load_allocation(path).flexible('group')
    assert not any(b.label == 'Save priorities' for b in app.button)
    by_label(app.button, 'Switch to flexible').click().run()
    assert load_allocation(path).flexible('group')
    assert by_label(app.button, 'Save priorities')
    assert not app.exception


@pytest.mark.parametrize('direction', ['buy', 'sell'])
def test_priority_action_targets_exact_group_with_duplicate_names(workspace, direction):
    from dataclasses import replace
    from portfolio_app.portfolio.allocation import Bucket, load_allocation

    path = workspace/'allocation.yaml'
    config = load_allocation(path)
    parent, group = config.buckets
    group = replace(group, target=.8 if direction == 'buy' else .2, buy_priority=(), sell_priority=())
    duplicate = Bucket('other', group.name, target=0.)
    path.write_text(allocation_content(replace(config, buckets=(duplicate, parent, group))))
    holdings = workspace/'holdings.csv'
    import pandas as pd
    rows = pd.read_csv(holdings)
    rows.loc[rows.bucket_id == 'sleeve', 'within_bucket_target'] = 1 - group.target
    rows.to_csv(holdings, index=False)
    app = launch(workspace, tab='Rebalance', subtab='Plan')
    by_label(app.selectbox, 'Invest in').set_value('sleeve').run()
    by_label(app.get('button_group'), 'Objective').set_value('Rebalance holdings').run()
    by_label(app.button, 'Calculate plan').click().run()
    by_label(app.button, f'Set {direction} priority').click().run()
    assert by_label(app.selectbox, 'Allocation category').value == 'group'
    assert by_label(app.button, 'Save priorities')
    assert not app.exception
