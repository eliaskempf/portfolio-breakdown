"""Exposure workflows against synthetic portfolios; no live provider requests."""
import json
import yaml
import pytest
from browser_support import select_tab, settle, show_asset_sources

from test_ux_browser import ux_page as ux_page, playwright


@pytest.fixture
def exposure_page(ux_page):
    page, directory = ux_page
    funds = directory / 'etfs'
    funds.mkdir()
    (funds / 'invented.csv').write_text('constituent_id,name,ticker,isin,weight\nc,Invented Satellite,SYNTH-C,,0.5\n')
    (funds / 'invented.yaml').write_text(yaml.safe_dump(dict(
        fund_id='invented', name='Invented Global UCITS ETF', isin='ZZ9999999999', tickers=['SYNTH-A'],
        as_of='2026-09-01', source='https://example.invalid', holdings_file='invented.csv')))
    (directory / 'classifications.yaml').write_text('c:\n  classifications:\n    labels: [[Theme, Child]]\n')
    page.reload()
    select_tab(page, 'Exposure')
    page.get_by_role('table', name='Exposure assets', exact=True).wait_for()
    return page, directory


def test_exposure_view_remains_selected_and_search_matches_its_scope(exposure_page):
    page, _ = exposure_page
    assets = page.get_by_role('radio', name='Assets', exact=True)
    filters = page.get_by_role('button', name='Filters', exact=True)
    companies = page.get_by_role('checkbox', name='Companies only', exact=True)
    playwright.expect(assets).to_be_checked()
    playwright.expect(page.get_by_role('radio', name='Companies', exact=True)).to_have_count(0)
    filters.click()
    playwright.expect(companies).not_to_be_checked()
    page.get_by_text('Companies only', exact=True).click()
    playwright.expect(companies).to_be_checked()
    page.keyboard.press('Escape')
    playwright.expect(assets).to_be_checked()
    playwright.expect(page.get_by_text('Companies only · Funded ownership', exact=False)).to_be_visible()
    page.get_by_role('radio', name='Themes & sectors', exact=True).click()
    search = page.get_by_role('textbox', name='Search exposure', exact=True)
    playwright.expect(search).to_be_disabled()
    filters.click()
    playwright.expect(companies).to_have_count(0)
    page.keyboard.press('Escape')
    assets.click()
    playwright.expect(search).to_be_enabled()
    filters.click()
    playwright.expect(companies).to_be_checked()
    page.get_by_role('button', name='Clear filters', exact=True).click()
    playwright.expect(companies).not_to_be_checked()
    page.keyboard.press('Escape')
    playwright.expect(page.get_by_role('table', name='Exposure assets', exact=True)).to_be_visible()


