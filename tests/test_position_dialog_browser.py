"""Delayed invented prices must update the chart without rebuilding its dialog."""
from browser_runtime import browser_session, start_server
import os
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest

playwright = pytest.importorskip('playwright.sync_api')


def test_background_completion_keeps_position_dialog_and_page_stable(tmp_path):
    (tmp_path/'holdings.csv').write_text('id,name,ticker,shares,acquisition_price,acquisition_currency\ninvented,Invented Holding,SYNTH,10,10,EUR\n')
    app=tmp_path/'app.py'
    app.write_text('''
from pathlib import Path
from threading import Event
import streamlit as st
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.interface.views.positions.position_ui import request_position, render_position_dialog
from portfolio_app.market.history import HistoryResult
from portfolio_app.interface.ui import render_market_status
from portfolio_app.market.market_data import coordinator
import portfolio_app.interface.views.positions.position_detail as detail
root=Path(__file__).parent
st.session_state.runs=st.session_state.get('runs',0)+1
st.html(f'<span id="page-runs">{st.session_state.runs}</span>')
class InventedHistory:
    def __init__(self): self.release=Event()
    def pending(self,*args):
        if not (root/'history-ready').exists():return True
        self.release.set()
        return coordinator.pending(root,'invented-refresh')
    def get(self,*args,**kwargs):
        if self.pending():return HistoryResult()
        return HistoryResult(('2024-01-01','2024-01-02'),(10.,11.),'EUR','cached')
@st.cache_resource
def history():return InventedHistory()
detail.history_for=lambda _:history()
if not st.session_state.get('scheduled'):
    release = history().release
    coordinator.request(root,'invented-refresh',lambda:release.wait(60),channel='valuation')
    st.session_state.scheduled=True
render_market_status(root,coordinator.channel_state(root,'valuation')[0])
from portfolio_app.market.prices import PriceService, UnavailableProvider
render_position_dialog(root/'holdings.csv',read_snapshot(root/'holdings.csv'),{},demo=False,
                       prices=PriceService(UnavailableProvider()))
# The opener exercises fragment navigation once its target is registered.
st.button('Open position',on_click=request_position,args=('position-0',))
''')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    process=start_server([sys.executable,'-m','streamlit','run',str(app),
        '--server.address=127.0.0.1',f'--server.port={port}','--server.headless=true',
        '--server.fileWatcherType=none','--browser.gatherUsageStats=false'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:urlopen(f'http://127.0.0.1:{port}/_stcore/health',timeout=1);break
            except OSError:time.sleep(.1)
        with browser_session() as p:
            browser=p.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'),args=['--no-sandbox'])
            page=browser.new_page();page.set_default_timeout(10000)
            page.goto(f'http://127.0.0.1:{port}')
            market_pending=page.get_by_text('Updating prices in the background',exact=False)
            market_pending.wait_for()
            page.get_by_role('button',name='Open position',exact=True).click()
            dialog=page.get_by_role('dialog');dialog.wait_for()
            dialog.evaluate('el=>window.originalDialog=el')
            dialog.get_by_text('Updating market-price history in the background…',exact=True).wait_for()
            (tmp_path/'history-ready').touch()
            assert not page.get_by_test_id('stException').count(), page.get_by_test_id('stException').all_text_contents()
            dialog.get_by_test_id('stPlotlyChart').wait_for()
            dialog.get_by_test_id('stPlotlyChart').evaluate('el=>window.originalChart=el')
            page.wait_for_timeout(2500)
            assert page.locator('#page-runs').inner_text()=='1'
            assert dialog.evaluate('el=>el===window.originalDialog')
            assert dialog.get_by_test_id('stPlotlyChart').evaluate('el=>el===window.originalChart')
            assert dialog.get_by_test_id('stPlotlyChart').count()==1
            assert not page.get_by_test_id('stException').count()
            dialog.get_by_role('button',name='Close',exact=True).last.click()
            playwright.expect(dialog).to_have_count(0)
            browser.close()
    finally:
        process.terminate();process.wait(timeout=10)


@pytest.mark.parametrize('language, close_label, dismiss_with', [
    ('en', 'Close', 'footer'), ('de', 'Schließen', 'footer'),
    ('en', 'Close', 'escape'), ('de', 'Schließen', 'header'), ('en', 'Close', 'backdrop'),
    ('en', 'Close', 'reopen'),
])
def test_position_close_survives_an_in_flight_page_refresh(tmp_path, language, close_label, dismiss_with):
    from portfolio_app.localization import save_choice
    save_choice('language', language)
    from streamlit.proto.ForwardMsg_pb2 import ForwardMsg
    from test_history_data_browser import history_page
    from browser_support import settle

    (tmp_path/'holdings.csv').write_text('id,name,shares,acquisition_price,acquisition_currency\ninvented,Invented,1,1,EUR\n')
    script = tmp_path/'app.py'
    script.write_text("""
from pathlib import Path
import streamlit as st
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.interface.shared.widget_language import configure_widget_language
from portfolio_app.interface.shared.presentation import CSS
from portfolio_app.interface.views.positions.position_ui import render_position_dialog, request_position

root = Path(__file__).parent
st.session_state.runs = st.session_state.get('runs', 0) + 1
configure_widget_language()
st.html(CSS)
render_position_dialog(root/'holdings.csv', read_snapshot(root/'holdings.csv'), {}, demo=True)
st.button('Open position', on_click=request_position, args=('position-0',))
if st.button('Confirm main page action'):
    st.text('Main page action received')
st.text(f'Page renders: {st.session_state.runs}')
""")
    with history_page(script) as page:
        queued_messages = []
        delay_delivery = False
        rendered_open = False
        refresh_finished = False
        browser_socket = None

        def route(ws):
            nonlocal browser_socket
            browser_socket = ws
            server = ws.connect_to_server()

            def receive(payload):
                nonlocal rendered_open, refresh_finished
                if delay_delivery:
                    queued_messages.append(payload)
                    message = ForwardMsg.FromString(payload)
                    if message.WhichOneof('type') == 'delta' and message.delta.add_block.dialog.is_open:
                        rendered_open = True
                    if rendered_open and message.WhichOneof('type') == 'script_finished':
                        refresh_finished = True
                else:
                    ws.send(payload)

            server.on_message(receive)

        page.route_web_socket('**/_stcore/stream', route)
        page.reload()
        playwright.expect(page.get_by_text('Page renders: 1', exact=True)).to_be_visible()
        settle(page)
        opener = page.get_by_role('button', name='Open position')
        opener.click()
        dialog = page.get_by_role('dialog')
        close = dialog.get_by_role('button', name=close_label, exact=True).last
        if language == 'de':
            playwright.expect(dialog.get_by_role('radio', name='Kennzahlen', exact=True)).to_be_visible()
        playwright.expect(close).to_be_visible()
        settle(page)
        # Ordinary dismissal stays local, including when the same position is reopened.
        close.click()
        playwright.expect(dialog).to_have_count(0)
        settle(page)
        playwright.expect(page.get_by_text('Page renders: 1', exact=True)).to_be_visible()
        opener.click()
        playwright.expect(close).to_be_visible()
        settle(page)

        # A normal full refresh preserves an open dialog and its controls.
        page.keyboard.press('r')
        playwright.expect(page.get_by_text('Page renders: 2', exact=True)).to_be_attached()
        settle(page)
        playwright.expect(close).to_be_visible()

        # Delay delivery of the refresh to the browser. The server has already
        # rendered the open dialog when the user clicks its native Close button.
        delay_delivery = True
        page.keyboard.press('r')  # Streamlit's page rerun shortcut.
        deadline = time.monotonic() + 5
        while not refresh_finished and time.monotonic() < deadline:
            page.wait_for_timeout(10)
        assert refresh_finished
        instance_selector = '[class*="st-key-position_dialog_dismissal_"]'
        old_marker = dialog.locator(instance_selector).evaluate(
            "el => [...el.classList].find(name => name.startsWith('st-key-position_dialog_dismissal_'))")
        stale_refresh = queued_messages.copy()
        queued_messages.clear()
        if dismiss_with == 'escape':
            page.keyboard.press('Escape')
        elif dismiss_with == 'header':
            dialog.get_by_role('button', name=close_label, exact=True).first.click()
        elif dismiss_with == 'backdrop':
            page.get_by_test_id('stDialog').click(position={'x': 3, 'y': 3})
        else:
            close.click()
        playwright.expect(dialog).to_have_count(0)
        # Deliver only the stale open. The next click must reach the server
        # while the response acknowledging dismissal is still in flight.
        if dismiss_with == 'reopen':
            # Its opener may already have reached the server when this older
            # response is delivered to the browser.
            opener.click()
        elif dismiss_with == 'escape':
            page.get_by_text('Page renders: 2', exact=True).click()
        for payload in stale_refresh:
            browser_socket.send(payload)
        # Newer responses, including the idle signal, are still withheld.
        # Wait for the last element of the stale render itself.
        playwright.expect(page.get_by_text('Page renders: 3', exact=True)).to_be_attached()
        playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
        playwright.expect(dialog).to_have_count(0)
        if dismiss_with != 'reopen':
            page.get_by_role('button', name='Confirm main page action').click(timeout=5000)
        while queued_messages:
            batch = queued_messages.copy()
            queued_messages.clear()
            for payload in batch:
                browser_socket.send(payload)
        delay_delivery = False
        if dismiss_with == 'reopen':
            playwright.expect(dialog.locator(instance_selector + ':not(.' + old_marker + ')')).to_be_attached()
            settle(page)
            metrics = dialog.get_by_role('radio', name='Key metrics', exact=True)
            metrics.click()
            playwright.expect(dialog.get_by_role('button', name='Refresh', exact=True)).to_be_visible()
            close.click()
            playwright.expect(dialog).to_have_count(0)
            return
        playwright.expect(page.get_by_text('Main page action received', exact=True)).to_be_visible()
        playwright.expect(dialog).to_have_count(0)
