"""Rendered planning and target editing with invented, offline inputs."""
import re
import time

import pytest
from browser_support import open_app, select_tab
from test_ux_browser import ux_page as _ux_page, playwright

ux_page = _ux_page


def settle(page):
    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")


def reload_planner(page):
    # The fixture files changed on disk. Wait for the new session's initial
    # render before sending the navigation action on its WebSocket.
    with page.expect_event('websocket', predicate=lambda socket: '/_stcore/stream' in socket.url):
        page.reload()
    page.streamlit_reruns.wait()
    select_tab(page, 'Rebalance')


@pytest.mark.parametrize('ux_page', ['planning_transitions'], indirect=True)
def test_planner_navigation_progress_and_local_actions(ux_page):
    page, directory = ux_page
    (directory / 'pause-valuation').touch()
    page.get_by_role('tab', name='Rebalance', exact=True).click()
    loading = page.get_by_role('status').filter(has_text='Opening Rebalance')
    try:
        playwright.expect(loading).to_be_visible()
    finally:
        (directory / 'release-valuation').touch()
    calculate = page.get_by_role('button', name='Calculate plan', exact=True)
    calculate.wait_for()
    settle(page)
    playwright.expect(loading).to_have_count(0)
    calls = directory / 'valuation-calls'
    before = calls.read_bytes()
    (directory / 'pause-source-check').touch()
    (directory / 'pause-solve').touch()
    calculate.click()
    status = page.get_by_role('status').filter(has_text='Calculating plan')
    try:
        playwright.expect(status).to_be_visible()
        playwright.expect(calculate).to_be_visible()
    finally:
        (directory / 'release-source-check').touch()
        (directory / 'release-solve').touch()
    edit = page.get_by_role('button', name='Edit split', exact=True)
    edit.click()
    dialog = page.get_by_role('dialog', name='Edit split')
    playwright.expect(dialog.get_by_role('radio', name='Enter amounts')).to_be_checked()
    playwright.expect(status).to_have_count(0)
    assert calls.read_bytes() == before
    page.keyboard.press('Escape')
    # A changed source still takes the full valuation path on Calculate.
    allocation = directory / 'allocation.yaml'
    allocation.write_text(allocation.read_text().replace('ETF core', 'Revised core'))
    page.get_by_role('button', name='Update plan', exact=True).click()
    tree = page.get_by_role('table', name='Contribution breakdown')
    playwright.expect(tree.get_by_text('Revised core', exact=True)).to_be_visible()
    assert len(calls.read_bytes()) > len(before)
    # A refresh with unchanged planning figures still opens the requested dialog.
    allocation.touch()
    page.get_by_role('button', name='View impact', exact=True).click()
    impact = page.get_by_role('dialog', name='Portfolio impact')
    playwright.expect(impact).to_be_visible()
    page.keyboard.press('Escape')
    playwright.expect(impact).to_have_count(0)
    edit.click()
    playwright.expect(dialog.get_by_role('button', name='Apply amounts')).to_be_visible()
    allocation.write_text(allocation.read_text().replace('Revised core', 'Latest core'))
    dialog.get_by_role('button', name='Apply amounts').click()
    playwright.expect(page.get_by_text('Portfolio inputs changed.', exact=False)).to_be_visible()
    playwright.expect(tree.get_by_text('Latest core', exact=True)).to_be_visible()


