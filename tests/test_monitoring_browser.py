"""Actual Streamlit navigation and alerts, using only invented local workspaces."""
from browser_runtime import browser_session, start_server
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest

from test_monitoring_service import account_workspace
from portfolio_app.monitoring.monitoring_service import MonitoringService
from portfolio_app.monitoring.monitoring_store import load_monitoring
from browser_support import open_app, select_tab, settle, settle_layout

playwright = pytest.importorskip('playwright.sync_api')


def expect_monitoring_write(root, predicate, description):
    deadline = time.monotonic() + 20
    while not predicate(load_monitoring(root)[0]):
        assert time.monotonic() < deadline, f'Timed out waiting for {description}'
        time.sleep(.05)


def acknowledge_alert(dialog, root):
    pending = load_monitoring(root)[0]['events'][-1]
    assert not pending['acknowledged']
    dialog.get_by_role('button', name='Acknowledge alert', exact=True).click()
    # A background rerun can temporarily remove the modal before the click is
    # processed. Wait for this episode's durable write as well as its dismissal.
    expect_monitoring_write(root, lambda doc: any(
        event['id'] == pending['id'] and event['acknowledged'] for event in doc['events']),
        'the alert acknowledgement')
    playwright.expect(dialog).to_have_count(0)


@pytest.fixture
def monitoring_page(tmp_path):
    root=tmp_path/'synthetic'
    root.mkdir()
    account_workspace(root)
    # Keep these manual synthetic observations current independently of when CI runs.
    from datetime import date
    path=root/'holdings.csv'
    path.write_text(path.read_text().replace('2026-10-12',date.today().isoformat()))
    from portfolio_app.ledger.account_journal import load_journal, save_journal
    from dataclasses import replace
    journal, revision=load_journal(root)
    save_journal(root,replace(journal,accounts=journal.accounts[:1],events=journal.events[:1]),revision)
    app=tmp_path/'app.py'
    app.write_text('''
from pathlib import Path
from portfolio_app.interface.ui import render_app
from portfolio_app.market.prices import PriceService, StaticProvider
root=Path(__file__).parent/'synthetic'
render_app(root,demo=True,ignore_selection=True,price_service=PriceService(StaticProvider(root/'demo_prices.json')))
''')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    with (tmp_path/'server.log').open('w') as log:
        process=start_server([sys.executable,'-m','streamlit','run',str(app),f'--server.port={port}',
            '--server.address=127.0.0.1','--server.headless=true','--server.fileWatcherType=none',
            '--browser.gatherUsageStats=false'],stdout=log,stderr=log)
        try:
            url=f'http://127.0.0.1:{port}'
            for _ in range(100):
                assert process.poll() is None
                try:
                    with urlopen(url+'/_stcore/health',timeout=1):break
                except OSError:time.sleep(.1)
            with browser_session() as runner:
                browser=runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'),args=['--no-sandbox'])
                page=browser.new_page(viewport={'width':1440,'height':1100})
                page.set_default_timeout(20000)
                yield page,url,root
                browser.close()
        finally:
            process.terminate()
            process.wait(timeout=10)


