"""Approved interface workflows, using only temporary invented workspaces."""
from browser_runtime import browser_session, start_server
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest
from portfolio_app.ledger import account_journal as ledger
from portfolio_app.interface.views.studies.generalized_studies_ui import save_study_settings
from portfolio_app.funds.leverage_settings import load_leverage_settings
from test_actual_portfolio import invented
from test_generalized_studies_ui import config
from test_leveraged_funds import invented_workspace
from browser_support import StreamlitReruns, select_tab, settle
from test_ux_browser import ux_page  # noqa: F401
from test_futures_freshness_browser import futures_page  # noqa: F401

playwright = pytest.importorskip('playwright.sync_api')


@pytest.fixture
def workflow_page(tmp_path):
    accounts = tmp_path / 'accounts'; accounts.mkdir()
    _, journal, _ = invented(accounts)
    journal = ledger.append_event(journal, ledger.Event('second-fee', '2026-01-02', 'fee', account_id='a',
        currency='EUR', position_id='p', amount=9))
    ledger.save_journal(accounts, journal, None)
    funds = tmp_path / 'funds'; funds.mkdir()
    invented_workspace(funds)
    script = tmp_path / 'app.py'
    script.write_text(f'''
import sys
sys.path.insert(0, {str(Path(__file__).parent)!r})
from pathlib import Path
import streamlit as st
from portfolio_app.ledger.account_journal import load_journal
from portfolio_app.interface.views.history.account_activity_ui import render_activity
from portfolio_app.interface.views.exposure.portfolio_exposure_ui import render_leverage_editor
from portfolio_app.portfolio.positions import read_snapshot
root=Path({str(tmp_path)!r})
st.set_page_config(layout='wide')
view=st.radio('Synthetic test view', ['Journal', 'Liabilities & funds'], horizontal=True)
if view == 'Journal':
    journal,revision=load_journal(root/'accounts')
    render_activity(root/'accounts', journal, revision, key='accounts_journal_')
else:
    render_leverage_editor(root/'funds', read_snapshot(root/'funds'/'holdings.csv').holdings)
''')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    with (tmp_path/'server.log').open('w') as log:
        process = start_server([sys.executable, '-m', 'streamlit', 'run', str(script),
            '--server.address=127.0.0.1', f'--server.port={port}', '--server.headless=true',
            '--server.fileWatcherType=none', '--browser.gatherUsageStats=false'], stdout=log, stderr=log)
        try:
            for _ in range(100):
                assert process.poll() is None
                try:
                    with urlopen(f'http://127.0.0.1:{port}/_stcore/health', timeout=1):
                        break
                except OSError:
                    time.sleep(.1)
            with browser_session() as runner:
                browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
                page = browser.new_page(viewport={'width': 1440, 'height': 1000})
                page.set_default_timeout(15000)
                page.reruns = StreamlitReruns(page, settle=settle, timeout_ms=15000)
                page.goto(f'http://127.0.0.1:{port}')
                playwright.expect(page.get_by_role('radio', name='Journal', exact=True)).to_be_checked()
                page.reruns.wait()
                settle(page)
                yield page, tmp_path
                browser.close()
        finally:
            process.terminate(); process.wait(timeout=10)


def select(page, label, name):
    open_select(page, label)
    page.get_by_role('option', name=name, exact=True).click()
    settle(page)


def open_select(page, label):
    control = page.get_by_role('combobox', name=label, exact=True)
    trigger = control.locator('xpath=..').get_by_role('button', name='Open', exact=True)
    control.scroll_into_view_if_needed()
    settle(page)  # Native menus close on scrolling; finish scrolling before opening.
    (trigger if trigger.count() else control).click()
    try:
        playwright.expect(control).to_have_attribute('aria-expanded', 'true', timeout=500)
    except AssertionError:
        # After scrolling a native combobox can consume the first click to focus.
        # Open from the now-focused control; never force clicks through overlays.
        control.click()


def fill(page, label, value):
    field = page.get_by_role('textbox', name=label, exact=True)
    field.fill(value); field.press('Enter'); settle(page)


