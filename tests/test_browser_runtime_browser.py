"""Browser reuse must not carry a test's storage or pages into the next context."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

pytest.importorskip('playwright.sync_api')
from browser_runtime import browser_session

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def isolated_pool(browser_pool):
    # Test reuse with a known lifecycle. The session pool may be on its final
    # allowed use after unrelated tests, where replacement is required.
    # Keep the session's Playwright driver; close only its idle browser leases.
    for browser in browser_pool.available.values():
        if browser.is_connected():
            browser.close()
    browser_pool.available.clear()
    browser_pool.uses.clear()
    return browser_pool


def test_reused_browser_has_fresh_contexts_and_storage(isolated_pool):
    with browser_session() as runner:
        first = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        raw = first.raw
        context = first.new_context()
        context.add_cookies([dict(name='invented', value='first-test', domain='example.invalid', path='/')])
        page = context.new_page()
        page.set_content('<h1>Invented first test</h1>')
        assert context.cookies()
    assert page.is_closed() and not raw.contexts
    with browser_session() as runner:
        second = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        assert second.raw is raw
        context = second.new_context()
        assert context.cookies() == [] and context.pages == []


def test_reuse_recycles_process_before_trace_storage_grows_without_bound(isolated_pool, monkeypatch):
    monkeypatch.setattr(isolated_pool, 'max_uses', 2)
    raw = []
    for _ in range(3):
        with browser_session() as runner:
            browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'),
                                             args=['--no-sandbox', '--disable-extensions'])
            raw.append(browser.raw)
    assert raw[0] is raw[1] and raw[2] is not raw[0]
    assert not raw[0].is_connected()


@pytest.fixture
def project(tmp_path):
    project = tmp_path/'project'
    project.mkdir()
    (project/'conftest.py').write_text(f'''
import importlib.util, sys
sys.path.insert(0, {str(ROOT/'tests')!r})
spec = importlib.util.spec_from_file_location('repository_fixtures', {str(ROOT/'tests/conftest.py')!r})
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
browser_pool = module.browser_pool
browser_diagnostics = module.browser_diagnostics
pytest_runtest_makereport = module.pytest_runtest_makereport
pytest_runtest_setup = module.pytest_runtest_setup
''')
    return project


def test_ordinary_tests_can_run_an_event_loop_between_browser_groups(project):
    browser = '''
import os
from browser_runtime import browser_session

def test_open():
    with browser_session(trace=False) as runner:
        page = runner.chromium.launch(
            executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox']).new_page()
        page.set_content('<title>Synthetic</title>')
        assert page.title() == 'Synthetic'
'''
    (project/'test_a_browser.py').write_text(browser)
    (project/'test_b_normal.py').write_text('''
import asyncio

def test_loop():
    asyncio.run(asyncio.sleep(0))
''')
    (project/'test_c_browser.py').write_text(browser)
    result = subprocess.run([sys.executable, '-m', 'pytest', '-q'], cwd=project, timeout=45,
                            env=dict(os.environ, PORTFOLIO_BROWSER_EVIDENCE=''), capture_output=True, text=True)
    assert result.returncode == 0 and '3 passed' in result.stdout, result.stdout + result.stderr


@pytest.mark.parametrize('phase', [
    'setup', 'call', 'teardown', 'pass', 'network', 'no_capture', 'grandchild',
    *(['curl'] if importlib.util.find_spec('curl_cffi') else []),
])
def test_real_pytest_retains_failure_before_browser_cleanup(tmp_path, project, phase):
    (project/'test_invented_browser.py').write_text(f'''
import os, sys
import pytest
from browser_runtime import browser_session, start_server
@pytest.fixture
def page(tmp_path):
    log = (tmp_path/'supplied.log').open('w') if {phase!r} == 'call' else None
    child = start_server([sys.executable, '-c', 'print("Invented server output", flush=True)'], stdout=log)
    child.wait(timeout=5)
    if log: log.close()
    if {phase!r} in ('network', 'no_capture', 'curl', 'grandchild'):
        # Simulate the audit event directly. There is no DNS lookup even
        # when this test runs against a missing or broken child guard.
        code = """
import sys
try:
    if {phase!r} == 'curl':
        from curl_cffi.curl import Curl
        Curl().perform()  # No URL, even without the guard.
    else:
        sys.audit('socket.getaddrinfo', 'invented.invalid', 443, 0, 0, 0)
except OSError:
    pass
"""
        if {phase!r} == 'grandchild':
            code = 'import sys, subprocess; subprocess.check_call([sys.executable, "-c", ' + repr(code) + '])'
        attempted = start_server([sys.executable, '-c', code])
        assert attempted.wait(timeout=5) == 0
    with browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        try:
            page = browser.new_page()
            page.set_content('<h1>Invented evidence</h1>')
            if {phase!r} == 'setup': raise RuntimeError('Invented setup failure')
            yield page
            if {phase!r} == 'teardown': raise RuntimeError('Invented teardown failure')
        finally:
            browser.close()
def test_failure(page):
    if {phase!r} == 'call': raise RuntimeError('Invented call failure')
''')
    evidence = tmp_path/'evidence'
    result = subprocess.run([sys.executable, '-m', 'pytest', '-q'], cwd=project,
                            env=dict(os.environ, PORTFOLIO_BROWSER_EVIDENCE='' if phase == 'no_capture' else str(evidence),
                                     PORTFOLIO_REQUIRE_BROWSER='0'),
                            capture_output=True, text=True, timeout=45)
    assert result.returncode == (0 if phase == 'pass' else 1), result.stdout + result.stderr
    reports = list(evidence.glob('*/failure.json'))
    if phase == 'no_capture':
        assert not reports and 'Synthetic server attempted external network access.' in result.stdout
        return
    if phase == 'pass':
        assert not reports and not list(evidence.glob('*'))
        return
    assert len(reports) == 1, result.stdout + result.stderr
    report = json.loads(reports[0].read_text())
    if phase in ('network', 'curl', 'grandchild'):
        assert report['failures'] == [dict(phase='teardown', error='Synthetic server attempted external network access.')]
        assert 'Synthetic server attempted external network access.' in result.stdout
        assert 'invented.invalid' not in reports[0].read_text()
        return
    assert report['failures'][0]['phase'] == phase
    assert 'Invented '+phase+' failure' in report['failures'][0]['error']
    folder = reports[0].parent
    assert list(folder.glob('trace-*.zip')) and list(folder.glob('page-*.png'))
    assert 'Invented server output' in (folder/('supplied-server-0.log' if phase == 'call' else 'server-0.log')).read_text()
    assert json.loads((folder/'lifecycle.json').read_text())
