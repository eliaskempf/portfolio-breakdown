"""Real backup upload/download, cancellation, activation and restart, offline."""
from browser_runtime import browser_session, start_server
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import pytest

from portfolio_app.demo_data.demo import create_demo_data
from portfolio_app.runtime.launcher import choose_port, request_instance
from portfolio_app.portfolio.portfolio_settings import save_settings
from portfolio_app.workspace.workspace import inventory
from portfolio_app.workspace.workspace_selection import selection
from browser_support import check_menu_hover, open_app, open_app_menu, select_tab, settle, settle_layout

playwright = pytest.importorskip('playwright.sync_api')


@pytest.fixture
def backup_app(tmp_path):
    workspace = create_demo_data(tmp_path / 'invented original ü')
    save_settings(workspace, 'GBP', None)
    (tmp_path / 'fixture.json').write_bytes((workspace / 'demo_prices.json').read_bytes())
    # A synthetic harness replaces only providers, retaining the actual launcher,
    # control endpoint, Streamlit UI and durable workspace selection.
    view = tmp_path / 'offline_view.py'
    view.write_text('''import argparse
from pathlib import Path
from portfolio_app.interface.ui import render_app
from portfolio_app.market.prices import PriceService, StaticProvider
from portfolio_app.workspace.workspace_selection import selection
from portfolio_app.funds.etf_refresh import coordinator
coordinator.schedule = lambda *a, **kw: False
parser = argparse.ArgumentParser()
parser.add_argument('--data-dir', type=Path)
parser.add_argument('--demo-dir', type=Path)
parser.add_argument('--demo-seed', choices=('live', 'offline'))
parser.add_argument('--skip-intro', action='store_true')
parser.add_argument('--managed', action='store_true')
args = parser.parse_args()
chosen = selection(args.data_dir).directory
render_app(args.data_dir, demo_dir=args.demo_dir, demo_seed=args.demo_seed, managed=args.managed,
           price_service=PriceService(StaticProvider(args.data_dir.parent / 'fixture.json')))
''')
    supervisor = tmp_path / 'supervisor.py'
    supervisor.write_text(f'''from pathlib import Path
import portfolio_app.runtime.app as app
real = app.run_server
def run(command, *args, **kwargs):
    command[command.index(str(app.package_path('ui.py')))] = {str(view)!r}
    return real(command, *args, **kwargs)
app.run_server = run
app.main()
''')
    log = (tmp_path / 'synthetic-server.log').open('w')
    children = []
    def start():
        child = start_server([sys.executable, str(supervisor), '--data-dir', str(workspace),
                                  '--server.port', str(choose_port(0)),
                                  '--foreground', '--no-browser', '--offline-demo', '--skip-intro'],
                                 stdout=log, stderr=log)
        children.append(child)
        for _ in range(150):
            assert child.poll() is None, 'Synthetic launcher failed; inspect its temporary log.'
            info = request_instance(workspace)
            if info and info['ready']:
                return info['url']
            time.sleep(.1)
        raise AssertionError('Synthetic launcher did not become ready')
    def stop():
        from portfolio_app.runtime.launcher import stop_instance
        # The UI can close the control endpoint before the supervisor exits.
        if request_instance(workspace) is not None:
            assert stop_instance(workspace)
        assert children[-1].wait(timeout=15) == 0
    try:
        yield workspace, start, stop
    finally:
        for child in children:
            if child.poll() is None:
                # Let the launcher stop its Streamlit child too. Terminating
                # just the supervisor leaves a server behind on Windows.
                try:
                    stop()
                finally:
                    if child.poll() is None:
                        if sys.platform == 'win32':
                            subprocess.run(['taskkill', '/PID', str(child.pid), '/T', '/F'],
                                           check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        else:
                            child.terminate()
                        child.wait(timeout=15)
        log.close()


def settings(page, action):
    playwright.expect(page.get_by_test_id('stApp')).to_have_attribute('data-test-script-state', 'notRunning')
    open_app_menu(page)
    page.get_by_role('menuitem', name=action, exact=True).click()
    return page.get_by_role('dialog', name=action, exact=True)


def test_archive_review_cancel_switch_restart_and_tabs(backup_app, tmp_path):
    original, start, stop = backup_app
    before = inventory(original)
    url = start()
    with browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        page.set_default_timeout(15000)
        open_app(page, url)
        page.get_by_role('tab', name='Overview', exact=True).wait_for()
        stale = browser.new_page()
        open_app(stale, url)
        stale.get_by_role('tab', name='Overview', exact=True).wait_for()
        open_app_menu(stale, 'Settings')
        stale.get_by_role('button', name='Change currency…').click()
        stale.get_by_role('radio', name='USD', exact=True).click()
        stale_dialog = stale.get_by_role('dialog', name='Change portfolio currency')
        playwright.expect(stale_dialog).to_be_visible()
        dialog = settings(page, 'Create backup')
        with page.expect_download() as downloaded:
            dialog.get_by_role('button', name='Download backup').click()
        archive = tmp_path / 'invented.portfolio-backup.zip'
        downloaded.value.save_as(archive)
        from portfolio_app.workspace.backup import inspect_backup
        draft = inspect_backup(archive.read_bytes())
        assert draft.digests == before
        draft.close()
        dialog.get_by_role('button', name='Close backup').click()
        dialog = settings(page, 'Restore backup')
        dialog.locator('input[type=file]').set_input_files(archive)
        dialog.get_by_role('button', name='Review backup').click()
        playwright.expect(dialog).to_contain_text('Currency: GBP')
        settle(page)
        playwright.expect(dialog.get_by_role('textbox', name='New workspace folder')).not_to_have_value('')
        target = Path(dialog.get_by_role('textbox', name='New workspace folder').input_value())
        dialog.get_by_role('button', name='Cancel restore').click()
        assert not target.exists() and selection(original).directory == original
        assert inventory(original) == before
        dialog = settings(page, 'Restore backup')
        dialog.locator('input[type=file]').set_input_files(archive)
        dialog.get_by_role('button', name='Review backup').click()
        target = tmp_path / 'restored chosen é'
        field = dialog.get_by_role('textbox', name='New workspace folder')
        field.fill(str(original)); field.press('Tab')
        playwright.expect(dialog.get_by_role('button', name='Restore and switch')).to_be_disabled()
        field.fill(str(target)); field.press('Tab')
        playwright.expect(dialog.get_by_role('button', name='Restore and switch')).to_be_enabled()
        dialog.get_by_role('button', name='Restore and switch').click()
        playwright.expect(dialog).not_to_be_visible()
        page.get_by_role('tab', name='Overview', exact=True).wait_for()
        assert page.url == url + '/' or page.url == url
        assert selection(original).directory == target
        assert inventory(target) == before == inventory(original)
        stale_dialog.get_by_role('button', name='Apply currency change').click()
        playwright.expect(stale_dialog).to_contain_text('active portfolio changed')
        assert inventory(original) == before
        stale_dialog.get_by_role('button', name='Cancel currency change').click()
        stale.get_by_role('tab', name='Positions', exact=True).click()
        playwright.expect(stale.get_by_test_id('stApp')).to_have_attribute('data-test-script-state', 'notRunning')
        playwright.expect(stale.get_by_test_id('stException')).to_have_count(0)
        stale.close()
        for name in ['Positions', 'Exposure', 'Rebalance', 'Overview']:
            select_tab(page, name)
        stop()
        page.goto(start())
        page.get_by_role('tab', name='Overview', exact=True).wait_for()
        open_app_menu(page, 'Settings')
        playwright.expect(page.get_by_text('Portfolio currency · GBP', exact=True)).to_be_visible()
        assert request_instance(original)['workspace']['directory'] == str(target)
        assert inventory(original) == before
        browser.close()


def test_bad_upload_and_dismiss_write_nothing(backup_app):
    original, start, _ = backup_app
    before = inventory(original)
    with browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        page = browser.new_page()
        page.goto(start())
        page.get_by_role('tab', name='Overview', exact=True).wait_for()
        dialog = settings(page, 'Restore backup')
        dialog.locator('input[type=file]').set_input_files(dict(name='bad.zip', mimeType='application/zip', buffer=b'invented invalid archive'))
        dialog.get_by_role('button', name='Review backup').click()
        playwright.expect(dialog).to_contain_text('Invalid or damaged')
        page.keyboard.press('Escape')
        playwright.expect(dialog).not_to_be_visible()
        assert selection(original).directory == original
        assert inventory(original) == before
        playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
        browser.close()


def check_menu_alignment(menu):
    label_edges = menu.get_by_role('menuitem').evaluate_all("""items => items.map(item => {
        const range = document.createRange();
        range.selectNodeContents(item.querySelector('p') || item);
        return range.getBoundingClientRect().left;
    })""")
    assert max(label_edges) - min(label_edges) <= 1


@pytest.mark.parametrize('width', [390, 1440])
def test_app_menu_groups_actions_and_allows_safe_shutdown_cancel(backup_app, width):
    workspace, start, _ = backup_app
    with browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': width, 'height': 844})
        page.goto(start())
        page.get_by_role('tab', name='Overview', exact=True).wait_for()
        menu = page.get_by_role('button', name='App menu', exact=True)
        menu.focus()
        page.keyboard.press('Enter')
        body = page.get_by_role('menu', name='App menu', exact=True)
        playwright.expect(body.get_by_role('menuitem', name='Settings')).to_be_focused()
        check_menu_alignment(body)
        playwright.expect(body.get_by_role('menuitem', name='User guide')).to_be_visible()
        check_menu_hover(page, body.get_by_role('menuitem', name='User guide'))
        check_menu_hover(page, body.get_by_role('menuitem', name='Print current view'))
        divider_gaps = body.evaluate("""menu => {
            const elements = [...menu.querySelectorAll('[role=menuitem], hr')];
            return elements.flatMap((element, index) => {
                if (element.tagName !== 'HR') return [];
                const line = element.getBoundingClientRect();
                const above = elements[index - 1].getBoundingClientRect();
                const below = elements[index + 1].getBoundingClientRect();
                return [[line.top - above.bottom, below.top - line.bottom]];
            });
        }""")
        assert divider_gaps
        for above, below in divider_gaps:
            assert min(above, below) > 0
            assert abs(above - below) <= 1
        page.keyboard.press('ArrowDown')
        playwright.expect(body.get_by_role('menuitem', name='Print current view')).to_be_focused()
        page.keyboard.press('End')
        if width == 390:
            close = body.get_by_role('menuitem', name='Close', exact=True)
            playwright.expect(close).to_be_focused()
            bounds = body.bounding_box()
            assert abs(bounds['y'] + bounds['height'] - 844) < 2
            page.keyboard.press('ArrowUp')
        stop = body.get_by_role('menuitem', name='Stop application')
        playwright.expect(stop).to_be_focused()
        page.keyboard.press('Enter')
        dialog = page.get_by_role('dialog', name='Stop application', exact=True)
        keep = dialog.get_by_role('button', name='Keep running')
        playwright.expect(keep).to_be_focused()
        keep.click()
        playwright.expect(dialog).to_have_count(0)
        playwright.expect(menu).to_be_focused()
        open_app_menu(page).get_by_role('menuitem', name='Stop application').click()
        playwright.expect(keep).to_be_focused()
        page.keyboard.press('Escape')
        playwright.expect(dialog).to_have_count(0)
        settings(page, 'Create backup').get_by_role('button', name='Close backup').click()
        guide = open_app_menu(page).get_by_role('menuitem', name='User guide')
        playwright.expect(guide).to_be_visible()
        page.keyboard.press('Escape')
        playwright.expect(body).to_be_hidden()
        assert request_instance(workspace)['ready']
        browser.close()


def test_confirm_stop_ends_the_managed_instance(backup_app):
    workspace, start, _ = backup_app
    url = start()
    with browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        page = browser.new_page()
        open_app(page, url)
        open_app_menu(page).get_by_role('menuitem', name='Stop application').click()
        dialog = page.get_by_role('dialog', name='Stop application', exact=True)
        playwright.expect(dialog.get_by_role('button', name='Keep running')).to_be_focused()
        dialog.get_by_role('button', name='Confirm stop').click()
        deadline = time.monotonic() + 15
        while request_instance(workspace) and time.monotonic() < deadline:
            time.sleep(.1)
        assert request_instance(workspace) is None
        browser.close()


def row_action(page, name, action):
    row = page.get_by_test_id('stHorizontalBlock').filter(has=page.locator('.portfolio-name', has_text=name))
    row.get_by_role('button', name='Actions', exact=True).click()
    item = page.get_by_role('menuitem', name=action, exact=True)
    if action == 'Duplicate':
        check_menu_hover(page, item)
    item.click()


def test_portfolio_dialog_focus_after_previous_dialog_unmounts(monkeypatch):
    from portfolio_app.interface.views.workspace import portfolio_ui

    with browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        page = browser.new_page()
        page.set_content('<div role="dialog"><input disabled id="name"><button>Cancel</button></div>')
        monkeypatch.setattr(portfolio_ui.st, 'html', lambda html, **kwargs: page.add_script_tag(
            content=html.removeprefix('<script>').strip().removesuffix('</script>')))
        portfolio_ui._focus_dialog_control('#name')
        # Keep the field disabled beyond the old 30-frame focus window.
        page.evaluate('''async () => {
            for (let i = 0; i < 35; i++) await new Promise(requestAnimationFrame);
            document.querySelector('#name').disabled = false;
        }''')
        playwright.expect(page.locator('#name')).to_be_focused()
        page.set_content('<div role="dialog"><input id="name"><button>Cancel</button></div>')
        page.get_by_role('button').focus()
        portfolio_ui._focus_dialog_control('#name')
        page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => resolve()))')
        playwright.expect(page.get_by_role('button')).to_be_focused()
        browser.close()