@pytest.mark.parametrize('ux_page', ['planning_transitions'], indirect=True)
def test_options_keep_results_and_solve_once_on_close(ux_page):
    page, directory = ux_page
    page.get_by_role('tab', name='Rebalance', exact=True).click()
    trigger = page.get_by_role('button', name='Trade rules', exact=True)
    field = page.get_by_role('spinbutton', name='Minimum purchase (EUR)', exact=True)
    calls = directory / 'solve-calls'
    page.streamlit_reruns.click(page, trigger)
    field.fill('40')
    field.press('Enter')
    page.keyboard.press('Escape')
    page.get_by_role('button', name='Calculate plan', exact=True).wait_for()
    settle(page)
    assert not calls.exists()
    page.get_by_role('button', name='Calculate plan', exact=True).click()
    metric = page.get_by_test_id('stMetric').filter(has=page.get_by_text('Unallocated', exact=True))
    playwright.expect(metric.get_by_test_id('stMetricValue')).to_have_text(re.compile(r'^\D*0[.]00$'))
    page.streamlit_reruns.click(page, trigger)
    field.fill('600')
    field.press('Enter')
    playwright.expect(page.get_by_text('Close to update the plan.', exact=True)).to_be_visible()
    field.fill('650')
    field.press('Enter')
    settle(page)
    playwright.expect(metric.get_by_test_id('stMetricValue')).to_have_text(re.compile(r'^\D*0[.]00$'))
    assert calls.read_text() == '1'
    page.keyboard.press('Escape')
    playwright.expect(metric).to_contain_text('500.00')
    assert calls.read_text() == '11'
    page.streamlit_reruns.click(page, trigger)
    field.focus()
    page.keyboard.press('Escape')
    playwright.expect(field).to_be_hidden()
    settle(page)
    assert calls.read_text() == '11'
    page.streamlit_reruns.click(page, trigger)
    field.fill('40')
    page.get_by_text('Contribution (EUR)', exact=True).click()
    playwright.expect(metric.get_by_test_id('stMetricValue')).to_have_text(re.compile(r'^\D*0[.]00$'))
    assert calls.read_text() == '111'
    # Switching engines while editing keeps the calculated tree until close.
    page.streamlit_reruns.click(page, trigger)
    page.get_by_text('Compare complete plans', exact=True).click()
    playwright.expect(page.get_by_text('Close to update the plan.', exact=True)).to_be_visible()
    playwright.expect(page.get_by_role('table', name='Contribution breakdown')).to_be_visible()
    page.keyboard.press('Escape')
    playwright.expect(page.get_by_role('heading', name='Suggested trades')).to_be_visible()
    page.streamlit_reruns.click(page, trigger)
    page.get_by_text('Compare complete plans', exact=True).click()
    playwright.expect(page.get_by_text('Close to update the plan.', exact=True)).to_be_visible()
    playwright.expect(page.get_by_role('heading', name='Suggested trades')).to_be_visible()
    page.keyboard.press('Escape')
    playwright.expect(page.get_by_role('table', name='Contribution breakdown')).to_be_visible()


def test_minimum_purchase_reopens_in_a_fresh_browser_session(ux_page):
    page, directory = ux_page
    from portfolio_app.workspace.display_preferences import load_preferences
    page.get_by_role('tab', name='Rebalance', exact=True).click()
    trigger = page.get_by_role('button', name='Trade rules', exact=True)
    page.streamlit_reruns.click(page, trigger)
    field = page.get_by_role('spinbutton', name='Minimum purchase (EUR)', exact=True)
    assert float(field.input_value()) == 25.
    field.fill('75.50')
    field.press('Enter')
    page.streamlit_reruns.click(page, page.get_by_text('Only buy existing positions', exact=True))
    assert float(field.input_value()) == 75.5
    assert load_preferences(directory).minimum_purchases == {'EUR': 75.5}
    fresh = page.context.browser.new_page()
    try:
        open_app(fresh, page.url)
        select_tab(fresh, 'Rebalance')
        fresh.get_by_role('button', name='Trade rules', exact=True).click()
        restored = fresh.get_by_role('spinbutton', name='Minimum purchase (EUR)', exact=True)
        playwright.expect(restored).to_have_value('75.50')
        fresh.get_by_text('Only buy existing positions', exact=True).click()
        settle(fresh)
        playwright.expect(restored).to_have_value('75.50')
    finally:
        fresh.close()


def test_closing_corrected_options_recovers_after_infeasible_purchase_rules(ux_page):
    page, _ = ux_page
    page.get_by_role('tab', name='Rebalance', exact=True).click()
    page.get_by_role('button', name='Calculate plan', exact=True).click()
    tree = page.get_by_role('table', name='Contribution breakdown')
    playwright.expect(tree).to_be_visible()
    trigger = page.get_by_role('button', name='Trade rules', exact=True)
    field = page.get_by_role('spinbutton', name='Minimum purchase (EUR)', exact=True)
    trigger.click()
    page.get_by_role('combobox', name='Selection intent').click()
    page.get_by_role('option', name='Buy every selected position').click()
    field.fill('600')
    field.press('Enter')
    playwright.expect(page.get_by_text('Close to update the plan.', exact=True)).to_be_visible()
    page.keyboard.press('Escape')
    error = page.get_by_text('The contribution or trade limit cannot cover every required purchase.', exact=True)
    playwright.expect(error).to_be_visible()
    trigger.click()
    field.fill('40')
    field.press('Enter')
    playwright.expect(error).to_be_visible()
    playwright.expect(page.get_by_text('Close to update the plan.', exact=True)).to_be_visible()
    page.keyboard.press('Escape')
    playwright.expect(tree).to_be_visible()
    playwright.expect(error).to_have_count(0)


