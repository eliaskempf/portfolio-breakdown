"""Read-only navigation of notifications in an invented actual-account workspace."""
import pytest
from portfolio_app.ledger.account_journal import save_journal, load_journal
from test_accounts_ui import launch_actual
from test_futures_investments import grouped
from test_ui import activate, by_label


def test_data_notices_live_in_notifications_and_navigation_preserves_portfolio(tmp_path, monkeypatch):
    _, journal, _ = grouped(tmp_path)
    # Only the independent manual position can be switched to live prices.
    # The adopted account cash must not produce a second reminder.
    with (tmp_path / 'holdings.csv').open('a') as holdings:
        holdings.write('manual,Invented manual,,2,equity,equity,1,EUR,2026-01-02,Invented account,units\n')
    save_journal(tmp_path, journal, None)
    app = launch_actual(tmp_path)
    assert not app.exception
    assert by_label(app.get('button_group'), 'Allocation measure').value == 'Market exposure'
    assert not any('snapshot prices' in item.value or 'Performance coverage:' in item.value for item in app.caption)
    metric = by_label(app.metric, 'Portfolio value')
    assert not metric.proto.delta_description
    assert len(metric.proto.help) < 230
    assert 'Notifications' not in [tab.label for tab in app.tabs]
    assert app.session_state['notification_seen'][str(tmp_path.resolve())] == set()
    app.session_state['workspace_notifications'] = True
    app.run()
    assert not app.exception
    assert any('1 dated manual/snapshot prices' in item.value for item in app.markdown)
    seen = app.session_state['notification_seen'][str(tmp_path.resolve())].copy()
    assert seen
    assert app.session_state['main_tabs'] == 'Overview'
    app.session_state['workspace_notifications'] = False
    app.run()
    assert not any('manual/snapshot prices' in item.value for item in app.markdown)
    by_label(app.get('button_group'), 'Allocation measure').set_value('Capital allocation').run()
    activate(app, 'Positions')
    app.session_state['workspace_notifications'] = True
    app.run()
    assert app.session_state['main_tabs'] == 'Positions'
    assert any('manual/snapshot prices' in item.value for item in app.markdown)
    app.session_state['workspace_notifications'] = False
    activate(app, 'Overview')
    assert by_label(app.get('button_group'), 'Allocation measure').value == 'Capital allocation'
    assert not app.exception
    assert load_journal(tmp_path)[0] == journal
    assert app.session_state['notification_seen'][str(tmp_path.resolve())] == seen
    monkeypatch.setattr('portfolio_app.interface.views.funds.etf_refresh_ui.coordinator.error', lambda _: 'Invented refresh outage')
    app.run()
    assert any('min-width:15px' in item.proto.body for item in app.get('html'))
    app.session_state['workspace_notifications'] = True
    app.run()
    assert len(app.session_state['notification_seen'][str(tmp_path.resolve())]) > len(seen)
    # Provider and price notices share the same neutral card presentation.
    notices = [item for item in app.markdown if 'manual/snapshot prices' in item.value or 'ETF refresh unavailable' in item.value]
    assert len(notices) == 2
    assert not app.info
    assert not app.warning


def test_unread_lifecycle_resolution_and_new_notices():
    from portfolio_app.interface.shared.notifications_ui import unread_notifications
    assert unread_notifications(set(), set()) == (False, set())
    assert unread_notifications({'first'}, set()) == (True, set())
    assert unread_notifications({'first'}, set(), opened=True) == (False, {'first'})
    assert unread_notifications({'first'}, {'first'}) == (False, {'first'})
    assert unread_notifications({'first', 'second'}, {'first'}) == (True, {'first'})
    assert unread_notifications(set(), {'first'}) == (False, set())
    assert unread_notifications({'first'}, set()) == (True, set())


def test_refresh_notice_identity_ignores_check_time_but_tracks_changed_issue(tmp_path, monkeypatch):
    import json
    from portfolio_app.interface.views.funds.etf_refresh_ui import refresh_notices
    monkeypatch.setattr('portfolio_app.interface.views.funds.etf_refresh_ui.coordinator.error', lambda _: None)
    path = tmp_path/'.cache'/'etf-refresh'/'status.json'
    path.parent.mkdir(parents=True)
    def record(message, checked):
        path.write_text(json.dumps({'invented-fund': {'status': 'unavailable', 'error': message, 'checked_at': checked}}))
        return refresh_notices(tmp_path, [])
    before = record('Invented outage', '2026-01-01')
    assert before == record('Invented outage', '2026-01-02')
    assert before[1] != record('Different invented issue', '2026-01-02')[1]
    assert refresh_notices(tmp_path, [], demo=True) == ([], ())


@pytest.mark.parametrize('include_notices', [True, False])
def test_running_refresh_does_not_hide_notices_being_marked_seen(tmp_path, monkeypatch, include_notices):
    from streamlit.testing.v1 import AppTest
    path = tmp_path/'.cache'/'etf-refresh'/'status.json'
    path.parent.mkdir(parents=True)
    path.write_text('{"invented": {"status": "unavailable", "error": "Invented outage"}}')
    monkeypatch.setattr('portfolio_app.interface.views.funds.etf_refresh_ui.coordinator.running', lambda _: True)
    app = AppTest.from_string(f'''
from pathlib import Path
from portfolio_app.interface.views.funds.etf_refresh_ui import render_refresh_status, refresh_revision
root = Path({str(tmp_path)!r})
render_refresh_status(root, [], refresh_revision(root), include_notices={include_notices!r})
''').run()
    assert not app.exception
    assert any('Discovering and updating' in item.value for item in app.caption)
    assert any('1 ETF breakdown(s) unavailable' in item.value for item in app.caption) == include_notices