def test_manage_personal_portfolios(backup_app):
    original, start, stop = backup_app
    url = start()
    with browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 1280, 'height': 850})
        page.set_default_timeout(12000)
        open_app(page, url)
        picker = page.locator('.st-key-portfolio_picker button:visible')
        dialog = page.get_by_role('dialog')

        def choose(label):
            settle(page)
            picker.click()
            page.get_by_role('menuitem', name=label, exact=True).click()

        def button(label):
            dialog.get_by_role('button', name=label, exact=True).first.click()

        def named(label, name):
            field = dialog.get_by_label('Portfolio name')
            playwright.expect(field).to_be_focused()
            if label == 'Create portfolio':
                playwright.expect(dialog).to_have_accessible_name('New portfolio')
                playwright.expect(field).to_have_value('')
            else:
                playwright.expect(dialog).to_have_accessible_name(label + ' portfolio')
                playwright.expect(field).to_have_value('My portfolio' if label == 'Rename' else 'Copy of Synthetic A')
            field.fill(name)
            if label == 'Create portfolio':
                field.press('Enter')
            else:
                button(label)
            playwright.expect(dialog).not_to_be_visible()
            playwright.expect(picker).to_contain_text(name)
            playwright.expect(page.get_by_test_id('stException')).to_have_count(0)

        picker.click()
        menu = page.get_by_role('menu')
        playwright.expect(menu.locator('[aria-current=true]')).to_contain_text('My portfolio')
        playwright.expect(menu.locator('hr')).to_have_count(1)
        check_menu_hover(page, menu.get_by_role('menuitem', name='Demo portfolio'))
        check_menu_alignment(menu)
        check = menu.locator('[aria-current=true]').evaluate('''el => {
            const mark = getComputedStyle(el, '::after');
            return [mark.content, parseFloat(mark.right)];
        }''')
        assert '✓' in check[0] and 0 <= check[1] < 24
        assert menu.locator('[role=menuitem], hr').evaluate_all(
            "els => els.map(el => el.tagName === 'HR' ? '-' : el.innerText.trim())")[:5] == [
                'My portfolio', 'Demo portfolio', '-', 'New portfolio', 'Manage portfolios']
        page.keyboard.press('End')
        playwright.expect(menu.get_by_role('menuitem', name='Manage portfolios')).to_be_focused()
        page.keyboard.press('Enter')
        playwright.expect(dialog).to_have_accessible_name('Manage portfolios')
        page.streamlit_reruns.click(page, dialog.get_by_text('Show demo portfolio in selector', exact=True))
        row_action(page, 'My portfolio', 'Rename')
        named('Rename', 'Synthetic A')
        assert selection(original).directory == original
        picker.click()
        playwright.expect(page.get_by_role('menuitem', name='New portfolio')).to_be_visible()
        playwright.expect(page.get_by_role('menuitem', name='Demo portfolio')).to_have_count(0)
        page.get_by_role('menuitem', name='New portfolio').click()
        named('Create portfolio', 'Synthetic B')
        page.get_by_role('tab', name='Positions', exact=True).wait_for()
        assert not (selection(original).directory / 'holdings.csv').exists()
        stop()
        open_app(page, start())
        playwright.expect(picker).to_contain_text('Synthetic B')
        picker.click()
        playwright.expect(page.get_by_role('menuitem', name='Synthetic A')).to_be_visible()
        playwright.expect(page.get_by_role('menuitem', name='Demo portfolio')).to_have_count(0)
        page.keyboard.press('Escape')
        choose('Synthetic A')
        playwright.expect(picker).to_contain_text('Synthetic A')
        page.locator('.js-plotly-plot').first.wait_for()
        choose('Manage portfolios')
        row_action(page, 'Synthetic A', 'Duplicate')
        named('Duplicate', 'Synthetic C')
        copy = selection(original).directory
        assert copy != original and (copy / 'holdings.csv').read_bytes() == (original / 'holdings.csv').read_bytes()
        choose('Manage portfolios')
        row_action(page, 'Synthetic A', 'Delete')
        button('Archive instead')
        playwright.expect(dialog).not_to_be_visible()
        assert selection(original).entries[0].archived
        choose('Manage portfolios')
        dialog.get_by_text('Archived portfolios (1)', exact=True).click()
        row_action(page, 'Synthetic A', 'Unarchive')
        dialog.get_by_role('button', name='Cancel', exact=True).wait_for()
        button('Unarchive')
        playwright.expect(dialog).not_to_be_visible()
        choose('Manage portfolios')
        row_action(page, 'Synthetic C', 'Delete')
        playwright.expect(dialog).to_contain_text('Permanently delete “Synthetic C”?')
        button('Delete permanently')
        playwright.expect(dialog).not_to_be_visible()
        playwright.expect(picker).to_contain_text('Synthetic A')
        assert not (copy / 'holdings.csv').exists() and (original / 'holdings.csv').exists()
        playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
        browser.close()


