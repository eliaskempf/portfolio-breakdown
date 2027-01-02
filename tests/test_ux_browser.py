"""Full app regressions with invented positions and offline prices only."""
from browser_support import choose_appearance, open_app_menu
from browser_runtime import browser_session, start_server
import json
import os
import re
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest
import yaml

from browser_support import StreamlitReruns, select_tab, settle

playwright = pytest.importorskip('playwright.sync_api')




@pytest.mark.parametrize(('fragment', 'continuation'),
                         [(False, 'same'), (True, 'same'), (True, 'full'), (False, 'fragment')])
def test_text_commit_waits_for_acknowledged_run(fragment, continuation):
    """A real local socket gates lifecycle frames while the old DOM is idle."""
    from queue import Queue
    from threading import Thread
    from websockets.sync.server import serve
    from streamlit.proto.BackMsg_pb2 import BackMsg
    from streamlit.proto.ForwardMsg_pb2 import ForwardMsg

    ready = Queue()
    def session(run_id, scopes=None):
        message = ForwardMsg()
        message.new_session.script_run_id = run_id
        message.new_session.fragment_ids_this_run.extend(
            (('invented-fragment',) if fragment else ()) if scopes is None else scopes)
        return message.SerializeToString()
    def finished(status):
        return ForwardMsg(script_finished=status).SerializeToString()
    def gate(name):
        message = ForwardMsg()
        message.page_info_changed.query_string = name
        return message.SerializeToString()
    def handle(socket):
        ready.put(socket)
        for payload in socket:
            message = BackMsg.FromString(payload)
            if message.rerun_script.is_auto_rerun:
                socket.send(session('background', ('background',)))
                socket.send(finished(ForwardMsg.FINISHED_FRAGMENT_RUN_SUCCESSFULLY))
                socket.send(gate('background'))
            elif message.rerun_script.widget_states.widgets:
                socket.send(gate('request'))
            else:
                # Navigation can legitimately hand a full callback to a dialog
                # fragment or request a full rerun from a fragment. Establish
                # that acknowledged baseline BEFORE the serialized text edit.
                socket.send(session('initial', ('baseline-fragment',) if fragment else ()))
                socket.send(finished(ForwardMsg.FINISHED_EARLY_FOR_RERUN))
                socket.send(session('baseline-continuation', () if fragment else ('baseline-dialog',)))
                socket.send(finished(ForwardMsg.FINISHED_SUCCESSFULLY if fragment
                                     else ForwardMsg.FINISHED_FRAGMENT_RUN_SUCCESSFULLY))
    server = serve(handle, '127.0.0.1', 0)
    port = server.socket.getsockname()[1]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with browser_session() as runner:
            browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'),
                                             args=['--no-sandbox'])
            try:
                page = browser.new_page()
                page.set_default_timeout(10000)
                runs = StreamlitReruns(page, settle=settle)
                observations = []
                server_socket = None
                def send(*messages):
                    for message in messages:
                        server_socket.send(message)
                def poll():
                    automatic = BackMsg()
                    automatic.rerun_script.is_auto_rerun = True
                    automatic.rerun_script.fragment_id = 'background'
                    page.evaluate('payload => socket.send(new Uint8Array(payload))',
                                  list(automatic.SerializeToString()))
                def received(payload):
                    message = ForwardMsg.FromString(payload)
                    if message.WhichOneof('type') != 'page_info_changed':
                        return
                    name = message.page_info_changed.query_string
                    assert runs.request_seen and not runs.idle
                    if name == 'request':
                        # Server has sent no start/finish. The old helper still
                        # returns against the previous idle DOM.
                        settle(page)
                        assert not runs.idle
                        observations.append('old settle returned before acknowledgement')
                        poll()
                    elif name == 'background':
                        assert runs.error is None
                        if observations[-1] == 'early rerun did not complete commit':
                            observations.append('background after early rerun ignored')
                            final_scopes = (() if continuation == 'full' else ('next-fragment',)
                                            if continuation == 'fragment' else None)
                            send(session('accepted', final_scopes),
                                 finished(ForwardMsg.FINISHED_FRAGMENT_RUN_SUCCESSFULLY
                                          if continuation == 'fragment' or (fragment and continuation != 'full')
                                          else ForwardMsg.FINISHED_SUCCESSFULLY))
                            if continuation != 'same':
                                send(gate('cross-scope'))
                            return
                        observations.append('background completion ignored')
                        send(finished(ForwardMsg.FINISHED_SUCCESSFULLY), gate('unpaired'))
                    elif name == 'unpaired':
                        observations.append('unpaired finish ignored')
                        send(session('unrelated', ('unrelated',)),
                             finished(ForwardMsg.FINISHED_FRAGMENT_RUN_SUCCESSFULLY), gate('unrelated'))
                    elif name == 'unrelated':
                        observations.append('unrelated scope ignored')
                        send(session('interrupted'), finished(ForwardMsg.FINISHED_EARLY_FOR_RERUN), gate('early'))
                    elif name == 'early':
                        observations.append('early rerun did not complete commit')
                        poll()
                    elif name == 'cross-scope':
                        assert not runs._commit_complete
                        observations.append('cross-scope finish ignored')
                        send(session('correct-scope'), finished(ForwardMsg.FINISHED_FRAGMENT_RUN_SUCCESSFULLY
                             if fragment else ForwardMsg.FINISHED_SUCCESSFULLY))
                page.on('websocket', lambda socket: socket.on('framereceived', received))
                page.set_content('''<div data-testid="stApp" data-test-script-state="notRunning">
                    <div class="st-key-invented"><input aria-label="Invented value" value="before"></div>
                    </div>''')
                initial = BackMsg()
                initial.rerun_script.SetInParent()
                if fragment:
                    initial.rerun_script.fragment_id = 'baseline-fragment'
                changed = BackMsg()
                changed.rerun_script.widget_states.widgets.add(id='$$ID-synthetic-invented', string_value='after')
                if fragment:
                    changed.rerun_script.fragment_id = 'invented-fragment'
                page.evaluate('''({initial, changed, port}) => {
                    window.socket = new WebSocket(`ws://127.0.0.1:${port}/_stcore/stream`);
                    socket.onopen = () => socket.send(new Uint8Array(initial));
                    document.querySelector('input').onkeydown = event => {
                        if (event.key === 'Enter') socket.send(new Uint8Array(changed));
                    };
                }''', {'initial': list(initial.SerializeToString()), 'changed': list(changed.SerializeToString()), 'port': port})
                server_socket = ready.get(timeout=10)
                page.wait_for_function('window.socket.readyState === WebSocket.OPEN')
                runs.wait()
                field = page.get_by_role('textbox', name='Invented value')
                runs.commit_text(page, field, 'after')
                expected = ['old settle returned before acknowledgement',
                            'background completion ignored', 'unpaired finish ignored', 'unrelated scope ignored',
                            'early rerun did not complete commit', 'background after early rerun ignored']
                if continuation != 'same':
                    expected.append('cross-scope finish ignored')
                assert observations == expected
                assert runs.idle
                runs.commit_text(page, field, 'after')  # No-op does not need a request.
                assert observations == expected
                # New unsolicited work must clear a previously idle baseline.
                with runs.socket.expect_event('framereceived', predicate=lambda payload:
                        ForwardMsg.FromString(payload).WhichOneof('type') == 'new_session'):
                    send(session('later-background', ('background',)))
                assert not runs.idle
                send(finished(ForwardMsg.FINISHED_FRAGMENT_RUN_SUCCESSFULLY))
                runs.wait()
                assert runs.idle
            finally:
                browser.close()
    finally:
        server.shutdown()
        thread.join(timeout=10)
        assert not thread.is_alive()

