"""Transaction workflows keep their dialog mounted using invented holdings only."""
from browser_support import open_app
from browser_runtime import browser_session, start_server
import os
import re
import json
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest

from browser_support import settle
from portfolio_app.ledger.account_journal import load_journal, save_journal, Journal
from portfolio_app.ledger.security_history import SecurityBook, SecurityEvent
from decimal import Decimal
from test_ux_browser import ux_page  # noqa: F401

playwright = pytest.importorskip('playwright.sync_api')


@pytest.fixture
def transaction_page(tmp_path, request):
    scenario = getattr(request, 'param', 'normal')
    (tmp_path/'holdings.csv').write_text(
        'id,name,ticker,shares,acquisition_price,acquisition_currency\n'
        'invented,Invented holding,SYNTH,2,10,EUR\n')
    event = SecurityEvent('buy', 'buy', '2024-01-02', quantity=Decimal(2),
                          price=Decimal(10), currency='USD' if scenario == 'fx' else 'EUR', charges_known=scenario != 'fees')
    records = (event,)
    if scenario == 'long-list':
        from dataclasses import replace
        records = tuple(replace(event, id=f'buy-{i}', date=f'2024-01-{i:02}', quantity=Decimal('0.2'))
                        for i in range(1, 11))
    save_journal(tmp_path, Journal(version=2, securities=(SecurityBook(
        'position-0', 'invented', ('2', '10', 'EUR'), records=records),)), None)
    (tmp_path/'demo_prices.json').write_text(json.dumps({'prices': {'SYNTH': {'price': 12, 'currency': 'EUR', 'observed_at': '2026-10-18T12:00:00+00:00'}}, 'fx': {}}))
    if scenario in ('quick-switch', 'poll-during-apply'):
        (tmp_path/scenario).touch()
    script = tmp_path/'preview.py'
    script.write_text('''
from pathlib import Path
import time
import streamlit as st
from portfolio_app.interface.shared.input_cache import load_inputs
from portfolio_app.application import prepare_application, select_price_service
from portfolio_app.interface.views.positions.position_ui import request_position, render_position_dialog
from portfolio_app.market.history import HistoryResult
from portfolio_app.interface.shared.presentation import apply_style
import portfolio_app.interface.views.positions.position_detail as detail
import portfolio_app.interface.views.history.history_ui as history
from portfolio_app.performance.personal_history_refresh import refresher, RefreshStatus
refresher.request=lambda *a,**k:RefreshStatus()
root=Path(__file__).parent
if (root/'poll-during-apply').exists():
    from streamlit.proto.WidgetStates_pb2 import WidgetStates
    from streamlit.runtime.scriptrunner_utils.script_requests import RerunData
    from streamlit.runtime.scriptrunner_utils.script_run_context import ThreadState, get_script_run_ctx
    @st.fragment
    def timer():
        return ThreadState.get().fragment_id
    timer_id = timer()
    if not hasattr(history, '_test_save'):
        history._test_save = history.save_history
        def save_with_pending_timer(*args, **kwargs):
            result = history._test_save(*args, **kwargs)
            ctx = get_script_run_ctx()
            states = WidgetStates(widgets=ctx.session_state.get_widget_states())
            ctx.script_requests.request_rerun(RerunData(fragment_id=timer_id, widget_states=states, is_auto_rerun=True))
            return result
        history.save_history = save_with_pending_timer
def pause_at(stage):
    if (root/'quick-switch').exists():
        (root/(stage+'-started')).touch()
        until=time.monotonic()+20
        while not (root/('release-'+stage)).exists() and time.monotonic()<until:
            time.sleep(.02)
if (root/'quick-switch').exists() and not hasattr(history, '_test_table'):
    history._test_table=history._transaction_table
    def delayed_table(*args, **kwargs):
        pause_at('table')
        return history._test_table(*args, **kwargs)
    history._transaction_table=delayed_table
if not hasattr(history, '_test_preview'):
    history._test_preview=history.preview_history_changes
    def delayed(*a, **kw):
        time.sleep(.7)
        return history._test_preview(*a, **kw)
    history.preview_history_changes=delayed
class InventedHistory:
    def pending(self,*a):return False
    def get(self,*a,**kw):
        pause_at('chart')
        return HistoryResult(('2024-01-02','2025-01-02'),(10.,11.),'EUR','cached')
detail.history_for=lambda _:InventedHistory()
apply_style()
st.session_state.runs=st.session_state.get('runs',0)+1
st.html(f'<span id="page-runs">{st.session_state.runs}</span>')
time.sleep(.7)
st.button('Open position',on_click=request_position,args=('position-0',))
inputs=load_inputs(root)
prices=select_price_service(root,offline_demo=True)
valued=prepare_application(inputs,prices).valued
render_position_dialog(root/'holdings.csv',inputs.snapshot,{},demo=False,valued=valued,prices=prices)
''')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    process = start_server([sys.executable, '-m', 'streamlit', 'run', str(script),
        '--server.address=127.0.0.1', f'--server.port={port}', '--server.headless=true',
        '--server.fileWatcherType=none', '--browser.gatherUsageStats=false'],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                urlopen(f'http://127.0.0.1:{port}/_stcore/health', timeout=1); break
            except OSError:
                time.sleep(.1)
        with browser_session() as p:
            browser = p.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
            page = browser.new_page(viewport={'width':1280, 'height':720})
            open_app(page, f'http://127.0.0.1:{port}')
            page.get_by_role('button', name='Open position', exact=True).click()
            page.get_by_role('dialog').wait_for()
            if scenario != 'quick-switch':
                settle(page)
            yield page, tmp_path
            browser.close()
    finally:
        process.terminate(); process.wait(timeout=10)


@pytest.mark.parametrize('transaction_page', ['long-list'], indirect=True)
def test_transaction_list_uses_extra_dialog_height(transaction_page):
    page, _ = transaction_page
    dialog = page.get_by_role('dialog')
    page.streamlit_reruns.click(page, dialog.get_by_role('radio', name='Transactions', exact=True))
    table = dialog.get_by_role('table', name='Transactions', exact=True)
    playwright.expect(table.locator('tbody tr')).to_have_count(10)
    overflow = 'e => {const s=e.closest(".scroll"); return s.scrollHeight - s.clientHeight;}'
    assert table.evaluate(overflow) > 0
    page.set_viewport_size({'width': 1920, 'height': 1440})
    assert table.evaluate(overflow) == 0
    assert dialog.evaluate('e => e.lastElementChild.scrollHeight <= e.lastElementChild.clientHeight')


@pytest.mark.parametrize('transaction_page', ['quick-switch'], indirect=True)
def test_transactions_selected_during_first_history_render(transaction_page):
    page, root = transaction_page
    dialog = page.get_by_role('dialog')
    transactions = dialog.get_by_role('radio', name='Transactions', exact=True)
    transactions.wait_for()
    until = time.monotonic() + 8
    while not (root/'chart-started').exists() and time.monotonic() < until:
        time.sleep(.02)
    try:
        assert (root/'chart-started').exists()
        transactions.click()
    finally:
        (root/'release-chart').touch()
    buy = dialog.locator('button').filter(has_text='Add buy')
    try:
        buy.wait_for(state='attached')
        buy.click(trial=True, timeout=3000)  # The outgoing chart must not intercept this control.
        playwright.expect(dialog.locator('.js-plotly-plot:visible')).to_have_count(0)
    finally:
        (root/'release-table').touch()
    table = dialog.get_by_role('table', name='Transactions', exact=True)
    playwright.expect(table).to_be_visible(timeout=8000)
    settle(page)
    playwright.expect(transactions).to_be_checked()
    playwright.expect(table).to_be_visible()
    playwright.expect(dialog.locator('.js-plotly-plot:visible')).to_have_count(0)


def watch_dialog(page):
    page.get_by_role('dialog').evaluate('''e => {
        window.originalDialog=e;
        window.missingDialogFrames=0;
        const sample=()=>{
            const r=e.getBoundingClientRect();
            if(!e.isConnected || !r.height || getComputedStyle(e).visibility==='hidden')
                window.missingDialogFrames++;
            window.dialogFrame=requestAnimationFrame(sample);
        };
        sample();
    }''')


@pytest.mark.parametrize('transaction_page', ['poll-during-apply'], indirect=True)
def test_apply_history_with_a_pending_timer_keeps_the_dialog_mounted(transaction_page):
    page, root = transaction_page
    dialog = page.get_by_role('dialog')
    dialog.get_by_role('radio', name='Transactions', exact=True).click()
    dialog.get_by_role('button', name='Review against portfolio', exact=True).click()
    apply = dialog.get_by_role('button', name='Apply history', exact=True)
    playwright.expect(apply).to_be_visible()
    watch_dialog(page)
    apply.click()
    playwright.expect(dialog.get_by_role('table', name='Transactions', exact=True)).to_be_visible()
    settle(page)
    assert load_journal(root)[0].securities[0].reviews[-1].date
    assert dialog.evaluate('e=>e===window.originalDialog')
    assert page.evaluate('window.missingDialogFrames') == 0


@pytest.mark.parametrize('width', [1280, 760])
@pytest.mark.parametrize('entry', ['details', 'editor'])
def test_edit_and_reconfirm_replaces_review_with_transaction_list(transaction_page, width, entry):
    page, root = transaction_page
    page.set_viewport_size({'width': width, 'height': 900})
    dialog = page.get_by_role('dialog')
    review = dialog.get_by_role('button', name='Review against portfolio', exact=True)
    apply = dialog.get_by_role('button', name='Apply history', exact=True)
    table = dialog.get_by_role('table', name='Transactions', exact=True)

    def open_review():
        review.click()
        playwright.expect(apply).to_be_visible()
        settle(page)

    def return_to_list(action):
        action.click()
        playwright.expect(table).to_be_visible()
        playwright.expect(apply).to_have_count(0)
        settle(page)

    dialog.get_by_role('radio', name='Transactions', exact=True).click(); settle(page)
    watch_dialog(page)
    dialog.evaluate('''e => {
        window.mixedHistoryFrames=0;
        const visible=el=>el && el.getBoundingClientRect().height && getComputedStyle(el).visibility!=="hidden";
        const sample=()=>{
            if(!e.isConnected)return;
            const list=e.querySelector('table[aria-label="Transactions"]');
            const apply=[...e.querySelectorAll('button')].find(b=>b.textContent.trim()==='Apply history');
            if(visible(list) && visible(apply)) window.mixedHistoryFrames++;
            window.historyFrame=requestAnimationFrame(sample);
        };
        sample();
    }''')
    for iteration in range(2):
        if iteration:
            if entry == 'editor':
                dialog.get_by_role('button', name='Edit position', exact=False).click(); settle(page)
            table.locator('tr[data-transaction-id="buy"]').get_by_role('button').click(); settle(page)
            price = dialog.get_by_role('textbox', name='Unit price', exact=True)
            price.fill('11'); price.press('Tab'); settle(page)
            preview = dialog.get_by_role('table', name='Holding after save', exact=True)
            playwright.expect(preview.locator('tbody td')).to_have_text(
                ['2', '€20.00 → €22.00 (+€2.00)', '€10.00 → €11.00 (+€1.00)'])
            dialog.get_by_role('button', name='Save changes', exact=True).click(); settle(page)
        open_review()
        return_to_list(apply)
        playwright.expect(table).to_have_count(1)
        playwright.expect(dialog.get_by_role('button', name='Review against portfolio', exact=True, include_hidden=True)).to_have_count(1)
        for label in ('Apply history', 'Apply incomplete history', 'Keep portfolio unchanged', 'Back to transactions'):
            playwright.expect(dialog.get_by_role('button', name=label, exact=True)).to_have_count(0)
        playwright.expect(dialog.get_by_text(re.compile(r'^Transactions · \d+ of \d+ included$'))).to_have_count(0)
        playwright.expect(dialog.get_by_text('Confirm complete history', exact=False)).to_have_count(0)
        book = load_journal(root)[0].securities[0]
        assert book.reviews[-1].date
        active_prices = [record.price for record in book.records
                         if record.kind == 'buy' and record.id in book.active_ids]
        assert active_prices == [Decimal(11 if iteration else 10)]
    assert page.evaluate('window.missingDialogFrames') == 0
    assert dialog.evaluate('e=>e===window.originalDialog')
    page.evaluate('cancelAnimationFrame(window.dialogFrame)')
    page.evaluate('cancelAnimationFrame(window.historyFrame)')
    assert page.evaluate('window.mixedHistoryFrames') == 0
    assert page.locator('#page-runs').inner_text() == '1'
    open_review()
    playwright.expect(apply).to_have_attribute('data-testid', 'stBaseButton-primary')
    actions = [dialog.get_by_role('button', name=label, exact=True) for label in
               ('Apply history', 'Back to transactions')]
    balance = dialog.get_by_role('table').first
    choices = dialog.get_by_role('button', name='Edit selection')
    assert balance.bounding_box()['y'] < choices.bounding_box()['y'] < apply.bounding_box()['y']
    actions[0].focus()
    page.keyboard.press('Tab')
    playwright.expect(actions[1]).to_be_focused()
    boxes = [button.bounding_box() for button in actions]
    assert all(box['x'] >= 0 and box['x']+box['width'] <= width for box in boxes)
    if width == 1280:
        assert max(box['y'] for box in boxes)-min(box['y'] for box in boxes) <= 1
    return_to_list(apply)
    journal, applied_revision = load_journal(root)
    assert not journal.securities[0].reviews[-1].complete_through
    open_review()
    return_to_list(dialog.get_by_role('button', name='Back to transactions', exact=True))
    assert load_journal(root)[1] == applied_revision
    playwright.expect(table).to_have_count(1)
    playwright.expect(dialog.get_by_text(re.compile(r'^Transactions · \d+ of \d+ included$'))).to_have_count(0)


@pytest.mark.parametrize('action', ['save', 'review'])
def test_save_and_review_keep_dialog_visible(transaction_page, action):
    page, root = transaction_page
    dialog = page.get_by_role('dialog')
    dialog.get_by_role('radio', name='Transactions', exact=True).click(); settle(page)
    original, revision = load_journal(root)
    if action == 'save':
        dialog.get_by_role('button', name='Other transaction', exact=False).click(); settle(page)
        for name, value in [('Quantity', '1'), ('Unit price', '12'), ('Fees', '0')]:
            dialog.get_by_role('textbox', name=name, exact=True).fill(value)
            dialog.get_by_role('textbox', name=name, exact=True).press('Tab'); settle(page)
        button = dialog.get_by_role('button', name='Save and review', exact=True)
    else:
        button = dialog.get_by_role('button', name='Review against portfolio', exact=True)
    runs = page.locator('#page-runs').inner_text()
    values = dialog.get_by_test_id('stMetricValue').all_text_contents()
    watch_dialog(page)
    page.streamlit_reruns.click(page, button)
    playwright.expect(dialog.get_by_role('button', name='Apply history', exact=True)).to_be_visible()
    assert page.evaluate('window.missingDialogFrames') == 0
    assert dialog.evaluate('e=>e===window.originalDialog')
    assert page.locator('#page-runs').inner_text() == runs
    assert dialog.get_by_test_id('stMetricValue').all_text_contents() == values
    current, current_revision = load_journal(root)
    if action == 'save':
        assert current.securities[0].records[:-1] == original.securities[0].records
        assert len(current.securities[0].records) == 2
        assert not current.securities[0].active
        saved = current.securities[0].records[-1]
        assert (saved.quantity, saved.price) == (Decimal('1'), Decimal('12'))
    else:
        assert current_revision == revision
    page.evaluate('cancelAnimationFrame(window.dialogFrame)')


def test_first_history_preserves_tabs_selection_and_valuation(ux_page):
    from browser_support import select_tab
    page, root = ux_page
    select_tab(page, 'Positions')
    table = page.get_by_role('table', name='Positions', exact=True)
    table.locator('tr[data-position-id="fund-a"] td').first.click(); settle(page)
    dialog = page.get_by_role('dialog')
    tabs = dialog.get_by_role('radiogroup', name='Position detail view')
    playwright.expect(tabs.get_by_role('radio')).to_have_text(['History', 'Key metrics', 'Transactions', 'Details'])
    before = tabs.get_by_role('radio').all_text_contents()
    playwright.expect(tabs.get_by_role('radio', name='History', exact=True)).to_be_checked()
    playwright.expect(dialog.get_by_role('radiogroup', name='History type')).to_have_count(0)
    dialog.locator('.js-plotly-plot').wait_for()
    dialog.get_by_role('radio', name='Transactions', exact=True).click(); settle(page)
    values = dialog.get_by_test_id('stMetricValue').all_text_contents()
    watch_dialog(page)
    dialog.get_by_role('button', name='Other transaction', exact=False).click(); settle(page)
    for name, value in [('Quantity', '2'), ('Unit price', '80'), ('Fees', '0')]:
        field = dialog.get_by_role('textbox', name=name, exact=True)
        field.fill(value); field.press('Tab'); settle(page)
    dialog.get_by_role('button', name='Save and review', exact=True).click(); settle(page)
    assert dialog.get_by_test_id('stMetricValue').all_text_contents() == values
    assert page.evaluate('window.missingDialogFrames') == 0
    assert dialog.evaluate('e=>e===window.originalDialog')
    dialog.get_by_role('button', name='Apply history', exact=True).click(); settle(page)
    assert page.evaluate('window.missingDialogFrames') == 0
    assert dialog.evaluate('e=>e===window.originalDialog')
    page.evaluate('cancelAnimationFrame(window.dialogFrame)')
    applied = next(book for book in load_journal(root)[0].securities if book.position_id == 'fund-a')
    assert applied.reviews[-1].date and not applied.reviews[-1].complete_through
    assert tabs.get_by_role('radio').all_text_contents() == before
    playwright.expect(tabs.get_by_role('radio', name='Transactions', exact=True)).to_be_checked()
    dialog.get_by_role('button', name='Close', exact=True).last.click(); settle(page)
    assert not page.get_by_role('button', name='Confirm existing histories', exact=True).count()
    # Visiting another position resets the selection so each history-dependent
    # default is checked independently of the retained navigation preference.
    table.locator('tr[data-position-id="stock-c"] td').first.click(); settle(page)
    playwright.expect(dialog.get_by_role('radiogroup', name='History type')).to_have_count(0)
    dialog.get_by_role('button', name='Close', exact=True).last.click(); settle(page)
    table.locator('tr[data-position-id="fund-a"] td').first.click(); settle(page)
    playwright.expect(dialog.get_by_role('radio', name='History', exact=True)).to_be_checked()
    playwright.expect(dialog.get_by_role('radio', name='Holdings', exact=True)).to_be_checked()
    assert tabs.get_by_role('radio').all_text_contents() == ['History', 'Key metrics', 'Transactions', 'Details']
    assert load_journal(root)[0].securities[0].active
    dialog.get_by_role('radio', name='Price', exact=True).click(); settle(page)
    dialog.get_by_role('button', name='Close', exact=True).last.click(); settle(page)
    table.locator('tr[data-position-id="stock-c"] td').first.click(); settle(page)
    playwright.expect(dialog.get_by_role('radiogroup', name='History type')).to_have_count(0)
    dialog.get_by_role('button', name='Close', exact=True).last.click(); settle(page)
    table.locator('tr[data-position-id="fund-a"] td').first.click(); settle(page)
    playwright.expect(dialog.get_by_role('radio', name='Price', exact=True)).to_be_checked()


def test_history_selector_remembers_choice_and_keeps_empty_holdings_action_local(transaction_page):
    page, root = transaction_page
    original, revision = load_journal(root)
    dialog = page.get_by_role('dialog')
    watch_dialog(page)
    playwright.expect(dialog.get_by_role('radio', name='Price', exact=True)).to_be_checked()
    dialog.get_by_role('radio', name='Holdings', exact=True).click(); settle(page)
    playwright.expect(dialog.get_by_text('Add and review transactions to see your holdings history.', exact=True)).to_be_visible()
    playwright.expect(dialog.locator('.js-plotly-plot')).to_have_count(0)
    dialog.get_by_role('button', name='Add transactions', exact=True).click(); settle(page)
    playwright.expect(dialog.get_by_role('radio', name='Transactions', exact=True)).to_be_checked()
    dialog.get_by_role('radio', name='History', exact=True).click(); settle(page)
    playwright.expect(dialog.get_by_role('radio', name='Holdings', exact=True)).to_be_checked()
    dialog.get_by_role('radio', name='Price', exact=True).click(); settle(page)
    dialog.locator('.js-plotly-plot').wait_for()
    assert page.evaluate('window.missingDialogFrames') == 0
    assert dialog.evaluate('e=>e===window.originalDialog')
    page.evaluate('cancelAnimationFrame(window.dialogFrame)')
    dialog.get_by_role('button', name='Close', exact=True).last.click(); settle(page)
    page.get_by_role('button', name='Open position', exact=True).click(); settle(page)
    playwright.expect(dialog.get_by_role('radio', name='Price', exact=True)).to_be_checked()
    assert load_journal(root) == (original, revision)


@pytest.mark.parametrize('native', [True, False])
def test_clean_open_and_close_do_not_rebuild_portfolio(transaction_page, native):
    page, root = transaction_page
    before = load_journal(root)
    assert page.locator('#page-runs').inner_text() == '1'
    dialog = page.get_by_role('dialog')
    dialog.get_by_role('button', name='Close', exact=True).nth(0 if native else -1).click()
    playwright.expect(dialog).to_have_count(0)
    settle(page)
    assert page.locator('#page-runs').inner_text() == '1'
    page.get_by_role('button', name='Open position', exact=True).click(); settle(page)
    playwright.expect(dialog).to_be_visible()
    assert page.locator('#page-runs').inner_text() == '1'
    assert load_journal(root) == before


@pytest.mark.parametrize('transaction_page', ['fees', 'fx'], indirect=True)
def test_review_repairs_and_apply_share_dialog_refresh_boundary(transaction_page):
    from portfolio_app.performance.history_observations import load_observations
    page, root = transaction_page
    original, _ = load_journal(root)
    dialog = page.get_by_role('dialog')
    dialog.get_by_role('radio', name='Transactions', exact=True).click(); settle(page)
    watch_dialog(page)
    dialog.get_by_role('button', name='Review against portfolio', exact=True).click(); settle(page)
    if original.securities[0].records[0].currency == 'USD':
        field, value, action = '2024-01-02 · EUR per 1 USD', '0.9', 'Save exchange rate'
    else:
        field, value, action = 'Fees (EUR)', '0', 'Save fees'
    dialog.get_by_role('textbox', name=field, exact=True).fill(value)
    dialog.get_by_role('textbox', name=field, exact=True).press('Tab'); settle(page)
    dialog.get_by_role('button', name=action, exact=True).click(); settle(page)
    dialog.get_by_role('button', name='Apply history', exact=True).click(); settle(page)
    assert load_journal(root)[0].securities[0].active
    assert load_journal(root)[0].securities[0].records[0] == original.securities[0].records[0]
    dialog.get_by_role('button', name='Review against portfolio', exact=True).click(); settle(page)
    assert not dialog.get_by_role('button', name='Confirm complete history', exact=True).count()
    from portfolio_app.performance.history_observations import HistoryScope
    from portfolio_app.performance.personal_performance import coverage_reasons
    saved = load_journal(root)[0]
    review = saved.securities[0].reviews[-1]
    assert review.date and not review.complete_through
    assert not coverage_reasons(saved, HistoryScope(('position-0',)), load_observations(root)[0],
                                saved.securities[0].records[0].date, review.date)
    assert page.locator('#page-runs').inner_text() == '1'
    assert page.evaluate('window.missingDialogFrames') == 0
    assert dialog.evaluate('e=>e===window.originalDialog')
    assert not page.get_by_test_id('stException').count()
    page.evaluate('cancelAnimationFrame(window.dialogFrame)')
    dialog.get_by_role('button', name='Close', exact=True).first.click(); settle(page)
    playwright.expect(dialog).to_have_count(0)
    playwright.expect(page.locator('#page-runs')).to_have_text('2')


def test_sale_keeps_its_side_and_can_be_completed_from_review(transaction_page):
    page, root = transaction_page
    page.set_viewport_size({'width': 760, 'height': 850})
    dialog = page.get_by_role('dialog')
    runs = page.streamlit_reruns
    runs.click(page, dialog.get_by_role('radio', name='Transactions', exact=True))
    runs.click(page, dialog.get_by_role('button', name='Other transaction'))
    runs.click(page, dialog.get_by_role('button', name='Back to transactions'))
    runs.click(page, dialog.get_by_role('button', name='Add sell'))
    for field, value in [('Quantity sold', '1'), ('Unit price', '14'), ('Fees', '1'), ('Taxes paid / withheld', '2')]:
        runs.commit_text(page, dialog.get_by_role('textbox', name=field, exact=True), value)
        playwright.expect(dialog.get_by_role('textbox', name='Quantity sold')).to_have_value('1')
        playwright.expect(dialog.get_by_role('textbox', name='Quantity bought')).to_have_count(0)
    picker = dialog.get_by_role('combobox', name='Transaction', exact=True)
    for choice in ('Buy', 'Share split', 'Sell'):
        picker.click()
        runs.click(page, page.get_by_role('option', name=choice, exact=True))
        if choice == 'Buy':
            playwright.expect(dialog.get_by_role('textbox', name='Quantity bought')).to_have_value('1')
            playwright.expect(dialog.get_by_role('textbox', name='Taxes paid / withheld')).to_have_count(0)
    playwright.expect(dialog.get_by_role('textbox', name='Taxes paid / withheld')).to_have_value('2')
    playwright.expect(dialog.get_by_role('textbox', name='Unit price')).to_have_value('14')
    runs.click(page, dialog.get_by_role('button', name='Save and review', exact=True))
    playwright.expect(dialog.locator('td .change').first).to_have_text('(-1)')
    runs.click(page, dialog.get_by_role('button', name='Add buy'))
    for field, value in [('Quantity bought', '1'), ('Unit price', '10')]:
        runs.commit_text(page, dialog.get_by_role('textbox', name=field, exact=True), value)
    runs.click(page, dialog.get_by_role('button', name='Save and review', exact=True))
    playwright.expect(dialog.get_by_text('Units and cost match', exact=True)).to_be_visible()
    book, = load_journal(root)[0].securities
    assert not book.active and [e.kind for e in book.records] == ['buy', 'sell', 'buy']
    runs.click(page, dialog.get_by_role('button', name='Apply history', exact=True))
    playwright.expect(dialog.get_by_role('table', name='Transactions', exact=True)).to_be_visible()
    assert load_journal(root)[0].securities[0].active
    assert not page.get_by_test_id('stException').count()


def test_existing_holding_trade_actions_and_share_preview(transaction_page):
    from portfolio_app.ledger.security_history import effective_holdings
    from portfolio_app.portfolio.positions import read_snapshot
    page, root = transaction_page
    (root/'holdings.csv').write_text(
        'id,name,ticker,shares,acquisition_price,acquisition_currency,holdings_confirmed_on\n'
        'invented,Invented holding,SYNTH,1500,100,EUR,2024-01-01\n')
    save_journal(root, Journal(version=5), load_journal(root)[1])
    page.reload()
    runs = page.streamlit_reruns
    runs.click(page, page.get_by_role('button', name='Open position', exact=True))
    dialog = page.get_by_role('dialog')
    runs.click(page, dialog.get_by_role('radio', name='Transactions', exact=True))
    runs.click(page, dialog.get_by_role('button', name='Add buy'))
    for label, value in [('Quantity bought', '1000'), ('Unit price', '94')]:
        runs.commit_text(page, dialog.get_by_role('textbox', name=label, exact=True), value)
    playwright.expect(dialog.get_by_role('button', name='Save and review', exact=True)).to_have_count(0)
    playwright.expect(dialog.get_by_text('Trade purpose', exact=True)).to_have_count(0)
    playwright.expect(dialog.get_by_text('1,500 → 2,500', exact=False)).to_be_visible()
    playwright.expect(dialog.get_by_role('button', name='Save purchase')).to_be_enabled()
    runs.click(page, dialog.get_by_role('button', name='Record as existing history'))
    assert not load_journal(root)[0].securities
    playwright.expect(dialog.get_by_role('button', name='Save and review', exact=True)).to_be_visible()
    playwright.expect(dialog.get_by_text('Holding after save', exact=False)).to_have_count(0)
    playwright.expect(dialog.get_by_text('Holdings change only after', exact=False)).to_have_count(0)
    runs.click(page, dialog.get_by_role('button', name='Save and review', exact=True))
    apply = dialog.get_by_role('button', name='Apply history', exact=True)
    playwright.expect(apply).to_be_enabled()
    table = dialog.get_by_role('table', name='Before import → After import')
    playwright.expect(table.locator('thead th')).to_have_text(
        ['Holding', 'Quantity', 'Remaining cost basis', 'Average cost per unit'])
    playwright.expect(table.locator('tbody tr')).to_have_count(1)
    playwright.expect(table.locator('tbody td')).to_have_text(
        ['1,500 → 1,000 (-500)', '€150,000.00 → €94,000.00 (-€56,000.00)', '€100.00 → €94.00 (-€6.00)'])
    warning = dialog.get_by_test_id('stAlert').filter(has_text='Quantity mismatch')
    playwright.expect(warning).to_have_text('Quantity mismatch · 1,500 → 1,000')
    assert table.bounding_box()['y'] < warning.bounding_box()['y'] < apply.bounding_box()['y']
    details = dialog.get_by_test_id('stExpander').filter(has_text='Transactions (1)')
    playwright.expect(details.locator('details')).not_to_have_attribute('open', '')
    assert warning.bounding_box()['y'] < details.bounding_box()['y'] < dialog.get_by_role('button', name='Edit selection').bounding_box()['y']
    playwright.expect(dialog.get_by_text('Starts at zero', exact=True)).to_have_count(0)
    original = page.viewport_size
    for width in (1280, 760, 390):
        page.set_viewport_size({'width': width, 'height': 850})
        assert table.evaluate('el => el.closest(".scroll").scrollWidth <= el.closest(".scroll").clientWidth')
    page.set_viewport_size(original)
    runs.click(page, dialog.get_by_role('button', name='Back to transactions'))
    book, = load_journal(root)[0].securities
    assert not book.active and book.records[0].quantity == 1000
    assert effective_holdings(read_snapshot(root/'holdings.csv').holdings, (book,)).iloc[0].shares == 1500
    runs.click(page, dialog.get_by_role('button', name='Add buy'))
    playwright.expect(dialog.get_by_role('button', name='Save and review')).to_be_visible()
    runs.click(page, dialog.get_by_role('button', name='Back to transactions'))
    runs.click(page, dialog.get_by_role('button', name='Review against portfolio'))
    runs.click(page, dialog.get_by_role('button', name='Add buy'))
    playwright.expect(dialog.get_by_role('button', name='Record as new purchase')).to_have_count(0)
    for label, value in [('Quantity bought', '500'), ('Unit price', '112')]:
        runs.commit_text(page, dialog.get_by_role('textbox', name=label, exact=True), value)
    runs.click(page, dialog.get_by_role('button', name='Save and review'))
    playwright.expect(table.locator('tbody td')).to_have_text(['1,500', '€150,000.00', '€100.00'])
    playwright.expect(warning).to_have_count(0)
    details = dialog.get_by_test_id('stExpander').filter(has_text='Transactions (2)')
    page.set_viewport_size({'width': 1920, 'height': 1200})
    match = dialog.get_by_test_id('stAlert').filter(has_text='Units and cost match')
    playwright.expect(match).to_be_visible()
    assert table.bounding_box()['y'] < match.bounding_box()['y'] < details.bounding_box()['y']
    frame = table.evaluate('el => el.closest(".scroll").getBoundingClientRect().toJSON()')
    for axis in ('x', 'width'):
        assert frame[axis] == pytest.approx(details.bounding_box()[axis], abs=1)
    playwright.expect(details.get_by_role('table')).to_have_count(0)
    runs.click(page, details.get_by_text('Transactions (2)', exact=True))
    playwright.expect(details.get_by_text('Net change', exact=True)).to_be_visible()
    assert dialog.evaluate('e => e.lastElementChild.scrollHeight <= e.lastElementChild.clientHeight')
    tables = details.get_by_role('table')
    playwright.expect(tables).to_have_count(2)
    playwright.expect(tables.first.locator('tbody tr')).to_have_count(2)
    playwright.expect(tables.first.get_by_text('+1,000', exact=True)).to_be_visible()
    playwright.expect(tables.first.get_by_text('+500', exact=True)).to_be_visible()
    playwright.expect(tables.last.locator('tbody td')).to_have_text(['0', '+1,500', '1,500'])
    assert not load_journal(root)[0].securities[0].active
    runs.click(page, details.get_by_text('Transactions (2)', exact=True))
    playwright.expect(tables).to_have_count(0)
    # After activation, a chart poll can replace a completed dialog's finish
    # frame with EARLY. Require each distinct server-rendered result instead.
    apply.click()
    sell = dialog.get_by_role('button', name='Add sell', exact=True)
    playwright.expect(apply).to_have_count(0)
    playwright.expect(sell).to_be_visible()
    settle(page)
    sell.click()
    quantity = dialog.get_by_role('textbox', name='Quantity sold', exact=True)
    price = dialog.get_by_role('textbox', name='Unit price', exact=True)
    playwright.expect(quantity).to_be_visible()
    settle(page)
    quantity.fill('10')
    quantity.press('Enter')
    playwright.expect(dialog.get_by_text('Unit price: enter a value (zero is allowed).', exact=True)).to_be_visible()
    settle(page)
    price.fill('120')
    price.press('Enter')
    playwright.expect(dialog.get_by_text('Net proceeds: 1,200.00 EUR', exact=True)).to_be_visible()
    playwright.expect(dialog.get_by_text('1,500 → 1,490', exact=False)).to_be_visible()
    settle(page)
    dialog.get_by_role('button', name='Save sale', exact=True).click()
    playwright.expect(sell).to_be_visible()
    settle(page)
    book, = load_journal(root)[0].securities
    sale, = [e for e in book.records if e.kind == 'sell']
    assert sale.id in book.active_ids and sale.quantity == 10 and sale.price == 120
    assert effective_holdings(read_snapshot(root/'holdings.csv').holdings, (book,)).iloc[0].shares == 1490
    assert not page.get_by_test_id('stException').count()


def test_undated_holding_requires_explicit_opening_for_new_purchase(transaction_page):
    page, root = transaction_page
    (root/'holdings.csv').write_text(
        'id,name,ticker,shares,acquisition_price,acquisition_currency\n'
        'invented,Invented holding,SYNTH,1500,100,EUR\n')
    save_journal(root, Journal(version=5), load_journal(root)[1])
    page.reload()
    runs = page.streamlit_reruns
    runs.click(page, page.get_by_role('button', name='Open position', exact=True))
    dialog = page.get_by_role('dialog')
    runs.click(page, dialog.get_by_role('radio', name='Transactions', exact=True))
    runs.click(page, dialog.get_by_role('button', name='Add buy'))
    for label, value in [('Quantity bought', '100'), ('Unit price', '94')]:
        runs.commit_text(page, dialog.get_by_role('textbox', name=label, exact=True), value)
    dates = dialog.get_by_test_id('stDateInput')
    playwright.expect(dates).to_have_count(1)
    runs.click(page, dialog.get_by_role('button', name='Record as new purchase'))
    save = dialog.get_by_role('button', name='Save purchase', exact=True)
    playwright.expect(save).to_have_count(0)
    playwright.expect(dialog.get_by_test_id('stAlert').filter(has_text='already included')).to_be_visible()
    playwright.expect(dates).to_have_count(1)
    runs.click(page, dialog.get_by_role('button', name='Set opening balance'))
    confirm = dialog.get_by_role('button', name='Save opening balance', exact=True)
    playwright.expect(confirm).to_be_disabled()
    playwright.expect(dialog.get_by_text('1,500 units', exact=False)).to_be_visible()
    playwright.expect(dates).to_have_count(1)
    dates.last.get_by_role('spinbutton').first.press('Alt+ArrowDown')
    playwright.expect(page.get_by_role('grid')).to_be_visible()
    page.keyboard.press('ArrowLeft')
    page.keyboard.press('Enter')
    settle(page)
    playwright.expect(confirm).to_be_enabled()
    runs.click(page, confirm)
    playwright.expect(dialog.get_by_text('1,500 → 1,600', exact=False)).to_be_visible()
    playwright.expect(save).to_be_enabled()
    book, = load_journal(root)[0].securities
    confirmed, = book.records
    assert confirmed.kind == 'opening' and confirmed.quantity == Decimal('1500')
    assert confirmed.id in book.active_ids
    runs.click(page, save)
    opening, purchase = load_journal(root)[0].securities[0].records
    assert opening == confirmed and opening.date < purchase.date
    assert purchase.kind == 'buy' and purchase.quantity == 100
    assert not page.get_by_test_id('stException').count()


def test_save_and_add_another_skips_intermediate_review(transaction_page):
    page, root = transaction_page
    (root/'holdings.csv').write_text(
        'id,name,ticker,shares,acquisition_price,acquisition_currency\n'
        'invented,Invented holding,SYNTH,1500,100,EUR\n')
    save_journal(root, Journal(version=5), load_journal(root)[1])
    page.reload()
    runs = page.streamlit_reruns
    runs.click(page, page.get_by_role('button', name='Open position', exact=True))
    dialog = page.get_by_role('dialog')

    def button(name):
        return dialog.get_by_role('button', name=name, exact=True)

    def purchase(quantity, price):
        for label, value in [('Quantity bought', quantity), ('Unit price', price)]:
            runs.commit_text(page, dialog.get_by_role('textbox', name=label, exact=True), value)

    runs.click(page, dialog.get_by_role('radio', name='Transactions', exact=True))
    runs.click(page, button('Add buy'))
    purchase('1000', '94')
    another = button('Save and add another')
    playwright.expect(another).to_be_visible()
    assert button('Save and review').bounding_box()['x'] < another.bounding_box()['x']
    runs.click(page, another)
    playwright.expect(button('Review transactions (1)')).to_be_visible()
    playwright.expect(button('Apply history')).to_have_count(0)
    playwright.expect(dialog.get_by_test_id('stAlert')).to_have_count(0)
    playwright.expect(dialog.get_by_role('textbox', name='Quantity bought')).to_have_value('')
    playwright.expect(dialog.get_by_role('textbox', name='Unit price')).to_have_value('')
    assert not load_journal(root)[0].securities[0].active
    field = dialog.get_by_test_id('stDateInput').get_by_role('spinbutton').first
    field.press('Alt+ArrowDown')
    playwright.expect(page.get_by_role('grid')).to_be_visible()
    page.keyboard.press('ArrowLeft')
    page.keyboard.press('Enter')
    settle(page)
    purchase('500', '112')
    runs.click(page, button('Save and review'))
    table = dialog.get_by_role('table', name='Before import → After import')
    playwright.expect(table.locator('tbody td')).to_have_text(['1,500', '€150,000.00', '€100.00'])
    playwright.expect(dialog.get_by_text('Transactions (2)', exact=True)).to_be_visible()
    book, = load_journal(root)[0].securities
    assert not book.active and len(book.records) == 2
    runs.click(page, button('Apply history'))
    runs.click(page, button('Add sell'))
    playwright.expect(button('Save sale')).to_be_visible()
    playwright.expect(another).to_have_count(0)
    assert not page.get_by_test_id('stException').count()
