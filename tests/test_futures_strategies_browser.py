"""Synthetic keyboard and pointer navigation for the shared-capital row."""
from dataclasses import replace

import pytest

from browser_support import settle, select_tab
from portfolio_app.ledger.account_journal import load_journal, save_journal
from portfolio_app.ledger.futures_strategy import combine_investments
from test_futures_freshness_browser import futures_page, playwright  # noqa: F401
from test_futures_strategies import POOL, pair


def _allocation(page, name):
    selector = page.get_by_test_id('stRadio').filter(has_text='Futures allocation')
    return selector.locator('label').filter(has=selector.page.get_by_text(name, exact=True))


def test_strategy_expansion_is_separate_from_opening_details(futures_page, tmp_path):
    page, root, _, _ = futures_page
    fixture = tmp_path / 'pair'
    fixture.mkdir()
    _, journal = pair(fixture)
    _, revision = load_journal(root)
    save_journal(root, combine_investments(journal, replace(POOL, start='2026-01-02')), revision)
    page.reload()
    for tab in ('Overview', 'Positions'):
        if tab == 'Positions':
            select_tab(page, tab)
        table = page.get_by_role('table', name='Positions', exact=True)
        parent = table.locator('tr[data-position-id="strategy:pair"]')
        parent.wait_for()
        parent.locator('[data-group-toggle]').click()
        product = table.locator('tr[data-position-id="second"]')
        playwright.expect(product).to_be_visible()
        playwright.expect(product.locator('details')).to_have_count(0)
        exposure = table.get_by_role('columnheader', name='Exposure (EUR)', exact=True)
        if tab == 'Overview':
            playwright.expect(exposure).to_have_count(0)
            playwright.expect(product).to_contain_text('Contracts · -1')
        else:
            playwright.expect(exposure).to_be_visible()
        playwright.expect(page.get_by_role('dialog')).to_have_count(0)
        parent.focus()
        page.keyboard.press('Enter')
        dialog = page.get_by_role('dialog')
        playwright.expect(dialog.get_by_text('Strategy value', exact=True)).to_be_visible()
        product = dialog.get_by_role('table', name='Products').locator('tr[data-position-id="second"]')
        product.focus()
        page.keyboard.press('Enter')
        dialog.get_by_role('button', name='Back to Invented pair', exact=True).click()
        dialog.get_by_text('History', exact=True).click()
        playwright.expect(dialog.locator('.js-plotly-plot')).to_have_count(1)
        dialog.get_by_text('1M', exact=True).click()
        settle(page)
        playwright.expect(dialog.locator('.js-plotly-plot')).to_have_count(1)
        dialog.get_by_text('Performance', exact=True).click()
        playwright.expect(dialog.get_by_text('Custom', exact=True)).to_be_visible()
        playwright.expect(dialog.get_by_text('Cumulative TWR', exact=True)).to_be_visible()
        page.keyboard.press('Escape')
        dialog.wait_for(state='hidden')
        settle(page)
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_managed_product_settings_inside_strategy_details(futures_page, tmp_path):
    from portfolio_app.derivatives.strategy_policy import Band, Policy, Product, Reserve, load_policy, save_policy

    page, root, _, _ = futures_page
    fixture = tmp_path / 'managed'
    fixture.mkdir()
    _, journal = pair(fixture)
    journal = combine_investments(journal, replace(POOL, start='2026-01-02'))
    save_journal(root, journal, load_journal(root)[1])
    reserve = Reserve(POOL.id, (Band('2026-01-03', .2, .25, .3),),
                      tuple(Product(i, margin=100) for i in POOL.members))
    save_policy(root, Policy((reserve,), sizing='advisory'), None)
    page.reload()
    table = page.get_by_role('table', name='Positions', exact=True)
    table.locator('tr[data-position-id="strategy:pair"]').press('Enter')
    dialog = page.get_by_role('dialog')
    dialog.get_by_role('table', name='Products').locator('tr[data-position-id="second"]').press('Enter')
    edit_menu = dialog.get_by_test_id('stPopover').filter(has_text='Edit').get_by_role('button')
    settings = page.get_by_role('menuitem', name='Contract settings', exact=True)
    edit_menu.click()
    settings.click()
    target = dialog.get_by_role('spinbutton', name='Target contracts')
    target.fill('3')
    target.press('Enter')
    settle(page)
    dialog.get_by_role('button', name='Cancel', exact=True).click()
    edit_menu.click()
    settings.click()
    playwright.expect(target).to_have_value('')
    target.fill('-2')
    target.press('Enter')
    settle(page)
    dialog.get_by_role('button', name='Save contract').click()
    playwright.expect(edit_menu).to_be_visible()
    saved = load_policy(root)[0].reserve(POOL.id)
    assert saved.products == (reserve.products[0], replace(reserve.products[1], target=-2))
    assert load_journal(root)[0] == journal
    dialog.get_by_role('button', name='Back to Invented pair').click()
    page.keyboard.press('Escape')
    dialog.wait_for(state='hidden')
    select_tab(page, 'Rebalance')
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