def test_company_search_by_ticker_keeps_direct_and_fund_sources(exposure_page):
    page, directory = exposure_page
    holdings = directory / 'holdings.csv'
    lines = holdings.read_text().splitlines()
    holdings.write_text('\n'.join([lines[0] + ',instrument_type,isin', lines[1] + ',etf,',
        lines[2] + ',etf,', lines[3] + ',equity,ZZ0000000002']) + '\n')
    (directory / 'etfs' / 'invented.csv').write_text(
        'constituent_id,name,ticker,isin,weight,instrument_type\n'
        'c,Invented Satellite,EXAMPLE-ALT,ZZ0000000002,0.5,equity\n')
    page.reload()
    select_tab(page, 'Exposure')
    search = page.get_by_role('textbox', name='Search exposure')
    search.fill('SYNTH-C')
    search.press('Enter')
    page.get_by_role('button', name='Filters', exact=True).click()
    page.get_by_text('Companies only', exact=True).click()
    page.keyboard.press('Escape')
    results = page.locator('.st-key-exposure_results')
    table = results.get_by_role('table', name='Company exposure', exact=True)
    row = table.get_by_role('row').filter(has_text='Invented Satellite').first
    playwright.expect(row).to_contain_text('2 positions')
    row.get_by_role('button', name='Show sources for Invented Satellite').click()
    preview = table.get_by_role('region', name='Sources for Invented Satellite')
    for label, amount, share in [('Invented Global', '€100.00', '55.56% of this exposure'),
                                 ('Direct · Invented Satellite', '€80.00', '44.44% of this exposure')]:
        source = preview.get_by_role('listitem').filter(has_text=label)
        playwright.expect(source).to_contain_text(amount)
        playwright.expect(source).to_contain_text(share)
    row.get_by_role('button', name='Details for Invented Satellite').click()
    dialog = page.get_by_role('dialog', name='Company details')
    playwright.expect(dialog.get_by_role('heading', name='Invented Satellite')).to_be_visible()
    dialog.get_by_role('tab', name='Sources', exact=True).click()
    playwright.expect(dialog.get_by_test_id('stDataFrame').locator('canvas table tbody')).to_contain_text('ETF-derived')
    dialog.get_by_role('button', name='Close company details').click()
    playwright.expect(dialog).to_have_count(0)
    page.get_by_text('Company exposure by source', exact=True).click()
    sources = results.get_by_test_id('stDataFrame').last.locator('canvas table tbody')
    for term in ('example-alt', 'ZZ0000000002'):
        search.fill(term)
        search.press('Enter')
        settle(page)
        playwright.expect(row).to_contain_text('Invented Satellite')
        playwright.expect(sources).to_contain_text('ETF-derived')
        playwright.expect(sources).to_contain_text('Direct')
        cells = row.locator('td').all_text_contents()
        assert cells[1] == '180.00'
        assert cells[-3:] == ['80.00', '100.00', 'Details']
    playwright.expect(results.get_by_text('Company coverage & identity', exact=True)).to_have_count(0)
    playwright.expect(results.get_by_text('Holdings without a company breakdown', exact=True)).to_be_visible()
    page.get_by_role('button', name='Data & settings', exact=True).click()
    page.get_by_text('Show tickers', exact=True).click()
    page.keyboard.press('Escape')
    playwright.expect(table.get_by_role('columnheader', name='Tickers', exact=True)).to_be_visible()
    page.get_by_role('button', name='Data & settings', exact=True).click()
    page.get_by_text('Show largest exposures chart', exact=True).click()
    page.keyboard.press('Escape')
    chart = results.locator('.js-plotly-plot')
    playwright.expect(chart).to_be_visible()
    assert chart.evaluate('plot => Array.from(plot.data[0].y)') == ['Invented Satellite']
    tickers = row.locator('td').nth(1)
    playwright.expect(tickers).to_contain_text('EXAMPLE-ALT')
    playwright.expect(tickers).to_contain_text('SYNTH-C')
    search.fill('SYNTH-A')
    search.press('Enter')
    playwright.expect(page.get_by_text('No companies match this search.', exact=True)).to_be_visible()


@pytest.mark.parametrize('ux_page', ['count_app_runs'], indirect=True)
def test_read_only_asset_dialog_reuses_parent_until_fund_evidence_changes(exposure_page):
    from browser_support import settle
    page, directory = exposure_page
    table = page.get_by_role('table', name='Exposure assets', exact=True)
    row = table.locator('tr[data-position-id="c"]')
    panel = page.get_by_role('dialog')
    def open_details():
        row.get_by_role('button', name='Details for Invented Satellite').click()
        show_asset_sources(panel)
        settle(page)
    def passes():
        return len((directory / 'full-runs.log').read_text().splitlines())
    settle(page)
    before = passes()
    open_details()
    playwright.expect(panel.get_by_test_id('stMetricValue').first).to_contain_text('180.00')
    panel.get_by_role('button', name='Close exposure details').click()
    panel.wait_for(state='hidden')
    settle(page)
    assert passes() == before
    path = directory / 'etfs' / 'invented.csv'
    path.write_text(path.read_text().replace('0.5', '0.6'))
    open_details()
    playwright.expect(panel.get_by_test_id('stMetricValue').first).to_contain_text('200.00')
    assert passes() == before + 1
    path.write_text(path.read_text().replace('0.6', '0.7'))
    panel.get_by_text('ETF breakdown: Invented Global', exact=True).click()
    playwright.expect(panel.get_by_test_id('stMetricValue').first).to_contain_text('220.00')
    settle(page)
    assert passes() == before + 2
    panel.get_by_role('button', name='Close', exact=True).click()
    panel.wait_for(state='hidden')
    settle(page)
    assert passes() == before + 2


