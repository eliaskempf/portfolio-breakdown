"""Real browser acceptance using only an invented local portfolio."""
from contextlib import contextmanager
import csv
import os
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest
from portfolio_app.taxes.tax_evidence import load_inputs
from portfolio_app.taxes.vorabpauschale import RULES
from browser_runtime import browser_session, start_server
from tax_sample import create_tax_sample
from browser_support import choose_appearance, open_app, select_tab, StreamlitReruns, settle, settle_layout

playwright = pytest.importorskip('playwright.sync_api')


@contextmanager
def tax_server(tmp_path, *, simulate_lookup=False, mixed_sources=False):
    data = tmp_path/'synthetic-tax-data'
    create_tax_sample(data)
    app = tmp_path/'app.py'
    setup = f"""from pathlib import Path
from portfolio_app.interface.ui import render_app
directory = Path({str(data)!r})
"""
    if mixed_sources:
        from portfolio_app.taxes.tax_evidence import save_inputs
        raw, revision = load_inputs(data)
        raw['funds']['2025:SYNTHETIC001'] = {'distribution_mode': 'Accumulating / no distributions'}
        raw['funds']['2025:SYNTHETIC002'] = {'distribution_mode': 'Distributing'}
        save_inputs(data, raw, revision)
        setup += """
import streamlit as st
from portfolio_app.ledger.account_journal import load_journal
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.interface.views.taxes import tax_ui

def downloaded(directory, year, instrument, ticker):
    history = dict(start_price='101', start_date='2025-01-03', original_currency='USD',
        price_source=dict(origin='Invented provider', provider='invented', basis='Split-normalized',
                          retrieved='2026-01-05T06:00:00Z'),
        fixing_source=dict(origin='ECB', provider='ecb-xml', retrieved='2026-01-05T05:00:00Z',
                           basis='Foreign units per EUR', coverage={'currency': 'USD'}),
        fixings={'2025-01-03': {'effective': '2025-01-02', 'units_per_eur': '1.2'}})
    if ticker == 'SYN-A':
        return dict(history, end_price=None, distribution_dates=[])
    history['fixings'].update({'2025-06-02': {'effective': '2025-05-30', 'units_per_eur': '1.15'},
                               '2025-12-30': {'effective': '2025-12-30', 'units_per_eur': '1.25'}})
    if (directory/'revised').exists():
        history['fixing_source']['retrieved'] = '2026-01-05T07:00:00Z'
        history['fixings']['2025-01-03']['units_per_eur'] = '1.212'
        history['start_price'] = '100'
    return dict(history, end_price='115', end_date='2025-12-30', distributions='0.5',
                distribution_dates=['2025-06-02'], distribution_count=1)

st.set_page_config(layout='wide')
st.session_state.setdefault('tax_year', 2025)
tax_ui.read_market = downloaded
tax_ui.request_market = lambda *a, **kw: False
tax_ui._references = lambda *a, **kw: ({}, set())
tax_ui.observation_market = lambda *a: dict(end_price='110', end_date='2025-12-29',
                                            source='Recorded EUR price observations')
tax_ui.render_taxes(directory, read_snapshot(directory/'holdings.csv').holdings, load_journal(directory)[0])
"""
    elif simulate_lookup:
        from test_etf_discovery import invented_isin
        from portfolio_app.taxes.tax_evidence import save_inputs
        isin = invented_isin(121)
        holdings = data/'holdings.csv'
        holdings.write_text(holdings.read_text().replace('SYNTHETIC001', isin))
        raw, revision = load_inputs(data)
        for year in (2025, 2026):
            row = raw['funds'].pop(f'{year}:SYNTHETIC001')
            if year == 2025:
                del row['distribution_mode'], row['exemption']
            raw['funds'][f'{year}:{isin}'] = row
        save_inputs(data, raw, revision)
        setup += f"""
from unittest.mock import patch
from functools import partial
from time import sleep
from portfolio_app.interface.views.taxes import tax_ui
from portfolio_app.taxes import firds
def fetch(day):
    with (directory/'requests').open('a') as log:
        print(day, file=log)
    sleep(1.5)
    return {{{isin!r}: 'Accumulating'}}
render = partial(tax_ui.render_taxes)
def online(*args, **kwargs):
    return render(*args, **dict(kwargs, demo=False))
with (patch.object(tax_ui, 'request_market', return_value=False),
      patch.object(tax_ui, 'render_taxes', online),
      patch.object(firds, 'request_snapshot', partial(firds.request_snapshot, fetch=fetch))):
    render_app(directory, demo=True, ignore_selection=True)
"""
    else:
        # Exercise the fixture's forecast and completed year even after the
        # calendar rolls over. This process uses only synthetic inputs.
        setup += """
from datetime import date
from portfolio_app.interface.views.taxes import tax_ui

class FixtureDate(date):
    @classmethod
    def today(cls):
        return date(2026, 12, 31)

tax_ui.date = FixtureDate
render_app(directory, demo=True, ignore_selection=True)
"""
    app.write_text(setup)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    process = start_server([sys.executable, '-m', 'streamlit', 'run', str(app),
        '--server.address=127.0.0.1', f'--server.port={port}', '--server.headless=true',
        '--server.fileWatcherType=none', '--browser.gatherUsageStats=false'], cwd=tmp_path,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            assert process.poll() is None
            try:
                with urlopen(f'http://127.0.0.1:{port}/_stcore/health', timeout=1):
                    break
            except OSError:
                time.sleep(.1)
        yield f'http://127.0.0.1:{port}', data
    finally:
        process.terminate()
        process.wait(timeout=10)


def choose_input(page, dialog, field, choice):
    group = dialog.get_by_role('radiogroup', name=field, exact=True)
    group.get_by_text(choice, exact=True).click()
    settle(page)


@pytest.mark.parametrize('language,width', [('en', 1366), ('de', 390)])
def test_tax_field_sources_follow_the_selected_values_and_csv(tmp_path, language, width):
    from datetime import date
    from portfolio_app.interface.shared.language import display_date
    from portfolio_app.localization import catalog, save_choice

    region = 'de-DE' if language == 'de' else 'current'
    save_choice('language', language)
    save_choice('region', region)
    tr = catalog(language).gettext
    def day(value):
        return display_date(date.fromisoformat(value), region)
    def conversion(event, fixing):
        return day(event) + ' · ' + tr('ECB reference date {day}').format(day=day(fixing))
    with tax_server(tmp_path, mixed_sources=True) as (url, data), browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': width, 'height': 950})
        open_app(page, url)
        table = page.get_by_role('table', name=tr('Fund tax estimates'))
        dialog = page.get_by_role('dialog', name=tr('Fund tax inputs'))
        def review(fund):
            name = tr('Review inputs for {holding}').format(holding=f'Invented {fund} · Invented broker A')
            table.get_by_role('button', name=name).click()
            playwright.expect(dialog).to_contain_text('Invented ' + fund)
            settle(page)
        def verify_help(label, evidence):
            widget = dialog.get_by_test_id('stTextInput').filter(has=page.get_by_role('textbox', name=label))
            playwright.expect(widget).to_be_visible()
            widget.get_by_test_id('stTooltipIcon').hover()
            playwright.expect(page.get_by_role('tooltip')).to_contain_text(evidence)
            page.mouse.move(0, 0)
        def download():
            with page.expect_download() as downloading:
                page.get_by_text(tr('Download fund estimates'), exact=True).click()
            with downloading.value.path().open(newline='', encoding='utf-8') as exported:
                return {row['Fund']: row for row in csv.DictReader(exported)}
        review('Alpha')
        verify_help(tr('Year-start price'), conversion('2025-01-03', '2025-01-02'))
        verify_help(tr('Year-start price'), tr('Source: ECB statistics.'))
        verify_help(tr('Year-start price'), tr('Divided by {rate} {currency} per EUR').format(rate='1.2', currency='USD'))
        verify_help(tr('Year-end price'), tr('Recorded EUR close') + ' · ' + day('2025-12-29'))
        dialog.get_by_role('button', name=tr('Cancel')).click()
        playwright.expect(dialog).to_have_count(0)
        settle(page)
        review('Beta')
        payouts = tr('Gross payouts per share (€)')
        verify_help(payouts, conversion('2025-06-02', '2025-05-30'))
        field = dialog.get_by_role('textbox', name=payouts)
        field.fill('1.50')
        field.press('Enter')
        playwright.expect(dialog.get_by_role('button', name=tr('Reset payouts'))).to_be_visible()
        verify_help(payouts, tr('Manually set'))
        page.streamlit_reruns.click(page, dialog.get_by_role('button', name=tr('Save tax inputs')))
        playwright.expect(dialog).to_have_count(0)
        settle_layout(page)
        playwright.expect(page.get_by_text(tr('Calculation and sources'), exact=True)).to_be_visible()
        credit = tr('Source: {source}').format(source='Deutsche Bundesbank')
        playwright.expect(page.get_by_text(credit, exact=True)).to_be_visible()
        playwright.expect(page.get_by_role('link', name='Basiszins', exact=True)).to_have_attribute(
            'href', RULES[2025].source)
        original = download()
        assert list(original['Invented Alpha ETF']) == ['Fund', 'Account', 'Vorabpauschale', 'Tax before allowance', 'Status']
        page.streamlit_reruns.click(page, page.get_by_text(tr('Include sources in CSV'), exact=True))
        records = download()
        for name, row in original.items():
            assert {key: records[name][key] for key in row} == row
        alpha = records['Invented Alpha ETF']
        assert alpha['Basiszins source'] == 'Source: Deutsche Bundesbank · ' + RULES[2025].source
        assert '2025-01-03 · ECB reference date 2025-01-02' in alpha['Year-start price source']
        assert 'Source: ECB statistics.' in alpha['Year-start price source']
        assert 'Divided by 1.2 USD per EUR' in alpha['Year-start price source']
        assert alpha['Year-end price source'] == 'Recorded EUR close · 2025-12-29'
        assert records['Invented Beta ETF']['Payout source'] == 'Manually set'
        assert load_inputs(data)[0]['funds']['2025:SYNTHETIC002']['distributions'] == '1.50'
        (data / 'revised').touch()
        open_app(page, url)
        playwright.expect(table).to_be_visible()
        review('Alpha')
        playwright.expect(dialog).to_contain_text(tr('Conflicting ECB rates. Refresh market data or enter inputs.'))
        verify_help(tr('Year-end price'), tr('Recorded EUR close') + ' · ' + day('2025-12-29'))
        dialog.get_by_role('button', name=tr('Cancel')).click()
        playwright.expect(dialog).to_have_count(0)
        settle(page)
        if not page.get_by_role('checkbox', name=tr('Include sources in CSV')).is_checked():
            page.streamlit_reruns.click(page, page.get_by_text(tr('Include sources in CSV'), exact=True))
        revised = download()
        assert revised['Invented Alpha ETF']['Year-start price source'] == 'Unavailable'
        assert revised['Invented Alpha ETF']['Vorabpauschale'] == ''
        assert revised['Invented Beta ETF']['Vorabpauschale']
        assert revised['Invented Beta ETF']['Payout source'] == 'Manually set'
        assert not page.get_by_test_id('stException').count()
        browser.close()


def test_tax_year_broker_selection_review_and_navigation(tmp_path):
    with tax_server(tmp_path) as (url, data):
        before = (data/'account-journal.json').read_bytes()
        with browser_session() as runner:
            browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 1440, 'height': 1050})
            page.streamlit_reruns = StreamlitReruns(page, settle=settle)
            page.goto(url)
            page.get_by_role('tab', name='Taxes', exact=True).click(); settle(page)
            page.get_by_role('heading', name='Vorabpauschale', exact=True).wait_for()
            # Direct Streamlit launch deliberately omits theme flags. The app
            # must enforce its own accent before any result controls appear.
            assert page.get_by_role('tab', name='Taxes', exact=True).evaluate('(el) => getComputedStyle(el).color') == 'rgb(84, 112, 198)'
            playwright.expect(page.get_by_role('spinbutton', name='Available allowance · 2027 (€)', exact=True)).to_be_visible()
            page.get_by_role('radio', name='2025', exact=True).press('Space')
            settle(page)
            playwright.expect(page.get_by_text('€442.75', exact=True)).to_be_visible()
            table = page.get_by_role('table', name='Fund tax estimates')
            alpha_a = table.get_by_role('button', name='Review inputs for Invented Alpha · Invented broker A', exact=True)
            alpha_b = table.get_by_role('button', name='Review inputs for Invented Alpha · Invented broker B', exact=True)
            playwright.expect(table.get_by_role('columnheader', name='Actions')).to_be_visible()
            playwright.expect(alpha_b).to_have_text('Review inputs')
            assert alpha_b.evaluate("b => b.closest('td') === b.closest('tr').lastElementChild")
            table.get_by_role('button', name='Account').click()
            alpha_b.focus()
            alpha_b.press('Enter')
            dialog = page.get_by_role('dialog', name='Fund tax inputs')
            playwright.expect(dialog.get_by_text('Invented broker B · 2025', exact=False)).to_be_visible()
            playwright.expect(dialog.get_by_test_id('stMetric')).to_have_count(3)
            playwright.expect(dialog.get_by_test_id('stExpander')).to_have_count(0)
            playwright.expect(dialog.get_by_test_id('stDataFrame')).to_have_count(0)
            dialog.get_by_role('button', name='Cancel').click()
            playwright.expect(dialog).to_have_count(0)
            playwright.expect(alpha_b).to_be_focused()
            # Removing a broker updates the total and resets an entered allowance.
            allowance = page.get_by_role('spinbutton', name='Available allowance · 2026 (€)', exact=True)
            allowance.fill('100'); allowance.press('Enter'); settle(page)
            playwright.expect(page.get_by_text('€55.36', exact=True)).to_be_visible()
            account = page.get_by_role('button', name='Invented broker B', exact=True)
            account.focus()
            account.press('Space')
            settle(page)
            playwright.expect(page.get_by_text('€354.20', exact=True)).to_be_visible()
            playwright.expect(allowance).to_have_value('0.00')
            playwright.expect(alpha_b).to_have_count(0)
            playwright.expect(page.get_by_text('Calculation and sources', exact=True)).to_be_visible()
            with page.expect_download() as downloading:
                page.get_by_text('Download fund estimates', exact=True).click()
            with downloading.value.path().open(newline='', encoding='utf-8') as exported:
                records = list(csv.DictReader(exported))
            assert [r['Fund'] for r in records] == ['Invented Alpha ETF', 'Invented Beta ETF']
            assert {r['Account'] for r in records} == {'Invented broker A'}
            assert {float(r['Vorabpauschale']) for r in records} == {177.10}
            previous_table = table.element_handle()
            alpha_a.click(); settle(page)
            settle_layout(page)
            price_override = page.get_by_role('textbox', name='Year-start price', exact=True)
            original = price_override.input_value()
            price_override.fill('987')
            page.get_by_role('button', name='Save tax inputs', exact=True).focus()
            page.keyboard.press('Tab')
            cancel = page.get_by_role('dialog').get_by_role('button', name='Cancel', exact=True)
            playwright.expect(cancel).to_be_focused()
            cancel.press('Enter')
            playwright.expect(dialog).to_have_count(0)
            # Cancel replaces the fund table to clear the draft. Wait
            # for the new trigger before reopening the same fund.
            page.wait_for_function('table => !table.isConnected', arg=previous_table)
            playwright.expect(alpha_a).to_be_focused()
            alpha_a.click(); settle(page)
            settle_layout(page)
            playwright.expect(price_override).to_have_value(original)
            price_override.fill('101')
            price_override.press('Enter')
            playwright.expect(dialog.get_by_text('€178.87', exact=True)).to_be_visible()
            assert load_inputs(data)[0]['funds']['2025:SYNTHETIC001']['start_price'] == '100'
            settle(page)
            page.streamlit_reruns.click(page, dialog.get_by_role('button', name='Save tax inputs', exact=True))
            playwright.expect(dialog).to_have_count(0)
            saved = load_inputs(data)[0]['funds']['2025:SYNTHETIC001']
            assert saved['start_price'] == '101' and saved['source'] == 'Invented tax fixture'
            playwright.expect(page.get_by_text('€355.97', exact=True)).to_be_visible()
            playwright.expect(alpha_a).to_be_focused()
            page.get_by_role('radio', name='2025', exact=True).press('ArrowUp')
            settle(page)
            playwright.expect(page.get_by_role('radio', name='2026', exact=True)).to_be_checked()
            playwright.expect(page.get_by_text('€82.71', exact=True)).to_be_visible()
            playwright.expect(page.get_by_text('2 of 3 fund holdings selected', exact=False)).to_be_visible()
            select_tab(page, 'Overview')
            playwright.expect(page.get_by_test_id('stPlotlyChart').first).to_be_visible()
            select_tab(page, 'Taxes')
            playwright.expect(page.get_by_text('€82.71', exact=True)).to_be_visible()
            playwright.expect(page.get_by_text('2 of 3 fund holdings selected', exact=False)).to_be_visible()
            assert not page.get_by_test_id('stException').count()
            assert page.get_by_test_id('stMetric').first.bounding_box()['y'] < 500
            for theme in ('Dark', 'Light'):
                choose_appearance(page, theme); settle(page)
                assert page.get_by_role('tab', name='Taxes', exact=True).evaluate('(el) => getComputedStyle(el).color') == 'rgb(84, 112, 198)'
            page.reload(); settle(page)
            page.get_by_role('tab', name='Taxes', exact=True).click(); settle(page)
            assert page.get_by_role('tab', name='Taxes', exact=True).evaluate('(el) => getComputedStyle(el).color') == 'rgb(84, 112, 198)'
            page.set_viewport_size({'width': 390, 'height': 850})
            playwright.expect(table.get_by_role('columnheader', name='Actions')).to_have_count(0)
            playwright.expect(alpha_b).to_have_text('Invented Alpha')
            assert alpha_b.evaluate('''b => {
                const view = b.closest('table').parentElement.getBoundingClientRect();
                const button = b.getBoundingClientRect();
                return b.closest('td').cellIndex === 0 && button.left >= view.left && button.right <= view.right;
            }''')
            alpha_b.click()
            playwright.expect(dialog).to_be_visible()
            page.keyboard.press('Escape')
            playwright.expect(dialog).to_have_count(0)
            playwright.expect(alpha_b).to_be_focused()
            for name in ('Invented broker A', 'Invented broker B'):
                control = page.get_by_role('button', name=name, exact=True)
                control.press('Space')
                settle(page)
            playwright.expect(table).to_have_count(0)
            playwright.expect(page.get_by_text('Select an account and a fund to see estimates.')).to_be_visible()
            control.press('Space')
            settle(page)
            playwright.expect(alpha_b).to_be_visible()
            playwright.expect(alpha_a).to_have_count(0)
            assert (data/'account-journal.json').read_bytes() == before
            browser.close()


