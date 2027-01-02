"""Optional real-browser onboarding coverage using exclusively invented holdings."""
from browser_runtime import browser_session, start_server
import os
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest

from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.localization import catalog
from browser_support import open_app, settle
from synthetic_view import synthetic_view

playwright = pytest.importorskip('playwright.sync_api')


def _link_review():
    from pathlib import Path
    from unittest.mock import patch
    import streamlit as st
    from portfolio_app.interface.shared.presentation import apply_style
    from portfolio_app.interface.views.ingestion.import_ui import render_listing_link
    from portfolio_app.localization import PresentationPreferences
    from portfolio_app.market.acquisition import Failure, Unavailable
    from portfolio_app.market.instruments import Instrument, InstrumentSearch
    from portfolio_app.portfolio.positions import read_snapshot

    root = Path(__file__).parent
    path = root / 'holdings.csv'
    st.set_page_config(layout='wide')
    st.session_state.app_presentation = PresentationPreferences(language=(root / 'language').read_text())
    apply_style()
    listings = [Instrument('SYN', 'Synthetic', 'Venue', 'ETF', 'DE0005933931')]
    with patch.object(InstrumentSearch, 'search', return_value=listings), \
            patch.object(InstrumentSearch, 'details', side_effect=Unavailable(Failure.CONFLICT)):
        render_listing_link(path, read_snapshot(path), [], demo=False)


