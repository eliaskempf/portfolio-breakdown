"""Option lifecycle through the standard position editor with synthetic fixtures."""

import inspect
import os
import re
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest
from browser_runtime import browser_session, start_server
from test_actual_portfolio import invented
from test_option_entry_ui import listed_chain
from portfolio_app.ledger.account_journal import load_journal, replay

playwright = pytest.importorskip('playwright.sync_api')
from browser_support import open_app, settle
from synthetic_view import synthetic_view


def _named_brokers():
    from datetime import date
    import streamlit as st
    from portfolio_app.interface.views.derivatives.option_entry_ui import _cash_account
    from portfolio_app.ledger.account_journal import Account, Event, Journal

    labels = {'a': 'Desk', 'b': 'Desk', 'c': 'Desk · a', 'd': 'Desk · a · 1',
              'e': 'New broker account', 'f': 'Separate'}
    journal = Journal(accounts=tuple(Account(k, v) for k, v in labels.items()), events=tuple(
        Event('fund-' + k, '2025-01-02', 'cash_open', account_id=k, currency='USD', amount=100)
        for k in labels))
    result, new = _cash_account(st, journal.accounts)
    if result and result != new and st.button('Check broker'):
        st.caption('Selected ' + result)


def test_searchable_broker_labels_resolve_to_the_selected_strategy_account(tmp_path):
    with synthetic_view(tmp_path, _named_brokers) as url, browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 390, 'height': 850})
        open_app(page, url)
        box = page.get_by_role('combobox', name='Cash account')
        for label, identity in [('Desk · a', 'c'), ('Desk · a · 2', 'a'), ('New broker account', 'e')]:
            box.click()
            option = page.get_by_role('option', name=label, exact=True)
            playwright.expect(option).to_have_count(1)
            option.click()
            settle(page)
            page.get_by_role('button', name='Check broker').press('Enter')
            playwright.expect(page.get_by_text('Selected ' + identity, exact=True)).to_be_visible()
        box.click()
        box.fill('No such account')
        playwright.expect(page.get_by_role('option', name='Desk · a', exact=True)).to_have_count(0)
        box.press('Escape')
        assert not page.get_by_test_id('stException').count()
        browser.close()