@pytest.mark.parametrize('serialized', [False, True])
def test_navigation_waits_before_next_dialog_request(serialized):
    """The real Streamlit queue rewrites an unflushed finish as EARLY.

    Exposing the next control is insufficient: a second dialog request before
    that finish strands the earlier full request. Serialized clicks avoid the
    ambiguous sequence instead of acknowledging unrelated scopes.
    """
    from queue import Queue
    from threading import Thread
    from websockets.sync.server import serve
    from streamlit.proto.BackMsg_pb2 import BackMsg
    from streamlit.proto.ForwardMsg_pb2 import ForwardMsg
    from streamlit.runtime.forward_msg_queue import ForwardMsgQueue

    connections = Queue()
    pending = ForwardMsgQueue()
    requests = []
    def session(scope):
        message = ForwardMsg()
        message.new_session.script_run_id = 'invented-' + (scope or 'full')
        if scope:
            message.new_session.fragment_ids_this_run.append(scope)
        return message
    def finish(status):
        return ForwardMsg(script_finished=status)
    def gate(name):
        message = ForwardMsg()
        message.page_info_changed.query_string = name
        return message
    def send(socket, *messages):
        for message in messages:
            socket.send(message.SerializeToString())
    def handle(socket):
        connections.put(socket)
        for payload in socket:
            request = BackMsg.FromString(payload).rerun_script.query_string
            requests.append(request)
            if request == 'initial':
                send(socket, session(''), finish(ForwardMsg.FINISHED_SUCCESSFULLY))
            elif request == 'open':
                pending.enqueue(finish(ForwardMsg.FINISHED_FRAGMENT_RUN_SUCCESSFULLY))
                send(socket, session(''), finish(ForwardMsg.FINISHED_EARLY_FOR_RERUN),
                     session('dialog-host'), gate('visible'))
            elif request == 'next':
                pending.clear(retain_lifecycle_msgs=True, fragment_ids_this_run=['nested-dialog'])
                pending.enqueue(session('nested-dialog'))
                pending.enqueue(finish(ForwardMsg.FINISHED_FRAGMENT_RUN_SUCCESSFULLY))
                send(socket, *pending.flush(), gate('done'))
    server = serve(handle, '127.0.0.1', 0)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with browser_session() as runner:
            browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'),
                                             args=['--no-sandbox'])
            try:
                page = browser.new_page()
                page.set_default_timeout(10000)
                runs = StreamlitReruns(page, settle=settle)
                server_socket = None
                saw_unacknowledged_render = []
                def received(payload):
                    message = ForwardMsg.FromString(payload)
                    if message.WhichOneof('type') != 'page_info_changed':
                        return
                    if message.page_info_changed.query_string == 'visible':
                        assert not runs.idle
                        assert requests == ['initial', 'open']
                        saw_unacknowledged_render.append(True)
                        page.evaluate("document.querySelector('#next').hidden = false")
                        if serialized:
                            settle(page)
                            assert requests == ['initial', 'open']
                            # Release only after proving the next click has not
                            # occurred while its control is already rendered.
                            send(server_socket, *pending.flush())
                    else:
                        page.evaluate('window.done = true')
                page.on('websocket', lambda socket: socket.on('framereceived', received))
                page.set_content('''<div data-testid="stApp" data-test-script-state="notRunning">
                    <button id="open">Open</button><button id="next" hidden>Next</button></div>''')
                messages = {}
                for name, scope in [('initial', ''), ('open', ''), ('next', 'nested-dialog')]:
                    message = BackMsg()
                    message.rerun_script.query_string = name
                    message.rerun_script.fragment_id = scope
                    messages[name] = list(message.SerializeToString())
                page.evaluate('''({port, messages}) => {
                    window.socket = new WebSocket(`ws://127.0.0.1:${port}/_stcore/stream`);
                    socket.onopen = () => socket.send(new Uint8Array(messages.initial));
                    for (const name of ['open', 'next']) {
                        document.getElementById(name).onclick = () => {
                            // Defer the send until after this click's event task.
                            setTimeout(() => socket.send(new Uint8Array(messages[name])), 0);
                        };
                    }
                }''', {'port': server.socket.getsockname()[1], 'messages': messages})
                server_socket = connections.get(timeout=10)
                page.wait_for_function('window.socket.readyState === WebSocket.OPEN')
                runs.wait()
                for name in ['Open', 'Next']:
                    button = page.get_by_role('button', name=name, exact=True)
                    if serialized:
                        runs.click(page, button)
                    else:
                        button.click()
                        if name == 'Open':
                            page.get_by_role('button', name='Next', exact=True).wait_for()
                            settle(page)
                            assert not runs.idle
                page.wait_for_function('window.done === true')
                assert saw_unacknowledged_render == [True]
                assert requests == ['initial', 'open', 'next']
                assert runs.idle is serialized
                if not serialized:
                    assert set(runs._pending) == {''}
            finally:
                browser.close()
    finally:
        server.shutdown()
        thread.join(timeout=10)
        assert not thread.is_alive()


