def test_plan_controls_results_and_narrow_layout(ux_page):
    page, directory = ux_page
    page.get_by_role('tab', name='Rebalance', exact=True).click()
    page.get_by_role('button', name='Trade rules', exact=True).click()
    panel = page.get_by_test_id('stPopoverBody')
    playwright.expect(panel.get_by_text('Positions', exact=True)).to_be_visible()
    playwright.expect(panel.get_by_text('Purchase rules', exact=True)).to_be_visible()
    playwright.expect(panel.get_by_text('Tolerances & caps', exact=True)).to_be_visible()
    panel.get_by_text('Compare complete plans', exact=True).click()
    field = panel.get_by_role('spinbutton', name='Maximum trades', exact=True)
    field.fill('1')
    field.press('Enter')
    page.keyboard.press('Escape')
    page.get_by_role('button', name='Calculate plan', exact=True).click()
    playwright.expect(page.get_by_role('heading', name='Suggested trades', exact=True)).to_be_visible()
    playwright.expect(page.get_by_test_id('stMetric').filter(has=page.get_by_text('Trades', exact=True))).to_contain_text('1')
    playwright.expect(page.get_by_test_id('stRadio')).to_have_count(0)
    settle(page)
    page.get_by_role('table', name='Suggested trades', exact=True).wait_for()
    page.mouse.move(1000, 200)
    page.screenshot(path=str(directory / 'rebalance-plan.png'), full_page=True)
    page.get_by_role('button', name='View impact', exact=True).click()
    playwright.expect(page.get_by_role('combobox', name='Share of', exact=True)).to_be_visible()
    page.keyboard.press('Escape')
    page.get_by_text('Plan details', exact=True).click()
    playwright.expect(page.get_by_text('Category budgets', exact=True)).to_be_visible()
    page.get_by_role('combobox', name='Invest in', exact=True).click()
    page.streamlit_reruns.click(page, page.get_by_role('option', name='ETF core', exact=True))
    page.get_by_role('button', name='Calculate plan', exact=True).click()
    playwright.expect(page.get_by_role('table', name='Contribution breakdown')).to_be_visible()
    settle(page)
    page.set_viewport_size({'width': 700, 'height': 1000})
    playwright.expect(page.get_by_test_id('stSidebar')).to_have_count(0)
    page.mouse.move(680, 200)
    page.screenshot(path=str(directory / 'rebalance-plan-narrow.png'), full_page=True)
    button = page.get_by_role('button', name=re.compile('^(Calculate|Update) plan$'))
    button.scroll_into_view_if_needed()
    bounds = button.bounding_box()
    assert bounds['x'] + bounds['width'] <= 700
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