def test_assets_first_filters_breakdown_and_source_dialog(exposure_page):
    page, directory = exposure_page
    results = page.locator('.st-key-exposure_results')
    playwright.expect(results.locator('.js-plotly-plot')).to_have_count(0)
    playwright.expect(page.get_by_role('button', name='ETF sources', exact=True)).to_be_visible()
    playwright.expect(page.get_by_text('ETF refresh & snapshots', exact=True)).not_to_be_visible()
    table = results.get_by_role('table', name='Exposure assets', exact=True)
    # The capital/market selector adds controls above this view. Check that the
    # results themselves remain compact instead of fixing a page-wide pixel Y.
    classification = page.get_by_role('combobox', name='Asset classifications', exact=True).bounding_box()
    assert 0 <= table.bounding_box()['y'] - classification['y'] - classification['height'] < 48
    summary = page.locator('.st-key-exposure_summary')
    playwright.expect(summary).not_to_contain_text('source positions')
    playwright.expect(summary).not_to_contain_text('use a proxy')
    playwright.expect(summary).not_to_contain_text('ETF snapshot')
    value_card = summary.locator('.st-key-exposure_value')
    value_card.get_by_role('button', name='Show gain as percentage', exact=True).click()
    playwright.expect(value_card.get_by_test_id('stMetricDelta')).to_contain_text('▲ 22.22%')
    value_card.get_by_role('button', name='Show gain as amount', exact=True).press('Enter')
    playwright.expect(value_card.get_by_test_id('stMetricDelta')).to_contain_text('+€60.00')
    page.screenshot(path=str(directory / 'exposure.png'))
    table.get_by_role('button', name='Details for Invented Satellite', exact=True).click()
    dialog = page.get_by_role('dialog')
    playwright.expect(dialog.get_by_role('heading', name='Invented Satellite', exact=True)).to_be_visible()
    show_asset_sources(dialog)
    playwright.expect(dialog.get_by_text('Total exposure', exact=True)).to_be_visible()
    page.screenshot(path=str(directory / 'exposure-detail.png'))
    dialog.get_by_role('button', name='Close exposure details').click()
    playwright.expect(dialog).to_have_count(0)
    page.get_by_role('textbox', name='Search exposure').fill('Regional')
    page.get_by_role('textbox', name='Search exposure').press('Enter')
    playwright.expect(page.get_by_text('1 matching assets', exact=False)).to_be_visible()
    page.get_by_role('button', name='Filters', exact=True).click()
    page.get_by_role('button', name='Clear filters', exact=True).click()
    page.keyboard.press('Escape')
    playwright.expect(page.get_by_role('textbox', name='Search exposure')).to_have_value('')
    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
    page.get_by_role('combobox', name='Source scope').click()
    page.get_by_role('option', name='ETF core', exact=True).click()
    playwright.expect(page.locator('.st-key-exposure_summary')).to_contain_text('€250.00')
    page.get_by_text('Break down ETFs', exact=True).click()
    playwright.expect(page.get_by_role('switch', name='Break down ETFs', exact=True)).not_to_be_checked()
    playwright.expect(results.locator('.js-plotly-plot')).to_have_count(0)
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_themes_include_unclassified_and_chart_navigation_updates_table(exposure_page):
    page, directory = exposure_page
    results = page.locator('.st-key-exposure_results')
    chart_selector = '.st-key-exposure_results .js-plotly-plot'
    chart = page.locator(chart_selector)

    def click_theme():
        # Each drill replaces the plot. Its SVG can be visible before Streamlit
        # has mounted the navigation listener on that particular chart.
        settle(page)
        page.wait_for_function(
            'selector => !!document.querySelector(selector)?._ev?._events?.plotly_sunburstclick',
            arg=chart_selector)
        label = chart.locator('text[data-unformatted="Theme"]')
        label.scroll_into_view_if_needed()
        box = label.bounding_box()
        page.mouse.click(box['x'] + box['width']/2, box['y'] + box['height']/2)

    page.get_by_role('radio', name='Themes & sectors', exact=True).click()
    chart.wait_for()
    assert 'Unclassified' in chart.evaluate('el => el.data[0].labels')
    click_theme()
    detail = page.get_by_role('combobox', name='Detail view', exact=True)
    playwright.expect(detail).to_have_value('Theme')
    page.wait_for_function("document.querySelector('.st-key-exposure_results .js-plotly-plot')?.data?.[0]?.labels?.[0] === 'Theme'")
    assert chart.evaluate('el => el.data[0].labels[0]') == 'Theme'
    table = results.get_by_test_id('stDataFrame')
    playwright.expect(table).to_contain_text('Invented Satellite')
    click_theme()
    playwright.expect(detail).to_have_value('All selected labels')
    page.wait_for_function("document.querySelector('.st-key-exposure_results .js-plotly-plot')?.data?.[0]?.labels?.[0] === 'Selected labels'")
    playwright.expect(table).to_contain_text('% of labels')
    settle(page)
    page.get_by_role('combobox', name='Group by', exact=True).click()
    page.get_by_role('option', name='Labels', exact=True).click()
    results.locator('[class*="st-key-exposure_theme_chart_"] .js-plotly-plot').wait_for()
    click_theme()
    playwright.expect(page.get_by_role('combobox', name='Hierarchy root', exact=True)).to_have_value('Theme')
    page.screenshot(path=str(directory / 'exposure-themes.png'))
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_exposure_lists_expand_without_breakdown_and_bound_long_breakdowns(exposure_page):
    page, directory = exposure_page
    with (directory / 'holdings.csv').open('a') as output:
        for index in range(40):
            output.write(f'extra-{index},extra-{index},Invented Asset {index},SYNTH-EXTRA-{index},1,50,EUR,First,active,0\n')
    prices = json.loads((directory / 'demo_prices.json').read_text())
    prices['prices'].update({f'SYNTH-EXTRA-{index}': dict(price=80, currency='EUR', observed_at='2026-09-01T12:00:00+00:00')
                             for index in range(40)})
    (directory / 'demo_prices.json').write_text(json.dumps(prices))
    page.reload()
    select_tab(page, 'Exposure')
    table = page.get_by_role('table', name='Exposure assets', exact=True)
    playwright.expect(table.locator('tbody tr')).to_have_count(43)
    assert table.evaluate('el => el.parentElement.scrollHeight > el.parentElement.clientHeight')
    assert table.evaluate('el => el.parentElement.clientHeight') <= 620
    playwright.expect(table.get_by_role('checkbox')).to_have_count(0)
    playwright.expect(table.get_by_role('radio')).to_have_count(0)
    page.get_by_text('Break down ETFs', exact=True).click()
    playwright.expect(page.get_by_role('switch', name='Break down ETFs')).not_to_be_checked()
    playwright.expect(table.locator('..')).to_have_css('max-height', 'none')
    assert table.evaluate('el => el.parentElement.clientHeight') > 620
    assert table.evaluate('el => Math.abs(el.parentElement.scrollHeight - el.parentElement.clientHeight)') <= 1
    table.locator('tbody tr').last.scroll_into_view_if_needed()
    playwright.expect(table.locator('tbody tr').last).to_be_in_viewport()
    assert page.get_by_test_id('stMain').evaluate('el => el.scrollTop') > 500
    page.set_viewport_size({'width': 700, 'height': 1000})
    assert table.evaluate('el => Math.abs(el.parentElement.scrollHeight - el.parentElement.clientHeight)') <= 1
    page.screenshot(path=str(directory / 'exposure-long-narrow.png'))


