"""Private synthetic monitoring persistence and episode lifecycle."""
from dataclasses import replace
import errno
import json
import sys

import pytest

from portfolio_app.portfolio.holdings import DataError
from portfolio_app.monitoring.monitoring import Evaluation
from portfolio_app.monitoring.monitoring_store import (save_rule, delete_rule, load_monitoring, record_evaluations, mark_events)
from test_monitoring import rule, NOW


def test_episode_dedup_acknowledgment_escalation_and_recovery(tmp_path):
    r = rule()
    save_rule(tmp_path,r)
    warning = Evaluation('2026-10-09',-1.5,100,98.5,'approaching')
    assert record_evaluations(tmp_path,r,[warning],now=NOW)
    assert not record_evaluations(tmp_path,r,[warning],now=NOW)
    e = load_monitoring(tmp_path)[0]['events'][0]
    mark_events(tmp_path,[e['id']],acknowledge=True)
    trigger = replace(warning,value=-2.,condition='triggered')
    record_evaluations(tmp_path,r,[trigger],now=NOW)
    record_evaluations(tmp_path,r,[warning,trigger],now=NOW)
    doc,_ = load_monitoring(tmp_path)
    assert len(doc['events']) == 2
    record_evaluations(tmp_path,r,[Evaluation('',quality='stale')],now=NOW)
    state = load_monitoring(tmp_path)[0]['states'][r.id]
    assert state['condition'] == 'triggered' and state['quality'] == 'stale'
    record_evaluations(tmp_path,r,[replace(warning,value=2.,condition='normal'),trigger],now=NOW)
    assert len(load_monitoring(tmp_path)[0]['events']) == 3
    assert load_monitoring(tmp_path)[0]['events'][0]['resolved']


def test_trigger_first_episode_records_recovery_without_alerting_on_deescalation(tmp_path):
    r = rule()
    save_rule(tmp_path, r)
    trigger = Evaluation('2026-10-09', -3., condition='triggered')
    approaching = Evaluation('2026-10-12', -1.5, condition='approaching')
    record_evaluations(tmp_path, r, [trigger], now=NOW)
    event = load_monitoring(tmp_path)[0]['events'][0]
    mark_events(tmp_path, [event['id']], acknowledge=True)

    record_evaluations(tmp_path, r, [Evaluation('', quality='stale'), approaching, trigger], now=NOW)
    doc, _ = load_monitoring(tmp_path)
    assert [row['evaluation']['condition'] for row in doc['observations']][-2:] == ['approaching', 'triggered']
    assert [(e['id'], e['acknowledged'], e['resolved']) for e in doc['events']] == [(event['id'], True, False)]

    record_evaluations(tmp_path, r, [replace(approaching, value=0., condition='normal'), approaching, trigger], now=NOW)
    events = load_monitoring(tmp_path)[0]['events']
    assert [e['condition'] for e in events] == ['triggered', 'approaching', 'triggered']
    assert events[0]['resolved'] and events[0]['episode'] != events[1]['episode'] == events[2]['episode']


def test_rule_revision_conflicts_pause_delete_and_history_are_preserved(tmp_path):
    r=rule()
    save_rule(tmp_path,r)
    record_evaluations(tmp_path,r,[Evaluation('2026-10-09',-3.,condition='triggered')],now=NOW)
    with pytest.raises(DataError,match='another editor'):
        save_rule(tmp_path,replace(r,revision=2))
    newer=replace(r,revision=2,enabled=False)
    save_rule(tmp_path,newer,expected_rule_revision=1)
    assert not record_evaluations(tmp_path,r,[Evaluation('2026-10-12',-5.,condition='triggered')],now=NOW)
    assert not record_evaluations(tmp_path,newer,[Evaluation('2026-10-12',-5.,condition='triggered')],now=NOW)
    delete_rule(tmp_path,r.id,2)
    doc,_=load_monitoring(tmp_path)
    assert not doc['rules'] and len(doc['definitions']) == 2
    assert len(doc['observations']) == 1 and doc['events'][0]['resolved']


