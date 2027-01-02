"""Real browser checks of normal-app futures freshness using invented data only."""
from browser_runtime import browser_session, start_server
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import os
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest
from portfolio_app.ledger import account_journal as ledger
from portfolio_app.derivatives.automatic_settlements import apply_archived_settlements
from portfolio_app.derivatives.derivative_market import make_contract
from portfolio_app.derivatives.derivative_types import PriceObservation
from portfolio_app.derivatives.futures_clock import business_date
from portfolio_app.derivatives.futures_quotes import record_result
from portfolio_app.derivatives.settlement_archive import SettlementArchive
from test_futures_investments import grouped
from test_ux_browser import assert_gain_color
from browser_support import StreamlitReruns, settle

NOW = datetime(2026, 1, 7, 12, tzinfo=timezone.utc)

playwright = pytest.importorskip('playwright.sync_api')


def preview_workspace(root):
    root.mkdir(exist_ok=True)
    _, journal, _ = grouped(root)
    contract = make_contract('FMWN','2027-03-19')
    journal = replace(journal, contracts=(contract,), positions=(replace(journal.positions[0],contract_id=contract.id),))
    ledger.save_journal(root,journal,None)
    now = NOW
    old = now-timedelta(days=2)
    mark = PriceObservation(contract.id,business_date(old).isoformat(),1020,kind='mark',source='Invented delayed quote',
                            observed_at=now.isoformat(),quote_at=old.isoformat(),delay_minutes=15)
    record_result(root,contract,mark,'Invented temporary outage',attempted_at=now,now=now)
    return journal,contract


def preview_script(root, before_render=''):
    return f'''
from pathlib import Path
from types import SimpleNamespace
from portfolio_app.interface.ui import render_app
from portfolio_app.market.prices import PriceService, StaticProvider
from portfolio_app.market.history import HistoryResult
from portfolio_app.derivatives.futures_quotes import collector as quotes
from portfolio_app.derivatives.settlement_collection import collector as settlements
from portfolio_app.funds.etf_refresh import coordinator
import portfolio_app.interface.views.history.market_history_ui as charts
from portfolio_app.derivatives.derivative_market import make_contract
from portfolio_app.interface.views.derivatives import contract_maturity_ui
contract_maturity_ui.listed_contracts = lambda product: (make_contract(product, '2027-06-18'),)
quotes.schedule = lambda *a, **kw: False
settlements.schedule = lambda *a, **kw: False
coordinator.schedule = lambda *a, **kw: False
charts.history_for = lambda _: SimpleNamespace(get=lambda *a, **kw: HistoryResult(
    ('2026-01-02','2026-01-05','2026-01-06'), (100., 105., 98.), 'EUR', 'cached',
    '2026-01-07', 'Invented market context'), pending=lambda *a: False)
root = Path({str(root)!r})
import portfolio_app.derivatives.futures_valuation as valuation
from datetime import datetime
valuation.utc_now = lambda: datetime.fromisoformat((root/'clock.txt').read_text())
from portfolio_app.workspace.atomic_file import staged_text
from portfolio_app.workspace.locking import write_lock
count = root/'app-renders.txt'
# Fast full reruns can overlap before either reaches render_app. Keep the
# diagnostic integer readable by polling tests and serialize every increment.
with write_lock(root/'.app-renders.lock'):
    next_count = str(int(count.read_text())+1 if count.exists() else 1)
    with staged_text(count, lambda handle: handle.write(next_count)) as staged:
        staged.replace(count)
{before_render}
render_app(root, demo=False, ignore_selection=True, price_service=PriceService(StaticProvider(root/'demo_prices.json')))
'''