def test_stale_delete_and_last_archived_portfolio(backup_app):
    original, start, stop = backup_app
    url = start()
    with browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 390, 'height': 850})
        page.set_default_timeout(12000)
        open_app(page, url)
        picker = page.locator('.st-key-portfolio_picker button:visible')
        brand = page.locator('.app-brand').bounding_box()
        assert picker.bounding_box()['y'] >= brand['y'] + brand['height']
        picker.click()
        page.get_by_role('menuitem', name='Manage portfolios').click()
        dialog = page.get_by_role('dialog')
        row_action(page, 'My portfolio', 'Delete')
        confirm = dialog.get_by_role('button', name='Delete permanently')
        confirm.wait_for()
        playwright.expect(dialog.get_by_test_id('stAlertContentError')).to_contain_text('This cannot be undone.')
        playwright.expect(dialog.get_by_role('button', name='Cancel')).to_be_focused()
        # A concurrent change from the same launcher invalidates this tab's request.
        result = request_instance(original, 'manage', payload=dict(action='rename', generation=0,
                                  key='My portfolio', name='Synthetic'))
        assert not result['error']
        confirm.click()
        playwright.expect(dialog).to_contain_text('active portfolio changed')
        dialog.get_by_role('button', name='Cancel').click()
        playwright.expect(picker).to_contain_text('Synthetic')
        picker.click()
        page.get_by_role('menuitem', name='Manage portfolios').click()
        row_action(page, 'Synthetic', 'Archive')
        dialog.get_by_role('button', name='Cancel').wait_for()
        dialog.get_by_role('button', name='Archive', exact=True).click()
        page.get_by_text('No active portfolio', exact=True).wait_for()
        page.get_by_role('button', name='Manage portfolios').click()
        dialog.get_by_text('Archived portfolios (1)', exact=True).click()
        row_action(page, 'Synthetic', 'Unarchive')
        dialog.get_by_role('button', name='Cancel').wait_for()
        dialog.get_by_role('button', name='Unarchive').click()
        playwright.expect(picker).to_contain_text('Synthetic')
        page.locator('.js-plotly-plot').first.wait_for()
        playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
        assert selection(original).directory == original and (original / 'holdings.csv').exists()
        browser.close()