def test_trigger_dialog_acknowledgment_and_account_rule_navigation(monitoring_page):
    page,url,root=monitoring_page
    page.goto(url)
    dialog=page.get_by_role('dialog',name='Monitoring alert')
    # A first evaluation can finish after the initial render. Allow one monitoring heartbeat.
    playwright.expect(dialog).to_be_visible(timeout=75000)
    playwright.expect(dialog).to_contain_text('60.00%')
    acknowledge_alert(dialog, root)
    playwright.expect(page.get_by_role('button',name='Check all rules now',exact=True)).to_have_count(0)
    playwright.expect(page.get_by_role('button',name='View rule',exact=True)).to_have_count(0)
    page.get_by_role('tab',name='Monitoring',exact=True).click()
    page.get_by_role('radio',name='Tracked rules',exact=True).click()
    playwright.expect(page.get_by_role('tab',name='Monitoring',exact=True)).to_have_attribute('aria-selected','true')
    playwright.expect(page.get_by_role('combobox',name='Rule details',exact=True)).to_be_visible()
    # The previous rule controls can remain visible while Streamlit replaces
    # the tracked-rules view. Click Edit only after that render has settled.
    settle(page)
    page.get_by_role('button',name='Edit rule',exact=True).click()
    threshold = page.get_by_role('textbox', name='Maximum LTV (%)', exact=True)
    threshold.fill('75'); threshold.press('Enter'); settle(page)
    save = page.get_by_role('button', name='Save account rule', exact=True)
    save.focus(); page.keyboard.press('Tab')
    cancel = page.get_by_role('button', name='Cancel editing', exact=True)
    playwright.expect(cancel).to_be_focused()
    cancel.click(); settle(page)
    page.get_by_role('button', name='Edit rule', exact=True).click()
    playwright.expect(threshold).not_to_have_value('75')
    page.get_by_role('textbox',name='Maximum LTV (%)',exact=True).fill('70')
    page.get_by_role('button',name='Save account rule',exact=True).click()
    playwright.expect(page.get_by_role('button',name='Save account rule',exact=True)).to_have_count(0)
    expect_monitoring_write(root, lambda doc: doc['rules'][0]['threshold'] == 70,
                            'the updated LTV threshold')
    page.get_by_role('tab',name='Futures',exact=True).click()
    page.get_by_role('button',name='Create account alert',exact=True).click()
    playwright.expect(page.get_by_role('combobox',name='Account metric',exact=True)).to_be_visible()
    playwright.expect(page.get_by_text('Required to save: trigger percentage, warning percentage.',exact=True)).to_be_visible()
    page.get_by_role('combobox',name='Account metric',exact=True).click()
    page.get_by_role('option',name='Maintenance headroom',exact=True).click()
    playwright.expect(page.get_by_role('textbox',name='Account rule name',exact=True)).to_have_value(
        'Invented account maintenance headroom')
    trigger = page.get_by_role('textbox',name='Trigger at headroom (%)',exact=True)
    trigger.fill('0')
    trigger.press('Enter')
    playwright.expect(page.get_by_text('Required to save: warning percentage.',exact=True)).to_be_visible()
    # The validation message arrives before Streamlit retires the previous
    # form. Keep the final focus change and click on the same form instance.
    settle_layout(page)
    playwright.expect(page.get_by_role('button',name='Save account rule',exact=True)).to_have_count(1)
    warning = page.get_by_role('textbox',name='Warn at headroom (%)',exact=True)
    warning.fill('10')
    # Submit the last value by clicking Save directly, including its focus change.
    page.get_by_role('button',name='Save account rule',exact=True).click()
    playwright.expect(page.get_by_role('combobox',name='Rule details',exact=True)).to_be_visible()
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
    expect_monitoring_write(root, lambda doc: len(doc['rules']) == 2 and any(
        rule['name'] == 'Invented account maintenance headroom' and rule['kind'] == 'coverage'
        and rule['threshold'] == 0 and rule['warning_band'] == 10
        for rule in doc['rules']), 'the new headroom rule')
    page.reload()
    playwright.expect(page.get_by_role('tab',name='Monitoring',exact=True)).to_be_visible()
    playwright.expect(page.get_by_role('dialog',name='Monitoring alert')).to_have_count(0)