def test_tax_component_grid_download_preserves_english_csv_across_display_modes(tmp_path, monkeypatch):
    from portfolio_app.localization import catalog, save_choice

    monkeypatch.setenv('PORTFOLIO_STATE_DIR', str(tmp_path/'preferences'))
    expected = None
    with tax_server(tmp_path) as (url, _), browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        for language in ('en', 'de'):
            translate = catalog(language, drafts=True).gettext
            for region in ('current', 'de-DE'):
                save_choice('language', language)
                save_choice('region', region)
                page = browser.new_page()
                page.add_init_script('delete window.showSaveFilePicker')
                open_app(page, url)
                select_tab(page, translate('Taxes'))
                page.get_by_role('radio', name='2025', exact=True).press('Space')
                settle(page)
                playwright.expect(page.get_by_text(translate('Calculation and sources'), exact=True)).to_be_visible()
                grid = page.get_by_test_id('stDataFrame')
                playwright.expect(grid.locator('xpath=ancestor::details')).to_have_count(0)
                grid.scroll_into_view_if_needed()
                toolbar = grid.get_by_test_id('stElementToolbar')
                download = grid.get_by_role('button', name=translate('Download as CSV'), exact=True)
                page.mouse.move(0, 0)
                toolbar.get_by_role('button', name=translate('Show/hide columns'), exact=True).focus()
                page.keyboard.press('Tab')
                playwright.expect(download).to_be_focused()
                playwright.expect(toolbar).to_have_css('opacity', '1')
                with page.expect_download() as keyboard_download:
                    page.keyboard.press('Enter')
                keyboard_bytes = keyboard_download.value.path().read_bytes()

                download.blur()
                grid.hover()
                playwright.expect(toolbar).to_have_css('opacity', '1')
                download.hover()
                playwright.expect(page.get_by_role('tooltip')).to_have_text(translate('Download as CSV'))
                with page.expect_download() as downloading:
                    download.click()
                downloaded = downloading.value.path().read_bytes()
                if expected is None:
                    # The UTF-8 BOM, headers, and formatted monetary strings are the
                    # existing native grid export, checked on the pre-fix English build.
                    assert downloaded.startswith('\ufeffComponent,Amount\nCapital gains tax,€77.48\n'.encode('utf-8'))
                    expected = downloaded
                assert downloaded == keyboard_bytes == expected, (language, region)
                assert list(csv.DictReader(downloaded.decode('utf-8-sig').splitlines()))[-1] == {
                    'Component': 'Basiszins · Source: Deutsche Bundesbank', 'Amount': '2.53%'}
                if region == 'current':
                    grid.hover()
                    fullscreen = grid.get_by_role('button', name=translate('Fullscreen'), exact=True)
                    fullscreen.click()
                    grid.get_by_role('button', name=translate('Close fullscreen'), exact=True).click()
                    playwright.expect(fullscreen).to_be_visible()
                checkbox = page.get_by_role('checkbox', name=translate('Include sources in CSV'), exact=True)
                checkbox.focus()
                page.keyboard.press('Space')
                settle(page)
                playwright.expect(checkbox).to_be_checked()
                download.focus()
                with page.expect_download() as downloading:
                    page.keyboard.press('Enter')
                with downloading.value.path().open(newline='', encoding='utf-8-sig') as file:
                    records = list(csv.DictReader(file))
                assert [r['Amount'] for r in records] == [r['Amount'] for r in csv.DictReader(
                    expected.decode('utf-8-sig').splitlines())]
                assert [r['Source'] for r in records if r['Source']] == ['Source: Deutsche Bundesbank · ' + RULES[2025].source]
                assert records[-1]['Component'] == 'Basiszins'
                page.close()
        browser.close()