@pytest.mark.parametrize('ux_page', ['delayed_category_draft'], indirect=True)
def test_target_grid_add_discard_and_keyboard_edit(ux_page):
    page, directory = ux_page
    page.get_by_role('tab', name='Rebalance', exact=True).click()
    page.get_by_role('tab', name='Targets', exact=True).click()
    playwright.expect(page.get_by_role('combobox', name='Allocation category', exact=True)).to_be_visible()
    page.get_by_role('button', name='Manage categories', exact=True).click()
    structure = page.locator('.st-key-targets_maintenance')
    grids = structure.get_by_test_id('stDataFrame')
    playwright.expect(grids).to_have_count(1)
    settle(page)
    # Header plus two real category rows; no permanent insertion/padding rows.
    assert grids.first.bounding_box()['height'] < 130
    page.screenshot(path=str(directory / 'rebalance-targets.png'), full_page=True)
    page.get_by_role('button', name='Add category', exact=True).click()
    page.get_by_role('textbox', name='Category name', exact=True).fill('Invented future category')
    (directory / 'delay-category').touch()
    page.get_by_role('button', name='Add to draft', exact=True).click()
    # Submit Save while the add render is still pending, as a fast second click can.
    deadline = time.monotonic() + 10
    while not (directory / 'category-render-started').exists():
        assert time.monotonic() < deadline, 'The category editor did not start its rerun'
        time.sleep(.02)
    page.keyboard.press('Escape')
    assert 'Invented future category' not in (directory / 'allocation.yaml').read_text()
    try:
        page.get_by_role('button', name='Save categories', exact=True).click()
        playwright.expect(page.get_by_text('Categories saved.', exact=True)).to_be_visible()
    finally:
        (directory / 'release-category-render').touch()
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Back to targets'))
    playwright.expect(page.get_by_text('100% assigned · 1 missing',exact=True)).to_be_visible()
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Manage categories'))
    settle(page)
    assert 'Invented future category' in (directory / 'allocation.yaml').read_text()
    # Edit a real category name using the keyboard and discard that draft.
    canvas = grids.first.locator('canvas').first
    canvas.scroll_into_view_if_needed()
    bounds = canvas.bounding_box()
    page.mouse.dblclick(bounds['x'] + 80, bounds['y'] + 48)
    field = page.locator('[id^="gdg-overlay-"]').locator('textarea,input').first
    playwright.expect(field).to_be_focused()
    field.fill('Invented renamed category')
    field.press('Enter')
    settle(page)
    page.get_by_role('tab', name='Plan', exact=True).click()
    playwright.expect(page.get_by_role('button', name='Calculate plan', exact=True)).to_be_visible()
    page.get_by_role('tab', name='Targets', exact=True).click()
    playwright.expect(page.get_by_role('button', name='Back to targets', exact=True)).to_be_visible()
    playwright.expect(grids).to_be_visible()
    structure.get_by_role('button', name='Discard changes', exact=True).click()
    settle(page)
    assert 'Invented renamed category' not in (directory / 'allocation.yaml').read_text()
    page.set_viewport_size({'width': 700, 'height': 1000})
    playwright.expect(page.get_by_test_id('stSidebar')).to_have_count(0)
    page.screenshot(path=str(directory / 'rebalance-targets-narrow.png'), full_page=True)
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_invest_in_saved_category_from_overview_and_rebalance(ux_page):
    page, _ = ux_page
    category = page.get_by_role('combobox', name='Category', exact=True)
    category.click()
    page.get_by_role('option', name='ETF core', exact=True).click()
    page.get_by_role('button', name='Invest in this category', exact=True).click()
    playwright.expect(page.get_by_role('tab', name='Plan', exact=True)).to_have_attribute('aria-selected', 'true')
    playwright.expect(page.get_by_role('tab', name='Invest in a category', exact=True)).to_have_count(0)
    playwright.expect(page.get_by_role('combobox', name='Invest in', exact=True)).to_have_value('ETF core')
    page.get_by_role('button', name='Calculate plan', exact=True).click()
    tree = page.get_by_role('table', name='Contribution breakdown')
    playwright.expect(tree.locator('tbody tr')).to_have_count(3)
    tree.get_by_role('button', name='Collapse ETF core').click()
    playwright.expect(tree.locator('tbody tr')).to_have_count(1)
    tree.get_by_role('button', name='Expand ETF core').click()
    buy = tree.locator('tr[data-position-id^="position:"]').last
    position = buy.get_attribute('data-position-id')
    edit = buy.get_by_role('button', name=re.compile('^Edit purchase'))
    label = edit.get_attribute('aria-label').removeprefix('Edit purchase · ')
    assert label in ('Invented Global', 'Invented Regional')
    edit.click()
    editor = page.get_by_role('dialog', name='Edit split')
    field = editor.get_by_role('spinbutton').first
    playwright.expect(field).to_have_accessible_name(re.compile(re.escape(label)))
    proposed = float(field.input_value())
    field.fill('600')
    editor.get_by_role('button', name='Apply amounts').click()
    playwright.expect(editor.get_by_text('The split exceeds its budget', exact=False)).to_be_visible()
    playwright.expect(field).to_have_value('600.00')
    field.fill(str(proposed - 1))
    editor.get_by_role('button', name='Apply amounts').click()
    playwright.expect(editor).to_have_count(0)
    edited = tree.locator(f'tr[data-position-id="{position}"]')
    playwright.expect(edited).to_contain_text(f'{proposed - 1:,.2f}')
    edited.get_by_role('button', name=re.compile('^Skip purchase')).click()
    playwright.expect(tree.locator(f'tr[data-position-id="{position}"]')).to_have_count(0)
    playwright.expect(tree.locator('tr[data-position-id^="position:"]')).to_have_count(1)
    page.get_by_role('button', name='Undo last skip', exact=True).click()
    playwright.expect(tree.locator('tbody tr')).to_have_count(3)
    page.get_by_role('button', name='View impact').click()
    dialog = page.get_by_role('dialog', name='Portfolio impact')
    playwright.expect(dialog.get_by_text('Outside contribution', exact=True)).to_be_visible()
    scope = dialog.get_by_role('combobox', name='Share of')
    playwright.expect(scope).to_have_value('ETF core')
    playwright.expect(dialog.get_by_role('rowheader').first).to_contain_text('Invented')
    scope.click()
    page.get_by_role('option', name='Whole portfolio', exact=True).click()
    playwright.expect(dialog.get_by_text('Planned portfolio capital', exact=True)).to_be_visible()
    page.set_viewport_size({'width': 390, 'height': 850})
    impact = dialog.get_by_role('table')
    playwright.expect(impact).to_have_count(1)
    playwright.expect(impact).to_be_visible()
    assert impact.evaluate('(table) => table.getBoundingClientRect().right <= window.innerWidth')
    page.keyboard.press('Escape')
    page.get_by_role('button', name='View impact').click()
    playwright.expect(scope).to_have_value('ETF core')
    page.keyboard.press('Escape')
    playwright.expect(tree.locator('tbody tr')).to_have_count(3)
    playwright.expect(page.get_by_role('spinbutton', name='Contribution (EUR)')).to_be_visible()
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_contribution_sort_preserves_configured_category_order(ux_page):
    import yaml

    page, directory = ux_page
    path = directory / 'allocation.yaml'
    config = yaml.safe_load(path.read_text())
    config['buckets'].reverse()
    path.write_text(yaml.safe_dump(config))
    reload_planner(page)
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Calculate plan', exact=True))
    tree = page.get_by_role('table', name='Contribution breakdown')
    top = tree.locator('tbody tr[data-position-id^="category:"]')
    playwright.expect(top.first).to_have_attribute('data-position-id', 'category:active')
    amount = tree.get_by_role('columnheader', name=re.compile('To buy'))
    amount.get_by_role('button').click()
    playwright.expect(amount).to_have_attribute('aria-sort', 'ascending')
    playwright.expect(top.first).to_have_attribute('data-position-id', 'category:active')