@pytest.fixture
def ux_page(tmp_path, request):
    (tmp_path / 'holdings.csv').write_text(
        'position_key,id,name,ticker,shares,acquisition_price,acquisition_currency,account,bucket_id,within_bucket_target\n'
        'fund-a,a,Invented Global UCITS ETF Acc,SYNTH-A,2,80,EUR,First,core,0.6\n'
        'fund-b,b,Invented Regional UCITS ETF Acc,SYNTH-B,1,60,EUR,Second,core,0.4\n'
        'stock-c,c,Invented Satellite,SYNTH-C,1,50,EUR,First,active,1\n')
    (tmp_path / 'allocation.yaml').write_text(yaml.safe_dump({'version': 2, 'buckets': [
        dict(id='core', name='ETF core', target=.7), dict(id='active', name='Satellites', target=.3)]}))
    (tmp_path / 'demo_prices.json').write_text(json.dumps({'prices': {
        ticker: dict(price=price, currency='EUR', observed_at='2026-09-01T12:00:00+00:00')
        for ticker, price in [('SYNTH-A', 100), ('SYNTH-B', 50), ('SYNTH-C', 80)]}, 'fx': {}}))
    app = tmp_path / 'app.py'
    if getattr(request, 'param', '') == 'slow_purchase_selection_existing':
        for filename in ('holdings.csv', 'demo_prices.json'):
            path = tmp_path / filename
            path.write_text(path.read_text().replace('SYNTH-A', 'VVSM.DE'))
    setup = ''
    if getattr(request, 'param', '') in ('count_app_runs', 'company_details'):
        setup = """from pathlib import Path
with Path(__file__).with_name('full-runs.log').open('a') as counter:
    print('run', file=counter)
"""
    if getattr(request, 'param', '') == 'company_details':
        setup += """from portfolio_app.interface.views.analytics import portfolio_analytics_ui as analytics
if not hasattr(analytics, '_original_company_analysis'):
    analytics._original_company_analysis = analytics.load_company_analysis
    def count_company_analysis(*args, **kwargs):
        with Path(__file__).with_name('company-runs.log').open('a') as counter:
            print('analysis', file=counter)
        return analytics._original_company_analysis(*args, **kwargs)
    analytics.load_company_analysis = count_company_analysis
"""
    if getattr(request, 'param', '') == 'pending_fundamentals':
        from dataclasses import asdict
        from datetime import datetime, timedelta, timezone
        from portfolio_app.analytics.analytics_cache import AnalyticsCache
        from portfolio_app.analytics.fundamentals import normalize_info
        cache = AnalyticsCache(tmp_path / '.cache' / 'fundamentals', now=lambda: datetime.now(timezone.utc) - timedelta(days=2))
        for ticker in ('SYNTH-A', 'SYNTH-B', 'SYNTH-C'):
            cached = normalize_info(ticker, {'quoteType': 'EQUITY', 'trailingPE': 10.})
            cache.get('fundamentals-v1:' + ticker, lambda: asdict(cached))
        setup = """from pathlib import Path
import time
from portfolio_app.analytics.fundamentals import YahooFundamentalsProvider, normalize_info
from portfolio_app.interface.views.analytics import position_metrics_ui, metric_updates
root = Path(__file__).parent
with (root / 'full-runs.log').open('a') as runs:
    print('run', file=runs)
def fetch(self, ticker):
    (root / ('requested-' + ticker)).touch()
    deadline = time.monotonic() + 30
    while not (root / ('release-' + ticker)).exists():
        if time.monotonic() >= deadline:
            raise TimeoutError('Synthetic provider release timed out')
        time.sleep(.02)
    return normalize_info(ticker, {'quoteType': 'EQUITY', 'trailingPE': 20.})
YahooFundamentalsProvider.fetch = fetch
def metrics(holdings, directory, **options):
    return metric_updates.view_metrics(holdings, directory, **dict(options, demo=False))
position_metrics_ui.view_metrics = metrics
"""
    if str(getattr(request, 'param', '')).startswith('slow_purchase_selection'):
        # Keep intermediate DOM states observable even on a fast test machine.
        setup = '''import time
import streamlit as st
from portfolio_app.interface.views.positions import position_ui
if not hasattr(position_ui, '_original_remember_draft'):
    position_ui._original_remember_draft = position_ui._remember_draft
    def slow_remember():
        position_ui._original_remember_draft()
        if st.session_state.get('position_edit_search_applied') or st.session_state.get('position_edit_instrument'):
            time.sleep(.7)
    position_ui._remember_draft = slow_remember
'''
    if getattr(request, 'param', '') == 'planning_transitions':
        setup = """from pathlib import Path
import time
from portfolio_app.interface import ui
from portfolio_app.interface.views.portfolio import level_plan_ui
if not hasattr(ui, '_original_prepare'):
    root = Path(__file__).parent
    def pause(stage):
        if (root / ('pause-' + stage)).exists():
            deadline = time.monotonic() + 10
            while not (root / ('release-' + stage)).exists() and time.monotonic() < deadline:
                time.sleep(.02)
    ui._original_prepare = ui.prepare_application
    def measured_prepare(*args, **kwargs):
        with (root / 'valuation-calls').open('a') as log:
            log.write('1')
        pause('valuation')
        return ui._original_prepare(*args, **kwargs)
    ui.prepare_application = measured_prepare
    from portfolio_app.interface.shared.overview_navigation import ViewSources
    original_current = ViewSources.current
    def delayed_check(sources):
        pause('source-check')
        return original_current(sources)
    ViewSources.current = delayed_check
    original_solve = level_plan_ui._complete_plan
    def delayed_solve(*args, **kwargs):
        with (root / 'solve-calls').open('a') as log:
            log.write('1')
        pause('solve')
        return original_solve(*args, **kwargs)
    level_plan_ui._complete_plan = delayed_solve
"""
    if getattr(request, 'param', '') == 'delayed_category_draft':
        setup = """from pathlib import Path
import time
import streamlit as st
from portfolio_app.interface.views.portfolio import allocation_ui
if not hasattr(allocation_ui, '_original_bucket_editor'):
    allocation_ui._original_bucket_editor = allocation_ui._bucket_editor
    def delayed_editor(*args, **kwargs):
        root = Path(__file__).parent
        started = root / 'category-render-started'
        if (root / 'delay-category').exists() and not started.exists():
            started.touch()
            deadline = time.monotonic() + 10
            while not (root / 'release-category-render').exists() and time.monotonic() < deadline:
                st.session_state.get('main_tabs')  # Let a new request interrupt this render.
                time.sleep(.02)
        return allocation_ui._original_bucket_editor(*args, **kwargs)
    allocation_ui._bucket_editor = delayed_editor
"""
    # Opening the form for a future requests maturities immediately. Exercise
    # the manual-entry path without depending on the public product service.
    setup += """from portfolio_app.interface.views.derivatives import contract_maturity_ui
contract_maturity_ui.discover_contracts = lambda product: ()
"""
    app.write_text(setup + 'from pathlib import Path\nfrom portfolio_app.interface.ui import render_app\n'
                   'render_app(Path(__file__).parent, demo=True)\n')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    process = start_server([sys.executable, '-m', 'streamlit', 'run', str(app),
        '--server.address=127.0.0.1', f'--server.port={port}', '--server.headless=true',
        '--server.fileWatcherType=none', '--browser.gatherUsageStats=false', '--client.toolbarMode=viewer'],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                urlopen(f'http://127.0.0.1:{port}/_stcore/health', timeout=1); break
            except OSError:
                time.sleep(.1)
        with browser_session() as runner:
            browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 1440, 'height': 1000}, locale='en-US')
            page.streamlit_reruns = StreamlitReruns(page, settle=settle)
            page.set_default_timeout(10000)
            page.goto(f'http://127.0.0.1:{port}')
            page.locator('.js-plotly-plot').first.wait_for(timeout=45000)
            yield page, tmp_path
            browser.close()
    finally:
        if getattr(request, 'param', '') == 'pending_fundamentals':
            for ticker in ('SYNTH-A', 'SYNTH-B', 'SYNTH-C'):
                (tmp_path / ('release-' + ticker)).touch()
        process.terminate(); process.wait(timeout=10)


def click_slice(page, label, *, wait_for_rerun=False):
    chart = page.locator('.js-plotly-plot').first
    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
    page.wait_for_function("!!document.querySelector('.js-plotly-plot')?._ev?._events?.plotly_sunburstclick")
    text = chart.locator('text.slicetext').filter(has_text=re.compile(r'\s*'.join(map(re.escape, label.split()))))
    if wait_for_rerun:
        # Even the portfolio center sends a component event. The unchanged category
        # cannot tell us when its rerun is done and the next click is safe.
        page.streamlit_reruns.click(page, text, force=True)
        return
    # Plotly's SVG labels delegate pointer events to the slice underneath.
    # Wait for layout, retrying only when a rerun replaces the element before
    # a click has been dispatched.
    deadline = time.monotonic() + 10
    while True:
        try:
            text.scroll_into_view_if_needed()
            bounds = text.bounding_box()
            if bounds is not None:
                break
        except playwright.Error as error:
            if 'not attached to the DOM' not in str(error):
                raise
        if time.monotonic() >= deadline:
            raise AssertionError(f'Chart label did not settle: {label}')
    page.mouse.click(bounds['x'] + bounds['width'] / 2, bounds['y'] + bounds['height'] / 2)


def open_settings(page):
    # Metric text arrives before Streamlit finishes replacing the header. Opening
    # its popover during that rerun can lose the click when the header is replaced.
    playwright.expect(page.get_by_test_id('stApp')).to_have_attribute('data-test-script-state', 'notRunning')
    # A metric rerun can retain the already-open popover. Opening settings must
    # not toggle that visible panel closed before checking its controls.
    panel = page.get_by_role('dialog', name='Settings')
    if not panel.is_visible():
        open_app_menu(page, 'Settings')
    playwright.expect(panel).to_be_visible()


def assert_gain_color(locator, *, positive):
    color = locator.evaluate('el => getComputedStyle(el).color')
    channels = [int(value) for value in re.findall(r'\d+', color)[:3]]
    assert (channels[1] > channels[0]) if positive else (channels[0] > channels[1])


def test_native_field_help_wraps_within_a_phone_viewport(ux_page):
    page, _ = ux_page
    page.set_viewport_size({'width': 390, 'height': 850})
    select_tab(page, 'Rebalance')
    page.get_by_role('button', name='Help for Contribution (EUR)', exact=True).focus()
    tooltip = page.get_by_role('tooltip').filter(has_text='Additional money available for purchases')
    playwright.expect(tooltip).to_be_in_viewport(ratio=1)


@pytest.mark.parametrize('ux_page', ['count_app_runs'], indirect=True)
def test_overview_switch_reuses_snapshot_until_external_quote_changes(ux_page):
    page, directory = ux_page
    counter = directory / 'full-runs.log'
    value = page.locator('.st-key-overview_value').get_by_test_id('stMetric')
    playwright.expect(value).to_contain_text('€330.00')
    settle(page)
    before = counter.read_text()
    for mode in ('Performance', 'Allocation', 'Performance'):
        page.get_by_role('radio', name=mode, exact=True).click()
        panel = '.st-key-tour_performance' if mode == 'Performance' else '.st-key-overview_allocation'
        page.locator(panel + ' .main-svg').first.wait_for()
        settle(page)
        assert counter.read_text() == before
    quotes = directory / 'demo_prices.json'
    data = json.loads(quotes.read_text())
    data['prices']['SYNTH-A']['price'] = 110
    quotes.write_text(json.dumps(data))
    page.get_by_role('radio', name='Allocation', exact=True).click()
    playwright.expect(value).to_contain_text('€350.00')
    settle(page)
    assert len(counter.read_text().splitlines()) == len(before.splitlines()) + 1