def test_journal_review_cancel_save_and_stale_revision(workflow_page):
    page, root = workflow_page
    original = (root/'accounts'/ledger.FILE).read_bytes()
    page.get_by_text('Recorded transactions', exact=True).click(); settle(page)
    table = page.get_by_role('table', name='Recorded transactions')
    fees = table.get_by_role('row').filter(has=page.get_by_role('cell', name='Fee', exact=True))
    playwright.expect(fees).to_have_count(2)
    playwright.expect(table.get_by_role('columnheader', name='Date', exact=False)).to_have_attribute('aria-sort', 'descending')
    assert fees.first.get_attribute('data-position-id') == 'second-fee'
    fee = fees.filter(has=page.get_by_role('cell', name='8.00', exact=True))
    fee.focus()
    fee.press('Enter')
    settle(page)
    page.get_by_role('button', name='Correct entry', exact=True).click(); settle(page)
    playwright.expect(page.get_by_role('textbox', name='Corrected amount', exact=True)).to_have_value('8.00')
    fill(page, 'Corrected amount', '3')
    page.reruns.click(page, page.get_by_role('button', name='Review correction', exact=True))
    playwright.expect(page.get_by_role('button', name='Save correction', exact=True)).to_be_visible()
    assert (root/'accounts'/ledger.FILE).read_bytes() == original
    page.reruns.click(page, page.get_by_role('button', name='Cancel correction', exact=True))
    playwright.expect(page.get_by_role('button', name='Save correction', exact=True)).to_have_count(0)
    page.get_by_role('button', name='Correct entry', exact=True).click(); settle(page)
    fill(page, 'Corrected amount', '4')
    page.reruns.click(page, page.get_by_role('button', name='Review correction', exact=True))
    current, revision = ledger.load_journal(root/'accounts')
    external = ledger.append_event(current, ledger.Event('external', '2026-01-06', 'fee', account_id='a', currency='EUR', amount=1))
    ledger.save_journal(root/'accounts', external, revision)
    page.reruns.click(page, page.get_by_role('button', name='Save correction', exact=True))
    assert ledger.load_journal(root/'accounts')[0] == external
    playwright.expect(page.get_by_role('button', name='Save correction', exact=True)).to_have_count(0)
    page.reruns.click(page, page.get_by_role('button', name='Review correction', exact=True))
    page.reruns.click(page, page.get_by_role('button', name='Save correction', exact=True))
    saved, _ = ledger.load_journal(root/'accounts')
    assert saved.events[:-1] == external.events and saved.events[-1].replaces == 'fee'
    assert ledger.replay(saved).cash['a', 'EUR'] == 19986
    playwright.expect(page.get_by_text('Replacement:', exact=False)).to_be_visible()
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_named_liability_and_fund_controls(workflow_page):
    page, root = workflow_page
    page.reruns.click(page, page.get_by_text('Liabilities & funds', exact=True))
    records = page.get_by_text('Recorded liabilities & leveraged funds', exact=True)
    records.click()
    settle(page)
    liability_name = page.get_by_role('textbox', name='Liability name', exact=True)
    liability_name.fill('Invented reserve loan')
    records.click()
    settle(page)
    records.click()
    settle(page)
    playwright.expect(liability_name).to_have_value('Invented reserve loan')
    page.get_by_role('textbox', name='Account or lender', exact=True).fill('Invented lender')
    page.reruns.click(page, page.get_by_role('button', name='Save liability', exact=True))
    item = load_leverage_settings(root/'funds')[0].liabilities[0]
    assert item.balance_eur is None
    select(page, 'Liability', 'Invented reserve loan · Invented lender')
    playwright.expect(page.get_by_role('textbox', name='Liability name', exact=True)).to_have_value('Invented reserve loan')
    page.reruns.click(page, page.get_by_role('button', name='Remove liability', exact=True))
    keep_liability = page.get_by_role('button', name='Keep liability', exact=True)
    keep_liability.focus()
    page.keyboard.press('Tab')
    playwright.expect(page.get_by_role('button', name='Remove liability', exact=True).last).to_be_focused()
    page.reruns.click(page, keep_liability)
    assert load_leverage_settings(root/'funds')[0].liabilities == (item,)
    balance = page.get_by_role('textbox', name='Outstanding balance (EUR)', exact=True)
    balance.fill('0')
    balance.press('Tab')
    playwright.expect(balance).to_have_value('0')
    page.reruns.click(page, page.get_by_role('button', name='Save liability', exact=True))
    # The acknowledged save rebuilds the form from its new revision; retain
    # the displayed-value check as well as the persisted-file assertion.
    playwright.expect(balance).to_have_value('0.0')
    assert load_leverage_settings(root/'funds')[0].liabilities[0].balance_eur == 0
    playwright.expect(page.get_by_role('combobox', name='ETF position', exact=True)).to_have_value('Invented fund · Synthetic')
    page.get_by_role('textbox', name='Signed factor', exact=True).fill('-2')
    page.get_by_role('textbox', name='Source or method', exact=True).fill('Invented documented factor')
    page.reruns.click(page, page.get_by_role('button', name='Save fund factor', exact=True))
    settings = load_leverage_settings(root/'funds')[0]
    assert settings.liabilities[0].id == item.id and settings.fund_factors[0].factor == -2
    page.reruns.click(page, page.get_by_role('button', name='Remove recorded factor', exact=True))
    keep = page.get_by_role('button', name='Keep recorded factor', exact=True)
    keep.focus()
    page.keyboard.press('Tab')
    playwright.expect(page.get_by_role('button', name='Remove recorded factor', exact=True).last).to_be_focused()
    page.reruns.click(page, keep)
    assert load_leverage_settings(root/'funds')[0] == settings
    page.set_viewport_size({'width': 390, 'height': 844}); settle(page)
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_company_source_exclusions_and_clear_filters(ux_page):
    page, directory = ux_page
    holdings = directory / 'holdings.csv'
    header, *rows = holdings.read_text().splitlines()
    types = ['etf', 'etf', 'equity']
    holdings.write_text(f'{header},instrument_type\n' + ''.join(
        f'{row},{kind}\n' for row, kind in zip(rows, types, strict=True)))
    page.reload()
    select_tab(page, 'Exposure')

    filters = page.get_by_role('button', name='Filters', exact=True)
    filters.click()
    companies = page.get_by_text('Companies only', exact=True)
    companies.click()
    select(page, 'Exclude source categories', 'ETF core')
    page.keyboard.press('Escape')
    table = page.get_by_role('table', name='Company exposure', exact=True)
    playwright.expect(table).to_contain_text('Invented Satellite')
    playwright.expect(page.get_by_text('Selected stock universe:', exact=False)).to_contain_text('80.00')
    clear = page.get_by_role('button', name='Clear filters', exact=True)
    if not clear.is_visible():
        filters.click()
    clear.click()
    page.keyboard.press('Escape')
    assets = page.get_by_role('table', name='Exposure assets', exact=True)
    playwright.expect(assets).to_contain_text('Invented Global')
    playwright.expect(assets).to_contain_text('Invented Satellite')
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_study_results_precede_assumptions_and_inputs_stay_explicit(futures_page):
    page, root, _, _ = futures_page
    before = (root/ledger.FILE).read_bytes()
    save_study_settings(root, 'manual:EUR', config(), None)
    select_tab(page, 'Futures')
    page.get_by_role('radio', name='Studies', exact=True).click()
    settle(page)
    page.get_by_text('Cash after move', exact=True).wait_for()
    shock = page.get_by_role('slider', name='Market move')
    shock.focus()
    page.keyboard.press('ArrowRight')
    settle(page)
    playwright.expect(page.get_by_role('button', name='Run study')).to_have_count(0)
    page.get_by_role('radio', name='Advanced studies', exact=True).click()
    settle(page)
    assert page.get_by_role('tab', name='Futures', exact=True).evaluate(
        '(el) => getComputedStyle(el).color') == 'rgb(84, 112, 198)'
    run = page.get_by_role('button', name='Run study', exact=True)
    playwright.expect(run).to_be_disabled()
    playwright.expect(page.get_by_role('spinbutton', name='Signed scenario contracts')).to_have_value('2')
    playwright.expect(page.get_by_role('spinbutton', name='Broker cash · EUR')).to_have_value('23992.00')
    page.get_by_role('button', name='Try example').click()
    settle(page)
    playwright.expect(run).to_be_enabled()
    run.focus()
    page.keyboard.press('Enter')
    settle(page)
    chart = page.locator('.js-plotly-plot')
    playwright.expect(chart).to_have_count(1)
    playwright.expect(page.get_by_text('Funding policy comparison', exact=True)).to_be_visible()
    page.get_by_role('radio', name='No transfers', exact=True).focus()
    page.keyboard.press('ArrowRight')
    settle(page)
    playwright.expect(page.get_by_role('radio', name='Top up from bank', exact=True)).to_be_checked()
    for heading in ('Policy components', 'Path accounting details'):
        playwright.expect(page.get_by_text(heading, exact=True)).to_be_visible()
    playwright.expect(chart).to_have_count(1)
    page.set_viewport_size({'width': 610, 'height': 850})
    settle(page)
    playwright.expect(run).to_be_visible()
    playwright.expect(chart).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    page.set_viewport_size({'width': 1440, 'height': 1100})
    page.get_by_role('radio', name='Manual contract', exact=True).press('Space')
    settle(page)
    page.get_by_role('button', name='Run study', exact=True).click(); settle(page)
    chart = page.locator('.js-plotly-plot')
    playwright.expect(chart).to_have_count(1)
    assumptions = page.get_by_text('Cash, collateral and currency', exact=True)
    assert chart.bounding_box()['y'] < assumptions.bounding_box()['y']
    playwright.expect(page.get_by_role('textbox', name='Product identifier', exact=True)).to_have_value('SYNTHETIC')
    playwright.expect(page.get_by_text('Observed settlements', exact=True)).to_have_count(0)
    page.get_by_role('radio', name='Historical proxy reconstruction', exact=True).press('Space')
    settle(page)
    proxy = page.get_by_role('button', name='Load free proxy and dated FX', exact=True)
    playwright.expect(proxy).to_be_disabled()
    fill(page, 'Optional free proxy ticker', 'SYNTHETIC')
    playwright.expect(proxy).to_be_enabled()
    page.get_by_role('radio', name='Historical settlements', exact=True).press('Space')
    settle(page)
    playwright.expect(proxy).to_have_count(0)
    playwright.expect(page.get_by_role('textbox', name='Settlement price source', exact=True)).to_have_value('')
    page.get_by_role('radio', name='Funding policy cohorts', exact=True).press('Space')
    settle(page)
    playwright.expect(page.get_by_role('textbox', name='Optional free proxy ticker', exact=True)).to_have_value('SYNTHETIC')
    playwright.expect(page.get_by_role('spinbutton', name='Cohort observations', exact=True)).to_be_visible()
    page.get_by_role('radio', name='Forward Monte Carlo', exact=True).press('Space')
    settle(page)
    playwright.expect(chart).to_have_count(1)
    assumptions.click(); settle(page)
    playwright.expect(page.get_by_role('spinbutton', name='Allowed settlement-currency debit', exact=True)).to_be_visible()
    field = page.get_by_role('spinbutton', name='Signed scenario contracts', exact=True)
    field.fill('2'); field.press('Enter'); settle(page)
    playwright.expect(page.get_by_text('Inputs changed. Run the study to refresh the results.', exact=True)).to_be_visible()
    playwright.expect(chart).to_have_count(0)
    assert (root/ledger.FILE).read_bytes() == before


