"""Analytics fits the refactored navigation; all screenshots use invented data."""
import pytest
from test_ux_browser import ux_page, playwright
from browser_support import choose_appearance, select_tab, settle


@pytest.mark.parametrize('named', [False, True])
def test_risk_keeps_holdings_without_a_named_account(ux_page, named):
    page, directory = ux_page
    holdings = directory / 'holdings.csv'
    # Include a real name equal to the fallback label for the blank account.
    holdings.write_text(holdings.read_text().replace(',First,', ',,').replace(
        ',Second,', ',Unassigned account,' if named else ',,'))
    page.set_viewport_size({'width': 390 if named else 1280, 'height': 850})
    page.reload()
    page.get_by_role('radio', name='Analytics', exact=True).click()
    button = page.get_by_role('button', name='Calculate risk')
    playwright.expect(button).to_be_visible()
    settle(page)
    button.press('Enter')
    chart = page.locator('.st-key-risk_correlations .js-plotly-plot')
    playwright.expect(chart).to_be_visible()
    settle(page)
    assert chart.evaluate('plot => plot.data[0].x.length') == 3
    controls = page.locator('.st-key-tour_risk_controls')
    account = controls.get_by_text('Unassigned account', exact=True)
    playwright.expect(account).to_be_visible()
    if named:
        playwright.expect(controls.get_by_text('Unassigned account (System option)', exact=True)).to_be_visible()
        named_account = account.locator('xpath=ancestor::button')
        named_account.press('Space')
        page.wait_for_function("document.querySelector('.st-key-risk_correlations .js-plotly-plot')?.data?.[0]?.x.length === 2")
        settle(page)
        assert chart.evaluate('plot => plot.layout.xaxis.ticktext') == ['Invented Global', 'Invented Satellite']
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
    assert not page.get_by_test_id('stException').count()