@pytest.fixture(autouse=True)
def chart_finish_delivery(request, monkeypatch):
    """Omit a Chart finish from the driver observer, keeping real app rendering."""
    if not getattr(request, 'param', False):
        yield
        return
    from streamlit.proto.BackMsg_pb2 import BackMsg
    from streamlit.proto.ForwardMsg_pb2 import ForwardMsg
    sent, received = StreamlitReruns._sent, StreamlitReruns._received
    counts = {}
    state = dict(scope=None, omit=False, omitted=False)
    def _sent(self, payload):
        message = BackMsg.FromString(payload)
        if message.WhichOneof('type') == 'rerun_script':
            rerun = message.rerun_script
            if rerun.fragment_id and not rerun.is_auto_rerun:
                counts[rerun.fragment_id] = counts.get(rerun.fragment_id, 0) + 1
                # Settlements -> Contract history -> Chart in the same dialog.
                if counts[rerun.fragment_id] == 3:
                    state['scope'] = rerun.fragment_id
        sent(self, payload)
    def _received(self, payload):
        message = ForwardMsg.FromString(payload)
        kind = message.WhichOneof('type')
        if kind == 'new_session':
            state['omit'] = bool(state['scope']
                                 and state['scope'] in message.new_session.fragment_ids_this_run
                                 and not state['omitted'])
        elif (kind == 'script_finished' and state['omit']
              and message.script_finished in (ForwardMsg.FINISHED_FRAGMENT_RUN_SUCCESSFULLY,
                                               ForwardMsg.FINISHED_EARLY_FOR_RERUN)):
            state.update(omit=False, omitted=True)
            return
        received(self, payload)
    monkeypatch.setattr(StreamlitReruns, '_sent', _sent)
    monkeypatch.setattr(StreamlitReruns, '_received', _received)
    yield
    assert state['omitted'], 'Missing-finish regression did not exercise its fault'