@pytest.mark.parametrize('mode', ['dynamic', 'advisory'])
def test_combined_plan_roundtrip_and_return(futures_page, mode):
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy, save_policy, load_policy
    page, root, journal, _ = futures_page
    page.streamlit_reruns = page.reruns
    before = load_journal(root)[1]
    contract = Product(journal.investments[0].id, 1, 1500, 2, True)
    reserve = Reserve(contract.id, (Band('2026-01-03', .2, .25, .3),), (contract,))
    save_policy(root, Policy((reserve,), priority='target', sizing=mode), None)
    select_tab(page, 'Rebalance')
    contribution = page.get_by_role('spinbutton', name='Contribution (EUR)')
    contribution.fill('2500')
    contribution.press('Enter')
    settle(page)
    page.reruns.click(page, page.get_by_role('button', name='Calculate plan', exact=True))
    dialog = page.get_by_role('dialog')
    if mode == 'dynamic':
        playwright.expect(_allocation(page, 'Recommended')).to_have_count(0)
        playwright.expect(page.get_by_role('button', name='Use saved target')).to_be_enabled()
        playwright.expect(dialog).to_have_count(0)
        playwright.expect(page.get_by_text('Review futures allocation', exact=True)).to_have_count(0)
        trades = page.get_by_role('table', name='Futures trades', exact=True)
        playwright.expect(trades).to_have_count(1)
        revert = page.get_by_role('button', name='Use saved target', exact=True)
        heading = page.get_by_role('heading', name='Contribution breakdown', exact=True)
        title = page.get_by_role('heading', name='Futures trades', exact=True)
        assert title.bounding_box()['y'] < trades.bounding_box()['y']
        save = page.get_by_role('button', name='Save as target', exact=True)
        compare = page.get_by_role('button', name='Compare alternatives', exact=True)
        table = trades.bounding_box()
        for action in (save, revert, compare):
            box = action.bounding_box()
            assert table['y'] + table['height'] <= box['y'] < heading.bounding_box()['y']
        position = save.bounding_box()['x']
        page.reruns.click(page, revert)
        playwright.expect(save).to_be_disabled()
        assert save.bounding_box()['x'] == position
    else:
        playwright.expect(dialog.get_by_text('Purchase budget', exact=True)).to_be_visible()
        playwright.expect(dialog.get_by_text('Allocation details', exact=True)).to_have_count(0)
        playwright.expect(dialog.get_by_text('Contribution breakdown', exact=True)).to_have_count(0)
        playwright.expect(dialog.get_by_text('Portfolio impact', exact=True)).to_have_count(0)
        page.reruns.click(page, dialog.get_by_role('button', name='Keep target', exact=True))
    dialog.wait_for(state='hidden')
    trades = page.get_by_role('table', name='Futures trades', exact=True)
    heading = page.get_by_role('heading', name='Contribution breakdown', exact=True)
    assert trades.bounding_box()['y'] < heading.bounding_box()['y']
    assert load_policy(root)[0].reserves[0].products[0].target == 1
    page.reruns.click(page, page.get_by_role('button', name='Calculate plan', exact=True))
    playwright.expect(dialog).to_have_count(0)
    playwright.expect(page.get_by_text('Final leverage', exact=True)).to_be_visible()
    metric = page.get_by_test_id('stMetric').filter(has_text='Final leverage')
    playwright.expect(metric.get_by_test_id('stTooltipIcon')).to_be_visible()
    playwright.expect(page.get_by_test_id('stCaptionContainer').filter(has_text='Preferred leverage')).to_have_count(0)
    leverage = page.get_by_test_id('stMetric').filter(has_text='Final leverage').get_by_test_id('stMetricValue')
    if mode == 'dynamic':
        playwright.expect(page.get_by_role('button', name='Use saved target')).to_be_disabled()
        page.reruns.click(page, page.get_by_role('button', name='Compare alternatives'))
        playwright.expect(_allocation(dialog, 'Saved target').locator('input')).to_be_checked()
        page.reruns.click(page, _allocation(dialog, 'Recommended'))
        expected = dialog.get_by_test_id('stMetricValue').first.inner_text()
        page.reruns.click(page, dialog.get_by_role('button', name='Apply to plan'))
        dialog.wait_for(state='hidden')
        playwright.expect(leverage).to_have_text(expected)
        assert load_policy(root)[0].reserves[0].products[0].target == 1
    else:
        page.reruns.click(page, page.get_by_text('Review futures allocation', exact=True))
        expected = dialog.get_by_test_id('stMetricValue').first.inner_text()
    page.reruns.click(page, page.get_by_role('button', name='Save as target', exact=True))
    assert load_policy(root)[0].reserves[0].products[0].target != 1
    assert load_journal(root)[1] == before
    dialog.wait_for(state='hidden')
    for recalculate in (False, True):
        if recalculate:
            page.reruns.click(page, page.get_by_role('button', name='Calculate plan', exact=True))
        playwright.expect(leverage).to_have_text(expected)
        assert float(contribution.input_value().replace(',', '')) == 2500
        playwright.expect(page.get_by_text('Review futures allocation', exact=True)).to_have_count(0)
        playwright.expect(page.get_by_role('button', name='Save as target', disabled=False)).to_have_count(0)
        playwright.expect(dialog).to_have_count(0)
    select_tab(page, 'Overview')
    select_tab(page, 'Rebalance')
    playwright.expect(page.get_by_text('Final leverage', exact=True)).to_be_visible()
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