@pytest.mark.parametrize('language,width', [('en', 1366), ('de', 390)])
def test_resolve_unknown_payouts_and_exemption_in_one_review(tmp_path, language, width):
    from portfolio_app.localization import catalog, save_choice
    from portfolio_app.taxes.tax_evidence import save_inputs

    save_choice('language', language)
    tr = catalog(language).gettext
    with tax_server(tmp_path) as (url, data), browser_session() as runner:
        raw, revision = load_inputs(data)
        for value in raw['funds'].values():
            value.pop('exemption')
            value.pop('distribution_mode')
        save_inputs(data, raw, revision)
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': width, 'height': 850})
        open_app(page, url)
        select_tab(page, tr('Taxes'))
        table = page.get_by_role('table', name=tr('Fund tax estimates'))
        row = table.get_by_role('button', name=tr('Review inputs for {holding}').format(holding='Invented Alpha · Invented broker A'))
        playwright.expect(table).to_contain_text(tr('Check whether the fund accumulates or distributes'))
        playwright.expect(table.get_by_text(tr('Teilfreistellung · 0% assumed'), exact=True).first).to_be_visible()
        row.click()
        dialog = page.get_by_role('dialog')
        playwright.expect(dialog.get_by_role('combobox')).to_have_count(0)
        for label in ('Price basis', 'Distribution policy', 'Teilfreistellung'):
            playwright.expect(dialog.get_by_role('radiogroup', name=tr(label), exact=True)).to_be_visible()
        playwright.expect(dialog.get_by_test_id('stExpander')).to_have_count(0)
        choose_input(page, dialog, tr('Teilfreistellung'), tr('Equity fund · 30%'))
        # Reset restores the unconfirmed default without recording an explicit zero.
        dialog.get_by_role('button', name=tr('Reset rate'), exact=True).click()
        settle(page)
        playwright.expect(dialog.get_by_role('radio', name=tr('Equity fund · 30%'))).not_to_be_checked()
        playwright.expect(dialog).to_contain_text(tr('None · 0% assumed'))
        choose_input(page, dialog, tr('Teilfreistellung'), tr('Equity fund · 30%'))
        choose_input(page, dialog, tr('Distribution policy'), tr('Manual total'))
        payouts = dialog.get_by_role('textbox', name=tr('Gross payouts so far per share (€)'), exact=True)
        playwright.expect(payouts).to_be_visible()
        playwright.expect(dialog.get_by_role('button', name=tr('Save tax inputs'))).to_be_disabled()
        playwright.expect(dialog).to_contain_text(tr('Enter gross payouts per share'))
        assert load_inputs(data)[0] == raw
        choose_input(page, dialog, tr('Distribution policy'), tr('Accumulating'))
        playwright.expect(payouts).to_have_count(0)
        playwright.expect(dialog.get_by_role('radio', name=tr('Equity fund · 30%'))).to_be_checked()
        playwright.expect(dialog.get_by_test_id('stMetric')).to_have_count(3)
        dialog.get_by_role('button', name=tr('Save tax inputs')).click()
        playwright.expect(dialog).to_have_count(0)
        saved = load_inputs(data)[0]['funds']['2026:SYNTHETIC001']
        assert saved['distribution_mode'] == 'Accumulating / no distributions'
        assert saved['exemption'] == '0.30'
        playwright.expect(table).to_contain_text(tr('Teilfreistellung {rate:.0%}').format(rate=.30))
        playwright.expect(row).to_be_focused()
        assert not page.get_by_test_id('stException').count()
        browser.close()


