"""Real-browser smoke test against an installed or extracted app; invented data only."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
import shutil
import traceback
from tempfile import TemporaryDirectory
import time
from urllib.request import urlopen
import json
import re
import csv
from io import BytesIO
from zipfile import ZipFile

from playwright.sync_api import sync_playwright, expect

from browser_sync import StreamlitReruns


def settle_app(page, *, timeout=None):
    """Wait for the completed render, including stale DOM replacement."""
    deadline = time.monotonic() + timeout / 1000 if timeout is not None else None
    def remaining():
        if deadline is None:
            return None
        left = (deadline - time.monotonic()) * 1000
        if left <= 0:
            raise AssertionError('Streamlit render did not settle within the action budget')
        return left
    page.evaluate("""() => {
        window.__smokeObserver?.disconnect();
        window.__smokeChanged = performance.now();
        window.__smokeObserver = new MutationObserver(() => {
            window.__smokeChanged = performance.now();
        });
        window.__smokeObserver.observe(document.body,
            {subtree:true, childList:true, attributes:true, characterData:true});
    }""")
    try:
        page.wait_for_function("""() =>
            document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'
            && !document.querySelector('[data-stale="true"]')
            && performance.now() - window.__smokeChanged >= 200
        """, timeout=remaining())
    finally:
        page.evaluate('window.__smokeObserver?.disconnect()')
    expect(page.get_by_test_id('stException')).to_have_count(0, timeout=remaining())


def expect_demo_allocation(page):
    expect(page.get_by_role('radio', name='Allocation', exact=True)).to_be_checked(timeout=20000)
    # Independently known ending value of the offline securities and savings.
    value = page.get_by_test_id('stMetric').filter(has=page.get_by_text('Portfolio value', exact=True))
    expect(value).to_contain_text('93,184.35', timeout=20000)
    expect(page.locator('.st-key-overview_allocation .js-plotly-plot')).to_be_visible()


def expect_demo_performance(page):
    expect(page.get_by_role('radio', name='Performance', exact=True)).to_be_checked()
    expect(page.get_by_role('radio', name='1Y', exact=True)).to_be_checked()
    expect(page.get_by_role('button', name='Holdings and daily change', exact=True)).to_be_visible()


def finish_startup_intro(page, runs):
    intro = page.locator('iframe[title*=portfolio_breakdown_intro]')
    expect(intro).to_be_visible()
    # The first script finish renders the animation, not the welcome dialog.
    # Its component callback (or the app's eight-second fallback) starts a later
    # full rerun. Wait for that transition within the existing action budget.
    deadline = time.monotonic() + runs.timeout_ms / 1000
    intro.wait_for(state='detached', timeout=runs.timeout_ms)
    remaining = (deadline - time.monotonic()) * 1000
    assert remaining > 0, 'Startup intro did not finish within the action budget'
    runs.wait(timeout=remaining)
    expect(page.get_by_role('heading', name='Welcome to Portfolio Breakdown', exact=True)).to_be_visible()
    # The first Welcome tree can still be replaced after the script finishes.
    # Let that render settle before opening a menu in the dialog.
    settle_app(page, timeout=(deadline - time.monotonic()) * 1000)


def exercise_welcome_language(page):
    """Load the catalog from the running installation and restore the English defaults."""
    dialog = page.get_by_role('dialog')
    dialog.get_by_role('combobox', name='Language', exact=True).click()
    page.get_by_role('option', name='Deutsch', exact=True).click()
    dialog.get_by_role('button', name='Deutsches Format verwenden', exact=True).click()
    expect(dialog.get_by_role('button', name='Demo öffnen', exact=True)).to_be_visible()
    expect(page.locator('html')).to_have_attribute('lang', 'de')
    settle_app(page)
    dialog.get_by_role('combobox', name='Sprache', exact=True).click()
    page.get_by_role('option', name='English', exact=True).click()
    dialog.get_by_role('button', name='Use original app formats', exact=True).click()
    expect(page.locator('html')).to_have_attribute('lang', 'en')
    settle_app(page)


def enter_demo_from_welcome(page):
    # A pending update check belongs to the personal workspace. The workspace
    # selector and tour prompt acknowledge the actual result of choosing the demo.
    page.get_by_role('dialog').get_by_role('button', name='Explore demo', exact=True).click()
    expect(page.get_by_role('combobox', name='Portfolio workspace')).to_have_value('Demo portfolio', timeout=20000)
    expect(page.get_by_role('button', name='Not now', exact=True)).to_be_visible()


@contextmanager
def browser_page(evidence, stage, *, viewport=None):
    """Capture this invented scenario while its browser and event loop are alive."""
    with sync_playwright() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        page = browser.new_page(**({'viewport': viewport} if viewport is not None else {}))
        if evidence is not None:
            page.context.tracing.start(screenshots=True, snapshots=True, sources=True)
        try:
            yield page
        except BaseException as exc:
            if evidence is not None:
                report = {'stage': stage, 'error': str(exc), 'url': page.url, 'capture_errors': []}
                def fields():
                    report['page_state'] = page.evaluate('''() => ({
                        scriptState: document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state'),
                        fields: [...document.querySelectorAll('input')]
                            .filter(el => !['password', 'file', 'hidden'].includes(el.type))
                            .map(el => ({label: el.getAttribute('aria-label'), id: el.id,
                                value: el.value, checked: el.checked})),
                        exceptions: [...document.querySelectorAll('[data-testid=stException]')].map(el => el.innerText)
                    })''')
                captures = {
                    'page_state': fields,
                    'screenshot': lambda: page.screenshot(path=str(evidence / (stage+'-failure.png')), full_page=True),
                    'html': lambda: (evidence / (stage+'-failure.html')).write_text(page.content(), encoding='utf-8'),
                    'text': lambda: (evidence / (stage+'-failure.txt')).write_text(page.locator('body').inner_text(), encoding='utf-8'),
                    'trace': lambda: page.context.tracing.stop(path=str(evidence / (stage+'-trace.zip'))),
                }
                for kind, capture in captures.items():
                    try:
                        capture()
                    except Exception as failure:
                        report['capture_errors'].append({'kind': kind, 'error': str(failure)})
                try:
                    (evidence / (stage+'-failure.json')).write_text(json.dumps(report, indent=2), encoding='utf-8')
                except OSError as failure:
                    print(f'Could not write smoke failure report: {failure}', file=sys.stderr)
            raise
        else:
            if evidence is not None:
                page.context.tracing.stop()
            print(f'Browser smoke stage passed: {stage} ({page.url})', flush=True)
        finally:
            browser.close()


def synthetic_workbook():
    """Exercise the packaged Excel engine with a genuine, invented XLSX."""
    output = BytesIO()
    with ZipFile(output, 'w') as book:
        book.writestr('[Content_Types].xml', '''<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
</Types>''')
        book.writestr('_rels/.rels', '''<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>''')
        book.writestr('xl/workbook.xml', '''<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>
<sheet name="Synthetic holdings" sheetId="1" r:id="rId1"/></sheets></workbook>''')
        book.writestr('xl/_rels/workbook.xml.rels', '''<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
</Relationships>''')
        book.writestr('xl/worksheets/sheet1.xml', '''<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>
<row r="1"><c r="A1" t="inlineStr"><is><t>Name</t></is></c><c r="B1" t="inlineStr"><is><t>Quantity</t></is></c></row>
<row r="2"><c r="A2" t="inlineStr"><is><t>Synthetic imported Excel</t></is></c><c r="B2"><v>2.5</v></c></row>
</sheetData></worksheet>''')
    return output.getvalue()


def wait_for_instance(state, process):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            raise RuntimeError(f'Packaged launcher exited: {process.returncode}')
        for path in (state / 'sessions').glob('*.json'):
            try:
                from urllib.request import Request
                info = json.loads(path.read_text(encoding='utf-8'))
                request = Request(f'http://127.0.0.1:{info["control_port"]}/status',
                                  headers={'Authorization': 'Bearer ' + info['token']})
                with urlopen(request, timeout=1) as response:
                    status = json.load(response)
                if status['ready']:
                    return status['url']
            except (OSError, ValueError, KeyError):
                pass
        time.sleep(.2)
    raise RuntimeError('Packaged application did not become ready.')


def add_synthetic_fund(workspace):
    """Seed an invented, manually priced fund for the packaged CSV setup route."""
    path = workspace / 'holdings.csv'
    with path.open(encoding='utf-8', newline='') as handle:
        reader = csv.DictReader(handle)
        rows, columns = list(reader), reader.fieldnames
    fund = dict(id='synthetic-bond-fund', name='Synthetic bond fund', isin='ZZ0000009991',
                shares='1', instrument_type='etf', manual_price='100', manual_price_currency='EUR',
                manual_price_date='2026-01-02', quantity_unit='units')
    if 'position_key' in columns:
        fund['position_key'] = 'synthetic-bond-position'
    with path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(dict.fromkeys([*columns, *fund])))
        writer.writeheader()
        writer.writerows([*rows, fund])
    preferences = workspace / '.cache' / 'etf-refresh' / 'preferences.json'
    preferences.parent.mkdir(parents=True, exist_ok=True)
    preferences.write_text(json.dumps({'enabled': False, 'minimum_age_days': 1}), encoding='utf-8')


def settle_settings_panel(page):
    page.wait_for_function("""() => !document.querySelector('[data-testid=stPopoverBody]')
        .getAnimations({subtree: true}).some(animation => animation.playState === 'running'
            && animation.effect.getTiming().iterations !== Infinity)""")


def capture_setup_failure(page, evidence):
    if evidence is not None:
        # This entrypoint owns an invented workspace; never attach these
        # diagnostics to an arbitrary running user portfolio.
        page.screenshot(path=str(evidence / 'selector-failure.png'), full_page=True)
        (evidence / 'selector-failure.html').write_text(page.content(), encoding='utf-8')
        (evidence / 'selector-failure.txt').write_text(page.locator('body').inner_text(), encoding='utf-8')


def open_setup_section(page, name, evidence=None):
    """Open a nested section only after its parent has finished moving."""
    try:
        settle_settings_panel(page)
        summary = page.locator('summary').filter(has=page.get_by_text(name, exact=True))
        summary.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'})")
        summary.evaluate('el => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
        settle_settings_panel(page)
        summary.click()
        expect(summary.locator('..')).to_have_attribute('open', '')
        settle_settings_panel(page)
    except Exception:
        capture_setup_failure(page, evidence)
        raise


def open_setup_selector(page, name, evidence=None):
    """Finish nested-expander motion and scrolling before opening an option list."""
    settle_settings_panel(page)
    control = page.get_by_role('combobox', name=name, exact=True)
    try:
        control.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'})")
    except Exception:
        capture_setup_failure(page, evidence)
        raise
    # React Aria closes the list on ancestor scroll. Let the browser deliver that
    # scroll event before the click opens it; no fixed delay or forced click.
    control.evaluate('el => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
    control.click()
    return control


def exercise_manual_breakdown(page, evidence=None):
    page.get_by_role('tab', name='Exposure', exact=True).click()
    settings = page.get_by_role('button', name='Data & settings', exact=True)
    expect(settings).to_be_visible()
    # Exposure streams the settings controls before its remaining results.
    expect(page.get_by_test_id('stApp')).to_have_attribute('data-test-script-state', 'notRunning')
    settings.click()
    open_setup_section(page, 'ETF refresh & snapshots', evidence)
    open_setup_section(page, 'Set up a breakdown', evidence)
    position = open_setup_selector(page, 'Fund position', evidence)
    # This fixture has four options. Choose directly from the full list, avoiding
    # an asynchronous filtered-popup resize inside the settings popover.
    page.get_by_role('option', name='Synthetic bond fund', exact=True).click()
    expect(position).to_have_attribute('aria-expanded', 'false')
    expect(position).to_have_value('Synthetic bond fund')
    expect(page.get_by_test_id('stApp')).to_have_attribute('data-test-script-state', 'notRunning')
    page.get_by_text('Normalized holdings CSV', exact=True).click()
    # Check the bound instrument as well as the selector's search text before
    # uploading: this proves the chosen fund survived both reruns.
    expect(page.get_by_role('textbox', name='Fund ISIN', exact=True)).to_have_value('ZZ0000009991')
    expect(page.get_by_test_id('stApp')).to_have_attribute('data-test-script-state', 'notRunning')
    page.locator('input[type=file]').set_input_files({
        'name': 'invented-bonds.csv', 'mimeType': 'text/csv',
        'buffer': (b'constituent_id,name,ticker,isin,weight,instrument_type,issuer,country,market_currency,maturity\n'
                   b'bond-one,Invented bond one,,ZZ0000000016,0.6,bond,Invented issuer,Invented country,EUR,2030-01-02\n'
                   b'bond-two,Invented bond two,,ZZ0000000024,0.3,bond,Invented issuer,Invented country,EUR,2036-01-02\n'),
    })
    # Upload triggers a rerun; wait for the parsed-file controls before opening
    # the dropdown, which would otherwise be detached mid-selection.
    expect(page.get_by_role('button', name='Preview breakdown', exact=True)).to_be_enabled()
    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
    asset_class = open_setup_selector(page, 'Physical fund asset class', evidence)
    # Confirm the actual option: the combobox's search text can match without
    # committing a selection, so its value alone is not sufficient evidence.
    asset_class.fill('fixed_income')
    page.get_by_role('option', name='fixed_income', exact=True).click()
    expect(asset_class).to_have_attribute('aria-expanded', 'false')
    expect(asset_class).to_have_value('fixed_income')
    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
    page.get_by_role('button', name='Preview breakdown', exact=True).click()
    expect(page.get_by_text('90.00% represented', exact=False)).to_be_visible()
    page.get_by_role('button', name='Save breakdown', exact=True).click()
    expect(page.get_by_role('button', name='Save breakdown', exact=True)).to_have_count(0)
    panel = page.get_by_text('ETF breakdown: Synthetic bond fund', exact=True)
    expect(panel).to_be_visible()
    panel.click()
    page.get_by_role('combobox', name='Summarize by', exact=True).wait_for()
    settle_app(page)
    # This real ETF expander mounts its results on opening; its finite height
    # animation must finish before interacting with controls inside it.
    page.wait_for_function("""() => ![...document.querySelectorAll('[data-testid=stExpander]')]
        .some(panel => panel.getAnimations({subtree:true}).some(animation =>
            (animation.pending || animation.playState === 'running') && Number.isFinite(animation.effect?.getComputedTiming().endTime)))""")
    settle_app(page)
    expect(page.locator('.js-plotly-plot').last).to_be_visible()
    page.get_by_role('radio', name='Holdings', exact=True).click()
    table = page.get_by_role('table', name='Synthetic bond fund holdings', exact=True)
    expect(table.get_by_text('Invented bond one', exact=True)).to_be_visible()
    expect(page.get_by_test_id('stException')).to_have_count(0)


def windows_gui_entry(executable, installation):
    names = {'wheel': 'portfolio-desktop.exe', 'frozen': 'Portfolio Breakdown.exe'}
    gui = Path(executable).with_name(names[installation])
    assert gui.is_file(), f'Missing console-free {installation} desktop entry: {gui.name}'
    return gui


def windows_browser_command(executable, installation, workspace):
    gui = windows_gui_entry(executable, installation)
    # An unfrozen wheel follows source launch semantics: detachment is explicit.
    # Frozen launchers detach by default and retain their existing smoke contract.
    background = ['--desktop'] if installation == 'wheel' else []
    return [str(gui), '--browser', *background, '--offline-demo', '--demo', '--no-browser',
            '--data-dir', str(workspace)]


def stop_smoke_processes(command, child, *, env, cwd, preserve_failure):
    errors = []
    try:
        subprocess.run(command, env=env, cwd=cwd, capture_output=True, check=True, timeout=30)
    except Exception as exc:
        errors.append(exc)
    try:
        if child.poll() is None:
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
    except Exception as exc:
        errors.append(exc)
    for error in errors:
        print(f'Smoke process cleanup failed: {error}', file=sys.stderr)
    if errors and not preserve_failure:
        raise errors[0]


@contextmanager
def smoke_workspace(evidence):
    temporary = TemporaryDirectory(prefix='portfolio smoke ü ')
    root = Path(temporary.name)
    try:
        yield root
    finally:
        preserve_failure = sys.exc_info()[1] is not None
        try:
            if evidence is not None:
                # These processes use only this smoke's invented workspace/state.
                # Copy their logs before temporary-directory cleanup, including
                # failures before a browser context has been opened.
                logs = [root / 'synthetic-server.log', *(root / 'state/window').glob('*.log*')]
                for log in logs:
                    if log.is_file():
                        try:
                            destination = evidence / 'process-logs'
                            destination.mkdir(exist_ok=True)
                            shutil.copyfile(log, destination / log.name)
                        except OSError as exc:
                            print(f'Could not preserve smoke process log: {exc}', file=sys.stderr)
        finally:
            try:
                temporary.cleanup()
            except OSError as exc:
                print(f'Smoke workspace cleanup failed: {exc}', file=sys.stderr)
                if not preserve_failure:
                    raise


def smoke(command, evidence=None, *, installation='source'):
    if evidence is not None:
        evidence.mkdir(parents=True, exist_ok=False)
    report = {'installation': installation, 'status': 'running'}
    try:
        if installation not in {'source', 'wheel', 'frozen'}:
            raise ValueError('Unknown smoke installation mode')
        _smoke(command, evidence, installation)
    except BaseException as exc:
        report.update(status='failed', error=str(exc), error_type=type(exc).__name__,
                      traceback=traceback.format_exc())
        if isinstance(exc, subprocess.CalledProcessError):
            def text(value):
                return value.decode('utf-8', errors='replace') if isinstance(value, bytes) else value
            report.update(returncode=exc.returncode, stdout=text(exc.stdout), stderr=text(exc.stderr))
        raise
    else:
        report['status'] = 'passed'
    finally:
        if evidence is not None:
            try:
                (evidence / 'smoke-result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
            except OSError as exc:
                print(f'Could not write smoke result: {exc}', file=sys.stderr)


def _smoke(command, evidence, installation):
    command = [*command, '--offline-demo']
    with smoke_workspace(evidence) as root:
        state = root / 'state'
        workspace = root / 'synthetic workspace é'
        env = dict(os.environ, PORTFOLIO_STATE_DIR=str(state), PYTHONPATH='',
                   XDG_DATA_HOME=str(root / 'user-data'), XDG_CACHE_HOME=str(root / 'cache'))
        # No imports from the checkout are available to the packaged child.
        env.pop('VIRTUAL_ENV', None)
        assert subprocess.check_output(command + ['--version'], env=env, cwd=root, text=True).strip()
        assert '--fork-futures' in subprocess.check_output(command + ['--help'], env=env, cwd=root, text=True)
        log = root / 'synthetic-server.log'
        with log.open('w', encoding='utf-8') as handle:
            child = subprocess.Popen(command + ['--foreground', '--no-browser', '--data-dir', str(workspace)],
                                     cwd=root, env=env, stdout=handle, stderr=handle)
            try:
                url = wait_for_instance(state, child)
                repeated = subprocess.run(command + ['--foreground', '--no-browser', '--data-dir', str(workspace)],
                                          env=env, cwd=root, capture_output=True, text=True, timeout=30)
                assert repeated.returncode == 0 and 'Already running' in repeated.stdout
                with browser_page(evidence, 'application', viewport={'width': 1440, 'height': 1000}) as page:
                    page.set_default_timeout(20000)
                    runs = StreamlitReruns(page, settle=settle_app, timeout_ms=20000)
                    # Navigation loads Streamlit's shell before the first Python
                    # render. Finish that lifecycle before asserting the intro;
                    # DOM assertions retain their normal five-second budget.
                    with page.expect_websocket(predicate=lambda socket: '/_stcore/stream' in socket.url):
                        page.goto(url)
                    runs.wait()
                    finish_startup_intro(page, runs)
                    exercise_welcome_language(page)
                    enter_demo_from_welcome(page)
                    runs.click(page, page.get_by_role('button', name='Not now', exact=True))
                    page.locator('.js-plotly-plot').first.wait_for()
                    expect_demo_allocation(page)
                    runs.click(page, page.get_by_role('radio', name='Performance', exact=True))
                    expect_demo_performance(page)
                    runs.click(page, page.get_by_role('button', name='Holdings and daily change', exact=True))
                    expect(page.locator('.st-key-historical_portfolio')).to_contain_text('Emergency fund')
                    runs.click(page, page.get_by_role('button', name='Back to Performance', exact=True))
                    expect_demo_performance(page)
                    favicon = page.locator('link[rel="shortcut icon"]')
                    expect(favicon).to_have_attribute('href', re.compile(r'^data:image/svg\+xml;base64,'))
                    assert page.evaluate('''async href => {
                        const icon = new Image();
                        icon.src = href;
                        await icon.decode();
                        return icon.naturalWidth === 1024 && icon.naturalHeight === 1024;
                    }''', favicon.get_attribute('href'))
                    expect(page.get_by_role('tab', name='Overview', exact=True)).to_have_attribute('aria-selected', 'true')
                    expect(page.get_by_role('tab', name='Futures', exact=True)).to_have_count(0)
                    for tab in ['Exposure', 'Positions', 'Rebalance', 'Overview']:
                        # Acknowledge navigation before using its rendered controls.
                        runs.click(page, page.get_by_role('tab', name=tab, exact=True))
                        expect(page.get_by_role('tab', name=tab, exact=True)).to_have_attribute('aria-selected', 'true')
                    runs.click(page, page.get_by_role('tab', name='Exposure', exact=True))
                    assets = page.get_by_role('table', name='Exposure assets', exact=True)
                    expect(assets.get_by_text('Nvidia', exact=True)).to_be_visible()
                    breakdown = page.get_by_test_id('stTabs').get_by_text('Break down ETFs', exact=True)
                    runs.click(page, breakdown)
                    expect(assets.get_by_text('Nvidia', exact=True)).to_have_count(0)
                    runs.click(page, breakdown)
                    expect(assets.get_by_text('Nvidia', exact=True)).to_be_visible()
                    runs.click(page, page.get_by_role('tab', name='Rebalance', exact=True))
                    runs.click(page, page.get_by_role('button', name='Calculate plan', exact=True))
                    breakdown_table = page.get_by_role('table', name='Contribution breakdown', exact=True)
                    expect(breakdown_table.get_by_role('cell', name='500.00', exact=True)).to_be_visible()
                    runs.click(page, page.get_by_role('tab', name='Targets', exact=True))
                    expect(page.get_by_test_id('stException')).to_have_count(0)
                    runs.click(page, page.get_by_role('tab', name='Positions', exact=True))
                    table = page.get_by_role('table', name='Positions', exact=True)
                    runs.click(page, table.get_by_text('Emergency fund', exact=True))
                    dialog = page.get_by_role('dialog', name='Emergency fund', exact=True)
                    expect(dialog.get_by_role('table', name='Cash account statement')).to_contain_text('Interest')
                    runs.click(page, dialog.get_by_role('button', name='Edit cash account', exact=True))
                    editor = page.get_by_role('dialog')
                    runs.commit_text(page, editor.get_by_role('textbox', name='Account name', exact=True), 'Rainy day savings')
                    runs.click(page, editor.get_by_role('button', name='Save cash account', exact=True))
                    renamed = page.get_by_role('dialog', name='Rainy day savings', exact=True)
                    expect(renamed.get_by_role('table', name='Cash account statement')).to_contain_text('Interest')
                    runs.click(page, renamed.get_by_role('button', name='Close', exact=True).last)
                    expect(renamed).to_have_count(0)
                    expect(table.get_by_text('Rainy day savings', exact=True)).to_be_visible()
                    # Exercise the empty persistent workspace and a save with no
                    # provider ticker, so this check needs no market network.
                    page.get_by_role('combobox', name='Portfolio workspace', exact=True).click()
                    runs.click(page, page.get_by_role('option', name='My portfolio', exact=True))
                    page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
                    expect(page.get_by_role('button', name='Explore demo', exact=True)).to_be_visible()
                    runs.click(page, page.get_by_role('button', name='Start my portfolio', exact=True))
                    runs.click(page, page.get_by_role('button', name='Skip setup', exact=True))
                    positions_tab = page.get_by_role('tab', name='Positions', exact=True)
                    if positions_tab.get_attribute('aria-selected') != 'true':
                        runs.click(page, positions_tab)
                    expect(positions_tab).to_have_attribute('aria-selected', 'true')
                    runs.click(page, page.get_by_role('button', name=re.compile('Add position$')))
                    runs.click(page, page.get_by_role('button', name='No match? Enter investment details', exact=True))
                    expect(page.get_by_role('textbox', name='Instrument name', exact=True)).to_have_value('')
                    runs.click(page, page.get_by_role('button', name='Cancel', exact=True))
                    assert not (workspace / 'holdings.csv').exists()
                    runs.click(page, page.get_by_role('button', name='Import', exact=True))
                    runs.click(page, page.get_by_role('radio', name='Holdings snapshot', exact=True))
                    # Wait for the snapshot uploader to replace the old single-
                    # file transaction uploader after the mode switch rerenders.
                    page.locator('input[type=file][multiple]').set_input_files([
                        {'name': 'invented.csv', 'mimeType': 'text/csv',
                         'buffer': b'Name;Quantity\nSynthetic imported CSV;1,25\n'},
                        {'name': 'invented.xlsx', 'mimeType': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                         'buffer': synthetic_workbook()},
                    ])
                    units = page.get_by_text('Quantities are shares/units and prices are amounts per unit (not nominal values or percent quotes)', exact=True)
                    expect(units).to_have_count(2)
                    runs.click(page, units.nth(0))
                    runs.click(page, units.nth(1))
                    runs.click(page, page.get_by_role('button', name='Import reviewed positions', exact=True))
                    expect(page.get_by_text('Portfolio imported.', exact=False)).to_be_visible()
                    runs.click(page, page.get_by_role('tab', name='Positions', exact=True))
                    for name in ['Synthetic imported CSV', 'Synthetic imported Excel']:
                        expect(page.get_by_role('table', name='Positions', exact=True).get_by_text(name, exact=True)).to_be_visible()
                    runs.click(page, page.get_by_role('button', name=re.compile(r'Add position$')))
                    runs.click(page, page.get_by_role('dialog').get_by_text('Existing holding', exact=True))
                    runs.click(page, page.get_by_role('button', name='No match? Enter investment details', exact=True))
                    # Each changed field commits on blur/Enter and can rebuild
                    # the dialog. Acknowledge that run before the next edit/save.
                    runs.commit_text(page, page.get_by_role('textbox', name='Instrument name', exact=True),
                                     'Synthetic persistent position')
                    runs.commit_text(page, page.get_by_role('textbox', name='Quantity held (total)', exact=True), '1')
                    page.get_by_role('button', name='Save position', exact=True).click()
                    expect(page.get_by_role('dialog')).to_have_count(0)
                    expect(page.get_by_role('table', name='Positions', exact=True)
                           .get_by_text('Synthetic persistent position', exact=True)).to_be_visible()
                    for name in ['Synthetic imported CSV', 'Synthetic imported Excel']:
                        expect(page.get_by_role('table', name='Positions', exact=True).get_by_text(name, exact=True)).to_be_visible()
                    assert 'Synthetic persistent position' in (workspace / 'holdings.csv').read_text(encoding='utf-8')
                    expect(page.get_by_test_id('stException')).to_have_count(0)
                stop = subprocess.run(command + ['--data-dir', str(workspace), '--stop'], env=env, cwd=root,
                                      capture_output=True, text=True, timeout=30)
                assert stop.returncode == 0 and 'Stopped' in stop.stdout
                child.wait(timeout=15)
                assert child.returncode == 0
                assert not list((state / 'sessions').glob('*.json'))
                add_synthetic_fund(workspace)
                saved = (workspace / 'holdings.csv').read_bytes()
                child = subprocess.Popen(command + ['--foreground', '--no-browser', '--data-dir', str(workspace)],
                                         cwd=root, env=env, stdout=handle, stderr=handle)
                url = wait_for_instance(state, child)
                with browser_page(evidence, 'restart-breakdown') as page:
                    page.goto(url)
                    page.get_by_role('tab', name='Positions', exact=True).click()
                    expect(page.get_by_role('table', name='Positions', exact=True)
                           .get_by_text('Synthetic persistent position', exact=True)).to_be_visible()
                    expect(page.get_by_test_id('stException')).to_have_count(0)
                    exercise_manual_breakdown(page, evidence)
                subprocess.run(command + ['--data-dir', str(workspace), '--stop'], env=env, cwd=root,
                               check=True, capture_output=True, timeout=30)
                child.wait(timeout=15)
                assert (workspace / 'holdings.csv').read_bytes() == saved
                desktop = subprocess.run(command + ['--desktop', '--demo', '--no-browser', '--data-dir', str(workspace)],
                                         env=env, cwd=root, capture_output=True, text=True, timeout=90)
                assert desktop.returncode == 0, desktop.stderr
                assert 'http://127.0.0.1:' in desktop.stdout
                with browser_page(evidence, 'desktop-demo') as page:
                    page.goto(re.search(r'http://127\.0\.0\.1:\d+', desktop.stdout)[0])
                    expect_demo_allocation(page)
                    page.get_by_role('tab', name='Positions', exact=True).click()
                    page.get_by_role('table', name='Positions', exact=True).wait_for()
                    expect(page.get_by_role('table', name='Positions', exact=True)
                           .get_by_text('Rainy day savings', exact=True)).to_have_count(0)
                    expect(page.get_by_role('table', name='Positions', exact=True)
                           .get_by_text('Emergency fund', exact=True)).to_be_visible()
                    expect(page.get_by_test_id('stException')).to_have_count(0)
                subprocess.run(command + ['--data-dir', str(workspace), '--stop'], env=env, cwd=root,
                               check=True, capture_output=True, timeout=30)
                assert (workspace / 'holdings.csv').read_bytes() == saved
                assert not list((state / 'sessions').glob('*.json'))
                if os.name == 'nt' and installation != 'source':
                    # Browser fallback detaches; the standalone window is tested
                    # separately and intentionally stays alive until it is closed.
                    desktop = subprocess.run(windows_browser_command(command[0], installation, workspace),
                                             env=env, cwd=root, timeout=90)
                    assert desktop.returncode == 0
                    gui_url = wait_for_instance(state, None)
                    with browser_page(evidence, 'windows-browser-entry') as page:
                        page.goto(gui_url)
                        expect_demo_allocation(page)
                        expect(page.get_by_test_id('stException')).to_have_count(0)
                    subprocess.run(command + ['--data-dir', str(workspace), '--stop'], env=env, cwd=root,
                                   check=True, capture_output=True, timeout=30)
                    assert (workspace / 'holdings.csv').read_bytes() == saved
                backup, restored = root / 'backup', root / 'restored'
                subprocess.run(command + ['--data-dir', str(workspace), '--backup-to', str(backup)],
                               env=env, cwd=root, check=True, capture_output=True, timeout=30)
                subprocess.run(command + ['--data-dir', str(restored), '--restore-from', str(backup)],
                               env=env, cwd=root, check=True, capture_output=True, timeout=30)
                assert (restored / 'holdings.csv').read_bytes() == saved
                assert {p.name: p.read_bytes() for p in (workspace / 'etfs').iterdir()} == {
                    p.name: p.read_bytes() for p in (restored / 'etfs').iterdir()}
            except BaseException as exc:
                handle.flush()
                print(log.read_text(encoding='utf-8'), file=sys.stderr)
                if isinstance(exc, subprocess.CalledProcessError):
                    print(exc.stderr, file=sys.stderr)
                raise
            finally:
                # A later GUI launch can still own the workspace after the first
                # foreground child exited. Stop that managed instance as well.
                stop_smoke_processes(command + ['--data-dir', str(workspace), '--stop'], child,
                                     env=env, cwd=root, preserve_failure=sys.exc_info()[1] is not None)
    from history_package_smoke import smoke as history_smoke
    history_smoke(command, evidence)
    print('Installed application browser, navigation and lifecycle checks passed.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('executable', nargs='?', type=Path)
    parser.add_argument('--installation', choices=['source', 'wheel', 'frozen'])
    parser.add_argument('--evidence', type=Path)
    args = parser.parse_args()
    installation = args.installation or ('source' if args.executable is None else None)
    if (args.executable is not None and installation not in {'wheel', 'frozen'}
            or args.executable is None and installation != 'source'):
        parser.error('Select --installation wheel or frozen with an executable; source uses no executable')
    smoke([str(args.executable.resolve())] if args.executable else [sys.executable, '-m', 'portfolio_app.app'],
          args.evidence, installation=installation)