def check_chart_fullscreen(page, chart):
    initial = chart.bounding_box()
    playwright.expect(chart.locator('.modebar-btn')).to_have_count(1)

    def check_button(button):
        playwright.expect(button).to_be_visible()
        assert button.evaluate("""el => {
            const group = el.parentElement;
            const target = el.getBoundingClientRect(), icon = el.querySelector('svg').getBoundingClientRect();
            return getComputedStyle(group).backgroundColor === 'rgba(0, 0, 0, 0)'
                && Math.abs(target.width - target.height) < 1
                && Math.abs(icon.left + icon.width / 2 - target.left - target.width / 2) < 1
                && Math.abs(icon.top + icon.height / 2 - target.top - target.height / 2) < 1;
        }""")

    expand = chart.get_by_role('button', name='Fullscreen', exact=True)
    check_button(expand)
    expand.focus()
    expand.press('Enter')
    close = page.get_by_role('button', name='Close fullscreen', exact=True)
    check_button(close)
    expanded_plot = page.locator('.js-plotly-plot').filter(has=close)
    page.wait_for_function("""el => el._fullLayout.height > innerHeight * 0.8
                             && el._fullLayout.width > innerWidth * 0.8""",
                           arg=expanded_plot.element_handle())
    close.click()
    playwright.expect(close).to_have_count(0)
    page.wait_for_function("([el, height]) => Math.abs(el._fullLayout.height - height) < 2",
                           arg=[chart.element_handle(), initial['height']])


def test_category_scope_performance_and_tab_roundtrip(ux_page):
    page, directory = ux_page
    value_card = page.locator('.st-key-overview_value').get_by_test_id('stMetric')
    playwright.expect(value_card).to_contain_text('€330.00')
    playwright.expect(value_card.get_by_test_id('stMetricDelta')).to_contain_text('+€60.00')
    assert_gain_color(value_card.get_by_test_id('stMetricDelta'), positive=True)
    playwright.expect(page.locator('.st-key-strategic_crumb_')).to_have_count(0)
    value_card.get_by_role('button', name='Show gain as percentage').click()
    playwright.expect(value_card.get_by_test_id('stMetricDelta')).to_have_text('Unavailable')
    open_settings(page)
    playwright.expect(page.get_by_role('radio', name='%', exact=True)).to_be_checked()
    page.keyboard.press('Escape')
    # The metric text can arrive before the rerun finishes attaching controls.
    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
    value_card.get_by_role('button', name='Show gain as amount').press('Enter')
    playwright.expect(value_card.get_by_test_id('stMetricDelta')).to_contain_text('+€60.00')
    open_settings(page)
    playwright.expect(page.get_by_role('radio', name='€', exact=True)).to_be_checked()
    page.keyboard.press('Escape')
    playwright.expect(page.get_by_test_id('stPopoverBody')).not_to_be_visible()
    settle(page)
    # Closing the menu can restore scroll between separate browser calls.
    # Compare viewport coordinates captured in the same layout.
    value_box, gain_box = value_card.evaluate("""card => ['stMetricValue', 'stMetricDelta'].map(
        id => card.querySelector('[data-testid="' + id + '"]').getBoundingClientRect().toJSON())""")
    assert gain_box['x'] >= value_box['x'] + value_box['width']
    assert abs(gain_box['y'] + gain_box['height']/2 - value_box['y'] - value_box['height']/2) < 12
    allocation = page.locator('.st-key-overview_allocation')
    check_chart_fullscreen(page, allocation.locator('.js-plotly-plot'))
    chart_box, summary_box, control_box = allocation.evaluate("""section => {
        const chart = section.querySelector('[data-testid="stPlotlyChart"]');
        const summary = section.querySelector('.st-key-overview_allocation_summary');
        const control = section.querySelector('.st-key-strategic_allocation_measure') || summary;
        return [chart, summary, control].map(el => el.getBoundingClientRect().toJSON());
    }""")
    assert summary_box['x'] >= chart_box['x'] + chart_box['width']
    assert abs(control_box['x'] - summary_box['x']) < 2
    assert abs(control_box['y'] - chart_box['y']) < 4
    page.get_by_role('tab', name='Positions', exact=True).click()
    playwright.expect(page.get_by_role('table', name='Positions', exact=True)).to_be_visible()
    page.get_by_role('tab', name='Overview', exact=True).click()
    playwright.expect(page.get_by_role('combobox', name='Category', exact=True)).to_be_visible()
    initial_colors = page.locator('.js-plotly-plot').first.evaluate('el => Object.fromEntries(el.data[0].ids.map((id,i) => [id,el.data[0].marker.colors[i]]))')
    click_slice(page, 'ETF core', wait_for_rerun=True)
    page.wait_for_function("document.querySelector('.js-plotly-plot')?.data?.[0]?.labels?.[0] === 'ETF core'")
    chart = page.locator('.js-plotly-plot').first
    assert chart.evaluate('el => el._fullData[0].customdata.slice(1).map(r => r[0]).sort()') == [.2, .8]
    colors = chart.evaluate('el => el.data[0].marker.colors.slice(1)')
    assert len(set(colors)) == 2
    selected_colors = chart.evaluate('el => Object.fromEntries(el.data[0].ids.map((id,i) => [id,el.data[0].marker.colors[i]]))')
    assert all(initial_colors[node] == color for node, color in selected_colors.items())
    playwright.expect(page.get_by_role('combobox', name='Category', exact=True)).to_have_value('ETF core')
    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
    value_card.get_by_role('button', name='Show gain as percentage').press('Space')
    playwright.expect(value_card.get_by_test_id('stMetricDelta')).to_have_text('Unavailable')
    playwright.expect(page.get_by_role('combobox', name='Category', exact=True)).to_have_value('ETF core')
    open_settings(page)
    page.streamlit_reruns.click(page, page.get_by_role('radio', name='€', exact=True))
    page.keyboard.press('Escape')
    playwright.expect(page.get_by_role('dialog', name='Settings')).to_have_count(0)
    playwright.expect(value_card.get_by_role('button', name='Show gain as percentage')).to_contain_text('+€30.00')
    click_slice(page, 'ETF core', wait_for_rerun=True)  # Center returns to the parent rather than zooming independently.
    # Streamlit can retain both Category controls while replacing the scoped
    # layout. Wait atomically for the new chart, value and unique control before
    # asking Playwright to apply a strict single-element assertion.
    page.wait_for_function("""() => {
        const categories = document.querySelectorAll('[role=combobox][aria-label="Category"]');
        return document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'
            && categories.length === 1 && categories[0].value === 'Portfolio'
            && document.querySelector('.js-plotly-plot')?.data?.[0]?.labels?.[0] === 'Portfolio';
    }""")
    playwright.expect(page.get_by_role('combobox', name='Category', exact=True)).to_have_value('Portfolio')
    click_slice(page, 'Portfolio', wait_for_rerun=True)  # Root center is a safe no-op.
    playwright.expect(page.get_by_role('combobox', name='Category', exact=True)).to_have_value('Portfolio')
    click_slice(page, 'ETF core', wait_for_rerun=True)
    playwright.expect(page.get_by_role('combobox', name='Category', exact=True)).to_have_value('ETF core')
    # Category is rendered before the view switch and chart. Wait for the
    # scoped rerun to finish so Performance is not clicked during replacement.
    page.wait_for_function("""() => {
        const categories = document.querySelectorAll('[role=combobox][aria-label="Category"]');
        return document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'
            && categories.length === 1 && categories[0].value === 'ETF core'
            && document.querySelector('.js-plotly-plot')?.data?.[0]?.labels?.[0] === 'ETF core';
    }""")
    page.get_by_role('radio', name='Performance', exact=True).click()
    playwright.expect(page.get_by_text('Category comparison · total known gain to date', exact=True)).to_be_visible()
    playwright.expect(page.get_by_role('table')).to_have_count(0)
    assert page.locator('.js-plotly-plot').first.evaluate('el => el.data[0].type') == 'bar'
    playwright.expect(page.get_by_role('radio', name='Gain', exact=True)).to_be_checked()
    assert chart.evaluate('el => el.data[0].customdata[0].slice(1,3)') == ['-€10.00', 'Unavailable']
    page.wait_for_function("document.querySelector('.js-plotly-plot')?.layout.xaxis.title.text === 'Gain'")
    assert chart.evaluate('el => Array.from(el._fullData[0].x)') == [-10, 40]
    page.set_viewport_size({'width': 390, 'height': 950})
    page.wait_for_function('el => el._fullLayout.width <= innerWidth', arg=chart.element_handle())
    assert chart.evaluate("""el => el.querySelector('.modebar-btn').getBoundingClientRect().bottom
        <= el.getBoundingClientRect().top + el._fullLayout._size.t""")
    check_chart_fullscreen(page, chart)
    page.set_viewport_size({'width': 1440, 'height': 1000})
    page.get_by_role('radio', name='Return (%)', exact=True).click()
    playwright.expect(page.get_by_text('TWR unavailable',exact=True)).to_be_visible()
    page.screenshot(path=str(directory / 'performance.png'))
    page.get_by_role('radio', name='Allocation', exact=True).click()
    page.get_by_role('button', name='Up one level', exact=True).click()
    page.wait_for_function("document.querySelector('.js-plotly-plot')?.data?.[0]?.labels?.[0] === 'Portfolio'")
    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
    page.screenshot(path=str(directory / 'overview.png'))
    page.set_viewport_size({'width': 700, 'height': 1000})
    playwright.expect(page.get_by_test_id('stSidebar')).to_have_count(0)
    playwright.expect(allocation.get_by_role('table', name='Allocation', exact=True)).to_be_visible()
    page.wait_for_function("({chart, table}) => table.getBoundingClientRect().top >= chart.getBoundingClientRect().bottom",
                           arg={'chart': allocation.get_by_test_id('stPlotlyChart').element_handle(),
                                'table': allocation.get_by_role('table', name='Allocation', exact=True).element_handle()})
    page.screenshot(path=str(directory / 'overview-narrow.png'))
    assert page.get_by_test_id('stException').count() == 0