def test_automatic_history_refresh_reuses_one_snapshot_without_changing_saved_inputs(tmp_path):
    with tax_server(tmp_path, simulate_lookup=True) as (url, data), browser_session() as runner:
        before = (data/'tax-inputs.json').read_bytes()
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 1440, 'height': 1050})
        page.goto(url)
        page.get_by_role('tab', name='Taxes', exact=True).click()
        page.get_by_role('radio', name='2025', exact=True).press('Space')
        table = page.get_by_role('table', name='Fund tax estimates')
        playwright.expect(table.get_by_text('Accumulating', exact=True)).to_have_count(2, timeout=15000)
        playwright.expect(page.get_by_text('€442.75', exact=True)).to_be_visible()
        playwright.expect(table.get_by_text('Teilfreistellung · 0% assumed', exact=True)).to_have_count(2)
        playwright.expect(page.get_by_text('0% Teilfreistellung applied · check marked funds')).to_be_visible()
        assert (data/'requests').read_text().splitlines() == ['2025-12-27']
        assert (data/'tax-inputs.json').read_bytes() == before
        table.get_by_role('button', name='Review inputs for Invented Alpha · Invented broker A').click()
        dialog = page.get_by_role('dialog')
        playwright.expect(dialog).to_contain_text('Automatically detected')
        playwright.expect(dialog.get_by_role('radio', name='Accumulating', exact=True)).to_be_checked()
        choose_input(page, dialog, 'Distribution policy', 'Distributing')
        dialog.get_by_role('button', name='Reset policy').click()
        playwright.expect(dialog).to_contain_text('Automatically detected')
        choose_input(page, dialog, 'Distribution policy', 'Distributing')
        playwright.expect(dialog.get_by_role('textbox', name='Gross payouts per share (€)')).to_be_visible()
        choose_input(page, dialog, 'Teilfreistellung', 'Equity fund · 30%')
        dialog.get_by_role('button', name='Save tax inputs').click()
        playwright.expect(table.get_by_text('Distributing fund · annual distributions missing', exact=True)).to_have_count(2)
        assert (data/'requests').read_text().splitlines() == ['2025-12-27']
        assert not page.get_by_test_id('stException').count()
        browser.close()