def test_sources_show_direct_and_each_etf_with_asset_relative_percentages(exposure_page):
    page, directory = exposure_page
    (directory / 'etfs/regional.csv').write_text('constituent_id,name,ticker,isin,weight\nc,Invented Satellite,SYNTH-C,,0.5\n')
    (directory / 'etfs/regional.yaml').write_text(yaml.safe_dump(dict(
        fund_id='regional', name='Invented Regional ETF', isin='ZZ8888888888', tickers=['SYNTH-B'],
        as_of='2026-09-01', source='https://example.invalid', holdings_file='regional.csv')))
    sent = []
    page.on('websocket', lambda socket: socket.on('framesent', lambda frame: sent.append(frame)))
    page.reload()
    select_tab(page, 'Exposure')
    table = page.get_by_role('table', name='Exposure assets', exact=True)
    row = table.locator('tr[data-position-id="c"]')
    playwright.expect(row).to_contain_text('3 positions')
    playwright.expect(table.get_by_role('columnheader', name='Direct', exact=True)).to_have_count(0)
    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
    sent.clear()
    # The DOM must expand in the click handler itself, without a server response.
    assert row.evaluate("""el => {
        el.querySelector('td.number').click();
        return !!el.nextElementSibling?.querySelector('.preview-panel');
    }""")
    preview = page.get_by_role('region', name='Sources for Invented Satellite', exact=True)
    playwright.expect(preview).not_to_contain_text('Total exposure')
    for name, amount, share in [('Invented Global', '€100.00', '48.78% of asset'),
                               ('Direct · Invented Satellite', '€80.00', '39.02% of asset'),
                               ('Invented Regional', '€25.00', '12.20% of asset')]:
        source = preview.get_by_role('listitem').filter(has_text=name)
        playwright.expect(source).to_contain_text(amount)
        playwright.expect(source).to_contain_text(share)
    playwright.expect(preview.get_by_role('table')).to_have_count(0)
    playwright.expect(preview).not_to_contain_text('×')
    playwright.expect(preview.get_by_role('button')).to_have_count(0)
    def assert_tree_alignment():
        boxes = row.evaluate("""el => {
            const headers = [...el.closest('table').querySelector('thead tr').children];
            const index = headers.findIndex(th => th.textContent.includes('Total'));
            const parent = el.children[index].getBoundingClientRect();
            const panel = el.nextElementSibling.querySelector('.preview-panel');
            const childElement = panel.querySelector('.tree-amount');
            const child = childElement.getBoundingClientRect();
            const range = document.createRange();range.selectNodeContents(el.children[index]);
            const parentText = range.getBoundingClientRect();
            const childText = childElement.querySelector('span').getBoundingClientRect();
            const decimals = [...panel.querySelectorAll('.tree-amount > span')].map(span => {
                const text = span.firstChild;
                const decimal = text.textContent.lastIndexOf('.');
                const range = document.createRange();range.setStart(text, decimal);range.setEnd(text, decimal + 1);
                return range.getBoundingClientRect().x;
            });
            const branch = child.x + parseFloat(getComputedStyle(childElement, '::before').left);
            const pctIndex = headers.findIndex(th => th.textContent.includes('% of selected portfolio'));
            const pctParent = el.children[pctIndex].getBoundingClientRect();
            const pctChild = panel.querySelector('.tree-share').getBoundingClientRect();
            const first = panel.querySelector('li').getBoundingClientRect();
            const details = el.querySelector('[data-open-row]').getBoundingClientRect();
            const toggle = el.querySelector('[data-preview-toggle]').getBoundingClientRect();
            return {parent: parent.toJSON(), child: child.toJSON(), first: first.toJSON(), details: details.toJSON(), parentText: parentText.toJSON(), childText: childText.toJSON(), branch, pctParent: pctParent.toJSON(), pctChild: pctChild.toJSON(), decimals, toggle: toggle.toJSON()};
        }""")
        assert abs(boxes['parent']['x'] - boxes['child']['x']) < 2
        assert abs(boxes['parent']['right'] - boxes['child']['right']) < 2
        assert abs(boxes['branch'] - boxes['parentText']['x']) < 2
        assert boxes['childText']['x'] - boxes['parentText']['x'] >= 19
        assert max(boxes['decimals']) - min(boxes['decimals']) < 1
        assert abs(boxes['pctParent']['right'] - boxes['pctChild']['right']) < 2
        assert boxes['details']['x'] >= boxes['toggle']['right']
        assert boxes['details']['bottom'] <= boxes['parent']['bottom']
        assert abs(boxes['details']['y'] + boxes['details']['height']/2 - boxes['toggle']['y'] - boxes['toggle']['height']/2) < 2
    assert_tree_alignment()
    page.set_viewport_size({'width': 1100, 'height': 1000})
    # ResizeObserver aligns the child branches with the live table columns.
    page.wait_for_timeout(100)
    assert_tree_alignment()
    page.set_viewport_size({'width': 1440, 'height': 1000})
    page.wait_for_timeout(100)
    page.screenshot(path=str(directory / 'exposure-source-preview.png'))
    page.get_by_role('button', name='Hide sources for Invented Satellite', exact=True).click()
    playwright.expect(preview).to_have_count(0)
    playwright.expect(row.get_by_role('button', name='Details for Invented Satellite', exact=True)).to_be_visible()
    playwright.expect(row.get_by_role('button', name='All sources', exact=False)).to_have_count(0)
    row.get_by_text('3 positions', exact=True).click()
    playwright.expect(preview).to_be_visible()
    assert not sent, 'Expanding and collapsing must not send Streamlit rerun requests'
    page.get_by_role('button', name='Data & settings', exact=True).click()
    page.get_by_text('Show tickers', exact=True).click()
    page.keyboard.press('Escape')
    playwright.expect(table.get_by_role('columnheader', name='Ticker', exact=True)).to_be_visible()
    playwright.expect(preview).to_be_visible()
    assert_tree_alignment()
    page.set_viewport_size({'width': 700, 'height': 1000})
    page.wait_for_timeout(100)
    assert_tree_alignment()
    page.screenshot(path=str(directory / 'exposure-source-tree-narrow.png'))
    page.set_viewport_size({'width': 1440, 'height': 1000})
    row.get_by_role('button', name='Details for Invented Satellite', exact=True).click()
    dialog = page.get_by_role('dialog')
    show_asset_sources(dialog)
    sources = dialog.get_by_role('table', name='Exposure sources', exact=True)
    playwright.expect(sources.locator('tbody tr')).to_have_count(3)
    playwright.expect(sources.get_by_role('columnheader', name='Position (EUR)', exact=True)).to_be_visible()
    playwright.expect(sources.get_by_role('columnheader', name='Asset weight (%)', exact=True)).to_be_visible()
    for name, amount, percent in [('Invented Global', '100.00', '48.78'),
                                  ('Invented Satellite', '80.00', '39.02'),
                                  ('Invented Regional', '25.00', '12.20')]:
        source = sources.get_by_role('row').filter(has_text=name)
        playwright.expect(source).to_contain_text(amount)
        playwright.expect(source).to_contain_text(percent)
    page.screenshot(path=str(directory / 'exposure-source-contributions.png'))
    dialog.get_by_text('ETF breakdown: Invented Global', exact=True).click()
    playwright.expect(dialog.get_by_role('table', name='Invented Global holdings', exact=True)).to_be_visible()
    page.streamlit_reruns.click(page, dialog.get_by_role('button', name='Close exposure details'))
    playwright.expect(dialog).to_have_count(0)
    playwright.expect(preview).to_be_visible()
    page.streamlit_reruns.click(page, row.get_by_role('button', name='Details for Invented Satellite', exact=True))
    show_asset_sources(dialog)
    playwright.expect(sources).to_be_visible()
    page.streamlit_reruns.click(page, dialog.get_by_role('button', name='Close exposure details'))
    playwright.expect(dialog).to_have_count(0)
    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
    page.get_by_role('textbox', name='Search exposure').fill('Other')
    page.get_by_role('textbox', name='Search exposure').press('Enter')
    playwright.expect(page.get_by_text('2 matching assets', exact=False)).to_be_visible()
    playwright.expect(preview).to_have_count(0)