@pytest.mark.parametrize('mode', ['dynamic', 'advisory'])
def test_lower_collateral_survives_save_and_identical_calculation(futures_page, mode):
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy, save_policy, load_policy
    page, root, journal, _ = futures_page
    product = Product(journal.investments[0].id, target=2, margin=1500, eligible=True)
    reserve = Reserve(product.id, (Band('2026-01-03', .2, .25, .3),), (product,))
    save_policy(root, Policy((reserve,), priority='target', sizing=mode, lower=0, multiple=3.5, upper=4), None)
    select_tab(page, 'Rebalance')
    contribution = page.get_by_role('spinbutton', name='Contribution (EUR)')
    contribution.fill('5000')
    contribution.press('Enter')
    settle(page)
    calculate = page.get_by_role('button', name='Calculate plan', exact=True)
    page.reruns.click(page, calculate)
    leverage = page.get_by_test_id('stMetric').filter(has_text='Final leverage').get_by_test_id('stMetricValue')
    dialog = page.get_by_role('dialog')
    if mode == 'dynamic':
        first = leverage.inner_text()
        page.reruns.click(page, page.get_by_role('button', name='Compare alternatives'))
        playwright.expect(_allocation(dialog, 'Recommended').locator('input')).to_be_checked()
        page.reruns.click(page, _allocation(dialog, 'Lowest collateral'))
        expected = dialog.get_by_test_id('stMetricValue').first.inner_text()
        playwright.expect(leverage).to_have_text(first)
    else:
        playwright.expect(dialog.get_by_text('Closest leverage', exact=True)).to_be_visible()
        first = dialog.get_by_test_id('stMetricValue').first.inner_text()
        page.reruns.click(page, dialog.get_by_text('Lowest collateral', exact=True))
        expected = dialog.get_by_test_id('stMetricValue').first.inner_text()
    assert expected != first
    assert load_policy(root)[0].reserves[0].products[0].target == 2
    page.reruns.click(page, dialog.get_by_role('button', name='Save as target'))
    assert load_policy(root)[0].reserves[0].products[0].target == 0
    playwright.expect(leverage).to_have_text(expected)
    page.reruns.click(page, calculate)
    playwright.expect(leverage).to_have_text(expected)
    playwright.expect(page.get_by_role('button', name='Save as target', disabled=False)).to_have_count(0)
    contribution.fill('6000')
    contribution.press('Enter')
    playwright.expect(leverage).to_have_count(0)
    page.reruns.click(page, calculate)
    if mode == 'dynamic':
        playwright.expect(_allocation(page, 'Recommended')).to_have_count(0)
        playwright.expect(page.get_by_role('button', name='Use saved target')).to_be_enabled()
    else:
        playwright.expect(dialog).to_be_visible()
    assert load_policy(root)[0].reserves[0].products[0].target == 0


def test_manual_trades_precede_destinations(futures_page):
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy, save_policy
    page, root, journal, _ = futures_page
    product = Product(journal.investments[0].id, target=1, margin=1500)
    reserve = Reserve(product.id, (Band('2026-01-03', .2, .25, .3),), (product,))
    save_policy(root, Policy((reserve,), priority='target', sizing='manual'), None)
    select_tab(page, 'Rebalance')
    page.reruns.click(page, page.get_by_role('button', name='Calculate plan', exact=True))
    trades = page.get_by_role('table', name='Futures trades', exact=True)
    heading = page.get_by_role('heading', name='Contribution breakdown', exact=True)
    assert trades.bounding_box()['y'] < heading.bounding_box()['y']
    playwright.expect(page.get_by_role('button', name='Save as target')).to_have_count(0)