def _duplicate_brokers():
    from dataclasses import replace
    from pathlib import Path
    import streamlit as st
    from portfolio_app.interface.views.taxes.tax_ui import render_taxes
    from portfolio_app.ledger.account_journal import Account, load_journal
    from portfolio_app.portfolio.positions import read_snapshot

    directory = Path(__file__).parent / 'sample'
    original = load_journal(directory)[0]
    accounts = (Account('left', 'Desk'), Account('right', 'Desk'))
    if st.checkbox('Rename brokers'):
        accounts = (Account('left', 'South'), Account('right', 'North'))
    journal = replace(original, accounts=accounts, securities=tuple(
        replace(book, account_id=key) for book, key in zip(original.securities, ('left', 'left', 'right'), strict=True)))
    st.session_state.setdefault('tax_year', 2025)
    st.session_state.main_tabs = 'Taxes'
    render_taxes(directory, read_snapshot(directory / 'holdings.csv').holdings, journal, demo=True)


def test_same_named_broker_scope_in_tax_review_and_export(tmp_path):
    from synthetic_view import synthetic_view

    create_tax_sample(tmp_path/'sample')
    with synthetic_view(tmp_path, _duplicate_brokers) as url, browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 390, 'height': 850})
        open_app(page, url)
        table = page.get_by_role('table', name='Fund tax estimates')
        second = table.get_by_role('button', name='Review inputs for Invented Alpha · Desk · 2', exact=True)
        playwright.expect(second).to_be_visible()
        page.get_by_role('button', name='Desk · 2', exact=True).press('Space')
        settle(page)
        playwright.expect(second).to_have_count(0)
        playwright.expect(page.get_by_text('€354.20', exact=True)).to_be_visible()
        with page.expect_download() as download:
            page.get_by_role('button', name='Download fund estimates', exact=True).press('Enter')
        with download.value.path().open(encoding='utf-8-sig', newline='') as stream:
            rows = list(csv.DictReader(stream))
        assert [row['Account'] for row in rows] == ['Desk · 1', 'Desk · 1']
        page.get_by_role('checkbox', name='Rename brokers').press('Space')
        settle(page)
        playwright.expect(page.get_by_text('€354.20', exact=True)).to_be_visible()
        playwright.expect(table.get_by_role('button', name='Review inputs for Invented Alpha · South', exact=True)).to_be_visible()
        assert not page.get_by_test_id('stException').count()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
        browser.close()