@pytest.fixture
def futures_page(tmp_path, request):
    root = tmp_path/'synthetic'
    journal,contract = preview_workspace(root)
    script = tmp_path/'preview.py'
    script.write_text(preview_script(root, getattr(request, 'param', '')))
    (root/'clock.txt').write_text(NOW.isoformat())
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
    process = start_server([sys.executable,'-m','streamlit','run',str(script),
        '--server.address=127.0.0.1',f'--server.port={port}','--server.headless=true',
        '--server.fileWatcherType=none','--browser.gatherUsageStats=false'],
        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            assert process.poll() is None
            try:
                urlopen(f'http://127.0.0.1:{port}/_stcore/health',timeout=1);break
            except OSError:time.sleep(.1)
        with browser_session() as runner:
            browser=runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'),args=['--no-sandbox'])
            page=browser.new_page(viewport={'width':1440,'height':1100})
            page.set_default_timeout(20000)
            page.reruns = StreamlitReruns(page, settle=settle)
            page.goto(f'http://127.0.0.1:{port}')
            # Document load can precede the websocket and first app render.
            page.locator('tr[data-position-id="investment:synthetic"]').wait_for()
            page.reruns.wait()
            yield page,root,journal,contract
            browser.close()
    finally:
        process.terminate();process.wait(timeout=10)


@pytest.mark.parametrize('chart_finish_delivery', [False, True], indirect=True)
def test_stale_fresh_failure_settlement_and_popup_navigation(futures_page):
    page,root,journal,contract=futures_page
    row=page.locator('tr[data-position-id="investment:synthetic"]')
    row.wait_for();settle(page)
    playwright.expect(row.locator('summary')).to_contain_text('Stale')
    playwright.expect(row.locator('td.positive')).to_have_count(2)
    row.locator('summary').focus();page.keyboard.press('Enter')
    playwright.expect(row.locator('details')).to_have_attribute('open','')
    playwright.expect(row).to_contain_text('Invented temporary outage')
    playwright.expect(page.get_by_role('dialog')).to_have_count(0)
    page.reruns.click(page,page.get_by_role('tab',name='Positions',exact=True))
    row=page.locator('tr[data-position-id="investment:synthetic"]')
    playwright.expect(row.locator('summary')).to_contain_text('Stale')
    row.locator('td').first.click()
    dialog=page.get_by_role('dialog');dialog.wait_for();settle(page)
    playwright.expect(dialog.locator('.js-plotly-plot')).to_have_count(1)
    playwright.expect(dialog.get_by_text('Net P&L',exact=True)).to_be_visible()
    playwright.expect(dialog.locator('[class*="st-key-gain_positive_"]')).to_have_count(1)
    playwright.expect(dialog.get_by_text('Stale · 2d', exact=True)).to_be_visible()
    for view in ['Settlements','Contract history','Chart']:
        dialog.get_by_text(view,exact=True).first.click();settle(page)
        if view == 'Settlements':
            playwright.expect(dialog.get_by_role('button', name='Retrieve settlements')).to_be_visible()
        elif view == 'Contract history':
            playwright.expect(dialog.get_by_text('Contract accounting and price sources', exact=True)).to_be_visible()
        else:
            playwright.expect(dialog.locator('.js-plotly-plot')).to_have_count(1)
    dialog.get_by_role('button',name='Close',exact=True).filter(has_text='Close').click();settle(page)
    playwright.expect(dialog).to_have_count(0)
    # The execution fallback still shows the recorded fee as a loss.
    saved_quotes = root/'invented-saved-quotes.json'
    (root/'futures-quotes.json').rename(saved_quotes)
    page.reruns.click_full_rerun(page,page.get_by_role('button',name='Refresh prices'))
    row=page.locator('tr[data-position-id="investment:synthetic"]')
    playwright.expect(row.locator('summary')).to_contain_text('Recorded')
    playwright.expect(row.locator('td.negative')).to_have_count(1)
    saved_quotes.rename(root/'futures-quotes.json')
    now=NOW;stamp=now-timedelta(minutes=15)
    fresh=PriceObservation(contract.id,business_date(stamp).isoformat(),990,kind='mark',
        source='Invented delayed quote',observed_at=now.isoformat(),quote_at=stamp.isoformat(),delay_minutes=15)
    record_result(root,contract,fresh,'',attempted_at=now,now=now)
    page.reruns.click(page,page.get_by_role('button',name='Refresh prices'))
    row=page.locator('tr[data-position-id="investment:synthetic"]')
    playwright.expect(row.locator('summary')).to_have_count(0)
    assert row.locator('td.negative').count()==1
    assert ledger.load_journal(root)[0]==journal
    before_value=row.locator('td').nth(3).inner_text()
    day=business_date(now)-timedelta(days=1)
    while day.weekday()>4:day-=timedelta(days=1)
    SettlementArchive(root).record(contract,PriceObservation(contract.id,day.isoformat(),1005,source='Invented daily settlement'))
    assert apply_archived_settlements(root, today=NOW.date())==1
    assert apply_archived_settlements(root, today=NOW.date())==0
    page.reruns.click(page,page.get_by_role('button',name='Refresh prices'))
    assert row.locator('td').nth(3).inner_text()==before_value
    playwright.expect(row.locator('summary')).to_have_count(0)
    record_result(root,contract,None,'Invented refresh failure',attempted_at=NOW,now=NOW)
    page.reruns.click(page,page.get_by_role('button',name='Refresh prices'))
    playwright.expect(row.locator('summary')).to_have_count(0)
    assert row.locator('td[title]').evaluate_all("cells => cells.some(cell => cell.title.includes('Invented refresh failure'))")
    page.reruns.click(page,page.get_by_role('tab',name='Futures',exact=True))
    page.get_by_text('Marks & FX',exact=True).click();settle(page)
    page.get_by_role('textbox',name='Manual mark price',exact=True).fill('995')
    page.get_by_role('textbox',name='Manual mark price',exact=True).press('Enter');settle(page)
    playwright.expect(page.get_by_role('button',name='Save mark only',exact=True)).to_be_visible()
    page.reruns.click(page,page.get_by_role('tab',name='Overview',exact=True))
    page.set_viewport_size({'width':750,'height':1000});settle(page)
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


@pytest.mark.parametrize('last_trade', [False, True])
def test_closed_market_latest_session_has_compact_accessible_details(futures_page, last_trade):
    page, root, journal, contract = futures_page
    row = page.locator('tr[data-position-id="investment:synthetic"]')
    row.wait_for(); settle(page)
    # Polling reads this clock concurrently; never expose a truncated file.
    (root/'clock.next').write_text('2026-01-10T12:00:00+00:00')
    (root/'clock.next').replace(root/'clock.txt')
    SettlementArchive(root).record(contract, PriceObservation(contract.id, '2026-01-09', 1020,
        source='Invented settlement'))
    title = 'Settlement · 09 Jan · Market closed'
    if last_trade:
        now = datetime.fromisoformat('2026-01-10T12:00:00+00:00')
        record_result(root, contract, PriceObservation(contract.id, '2026-01-09', 1025,
            kind='mark', source='Invented last trade', quote_at='2026-01-09T19:00:00+00:00'),
            '', attempted_at=now, now=now)
        title = 'Market closed · Latest available quote'
    page.reruns.click(page, page.get_by_role('button', name='Refresh prices'))
    indicator = row.get_by_label('Valuation details', exact=True)
    playwright.expect(indicator).to_have_text('ⓘ')
    playwright.expect(row.locator('td').first.get_by_label('Valuation details')).to_have_count(1)
    playwright.expect(row.locator('td.number details')).to_have_count(0)
    playwright.expect(indicator).to_have_attribute('title', title)
    assert row.locator('td.positive').count() >= 1
    assert 'Settlement' not in row.inner_text()
    assert 'Stale' not in row.inner_text()
    indicator.focus(); page.keyboard.press('Enter')
    playwright.expect(row.locator('details')).to_have_attribute('open', '')
    playwright.expect(row).to_contain_text(title)
    playwright.expect(page.get_by_role('dialog')).to_have_count(0)
    page.reruns.click(page, page.get_by_role('tab', name='Positions', exact=True))
    row = page.locator('tr[data-position-id="investment:synthetic"]')
    playwright.expect(row.get_by_label('Valuation details', exact=True)).to_be_visible()
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_previous_settlement_keeps_gain_color_and_exposes_business_date(futures_page):
    page, root, _, contract = futures_page
    SettlementArchive(root).record(contract, PriceObservation(
        contract.id, '2026-01-06', 1010, source='Invented settlement'))
    page.reruns.click_full_rerun(page, page.get_by_role('button', name='Refresh prices'))
    value = page.locator('.st-key-overview_value')
    playwright.expect(value).to_contain_text('1 dated futures valuation')
    assert_gain_color(value.get_by_test_id('stMetricDelta'), positive=True)
    row = page.locator('tr[data-position-id="investment:synthetic"]')
    playwright.expect(row.locator('td.positive')).to_have_count(2)
    info = row.get_by_label('Valuation details', exact=True)
    playwright.expect(info).to_have_attribute('title', 'Settlement · 06 Jan · Not current')
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_provisional_mark_disclosed_until_official_settlement_arrives(futures_page):
    page, root, journal, contract = futures_page
    now = datetime.fromisoformat('2026-01-07T21:15:00+00:00')
    (root/'clock.next').write_text(now.isoformat())
    (root/'clock.next').replace(root/'clock.txt')
    mark = PriceObservation(contract.id, '2026-01-07', 1010, kind='provisional_settlement',
        source='Invented delayed feed', quote_at='2026-01-07T17:45:00+00:00', delay_minutes=15)
    record_result(root, contract, mark, '', attempted_at=now, now=now)
    row = page.locator('tr[data-position-id="investment:synthetic"]')
    playwright.expect(row.locator('summary')).to_contain_text('Provisional settlement · Market closed', timeout=15000)
    value = page.locator('.st-key-overview_value')
    playwright.expect(value).to_contain_text('1 estimated futures valuation')
    assert_gain_color(value.get_by_test_id('stMetricDelta'), positive=True)
    row.locator('summary').press('Enter')
    playwright.expect(row).to_contain_text('Official confirmation pending')
    playwright.expect(row).to_contain_text('Valuation only')
    before = value.get_by_test_id('stMetricValue').inner_text()
    SettlementArchive(root).record(contract, PriceObservation(contract.id, mark.date, mark.price))
    playwright.expect(row.get_by_label('Valuation details', exact=True)).to_have_attribute(
        'title', 'Settlement · 07 Jan · Market closed', timeout=15000)
    playwright.expect(value).not_to_contain_text('estimated futures valuation')
    playwright.expect(value.get_by_test_id('stMetricValue')).to_have_text(before)
    assert ledger.load_journal(root)[0] == journal
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)