@pytest.mark.parametrize('ux_page', ['count_app_runs'], indirect=True)
def test_analytics_views_dialog_and_mobile_layout(ux_page):
    page, directory = ux_page
    full_name = 'Invented Global International Investment'
    holdings = directory / 'holdings.csv'
    holdings.write_text(holdings.read_text().replace('Invented Global', full_name))
    page.reload()
    tabs = page.get_by_role('tab')
    for index, name in enumerate(('Overview', 'Exposure', 'Positions', 'Rebalance')):
        playwright.expect(tabs.nth(index)).to_have_text(name)
    page.get_by_role('radio', name='Analytics', exact=True).click()
    playwright.expect(page.get_by_text('Direct-stock P/E', exact=True)).to_be_visible()
    toolbar = page.locator('.st-key-fundamentals_toolbar')
    refresh = toolbar.get_by_role('button', name='Refresh fundamentals', exact=True)
    playwright.expect(refresh).to_be_visible()
    playwright.expect(refresh).to_be_disabled()
    playwright.expect(toolbar.get_by_text('Valuation & income', exact=True)).to_be_visible()
    page.screenshot(path=str(directory / 'analytics-overview.png'), full_page=True)
    assert page.get_by_test_id('stException').count() == 0, page.get_by_test_id('stException').all_text_contents()
    playwright.expect(page.get_by_role('checkbox', name='Show portfolio analytics')).to_have_count(0)
    playwright.expect(page.get_by_role('button', name='Calculate risk')).to_be_visible()
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Calculate risk'))
    playwright.expect(page.get_by_text('Annualized volatility', exact=True)).to_be_visible()
    metric_labels = page.get_by_test_id('stMetricLabel')
    beta = metric_labels.get_by_text('Beta', exact=True)
    pe = metric_labels.get_by_text('Direct-stock P/E', exact=True)
    assert beta.bounding_box()['y'] < pe.bounding_box()['y']
    page.get_by_text('Annualized volatility', exact=True).scroll_into_view_if_needed()
    page.screenshot(path=str(directory / 'analytics-risk.png'), full_page=True)
    chart = page.locator('.js-plotly-plot').filter(has=page.locator('.heatmaplayer'))
    playwright.expect(chart).to_be_visible()
    assert chart.evaluate('el => el.layout.xaxis.ticktext') == [full_name[:27] + '…', 'Invented Regional', 'Invented Satellite']
    settle(page)
    chart.scroll_into_view_if_needed()
    cell = chart.evaluate("""el => {
        const layout = el._fullLayout;
        return {x: layout._size.l + layout.xaxis.c2p(1), y: layout._size.t + layout.yaxis.c2p(0)};
    }""")
    chart.hover(position=cell)
    lines = chart.locator('.hoverlayer .hovertext tspan.line')
    playwright.expect(lines).to_have_count(3)
    assert lines.all_text_contents()[:2] == [full_name, 'Invented Regional']
    assert lines.nth(2).text_content().startswith('Correlation: ')
    page.mouse.move(0, 0)
    assert chart.bounding_box()['height'] >= 420
    assert chart.bounding_box()['y'] < page.get_by_text('Holdings risk', exact=True).bounding_box()['y']
    settle(page)
    before = (directory / 'full-runs.log').read_text()
    page.get_by_text('Expand', exact=True).click()
    playwright.expect(page.get_by_role('switch', name='Expand', exact=True)).to_be_checked()
    playwright.expect(chart).to_be_visible()
    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
    page.wait_for_function("document.querySelector('.st-key-risk_correlations .js-plotly-plot')?.getBoundingClientRect().height >= 640")
    assert chart.bounding_box()['height'] >= 640
    page.get_by_role('switch', name='Expand', exact=True).press('Space')
    playwright.expect(page.get_by_role('switch', name='Expand', exact=True)).not_to_be_checked()
    page.wait_for_function("document.querySelector('.st-key-risk_correlations .js-plotly-plot')?.getBoundingClientRect().height === 420")
    headers = page.locator('[data-testid=stDataFrame]:visible canvas table [role=columnheader]')
    playwright.expect(headers.filter(has_text='Beta')).to_have_count(1)
    original_columns = headers.all_text_contents()
    assert 'Volatility (%)' in original_columns
    beta_column = page.get_by_role('button', name='Beta', exact=True)
    beta_column.focus()
    beta_column.press('Space')
    settle(page)
    playwright.expect(headers).to_have_text([column for column in original_columns if column != 'Beta'])
    assert (directory / 'full-runs.log').read_text() == before
    choose_appearance(page, 'Dark')
    chart.scroll_into_view_if_needed()
    page.screenshot(path=str(directory / 'analytics-correlations-dark.png'), full_page=True)
    choose_appearance(page, 'Light')
    select_tab(page, 'Positions')
    page.get_by_role('radio', name='Yield & fund fees', exact=True).click()
    table = page.get_by_role('table', name='Positions', exact=True)
    table.get_by_role('button', name='Annual fund fee (%)', exact=True).focus()
    playwright.expect(page.locator('.header-help:popover-open')).to_contain_text('open the holding and choose Transactions')
    page.get_by_role('radio', name='Valuation', exact=True).click()
    playwright.expect(table.get_by_role('button', name='Trailing P/E', exact=True)).to_be_visible()
    assert table.locator('thead th').count() == 6  # Identity, value, three metrics, edit.
    page.get_by_role('searchbox', name='Filter positions').fill('Regional')
    playwright.expect(table.locator('tbody tr')).to_have_count(1)
    playwright.expect(table.locator('tbody tr').first).to_contain_text('Invented Regional')
    table.locator('tbody tr').first.click()
    dialog = page.get_by_role('dialog')
    # The selector arrives before the initial History body. Wait for that render
    # to finish so the next click does not target a control being replaced.
    playwright.expect(dialog.locator('[data-position-view-ready="History"]')).to_have_count(1)
    settle(page)
    metrics = dialog.get_by_role('radio', name='Key metrics', exact=True)
    metrics.click()
    playwright.expect(metrics).to_be_checked()
    playwright.expect(dialog.locator('[data-position-view-ready="Key metrics"]')).to_have_count(1)
    settle(page)
    playwright.expect(dialog.get_by_text('P/E (trailing)', exact=True).first).to_be_visible()
    page.screenshot(path=str(directory / 'analytics-position-detail.png'), full_page=True)
    dialog.get_by_role('button', name='Close', exact=True).last.click()
    playwright.expect(dialog).to_have_count(0)
    playwright.expect(page.get_by_role('searchbox', name='Filter positions')).to_have_value('Regional')
    playwright.expect(page.get_by_role('radio', name='Valuation', exact=True)).to_be_checked()
    page.get_by_role('button', name='Metric sources & coverage', exact=True).click()
    playwright.expect(dialog.get_by_test_id('stDataFrame')).to_be_visible()
    page.keyboard.press('Escape')
    playwright.expect(dialog).to_have_count(0)
    page.set_viewport_size({'width': 390, 'height': 850})
    visible_metric = page.locator('button[data-variant="pills"]').filter(has_text='Forward P/E')
    playwright.expect(visible_metric).to_be_visible()
    visible_metric.press('Space')
    playwright.expect(table.get_by_role('button', name='Forward P/E', exact=True)).to_have_count(0)
    visible_metric.press('Space')
    playwright.expect(table.get_by_role('button', name='Forward P/E', exact=True)).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
    page.set_viewport_size({'width': 1440, 'height': 1000})
    page.screenshot(path=str(directory / 'analytics-positions.png'), full_page=True)
    playwright.expect(page.get_by_test_id('stSidebar')).to_have_count(0)
    page.set_viewport_size({'width': 700, 'height': 1000})
    page.get_by_role('tab', name='Overview', exact=True).click()
    playwright.expect(page.get_by_role('tab', name='Overview', exact=True)).to_have_attribute('aria-selected', 'true')
    playwright.expect(page.get_by_text('Direct-stock P/E', exact=True)).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
    page.screenshot(path=str(directory / 'analytics-narrow.png'), full_page=True)
    assert page.get_by_test_id('stException').count() == 0


