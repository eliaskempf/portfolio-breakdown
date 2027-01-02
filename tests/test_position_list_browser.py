"""Optional browser coverage for position list interactions, using invented data."""
from browser_support import open_app
from browser_runtime import browser_session, start_server

import os
import re
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest

from portfolio_app.portfolio.holdings import load_holdings

playwright = pytest.importorskip('playwright.sync_api')


@pytest.fixture
def position_page(tmp_path):
    path = tmp_path / 'holdings.csv'
    path.write_text('position_key,id,name,shares,account\n'
                    'first,a,Invented <b>Token</b>,1,First\n'
                    'second,a,Invented <b>Token</b>,2,Second\n'
                    'third,b,Other invented token,3,Third\n')
    app = tmp_path / 'app.py'
    app.write_text('''
from pathlib import Path
import streamlit as st
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.interface.views.positions.position_ui import render_position_editor
st.set_page_config(layout='wide')
path = Path(__file__).parent / 'holdings.csv'
render_position_editor(path, read_snapshot(path), [], demo=True, embedded=True)
''')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    process = start_server(
        [sys.executable, '-m', 'streamlit', 'run', str(app), '--server.address=127.0.0.1',
         f'--server.port={port}', '--server.headless=true', '--server.fileWatcherType=none',
         '--browser.gatherUsageStats=false'], cwd=tmp_path,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            assert process.poll() is None
            try:
                with urlopen(f'http://127.0.0.1:{port}/_stcore/health', timeout=1):
                    break
            except OSError:
                time.sleep(.1)
        else:
            pytest.fail('Synthetic server did not start')
        with browser_session() as runner:
            browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 1400, 'height': 1000})
            open_app(page, f'http://127.0.0.1:{port}')
            page.get_by_role('table', name='Positions', exact=True).wait_for()
            yield page, path
            browser.close()
    finally:
        process.terminate()
        process.wait(timeout=10)


def test_pencil_after_sort_and_filter_opens_exact_account_and_renames(position_page):
    page, path = position_page
    table = page.get_by_role('table', name='Positions', exact=True)
    for label in ('Invented <b>Token</b> · First', 'Invented <b>Token</b> · Second', 'Other invented token'):
        playwright.expect(table.get_by_role('cell', name=label, exact=True)).to_be_visible()
    # Names are plain text, never markup, and identity survives client sorting.
    playwright.expect(table.locator('b')).to_have_count(0)
    table.get_by_role('button', name='Quantity', exact=True).click()
    table.get_by_role('button', name='Quantity ↑', exact=True).click()
    page.get_by_role('searchbox', name='Filter positions').fill('Second')
    rows = table.locator('tbody tr')
    playwright.expect(rows).to_have_count(1)
    rows.get_by_role('button', name='Edit Invented <b>Token</b> · Second', exact=True).click()
    playwright.expect(page.get_by_role('dialog')).to_have_accessible_name('Edit position · Invented <b>Token</b> · Second')
    account = page.get_by_role('textbox', name='Account / broker (optional)', exact=True)
    playwright.expect(account).to_have_value('Second')
    assert float(page.get_by_role('textbox', name='Quantity held (total)', exact=True).input_value()) == 2.
    name = page.get_by_role('textbox', name='Instrument name', exact=True)
    playwright.expect(name).to_be_enabled()
    name.fill('Custom browser name')
    page.get_by_role('button', name='Save position', exact=True).click()
    playwright.expect(page.get_by_role('dialog')).to_have_count(0)
    table.wait_for()
    stored = load_holdings(path)
    assert stored.name.tolist() == ['Custom browser name', 'Custom browser name', 'Other invented token']
    assert stored.shares.tolist() == [1., 2., 3.]
    assert stored.position_id.tolist() == ['first', 'second', 'third']


def test_keyboard_and_edit_button_open_rows_and_back_returns_to_list(position_page):
    page, _ = position_page
    table = page.get_by_role('table', name='Positions', exact=True)
    editor = page.get_by_role('dialog')
    table.locator('tbody tr').first.focus()
    page.keyboard.press('ArrowDown')
    page.keyboard.press('Enter')
    playwright.expect(editor).to_have_accessible_name('Invented <b>Token</b> · Second')
    playwright.expect(editor.get_by_role('heading', level=3, name='Invented <b>Token</b> · Second')).to_be_visible()
    editor.get_by_role('button', name='Edit position').click()
    name = editor.get_by_role('textbox', name='Instrument name', exact=True)
    playwright.expect(name).to_be_visible()
    account = editor.get_by_role('textbox', name='Account / broker (optional)', exact=True)
    playwright.expect(account).to_have_value('Second')
    editor.get_by_role('button', name='Cancel', exact=True).click()
    # The table stays mounted behind the editor during cancellation.
    playwright.expect(editor).to_have_count(0)
    playwright.expect(table).to_be_visible()
    table.get_by_role('button', name='Edit Other invented token · Third', exact=True).click()
    playwright.expect(editor).to_have_accessible_name('Edit position')
    playwright.expect(name).to_have_value('Other invented token')
    playwright.expect(account).to_have_value('Third')
    assert not page.page_errors()


