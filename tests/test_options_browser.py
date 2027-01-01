"""One complete offline option lifecycle in the actual app, using invented data."""

import os
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest
from browser_runtime import browser_session, start_server
from portfolio_app.demo_data.demo import create_demo_data
from portfolio_app.ledger.account_journal import load_journal, replay

playwright = pytest.importorskip('playwright.sync_api')
from browser_support import open_app, settle
from synthetic_view import synthetic_view


def _named_brokers():
    from datetime import date
    import streamlit as st
    from portfolio_app.interface.views.derivatives.option_trade_ui import _account
    from portfolio_app.ledger.account_journal import Account, Event, Journal

    labels = {'a': 'Desk', 'b': 'Desk', 'c': 'Desk · a', 'd': 'Desk · a · 1',
              'e': 'New broker account', 'f': 'Separate'}
    journal = Journal(accounts=tuple(Account(k, v) for k, v in labels.items()), events=tuple(
        Event('fund-' + k, '2025-01-02', 'cash_open', account_id=k, currency='USD', amount=100)
        for k in labels))
    result = _account(journal, date(2025, 1, 3), None, 'test')
    if result and st.button('Check broker'):
        st.caption('Selected ' + result[2]('Example')[1].account_id)


def test_searchable_broker_labels_resolve_to_the_selected_strategy_account(tmp_path):
    with synthetic_view(tmp_path, _named_brokers) as url, browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 390, 'height': 850})
        open_app(page, url)
        for label, identity in [('Desk · a', 'c'), ('Desk · a · 2', 'a'), ('New broker account · e', 'e')]:
            control = page.get_by_text(label, exact=True)
            control.click()
            settle(page)
            page.get_by_role('button', name='Check broker').press('Enter')
            playwright.expect(page.get_by_text('Selected ' + identity, exact=True)).to_be_visible()
        search = page.get_by_role('textbox', name='Search · Broker')
        search.fill('No such account')
        search.press('Enter')
        playwright.expect(page.get_by_text('No matching rows.', exact=True)).to_be_visible()
        playwright.expect(page.get_by_role('button', name='Check broker')).to_have_count(0)
        search.fill('Desk · a · 2')
        search.press('Enter')
        page.get_by_role('button', name='Check broker').press('Enter')
        playwright.expect(page.get_by_text('Selected a', exact=True)).to_be_visible()
        assert not page.get_by_test_id('stException').count()
        browser.close()


def exercise_options(page, root):
    def click(label):
        page.get_by_text(label, exact=True).first.click()
        settle(page)

    def choose(label):
        controls = page.get_by_test_id('stRadio').filter(has_text='Strategy details')
        controls.get_by_role('radio', name=label, exact=True).press('Space')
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
    click('Options')
    click('Simulate')
    content('Model estimate')
    page.set_viewport_size({'width': 390, 'height': 844})
    page.get_by_role('radio', name='Enter ticker', exact=True).press('ArrowRight')
    settle(page)
    content('Select the exact holding.')
    playwright.expect(page.get_by_label('Listing ticker', exact=True)).to_have_count(0)
    selector = page.get_by_test_id('stRadio').filter(has_text='Select the exact holding.')
    selector.get_by_role('radio').first.press('Space')
    settle(page)
    content('Model estimate')
    playwright.expect(page.get_by_label('Listing ticker', exact=True)).to_have_count(0)
    page.get_by_role('radio', name='Held', exact=True).press('ArrowLeft')
    settle(page)
    playwright.expect(page.get_by_label('Listing ticker', exact=True)).to_be_visible()
    page.set_viewport_size({'width': 1360, 'height': 1000})
    click('Add option')
    content('Units per contract')
    content('Deferred cash date')
    content('Broker reference')
    fill('Account name', 'Example broker')
    fill('Actual opening cash', 10000)
    fill('Strategy name', 'Synthetic spread')
    fill('Allocate existing cash for returns (optional)', 2000)
    click('Vertical spread')
    fill('Listing ticker', 'SYN')
    for i, (strike, price) in enumerate([(400, 35), (450, 15)], 1):
        fill(f'Strike {i}', strike)
        fill(f'Premium {i}', price)
    click('Review transaction')
    content('Net cash -2000.00')
    click('Save transaction')
    content('3,000.00')
    assert page.locator('[data-testid=stPlotlyChart]').count()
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
    click('Exposure')
    content('Exposure view')
    click('Positions')
    revision = load_journal(root)[1]
    click('Simulate')
    click('Butterfly')
    content('Model estimate')
    content('Expiration payoff')
    assert revision == load_journal(root)[1]
    click('Strategies')
    choose('Close')
    fill('Fill price', 55)
    fill('Fill price', 23, 1)
    click('Review transaction')
    content('Net cash 3200.00')
    click('Save transaction')
    content('Closed')
    choose('Performance')
    content('60.00%')
    journal, _ = load_journal(root)
    assert replay(journal).cash[(journal.option_strategies[0].account_id, 'USD')] == 11200
    page.reload()
    click('Positions')
    click('Options')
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
    page.set_viewport_size({'width': 390, 'height': 844})
    click('Simulate')
    content('Expiration payoff')


def test_option_review_mark_close_reload(tmp_path):
    root = tmp_path / 'invented'
    create_demo_data(root)
    script = tmp_path / 'preview.py'
    script.write_text(
        'from pathlib import Path\nfrom portfolio_app.interface.ui import render_app\n'
        f'render_app(Path({str(root)!r}),demo=True,ignore_selection=True)\n'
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
