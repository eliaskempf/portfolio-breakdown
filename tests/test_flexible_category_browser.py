"""Real-browser category navigation and planning with synthetic offline values."""
import inspect
import os
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest
from browser_runtime import browser_session, start_server
from browser_support import open_app, select_tab, settle, settle_layout
from test_flexible_category_ui import workspace

playwright = pytest.importorskip('playwright.sync_api')


def render_with_staggered_target_tabs(render_app, workspace):
    """Let the test release the remaining tab labels after Overview is painted."""
    from time import monotonic, sleep
    from unittest.mock import patch

    import streamlit as st
    from streamlit.delta_generator import DeltaGenerator

    gate = workspace / 'hold-target-tabs'
    original = DeltaGenerator._block

    def send_block(container, block_proto=None, *args, **kwargs):
        block = original(container, block_proto, *args, **kwargs)
        if (block_proto is not None and block_proto.tab.label == 'Overview'
                and gate.exists() and st.session_state.get('main_tabs') == 'Rebalance'):
            deadline = monotonic() + 15
            while gate.exists():
                if monotonic() >= deadline:
                    raise RuntimeError('Browser did not release the synthetic target tabs')
                sleep(.01)
        return block

    with patch.object(DeltaGenerator, '_block', send_block):
        render_app(workspace, demo=True)


def render_with_held_category(workspace):
    """Pause the Overview render before Streamlit retires the preceding scope."""
    from time import monotonic, sleep

    import streamlit as st
    from portfolio_app.interface import ui
    from portfolio_app.interface.views.portfolio.strategic_ui import render_strategic_overview

    def held_overview(*args, **kwargs):
        render_strategic_overview(*args, **kwargs)
        scope = 'Category' if st.session_state.get('strategic_category') else 'Portfolio'
        gate = workspace / f'hold-{scope}'
        if not gate.exists():
            return
        st.text(f'Holding {scope} render')
        deadline = monotonic() + 15
        while gate.exists():
            if monotonic() >= deadline:
                raise RuntimeError('Browser did not release the synthetic category render')
            sleep(.01)

    # A chart click can redraw the Overview fragment after the full page has returned.
    ui.render_strategic_overview = held_overview
    ui.render_app(workspace, demo=True)


@pytest.fixture
def category_app(request):
    if getattr(request, 'param', None) == 'stagger-target-tabs':
        return (inspect.getsource(render_with_staggered_target_tabs)
                + '\nrender_with_staggered_target_tabs(render_app, Path(__file__).parent)\n')
    if getattr(request, 'param', None) == 'hold-category-render':
        return inspect.getsource(render_with_held_category) + '\nrender_with_held_category(Path(__file__).parent)\n'
    return 'render_app(Path(__file__).parent, demo=True)\n'