def test_position_details_edit_cancel_and_preserved_filter(ux_page):
    page, directory = ux_page
    page.get_by_role('tab', name='Positions', exact=True).click()
    table = page.get_by_role('table', name='Positions', exact=True)
    playwright.expect(table.get_by_role('columnheader', name='Account', exact=True)).to_have_count(0)
    page.get_by_role('searchbox', name='Filter positions').fill('Regional')
    table.locator('tbody tr').first.click()
    dialog = page.get_by_role('dialog')
    playwright.expect(dialog.get_by_role('radio', name='History', exact=True)).to_be_checked()
    playwright.expect(dialog.get_by_text('Synthetic demo price history', exact=True)).to_be_visible()
    value = dialog.get_by_test_id('stMetric').filter(has=page.get_by_text('Position value', exact=True))
    playwright.expect(value).to_contain_text('-€10.00')
    assert_gain_color(value.get_by_test_id('stMetricDelta'), positive=False)
    annualized = dialog.get_by_test_id('stMetric').filter(has=page.get_by_text('Annualized return · all history', exact=True))
    playwright.expect(annualized.get_by_test_id('stMetricValue')).to_have_text('Unavailable')
    dialog.get_by_role('radio', name='Details', exact=True).click()
    playwright.expect(dialog.get_by_test_id('stDataFrame').first).to_be_visible()
    page.screenshot(path=str(directory / 'details.png'))
    dialog.get_by_role('button', name='Edit position').click()
    quantity = dialog.get_by_role('textbox', name='Quantity held (total)', exact=True)
    playwright.expect(quantity).to_have_value('1')
    quantity.fill('3'); quantity.press('Tab')
    dialog.get_by_role('button', name='Save position', exact=True).click()
    playwright.expect(dialog).to_have_count(0)
    playwright.expect(page.get_by_role('searchbox', name='Filter positions')).to_have_value('Regional')
    playwright.expect(table.locator('tbody tr')).to_have_count(1)
    # Save closes the dialog before the list receives its new revision.
    playwright.expect(table.locator('tbody tr td').nth(2)).to_have_text('3')
    playwright.expect(page.get_by_test_id('stApp')).to_have_attribute('data-test-script-state', 'notRunning')
    table.get_by_role('button', name='Edit Invented Regional · Second', exact=True).click()
    quantity = page.get_by_role('dialog').get_by_role('textbox', name='Quantity held (total)', exact=True)
    playwright.expect(quantity).to_have_value('3')
    quantity.fill('99'); quantity.press('Tab')
    page.get_by_role('dialog').get_by_role('button', name='Cancel', exact=True).click()
    playwright.expect(page.get_by_role('dialog')).to_have_count(0)
    from portfolio_app.portfolio.positions import read_snapshot
    assert read_snapshot(directory / 'holdings.csv').holdings.shares.tolist() == [2., 3., 1.]
    page.set_viewport_size({'width': 700, 'height': 900})
    playwright.expect(page.get_by_test_id('stSidebar')).to_have_count(0)
    page.screenshot(path=str(directory / 'positions-narrow.png'))


def test_overview_list_matches_positions_and_opens_sorted_filtered_rows(ux_page):
    page, directory = ux_page
    click_slice(page, 'ETF core')
    playwright.expect(page.get_by_role('combobox', name='Category', exact=True)).to_have_value('ETF core')
    table = page.get_by_role('table', name='Positions', exact=True)
    # The category control updates before Streamlit replaces the portfolio list.
    # Wait for the category-specific list before sorting or typing into it.
    playwright.expect(table.get_by_role('columnheader', name='% of ETF core', exact=True)).to_have_count(1)
    playwright.expect(table.locator('tbody tr')).to_have_count(2)
    playwright.expect(page.get_by_test_id('stApp')).to_have_attribute('data-test-script-state', 'notRunning')
    playwright.expect(table.get_by_role('columnheader', name='Return (%)')).to_have_count(1)
    playwright.expect(table.get_by_role('columnheader', name='Gain')).to_have_count(1)
    playwright.expect(table.get_by_role('checkbox')).to_have_count(0)
    playwright.expect(table.get_by_role('radio')).to_have_count(0)
    table.get_by_role('button', name='Return (%)', exact=True).click()
    playwright.expect(table.locator('tbody tr').first).to_contain_text('Invented Regional')
    page.get_by_role('searchbox', name='Filter positions').fill('Regional')
    row = table.locator('tbody tr')
    playwright.expect(row).to_have_count(1)
    playwright.expect(row).to_contain_text('20.00')  # Category allocation, not portfolio allocation.
    playwright.expect(row.locator('td.negative')).to_have_count(2)
    row.press('Enter')
    dialog = page.get_by_role('dialog')
    playwright.expect(dialog).to_contain_text('Invented Regional')
    dialog.get_by_role('button', name='Close', exact=True).filter(has_text='Close').click()
    playwright.expect(dialog).to_have_count(0)
    row.get_by_role('button', name='Edit Invented Regional · Second', exact=True).click()
    quantity = dialog.get_by_role('textbox', name='Quantity held (total)', exact=True)
    playwright.expect(quantity).to_have_value('1')
    quantity.fill('2')
    quantity.press('Tab')
    dialog.get_by_role('button', name='Save position', exact=True).click()
    playwright.expect(dialog).to_have_count(0)
    playwright.expect(page.get_by_role('searchbox', name='Filter positions')).to_have_value('Regional')
    playwright.expect(row).to_contain_text('33.33')
    # Opening the same position again needs no checkbox deselection.
    row.click()
    playwright.expect(dialog).to_contain_text('Invented Regional')
    dialog.get_by_role('button', name='Close', exact=True).filter(has_text='Close').click()
    playwright.expect(dialog).to_have_count(0)
    # Closing the dialog starts an app rerun; finish it before switching lists.
    select_tab(page, 'Positions')
    playwright.expect(page.get_by_role('searchbox', name='Filter positions')).to_have_value('')
    select_tab(page, 'Overview')
    playwright.expect(page.get_by_role('searchbox', name='Filter positions')).to_have_value('Regional')
    table.scroll_into_view_if_needed()
    page.wait_for_function("table => table.getBoundingClientRect().width > 300",
                           arg=page.get_by_role('table', name='Allocation', exact=True).element_handle())
    page.screenshot(path=str(directory / 'overview-positions.png'))
    assert page.get_by_test_id('stException').count() == 0