@pytest.mark.parametrize('ux_page', ['pending_fundamentals'], indirect=True)
def test_fundamental_refresh_updates_open_position_dialog_without_rebuilding_parent(ux_page):
    page, directory = ux_page
    page.get_by_role('tab', name='Positions', exact=True).click()
    page.get_by_role('radio', name='Valuation', exact=True).click()
    table = page.get_by_role('table', name='Positions', exact=True)
    playwright.expect(table.get_by_role('button', name='Trailing P/E', exact=True)).to_be_visible()
    page.get_by_role('searchbox', name='Filter positions').fill('Regional')
    table.get_by_role('row').filter(has_text='Invented Regional').click()
    dialog = page.get_by_role('dialog')
    dialog.locator('[data-position-view-ready="History"]').wait_for(state='attached')
    dialog.get_by_role('radio', name='Key metrics', exact=True).click()
    metric = dialog.get_by_test_id('stMetric').filter(has_text='P/E (trailing)').get_by_test_id('stMetricValue')
    playwright.expect(metric).to_have_text(['10.00'])
    assert (directory / 'requested-SYNTH-B').exists()
    before = (directory / 'full-runs.log').read_text()
    (directory / 'release-SYNTH-B').touch()
    page.wait_for_timeout(800)
    playwright.expect(metric).to_have_text(['10.00'])
    for ticker in ('SYNTH-A', 'SYNTH-C'):
        (directory / ('release-' + ticker)).touch()
    playwright.expect(metric).to_have_text(['20.00'], timeout=10000)
    assert (directory / 'full-runs.log').read_text() == before
    assert len(list(directory.glob('requested-SYNTH-*'))) == 3
    dialog.get_by_role('button', name='Close', exact=True).last.click()
    playwright.expect(dialog).to_have_count(0)
    playwright.expect(page.get_by_role('searchbox', name='Filter positions')).to_have_value('Regional')
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