def test_release_in_a_short_window(futures_page):
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy, save_policy, load_policy
    page, root, journal, _ = futures_page
    page.set_viewport_size({'width': 1100, 'height': 660})
    product = Product(journal.investments[0].id, margin=500, eligible=True, lower=2, upper=2)
    reserve = Reserve(product.id, (Band('2026-01-03', .01, .02, .03),), (product,), release='upper')
    save_policy(root, Policy((reserve,), priority='release', sizing='dynamic'), None)
    original = load_policy(root)
    select_tab(page, 'Rebalance')
    page.reruns.click(page, page.get_by_role('button', name='Calculate plan', exact=True))
    released = page.get_by_text('Released collateral', exact=False).first
    playwright.expect(released).to_be_visible()
    allocated = page.get_by_text('Allocated', exact=True)
    assert released.bounding_box()['y'] > allocated.bounding_box()['y']
    playwright.expect(page.get_by_text('When does the recommendation change?', exact=True)).to_have_count(0)
    assert load_policy(root) == original
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_coverage_separates_strategies_and_opens_the_selected_contract(futures_page, tmp_path):
    from portfolio_app.derivatives.derivative_types import PriceObservation
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy, save_policy
    from portfolio_app.ledger.account_observations import bind_mark, save_observations
    from test_futures_strategies import FIRST

    page, root, _, _ = futures_page
    fixture = tmp_path / 'separate'
    fixture.mkdir()
    _, journal = pair(fixture)
    save_journal(root, journal, load_journal(root)[1])
    marks = {p.id: bind_mark(journal, p.id, PriceObservation(p.contract_id, '2026-01-03', price))
             for p, price in zip(journal.positions, (1050, 810))}
    save_observations(root, marks, {}, None)
    bands = (Band('2026-01-03', .2, .25, .3),)
    planned = Product('candidate', product='TEST', expiry='2027-06-18', target=1, mark=100,
                      margin=200, multiplier=10, bucket='one')
    save_policy(root, Policy((Reserve(FIRST, bands, (Product(FIRST, 1, 100), planned)),
                              Reserve('second', bands, (Product('second', margin=100),)))), None)
    page.reload()
    page.get_by_role('tab', name='Futures', exact=True).wait_for()
    select_tab(page, 'Futures')
    page.get_by_text('Collateral', exact=True).first.click()
    contracts = page.get_by_role('table', name='Strategy contracts', exact=True)
    collateral = page.get_by_role('table', name='Strategy collateral', exact=True)
    expect = playwright.expect
    expect(contracts).to_have_count(2)
    expect(collateral).to_have_count(2)
    panel = page.get_by_role('tabpanel', name='Futures', exact=True)
    expect(panel.get_by_role('separator')).to_have_count(1)
    expect(collateral.first).to_contain_text('Scenario')
    expect(collateral.first).to_contain_text('Current holdings')
    expect(collateral.first.get_by_role('cell', name='After trades')).to_have_count(1)
    expect(collateral.last.get_by_role('cell', name='After trades')).to_have_count(0)
    expect(contracts.first).to_contain_text('SYNTH · 2027-03-19')
    expect(contracts.last).to_contain_text('OTHER · 2027-03-19')
    expect(contracts.last).not_to_contain_text('SYNTH')
    dialog = page.get_by_role('dialog')
    contracts.first.locator('tr[data-position-id="candidate"]').click()
    expect(dialog).to_contain_text('Planning only')
    expect(dialog.get_by_role('button', name='Remove', exact=True)).to_be_visible()
    expect(dialog.get_by_role('spinbutton', name='Planning price')).to_have_value('100.0000')
    page.keyboard.press('Escape')
    dialog.wait_for(state='hidden')
    settle(page)
    contracts.last.locator('tr[data-position-id="second"]').press('Enter')
    expect(dialog.get_by_text('Other index', exact=True)).to_be_visible()
    expect(dialog.get_by_text('Trade', exact=True)).to_be_visible()
    settle(page)
    dialog.get_by_text('Edit', exact=True).click()
    page.get_by_role('menuitem', name='Contract settings').click()
    expect(dialog.get_by_role('button', name='Remove', exact=True)).to_have_count(0)
    settle(page)
    expect(dialog).to_contain_text('Target contracts')
    target = dialog.get_by_role('spinbutton', name='Target contracts')
    target.fill('2')
    target.press('Enter')
    settle(page)
    dialog.get_by_role('button', name='Save contract').click()
    dialog.wait_for(state='hidden')
    from portfolio_app.derivatives.strategy_policy import load_policy
    assert load_policy(root)[0].reserve('second').products[0].target == 2
    assert load_policy(root)[0].reserve(FIRST).products[-1] == planned
    expect(contracts.last).to_contain_text('OTHER')
    page.get_by_role('button', name='Edit futures targets').click()
    table = page.get_by_role('table', name='Contracts', exact=True)
    table.locator('tr[data-position-id="candidate"]').click()
    dialog.get_by_role('button', name='Remove', exact=True).click()
    dialog.get_by_role('button', name='Back', exact=True).click()
    dialog.get_by_role('button', name='Cancel', exact=True).click()
    dialog.wait_for(state='hidden')
    settle(page)
    table.locator('tr[data-position-id="candidate"]').click()
    dialog.get_by_role('button', name='Remove', exact=True).click()
    dialog.get_by_role('button', name='Remove planning contract').click()
    dialog.wait_for(state='hidden')
    expect(table).not_to_contain_text('TEST')
    assert load_policy(root)[0].reserve(FIRST).products == (Product(FIRST, 1, 100),)
    assert load_journal(root)[0] == journal
    expect(page.get_by_test_id('stException')).to_have_count(0)