def exercise_options(page, root):
    def click(label):
        page.get_by_text(label, exact=True).first.click()
        settle(page)

    def apply_template(label):
        click('Templates')
        panel = page.locator('.st-key-option_template_panel')
        playwright.expect(panel.get_by_role('combobox')).to_have_count(0)
        templates = panel.get_by_role('radiogroup').first
        playwright.expect(templates.get_by_role('radio').first).to_have_text('Vertical spread')
        choice = templates.get_by_role('radio', name=label, exact=True)
        if not choice.is_checked():
            choice.click()
            settle(page)
        click('Replace legs')

    def choose(label, index=0):
        page.get_by_role('combobox').nth(index).click()
        page.get_by_role('option', name=label, exact=True).click()
        settle(page)

    def fill(label, value, index=0):
        box = page.get_by_label(label, exact=True).nth(index)
        box.fill(str(value))
        box.press('Tab')
        settle(page)

    def content(text):
        playwright.expect(page.locator('body')).to_contain_text(text)
        playwright.expect(page.locator('[data-testid=stException]')).to_have_count(0)

    click('Positions')
    playwright.expect(page.get_by_role('button', name='Options', exact=True)).to_have_count(0)
    click('More actions')
    click('Option strategies')
    click('Add option')
    popup = page.get_by_role('dialog')
    playwright.expect(popup.get_by_role('radio', name='Option', exact=True)).to_be_checked()
    playwright.expect(popup.get_by_role('radio', name='Listed US contracts')).to_be_checked()
    search = popup.get_by_role('searchbox', name='Underlying')
    # On a second visit, a native EUR default used to remove search on the next keystroke.
    for label in ('Listed investment', 'Option'):
        popup.get_by_role('radio', name=label, exact=True).click()
        settle(page)
    playwright.expect(popup.get_by_role('combobox', name='Premium currency')).to_have_value('USD')
    playwright.expect(popup.get_by_role('radio', name='Listed US contracts')).to_be_checked()
    frame = popup.bounding_box()
    playwright.expect(search).to_be_visible()
    playwright.expect(popup.locator('.results article')).to_have_count(0)
    playwright.expect(popup.get_by_role('combobox', name='Expiry', exact=True)).to_be_disabled()
    playwright.expect(popup.get_by_role('combobox', name='Strike 1')).to_be_disabled()
    def contract_columns():
        controls = [popup.get_by_label(f'{label} 1', exact=True) for label in ('Side', 'Contracts', 'Call or put', 'Strike')]
        return [(box['x'], box['width']) for box in (control.bounding_box() for control in controls)]

    single_leg = contract_columns()
    click('Add leg')
    assert contract_columns() == single_leg
    click('Remove leg 2')
    assert contract_columns() == single_leg
    apply_template('Vertical spread')
    assert contract_columns() == single_leg
    playwright.expect(popup.get_by_role('combobox', name='Side 2')).to_have_value('Sell')
    search.fill('amzn')
    playwright.expect(popup.locator('.results-heading')).to_have_text('Search results')
    # Correcting an edit within one debounce interval must recover the results
    # even when the final query is identical to the last server value.
    search.evaluate('''input => {
        for (const value of ['amznx', 'amzn']) {
            input.value = value;
            input.dispatchEvent(new Event('input', {bubbles:true}));
        }
    }''')
    playwright.expect(search).to_be_visible()
    playwright.expect(popup.locator('.results-heading')).to_be_visible()
    playwright.expect(popup.get_by_role('button', name='Continue to trade details')).to_be_disabled()
    popup.get_by_role('button', name='Select AMZN · Example issuer').click()
    settle(page)
    playwright.expect(popup.locator('.listing-summary')).to_contain_text('USD')
    playwright.expect(popup.get_by_text('Structure', exact=True)).to_have_count(0)
    grid = popup.locator('.st-key-option_expiry_grid_1')
    playwright.expect(grid).to_be_visible()
    expanded = popup.bounding_box()
    assert all(expanded[axis] == frame[axis] for axis in ('x', 'y', 'width'))
    bounds = grid.bounding_box()
    assert bounds['y'] + bounds['height'] <= expanded['y'] + expanded['height']
    click('0DTE')
    playwright.expect(grid.get_by_text('0 DTE', exact=False)).to_be_visible()
    playwright.expect(grid.get_by_text('7 DTE', exact=False)).to_have_count(0)
    grid.get_by_role('radio').click()
    settle(page)
    playwright.expect(popup.get_by_role('combobox', name='Strike 2')).to_be_enabled()
    apply_template('Calendar / diagonal')
    playwright.expect(popup.get_by_text('Change expiry 1', exact=True)).to_be_visible()
    playwright.expect(popup.get_by_text('Expiry 2', exact=True).first).to_be_visible()
    second = popup.locator('.st-key-option_expiry_grid_2')
    playwright.expect(second.get_by_text('7 DTE', exact=False)).to_be_visible()
    playwright.expect(second.get_by_text(' · 0 DTE', exact=False)).to_have_count(0)
    second.get_by_text('400 DTE', exact=False).click()
    settle(page)
    playwright.expect(popup.get_by_role('combobox', name='Strike 2')).to_be_visible()
    click('Change expiry 2')
    playwright.expect(second).to_be_visible()
    click('Change expiry 1')
    playwright.expect(grid).to_be_visible()
    playwright.expect(popup.get_by_role('combobox', name='Strike 2')).to_be_disabled()
    click('Change underlying')
    playwright.expect(search).to_be_visible()
    playwright.expect(popup.get_by_role('combobox', name='Side 1')).to_have_value('Sell')
    playwright.expect(popup.get_by_role('combobox', name='Strike 1')).to_be_disabled()
    search.fill('x')
    popup.get_by_role('button', name='Select X · Look up US contracts').click()
    settle(page)
    content('No matching standard contracts.')
    click('Manual entry')
    playwright.expect(popup.get_by_label('Listing ticker', exact=True)).to_have_value('X')
    popup.get_by_role('button', name='Cancel', exact=True).click()
    settle(page)
    playwright.expect(popup).to_have_count(0)
    click('Simulate')
    content('Model estimate')
    click('Back to positions')
    click('Add position')
    dialog = page.get_by_role('dialog')
    before = dialog.bounding_box()
    dialog.get_by_role('radio', name='Option', exact=True).click()
    settle(page)
    after = dialog.bounding_box()
    assert all(after[axis] == before[axis] for axis in ('x', 'y', 'width'))
    playwright.expect(dialog.get_by_text('Structure', exact=True)).to_have_count(0)
    click('Manual entry')
    apply_template('Vertical spread')
    fill('Listing ticker', 'SYN')
    for i, strike in enumerate([400, 450], 1):
        fill(f'Strike {i}', strike)
    click('Continue to trade details')
    details = dialog.bounding_box()
    playwright.expect(dialog.locator('[data-testid=stExpander]')).to_have_count(0)
    playwright.expect(dialog.get_by_label('Fees', exact=True)).to_have_value('0.00')
    playwright.expect(dialog.get_by_label('Taxes', exact=True)).to_have_value('0.00')
    playwright.expect(dialog.get_by_label('Strategy name (optional)', exact=True)).to_have_value(
        re.compile('SYN .*400 call / 450 call')
    )
    header = dialog.get_by_text('Premium per unit · USD').bounding_box()
    mode = dialog.get_by_role('radio', name='Per leg').bounding_box()
    assert abs(header['y'] - mode['y']) < 12
    playwright.expect(dialog.get_by_label('Account name')).to_have_count(0)
    dialog.get_by_role('combobox', name='Cash account', exact=True).click()
    page.get_by_role('option', name='New broker account', exact=True).click()
    settle(page)
    fill('Account name', 'Example broker')
    details = dialog.bounding_box()
    fill('Actual opening cash (USD)', 10000)
    fill('Strategy name (optional)', 'Synthetic spread')
    playwright.expect(dialog.get_by_label('Capital for returns (USD)')).to_have_count(0)
    playwright.expect(dialog.get_by_label('Broker trade ID')).to_have_count(0)
    playwright.expect(dialog.get_by_label('Deferred cash date')).to_have_count(0)
    fee = dialog.get_by_label('Fees', exact=True).bounding_box()
    premium = dialog.get_by_label('Premium per unit 1 (USD)', exact=True).bounding_box()
    assert fee['width'] < premium['width'] * 0.7
    contract = dialog.locator('.option-fill').first.bounding_box()
    assert premium['y'] <= contract['y'] + contract['height'] / 2 <= premium['y'] + premium['height']
    assert contract['x'] + contract['width'] <= premium['x']
    assert details['width'] == before['width']
    assert abs(details['x'] * 2 + details['width'] - page.viewport_size['width']) <= 2
    playwright.expect(dialog.get_by_text('Set settlement date or trade ID')).to_have_count(0)
    page.set_viewport_size({'width': 390, 'height': 844})
    settle(page)
    fee, tax = [dialog.get_by_label(label, exact=True).bounding_box() for label in ('Fees', 'Taxes')]
    assert abs(fee['y'] - tax['y']) < 2 and fee['x'] < tax['x']
    assert min(fee['width'], tax['width']) > 110
    assert fee['y'] > dialog.get_by_text('Trade date', exact=True).first.bounding_box()['y']
    page.set_viewport_size({'width': 1360, 'height': 1000})
    settle(page)
    fill('Premium per unit 1 (USD)', 35)
    fill('Premium per unit 2 (USD)', 15)
    click('Net premium')
    assert dialog.bounding_box()['width'] == details['width']
    click('Credit')
    fill('Total premium (USD)', 950)
    fill('Fees', 1.5)
    content('+$948.50')
    click('Per leg')
    playwright.expect(dialog.get_by_label('Premium per unit 1 (USD)', exact=True)).to_have_value('35.0000')
    content('-$2,001.50')
    click('Net premium')
    playwright.expect(dialog.get_by_role('radio', name='Credit')).to_be_checked()
    playwright.expect(dialog.get_by_label('Total premium (USD)', exact=True)).to_have_value('950.00')
    click('Per leg')
    fill('Fees', 0)
    click('Review transaction')
    summary = dialog.locator('.option-review')
    playwright.expect(summary).to_contain_text('Synthetic spread')
    playwright.expect(summary).to_contain_text('Example broker')
    playwright.expect(summary.locator('.cash')).to_contain_text('-$2,000.00')
    playwright.expect(summary.locator('.cash')).to_contain_text('$8,000.00')
    playwright.expect(summary.locator('.details')).to_contain_text('$10,000.00')
    playwright.expect(dialog.locator('[data-testid=stDataFrame]')).to_be_visible()
    assert dialog.bounding_box()['height'] < details['height']
    page.set_viewport_size({'width': 390, 'height': 520})
    playwright.expect(summary).to_be_visible()
    assert dialog.bounding_box()['height'] <= 520
    assert summary.evaluate('e => e.scrollWidth <= e.clientWidth')
    click('Edit trade')
    page.set_viewport_size({'width': 1360, 'height': 930})
    playwright.expect(dialog.get_by_label('Strategy name (optional)', exact=True)).to_have_value('Synthetic spread')
    click('Edit contracts')
    playwright.expect(dialog.get_by_role('combobox', name='Side 2')).to_have_value('Sell')
    playwright.expect(dialog.get_by_label('Strike 2', exact=True)).to_have_value('450.0000')
    click('Continue to trade details')
    click('Review transaction')
    content('-$2,000.00')
    click('Save transaction')
    content('3,000.00')
    assert page.locator('[data-testid=stPlotlyChart]').count()
    assert not load_journal(root)[0].option_strategies[0].funding
    choose('Capital')
    fill('Allocate + / release −', 2000)
    click('Review allocation')
    click('Save transaction')
    assert load_journal(root)[0].option_strategies[0].funding[0].amount == 2000
    choose('Prices & Greeks')
    for i, (price, delta) in enumerate([(55, 0.8), (23, 0.45)]):
        if i:
            page.set_viewport_size({'width': 390, 'height': 844})
            contracts = page.locator('.st-key-mark_contract').get_by_role('radio')
            playwright.expect(contracts.first).to_be_checked()
            contracts.first.press('ArrowRight')
            settle(page)
            playwright.expect(contracts.nth(1)).to_be_checked()
            playwright.expect(page.get_by_label('Long unit delta', exact=True)).to_have_value('')
            playwright.expect(page.get_by_label('Premium', exact=True)).to_have_value('')
            playwright.expect(page.get_by_label('Gamma', exact=True)).to_have_count(0)
            playwright.expect(page.get_by_label('Annual rate (%)', exact=True)).to_have_count(0)
            for label in ('Estimate Greeks', 'Broker Greeks per long unit'):
                page.get_by_role('checkbox', name=label, exact=True).press('Space')
                settle(page)
            playwright.expect(page.get_by_label('Gamma', exact=True)).to_be_visible()
            playwright.expect(page.get_by_label('Annual rate (%)', exact=True)).to_be_visible()
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
            page.set_viewport_size({'width': 1360, 'height': 1000})
        fill('Premium', price)
        fill('Spot', 420)
        fill('Long unit delta', delta)
        click('Save quote')
    content('Value 3,200.00')
    content('Gain 1,200.00')
    choose('Performance')
    content('Latest mark used')
    content('60.00%')
    click('Back to positions')
    expand = page.get_by_role('button', name='Expand Synthetic spread', exact=True)
    playwright.expect(expand).to_be_visible()
    expand.click()
    children = page.locator('tr[data-position-id^="contract:leg:"]')
    playwright.expect(children).to_have_count(2)
    assert any('-1' in row.inner_text() for row in children.all())
    page.get_by_role('button', name='Collapse Synthetic spread', exact=True).click()
    playwright.expect(children).to_have_count(0)
    expand.click()
    children.first.click()
    settle(page)
    playwright.expect(dialog).to_be_visible()
    playwright.expect(dialog).to_contain_text('Synthetic spread')
    playwright.expect(dialog.get_by_role('radio', name='Charts', exact=True)).to_be_checked()
    summary = dialog.locator('.st-key-position_summary')
    playwright.expect(summary).to_contain_text('€2,880.00')
    playwright.expect(summary).to_contain_text('Opening debit')
    playwright.expect(dialog.get_by_role('radio', name='Holdings', exact=True)).to_be_checked()
    playwright.expect(dialog.get_by_role('button', name='Performance details')).to_have_count(0)
    plot = dialog.locator('.js-plotly-plot')
    playwright.expect(plot).to_have_count(1)
    assert plot.evaluate("p => p.data.map(t => [t.type,t.name,t.y[0]])") == [
        ['scatter', 'Position value', 2880], ['scatter', 'Invested capital', 1800]]
    assert plot.evaluate('p => p.layout.shapes[0].x0 === p.data[0].x[0]')
    playwright.expect(dialog).not_to_contain_text('Max profit')
    playwright.expect(dialog).not_to_contain_text('Realized')
    period = dialog.get_by_role('radio', name='3M', exact=True)
    period.click()
    settle(page)
    dialog.get_by_role('radio', name='Underlying', exact=True).click()
    settle(page)
    playwright.expect(period).to_be_checked()
    playwright.expect(plot).to_contain_text('400 · Long call', timeout=12000)
    playwright.expect(plot).to_contain_text('450 · Short call')
    assert plot.evaluate("p => [p.data[0].name, p._fullLayout.yaxis.tickprefix]") == ['SYN', '$']
    assert plot.evaluate("p => p.layout.shapes.map(s => s.y0)") == [400, 450]
    assert plot.evaluate("p => Array.from(p.data[0].y)") == [410, 420]
    dialog.get_by_role('radio', name='Payoff', exact=True).click()
    settle(page)
    playwright.expect(dialog).to_contain_text('Max profit')
    playwright.expect(dialog).to_contain_text('Break-even')
    playwright.expect(plot).to_have_count(1)
    for tab, expected in [('Key metrics', None), ('Transactions', None), ('Details', 'Realized')]:
        dialog.get_by_role('radio', name=tab, exact=True).click()
        settle(page)
        if expected is None:
            playwright.expect(dialog).not_to_contain_text('Max profit')
            if tab == 'Key metrics':
                playwright.expect(dialog).to_contain_text('Delta · Effective shares')
                playwright.expect(dialog).to_contain_text('+35.00')
                playwright.expect(dialog.get_by_test_id('stDataFrame')).to_have_count(3)
            else:
                execution = dialog.locator('tr[data-transaction-id]').first
                playwright.expect(execution).to_contain_text('400 Call')
                playwright.expect(execution).to_contain_text('450 Call')
                playwright.expect(execution).to_contain_text('-$2,000.00')
                playwright.expect(dialog.get_by_role('checkbox')).to_have_count(0)
                execution.get_by_role('button').click()
                settle(page)
                playwright.expect(dialog).to_contain_text('Review correction')
                dialog.get_by_role('button', name='Back', exact=True).click()
                settle(page)
                playwright.expect(execution).to_be_visible()
        else:
            playwright.expect(dialog).to_contain_text(expected)
    dialog.get_by_role('button', name='Returns by period', exact=True).click()
    settle(page)
    playwright.expect(dialog).to_contain_text('Performance period')
    playwright.expect(dialog).to_contain_text('60.00%')
    dialog.get_by_role('button', name='Back', exact=True).click()
    settle(page)
    playwright.expect(dialog.get_by_role('radio', name='Details', exact=True)).to_be_checked()
    dialog.get_by_role('button', name='Close', exact=True).first.click()
    playwright.expect(dialog).to_be_hidden()
    settle(page)
    playwright.expect(children).to_have_count(2)
    page.get_by_role('button', name='Collapse Synthetic spread', exact=True).click()
    playwright.expect(expand).to_have_text('▸')
    click('Overview')
    overview = page.locator('tr[data-position-id^="leg:"]').first
    playwright.expect(overview).to_be_visible()
    # Long terms and even unbroken custom labels must fit without clipping the amounts.
    overview.evaluate('''row => {
        const label = row.querySelector('.hierarchy-label > span:last-child');
        label.firstChild.textContent = 'Synthetic vertical spread · ' + 'ABC'.repeat(50);
    }''')
    assert overview.evaluate('''row => {
        const box = row.closest('.scroll');
        return box.scrollWidth <= box.clientWidth && row.cells[0].scrollWidth <= row.cells[0].clientWidth;
    }''')
    overview.click()
    settle(page)
    playwright.expect(dialog.get_by_role('radio', name='Holdings', exact=True)).to_be_checked()
    playwright.expect(dialog.get_by_role('radio', name='Charts', exact=True)).to_be_checked()
    dialog.get_by_role('button', name='Close', exact=True).first.click()
    settle(page)
    click('Exposure')
    content('Exposure view')
    click('Positions')
    click('More actions')
    click('Option strategies')
    revision = load_journal(root)[1]
    click('Simulate')
    apply_template('Butterfly')
    content('Model estimate')
    content('Expiration payoff')
    assert revision == load_journal(root)[1]
    click('Strategies')
    choose('Close')
    fill('Fill price', 55)
    fill('Fill price', 23, 1)
    click('Review transaction')
    content('+$3,200.00')
    click('Save transaction')
    content('Closed')
    choose('Performance')
    content('60.00%')
    journal, _ = load_journal(root)
    assert replay(journal).cash[(journal.option_strategies[0].account_id, 'USD')] == 11200
    page.reload()
    page.get_by_text('Positions', exact=True).first.wait_for()
    settle(page)
    click('Positions')
    click('More actions')
    click('Option strategies')
    content('Realized 1,200.00')
    click('Exposure')
    content('Exposure view')
    click('Overview')
    click('Performance')
    content('Option strategies')
    click('Option strategies')
    click('Synthetic spread')
    content('Performance period')
    content('1,200.00')
    playwright.expect(dialog.get_by_role('button', name='Back', exact=True)).to_be_visible()
    dialog.get_by_role('button', name='Close', exact=True).first.click()
    playwright.expect(dialog).to_be_hidden()
    settle(page)
    playwright.expect(page.get_by_role('tab', name='Overview', exact=True)).to_have_attribute('aria-selected', 'true')
    click('Positions')
    page.set_viewport_size({'width': 390, 'height': 844})
    click('Simulate')
    content('Expiration payoff')