def test_pending_cash_shows_only_fields_used_by_the_receipt(futures_page):
    from browser_support import select_tab
    page, root, journal, _ = futures_page
    select_tab(page, 'Futures')
    select(page, 'Action', 'Receive pending cash')
    playwright.expect(page.get_by_text('Cash value date', exact=True)).to_have_count(0)
    select(page, 'Action', 'Fee')
    playwright.expect(page.get_by_text('Cash value date', exact=True)).to_be_visible()
    page.reruns.click(page, page.get_by_role('radio', name='Cash & financing', exact=True))
    select(page, 'Cash action', 'Receive pending cash')
    playwright.expect(page.get_by_role('combobox', name='Currency', exact=True)).to_have_count(0)
    select(page, 'Cash action', 'Deposit / withdrawal')
    playwright.expect(page.get_by_role('combobox', name='Currency', exact=True)).to_be_visible()
    assert ledger.load_journal(root)[0] == journal
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_journal_selection_and_draft_survive_main_app_navigation(futures_page):
    from browser_support import select_tab
    page, root, journal, _ = futures_page
    select_tab(page, 'Futures')
    page.get_by_text('Recorded transactions', exact=True).click(); settle(page)
    table = page.get_by_role('table', name='Recorded transactions')
    trade = table.get_by_role('row').filter(has=page.get_by_role('cell', name='Trade', exact=True)).first
    trade.click(); settle(page)
    page.get_by_role('button', name='Back to transactions', exact=True).click(); settle(page)
    table.get_by_role('row').filter(has=page.get_by_role('cell', name='Fee', exact=True)).first.click(); settle(page)
    page.get_by_role('button', name='Correct entry', exact=True).click(); settle(page)
    fill(page, 'Corrected amount', '3')
    select_tab(page, 'Exposure')
    select_tab(page, 'Futures')
    playwright.expect(page.get_by_role('textbox', name='Corrected amount', exact=True)).to_have_value('3')
    page.get_by_role('button', name='Review correction', exact=True).click(); settle(page)
    playwright.expect(page.get_by_text('Accounting effects', exact=True)).to_be_visible()
    page.get_by_role('button', name='Cancel correction', exact=True).click(); settle(page)
    page.get_by_role('button', name='Correct entry', exact=True).click(); settle(page)
    playwright.expect(page.get_by_role('textbox', name='Corrected amount', exact=True)).to_have_value('8.00')
    assert ledger.load_journal(root)[0] == journal