def test_dynamic_fewest_trades_can_keep_holdings_instead_of_saved_target(futures_page):
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy, save_policy, load_policy
    page, root, journal, _ = futures_page
    product = Product(journal.investments[0].id, target=0, margin=1500, eligible=True, upper=2)
    reserve = Reserve(product.id, (Band('2026-01-03', .01, .02, .03),), (product,))
    policy = Policy((reserve,), priority='target', sizing='dynamic', lower=0, multiple=3.5, upper=9)
    save_policy(root, policy, None)
    before = load_journal(root)[1]
    select_tab(page, 'Rebalance')
    contribution = page.get_by_role('spinbutton', name='Contribution (EUR)')
    contribution.fill('5000')
    contribution.press('Enter')
    settle(page)
    page.reruns.click(page, page.get_by_role('button', name='Calculate plan', exact=True))
    leverage = page.get_by_test_id('stMetric').filter(has_text='Final leverage').get_by_test_id('stMetricValue')
    dialog = page.get_by_role('dialog')
    compare = page.get_by_role('button', name='Compare alternatives')
    first = leverage.inner_text()
    page.reruns.click(page, compare)
    fewest = _allocation(dialog, 'Fewest trades')
    playwright.expect(fewest.locator('..')).to_contain_text('No trades')
    recommended = _allocation(dialog, 'Recommended')
    playwright.expect(recommended.locator('..')).to_contain_text(first)
    page.reruns.click(page, fewest)
    playwright.expect(fewest.locator('input')).to_be_checked()
    expected = dialog.get_by_test_id('stMetricValue').first.inner_text()
    playwright.expect(fewest.locator('..')).to_contain_text(expected)
    assert expected != first
    page.keyboard.press('Escape')
    dialog.wait_for(state='hidden')
    playwright.expect(leverage).to_have_text(first)
    page.reruns.click(page, compare)
    playwright.expect(recommended.locator('input')).to_be_checked()
    page.reruns.click(page, fewest)
    page.reruns.click(page, dialog.get_by_role('button', name='Apply to plan'))
    dialog.wait_for(state='hidden')
    playwright.expect(leverage).to_have_text(expected)
    notice = page.get_by_text('No futures trades. The plan keeps your current contract quantities.')
    playwright.expect(notice).to_be_visible()
    title = page.get_by_role('heading', name='Futures trades', exact=True)
    assert title.bounding_box()['y'] < notice.bounding_box()['y'] < compare.bounding_box()['y']
    playwright.expect(page.get_by_role('table', name='Futures trades')).to_have_count(0)
    page.reruns.click(page, page.get_by_role('button', name='Calculate plan', exact=True))
    playwright.expect(leverage).to_have_text(expected)
    page.reruns.click(page, compare)
    playwright.expect(fewest.locator('input')).to_be_checked()
    page.reruns.click(page, recommended)
    page.reruns.click(page, dialog.get_by_role('button', name='Cancel', exact=True))
    dialog.wait_for(state='hidden')
    playwright.expect(leverage).to_have_text(expected)
    assert load_policy(root)[0] == policy
    assert load_journal(root)[1] == before


def _combined_plan(futures_page):
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy, save_policy, load_policy
    from portfolio_app.portfolio.allocation import Allocation, Bucket, save_allocation
    from portfolio_app.portfolio.positions import read_snapshot

    page, root, journal, _ = futures_page
    path = root/'holdings.csv'
    path.write_text(path.read_text().replace('quantity_unit\n', 'quantity_unit,bucket_id,within_bucket_target\n')
                    .replace('units\n', 'units,core,\n') +
                    'a,Example A,,50,equity,equity,100,EUR,2026-01-02,Example,units,core,.5\n'
                    'b,Example B,,50,equity,equity,100,EUR,2026-01-02,Example,units,core,.5\n'
                    'c,Example C,,100,equity,equity,100,EUR,2026-01-02,Example,units,extra,1\n')
    config = Allocation((Bucket('core', 'Core', target=.5), Bucket('extra', 'Satellites', target=.5)))
    save_allocation(root/'allocation.yaml', config, read_snapshot(path).holdings, None)
    product = Product(journal.investments[0].id, margin=500)
    reserve = Reserve(product.id, (Band('2026-01-03', .10, .12, .15),), (product,))
    save_policy(root, Policy((reserve,), priority='target'), None)
    original = load_policy(root), load_journal(root)[1]
    page.reload()
    select_tab(page, 'Rebalance')
    amount = page.get_by_role('spinbutton', name='Contribution (EUR)')
    amount.fill('10000')
    amount.press('Enter')
    settle(page)

    return page, root, original