def test_matching_short_fund_names_reveal_the_share_class(position_page):
    page, path = position_page
    funds = ['Invented Cloud UCITS ETF Accumulating', 'Invented Cloud UCITS ETF Distributing']
    path.write_text('position_key,id,name,shares,account\n' +
                    ''.join(f'fund-{i},fund-{i},{name},4,Sample\n' for i, name in enumerate(funds)))
    page.reload()
    table = page.get_by_role('table', name='Positions', exact=True)
    for name in funds:
        playwright.expect(table.get_by_role('cell', name=name, exact=True)).to_be_visible()
        playwright.expect(table.get_by_role('button', name='Edit ' + name, exact=True)).to_be_visible()
    table.get_by_role('cell', name=funds[1], exact=True).click()
    playwright.expect(page.get_by_role('dialog')).to_have_accessible_name(funds[1])


def test_metric_columns_sort_numerically_keep_missing_last_and_preserve_identity(position_page):
    from dataclasses import asdict
    from portfolio_app.interface.shared.list_ui import HTML, JS, ListColumn
    page, _ = position_page
    # Execute the actual component renderer with invented metric values. AppTest
    # separately verifies that the controls supply these columns and row values.
    data = {'context': 'synthetic-metrics', 'revision': 'synthetic-revision',
            'title': 'Synthetic metrics', 'interactive': True, 'editable': False,
            'searchLabel': 'Filter metrics', 'searchFields': ['name'], 'defaultSort': 'value',
            'columns': [asdict(column) for column in [ListColumn('name', 'Investment'),
                ListColumn('value', 'Value', numeric=True),
                ListColumn('metric_trailing_pe', 'P/E (trailing)', numeric=True,
                           display='metric_trailing_pe_display', tooltip='metric_trailing_pe_note')]],
            'rows': [dict(id=identity, name=name, quantity=1, account='Invented', portfolio='',
                          metric_trailing_pe=value, metric_trailing_pe_note='Invented metric source',
                          metric_trailing_pe_display='N/M' if value is None else None)
                     for identity, name, value in [('large', 'Invented large', 100),
                         ('missing', 'Invented missing', None), ('small', 'Invented small', 20)]]}
    page.evaluate('''([html, js, data]) => {
        const root = document.createElement('div'); root.id = 'synthetic-metrics';
        root.style.cssText = 'position:fixed;top:100px;left:20px;z-index:2147483647;background:white;padding:20px';
        root.innerHTML = html; document.body.appendChild(root);
        const render = new Function('return (' + js.replace('export default', '') + ')')();
        render({parentElement: root, data, setTriggerValue: (key, value) => {window.syntheticMetricEvent = value;}});
    }''', [HTML, JS, data])
    root = page.locator('#synthetic-metrics')
    root.get_by_role('button', name='P/E (trailing)', exact=True).click()
    assert root.locator('tbody tr').evaluate_all('(rows) => rows.map(r => r.dataset.positionId)') == ['small', 'large', 'missing']
    root.get_by_role('button', name='P/E (trailing) ↑', exact=True).click()
    assert root.locator('tbody tr').evaluate_all('(rows) => rows.map(r => r.dataset.positionId)') == ['large', 'small', 'missing']
    playwright.expect(root.locator('tbody tr').last.locator('td').nth(2)).to_have_text('N/M')
    root.get_by_role('searchbox').fill('small')
    root.locator('tbody tr').dblclick()
    assert page.evaluate('window.syntheticMetricEvent.id') == 'small'


def test_header_help_does_not_change_scroll_extent(position_page):
    page, _ = position_page
    table = page.get_by_role('table', name='Positions', exact=True)
    for width in (1400, 620):
        page.set_viewport_size({'width': width, 'height': 1000})
        for button in table.locator('th button').all():
            button.scroll_into_view_if_needed()
            before = table.evaluate('el => [el.parentElement.scrollWidth, el.parentElement.scrollHeight]')
            button.hover()
            hint = button.locator('..').locator('.header-help')
            playwright.expect(hint).to_be_visible()
            assert table.evaluate('el => [el.parentElement.scrollWidth, el.parentElement.scrollHeight]') == before
            bounds = hint.bounding_box()
            assert bounds['x'] >= 0 and bounds['x'] + bounds['width'] <= width
            button.focus()
            playwright.expect(hint).to_be_visible()
            button.press('Escape')
            playwright.expect(hint).not_to_be_visible()