def test_opening_mixed_category_shows_its_direct_purchases(ux_page):
    import yaml

    page, directory = ux_page
    path = directory / 'allocation.yaml'
    config = yaml.safe_load(path.read_text())
    config['buckets'].append(dict(id='sub', name='Regional', parent='core', target=.4))
    path.write_text(yaml.safe_dump(config))
    holdings = directory / 'holdings.csv'
    # Give the direct purchase a larger contribution than the nested category.
    holdings.write_text(holdings.read_text().replace('Second,core,0.4', 'Second,sub,1')
                        .replace('SYNTH-A,2,', 'SYNTH-A,1,'))
    reload_planner(page)
    page.get_by_role('combobox', name='Invest in', exact=True).click()
    page.streamlit_reruns.click(page, page.get_by_role('option', name='ETF core', exact=True))
    page.get_by_role('button', name='Calculate plan', exact=True).click()
    tree = page.get_by_role('table', name='Contribution breakdown')
    playwright.expect(tree.locator('tr[data-position-id="position:fund-a"]')).to_be_visible()
    playwright.expect(tree.locator('tbody tr')).to_have_count(4)
    amount = tree.get_by_role('columnheader', name=re.compile('To buy'))
    playwright.expect(amount).to_have_attribute('aria-sort', 'descending')
    rows = tree.locator('tbody tr')
    playwright.expect(rows.nth(1)).to_have_attribute('data-position-id', 'position:fund-a')
    amount.get_by_role('button').click()
    playwright.expect(amount).to_have_attribute('aria-sort', 'ascending')
    playwright.expect(rows.nth(1)).to_have_attribute('data-position-id', 'category:sub')
    playwright.expect(rows.nth(2)).to_have_attribute('data-position-id', 'position:fund-b')
    branch = tree.locator('tr[data-position-id="category:sub"]')
    for action in ('Edit split', 'Skip and redistribute'):
        button = branch.get_by_role('button', name=action+' · Regional', exact=True)
        button.focus()
        playwright.expect(branch.get_by_text(action, exact=True)).to_be_visible()
        playwright.expect(button.locator('svg')).to_be_visible()
    playwright.expect(tree.locator('tr[data-position-id="position:fund-b"]')).to_be_visible()
    branch.get_by_role('button', name='Collapse Regional').click()
    page.get_by_role('button', name='Trade rules', exact=True).click()
    page.keyboard.press('Escape')
    playwright.expect(branch.get_by_role('button', name='Expand Regional')).to_be_visible()