def test_combined_plan_edits_use_the_category_tree_and_keep_collateral(futures_page):
    from portfolio_app.derivatives.strategy_policy import load_policy
    page, root, original = _combined_plan(futures_page)

    def click(name, within=page):
        page.reruns.click(page, within.get_by_role('button', name=name, exact=True))

    click('Calculate plan')
    table = page.get_by_role('table', name='Contribution breakdown')
    dialog = page.get_by_role('dialog')
    # Keeping cash adds a column. Compare the collateral amount independently.
    collateral = table.locator('tr[data-position-id^="collateral:"]').locator('td').nth(1)
    baseline = collateral.inner_text()
    leverage = page.get_by_test_id('stMetric').filter(has_text='Final leverage').get_by_test_id('stMetricValue')
    initial = leverage.inner_text()
    playwright.expect(page.get_by_role('button', name='Edit purchases', exact=True)).to_have_count(0)
    click('Edit split')
    playwright.expect(dialog.get_by_text('Portfolio', exact=True)).to_be_visible()
    page.keyboard.press('Escape')
    dialog.wait_for(state='hidden')
    click('Skip and redistribute · Satellites')
    playwright.expect(collateral).to_have_text(baseline, use_inner_text=True)
    playwright.expect(leverage).to_have_text(initial)
    click('Undo last skip')
    click('Edit split · Satellites')
    click('Skip and keep as cash', dialog)
    playwright.expect(leverage).not_to_have_text(initial)
    playwright.expect(collateral).to_have_text(baseline, use_inner_text=True)
    click('Undo last skip')
    playwright.expect(leverage).to_have_text(initial)
    click('Skip purchase · Example A')
    playwright.expect(collateral).to_have_text(baseline, use_inner_text=True)
    playwright.expect(leverage).to_have_text(initial)
    click('Undo last skip')
    click('Edit purchase · Example A')
    playwright.expect(dialog.get_by_text('Core', exact=True)).to_be_visible()
    playwright.expect(dialog.get_by_text('Satellites', exact=True)).to_have_count(0)
    field = dialog.get_by_role('spinbutton', name='Example A · Example (EUR)', exact=True)
    field.fill('100')
    click('Apply amounts', dialog)
    dialog.wait_for(state='hidden')
    playwright.expect(leverage).not_to_have_text(initial)
    playwright.expect(collateral).to_have_text(baseline, use_inner_text=True)
    click('View impact')
    playwright.expect(dialog.get_by_text('Total target collateral', exact=True)).to_be_visible()
    playwright.expect(dialog.get_by_test_id('stMetricValue').first).to_contain_text(leverage.inner_text())
    page.keyboard.press('Escape')
    dialog.wait_for(state='hidden')
    click('Edit split')
    click('Clear allocations', dialog)
    playwright.expect(collateral).to_have_text(baseline, use_inner_text=True)
    playwright.expect(table.locator('tr[data-position-id^="position:"]')).to_have_count(0)
    click('Calculate plan')
    playwright.expect(leverage).to_have_text(initial)
    assert (load_policy(root), load_journal(root)[1]) == original
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_edit_skip_and_restore_collateral_in_browser(futures_page):
    from portfolio_app.derivatives.strategy_policy import load_policy
    page, root, original = _combined_plan(futures_page)
    dialog = page.get_by_role('dialog')

    def click(label, within=page):
        page.reruns.click(page, within.get_by_role('button', name=label, exact=True))

    click('Calculate plan')
    table = page.get_by_role('table', name='Contribution breakdown')
    row = table.locator('tr[data-position-id^="collateral:"]')
    amount = row.locator('td').nth(1)
    original_amount = amount.inner_text()
    leverage = page.get_by_test_id('stMetric').filter(has_text='Final leverage').get_by_test_id('stMetricValue')
    original_leverage = leverage.inner_text()
    name = ' · Invented index investment'
    click('Edit collateral'+name)
    field = dialog.get_by_role('spinbutton', name='Collateral contribution (EUR)')
    assert float(field.input_value().replace(',', '')) == 4488
    field.fill('2000')
    click('Apply', dialog)
    dialog.wait_for(state='hidden')
    playwright.expect(amount).to_contain_text('2,000.00')
    playwright.expect(leverage).not_to_have_text(original_leverage)
    adjusted = leverage.inner_text()
    click('Calculate plan')
    playwright.expect(leverage).to_have_text(adjusted)
    click('Skip and redistribute'+name)
    playwright.expect(row).to_contain_text('Skipped')
    playwright.expect(leverage).not_to_have_text(adjusted)
    playwright.expect(page.get_by_text('Edit collateral to adjust this contribution.', exact=False)).to_be_visible()
    click('Undo last skip')
    playwright.expect(leverage).to_have_text(adjusted)
    click('Restore proposed amount'+name)
    playwright.expect(amount).to_have_text(original_amount)
    playwright.expect(leverage).to_have_text(original_leverage)
    click('Edit collateral'+name)
    field.fill('10000')
    click('Apply', dialog)
    dialog.wait_for(state='hidden')
    playwright.expect(amount).to_contain_text('10,000.00')
    playwright.expect(table.locator('tr[data-position-id^="category:"]')).to_have_count(0)
    click('Skip and redistribute'+name)
    playwright.expect(table.get_by_role('button', name='Skip and redistribute · Satellites')).to_be_visible()
    click('Undo'+name)
    playwright.expect(amount).to_contain_text('10,000.00')
    click('Edit collateral'+name)
    field.fill('1')
    click('Cancel', dialog)
    dialog.wait_for(state='hidden')
    playwright.expect(amount).to_contain_text('10,000.00')
    click('Edit collateral'+name)
    assert float(field.input_value().replace(',', '')) == 10000
    click('Cancel', dialog)
    dialog.wait_for(state='hidden')
    click('Restore proposed amount'+name)
    click('Skip and redistribute · Satellites')
    click('Edit collateral'+name)
    field.fill('10000')
    click('Apply', dialog)
    dialog.wait_for(state='hidden')
    click('Skip and redistribute'+name)
    playwright.expect(table.locator('tr[data-position-id="category:extra"]')).to_contain_text('Skipped')
    click('Undo last skip')
    playwright.expect(amount).to_contain_text('10,000.00')
    click('Restore proposed amount'+name)
    playwright.expect(table.locator('tr[data-position-id="category:extra"]')).to_contain_text('Skipped')
    assert (load_policy(root), load_journal(root)[1]) == original
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