def test_indicator_browse_save_and_notification_destination(monitoring_page):
    page,url,root=monitoring_page
    # Start navigation from an existing alert produced by the real offline evaluator.
    MonitoringService(root, demo=True).evaluate()
    assert load_monitoring(root)[0]['events'][0]['condition'] == 'triggered'
    open_app(page, url)
    page.get_by_role('dialog',name='Monitoring alert').get_by_role('button',name='View rule',exact=True).click()
    playwright.expect(page.get_by_role('dialog',name='Monitoring alert')).to_have_count(0)
    page.get_by_role('radio',name='Browse',exact=True).click()
    playwright.expect(page.get_by_text('ETF proxy · EUNL.DE · EUR · Synthetic', exact=True)).to_be_visible(timeout=20000)
    playwright.expect(page.get_by_text('ETF proxy · EUNL.DE · EUR · Yahoo Finance', exact=True)).to_have_count(0)
    chart = page.locator('.st-key-tour_monitoring_chart .js-plotly-plot')
    playwright.expect(chart).to_be_visible(timeout=20000)
    assert chart.evaluate('plot => plot.layout.meta.symbol') == 'EUNL.DE'
    assert not page.get_by_role('combobox', name='History source').count()
    page.get_by_role('radio',name='Provider ticker',exact=True).click()
    ticker = page.get_by_role('textbox', name='Provider ticker', exact=True)
    page.streamlit_reruns.commit_text(page, ticker, 'INVENTED')
    chart = page.locator('.st-key-tour_monitoring_chart .js-plotly-plot')
    playwright.expect(chart).to_be_visible(timeout=20000)
    assert chart.evaluate('plot => plot.layout.meta.symbol') == 'INVENTED'
    select_tab(page, 'Positions')
    playwright.expect(page.get_by_role('button',name='Track rule',exact=True)).to_have_count(0)
    select_tab(page, 'Monitoring')
    playwright.expect(page.get_by_role('textbox',name='Provider ticker',exact=True)).to_have_value('INVENTED')
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
    playwright.expect(page.get_by_role('button',name='Track rule',exact=True)).to_be_disabled()
    threshold=page.get_by_role('spinbutton',name='Distance from SMA trigger (%)',exact=True)
    threshold.fill('-2')
    threshold.press('Enter')
    settle(page)
    name = page.get_by_role('textbox', name='Rule name', exact=True)
    name.fill('Invented threshold draft')
    name.press('Enter')
    settle(page)
    page.get_by_role('radio', name='Tracked rules', exact=True).click()
    playwright.expect(page.get_by_role('combobox', name='Rule details', exact=True)).to_be_visible()
    settle(page)
    page.get_by_role('radio', name='Browse', exact=True).click()
    playwright.expect(page.get_by_role('textbox', name='Provider ticker', exact=True)).to_have_value('INVENTED')
    playwright.expect(threshold).to_have_value('-2.00')
    playwright.expect(name).to_have_value('Invented threshold draft')
    track = page.get_by_role('button', name='Track rule', exact=True)
    delivery = page.get_by_role('combobox', name='Alert presentation', exact=True)
    original_viewport = page.viewport_size
    for width, height in [(1366, 768), (390, 844)]:
        page.set_viewport_size({'width': width, 'height': height})
        settle_layout(page)
        action = track.bounding_box()
        field = delivery.bounding_box()
        assert action['y'] + action['height'] <= chart.bounding_box()['y']
        if width == 390:
            assert action['y'] >= field['y'] + field['height']
        else:
            assert action['x'] >= field['x'] + field['width']
            assert field['y'] <= action['y'] + action['height'] / 2 <= field['y'] + field['height']
    page.set_viewport_size(original_viewport)
    settle_layout(page)
    track.click()
    playwright.expect(page.get_by_role('combobox',name='Rule details',exact=True)).to_be_visible()
    expect_monitoring_write(root, lambda doc: any(rule['kind'] == 'sma' for rule in doc['rules']),
                            'the new SMA rule')
    page.get_by_role('radio', name='Browse', exact=True).click()
    settle(page)
    playwright.expect(page.get_by_role('radio', name='Index ETFs', exact=True)).to_be_checked()
    playwright.expect(threshold).to_be_empty()
    playwright.expect(page.get_by_role('button', name='Track rule', exact=True)).to_be_disabled()
    settle(page)
    bell = page.get_by_role('button',name=re.compile('Notifications'))
    icon = bell.get_by_test_id('stIconMaterial').filter(has_text='notifications')
    playwright.expect(icon).to_be_visible()
    bell.click()
    playwright.expect(icon).to_be_visible()
    page.get_by_role('button',name='Connect live prices',exact=True).click()
    playwright.expect(page.get_by_role('heading', name='Connect live prices', exact=True)).to_be_visible()
    playwright.expect(page.get_by_role('tab',name='Positions',exact=True)).to_have_attribute('aria-selected','true')
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_alerts_arrive_on_every_tab_without_global_status_or_banners(monitoring_page):
    from portfolio_app.monitoring.monitoring import Evaluation
    from portfolio_app.monitoring.monitoring_store import record_evaluations, rule_from_dict
    page,url,root=monitoring_page
    MonitoringService(root, demo=True).evaluate()
    page.goto(url)
    dialog=page.get_by_role('dialog',name='Monitoring alert')
    acknowledge_alert(dialog, root)
    # Let acknowledgment finish before injecting the next external alert;
    # otherwise its rerun can legitimately open that alert over the next click.
    settle(page)
    rule=rule_from_dict(load_monitoring(root)[0]['rules'][0])
    for tab in ['Monitoring','Exposure','Positions','Rebalance','Futures','Overview']:
        destination = page.get_by_role('tab', name=tab, exact=True)
        destination.click()
        playwright.expect(destination).to_have_attribute('aria-selected', 'true')
        settle(page)
        record_evaluations(root,rule,[Evaluation('2026-10-13',10.,condition='normal'),Evaluation('2026-10-13',70.,condition='triggered')])
        # Rerun this tab to observe the external event without waiting a minute
        # for the next monitoring heartbeat. The dialog can now appear safely.
        page.keyboard.press('r')
        playwright.expect(dialog).to_be_visible()
        playwright.expect(destination).to_have_attribute('aria-selected', 'true')
        playwright.expect(dialog).to_contain_text('Your rule')
        playwright.expect(dialog).to_contain_text('Condition:')
        playwright.expect(dialog).to_contain_text('Observed:')
        playwright.expect(dialog.get_by_role('button',name='View rule',exact=True)).to_be_visible()
        playwright.expect(dialog.get_by_role('button',name='Acknowledge alert',exact=True)).to_be_visible()
        settle(page)
        # An alert fragment can replace the dialog after settle(). Reacquire
        # both controls and measure one DOM state, retaining the alignment check.
        page.wait_for_function("""() => {
            const dialog = document.querySelector('[role="dialog"]');
            const buttons = [...(dialog?.querySelectorAll('button') ?? [])];
            const controls = ['View rule', 'Acknowledge alert'].map(label =>
                buttons.find(button => button.textContent.trim() === label));
            if (controls.some(button => !button || getComputedStyle(button).visibility !== 'visible'))
                return false;
            const [a, b] = controls.map(button => button.getBoundingClientRect());
            return a.width > 0 && a.height > 0 && b.width > 0 && b.height > 0
                && Math.abs(a.top - b.top) < 3;
        }""")
        acknowledge_alert(dialog, root)
        settle(page)
        if tab!='Monitoring':
            playwright.expect(page.get_by_role('button',name='Check all rules now',exact=True)).to_have_count(0)
            playwright.expect(page.get_by_role('button',name='View rule',exact=True)).to_have_count(0)
        playwright.expect(page.get_by_text('Monitoring while this app is open',exact=False)).to_have_count(0)
        playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