def test_budget_drilldown_and_manual_remainder(ux_page):
    page, directory = ux_page
    holdings = directory / 'holdings.csv'
    holdings.write_text(holdings.read_text().replace('First,active,1', 'First,active,'))
    initial = holdings.read_bytes()
    reload_planner(page)
    page.get_by_role('button', name='Calculate plan', exact=True).wait_for()
    settle(page)
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Calculate plan', exact=True))
    playwright.expect(page.get_by_role('heading', name='Contribution breakdown')).to_be_visible()
    metric = page.get_by_test_id('stMetric').filter(has=page.get_by_text('Unallocated', exact=True))
    playwright.expect(metric).to_contain_text('169.00')
    page.get_by_role('button', name='Edit split · Satellites', exact=True).click()
    dialog = page.get_by_role('dialog', name='Edit split')
    playwright.expect(dialog.get_by_role('radio', name='Enter amounts')).to_be_checked()
    entry = page.get_by_role('spinbutton', name='Invented Satellite · First (EUR)')
    entry.fill('100')
    entry.press('Enter')
    page.get_by_role('button', name='Apply amounts', exact=True).click()
    playwright.expect(metric).to_contain_text('69.00')
    playwright.expect(dialog).to_have_count(0)
    settle(page)
    page.get_by_role('button', name='Edit split · Satellites', exact=True).click()
    playwright.expect(entry).to_have_value('100.00')
    dialog.get_by_role('radio', name='Saved targets').click()
    playwright.expect(dialog.get_by_text('Incomplete target split', exact=True)).to_be_visible()
    page.keyboard.press('Escape')
    page.get_by_role('button', name='Edit split · Satellites', exact=True).click()
    playwright.expect(dialog.get_by_role('radio', name='Enter amounts')).to_be_checked()
    playwright.expect(entry).to_have_value('100.00')
    page.keyboard.press('Escape')
    page.set_viewport_size({'width': 700, 'height': 950})
    field = page.get_by_role('spinbutton', name='Contribution (EUR)', exact=True)
    field.fill('600')
    field.press('Enter')
    playwright.expect(metric).to_contain_text('199.00')
    playwright.expect(page.get_by_role('heading', name='Contribution breakdown')).to_be_visible()
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
    assert holdings.read_bytes() == initial