@pytest.mark.parametrize('language,width', [('en', 1440), ('de', 390)])
def test_single_strategy_edit_performance_and_policy(futures_page, language, width):
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy, save_policy, load_policy
    from portfolio_app.ledger.security_history import CapitalAllocation
    from portfolio_app.localization import catalog, save_choice

    page, root, journal, _ = futures_page
    tr = catalog(language).gettext
    save_choice('language', language)
    from portfolio_app.ledger.account_journal import Event, append_events
    item = journal.investments[0]
    if language == 'de':
        journal = replace(journal, version=2, capital_history=(
            CapitalAllocation('start', item.id, '2026-01-02', item.allocated_capital),))
    journal = append_events(journal, (
        Event('first', '2026-01-02', 'settlement', position_id='p', price=1002),
        Event('latest', '2026-01-05', 'settlement', position_id='p', price=1003)))
    save_journal(root, journal, load_journal(root)[1])
    reserve = Reserve(item.id, (Band('2026-01-03', .2, .25, .3),), (Product(item.id, margin=500),))
    save_policy(root, Policy((reserve,), priority='target'), None)
    policy = load_policy(root)
    page.set_viewport_size(dict(width=width, height=920))
    page.reload()
    page.get_by_role('tab', name=tr('Futures'), exact=True).wait_for()
    select_tab(page, tr('Futures'))

    def click(text):
        page.get_by_text(tr(text), exact=True).filter(visible=True).first.click()
        settle(page)

    click('Performance')
    playwright.expect(page.get_by_text(tr('Since first trade'), exact=False)).to_be_visible()
    playwright.expect(page.get_by_text(tr('Latest available close'), exact=False)).to_be_visible()
    twr = page.get_by_test_id('stMetric').filter(has_text=tr('Cumulative TWR'))
    playwright.expect(twr).to_contain_text('%')
    assert load_journal(root)[0] == journal
    click('Edit strategy')
    name = page.get_by_role('textbox', name=tr('Strategy name'), exact=True)
    name.fill('Invented overlay')
    name.press('Enter')
    settle(page)
    click('Review strategy')
    assert load_journal(root)[0] == journal
    click('Save strategy')
    playwright.expect(page.get_by_role('combobox', name=tr('Futures strategy'), exact=True)).to_have_value('Invented overlay')
    saved = load_journal(root)[0]
    assert saved.active_strategies[0].name == 'Invented overlay'
    assert saved.investments == journal.investments and saved.events == journal.events
    playwright.expect(twr).to_contain_text('%')
    page.reload()
    row = page.locator(f'tr[data-position-id="{saved.active_strategies[0].id}"]').first
    playwright.expect(row).to_contain_text('Invented overlay')
    select_tab(page, tr('Positions'))
    playwright.expect(row).to_contain_text('Invented overlay')
    select_tab(page,tr('Rebalance'))
    select_tab(page,tr('Targets'))
    click('Futures targets')
    click('Collateral')
    click('Collateral policy history')
    playwright.expect(page.get_by_text(tr('Collateral policy history'), exact=True)).to_be_visible()
    assert load_policy(root) == policy
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_combined_plan_only_child_and_missing_sibling_navigation(futures_page):
    from portfolio_app.portfolio.allocation import Allocation, Bucket, allocation_content

    page, root, _ = _combined_plan(futures_page)
    path = root/'holdings.csv'
    path.write_text(path.read_text().replace('units,extra,1', 'units,funds,1'))
    allocation = root/'allocation.yaml'
    categories = (Bucket('core', 'Core', target=.5), Bucket('extra', 'Satellites', target=.5),
                  Bucket('funds', 'Fund selection', parent='extra'))
    allocation.write_text(allocation_content(Allocation(categories)))
    original = allocation.read_bytes()
    page.reload()
    select_tab(page, 'Rebalance')
    playwright.expect(page.get_by_text('100% of parent allocation assumed', exact=False)).to_be_visible()
    page.reruns.click(page, page.get_by_role('button', name='Calculate plan', exact=True))
    playwright.expect(page.get_by_role('table', name='Contribution breakdown')).to_be_visible()
    assert allocation.read_bytes() == original

    allocation.write_text(allocation_content(Allocation((*categories, Bucket('other', 'Other funds', parent='extra')))))
    original = allocation.read_bytes()
    page.reload()
    select_tab(page, 'Rebalance')
    page.reruns.click(page, page.get_by_role('button', name='Edit targets in Satellites', exact=True))
    dialog = page.get_by_role('dialog')
    playwright.expect(dialog).to_contain_text('Fund selection')
    playwright.expect(dialog).to_contain_text('Other funds')
    page.keyboard.press('Escape')
    dialog.wait_for(state='hidden')
    assert allocation.read_bytes() == original
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_add_product_to_single_strategy_in_futures(futures_page):
    from portfolio_app.ledger.account_journal import replay
    from portfolio_app.ledger.security_history import CapitalAllocation

    page, root, journal, _ = futures_page
    item = journal.investments[0]
    opening = CapitalAllocation('start', item.id, '2026-01-02', item.allocated_capital)
    journal = replace(journal, version=2, capital_history=(opening,))
    save_journal(root, journal, load_journal(root)[1])
    page.reload()
    select_tab(page, 'Futures')

    def click(name):
        page.reruns.click(page, page.get_by_role('button', name=name, exact=True))

    click('Add product')
    page.get_by_role('combobox', name='Futures product').click()
    page.get_by_role('option', name='FMWN · MSCI World EUR').click()
    settle(page)
    page.get_by_role('combobox', name='Exact contract maturity').click()
    page.get_by_role('option', name='2027-06-18').click()
    settle(page)
    price = page.get_by_role('textbox', name='Fill price')
    price.fill('1000')
    price.press('Enter')
    settle(page)
    click('Review changes')
    assert load_journal(root)[0] == journal
    click('Save reviewed changes')
    saved = load_journal(root)[0]
    strategy, = saved.active_strategies
    assert strategy.start == opening.date
    assert strategy.members == (item.id, saved.investments[1].id)
    assert replay(saved).cash == replay(journal).cash
    playwright.expect(page.get_by_role('combobox', name='Futures investment', exact=True)).to_have_value(
        saved.investments[1].name)
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_futures_dialog_header_period_and_action_return(futures_page):
    from portfolio_app.performance.history_observations import save_observations
    from test_futures_strategies import observations

    page, root, journal, _ = futures_page
    save_observations(root, observations([('2026-01-02', 1002, None),
        ('2026-02-02', 1005, None), ('2026-03-02', 1010, None)]), None)
    # Both tabs have this row. Wait for the Positions rerun before pressing Enter.
    page.reruns.click(page, page.get_by_role('tab', name='Positions', exact=True))
    page.locator('tr[data-position-id="investment:synthetic"]').press('Enter')
    dialog = page.get_by_role('dialog')
    header = dialog.locator('.st-key-position_detail_header')
    edit = header.get_by_text('Edit', exact=True)
    trade = header.get_by_text('Trade', exact=True)
    for control in (edit, trade):
        playwright.expect(control).to_be_visible()
    assert abs(edit.bounding_box()['y'] - trade.bounding_box()['y']) < 10
    dialog.get_by_text('Performance', exact=True).click()
    settle(page)
    gain = dialog.get_by_test_id('stMetric').filter(has_text='Period gain')
    playwright.expect(gain).to_contain_text('1,992.00')
    dialog.get_by_text('1M', exact=True).click()
    playwright.expect(gain).to_contain_text('1,000.00')
    dialog.get_by_text('Custom', exact=True).click()
    playwright.expect(dialog.get_by_text('Closing date', exact=True)).to_be_visible()
    dialog.get_by_text('Details', exact=True).click()
    playwright.expect(dialog.get_by_text('Realized P&L', exact=True)).to_be_visible()
    from browser_support import check_menu_hover
    trigger = header.locator('.st-key-futures_position_edit button')
    trigger.press('Enter')
    menu = page.get_by_role('menu')
    items = menu.get_by_role('menuitem')
    playwright.expect(items.first).to_be_focused()
    check_menu_hover(page, items.nth(1))
    page.keyboard.press('ArrowDown')
    playwright.expect(items.nth(1)).to_be_focused()
    page.keyboard.press('Escape')
    playwright.expect(menu).to_have_count(0)
    playwright.expect(trigger).to_be_focused()
    edit.click()
    page.get_by_role('menuitem', name='Strategy name & funding', exact=True).click()
    playwright.expect(dialog.get_by_role('textbox', name='Strategy name')).to_be_visible()
    header.get_by_role('button', name='Back to position').click()
    playwright.expect(dialog.get_by_text('Realized P&L', exact=True)).to_be_visible()
    viewport = page.viewport_size
    page.set_viewport_size({'width': 390, 'height': 844})
    trade.click()
    close = menu.get_by_role('menuitem', name='Close', exact=True)
    playwright.expect(close).to_be_visible()
    bounds = menu.bounding_box()
    assert abs(bounds['y'] + bounds['height'] - 844) < 2
    close.click()
    playwright.expect(menu).to_have_count(0)
    playwright.expect(header.locator('.st-key-futures_position_trade button')).to_be_focused()
    page.set_viewport_size(viewport)
    trade.click()
    page.get_by_role('menuitem', name='Roll contracts', exact=True).click()
    playwright.expect(header.get_by_role('button', name='Back to position')).to_be_visible()
    assert load_journal(root)[0] == journal
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