def test_dismissed_draft_resumes_and_stale_edit_cannot_overwrite(ux_page):
    from streamlit.proto.BackMsg_pb2 import BackMsg
    page, directory = ux_page
    runs = page.streamlit_reruns
    runs.click(page, page.get_by_role('tab', name='Positions', exact=True))
    table = page.get_by_role('table', name='Positions', exact=True)
    runs.click(page, table.get_by_role('button', name='Edit Invented Global · First', exact=True))
    dialog = page.get_by_role('dialog')
    quantity = dialog.get_by_role('textbox', name='Quantity held (total)', exact=True)
    runs.commit_text(page, quantity, '7')
    playwright.expect(quantity).to_have_value('7')
    def dismissal(payload):
        message = BackMsg.FromString(payload)
        return message.WhichOneof('type') == 'rerun_script' and not message.rerun_script.is_auto_rerun
    with runs.socket.expect_event('framesent', predicate=dismissal, timeout=runs.timeout_ms):
        page.keyboard.press('Escape')
    runs.wait()
    settle(page)
    playwright.expect(dialog).to_have_count(0)
    page.screenshot(path=str(directory / 'dismissed.png'))
    # Wait for the resumed form's complete render before simulating another
    # writer. A visible quantity can still belong to a superseded dialog tree.
    runs.click(page, page.get_by_role('button', name='Resume unsaved edit', exact=True))
    quantity = page.get_by_role('dialog').get_by_role('textbox', name='Quantity held (total)', exact=True)
    playwright.expect(quantity).to_have_value('7')
    path = directory / 'holdings.csv'
    changed = path.read_text().replace('SYNTH-A,2,80', 'SYNTH-A,4,80')
    path.write_text(changed)
    page.get_by_role('dialog').get_by_role('button', name='Save position', exact=True).click()
    playwright.expect(page.get_by_text('Holdings changed while this form was open.', exact=False)).to_be_visible()
    assert path.read_text() == changed
    page.get_by_role('button', name='Reload position form', exact=True).click()
    quantity = page.get_by_role('dialog').get_by_role('textbox', name='Quantity held (total)', exact=True)
    playwright.expect(quantity).to_have_value('4')
    # Reload replaces the warning's Cancel button after the new fields arrive.
    playwright.expect(page.get_by_role('button', name='Reload position form', exact=True)).to_have_count(0)
    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
    page.get_by_role('dialog').get_by_role('button', name='Cancel', exact=True).click()
    playwright.expect(page.get_by_role('dialog')).to_have_count(0)


def test_nested_categories_refresh_holding_click_and_dark_mode(ux_page):
    page, directory = ux_page
    path = directory / 'allocation.yaml'
    config = yaml.safe_load(path.read_text())
    config['buckets'][0]['parent'] = 'long'
    config['buckets'][0]['target'] = 1.
    config['buckets'].append(dict(id='long', name='Long term', target=.7))
    path.write_text(yaml.safe_dump(config))
    page.reload()
    page.get_by_role('combobox', name='Category', exact=True).wait_for()
    click_slice(page, 'Long term')
    playwright.expect(page.get_by_role('combobox', name='Category', exact=True)).to_have_value('Long term')
    click_slice(page, 'ETF core')
    playwright.expect(page.get_by_role('combobox', name='Category', exact=True)).to_have_value('Long term › ETF core')
    click_slice(page, 'Invented Global')
    playwright.expect(page.get_by_role('dialog')).to_be_visible()
    page.get_by_role('dialog').get_by_role('button', name='Close', exact=True).filter(has_text='Close').click()
    playwright.expect(page.get_by_role('dialog')).to_have_count(0)
    click_slice(page, 'ETF core')
    playwright.expect(page.get_by_role('combobox', name='Category', exact=True)).to_have_value('Long term')
    choose_appearance(page, 'Dark')
    page.screenshot(path=str(directory / 'overview-dark.png'))
    assert page.get_by_test_id('stException').count() == 0


def test_tiny_labels_reappear_when_scoped_and_losses_are_red(ux_page):
    page, directory = ux_page
    path = directory / 'demo_prices.json'
    prices = json.loads(path.read_text())
    prices['prices']['SYNTH-C']['price'] = 1
    path.write_text(json.dumps(prices))
    page.reload()
    page.wait_for_function("document.querySelector('.js-plotly-plot')?.data?.[0].labels.includes('Invented Satellite')")
    chart = page.locator('.js-plotly-plot').first
    assert chart.evaluate("el => el.data[0].text[el.data[0].labels.indexOf('Invented Satellite')]") == ''
    assert chart.evaluate("el => el._fullData[0].values[el.data[0].labels.indexOf('Invented Satellite')]") == 1
    # Choose the tiny category with the dropdown; its own view has a 100% holding.
    page.get_by_role('combobox', name='Category', exact=True).click()
    page.get_by_role('option', name='Satellites', exact=True).click()
    page.wait_for_function("document.querySelector('.js-plotly-plot')?.data?.[0]?.labels?.[0] === 'Satellites'")
    assert chart.evaluate("el => el.data[0].text[el.data[0].labels.indexOf('Invented Satellite')]")
    card = page.locator('.st-key-overview_value').get_by_test_id('stMetric')
    playwright.expect(card.get_by_test_id('stMetricDelta')).to_contain_text('-€49.00')
    assert_gain_color(card.get_by_test_id('stMetricDelta'), positive=False)
    open_settings(page)
    page.get_by_role('radio', name='%', exact=True).click()
    page.keyboard.press('Escape')
    playwright.expect(card.get_by_test_id('stMetricDelta')).to_have_text('Unavailable')


def test_transaction_review_defaults_to_first_purchase_and_applies_once(ux_page):
    page, directory = ux_page
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.ledger.security_history import effective_holdings
    from portfolio_app.portfolio.positions import read_snapshot
    runs = page.streamlit_reruns
    runs.click(page, page.get_by_role('tab', name='Positions', exact=True))
    runs.click(page, page.get_by_role('table', name='Positions', exact=True).locator('tr[data-position-id="fund-a"]'))
    dialog = page.get_by_role('dialog')
    runs.click(page, dialog.get_by_text('Transactions', exact=True))
    runs.click(page, dialog.get_by_role('button', name='Other transaction'))
    # Each blur starts a rerender; finish it before editing the next field.
    inputs = [('Quantity', '2'), ('Unit price', '80'), ('Fees', '0')]
    for label, value in inputs:
        field = dialog.get_by_role('textbox', name=label, exact=True)
        page.streamlit_reruns.commit_text(page, field, value)
    for label, value in inputs:
        playwright.expect(dialog.get_by_role('textbox', name=label, exact=True)).to_have_value(value)
    assert not dialog.get_by_text('Charges complete (blank means no charge)', exact=True).count()
    runs.click(page, dialog.get_by_role('button', name='Save and review', exact=True))
    settle(page)
    buy = next(event for event in load_journal(directory)[0].securities[0].records if event.kind == 'buy')
    assert buy.quantity == 2 and buy.price == 80
    assert buy.charges_known and buy.charges[0].amount == 0
    apply = dialog.get_by_role('button', name='Apply history', exact=True)
    playwright.expect(apply).to_be_enabled()
    playwright.expect(dialog.get_by_text('Units and cost match', exact=True)).to_be_visible()
    assert not dialog.get_by_role('checkbox').count()
    assert not dialog.get_by_role('combobox', name='Included transactions', exact=True).is_visible()
    assert not load_journal(directory)[0].securities[0].active
    runs.click(page, apply)
    dialog.get_by_role('button', name='Review against portfolio', exact=True, include_hidden=True).wait_for(state='attached')
    journal, _ = load_journal(directory)
    row = effective_holdings(read_snapshot(directory/'holdings.csv').holdings, journal.securities).set_index('position_id').loc['fund-a']
    assert row.shares == 2 and row.acquisition_price == 80
    runs.click(page, dialog.get_by_role('table', name='Transactions', exact=True).get_by_role('button', name=re.compile('^Edit ')).first)
    expect_price = dialog.get_by_role('textbox', name='Unit price', exact=True)
    playwright.expect(expect_price).to_have_value('80')
    page.streamlit_reruns.commit_text(page, expect_price, '81.125')
    dialog.get_by_role('button', name='Save changes', exact=True).click()
    dialog.get_by_role('button', name='Review against portfolio', exact=True, include_hidden=True).wait_for(state='attached')
    journal, _ = load_journal(directory)
    assert len(journal.securities[0].records) == 3  # Original buy, internal boundary and retained correction.
    current = effective_holdings(read_snapshot(directory/'holdings.csv').holdings, journal.securities).set_index('position_id').loc['fund-a']
    assert current.acquisition_price == 81.125
    dialog.get_by_role('button', name='Review against portfolio', exact=True).click()
    dialog.get_by_role('button', name='Edit selection').click()
    playwright.expect(dialog.get_by_test_id('stDataFrame')).to_be_visible()
    dialog.get_by_role('button', name='Review against portfolio', exact=True).click()
    dialog.get_by_role('button', name='Apply history', exact=True).click()
    dialog.get_by_role('button', name='Review against portfolio', exact=True, include_hidden=True).wait_for(state='attached')
    journal, _ = load_journal(directory)
    current = effective_holdings(read_snapshot(directory/'holdings.csv').holdings, journal.securities).set_index('position_id').loc['fund-a']
    assert current.shares == 2 and current.acquisition_price == 81.125
    assert not page.get_by_test_id('stException').count()