def test_skip_controls_redistribute_keep_and_undo_in_browser(ux_page):
    page, _ = ux_page
    page.get_by_role('tab', name='Rebalance', exact=True).click()
    page.get_by_role('button', name='Calculate plan', exact=True).click()
    skip = page.get_by_role('button', name='Skip and redistribute · Satellites', exact=True)
    remaining = page.get_by_test_id('stMetric').filter(has=page.get_by_text('Unallocated', exact=True))
    playwright.expect(remaining).to_contain_text('0.00')
    original = remaining.inner_text()
    for action in ('Keep as cash', 'Redistribute to siblings'):
        if action == 'Keep as cash':
            page.get_by_role('button', name='Edit split · Satellites', exact=True).click()
            page.get_by_role('dialog').get_by_role('button', name='Skip and keep as cash').click()
        else:
            skip.click()
        undo = page.get_by_role('button', name='Undo last skip', exact=True)
        playwright.expect(undo).to_be_visible()
        page.keyboard.press('Escape')
        if action == 'Keep as cash':
            playwright.expect(remaining).not_to_have_text(original, use_inner_text=True)
        undo.click()
        playwright.expect(undo).to_have_count(0)
        playwright.expect(remaining).to_have_text(original, use_inner_text=True)
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_missing_nested_targets_link_to_the_affected_split(ux_page):
    import yaml

    page, directory = ux_page
    path = directory / 'allocation.yaml'
    config = yaml.safe_load(path.read_text())
    for row in config['buckets']:
        row['parent'] = 'parent'
    config['buckets'][0]['target'] = None
    config['buckets'].append(dict(id='parent', name='Invented group', target=1.))
    path.write_text(yaml.safe_dump(config))
    reload_planner(page)
    page.get_by_role('button', name='Calculate plan', exact=True).click()
    playwright.expect(page.get_by_role('heading', name='Contribution breakdown')).to_be_visible()
    page.get_by_role('button', name='Set targets · Invented group', exact=True).click()
    playwright.expect(page.get_by_text('30% assigned · 1 missing', exact=True)).to_be_visible()
    page.get_by_role('button', name='Edit targets', exact=True).click()
    dialog = page.get_by_role('dialog', name='Edit allocation targets')
    playwright.expect(dialog.get_by_text('Invented group', exact=True)).to_be_visible()
    dialog.get_by_role('button', name='Cancel', exact=True).click()
    playwright.expect(dialog).to_have_count(0)
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


@pytest.mark.parametrize('empty_config', [None, 'version: 2\nbuckets: []\n'])
def test_flat_portfolio_plan_links_to_position_targets(ux_page, empty_config):
    page, directory = ux_page
    categories = directory / 'allocation.yaml'
    if empty_config is None:
        categories.unlink()
    else:
        categories.write_text(empty_config)
    holdings = directory / 'holdings.csv'
    holdings.write_text(
        'position_key,id,name,ticker,shares,target_allocation\n'
        'fund-a,a,Invented First,SYNTH-A,2,1\n'
        'fund-b,b,Invented Second,SYNTH-B,1,\n')
    before = holdings.read_bytes()
    reload_planner(page)
    playwright.expect(page.get_by_test_id('stAlert').filter(has_text='Portfolio')).to_contain_text('Set a target for every held investment')
    page.get_by_role('button', name='Review targets', exact=True).click()
    page.get_by_role('button', name='Edit targets', exact=True).click()
    dialog = page.get_by_role('dialog', name='Edit allocation targets')
    playwright.expect(dialog.get_by_text('Portfolio', exact=True)).to_be_visible()
    playwright.expect(dialog.get_by_text('100% assigned · 1 missing', exact=True)).to_be_visible()
    dialog.get_by_role('button', name='Cancel', exact=True).click()
    playwright.expect(dialog).to_have_count(0)
    page.get_by_role('tab', name='Plan', exact=True).click()
    playwright.expect(page.get_by_role('button', name='Review targets', exact=True)).to_be_visible()
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
    assert holdings.read_bytes() == before
    assert (categories.read_text() if categories.exists() else None) == empty_config


def test_long_target_table_scrolls_with_the_page(ux_page):
    import yaml

    page, directory = ux_page
    path = directory / 'allocation.yaml'
    config = yaml.safe_load(path.read_text())
    config['buckets'].extend(dict(id=f'example-{i}', name=f'Example {i}', target=0.) for i in range(300))
    path.write_text(yaml.safe_dump(config))
    page.get_by_role('tab', name='Rebalance', exact=True).click()
    page.get_by_role('tab', name='Targets', exact=True).click()
    table = page.get_by_role('table', name='Category targets', exact=True)
    table.wait_for()
    settle(page)
    assert table.bounding_box()['height'] >= len(config['buckets']) * 35
    assert table.evaluate("""grid => [...grid.querySelectorAll('*')].every(el =>
        !['auto', 'scroll'].includes(getComputedStyle(el).overflowY)
        || el.clientHeight === 0 || el.scrollHeight <= el.clientHeight + 1)""")