def test_worker_reuses_validated_revision_and_observes_concurrent_edits(tmp_path, monkeypatch):
    from portfolio_app.monitoring import monitoring_store as store
    r = rule()
    store.save_rule(tmp_path, r)
    loads = []
    original = store.load_monitoring
    def counted(directory):
        loads.append(directory)
        return original(directory)
    monkeypatch.setattr(store, 'load_monitoring', counted)
    worker = store.EvaluationWriter(tmp_path)
    assert worker.enabled_rules() == [(r, None)]
    warning = Evaluation('2026-10-09', -1.5, condition='approaching')
    assert worker.record(r, [warning], now=NOW)
    assert not worker.record(r, [warning], now=NOW)
    assert loads == [tmp_path]
    event = original(tmp_path)[0]['events'][0]
    store.mark_events(tmp_path, [event['id']], acknowledge=True)
    loads.clear()
    assert worker.record(r, [replace(warning, value=-3., condition='triggered')], now=NOW)
    assert loads == [tmp_path]
    assert original(tmp_path)[0]['events'][0]['acknowledged']
    store.save_rule(tmp_path, replace(r, revision=2, enabled=False), expected_rule_revision=1)
    assert not worker.record(r, [warning], now=NOW)
    assert len(original(tmp_path)[0]['observations']) == 2


def test_worker_discards_unpublished_changes_after_write_failure(tmp_path, monkeypatch):
    from portfolio_app.monitoring import monitoring_store as store
    r = rule()
    store.save_rule(tmp_path, r)
    worker = store.EvaluationWriter(tmp_path)
    value = Evaluation('2026-10-09', -3., condition='triggered')
    def fail(*args):
        raise OSError('Invented write failure')
    with monkeypatch.context() as patch:
        patch.setattr(store, '_write', fail)
        with pytest.raises(OSError):
            worker.record(r, [value], now=NOW)
    assert not load_monitoring(tmp_path)[0]['events']
    assert worker.record(r, [value], now=NOW)
    assert len(load_monitoring(tmp_path)[0]['events']) == 1


def test_corrupt_monitoring_is_retained(tmp_path):
    path=tmp_path/'monitoring.json'
    path.write_text('{bad')
    with pytest.raises(DataError):load_monitoring(tmp_path)
    assert path.read_text() == '{bad'


def test_workspace_isolation_and_concurrent_writes(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    a,b=tmp_path/'a',tmp_path/'b'
    r=rule()
    save_rule(a,r);save_rule(b,r)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _:record_evaluations(a,r,[Evaluation('2026-10-09',-3.,condition='triggered')],now=NOW),range(4)))
    assert len(load_monitoring(a)[0]['events']) == 1
    assert load_monitoring(b)[0]['events'] == []


def test_monitoring_is_included_in_portable_backups_and_restore_validation(tmp_path):
    from portfolio_app.demo_data.demo import create_demo_data
    from portfolio_app.workspace.backup import create_backup, inspect_backup
    root=tmp_path/'synthetic'
    create_demo_data(root)
    save_rule(root,rule())
    record_evaluations(root,rule(),[Evaluation('2026-10-09',-3.,condition='triggered')],now=NOW)
    draft=inspect_backup(create_backup(root))
    try:
        assert 'monitoring.json' in draft.digests
    finally:
        draft.close()


@pytest.mark.parametrize('section', ['observations','events','states'])
def test_malformed_saved_evaluations_are_rejected_before_rendering(tmp_path,section):
    r=rule()
    save_rule(tmp_path,r)
    record_evaluations(tmp_path,r,[Evaluation('2026-10-09',-3.,condition='triggered')],now=NOW)
    path=tmp_path/'monitoring.json'
    raw=json.loads(path.read_text())
    if section=='states':
        raw['states'][r.id]['latest']['quality']='invented-invalid-state'
    else:
        raw[section][0]['evaluation']={}
    content=json.dumps(raw)
    path.write_text(content)
    with pytest.raises(DataError):load_monitoring(tmp_path)
    assert path.read_text()==content


def test_not_applicable_clears_episode_without_mistaking_missing_data_for_recovery(tmp_path):
    r=rule()
    save_rule(tmp_path,r)
    record_evaluations(tmp_path,r,[Evaluation('2026-10-09',60,condition='triggered')],now=NOW)
    record_evaluations(tmp_path,r,[Evaluation('2026-10-10',quality='unavailable')],now=NOW)
    assert not load_monitoring(tmp_path)[0]['events'][0]['resolved']
    record_evaluations(tmp_path,r,[Evaluation('2026-10-11',quality='not_applicable',note='No debt or backing assets.')],now=NOW)
    doc,_=load_monitoring(tmp_path)
    assert doc['states'][r.id]['condition']=='normal' and doc['events'][0]['resolved']