def test_option_review_mark_close_reload(tmp_path):
    root = tmp_path / 'invented'
    root.mkdir()
    invented(root)
    script = tmp_path / 'preview.py'
    script.write_text(
        'from pathlib import Path\nfrom portfolio_app.interface.ui import render_app\n'
        'from portfolio_app.market.prices import PriceService, StaticProvider\n'
        'from portfolio_app.market.history import HistoryResult, YahooHistoryProvider\n'
        'from datetime import date, timedelta\n'
        'closes = tuple((date.today() - timedelta(days=n)).isoformat() for n in (120, 4, 1))\n'
        'YahooHistoryProvider.history = lambda self, ticker, period: HistoryResult('
        'closes, (390., 410., 420.), "USD", "fresh")\n'
        'from portfolio_app.market.fx import HistoricalFX, DatedRate\n'
        'HistoricalFX.cached = lambda self, source, target, day: (DatedRate(.90, day, "Synthetic"), False)\n'
        'from portfolio_app.market.instruments import Instrument, InstrumentSearch\n'
        'from portfolio_app.market.option_market import NY, YahooOptions\n'
        f'{inspect.getsource(listed_chain)}\n'
        'InstrumentSearch.search = lambda self, q: [Instrument("AMZN", "Example issuer")] if q == "amzn" else []\n'
        'InstrumentSearch.details = lambda self, item: Instrument(item.ticker, item.name, currency="USD")\n'
        'from datetime import datetime\n'
        'today = datetime.now(NY).date()\n'
        'dates = tuple((today + timedelta(days=n)).isoformat() for n in (0, 7, 45, 200, 400))\n'
        'YahooOptions.expiries = lambda self, ticker: dates if ticker == "AMZN" else ()\n'
        'YahooOptions.chain = lambda self, ticker, expiry: listed_chain(ticker, expiry)\n'
        f'root = Path({str(root)!r})\n'
        'render_app(root, ignore_selection=True, price_service=PriceService(StaticProvider(root/"demo_prices.json")))\n'
    )
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    process = start_server(
        [
            sys.executable,
            '-m',
            'streamlit',
            'run',
            str(script),
            '--server.address=127.0.0.1',
            f'--server.port={port}',
            '--server.headless=true',
            '--server.fileWatcherType=none',
            '--browser.gatherUsageStats=false',
        ],
        stdout=subprocess.DEVNULL,
        stderr=None,
    )
    try:
        url = f'http://127.0.0.1:{port}'
        for _ in range(100):
            assert process.poll() is None
            try:
                urlopen(url + '/_stcore/health', timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        with browser_session() as runner:
            browser = runner.chromium.launch(
                executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox']
            )
            page = browser.new_page(viewport={'width': 1360, 'height': 1000})
            page.set_default_timeout(12000)
            page.goto(url)
            exercise_options(page, root)
            browser.close()
    finally:
        process.terminate()
        process.wait(timeout=10)
