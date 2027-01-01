"""Slow synthetic history calculations must not leave outgoing views on screen."""
from browser_runtime import browser_session, start_server
import os
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest
from portfolio_app.ledger.account_journal import save_journal
from portfolio_app.performance.history_observations import save_observations, ObservationStore, Observation
from test_history_download import setup
from browser_support import settle

playwright = pytest.importorskip('playwright.sync_api')


@pytest.mark.parametrize('pending_refresh', [False, True])
@pytest.mark.parametrize('viewport', [{'width':1440, 'height':1100}, {'width':1280, 'height':720}])
def test_position_view_switches_clear_old_content_and_keep_card_geometry(tmp_path, viewport, pending_refresh):
    from datetime import date, timedelta
    journal, _ = setup(tmp_path)
    save_journal(tmp_path, journal, None)
    save_observations(tmp_path, ObservationStore(tuple(
        Observation(str(i), 'price', 'position-0', stamp, 10+i, 'EUR')
        for i, stamp in enumerate(['2024-01-02', (date.today()-timedelta(days=5)).isoformat(), date.today().isoformat()]))
        + (Observation('fx', 'fx', 'GBP/EUR', '2024-01-02', 1, 'GBP', target='EUR'),)), None)
    script = tmp_path/'preview.py'
    script.write_text('''
from pathlib import Path
import time
import streamlit as st
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.interface.views.positions.position_ui import request_position, render_position_dialog
from portfolio_app.market.history import HistoryResult
from portfolio_app.interface.shared.presentation import apply_style
from portfolio_app.performance.personal_history_refresh import refresher, RefreshStatus
import portfolio_app.performance.history_view as history
import portfolio_app.interface.views.positions.position_detail as detail
root=Path(__file__).parent
if not hasattr(history, '_test_original'):
    history._test_original=history.history_view
    def delayed(*args, **kwargs):
        with (root/'calculations.txt').open('a') as f: f.write('chart\\n' if kwargs.get('include_points', True) else 'summary\\n')
        time.sleep(1)
        return history._test_original(*args, **kwargs)
    history.history_view=delayed
class InventedHistory:
    def pending(self,*args):return False
    def get(self,*args,**kwargs):return HistoryResult(('2024-01-02','2025-01-02'),(10.,11.),'EUR','cached')
detail.history_for=lambda _:InventedHistory()
refresher.request=lambda *a,**k:RefreshStatus()
apply_style()
st.button('Open position',on_click=request_position,args=('position-0',))
from portfolio_app.market.prices import PriceService, UnavailableProvider
render_position_dialog(root/'holdings.csv',read_snapshot(root/'holdings.csv'),{},demo=False,
                       prices=PriceService(UnavailableProvider()))
''')
    script.write_text(script.read_text().replace('refresher.request=lambda *a,**k:RefreshStatus()',
        f'refresher.request=lambda *a,**k:RefreshStatus(pending={pending_refresh})\nrefresher.pending=lambda _: {pending_refresh}'))
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    process = start_server([sys.executable, '-m', 'streamlit', 'run', str(script),
        '--server.address=127.0.0.1', f'--server.port={port}', '--server.headless=true',
        '--server.fileWatcherType=none', '--browser.gatherUsageStats=false'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                urlopen(f'http://127.0.0.1:{port}/_stcore/health', timeout=1); break
            except OSError:
                time.sleep(.1)
        with browser_session() as p:
            browser = p.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
            page = browser.new_page(viewport=viewport)
            page.goto(f'http://127.0.0.1:{port}')
            page.get_by_role('button', name='Open position', exact=True).click()
            dialog = page.get_by_role('dialog'); dialog.wait_for(); settle(page)
            assert (tmp_path/'calculations.txt').read_text().count('chart') == 1
            dialog.evaluate('e => window.originalDialog=e')
            metrics = dialog.get_by_test_id('stMetric')
            playwright.expect(metrics).to_have_count(3)
            dialog.locator('.js-plotly-plot').wait_for(); settle(page)
            dialog.evaluate('''e => {
                window.dialogBounds=[];
                const sample=()=>{
                    if(!e.isConnected)return;
                    const r=e.getBoundingClientRect();
                    window.dialogBounds.push({top:r.top,bottom:r.bottom});
                    window.dialogFrame=requestAnimationFrame(sample);
                };
                sample();
            }''')
            expected_summary = metrics.all_text_contents()
            assert dialog.get_by_test_id('stMetricLabel').all_text_contents() == ['Position value', 'Invested capital', 'Annualized return · all history']
            chart = dialog.locator('.js-plotly-plot')
            assert chart.evaluate('e=>e.layout.meta.historyInspection.metrics.length') == 0
            chart.scroll_into_view_if_needed()
            point = chart.evaluate('''e=>{
                const i=e.data[0].y.findLastIndex(v=>v!==null), r=e.getBoundingClientRect();
                return {x:r.x+e._fullLayout.xaxis._offset+e._fullLayout.xaxis.d2p(e.data[0].x[i]),
                        y:r.y+e._fullLayout.yaxis._offset+e._fullLayout.yaxis.d2p(e.data[0].y[i])};
            }''')
            page.mouse.move(point['x']-2, point['y'])
            playwright.expect(chart.locator('.hoverlayer')).to_contain_text('Total gain:')
            assert metrics.all_text_contents() == expected_summary
            page.mouse.move(0, 0)
            history_sizes = metrics.evaluate_all('es=>es.map(e=>({width:e.getBoundingClientRect().width,height:e.getBoundingClientRect().height}))')
            dialog.get_by_role('radio', name='Price', exact=True).click(); settle(page)
            if pending_refresh:
                page.wait_for_timeout(2300); settle(page)
            # A queued timer may retain the outgoing chart in its hidden fixed slot.
            # Only the selected Price chart may be visible to the user.
            visible_chart = dialog.locator('.js-plotly-plot:visible')
            playwright.expect(visible_chart).to_have_count(1)
            playwright.expect(metrics).to_have_count(3)
            visible_chart.wait_for(); settle(page)
            assert visible_chart.evaluate('e=>e.data[0].name') == 'Price'
            assert metrics.all_text_contents() == expected_summary
            price_sizes = metrics.evaluate_all('es=>es.map(e=>({width:e.getBoundingClientRect().width,height:e.getBoundingClientRect().height}))')
            for a, b in zip(history_sizes, price_sizes):
                assert a['width'] == pytest.approx(b['width'], abs=2)
                assert a['height'] == pytest.approx(b['height'], abs=2)
            assert (tmp_path/'calculations.txt').read_text().count('chart') == 1
            assert not dialog.get_by_text('Correct market data', exact=True).count()
            dialog.get_by_role('radio', name='Holdings', exact=True).click()
            page.wait_for_timeout(200)
            # Returning to cached holdings must remove or hide the old price chart.
            # Plotly can purge its data before React removes the chart element.
            # The inactive fixed slot uses display:none on an ancestor, which
            # does not change the chart's own computed visibility property.
            assert dialog.locator('.js-plotly-plot:visible').evaluate_all('es=>es.every(e=>e.data?.[0]?.name!=="Price")')
            settle(page)
            assert dialog.evaluate('e=>e===window.originalDialog')
            assert (tmp_path/'calculations.txt').read_text().count('chart') == 1
            assert metrics.all_text_contents() == expected_summary
            assert not dialog.get_by_text('Required inputs', exact=True).count()
            assert not dialog.get_by_text('History inputs', exact=True).count()
            dialog.get_by_role('radio', name='Transactions', exact=True).click(); settle(page)
            dialog.get_by_role('button', name='Review against portfolio', exact=True).click()
            apply_history = dialog.get_by_role('button', name='Apply history', exact=True)
            playwright.expect(apply_history).to_be_visible()
            settle(page)
            playwright.expect(dialog.get_by_role('checkbox')).to_have_count(0)
            playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
            # Short reviews fit their content. Long ones scroll inside the dialog.
            assert dialog.evaluate('e=>{const s=e.lastElementChild; return s.scrollHeight>=s.clientHeight && getComputedStyle(s).overflowY==="auto";}')
            if viewport['height'] == 720:
                assert dialog.evaluate('e=>e.lastElementChild.scrollHeight>e.lastElementChild.clientHeight')
                assert dialog.bounding_box()['height'] == pytest.approx(viewport['height'] - 48, abs=1)
            else:
                assert dialog.bounding_box()['height'] < viewport['height'] - 48
                assert dialog.evaluate('e=>e.lastElementChild.scrollHeight===e.lastElementChild.clientHeight')
            apply_history.scroll_into_view_if_needed()
            bounds = page.evaluate('cancelAnimationFrame(window.dialogFrame); window.dialogBounds')
            assert bounds and all(abs(b['top'] - 24) <= 1 for b in bounds), bounds
            assert all(b['bottom'] <= viewport['height'] - 23 for b in bounds), bounds
            # Evidence arriving while Price is selected updates the shared row
            # without a chart switch or a whole-dialog remount.
            from dataclasses import replace
            from portfolio_app.performance.history_observations import load_observations
            dialog.get_by_role('radio', name='History', exact=True).click(); settle(page)
            dialog.get_by_role('radio', name='Price', exact=True).click(); settle(page)
            annualized = metrics.filter(has_text='Annualized return').get_by_test_id('stMetricValue')
            playwright.expect(annualized).not_to_have_text('Unavailable')
            previous_return = annualized.inner_text()
            store, revision = load_observations(tmp_path)
            correction = Observation('correction', 'price', 'position-0', date.today().isoformat(), 15, 'EUR', replaces='2')
            save_observations(tmp_path, replace(store, observations=(*store.observations, correction)), revision)
            playwright.expect(annualized).not_to_have_text(previous_return, timeout=10000)
            assert dialog.evaluate('e=>e===window.originalDialog')
            page.wait_for_timeout(2300)
            assert (tmp_path/'calculations.txt').read_text().count('summary') == 2
            # A file edited in place can be temporarily invalid. Keep the last
            # complete view and recover even when the editor restores identical bytes.
            source = tmp_path/'account-journal.json'
            original = source.read_bytes()
            saved_metrics = metrics.all_text_contents()
            source.write_bytes(b'{"version":')
            warning = dialog.get_by_text('The updated portfolio could not be read. Showing the last valid position.')
            playwright.expect(warning).to_be_visible(timeout=10000)
            playwright.expect(metrics).to_have_count(3)
            settle(page)
            assert metrics.all_text_contents() == saved_metrics
            source.write_bytes(original)
            playwright.expect(warning).to_have_count(0, timeout=10000)
            settle(page)
            assert metrics.all_text_contents() == saved_metrics
            assert visible_chart.evaluate('e=>e.data[0].name') == 'Price'
            dialog.get_by_role('radio', name='Details', exact=True).click()
            dialog.get_by_text('Correct market data', exact=True).click()
            dialog.get_by_role('combobox', name='Correction', exact=True).wait_for(timeout=7000)
            assert not page.get_by_test_id('stException').count()
            dialog.get_by_role('button', name='Close', exact=True).first.click()
            playwright.expect(dialog).to_have_count(0)
            page.wait_for_timeout(2300)
            playwright.expect(dialog).to_have_count(0)
            browser.close()
    finally:
        process.terminate(); process.wait(timeout=10)