@pytest.mark.parametrize('ux_page', ['count_app_runs'], indirect=True)
def test_click_on_stale_positions_list_completes_parent_render(ux_page):
    page, directory = ux_page
    page.get_by_role('tab', name='Positions', exact=True).click()
    table = page.get_by_role('table', name='Positions', exact=True)
    search = page.get_by_role('searchbox', name='Filter positions')
    search.fill('Regional')
    row = table.get_by_role('row').filter(has_text='Invented Regional')
    settle(page)
    runs = directory / 'full-runs.log'
    before = runs.read_text()
    # Emulate a delayed browser still showing the outgoing list after the
    # server has finished building the replacement and its dialog host.
    row.evaluate("""row => {
        row.getRootNode().host.closest('[data-testid="stElementContainer"]').dataset.stale = 'true';
        row.click();
    }""")
    dialog = page.get_by_role('dialog')
    dialog.locator('[data-position-view-ready="History"]').wait_for(state='attached')
    assert runs.read_text() != before
    dialog.get_by_role('button', name='Close', exact=True).last.click()
    playwright.expect(dialog).to_have_count(0)
    playwright.expect(search).to_have_value('Regional')
    playwright.expect(row).to_be_visible()


@pytest.mark.parametrize('ux_page', ['company_details'], indirect=True)
def test_company_detail_prepares_once_on_open_and_reads_external_changes(ux_page):
    page, directory = ux_page
    page.get_by_role('radio', name='Analytics', exact=True).click()
    label = page.get_by_text('Underlying company exposure', exact=True)
    label.wait_for()
    settle(page)
    section = page.get_by_test_id('stExpander').filter(has=label)
    analysis = directory / 'company-runs.log'
    full_runs = directory / 'full-runs.log'
    before = full_runs.read_text()
    assert not analysis.exists()
    playwright.expect(section.get_by_test_id('stDataFrame')).to_have_count(0)

    for _ in range(2):
        label.click()
        row = section.locator('canvas tr').filter(has_text='Invented Satellite')
        playwright.expect(row.locator('[role=gridcell]:text-is("80")').first).to_be_attached()
        label.click()
        playwright.expect(section.get_by_test_id('stDataFrame')).to_have_count(0)
    assert analysis.read_text().splitlines() == ['analysis']
    assert full_runs.read_text() == before

    holdings = directory / 'holdings.csv'
    holdings.write_text(holdings.read_text().replace('Invented Satellite,SYNTH-C,1', 'Revised synthetic company,SYNTH-C,2'))
    label.click()
    revised = section.locator('canvas tr').filter(has_text='Revised synthetic company')
    playwright.expect(revised.locator('[role=gridcell]:text-is("160")').first).to_be_attached()
    assert analysis.read_text().splitlines() == ['analysis', 'analysis']
    assert full_runs.read_text() != before
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)

def test_risk_filters_only_the_selected_same_named_journal_account(ux_page):
    from portfolio_app.ledger.account_journal import Account, Event, HoldingLink, Journal, save_journal

    page, directory = ux_page
    journal = Journal(
        accounts=(Account('left', 'Desk'), Account('right', 'Desk')),
        events=tuple(Event('opening-'+key, '2024-01-02', 'cash_open', account_id=key, currency='EUR', amount=10)
                     for key in ('left', 'right')),
        holding_links=(HoldingLink('fund-a', 'left'), HoldingLink('fund-b', 'right'),
                       HoldingLink('stock-c', 'left')))
    save_journal(directory, journal, None)
    page.set_viewport_size({'width': 390, 'height': 850})
    page.reload()
    page.get_by_role('radio', name='Analytics', exact=True).click(timeout=10000)
    controls = page.locator('.st-key-tour_risk_controls')
    second = controls.get_by_role('button', name='Desk · 2', exact=True)
    playwright.expect(second).to_be_visible()
    second.press('Space'); settle(page)
    page.get_by_role('button', name='Calculate risk', exact=True).press('Enter')
    chart = page.locator('.st-key-risk_correlations .js-plotly-plot')
    playwright.expect(chart).to_be_visible()
    settle(page)
    assert chart.evaluate('plot => plot.layout.xaxis.ticktext') == ['Invented Global', 'Invented Satellite']
    assert not page.get_by_test_id('stException').count()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