def test_stock_wealth_estimate_in_both_exposure_details(exposure_page):
    from dataclasses import replace
    from datetime import date, timedelta
    from portfolio_app.ledger.account_journal import Journal, save_journal
    from portfolio_app.ledger.history_commands import book_for
    from portfolio_app.ledger.security_history import SecurityEvent
    from portfolio_app.portfolio.positions import read_snapshot

    page, directory = exposure_page
    path = directory / 'holdings.csv'
    lines = path.read_text().splitlines()
    path.write_text('\n'.join([lines[0] + ',instrument_type', lines[1] + ',etf', lines[2] + ',etf',
                               lines[3] + ',equity']) + '\n')
    holdings = read_snapshot(path).holdings
    start = date.today() - timedelta(days=20)
    books = []
    for _, row in holdings.iterrows():
        event = SecurityEvent(row.position_id+'-opening', 'opening', str(start), quantity=str(row.shares))
        books.append(replace(book_for(Journal(), row), records=(event,), active_ids=(event.id,)))
    save_journal(directory, Journal(version=2, securities=tuple(books)), None)
    manifest = directory / 'etfs/invented.yaml'
    manifest.write_text(yaml.safe_dump(dict(yaml.safe_load(manifest.read_text()), equity_fund=True, as_of=str(start))))
    page.reload()
    select_tab(page, 'Exposure')
    for companies in (False, True):
        if companies:
            page.get_by_role('button', name='Filters', exact=True).click()
            page.get_by_text('Companies only', exact=True).click()
            page.keyboard.press('Escape')
        ranking = page.get_by_role('table', name='Company exposure' if companies else 'Exposure assets', exact=True)
        name = ranking.get_by_role('button', name='Details for Invented Satellite', exact=True)
        playwright.expect(name).to_have_text('Details')
        row = name.locator('xpath=ancestor::tr')
        playwright.expect(row.locator('td').last.get_by_role('button')).to_have_text('Details')
        hint = page.locator('#exposure-details-hint:popover-open')
        name.hover()
        # A final scroll event may arrive after the browser scrolled the button into view.
        name.evaluate("el=>el.closest('.scroll').dispatchEvent(new Event('scroll'))")
        playwright.expect(hint).to_contain_text('holdings')
        name.focus()
        playwright.expect(name).to_have_accessible_description(hint.inner_text())
        name.press('Escape')
        playwright.expect(hint).to_have_count(0)
        page.set_viewport_size({'width': 390, 'height': 850})
        assert name.evaluate("""el => {
            const edge = el.closest('.scroll').getBoundingClientRect().right;
            const right = el.getBoundingClientRect().right;
            return right <= window.innerWidth && edge - right >= 0 && edge - right < 24;
        }""")
        page.set_viewport_size({'width': 1440, 'height': 1000})
        name.press('Enter')
        dialog = page.get_by_role('dialog')
        playwright.expect(dialog.get_by_role('tab', name='Contribution')).to_have_attribute('aria-selected', 'true')
        close_box = dialog.get_by_role('button', name='Close', exact=True).bounding_box()
        dialog_box = dialog.bounding_box()
        assert close_box['x'] + close_box['width'] <= dialog_box['x'] + dialog_box['width']
        playwright.expect(dialog.get_by_role('radio', name='All', exact=True)).to_be_checked()
        from portfolio_app.performance.history_view import PERIODS
        for option in PERIODS:
            playwright.expect(dialog.get_by_text(option, exact=True)).to_be_visible()
        dialog.get_by_text('1M', exact=True).click()
        panel = dialog.get_by_role('tabpanel', name='Contribution')
        playwright.expect(panel.get_by_test_id('stMetricValue')).to_contain_text('€')
        split = panel.get_by_role('region', name='Contribution by source')
        for label in ('Direct shares', 'ETF-derived'):
            playwright.expect(split.locator('dl > div').filter(has_text=label)).to_contain_text('€')
        playwright.expect(split.locator('.split-track')).to_have_count(1)
        total = panel.get_by_test_id('stMetric').bounding_box()
        channels = split.bounding_box()
        assert channels['x'] >= total['x'] + total['width']
        assert abs(channels['y'] - total['y']) < 5
        page.set_viewport_size({'width': 390, 'height': 850})
        assert panel.evaluate('el => el.scrollWidth <= el.clientWidth + 1')
        playwright.expect(split.locator('.split-track')).to_be_visible()
        page.set_viewport_size({'width': 1440, 'height': 1000})
        playwright.expect(dialog.get_by_text('Partial period', exact=False)).to_be_visible()
        dialog.get_by_role('button', name='Coverage by source').click()
        playwright.expect(dialog.get_by_text('Requested period', exact=False)).to_be_visible()
        page.keyboard.press('Escape')
        dialog.get_by_text('All', exact=True).click()
        playwright.expect(panel.get_by_text('Lifetime history is incomplete.', exact=False)).to_be_visible()
        playwright.expect(panel.get_by_text('Return on purchase cost', exact=False)).to_be_visible()
        # Sources is pre-rendered. The server removes the contribution result
        # when it handles the switch, after the browser hides the old tab.
        result = dialog.locator('.st-key-stock_contribution_result')
        playwright.expect(result).to_be_visible()
        dialog.get_by_role('tab', name='Sources', exact=True).click()
        playwright.expect(result).to_have_count(0)
        source_panel = dialog.get_by_role('tabpanel', name='Sources')
        if companies:
            playwright.expect(source_panel.get_by_test_id('stDataFrame')).to_be_visible()
        else:
            playwright.expect(source_panel.get_by_role('table', name='Exposure sources')).to_contain_text('Invented Satellite')
            playwright.expect(source_panel.get_by_text('Classifications', exact=True)).to_be_visible()
        playwright.expect(split).to_have_count(0)
        sources_tab = dialog.get_by_role('tab', name='Sources', exact=True)
        playwright.expect(dialog.and_(page.locator(':focus-within'))).to_be_visible()
        # While the dialog's controls are unavailable during a redraw, the
        # browser can only move focus to the body. Exercise that timing explicitly.
        sources_tab.focus()
        sources_tab.evaluate('''tab => {
            const modal = tab.closest('[role="dialog"]');
            modal.inert = true;
            tab.blur();
            requestAnimationFrame(() => { modal.inert = false; });
        }''')
        playwright.expect(sources_tab).to_be_focused()
        assert not page.get_by_test_id('stException').count()
        playwright.expect(dialog.locator(':focus')).to_have_count(1)
        page.keyboard.press('Escape')
        playwright.expect(dialog).to_have_count(0)
        playwright.expect(name).to_be_focused()