def test_panel_persists_displayed_notices_and_events_in_one_transaction(tmp_path):
    from unittest.mock import patch
    from portfolio_app.monitoring import monitoring_store as store

    saved = rule()
    store.save_rule(tmp_path, saved)
    warning = Evaluation('2026-10-09', -1.5, condition='approaching')
    store.record_evaluations(tmp_path, saved, [warning], now=NOW)
    snapshot = store.load_monitoring(tmp_path)[0]
    displayed = [event['id'] for event in snapshot['events']]
    # A new episode level arrives after the panel took its snapshot.
    store.record_evaluations(tmp_path, saved, [replace(warning, condition='triggered')], now=NOW)
    with patch.object(store, 'load_monitoring', wraps=store.load_monitoring) as reads, \
         patch.object(store, '_write', wraps=store._write) as writes:
        assert store.remember_notices(tmp_path, {'manual'}, opened=True,
                                      previously_seen=snapshot['notice_seen'], read_events=displayed) == {'manual'}
        assert reads.call_count == writes.call_count == 1
        store.remember_notices(tmp_path, {'manual'}, opened=True, previously_seen={'manual'})
        assert reads.call_count == writes.call_count == 1
        store.remember_notices(tmp_path, {'manual'}, opened=True, previously_seen={'manual'}, read_events=displayed)
        assert reads.call_count == 2 and writes.call_count == 1
    doc = store.load_monitoring(tmp_path)[0]
    assert doc['notice_seen'] == ['manual']
    assert [(e['read'], e['acknowledged']) for e in doc['events']] == [(True, False), (False, False)]
    assert len(doc['observations']) == 2


@pytest.mark.parametrize('token', ['NaN', 'Infinity', '-Infinity', '1e999', '-1e999'])
def test_nonfinite_nested_monitoring_inputs_rejected_while_decoding(tmp_path, token):
    r = rule()
    save_rule(tmp_path, r)
    record_evaluations(tmp_path, r, [Evaluation('2026-10-09', 1., inputs={'path': [12.375]})], now=NOW)
    path = tmp_path / 'monitoring.json'
    original = path.read_bytes()
    invalid = original.replace(b'12.375', token.encode())
    assert invalid != original
    path.write_bytes(invalid)
    with pytest.raises(DataError, match='Invalid monitoring.json'):
        load_monitoring(tmp_path)
    assert path.read_bytes() == invalid


def test_monitoring_read_preserves_numeric_inputs_without_reserializing_the_archive(tmp_path, monkeypatch):
    from hashlib import sha256
    from portfolio_app.monitoring import monitoring_store as store

    r = rule()
    save_rule(tmp_path, r)
    inputs = {'finite': [1e308, -1e-300], 'count': 2**60 + 1}
    record_evaluations(tmp_path, r, [Evaluation('2026-10-09', 1., inputs=inputs)], now=NOW)
    digest = sha256((tmp_path / 'monitoring.json').read_bytes()).hexdigest()
    def unexpected_encode(*args, **kwargs):
        pytest.fail('Reading an archive encoded the entire document again')
    monkeypatch.setattr(store.json, 'dumps', unexpected_encode)
    doc, revision = load_monitoring(tmp_path)
    assert revision == digest and doc['observations'][0]['evaluation']['inputs'] == inputs


@pytest.fixture
def pending_event_id(tmp_path):
    r = rule()
    save_rule(tmp_path, r)
    record_evaluations(tmp_path, r, [Evaluation('2026-10-09', -3., condition='triggered')], now=NOW)
    return load_monitoring(tmp_path)[0]['events'][0]['id']


@pytest.mark.parametrize('winerror', [5, 32, None, 87])
def test_monitoring_read_busy_or_denied(tmp_path, pending_event_id, monkeypatch, winerror):
    from hashlib import sha256
    from pathlib import Path
    from portfolio_app.workspace import atomic_file

    path = tmp_path / 'monitoring.json'
    read = Path.read_bytes
    document = load_monitoring(tmp_path)[0]
    document['notice_seen'].append('invented-after-edit')
    attempts, delays = [], []

    def busy(candidate):
        if candidate == path and not attempts:
            attempts.append(candidate)
            error = PermissionError(errno.EACCES, 'Synthetic access conflict')
            if winerror is not None:
                error.winerror = winerror
            raise error
        return read(candidate)

    def publish(delay):
        delays.append(delay)
        path.write_text(json.dumps(document), encoding='utf-8')

    monkeypatch.setattr(Path, 'read_bytes', busy)
    monkeypatch.setattr(atomic_file, 'sleep', publish)
    if winerror in (5, 32) or (winerror is None and sys.platform == 'win32'):
        loaded, revision = load_monitoring(tmp_path)
        assert loaded == document and revision == sha256(read(path)).hexdigest()
        assert len(delays) == 1
    else:
        with pytest.raises(DataError, match='Cannot read monitoring.json') as exc:
            load_monitoring(tmp_path)
        assert isinstance(exc.value.__cause__, PermissionError)
        assert not delays
    assert attempts == [path]