def test_exposure_keyboard_shows_account_fx_and_unchanged_dates_on_narrow_screen(futures_page):
    """Check the rendered source table, including the values sent to the canvas."""
    import pyarrow as pa
    from streamlit.proto.ForwardMsg_pb2 import ForwardMsg
    from portfolio_app.ledger.account_observations import save_observations
    from browser_support import select_tab

    page, root, journal, _ = futures_page
    journal = ledger.append_events(journal, (
        ledger.Event('dollars', '2026-01-03', 'cash_open', account_id='a', currency='USD', amount=30),))
    ledger.save_journal(root, journal, ledger.load_journal(root)[1])
    save_observations(root, {}, {('EUR','USD'): dict(source_currency='EUR', target_currency='USD',
        rate='1.25', date='2026-01-03', source='Synthetic private note')}, None)
    select_tab(page, 'Exposure')
    sources = page.get_by_role('checkbox', name='Source positions & price details', exact=True)
    sources.focus()
    page.keyboard.press('Space')
    details = page.get_by_role('checkbox', name='Show price details', exact=True)
    playwright.expect(details).to_be_attached()
    settle(page)
    page.set_viewport_size(dict(width=390, height=820))
    tables = []

    def table_received(payload):
        if isinstance(payload, bytes):
            data = ForwardMsg.FromString(payload).delta.new_element.dataframe.arrow_data.data
            if data:
                rows = pa.ipc.open_stream(data).read_all()
                if 'Exchange rate source' in rows.column_names:
                    tables.append(rows.to_pandas())

    page.reruns.socket.on('framereceived', table_received)
    details.focus()
    page.keyboard.press('Space')
    playwright.expect(details).to_be_checked()
    settle(page)
    page.reruns.wait()
    assert not page.locator('[data-testid="stException"]').count()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert tables
    delivered = tables[-1]
    cash = delivered.loc[delivered.quote_currency.eq('USD')].iloc[0]
    assert cash.fx_status == 'manual' and cash.fx_to_reporting == .8
    assert cash['Exchange rate source'] == 'Manually set · EUR/USD 2026-01-03'
    assert 'Synthetic private note' not in delivered.to_csv()
    assert '2026-01-03' == cash.fx_observed_at
    assert 'Invented delayed quote' in delivered['Price source'].values