def test_header_and_monitoring_share_reads_and_observe_external_acknowledgement(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from portfolio_app.monitoring import monitoring_store as store
    from portfolio_app.monitoring.monitoring import Evaluation
    from test_monitoring import rule, NOW

    saved = rule()
    store.save_rule(tmp_path, saved)
    store.record_evaluations(tmp_path, saved, [Evaluation('2026-10-09', -5., condition='triggered')], now=NOW)
    event_id = store.load_monitoring(tmp_path)[0]['events'][0]['id']
    original = store.load_monitoring
    reads = []
    def counted(directory):
        reads.append(directory)
        return original(directory)
    monkeypatch.setattr(store, 'load_monitoring', counted)
    app = AppTest.from_string(f'''
from pathlib import Path
import streamlit as st
from portfolio_app.interface.shared.notifications_ui import _monitoring_document
from portfolio_app.interface.views.monitoring.monitoring_ui import watch_monitoring
from portfolio_app.monitoring.monitoring_store import remember_notices
root = Path({str(tmp_path)!r})
watch_monitoring(root, demo=True, evaluate_rules=False)
doc = _monitoring_document(root)
remember_notices(root, set(), previously_seen=doc['notice_seen'])
st.metric('Unread', sum(not e['read'] for e in doc['events']))
''').run()
    assert not app.exception and app.metric[0].value == '1'
    app.run()
    assert reads == [tmp_path]
    store.mark_events(tmp_path, [event_id], acknowledge=True)
    reads.clear()
    app.run()
    assert reads == [tmp_path] and app.metric[0].value == '0'


@pytest.mark.parametrize('external_edit', ['none', 'before', 'after'])
def test_overview_reuses_its_own_notification_receipts_and_observes_other_edits(tmp_path, external_edit):
    from dataclasses import replace
    from portfolio_app.interface.shared.overview_navigation import ViewSources
    from portfolio_app.monitoring import monitoring_store as store
    from test_monitoring import rule

    sources = ViewSources(tmp_path)
    other_window = ViewSources(tmp_path)

    def edit():
        store.save_rule(tmp_path, replace(rule(), enabled=False))
    if external_edit == 'before':
        edit()
    store.remember_notices(tmp_path, {'manual'}, opened=True, on_write=sources.notices_recorded)
    if external_edit == 'after':
        edit()
    assert sources.current() == (external_edit == 'none')
    assert not other_window.current()
    assert store.load_monitoring(tmp_path)[0]['notice_seen'] == ['manual']


def test_overview_detects_etf_failure_until_the_bell_has_displayed_it(tmp_path):
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_string(f"""
from pathlib import Path
from types import SimpleNamespace
import pandas as pd
import streamlit as st
from portfolio_app.funds.etf_refresh import write_json
from portfolio_app.interface.shared.notifications_ui import notification_bell
root = Path({str(tmp_path)!r})
status = SimpleNamespace(estimated_costs=0, problems=pd.DataFrame())
current = notification_bell(st.container(), root, [], pd.DataFrame(columns=['price_status']), status)
st.metric('Shown status is current', str(current()))
write_json(root/'.cache'/'etf-refresh'/'status.json', {{'synthetic': {{'status': 'failed', 'error': 'Invented failure'}}}})
st.metric('After external update', str(current()))
""").run()
    assert not app.exception and [m.value for m in app.metric] == ['True', 'False']
    app.run()
    assert not app.exception and [m.value for m in app.metric] == ['True', 'True']


def test_mounted_portfolio_inputs_expire_from_the_original_capture(tmp_path, monkeypatch):
    from portfolio_app.interface.shared import overview_navigation
    now = [0.]
    monkeypatch.setattr(overview_navigation, 'monotonic', lambda: now[0])
    sources = overview_navigation.ViewSources(tmp_path)
    now[0] = 59.9
    assert sources.current()
    now[0] = 60.
    assert not sources.current()


def test_mounted_view_reuses_loaded_fund_revision_then_checks_changes(tmp_path, monkeypatch):
    from portfolio_app.interface.shared import overview_navigation as nav, input_cache
    from test_contribution_fund_revisions import first_disclosure

    directory = tmp_path / 'etfs'
    directory.mkdir()
    fund = first_disclosure(directory)
    scans = []
    original = input_cache.fund_sources
    def counted(directory):
        scans.append(directory)
        return original(directory)
    monkeypatch.setattr(nav, 'fund_sources', counted)
    monkeypatch.setattr(input_cache, 'fund_sources', counted)
    view = nav.ViewSources(tmp_path, defer_funds=True)
    inputs = input_cache.load_inputs(tmp_path)
    assert len(inputs.funds) == 1
    view.fund_revision = input_cache.loaded_fund_sources()
    assert scans == [tmp_path]
    assert view.current()
    with fund.manifest_path.open('a') as handle:
        handle.write('\n# Edited synthetic disclosure\n')
    assert not view.current()