def test_failed_monitoring_read_keeps_evidence_and_cannot_acknowledge(tmp_path, pending_event_id, monkeypatch):
    from pathlib import Path
    from portfolio_app.workspace import atomic_file

    path = tmp_path / 'monitoring.json'
    original = path.read_bytes()
    read = Path.read_bytes
    delays = []

    def busy(candidate):
        if candidate == path:
            error = PermissionError(errno.EACCES, 'Synthetic access conflict')
            error.winerror = 32
            raise error
        return read(candidate)

    monkeypatch.setattr(Path, 'read_bytes', busy)
    monkeypatch.setattr(atomic_file, 'sleep', delays.append)
    with pytest.raises(DataError, match='Cannot read monitoring.json') as exc:
        mark_events(tmp_path, [pending_event_id], acknowledge=True)
    assert 'backup' not in str(exc.value) and isinstance(exc.value.__cause__, PermissionError)
    assert 0 < sum(delays) < .5 and len(delays) <= 5
    assert read(path) == original


@pytest.mark.skipif(sys.platform != 'win32', reason='requires Windows file sharing')
def test_monitoring_waits_for_a_windows_writer(tmp_path, pending_event_id, monkeypatch):
    import _winapi
    from portfolio_app.workspace import atomic_file

    path = tmp_path / 'monitoring.json'
    expected = load_monitoring(tmp_path)
    handle = _winapi.CreateFile(str(path), _winapi.GENERIC_WRITE, 0, _winapi.NULL,
                                _winapi.OPEN_EXISTING, 0, _winapi.NULL)

    def release(delay):
        nonlocal handle
        _winapi.CloseHandle(handle)
        handle = None

    try:
        with pytest.raises(PermissionError):
            path.read_bytes()
        monkeypatch.setattr(atomic_file, 'sleep', release)
        assert load_monitoring(tmp_path) == expected
        assert handle is None
    finally:
        if handle is not None:
            _winapi.CloseHandle(handle)


@pytest.mark.parametrize('winerror, transient', [(5, True), (32, True), (5, False), (None, False)])
def test_acknowledgement_replaces_busy_monitoring_file(tmp_path, pending_event_id, monkeypatch, winerror, transient):
    from pathlib import Path

    path = tmp_path / 'monitoring.json'
    original = path.read_bytes()
    attempts = []
    replace = Path.replace

    def busy(source, target):
        assert target == path
        attempts.append(source)
        if transient and len(attempts) > 1:
            return replace(source, target)
        error = PermissionError(errno.EACCES, 'Synthetic file in use')
        if winerror is not None:
            error.winerror = winerror
        raise error

    monkeypatch.setattr(Path, 'replace', busy)
    if transient:
        mark_events(tmp_path, [pending_event_id], acknowledge=True)
        event, = load_monitoring(tmp_path)[0]['events']
        assert event['id'] == pending_event_id and event['acknowledged'] and event['read']
        assert len(attempts) == 2
    else:
        with pytest.raises(PermissionError, match='Synthetic file in use'):
            mark_events(tmp_path, [pending_event_id], acknowledge=True)
        assert path.read_bytes() == original
        if winerror is None:
            assert len(attempts) == 1
        else:
            assert len(attempts) > 1
    assert len(set(attempts)) == 1
    assert not attempts[0].exists()


@pytest.mark.skipif(sys.platform != 'win32', reason='requires Windows file sharing')
def test_acknowledgement_waits_for_a_windows_reader(tmp_path, pending_event_id, monkeypatch):
    from portfolio_app.workspace import atomic_file

    with (tmp_path / 'monitoring.json').open('rb') as reader:
        # Keep a real Windows handle open until the first replace is refused.
        monkeypatch.setattr(atomic_file, 'sleep', lambda delay: reader.close())
        mark_events(tmp_path, [pending_event_id], acknowledge=True)
    event, = load_monitoring(tmp_path)[0]['events']
    assert event['id'] == pending_event_id and event['acknowledged']


def test_busy_monitoring_write_preserves_intervening_edit(tmp_path, pending_event_id, monkeypatch):
    from pathlib import Path
    from portfolio_app.workspace import atomic_file

    document, _ = load_monitoring(tmp_path)
    document['notice_seen'].append('invented-notice')
    path = tmp_path / 'monitoring.json'
    def busy(source, target):
        error = PermissionError(errno.EACCES, 'Synthetic file in use')
        error.winerror = 5
        raise error
    monkeypatch.setattr(Path, 'replace', busy)
    monkeypatch.setattr(atomic_file, 'sleep', lambda delay: path.write_text(json.dumps(document)))
    with pytest.raises(DataError, match='Monitoring changed'):
        mark_events(tmp_path, [pending_event_id], acknowledge=True)
    assert load_monitoring(tmp_path)[0] == document