def test_shared_study_requires_isolated_cash(futures_page, tmp_path):
    from dataclasses import replace
    from test_futures_strategies import POOL, pair
    from portfolio_app.ledger.futures_strategy import combine_investments
    from portfolio_app.ledger.account_observations import bind_mark, save_observations
    from portfolio_app.derivatives.derivative_types import PriceObservation

    page, root, _, _ = futures_page
    fixture = tmp_path / 'pair'
    fixture.mkdir()
    _, journal = pair(fixture)
    journal = combine_investments(journal, replace(POOL, start='2026-01-02'))
    ledger.save_journal(root, journal, ledger.load_journal(root)[1])
    marks = {p.id: bind_mark(journal, p.id, PriceObservation(p.contract_id, '2026-01-03', price))
             for p, price in zip(journal.positions, (1050, 810))}
    save_observations(root, marks, {}, None)
    page.reload()
    page.get_by_role('tab', name='Futures', exact=True).wait_for()
    select_tab(page, 'Futures')
    page.get_by_role('radio', name='Studies', exact=True).click()
    settle(page)
    page.get_by_role('radio', name='Advanced studies', exact=True).click()
    settle(page)
    assert page.get_by_role('tab', name='Futures', exact=True).evaluate(
        '(el) => getComputedStyle(el).color') == 'rgb(84, 112, 198)'
    playwright.expect(page.get_by_text('Single contract only.', exact=False)).to_be_visible()
    page.get_by_role('radio', name='OTHER · 2027-03-19', exact=True).press('Space')
    settle(page)
    playwright.expect(page.get_by_role('spinbutton', name='Signed scenario contracts')).to_have_value('-1')
    playwright.expect(page.get_by_role('spinbutton', name='Broker cash · EUR')).to_have_value('')
    playwright.expect(page.get_by_role('button', name='Run study')).to_be_disabled()
    for label, amount in [('Broker cash · EUR', '2000'), ('Initial / contract', '1000'), ('Maintenance / contract', '800')]:
        field = page.get_by_role('spinbutton', name=label, exact=True)
        field.fill(amount)
        field.press('Enter')
        settle(page)
    playwright.expect(page.get_by_role('button', name='Run study')).to_be_enabled()
    assert ledger.load_journal(root)[0] == journal
