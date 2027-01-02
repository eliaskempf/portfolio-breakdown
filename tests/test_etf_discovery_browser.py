"""Real app navigation using invented bond/rate funds and offline prices."""
from browser_support import open_app, select_tab
from browser_runtime import browser_session, start_server
from datetime import date
from dataclasses import replace
import os
import re
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pandas as pd
import pytest

from portfolio_app.funds.etf import FundSnapshot, load_funds
from portfolio_app.funds.etf_refresh import snapshot_key, write_json
from portfolio_app.funds.etf_sources import install_snapshot, publish_snapshot
from test_etf_discovery import Provider, FUND, invented_isin
from browser_support import settle_layout

playwright = pytest.importorskip('playwright.sync_api')


@pytest.fixture
def fund_page(tmp_path, request):
    full = install_snapshot(tmp_path / 'etfs', FUND, fetch=Provider())
    partial = replace(full, fund_id='partial', name='Invented partial bonds', isin=invented_isin(444), wkn='',
                      manifest_path=tmp_path / 'etfs/partial.yaml')
    partial_frame = full.constituents.iloc[:1].copy()
    partial_frame['name'] = 'Invented partial bond'
    partial_frame['constituent_id'] = 'partial:bond'
    partial_frame['isin'] = invented_isin(445)
    publish_snapshot(partial, partial_frame, full.as_of, notes='Partial breakdown: invented top holdings.')
    rate_isin = invented_isin(333)
    frame = pd.DataFrame([dict(constituent_id='overnight:invented', name='Invented overnight exposure', isin='', ticker='',
        weight=1., instrument_type='overnight_rate', exposure_kind='non_equity', market_currency='EUR')])
    basket = pd.DataFrame([dict(constituent_id='basket:a', name='Invented substitute bond', isin='', ticker='', weight=.9, instrument_type='bond'),
                           dict(constituent_id='basket:b', name='Invented substitute cash', isin='', ticker='', weight=.1, instrument_type='cash')])
    rate = FundSnapshot('rate', 'Invented overnight fund', rate_isin, (), date.min, 'https://example.invalid',
        pd.DataFrame(columns=['isin', 'constituent_id']), tmp_path / 'etfs/rate.yaml',
        asset_class='money_market', replication='synthetic', breakdown_basis='economic')
    publish_snapshot(rate, frame, date(2026, 1, 2), basket=basket)
    if getattr(request, 'param', '') == 'failed':
        saved = next(f for f in load_funds(tmp_path / 'etfs') if f.isin == FUND)
        write_json(tmp_path / '.cache/etf-refresh/status.json',
                   {FUND: dict(status='failed', error='Invented outage', snapshot=snapshot_key(saved),
                               checked_at='2026-01-03T14:00:00+00:00', attempted_at='2026-01-04T15:00:00+00:00')})
    (tmp_path / 'holdings.csv').write_text('id,name,isin,shares,instrument_type,manual_price,manual_price_currency,manual_price_date,quantity_unit\n'
        f'fund,Invented fund,{FUND},1,etf,100,EUR,2026-01-02,units\n'
        f'partial,Invented partial bonds,{partial.isin},1,etf,100,EUR,2026-01-02,units\n'
        f'rate,Invented overnight fund,{rate_isin},1,etf,100,EUR,2026-01-02,units\n')
    app = tmp_path / 'app.py'
    app.write_text('''from pathlib import Path
import time
from portfolio_app.interface.ui import render_app
from portfolio_app.market.prices import PriceService, UnavailableProvider
from portfolio_app.market.service import Market
from portfolio_app.funds.etf_refresh import RefreshCoordinator, coordinator

def check(fund):
    root = Path(__file__).parent
    (root / 'checking').touch()
    deadline = time.monotonic() + 20
    while not (root / 'complete').is_file():
        if time.monotonic() >= deadline:
            raise TimeoutError('Invented check did not finish')
        time.sleep(0.05)
    return fund

coordinator.refresh = check
coordinator.schedule = lambda *a, **kw: kw.get('force', False) and RefreshCoordinator.schedule(coordinator, *a, **kw)
Market.search = lambda self, query, limit: []
render_app(Path(__file__).parent, demo=False, ignore_selection=True, price_service=PriceService(UnavailableProvider()))
''')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    process = start_server([sys.executable, '-m', 'streamlit', 'run', str(app), '--server.address=127.0.0.1',
        f'--server.port={port}', '--server.headless=true', '--server.fileWatcherType=none', '--browser.gatherUsageStats=false'],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=tmp_path)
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
            page = browser.new_page(viewport={'width': 1440, 'height': 1100})
            open_app(page, f'http://127.0.0.1:{port}')
            select_tab(page, 'Exposure')
            page.get_by_role('table', name='Exposure assets', exact=True).wait_for()
            yield page
            browser.close()
    finally:
        process.terminate()
        process.wait(timeout=10)