@pytest.mark.parametrize('language,width', [('en', 1366), ('de', 390)])
def test_link_review_rejects_a_changed_identity_by_keyboard(tmp_path, language, width):
    tr = catalog(language).gettext
    (tmp_path / 'language').write_text(language)
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,isin,shares,instrument_type\n'
                    'sample,Duplicate,IE00BMC38736,2,etf\n'
                    'other,Duplicate,DE0005933931,2,etf\n'
                    + ''.join(f'item{i},Other {i},,1,equity\n' for i in range(6)))
    before = path.read_bytes()
    with synthetic_view(tmp_path, _link_review) as url, browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'),
            args=['--no-sandbox', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'])
        page = browser.new_page(viewport={'width': width, 'height': 950})
        page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
        open_app(page, url)
        local = page.get_by_role('textbox', name=f"{tr('Search')} · {tr('Instrument to link')}", exact=True)
        local.fill('NO MATCH')
        local.press('Enter')
        playwright.expect(page.get_by_text(tr('No matching rows.'), exact=True)).to_be_visible()
        local.fill('DE0005933931')
        local.press('Enter')
        chosen = page.get_by_role('radio', name='Duplicate · DE0005933931', exact=True)
        chosen.press('Space')
        playwright.expect(chosen).to_be_checked()
        search = page.get_by_role('button', name=tr('Search listings'), exact=True)
        search.press('Enter')
        listing = page.get_by_role('radiogroup', name=tr('Price listing'), exact=True)
        playwright.expect(listing.get_by_role('radio')).to_be_checked()
        save = page.get_by_role('button', name=tr('Save listing'), exact=True)
        playwright.expect(save).to_be_disabled()
        confirm = page.get_by_role('checkbox',
            name=tr('I confirm this is the same instrument/share class and intended exchange listing'), exact=True)
        confirm.press('Space')
        playwright.expect(save).to_be_enabled()
        save.press('Enter')
        message = tr('The listing details conflict. Check the identifier, currency and instrument type.')
        playwright.expect(page.get_by_role('alert').filter(has_text=message)).to_be_visible()
        playwright.expect(save).to_have_count(0)
        search.press('Enter')
        playwright.expect(save).to_be_disabled()
        playwright.expect(confirm).not_to_be_checked()
        assert path.read_bytes() == before and not page.locator('[data-testid="stException"]').count()
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        browser.close()


@pytest.fixture
def import_page(tmp_path, request):
    app = tmp_path / 'app.py'
    delayed_navigation = getattr(request, 'param', None) == 'delayed_navigation'
    gate = '''
import time
import portfolio_app.interface.shared.presentation as presentation
if not hasattr(presentation, '_synthetic_empty_overview'):
    presentation._synthetic_empty_overview = presentation.empty_overview
    def gated_overview():
        presentation._synthetic_empty_overview()
        root = Path(__file__).parent
        deadline = time.monotonic() + 10
        while (root / 'hold-overview').exists():
            if time.monotonic() >= deadline:
                raise RuntimeError('Synthetic navigation gate was not released')
            time.sleep(.01)
    presentation.empty_overview = gated_overview
''' if delayed_navigation else ''
    if getattr(request, 'param', None) == 'delayed_transaction_save':
        gate = """
import time
from portfolio_app.interface.views.ingestion import csv_transaction_import_ui as transaction_ui
root = Path(__file__).parent
if (root / 'transaction-saved').exists():
    (root / 'next-render').touch()
if not hasattr(transaction_ui, '_synthetic_save'):
    transaction_ui._synthetic_save = transaction_ui.save_transaction_import
    def gated_save(*args, **kwargs):
        result = transaction_ui._synthetic_save(*args, **kwargs)
        (root / 'transaction-saved').touch()
        deadline = time.monotonic() + 15
        while not (root / 'next-render').exists():
            if time.monotonic() >= deadline:
                raise RuntimeError('Expected another render during the synthetic save')
            time.sleep(.01)
        return result
    transaction_ui.save_transaction_import = gated_save
"""
    app.write_text('from pathlib import Path\n' + gate + '''
from portfolio_app.interface.ui import render_app
from portfolio_app.market.prices import PriceService, UnavailableProvider
render_app(Path(__file__).parent / 'synthetic-portfolio', demo=True,
           price_service=PriceService(UnavailableProvider()))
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
            pytest.fail('Synthetic import preview did not start')
        with browser_session() as runner:
            browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'),
                args=['--no-sandbox', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'])
            page = browser.new_page(viewport={'width': 1440, 'height': 1000})
            url = f'http://127.0.0.1:{port}'
            page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
            page.delayed_navigation = delayed_navigation
            if delayed_navigation:
                # Hold an outgoing navigation request without changing its
                # contents or the ordering of any later WebSocket messages.
                page.add_init_script('''(() => {
                    const send = WebSocket.prototype.send;
                    window.heldNavigation = [];
                    WebSocket.prototype.send = function(data) {
                        if (window.holdNavigation) window.heldNavigation.push([this, data]);
                        else send.call(this, data);
                    };
                    window.releaseNavigation = () => {
                        window.holdNavigation = false;
                        for (const [socket, data] of window.heldNavigation) send.call(socket, data);
                        window.heldNavigation = [];
                    };
                })()''')
            open_app(page, url)
            page.get_by_role('button', name='Import', exact=True).wait_for()
            yield page, tmp_path / 'synthetic-portfolio' / 'holdings.csv'
            browser.close()
    finally:
        process.terminate()
        process.wait(timeout=10)


def open_snapshot_import(page):
    runs = page.streamlit_reruns
    runs.click(page, page.get_by_role('button', name='Import', exact=True))
    runs.click(page, page.get_by_role('radio', name='Holdings snapshot', exact=True))


def test_statement_import_without_holdings_opens_position_entry(import_page):
    page, _ = import_page
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Import', exact=True))
    page.streamlit_reruns.click(page, page.get_by_role('radio', name='Statement PDFs', exact=True))
    page.get_by_role('button', name='Add holding for statement', exact=True).click()
    playwright.expect(page.get_by_role('button', name='Back to positions', exact=True)).to_have_count(0)
    playwright.expect(page.get_by_role('dialog')).to_be_visible()
    playwright.expect(page.get_by_role('dialog').get_by_role('textbox', name='Quantity held (total)', exact=True)).to_be_visible()


@pytest.mark.parametrize('import_page', ['normal', 'delayed_navigation'], indirect=True)
def test_upload_review_chart_allocation_and_listing(import_page):
    page, path = import_page
    open_snapshot_import(page)
    page.locator('input[type=file]').set_input_files({
        'name': 'invented-holdings.csv', 'mimeType': 'text/csv',
        'buffer': ('Name;Stück/Nennwert Bank;Stück/Nennwert FinanzManager;ISIN;Kurs;Kursdatum;Währung\n'
                   'Invented stock;2,5;1,5;US67066G1040;12,00;2026-01-02;EUR\n').encode(),
    })
    save = page.get_by_role('button', name='Import reviewed positions', exact=True)
    playwright.expect(save).to_be_disabled()
    page.get_by_role('combobox', name='Quantity (required)', exact=True).click()
    page.get_by_role('combobox', name='Quantity (required)', exact=True).fill('Stück/Nennwert Bank')
    page.get_by_role('option', name='Stück/Nennwert Bank', exact=True).click()
    page.get_by_text('Quantities are shares/units and prices are amounts per unit (not nominal values or percent quotes)', exact=True).click()
    playwright.expect(save).to_be_enabled()
    gate = path.parent.parent / 'hold-overview'
    if page.delayed_navigation:
        gate.touch()
    page.get_by_role('tab', name='Overview', exact=True).click()
    playwright.expect(page.get_by_text('No positions yet.', exact=True)).to_be_visible()
    if page.delayed_navigation:
        page.evaluate('window.holdNavigation = true')
    page.get_by_role('tab', name='Positions', exact=True).click()
    if page.delayed_navigation:
        page.wait_for_function('window.heldNavigation.length > 0')
        gate.unlink()
        page.streamlit_reruns.wait()
        settle(page)
        # The return request captured the old widget values, but reaches the
        # server after the completed Overview render removed those controls.
        with page.streamlit_reruns.socket.expect_event('framesent'):
            page.evaluate('window.releaseNavigation()')
        page.streamlit_reruns.wait()
        settle(page)
    playwright.expect(save).to_be_enabled()
    playwright.expect(page.get_by_role('heading', name='Import', exact=True)).to_be_visible()
    playwright.expect(page.get_by_role('radio', name='Holdings snapshot', exact=True)).to_be_checked()
    playwright.expect(page.get_by_role('combobox', name='Quantity (required)', exact=True)).to_have_value('Stück/Nennwert Bank')
    save.click()
    page.locator('.js-plotly-plot').first.wait_for()
    assert page.locator('.js-plotly-plot').first.evaluate('el => el.data[0].type') == 'sunburst'
    stored = read_snapshot(path).holdings
    assert stored.shares.tolist() == [2.5]
    assert stored.manual_price.tolist() == [12.]
    assert page.locator('[data-testid="stException"]').count() == 0
    page.get_by_role('button', name='Set up allocation', exact=True).click()
    page.get_by_role('button', name='Enable reviewed allocation', exact=True).wait_for()
    page.get_by_role('button', name='Enable reviewed allocation', exact=True).click()
    page.get_by_role('combobox', name='Allocation category', exact=True).wait_for()
    assert path.with_name('allocation.yaml').exists()
    playwright.expect(page.get_by_role('button', name='Dismiss import tips')).to_have_count(0)
    page.get_by_role('tab', name='Positions', exact=True).click()
    page.get_by_role('button', name='More actions', exact=True).click()
    page.get_by_role('menuitem', name='Connect live prices', exact=True).click()
    page.get_by_role('button', name='Search listings', exact=True).click()
    listing = page.get_by_role('radiogroup', name='Price listing', exact=True)
    listing.get_by_text('NVDA', exact=False).click()
    page.get_by_text('Switch to live prices and clear dated manual prices for this instrument', exact=True).click()
    page.get_by_text('I confirm this is the same instrument/share class and intended exchange listing', exact=True).click()
    page.get_by_role('button', name='Save listing', exact=True).click()
    playwright.expect(page.get_by_text('Listing saved. Live pricing enabled.', exact=True)).to_be_visible()
    linked = read_snapshot(path).holdings
    assert linked.ticker.tolist() == ['NVDA']
    assert linked.manual_price.isna().all()
    assert linked.position_key.tolist() == stored.position_key.tolist()
    # Saving the listing remounts navigation; old and new tabs can coexist until
    # Streamlit finishes the rerun. Wait for the unique live tab, not an arbitrary
    # first match that could belong to the stale tree.
    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
    exposure = page.get_by_role('tab', name='Exposure', exact=True)
    playwright.expect(exposure).to_have_count(1)
    exposure.click()
    playwright.expect(exposure).to_have_attribute('aria-selected', 'true')
    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
    playwright.expect(page.locator('[data-testid="stException"]')).to_have_count(0)


def test_post_import_shortcut_opens_listing_setup_and_clears_tips(import_page):
    page, _ = import_page
    open_snapshot_import(page)
    page.locator('input[type=file]').set_input_files({
        'name': 'invented.csv', 'mimeType': 'text/csv', 'buffer': b'Name;Quantity\nInvented fund;2\n',
    })
    page.get_by_text('Quantities are shares/units and prices are amounts per unit (not nominal values or percent quotes)', exact=True).click()
    page.get_by_role('button', name='Import reviewed positions', exact=True).click()
    page.get_by_role('button', name='Connect live prices', exact=True).click()
    playwright.expect(page.get_by_role('tab', name='Positions', exact=True)).to_have_attribute('aria-selected', 'true')
    playwright.expect(page.get_by_role('heading', name='Connect live prices', exact=True)).to_be_visible()
    playwright.expect(page.get_by_role('button', name='Search listings', exact=True)).to_be_visible()
    page.get_by_role('tab', name='Overview', exact=True).click()
    playwright.expect(page.get_by_role('table', name='Positions', exact=True)).to_contain_text('Invented fund')
    playwright.expect(page.get_by_role('button', name='Dismiss import tips', exact=True)).to_have_count(0)


def test_cancel_upload_writes_nothing(import_page):
    page, path = import_page
    open_snapshot_import(page)
    page.locator('input[type=file]').set_input_files({
        'name': 'invented.csv', 'mimeType': 'text/csv', 'buffer': b'Name;Quantity\nInvented asset;2,5\n',
    })
    page.get_by_role('button', name='Import reviewed positions', exact=True).wait_for()
    page.get_by_role('button', name='Cancel import', exact=True).click()
    page.get_by_role('button', name='Import', exact=True).wait_for()
    assert not path.exists()
    assert page.locator('[data-testid="stException"]').count() == 0


def test_remove_upload_discards_draft_and_new_upload_uses_new_rows(import_page):
    page, path = import_page
    runs = page.streamlit_reruns
    open_snapshot_import(page)
    uploader = page.locator('input[type=file]')
    uploader.set_input_files({'name': 'first.csv', 'mimeType': 'text/csv',
                             'buffer': b'Name;Quantity\nInvented first;2\n'})
    save = page.get_by_role('button', name='Import reviewed positions', exact=True)
    playwright.expect(save).to_be_visible()
    runs.click(page, page.get_by_role('button', name='Remove first.csv', exact=True))
    playwright.expect(save).to_have_count(0)
    assert not path.exists()
    uploader.set_input_files({'name': 'replacement.csv', 'mimeType': 'text/csv',
                             'buffer': b'Name;Quantity\nInvented replacement;3\n'})
    playwright.expect(save).to_be_visible()
    runs.click(page, page.get_by_text(
        'Quantities are shares/units and prices are amounts per unit (not nominal values or percent quotes)', exact=True))
    runs.click(page, save)
    stored = read_snapshot(path).holdings
    assert stored.name.tolist() == ['Invented replacement']
    assert stored.shares.tolist() == [3.]
