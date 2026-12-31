"""An intercepted provider error must fail the test, even on a worker."""
from pathlib import Path
import subprocess
import sys

import pytest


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