@pytest.fixture
def category_page(workspace, request, category_app):
    if getattr(request, 'param', '') == 'no-order':
        from dataclasses import replace
        from portfolio_app.portfolio.allocation import allocation_content, load_allocation
        path = workspace/'allocation.yaml'
        config = load_allocation(path)
        parent, group = config.buckets
        path.write_text(allocation_content(replace(config, buckets=(parent, replace(group, buy_priority=())))))
    if getattr(request, 'param', '') == 'mixed-exposure':
        import pandas as pd
        from test_mixed_exposure_targets import mixed
        from portfolio_app.exposure.exposure_targets import save_exposure_targets
        from portfolio_app.funds.leverage_settings import LeverageSettings, save_leverage_settings
        rows = pd.read_csv(workspace/'holdings.csv').assign(instrument_type='equity',exposure_kind='equity')
        rows.to_csv(workspace/'holdings.csv',index=False)
        config, _, targets, _ = mixed()
        save_exposure_targets(workspace,targets,config,None)
        save_leverage_settings(workspace,LeverageSettings(enabled=True,active_basis='exposure'),None)
    if getattr(request, 'param', '') == 'legacy':
        import pandas as pd
        from portfolio_app.portfolio.allocation import Allocation, Bucket, allocation_content
        rows = pd.read_csv(workspace/'holdings.csv')
        rows['bucket_id'] = 'sleeve'
        rows['within_bucket_target'] = [.2,.3,.5]
        rows.to_csv(workspace/'holdings.csv', index=False)
        (workspace/'allocation.yaml').write_text(allocation_content(Allocation((Bucket('sleeve','Example sleeve',target=1.),))))
    app = workspace/'app.py'
    app.write_text('from pathlib import Path\nfrom portfolio_app.interface.ui import render_app\n' + category_app)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    process=start_server([sys.executable,'-m','streamlit','run',str(app),'--server.address=127.0.0.1',f'--server.port={port}',
        '--server.headless=true','--server.fileWatcherType=none','--browser.gatherUsageStats=false'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                urlopen(f'http://127.0.0.1:{port}/_stcore/health',timeout=1)
                break
            except OSError:
                time.sleep(.1)
        with browser_session() as runner:
            browser=runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'),args=['--no-sandbox'])
            page=browser.new_page(viewport={'width':1440,'height':1000})
            page.set_default_timeout(15000)
            open_app(page,f'http://127.0.0.1:{port}')
            yield page,workspace
            browser.close()
    finally:
        process.terminate()
        process.wait(timeout=10)


def choose(page, label, option):
    page.get_by_role('combobox',name=label,exact=True).click()
    target = page.get_by_role('option',name=option,exact=True)
    if target.get_attribute('aria-selected') == 'true':
        target.click()
        settle(page)
    else:
        page.streamlit_reruns.click(page,target)



def flatten_checked(page):
    return page.get_by_role('checkbox', name='Flatten groups', exact=True).is_checked()


def flatten_groups(page, enabled=True):
    if flatten_checked(page) != enabled:
        page.streamlit_reruns.click(page, page.get_by_text('Flatten groups', exact=True))
    settle(page)


@pytest.mark.parametrize(('category_page', 'category_app'), [('mixed-exposure', 'hold-category-render')], indirect=True)
def test_scope_change_replaces_allocation_metrics_during_render(category_page):
    from test_ux_browser import click_slice

    page, workspace = category_page
    metrics = page.get_by_test_id('stMetric')
    share = metrics.filter(has=page.get_by_text('Portfolio share', exact=True))
    for scope, outgoing, expected_share in [('Category', 'Portfolio', '40.0%'), ('Portfolio', 'Category', '100.0%')]:
        gate = workspace / f'hold-{scope}'
        gate.touch()
        try:
            if scope == 'Category':
                click_slice(page, 'Example chips')
            else:
                page.get_by_role('button', name='Portfolio', exact=True).click()
            page.get_by_text(f'Holding {scope} render', exact=True).wait_for()
            playwright.expect(page.get_by_text(scope + ' leverage · net', exact=True)).to_be_visible()
            playwright.expect(share.filter(has_text=expected_share)).to_be_visible()
            assert share.filter(visible=True).count() == 1
            assert not page.get_by_text(outgoing + ' leverage · net', exact=True).is_visible()
        finally:
            gate.unlink(missing_ok=True)
        settle(page)
        chart = page.locator('.js-plotly-plot')
        assert chart.evaluate('plot => plot.data[0].labels[0]') == ('Example chips' if scope == 'Category' else 'Portfolio')


@pytest.mark.parametrize('category_page, add_first', [('no-order', True), ('full-order', False)], indirect=['category_page'])
def test_keep_only_top_buy_priority_in_editor(category_page, add_first):
    from portfolio_app.portfolio.allocation import load_allocation

    page, workspace = category_page
    select_tab(page, 'Rebalance')
    select_tab(page, 'Targets')
    choose(page, 'Allocation category', 'Example sleeve › Example chips')
    save = page.get_by_role('button', name='Save priorities', exact=True)
    save.wait_for()
    settle_layout(page)
    canvas = page.get_by_test_id('stDataFrame').last.locator('canvas').first
    canvas.scroll_into_view_if_needed()
    bounds = canvas.bounding_box()
    x = bounds['x'] + bounds['width'] * .65
    if add_first:
        page.mouse.dblclick(x, bounds['y'] + 48)
        field = page.locator('[id^="gdg-overlay-"]').locator('input,textarea').first
        field.fill('1')
        field.press('Enter')
    else:
        page.mouse.click(x, bounds['y'] + 82)
        playwright.expect(canvas).to_be_focused()
        page.keyboard.press('Delete')
    settle(page)
    page.streamlit_reruns.click(page, save)
    playwright.expect(page.get_by_text('Priorities saved.', exact=True)).to_be_visible()
    saved = load_allocation(workspace/'allocation.yaml').buckets[1]
    assert saved.buy_priority == ('p1',)
    assert saved.sell_priority == ('p2', 'p1')


def test_flat_category_navigation_and_planning(category_page):
    page,directory=category_page
    choose(page,'Category','Example sleeve')
    table=page.get_by_role('table',name='Allocation',exact=True)
    playwright.expect(table).to_contain_text('Example chips')
    chart_before = page.locator('.js-plotly-plot').first.evaluate('el => JSON.stringify(el.data[0])')
    flatten_groups(page)
    assert page.locator('.js-plotly-plot').first.evaluate('el => JSON.stringify(el.data[0])') == chart_before
    playwright.expect(table).to_contain_text('Invented investment 0')
    playwright.expect(table).to_contain_text('Invented investment 1')
    playwright.expect(table).to_contain_text('Invented investment 2')
    assert table.locator('tbody tr').count()==3
    # Flattening is a secondary table option; the chart retains its hierarchy.
    labels=page.locator('.js-plotly-plot').first.evaluate('el => Array.from(el.data[0].labels)')
    assert 'Example chips' in labels
    assert page.get_by_role('radiogroup',name='Allocation view',exact=True).count() == 0
    assert 'Invented investment 2' in labels
    assert 'Invented investment 0' not in labels and 'Invented investment 1' not in labels
    choose(page,'Category','Example sleeve › Example chips')
    assert table.locator('tbody tr').count()==2
    page.streamlit_reruns.click(page,page.get_by_role('button',name='Up one level',exact=True))
    assert table.locator('tbody tr').count()==3
    select_tab(page,'Rebalance')
    select_tab(page,'Targets')
    choose(page,'Allocation category','Example sleeve')
    playwright.expect(page.get_by_text('100% assigned',exact=True)).to_be_visible()
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Buy and sell priorities · Example chips'))
    playwright.expect(page.get_by_role('button', name='Save priorities')).to_be_visible()
    playwright.expect(page.get_by_role('combobox', name='Allocation category')).to_have_value('Example sleeve › Example chips')
    select_tab(page,'Plan')
    page.streamlit_reruns.click(page,page.get_by_role('button',name='Calculate plan',exact=True))
    playwright.expect(page.get_by_role('heading',name='Contribution breakdown',exact=True)).to_be_visible()
    choose(page,'Invest in','Example sleeve')
    page.get_by_text('Rebalance holdings', exact=True).click()
    for mode in ('Fewest trades (buys and sells)','Minimum new money (no sells)'):
        choose(page,'Rebalancing mode',mode)
        page.streamlit_reruns.click(page,page.get_by_role('button',name='Calculate plan',exact=True))
        playwright.expect(page.get_by_role('heading',name='Suggested trades',exact=True)).to_be_visible()
        page.get_by_role('button', name='View impact', exact=True).click()
        dialog = page.get_by_role('dialog', name='Portfolio impact')
        playwright.expect(dialog.get_by_role('combobox', name='Share of')).to_have_value('Example sleeve')
        playwright.expect(dialog.get_by_role('rowheader', name='Example chips')).to_be_visible()
        page.keyboard.press('Escape')
        playwright.expect(dialog).to_have_count(0)
        playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
    select_tab(page,'Overview')
    assert flatten_checked(page)
    page.set_viewport_size({'width':720,'height':1000})
    settle(page)
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
    open_app(page,page.url)
    assert flatten_checked(page)


def test_expandable_allocation_keeps_chart_scope_and_opens_holdings(category_page):
    page, _ = category_page
    table = page.get_by_role('table', name='Allocation', exact=True)
    assert table.locator('tbody tr').count() == 1
    chart_before = page.locator('.js-plotly-plot').first.evaluate('el => Array.from(el.data[0].ids)')
    table.get_by_role('button', name='Expand Example sleeve', exact=True).click()
    assert table.locator('tbody tr').count() == 3
    group = table.get_by_role('button', name='Expand Example chips', exact=True)
    group.focus()
    group.press('Enter')
    assert table.locator('tbody tr').count() == 5
    child = table.locator('tr[data-position-id="position:p1"]')
    assert child.locator('td').nth(2).inner_text() == '20.00'
    assert child.locator('td').nth(3).inner_text() == '—'
    assert child.locator('.hierarchy-label').evaluate('el => getComputedStyle(el).paddingLeft') == '40px'
    assert page.locator('.js-plotly-plot').first.evaluate('el => Array.from(el.data[0].ids)') == chart_before
    # Sorting only siblings keeps descendants adjacent to their group.
    table.get_by_role('button', name='Category', exact=False).first.click()
    ids = table.locator('tbody tr').evaluate_all('rows => rows.map(row => row.dataset.positionId)')
    assert ids.index('position:p1') == ids.index('category:group') + 1
    assert ids.index('position:p2') == ids.index('category:group') + 2
    table.get_by_role('button', name='Collapse Example chips', exact=True).click()
    assert table.locator('tbody tr').count() == 3
    page.set_viewport_size({'width':720,'height':1000})
    table.get_by_role('button', name='Expand Example chips', exact=True).click()
    playwright.expect(table.get_by_role('button', name='Collapse Example chips')).to_have_attribute('aria-expanded', 'true')
    page.streamlit_reruns.click(page, child)
    playwright.expect(page.get_by_role('dialog')).to_contain_text('Invented investment 0')
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


@pytest.mark.parametrize('category_page', ['mixed-exposure'], indirect=True)
def test_mixed_market_exposure_overview_targets_and_planning(category_page):
    page, _ = category_page
    choose(page,'Category','Example sleeve')
    table = page.get_by_role('table',name='Market exposure',exact=True)
    assert table.locator('tbody tr').count() == 2
    table.get_by_role('button',name='Expand Example chips',exact=True).click()
    assert table.locator('tbody tr').count() == 4
    direct = table.locator('tr[data-position-id="position:p3"]')
    assert direct.locator('td').nth(3).inner_text() == '50.00'
    assert table.locator('tr[data-position-id="position:p1"] td').nth(3).inner_text() == '—'
    flatten_groups(page)
    assert table.locator('tbody tr').count() == 3
    # Flat exposure keeps the explicit sibling target, without distributing the group target.
    assert table.locator('tr[data-position-id="position:p3"] td').nth(3).inner_text() == '50.00'
    page.streamlit_reruns.click(page,page.get_by_role('radio',name='Capital allocation',exact=True))
    playwright.expect(page.get_by_role('table',name='Allocation',exact=True)).to_be_visible()
    select_tab(page,'Rebalance')
    select_tab(page,'Targets')
    target_view = page.get_by_role('radio',name='Exposure mix',exact=True)
    if not target_view.is_checked():
        page.streamlit_reruns.click(page,target_view)
    choose(page,'Target hierarchy','Example sleeve')
    page.get_by_role('button',name='Edit targets',exact=True).click()
    dialog = page.get_by_role('dialog')
    playwright.expect(dialog.get_by_text('Example sleeve',exact=True)).to_be_visible()
    playwright.expect(dialog.get_by_text('100% assigned',exact=True)).to_be_visible()
    dialog.get_by_role('button',name='Save',exact=True).click()
    playwright.expect(dialog).to_have_count(0)
    select_tab(page,'Plan')
    for name in ('Invented investment 0','Invented investment 1','Invented investment 2'):
        page.get_by_role('combobox',name='Permitted instruments',exact=True).click()
        page.streamlit_reruns.click(page,page.get_by_role('option',name=name,exact=True))
    page.keyboard.press('Escape')
    page.streamlit_reruns.click(page,page.get_by_text('Allow funded-asset sales',exact=True))
    page.streamlit_reruns.click(page,page.get_by_role('button',name='Calculate exposure plan',exact=True))
    playwright.expect(page.get_by_role('heading',name='Suggested exposure trades',exact=True)).to_be_visible()
    playwright.expect(page.get_by_text('Targets reached within EUR 0.01.',exact=True)).to_be_visible()
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


@pytest.mark.parametrize('category_page', ['legacy'], indirect=True)
def test_create_category_and_return_to_flat_view(category_page):
    page,directory = category_page
    select_tab(page,'Rebalance')
    select_tab(page,'Targets')
    choose(page, 'Allocation category', 'Example sleeve')
    page.get_by_role('button', name='Create category from selection', exact=True).click()
    settle_layout(page)
    panel = page.get_by_test_id('stPopoverBody')
    for label in ('Invented investment 0 · Account 0', 'Invented investment 1 · Account 1'):
        panel.get_by_role('combobox',name='Investments to combine',exact=True).click()
        page.streamlit_reruns.click(page,page.get_by_role('option',name=label,exact=True))
    page.keyboard.press('Escape')
    page.streamlit_reruns.commit_text(page,panel.get_by_role('textbox',name='New category name',exact=True),'Invented combined')
    playwright.expect(panel.get_by_role('spinbutton',name='Combined target (% of parent)',exact=True)).to_have_value('50.00')
    page.streamlit_reruns.click(page,panel.get_by_role('button',name='Create category',exact=True))
    playwright.expect(page.get_by_role('button', name='Save priorities')).to_be_visible()
    from portfolio_app.portfolio.allocation import load_allocation
    config = load_allocation(directory/'allocation.yaml')
    assert any(b.name == 'Invented combined' and b.allocation_mode == 'flexible' for b in config.buckets)
    select_tab(page,'Overview')
    choose(page,'Category','Example sleeve')
    table = page.get_by_role('table',name='Allocation',exact=True)
    playwright.expect(table).to_contain_text('Invented combined')
    assert table.locator('tbody tr').count() == 2
    flatten_groups(page)
    assert table.locator('tbody tr').count() == 3
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


@pytest.mark.parametrize(('category_page', 'category_app'), [
    pytest.param('mixed-exposure', 'stagger-target-tabs', id='mixed-exposure'),
], indirect=True)
def test_context_target_dialog_navigation_and_save(category_page):
    from portfolio_app.exposure.exposure_targets import load_exposure_targets
    from portfolio_app.portfolio.allocation import load_allocation
    page, workspace = category_page
    choose(page,'Category','Example sleeve')
    before = (workspace/'exposure-targets.json').read_bytes()
    page.get_by_role('button',name='Edit targets',exact=True).click()
    dialog = page.get_by_role('dialog')
    dialog.wait_for()
    playwright.expect(dialog.get_by_text('Example sleeve', exact=True)).to_have_count(1)
    playwright.expect(dialog.get_by_text('100% assigned', exact=True)).to_have_count(1)
    assert dialog.get_by_role('combobox').count() == 0
    dialog.get_by_role('button',name='Cancel',exact=True).click()
    dialog.wait_for(state='hidden')
    settle(page)
    assert (workspace/'exposure-targets.json').read_bytes() == before
    page.get_by_role('button', name='Edit targets', exact=True).click()
    canvas = dialog.get_by_test_id('stDataFrame').locator('canvas').first
    canvas.scroll_into_view_if_needed()
    bounds = canvas.bounding_box()
    x = bounds['x'] + bounds['width'] - 45
    field = page.locator('[id^="gdg-overlay-"]').locator('input,textarea').first
    page.mouse.dblclick(x, bounds['y'] + 48)
    field.fill('45')
    field.press('Enter')
    playwright.expect(dialog.get_by_text('95% assigned', exact=False)).to_be_visible()
    page.mouse.dblclick(x, bounds['y'] + 82)
    field.fill('55')
    dialog.get_by_role('button', name='Save', exact=True).click()
    playwright.expect(dialog).to_have_count(0)
    saved = load_exposure_targets(workspace, load_allocation(workspace/'allocation.yaml'))[0]
    assert saved.composition['group'] == .45 and saved.members['sleeve']['p3'] == .55
    choose(page,'Category','Portfolio')
    page.get_by_role('button',name='Edit targets',exact=True).click()
    dialog.wait_for()
    multiple = dialog.get_by_role('spinbutton',name='Total exposure (× net equity)',exact=True)
    multiple.fill('1.25')
    multiple.press('Enter')
    settle(page)
    dialog.get_by_role('button',name='Save',exact=True).click()
    dialog.wait_for(state='hidden')
    settle(page)
    assert load_exposure_targets(workspace,load_allocation(workspace/'allocation.yaml'))[0].multiple == 1.25
    page.get_by_role('button',name='Edit targets',exact=True).click()
    dialog.wait_for()
    gate = workspace / 'hold-target-tabs'
    gate.touch()
    main_tabs = page.locator('.st-key-main_tabs').get_by_role('tablist').first
    try:
        dialog.get_by_role('button',name='Manage targets',exact=True).click()
        playwright.expect(main_tabs.get_by_role('tab')).to_have_count(1)
        playwright.expect(main_tabs.get_by_role('tab', name='Overview', exact=True)).to_be_visible()
    finally:
        gate.unlink()
    dialog.wait_for(state='hidden')
    playwright.expect(main_tabs.get_by_role('tab', name='Rebalance', exact=True)).to_have_attribute('aria-selected', 'true')
    playwright.expect(page.get_by_role('combobox', name='Target hierarchy', exact=True)).to_be_visible()
    choose(page,'Target hierarchy','Example sleeve')
    page.get_by_role('button',name='Edit targets',exact=True).click()
    canvas = dialog.get_by_test_id('stDataFrame').locator('canvas').first
    canvas.scroll_into_view_if_needed()
    bounds = canvas.bounding_box()
    x = bounds['x'] + bounds['width'] - 45
    # The saved 55% member now sorts ahead of the 45% category.
    page.mouse.dblclick(x, bounds['y'] + 82)
    playwright.expect(field).to_have_value('45')
    field.fill('60')
    field.press('Enter')
    playwright.expect(dialog.get_by_text('115% assigned', exact=False)).to_be_visible()
    page.mouse.dblclick(x,bounds['y'] + 48)
    field.fill('40')
    dialog.get_by_role('button',name='Save',exact=True).click()
    playwright.expect(dialog).to_have_count(0)
    saved = load_exposure_targets(workspace,load_allocation(workspace/'allocation.yaml'))[0]
    assert saved.composition['group'] == .6 and saved.members['sleeve']['p3'] == .4
    assert not page.get_by_test_id('stException').count()


def test_parent_chart_toggle_persists_and_preserves_selected_group(category_page):
    page, workspace = category_page
    select_tab(page, 'Rebalance')
    select_tab(page, 'Targets')
    choose(page, 'Allocation category', 'Example sleeve › Example chips')
    page.get_by_text('Category settings', exact=True).click()
    toggle = page.get_by_text('Show members individually in parent charts', exact=True)
    page.streamlit_reruns.click(page, toggle)
    select_tab(page, 'Overview')
    chart = page.locator('.js-plotly-plot').first
    for scope in ('Portfolio', 'Example sleeve', 'Example sleeve › Example chips'):
        choose(page, 'Category', scope)
        labels = chart.evaluate('el => Array.from(el.data[0].labels)')
        assert 'Invented investment 0' in labels and 'Invented investment 1' in labels
        assert ('Example chips' in labels) == scope.endswith('Example chips')
    choose(page, 'Category', 'Portfolio')
    from test_ux_browser import click_slice
    chart.get_by_role('button', name='Fullscreen', exact=True).click()
    playwright.expect(chart.get_by_role('button', name='Close fullscreen', exact=True)).to_be_visible()
    click_slice(page, 'Invented investment 0')
    page.wait_for_function("document.querySelector('.js-plotly-plot')?.data[0]?.labels[0] === 'Example chips'")
    click_slice(page, 'Invented investment 0')
    playwright.expect(page.get_by_role('dialog')).to_contain_text('Invented investment 0')
    from portfolio_app.portfolio.allocation import load_allocation
    assert load_allocation(workspace / 'allocation.yaml').buckets[1].show_chart_members


def test_overview_priority_and_chart_shortcuts(category_page):
    page, workspace = category_page
    choose(page, 'Category', 'Example sleeve › Example chips')
    page.set_viewport_size({'width': 480, 'height': 850})
    for name in ('Buy and sell priorities', 'Category settings'):
        action = page.get_by_role('button', name=name, exact=True)
        action.focus()
        action.press('Enter')
        save = page.get_by_role('button', name='Save priorities', exact=True)
        playwright.expect(save).to_be_visible()
        settle_layout(page)
        playwright.expect(page.get_by_role('combobox', name='Allocation category')).to_have_value('Example sleeve › Example chips')
        assert save.bounding_box()['x'] + save.bounding_box()['width'] <= 480
        if name == 'Category settings':
            playwright.expect(page.get_by_text('Show members individually in parent charts', exact=True)).to_be_visible()
        else:
            page.get_by_role('button', name='Edit parent split').click()
            dialog = page.get_by_role('dialog')
            playwright.expect(dialog.get_by_text('Example sleeve', exact=True)).to_be_visible()
            page.keyboard.press('Escape')
            playwright.expect(dialog).to_have_count(0)
            playwright.expect(save).to_be_visible()
        select_tab(page, 'Overview')


@pytest.mark.parametrize('category_page', ['no-order'], indirect=True)
def test_missing_priority_opens_the_group_from_plan(category_page):
    page, workspace = category_page
    original = (workspace/'allocation.yaml').read_bytes()
    select_tab(page, 'Rebalance')
    select_tab(page, 'Targets')
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Manage categories'))
    select_tab(page, 'Plan')
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Calculate plan'))
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Set buy priority · Example chips'))
    playwright.expect(page.get_by_role('combobox', name='Allocation category')).to_have_value('Example sleeve › Example chips')
    playwright.expect(page.get_by_role('button', name='Save priorities')).to_be_visible()
    assert (workspace/'allocation.yaml').read_bytes() == original