def test_personal_history_is_visible_with_periods_ending_today(ux_page):
    from dataclasses import replace
    from datetime import date, timedelta
    from decimal import Decimal as D
    from portfolio_app.ledger.account_journal import Journal, save_journal
    from portfolio_app.ledger.history_commands import book_for
    from portfolio_app.performance.history_observations import HistoryScope, Observation, ObservationStore, CoverageReview, save_observations
    from portfolio_app.portfolio.positions import read_snapshot
    from portfolio_app.ledger.security_history import SecurityEvent, history_fingerprint
    page,directory=ux_page
    today=date.today();start=today-timedelta(days=365)
    rows=read_snapshot(directory/'holdings.csv').holdings
    books=[];prices=[]
    for row in rows.itertuples():
        event=SecurityEvent(row.position_id+'-open','opening',start.isoformat(),quantity=D(str(row.shares)),amount=D(str(row.shares*row.acquisition_price)),currency='EUR')
        book=replace(book_for(Journal(),rows.set_index('position_id',drop=False).loc[row.position_id]),records=(event,),active_ids=(event.id,))
        books.append(book)
        for offset in range(366):
            if row.position_id == 'fund-a' and offset == 350:
                continue  # Explicit missing synthetic price; no hover carry-forward.
            price=D(20) if row.position_id == 'fund-a' and offset == 349 else D(80)+D(offset)/20
            prices.append(Observation(row.position_id+str(offset),'price',row.position_id,(start+timedelta(days=offset)).isoformat(),price,'EUR'))
    journal=Journal(version=2,securities=tuple(books));save_journal(directory,journal,None)
    scopes=[HistoryScope(tuple(b.position_id for b in books)),*[HistoryScope((b.position_id,)) for b in books]]
    reviews=tuple(CoverageReview(str(i),scope,start.isoformat(),today.isoformat(),history_fingerprint(journal)) for i,scope in enumerate(scopes))
    save_observations(directory,ObservationStore(tuple(prices),reviews),None)
    page.reload()
    page.get_by_text('Performance',exact=True).click()
    playwright.expect(page.get_by_text('Portfolio value',exact=True)).to_be_visible()
    metric=page.get_by_test_id('stMetric').filter(has_text='Annualized return')
    playwright.expect(metric).to_be_visible()
    assert not page.get_by_text('Show portfolio history',exact=True).count()
    assert not page.get_by_label('History through',exact=True).count()
    full_return=metric.get_by_test_id('stMetricValue').inner_text()
    page.get_by_text('1M',exact=True).click()
    from browser_support import settle
    from portfolio_app.performance.history_view import period_start
    settle(page)
    playwright.expect(metric.get_by_test_id('stMetricValue')).to_have_text(full_return)
    chart=page.get_by_test_id('stPlotlyChart').first.locator('.js-plotly-plot')
    # The old chart ends today too; wait for the selected range before inspecting
    # Plotly data, which is briefly cleared during the replacement.
    page.wait_for_function('([first,last])=>{const p=document.querySelector(".js-plotly-plot");return p?.layout?.xaxis?.range?.[0]===first && p?.layout?.xaxis?.range?.[1]===last && p?.data?.[1]?.name==="Invested capital"}',
        arg=[period_start('1M',today,start).isoformat(),today.isoformat()])
    check_chart_fullscreen(page, chart)
    assert chart.evaluate('el=>el.layout.xaxis.range[1]')==today.isoformat()
    assert not page.get_by_role('button',name='Scope',exact=True).count()
    assert chart.evaluate('el=>el.data[1].name') == 'Invested capital'
    assert chart.evaluate('el=>el.data[1].line.dash') == 'dash'
    assert chart.evaluate('el=>el.data.every(t=>t.connectgaps)')
    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
    chart.scroll_into_view_if_needed()
    history_value=page.get_by_test_id('stMetric').filter(has_text='Portfolio value')
    history_capital=page.get_by_test_id('stMetric').filter(has_text='Invested capital')
    assert page.get_by_test_id('stMetric').count() == 3
    assert not page.get_by_role('switch', name='Compare categories').count()
    assert not page.get_by_role('table').count()
    playwright.expect(page.get_by_text('Category comparison · total known gain to date',exact=True)).to_be_visible()
    assert page.locator('.js-plotly-plot').nth(1).evaluate('el=>el.data[0].type') == 'bar'
    summary_gain=history_value.get_by_test_id('stMetricDelta').inner_text()
    assert '€' in summary_gain and 'TWR' not in summary_gain
    playwright.expect(history_value.get_by_test_id('stMetricDelta')).to_have_attribute('title','Gain · 1M · Click for TWR')
    summary_value=history_value.get_by_test_id('stMetricValue').inner_text()
    summary_capital=history_capital.get_by_test_id('stMetricValue').inner_text()
    summary_return=metric.get_by_test_id('stMetricValue').inner_text()
    pointer=chart.evaluate('el=>{const b=el.getBoundingClientRect(),l=el._fullLayout;return {x:b.x+l.xaxis._offset+l.xaxis._length*.5,y:b.y+l.yaxis._offset+10}}')
    page.mouse.move(pointer['x'],pointer['y'])
    playwright.expect(chart.locator('.hoverlayer')).to_contain_text('Invested capital:')
    playwright.expect(chart.locator('.hoverlayer')).to_contain_text('€')
    playwright.expect(chart.locator('.portfolio-hover-point')).to_have_count(2)
    assert chart.locator('.spikeline').count() >= 1
    playwright.expect(history_value.get_by_test_id('stMetricValue')).not_to_have_text(summary_value)
    playwright.expect(history_value.get_by_test_id('stMetricLabel')).to_contain_text(re.compile(r'Portfolio value · \d{2} \w+ \d{4}'))
    playwright.expect(history_capital.get_by_test_id('stMetricLabel')).to_contain_text(re.compile(r'Invested capital · \d{2} \w+ \d{4}'))
    playwright.expect(metric.get_by_test_id('stMetricValue')).to_have_text(summary_return)
    playwright.expect(history_value.get_by_test_id('stMetricDelta')).to_have_attribute('title',re.compile(r'Gain · All history.* · Click for TWR'))
    playwright.expect(history_value.get_by_test_id('stMetricValue')).to_contain_text('€')
    pointer=chart.evaluate('(el,stamp)=>{const b=el.getBoundingClientRect(),l=el._fullLayout;return {x:b.x+l.xaxis._offset+l.xaxis.d2p(stamp),y:b.y+l.yaxis._offset+10}}', (start+timedelta(days=349)).isoformat())
    page.mouse.move(pointer['x'],pointer['y'])
    playwright.expect(history_value.get_by_test_id('stMetricDelta')).to_contain_text('-€35.10')
    assert_gain_color(history_value.get_by_test_id('stMetricDelta'),positive=False)
    pointer=chart.evaluate('(el,stamp)=>{const b=el.getBoundingClientRect(),l=el._fullLayout;return {x:b.x+l.xaxis._offset+l.xaxis.d2p(stamp),y:b.y+l.yaxis._offset+10}}', (start+timedelta(days=350)).isoformat())
    page.mouse.move(pointer['x'],pointer['y'])
    playwright.expect(chart.locator('.hoverlayer')).to_contain_text(re.compile(r'Value: €[\d,.]+ \(\d{2} \w+ \d{4}\)'))
    playwright.expect(page.get_by_text('Some valuations missing · lines connect available values',exact=True)).to_be_visible()
    assert not page.get_by_text('1 date with a missing value · chart gap',exact=True).count()
    page.mouse.move(5,5)
    playwright.expect(history_value.get_by_test_id('stMetricValue')).to_have_text(summary_value)
    playwright.expect(history_capital.get_by_test_id('stMetricValue')).to_have_text(summary_capital)
    playwright.expect(history_value.get_by_test_id('stMetricLabel')).to_have_text('Portfolio value')
    playwright.expect(history_value.get_by_test_id('stMetricDelta')).to_have_text(summary_gain)
    assert_gain_color(history_value.get_by_test_id('stMetricDelta'),positive=True)
    # One selected gain unit, with the period only in its tooltip. The same unit
    # survives hover, period changes and the roundtrip through Allocation.
    badge=history_value.get_by_test_id('stMetricDelta')
    badge.click()
    playwright.expect(badge).to_have_text(re.compile(r'[▲▼] \d[\d,.]*%'))
    playwright.expect(history_value.get_by_test_id('stMetricDelta')).to_have_attribute('title','Daily TWR · 1M · Click for amount')
    period_twr=badge.inner_text()
    pointer=chart.evaluate('(el,stamp)=>{const b=el.getBoundingClientRect(),l=el._fullLayout;return {x:b.x+l.xaxis._offset+l.xaxis.d2p(stamp),y:b.y+l.yaxis._offset+10}}', (start+timedelta(days=349)).isoformat())
    page.mouse.move(pointer['x'],pointer['y'])
    playwright.expect(history_value.get_by_test_id('stMetricDelta')).to_have_attribute('title',re.compile(r'TWR · All history to .* · Click for amount'))
    playwright.expect(badge).to_have_text('▼ 26.59%')  # 234.90 / 320.00 - 1; snapshot cost is irrelevant to TWR.
    assert_gain_color(badge,positive=False)
    playwright.expect(metric.get_by_test_id('stMetricValue')).to_have_text(full_return)
    page.mouse.move(5,5)
    playwright.expect(badge).to_have_text(period_twr)
    playwright.expect(history_value.get_by_test_id('stMetricDelta')).to_have_attribute('title','Daily TWR · 1M · Click for amount')
    page.get_by_role('radio',name='Allocation',exact=True).click()
    allocation_delta=page.locator('.st-key-overview_value').get_by_test_id('stMetricDelta')
    playwright.expect(allocation_delta).to_have_text(re.compile(r'[▲▼] \d[\d,.]*%'))
    page.get_by_role('radio',name='Performance',exact=True).click()
    playwright.expect(badge).to_have_text(period_twr)
    badge.press('Enter')
    playwright.expect(badge).to_have_text(summary_gain)
    page.get_by_text('All',exact=True).click()
    playwright.expect(history_value.get_by_test_id('stMetricDelta')).to_have_attribute('title',re.compile(r'Gain · All history.* · Click for TWR'))
    playwright.expect(history_value.get_by_test_id('stMetricDelta')).to_contain_text('+€60.00')
    playwright.expect(metric.get_by_test_id('stMetricValue')).to_have_text(full_return)
    history_color=history_value.get_by_test_id('stMetricDelta').evaluate('el=>getComputedStyle(el).color')
    page.get_by_role('radio',name='Allocation',exact=True).click()
    allocation_delta=page.locator('.st-key-overview_value').get_by_test_id('stMetricDelta')
    playwright.expect(allocation_delta).to_be_visible()
    playwright.expect(allocation_delta).to_contain_text('+€60.00')
    assert allocation_delta.evaluate('el=>getComputedStyle(el).color') == history_color
    page.streamlit_reruns.click(page, page.get_by_role('radio',name='Performance',exact=True))
    playwright.expect(history_capital).to_be_visible()
    page.get_by_label('Category',exact=True).click()
    page.get_by_role('option',name='ETF core',exact=True).click()
    playwright.expect(page.get_by_text('Category value',exact=True)).to_be_visible()
    page.wait_for_function('document.querySelector(".js-plotly-plot")?.data?.[0]?.y?.at(-1)===294.75')
    select_tab(page,'Positions')
    page.get_by_role('table',name='Positions',exact=True).locator('tr[data-position-id="fund-a"]').click()
    dialog=page.get_by_role('dialog')
    dialog.get_by_test_id('stPlotlyChart').wait_for()
    playwright.expect(dialog.get_by_test_id('stMetric').filter(has_text='Annualized return')).to_be_visible()
    assert not dialog.get_by_text('Personal performance',exact=True).count()
    assert not dialog.get_by_label('History from',exact=True).count()
    dialog.get_by_text('6M',exact=True).click()
    dialog.get_by_test_id('stPlotlyChart').wait_for()
    page.wait_for_function('(stamp)=>document.querySelector("[role=dialog] .js-plotly-plot")?.layout?.xaxis?.range?.[0]===stamp',arg=period_start('6M',today,start).isoformat())
    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
    position_headlines=dialog.get_by_test_id('stMetric').all_text_contents()
    curve=dialog.locator('.js-plotly-plot')
    curve.scroll_into_view_if_needed()
    pointer=curve.evaluate('el=>{const b=el.getBoundingClientRect(),l=el._fullLayout;return {x:b.x+l.xaxis._offset+l.xaxis._length*.4,y:b.y+l.yaxis._offset+10}}')
    page.mouse.move(pointer['x'],pointer['y'])
    playwright.expect(curve.locator('.hoverlayer')).to_contain_text('Value:')
    playwright.expect(curve.locator('.portfolio-hover-point')).to_have_count(2)
    playwright.expect(curve.locator('.hoverlayer')).to_contain_text('Total gain:')
    playwright.expect(curve.locator('.hoverlayer')).to_contain_text('TWR:')
    assert dialog.get_by_test_id('stMetric').all_text_contents() == position_headlines
    page.mouse.move(5,5)
    dialog.get_by_role('radio', name='Price', exact=True).click()
    assert dialog.get_by_test_id('stMetric').all_text_contents() == position_headlines
    assert not page.get_by_test_id('stException').count()