@pytest.mark.parametrize('language,width', [('en', 1320), ('de', 390)])
@pytest.mark.parametrize('with_mark', [True, False])
def test_contract_history_separates_terms_and_price_in_the_native_export(request, language, width, with_mark):
    import csv
    from browser_support import select_tab
    from portfolio_app.localization import catalog, save_choice

    save_choice('language', language)
    tr = catalog(language).gettext
    page, root, journal, contract = request.getfixturevalue('futures_page')
    if not with_mark:
        (root / 'futures-quotes.json').rename(root / 'saved-synthetic-quotes.json')
        page.reruns.click_full_rerun(page, page.get_by_role('button', name=tr('Refresh prices')))
    page.set_viewport_size(dict(width=width, height=920))
    page.evaluate('delete window.showSaveFilePicker')
    select_tab(page, tr('Positions'))
    row = page.locator('tr[data-position-id="investment:synthetic"]')
    row.locator('td').first.click()
    settle(page)
    dialog = page.get_by_role('dialog')
    view = dialog.get_by_role('radio', name=tr('Contract history'), exact=True)
    view.focus()
    page.keyboard.press('Space')
    settle(page)
    heading = dialog.get_by_text(tr('Contract accounting and price sources'), exact=True)
    playwright.expect(heading).to_be_visible()
    playwright.expect(dialog.get_by_test_id('stExpander')).to_have_count(0)
    playwright.expect(dialog.get_by_test_id('stException')).to_have_count(0)
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    grid = dialog.get_by_test_id('stDataFrame').last
    grid.scroll_into_view_if_needed()
    download = grid.get_by_role('button', name=tr('Download as CSV'), exact=True)
    download.focus()
    with page.expect_download() as downloading:
        page.keyboard.press('Enter')
    with downloading.value.path().open(encoding='utf-8-sig') as file:
        record, = csv.DictReader(file)
    assert f'Eurex · {contract.as_of}' in record.values()
    assert contract.expiry in record.values()
    if with_mark:
        assert 'Invented delayed quote' in record.values() and tr('Delayed price') in record.values()
        assert (NOW - timedelta(days=2)).isoformat() in record.values()
        assert NOW.isoformat() in record.values()
    else:
        assert tr('Recorded price') in record.values()
        assert 'Invented delayed quote' not in record.values() and NOW.isoformat() not in record.values()
    assert ledger.load_journal(root)[0] == journal