def detail(page, asset, fund):
    table = page.get_by_role('table', name='Exposure assets', exact=True)
    table.get_by_role('button', name=f'Details for {asset}', exact=True).click()
    dialog = page.get_by_role('dialog')
    dialog.get_by_text(f'ETF breakdown: {fund}', exact=True).click()
    return dialog


def test_bond_summary_defaults_charts_and_security_details(fund_page):
    page = fund_page
    dialog = detail(page, 'Invented issuer bond one', 'Invented fund')
    def choose_summary(name):
        dialog.get_by_role('radio', name=name, exact=True).press('Space')
    dialog.get_by_role('radio', name='Issuer', exact=True).wait_for()
    playwright.expect(dialog.locator('.js-plotly-plot')).to_have_count(1)
    playwright.expect(dialog.locator('.js-plotly-plot')).to_be_visible()
    # Plotly upgrades must not expose cloud sharing for local portfolio charts.
    assert dialog.locator('.js-plotly-plot').evaluate('el => el._context.showSendToCloud') is False
    assert dialog.locator('.modebar-btn[data-attr="showSendToCloud"]').count() == 0
    choose_summary('Maturity')
    # The caption below is also present for Issuer. Wait for the new chart,
    # otherwise a previous rerun can still be rendering its chart.
    page.wait_for_function("""[...document.querySelectorAll('[role=dialog] .js-plotly-plot')]
        .some(chart => chart.layout?.yaxis?.title?.text === 'Maturity')""")
    playwright.expect(dialog.get_by_text('Calculated from holdings dated 2026-01-02; missing metadata remains Unknown.')).to_be_visible()
    choose_summary('Credit quality')
    playwright.expect(dialog.get_by_text('Provider aggregate', exact=False)).to_be_visible()
    dialog.get_by_role('radio', name='Holdings', exact=True).click()
    dialog.get_by_role('table', name='Invented fund holdings', exact=True).wait_for()
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_overnight_economic_view_and_separate_basket(fund_page):
    page = fund_page
    dialog = detail(page, 'Invented overnight exposure', 'Invented overnight fund')
    playwright.expect(dialog.get_by_text('100% economic representation', exact=False)).to_be_visible()
    playwright.expect(dialog.get_by_text('Invented overnight exposure. This represents', exact=False)).to_be_visible()
    playwright.expect(dialog.get_by_text('Solactive', exact=False)).to_have_count(0)
    dialog.get_by_role('radio', name='Holdings', exact=True).click()
    holdings = dialog.get_by_role('table', name='Invented overnight fund holdings', exact=True)
    playwright.expect(holdings).to_be_visible()
    playwright.expect(holdings.get_by_text('Invented substitute bond')).to_have_count(0)
    dialog.get_by_role('radio', name='Substitute basket', exact=True).click()
    playwright.expect(dialog.get_by_text('Net basket coverage', exact=False)).to_be_visible()
    playwright.expect(holdings).to_have_count(0)
    playwright.expect(dialog.get_by_test_id('stDataFrame')).to_be_visible()
    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
    # The expanded basket can still animate/scroll after the server becomes idle.
    page.wait_for_function("""() => !document.querySelector('[data-testid=stDialog]')
        .getAnimations({subtree: true}).some(animation => animation.playState === 'running'
            && animation.effect.getTiming().iterations !== Infinity)""")
    close = dialog.get_by_role('button', name='Close exposure details')
    close.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'})")
    close.evaluate('el => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
    close.click()
    playwright.expect(dialog).to_have_count(0)
    page.get_by_role('button', name='ETF sources', exact=True).click()
    playwright.expect(page.get_by_text('Set up a breakdown', exact=True)).to_be_visible()


def test_saved_breakdown_without_live_listing(fund_page):
    page = fund_page
    settle_layout(page)
    page.get_by_role('button', name='ETF sources', exact=True).click()
    dialog = page.get_by_role('dialog')
    playwright.expect(dialog.get_by_text('ETF breakdown: Invented fund', exact=True)).to_have_count(0)
    dialog.get_by_role('radio', name='Saved breakdowns', exact=True).click()
    dialog.get_by_text('ETF breakdown: Invented fund', exact=True).click()
    dialog.get_by_role('radio', name='Issuer', exact=True).wait_for()
    settle_layout(page)
    page.get_by_role('radio', name='Holdings', exact=True).click()
    playwright.expect(page.get_by_text('Fund composition is available independently of position pricing.')).to_be_visible()
    page.get_by_role('table', name='Invented fund holdings', exact=True).wait_for()
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


@pytest.mark.parametrize('fund_page', ['failed'], indirect=True)
def test_manual_source_drops_issuer_receipt_and_upload_stays_with_fund(fund_page, tmp_path):
    page = fund_page
    before = (tmp_path / 'holdings.csv').read_bytes()
    page.set_viewport_size(dict(width=390, height=844))
    settle_layout(page)
    page.get_by_role('button', name='ETF sources', exact=True).press('Enter')
    dialog = page.get_by_role('dialog')
    playwright.expect(dialog.get_by_text('Invented outage', exact=False)).to_be_visible()
    playwright.expect(dialog.get_by_text('Last successful check:', exact=False)).to_be_visible()
    playwright.expect(dialog.get_by_role('button', name='Refresh ETF holdings now')).to_be_enabled()
    dialog.get_by_role('radio', name='Set up a breakdown').press('Space')
    dialog.get_by_role('radio', name='Normalized holdings CSV').press('Space')
    isin = dialog.get_by_role('textbox', name='Fund ISIN')
    playwright.expect(isin).to_have_value(FUND)
    settle_layout(page)
    preview = dialog.get_by_role('button', name='Preview breakdown')
    upload = dialog.locator('input[type="file"]')
    csv = dict(name='invented.csv', mimeType='text/csv',
               buffer=b'constituent_id,name,ticker,isin,weight,instrument_type\nA,Invented holding,,,0.6,bond\n')
    upload.set_input_files(csv)
    playwright.expect(preview).to_be_enabled()
    dialog.get_by_role('radio', name='Invented fund', exact=True).press('ArrowRight')
    playwright.expect(isin).not_to_have_value(FUND)
    playwright.expect(preview).to_be_disabled()
    playwright.expect(dialog.get_by_text('invented.csv')).to_have_count(0)
    dialog.get_by_role('radio', name='Invented fund', exact=True).press('Space')
    playwright.expect(isin).to_have_value(FUND)
    settle_layout(page)
    fixed_income = dialog.get_by_role('radio', name='Fixed income', exact=True)
    fixed_income.press('Space')
    playwright.expect(fixed_income).to_be_checked()
    # Finish the class change before sending the file to the active fund's uploader.
    settle_layout(page)
    upload.set_input_files(csv)
    playwright.expect(preview).to_be_enabled()
    preview.press('Enter')
    save = dialog.get_by_role('button', name='Save breakdown')
    playwright.expect(save).to_be_visible()
    settle_layout(page)
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert dialog.evaluate('el => el.scrollWidth <= el.clientWidth + 1')
    save.press('Enter')
    playwright.expect(save).to_have_count(0)
    dialog.get_by_role('radio', name='Refresh', exact=True).press('Space')
    playwright.expect(dialog.get_by_role('button', name='Refresh ETF holdings now')).to_be_visible()
    playwright.expect(dialog.get_by_text('Invented outage', exact=False)).to_have_count(0)
    playwright.expect(dialog.get_by_text('Last successful check:', exact=False)).to_have_count(0)
    playwright.expect(dialog.get_by_text('Last attempt:', exact=False)).to_have_count(0)
    dialog.get_by_role('button', name='Close ETF sources').press('Space')
    playwright.expect(dialog).to_have_count(0)
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
    assert (tmp_path / 'holdings.csv').read_bytes() == before
    saved = next(f for f in load_funds(tmp_path / 'etfs') if f.isin == FUND)
    assert saved.provider == 'manual' and saved.asset_class == 'fixed_income'
    assert saved.constituents.name.tolist() == ['Invented holding']


@pytest.mark.parametrize('fund_page', ['failed'], indirect=True)
def test_retry_and_individual_choice_without_leaving_the_editor(fund_page, tmp_path):
    page = fund_page
    page.set_viewport_size(dict(width=390, height=844))
    settle_layout(page)
    open_sources = page.get_by_role('button', name='ETF sources', exact=True)
    open_sources.press('Space')
    dialog = page.get_by_role('dialog')
    failure = dialog.get_by_text('Invented outage', exact=False)
    playwright.expect(failure).to_be_visible()
    retry = dialog.get_by_role('button', name='Refresh ETF holdings now', exact=True)
    retry.press('Enter')
    playwright.expect(retry).to_be_disabled()
    assert (tmp_path / 'checking').is_file()
    (tmp_path / 'complete').touch()
    playwright.expect(retry).to_be_enabled(timeout=15000)
    playwright.expect(failure).to_have_count(0)
    playwright.expect(dialog.get_by_text('2026-01-03T14:00:00', exact=False)).to_have_count(0)
    playwright.expect(dialog.get_by_text('Last successful check:', exact=False).first).to_be_visible()
    settle_layout(page)
    for label in ('Refresh', 'Individual ETFs', 'Saved breakdowns', 'Set up a breakdown'):
        option = dialog.get_by_role('radio', name=label, exact=True)
        assert option.evaluate('el => el.getBoundingClientRect().right <= innerWidth')
    dialog.get_by_role('radio', name='Individual ETFs', exact=True).press('Space')
    world = dialog.get_by_role('switch', name='Invented fund', exact=True)
    playwright.expect(world).to_be_checked()
    world.press('Space')
    playwright.expect(world).not_to_be_checked()
    settle_layout(page)
    page.keyboard.press('Escape')
    playwright.expect(dialog).to_have_count(0)
    table = page.get_by_role('table', name='Exposure assets', exact=True)
    playwright.expect(table.get_by_role('button', name='Details for Invented fund', exact=True)).to_be_visible()
    settle_layout(page)
    open_sources.press('Enter')
    playwright.expect(dialog.get_by_text('1 ETF(s) remain whole instruments', exact=False)).to_be_visible()
    # The first caption precedes the remaining controls and dialog callbacks.
    playwright.expect(dialog.get_by_role('button', name='Close ETF sources')).to_be_visible()
    settle_layout(page)
    dialog.get_by_role('radio', name='Individual ETFs', exact=True).press('Space')
    playwright.expect(world).not_to_be_checked()
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_partial_bond_summary_shows_coverage_other_and_holdings(fund_page):
    page = fund_page
    dialog = detail(page, 'Invented partial bond', 'Invented partial bonds')
    playwright.expect(dialog.get_by_text('Partial holdings summary · 60.00% covered', exact=False)).to_be_visible()
    playwright.expect(dialog.locator('.js-plotly-plot')).to_be_visible()
    page.wait_for_function("""[...document.querySelectorAll('[role=dialog] .js-plotly-plot')]
        .some(chart => chart.data?.some(trace => trace.y?.includes('Other')))""")
    dialog.get_by_role('radio', name='Holdings', exact=True).click()
    table = dialog.get_by_role('table', name='Invented partial bonds holdings', exact=True)
    playwright.expect(table.get_by_text('Invented partial bonds / Other', exact=True)).to_be_visible()
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


@pytest.mark.parametrize('isin,ticker,exchange', [
    ('DE0005933931', 'EXS1.DE', 'Xetra'),
    ('LU1190417599', 'CSH2.PA', 'Euronext Paris'),
])
def test_isin_search_fills_verified_listing_identity(fund_page, isin, ticker, exchange):
    page = fund_page
    page.get_by_role('tab', name='Positions', exact=True).click()
    page.get_by_role('button', name=re.compile(r'Add position$')).click()
    dialog = page.get_by_role('dialog')
    dialog.get_by_role('searchbox', name='Find an investment', exact=True).fill(isin)
    selection = dialog.locator('.results article > button').first
    playwright.expect(selection).to_have_accessible_name(re.compile(f'^Select {re.escape(ticker)} .*EUR · {re.escape(exchange)}'))
    selection.click()
    playwright.expect(dialog.locator('.listing-summary strong')).to_have_text(ticker)
    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
    playwright.expect(dialog.locator('[data-testid=stExpander]')).to_have_count(0)
    playwright.expect(dialog.locator('.listing-summary')).to_contain_text(isin)
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
