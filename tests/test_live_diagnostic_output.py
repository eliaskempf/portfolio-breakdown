"""Verify when a manual diagnostic reports a fault relative to its sibling."""
import json
from pathlib import Path
import shutil
import sys
import xml.etree.ElementTree as ET

import pytest


@pytest.mark.parametrize('live,broken', [(False, True), (True, True), (True, False)])
def test_diagnostic_failure_delivery(tmp_path, monkeypatch, live, broken):
    tools = Path(__file__).resolve().parents[1] / 'tools'
    monkeypatch.syspath_prepend(str(tools))
    import run_diagnostics as diagnostic
    # CI creates tmp_path inside the checkout. Give the synthetic project
    # its own root so its collected test IDs are relative to that project.
    (tmp_path / 'pytest.ini').write_text('[pytest]\ntestpaths = tests\n')
    (tmp_path / 'tools').mkdir()
    for module in ('run_candidate_tests.py', 'run_diagnostics.py'):
        shutil.copyfile(tools / module, tmp_path / 'tools' / module)
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests/test_example.py').write_text("""
import os
from pathlib import Path
import time

def test_save():
    assert os.environ['SYNTHETIC_QUANTITY'] == '2', 'wrong saved quantity'

def test_sibling():
    if os.environ['SYNTHETIC_QUANTITY'] != '2':
        end = time.monotonic() + 5
        while not Path('observed').exists() and time.monotonic() < end:
            time.sleep(.02)
        Path('observed_by_sibling').write_text(str(Path('observed').exists()))
    assert os.environ['SYNTHETIC_FEE'] == '7', 'wrong saved fee'

def test_last():
    Path('final-sibling').touch()
""")
    monkeypatch.setattr(diagnostic, 'ROOT', tmp_path)
    monkeypatch.setenv('SYNTHETIC_QUANTITY', '1' if broken else '2')
    monkeypatch.setenv('SYNTHETIC_FEE', '3' if broken else '7')
    output = tmp_path / 'receipt'
    received = []

    def observe(line, **kwargs):
        print(line, **kwargs)
        if line.startswith('Focused failure '):
            event = json.loads(line.removeprefix('Focused failure '))
            received.append(event)
            if 'wrong saved quantity' in event['assertion']:
                (tmp_path / 'observed').touch()

    monkeypatch.setattr(diagnostic, 'print', observe, raising=False)
    args = ['diagnose', '--nodeid', 'tests/test_example.py', '--output', str(output)]
    monkeypatch.setattr(sys, 'argv', args + (['--live-failures'] if live else []))
    assert diagnostic.main() == int(broken)
    receipt = json.loads((output / 'diagnostic.json').read_text())
    assert receipt['publishable'] is False
    assert receipt['attempts'][0]['exit_code'] == int(broken)
    cases = list(ET.parse(output / '1/tests.xml').iter('testcase'))
    assert len(cases) == (1 if broken and not live else 3)
    assert (tmp_path / 'final-sibling').exists() == (live or not broken)
    assert len(received) == (2 if live and broken else 0)
    if live and broken:
        assert (tmp_path / 'observed_by_sibling').read_text() == 'True'
        assert [event['phase'] for event in received] == ['call', 'call']
        assert 'wrong saved fee' in received[1]['assertion']