@pytest.mark.parametrize('ux_page', ['planning_transitions'], indirect=True)
def test_editing_options_during_source_refresh_keeps_a_plan(ux_page):
    page, directory = ux_page
    page.get_by_role('tab', name='Rebalance', exact=True).click()
    page.get_by_role('button', name='Calculate plan', exact=True).click()
    tree = page.get_by_role('table', name='Contribution breakdown')
    playwright.expect(tree).to_be_visible()
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Trade rules', exact=True))
    config = directory / 'allocation.yaml'
    config.write_text(config.read_text().replace('ETF core', 'Revised core'))
    field = page.get_by_role('spinbutton', name='Minimum purchase (EUR)')
    field.fill('600')
    field.press('Enter')
    playwright.expect(tree.get_by_text('Revised core', exact=True)).to_be_visible()
    metric = page.get_by_test_id('stMetric').filter(has=page.get_by_text('Unallocated', exact=True))
    playwright.expect(metric.get_by_test_id('stMetricValue')).to_have_text(re.compile(r'^\D*0[.]00$'))
    page.keyboard.press('Escape')
    playwright.expect(metric).to_contain_text('500.00')
    playwright.expect(tree).to_be_visible()
    playwright.expect(page.get_by_text('Plan out of date', exact=True)).to_have_count(0)
    settle(page)
    assert not page.get_by_test_id('stException').count()


def test_empty_category_explains_block_after_trade_rules_close(ux_page):
    import yaml

    page, directory = ux_page
    path = directory / 'allocation.yaml'
    allocation = yaml.safe_load(path.read_text())
    allocation['buckets'].extend([
        dict(id='trial', name='Planned category', target=0),
        dict(id='trial-child', name='Planned investments', parent='trial', target=1),
    ])
    path.write_text(yaml.safe_dump(allocation))
    with (directory / 'holdings.csv').open('a') as holdings:
        holdings.write('planned,p,Invented planned purchase,,0,,EUR,First,trial-child,1\n')
    reload_planner(page)
    page.get_by_role('combobox', name='Invest in').click()
    page.streamlit_reruns.click(page, page.get_by_role('option', name='Planned category', exact=True))
    page.streamlit_reruns.click(page, page.get_by_text('Rebalance holdings', exact=True))
    rules = page.get_by_role('button', name='Trade rules', exact=True)
    rules.click()
    exclude = page.get_by_test_id('stPopoverBody').get_by_text('Exclude empty positions and redistribute targets')
    page.streamlit_reruns.click(page, exclude)
    page.keyboard.press('Escape')
    message = page.get_by_text('No eligible positions. Review targets, buy priorities and empty-position settings.')
    playwright.expect(message).to_be_visible()
    rules.click()
    page.streamlit_reruns.click(page, exclude)
    page.keyboard.press('Escape')
    playwright.expect(page.get_by_role('button', name='Calculate plan')).to_be_visible()


def test_single_purchase_is_visible_through_nested_groups(ux_page):
    import yaml

    page, directory = ux_page
    path = directory / 'allocation.yaml'
    config = yaml.safe_load(path.read_text())
    config['buckets'].extend([
        dict(id='regional', name='Regional', parent='active', target=1.),
        dict(id='local', name='Local stocks', parent='regional', target=1.),
    ])
    path.write_text(yaml.safe_dump(config))
    holdings = directory / 'holdings.csv'
    holdings.write_text(holdings.read_text().replace('First,active,1', 'First,local,1'))
    reload_planner(page)
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Calculate plan', exact=True))
    tree = page.get_by_role('table', name='Contribution breakdown')
    purchase = tree.locator('tr[data-position-id="position:stock-c"]')
    playwright.expect(purchase).to_be_visible()
    playwright.expect(purchase.get_by_role('button', name=re.compile('^Edit purchase'))).to_be_visible()
    for name in ('Satellites', 'Regional', 'Local stocks'):
        playwright.expect(tree.get_by_role('button', name='Collapse '+name)).to_be_visible()
    tree.get_by_role('button', name='Collapse Regional').click()
    playwright.expect(purchase).to_have_count(0)
    tree.get_by_role('button', name='Expand Regional').click()
    playwright.expect(purchase).to_be_visible()
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