def test_appearance_and_print_preserve_menu_focus_and_browser_session(ux_page):
    from streamlit.proto.BackMsg_pb2 import BackMsg
    page, _ = ux_page
    page.emulate_media(color_scheme='light')
    preferences = open_app_menu(page, 'Settings')
    playwright.expect(page.get_by_role('button', name='Main menu')).to_have_count(0)
    settle(page)
    reruns = []
    def observe(payload):
        message = BackMsg.FromString(payload)
        if message.WhichOneof('type') == 'rerun_script' and not message.rerun_script.is_auto_rerun:
            reruns.append(message.rerun_script.fragment_id)
    page.streamlit_reruns.socket.on('framesent', observe)
    dark = preferences.get_by_role('radio', name='Dark', exact=True)
    dark.check()
    playwright.expect(page.get_by_test_id('stApp')).to_have_css('background-color', 'rgb(17, 21, 28)')
    playwright.expect(dark).to_be_focused()
    system = preferences.get_by_role('radio', name='System', exact=True)
    system.check()
    playwright.expect(page.get_by_test_id('stApp')).to_have_css('background-color', 'rgb(255, 255, 255)')
    page.emulate_media(color_scheme='dark')
    playwright.expect(page.get_by_test_id('stApp')).to_have_css('background-color', 'rgb(17, 21, 28)')
    assert not reruns
    page.keyboard.press('Escape')
    playwright.expect(preferences).to_have_count(0)
    settle(page)
    reruns.clear()
    page.evaluate('() => { window.print = () => { window.printRequestedByViewer = true } }')
    print_view = open_app_menu(page).get_by_role('menuitem', name='Print current view')
    print_view.press('Enter')
    playwright.expect(print_view).to_have_count(0)
    assert page.evaluate('window.printRequestedByViewer') and not reruns
    playwright.expect(page.get_by_role('button', name='App menu', exact=True)).to_be_focused()