def test_missing_portfolio_after_restart_can_be_removed_from_list(backup_app, tmp_path):
    original, start, stop = backup_app
    start()
    result = request_instance(original, 'manage', payload=dict(action='duplicate', generation=0,
                              key='My portfolio', name='Moved'))
    assert not result['error']
    stop()
    saved = selection(original).directory
    moved = tmp_path / 'new location'
    saved.rename(moved)
    before = inventory(moved)
    url = start()
    with browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        page = browser.new_page()
        page.set_default_timeout(12000)
        open_app(page, url)
        picker = page.locator('.st-key-portfolio_picker button:visible')
        playwright.expect(picker).to_contain_text('Moved')
        page.get_by_text('Portfolio folder unavailable. Check its location.', exact=True).wait_for()
        picker.click()
        page.get_by_role('menuitem', name='Manage portfolios').click()
        dialog = page.get_by_role('dialog')
        remove = dialog.get_by_role('button', name='Remove from list')
        row_action(page, 'Moved', 'Remove from list')
        playwright.expect(dialog).to_contain_text('without deleting files?')
        remove.click()
        playwright.expect(picker).to_contain_text('My portfolio')
        page.locator('.js-plotly-plot').first.wait_for()
        playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
        assert not saved.exists() and inventory(moved) == before
        assert len(selection(original).entries) == 1
        browser.close()
