"""An intercepted provider error must fail the test, even on a worker."""
from pathlib import Path
import os
import subprocess
import sys

import pytest


def test_synthetic_source_and_server_skip_automatic_release_checks(tmp_path, monkeypatch):
    from portfolio_app.runtime import updates

    # An installed package and a source archive both lack a Git directory.
    monkeypatch.setattr(updates, 'source_checkout', lambda: False)
    assert not updates.updates_for().automatic
    assert updates.UpdateService(tmp_path, 'source', fetch=pytest.fail).automatic
    guard = Path(__file__).with_name('browser_guard').resolve()
    environment = dict(os.environ, PORTFOLIO_TEST_NETWORK_MARKER=str(tmp_path / 'marker'),
                       PYTHONPATH=os.pathsep.join([str(guard), os.environ.get('PYTHONPATH', '')]))
    subprocess.run([sys.executable, '-c', '''
from portfolio_app.runtime import updates
updates.source_checkout = lambda: False
assert not updates.updates_for().automatic
assert updates.UpdateService('unused', 'source', fetch=lambda: None).automatic
'''], env=environment, cwd=tmp_path, check=True, timeout=15)
    assert not (tmp_path / 'marker').exists()


@pytest.mark.parametrize('phase', ['worker', 'after_teardown'])
def test_synthetic_session_rejects_handled_outbound_attempt(tmp_path, phase):
    tests = Path(__file__).parent.resolve()
    (tmp_path / 'conftest.py').write_text(f"""
import importlib.util
import sys
import threading
import pytest

sys.path.insert(0, {str(tests)!r})
spec = importlib.util.spec_from_file_location('synthetic_fixtures', {str(tests / 'conftest.py')!r})
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)
pytest_configure = fixtures.pytest_configure
pytest_runtest_makereport = fixtures.pytest_runtest_makereport

def attempt():
    try:
        # A simulated audit event never performs a real DNS lookup.
        sys.audit('socket.gethostbyname', 'invented.invalid')
    except OSError:
        pass

@pytest.fixture
def worker():
    if {phase!r} == 'worker':
        thread = threading.Thread(target=attempt)
        thread.start()
        thread.join()

def pytest_sessionfinish(session, exitstatus):
    if {phase!r} == 'after_teardown':
        attempt()
    fixtures.pytest_sessionfinish(session, exitstatus)
""")
    (tmp_path / 'test_invented.py').write_text('def test_worker(worker): pass')
    result = subprocess.run([sys.executable, '-m', 'pytest', '-q'], cwd=tmp_path,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 1, result.stdout + result.stderr
    assert 'Synthetic test attempted external network access.' in result.stdout
    assert 'invented.invalid' not in result.stdout


@pytest.mark.parametrize('error,release,expected', [(32, True, 2), (32, False, 5), (5, True, 1)])
def test_browser_cleanup_tolerates_only_a_brief_sharing_violation(monkeypatch, error, release, expected):
    from browser_runtime import Evidence

    owner = Evidence('synthetic')
    cleanup = owner.temporary.cleanup
    attempts = 0

    def close():
        nonlocal attempts
        attempts += 1
        if release and attempts > 1:
            return cleanup()
        owner.network_marker.touch()
        exc = PermissionError('synthetic server log')
        exc.winerror = error
        raise exc

    monkeypatch.setattr(owner.temporary, 'cleanup', close)
    try:
        if release and error == 32:
            owner.close()
            assert owner.network_failure and not owner.root.exists()
        else:
            with pytest.raises(PermissionError, match='synthetic server log'):
                owner.close()
        assert attempts == expected
    finally:
        cleanup()