def test_unknown_starting_cost_can_be_inspected_and_cancelled(tmp_path):
    from dataclasses import replace
    from test_history_data_browser import history_page
    from test_history_ui import fixture
    from portfolio_app.ledger.account_journal import load_journal, save_journal

    fixture(tmp_path)
    holdings = tmp_path / 'holdings.csv'
    holdings.write_text('id,name,shares,acquisition_price,acquisition_currency\ninvented,Invented,10,,EUR\n')
    journal, revision = load_journal(tmp_path)
    book = journal.securities[0]
    opening = replace(book.records[0], amount=None)
    save_journal(tmp_path, replace(journal, securities=(replace(book, records=(opening,)),)), revision)
    (tmp_path / 'demo_prices.json').write_text('{"prices": {}, "fx": {}}')
    script = tmp_path / 'preview.py'
    # Keep the list render in progress while the user reopens the cancelled edit.
    script.write_text("""from pathlib import Path
import time
from portfolio_app.interface.ui import render_app
from portfolio_app.interface.views.history import transaction_list_ui

if not hasattr(transaction_list_ui, 'original_render_list'):
    transaction_list_ui.original_render_list = transaction_list_ui.render_transaction_list
    def slow_list(*args, **kwargs):
        transaction_list_ui.original_render_list(*args, **kwargs)
        time.sleep(.5)
    transaction_list_ui.render_transaction_list = slow_list
render_app(Path(__file__).parent, demo=True)
""")
    evidence = {path: path.read_bytes() for path in (holdings, tmp_path / 'account-journal.json')}
    with history_page(script) as page:
        page.get_by_role('button', name='Edit Invented', exact=True).click()
        dialog = page.get_by_role('dialog')
        dialog.get_by_role('button', name='Replace balance', exact=True).click()
        playwright.expect(dialog.get_by_role('textbox', name='Total quantity')).to_have_value('10')
        dialog.get_by_role('button', name='Back to position', exact=True).click()
        opening_row = dialog.get_by_role('row').filter(has_text='Opening position')
        playwright.expect(opening_row).to_contain_text('Unknown')
        opening_row.get_by_role('button').click()
        field = dialog.get_by_role('textbox', name='Total acquisition cost')
        playwright.expect(field).to_have_value('')
        playwright.expect(dialog.get_by_role('textbox', name='Quantity')).to_have_value('10')
        field.fill('96')
        dialog.get_by_role('button', name='Cancel', exact=True).click()
        playwright.expect(opening_row).to_contain_text('Unknown')
        opening_row.get_by_role('button').click()
        playwright.expect(field).to_have_value('')
        field.fill('97')
        dialog.get_by_role('button', name='Close position editor', exact=True).click()
        playwright.expect(dialog).to_have_count(0)
        page.get_by_role('button', name='Edit Invented', exact=True).click()
        playwright.expect(opening_row).to_contain_text('Unknown')
        playwright.expect(field).to_have_count(0)
        opening_row.get_by_role('button').click()
        playwright.expect(field).to_have_value('')
        dialog.get_by_role('button', name='Close position editor', exact=True).click()
        playwright.expect(dialog).to_have_count(0)
        playwright.expect(page.get_by_role('tab', name='Overview')).to_have_attribute('aria-selected', 'true')
        playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
    assert all(path.read_bytes() == before for path, before in evidence.items())


def test_holdings_and_history_keep_their_own_filter(position_page):
    page, _ = position_page
    positions = page.get_by_role('searchbox', name='Filter positions')
    playwright.expect(positions).to_have_accessible_description(re.compile('account'))
    positions.fill('Second')
    page.get_by_text('History', exact=True).first.click()
    history = page.get_by_role('searchbox', name='Filter history')
    playwright.expect(history).to_have_value('')
    history.fill('Other invented token')
    rows = page.get_by_role('table', name='History status').locator('tbody tr')
    playwright.expect(rows).to_have_count(1)
    rows.first.click()
    dialog = page.get_by_role('dialog')
    playwright.expect(dialog).to_contain_text('Other invented token')
    dialog.get_by_role('button', name='Close', exact=True).last.click()
    page.get_by_text('Holdings', exact=True).first.click()
    playwright.expect(positions).to_have_value('Second')
