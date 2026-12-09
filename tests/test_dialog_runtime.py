"""A position chart refresh must preserve a concurrent tab click."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from streamlit.proto.WidgetStates_pb2 import WidgetStates
from streamlit.runtime.scriptrunner import RerunException
from streamlit.runtime.scriptrunner_utils.script_requests import RerunData, ScriptRequests

from portfolio_app.interface.shared import dialog_runtime


@pytest.mark.parametrize(('dialog_open', 'queue', 'expected'), [
    (True, ['position-dialog'], {'scope': 'fragment'}),
    (True, [], {}),
    (True, ['outer-host'], {}),
    (False, ['position-dialog'], {}),
])
def test_transaction_edit_requests_the_active_dialog_before_poll_coalescing(monkeypatch, dialog_open, queue, expected):
    monkeypatch.setattr(dialog_runtime.st, 'session_state', {'position_edit_dialog': dialog_open})
    monkeypatch.setattr(dialog_runtime, 'get_script_run_ctx', lambda: SimpleNamespace(fragment_ids_this_run=queue))
    monkeypatch.setattr(dialog_runtime.ThreadState, 'get', lambda: SimpleNamespace(fragment_id='position-dialog'))
    rerun = Mock()
    monkeypatch.setattr(dialog_runtime.st, 'rerun', rerun)
    dialog_runtime.rerun_after_dialog_edit()
    rerun.assert_called_once_with(**expected)


@pytest.mark.parametrize('select_transactions', [False, True])
def test_chart_redraw_preserves_pending_navigation(monkeypatch, select_transactions):
    monkeypatch.setattr(dialog_runtime.st, 'session_state', {'position_edit_dialog': True})
    requests = ScriptRequests()
    if select_transactions:
        selection = WidgetStates()
        selection.widgets.add(id='position-view').int_array_value.data.append(2)
        requests.request_rerun(RerunData(fragment_id='position-dialog', widget_states=selection))

    # A new observation triggers st.rerun() in the chart's background watcher.
    # Streamlit combines this with any queued click before the adapter sees it.
    requests.request_rerun(RerunData())
    merged = requests.on_scriptrunner_yield().rerun_data
    with pytest.raises(RerunException) as result:
        with dialog_runtime._local_updates('position-dialog', True):
            with dialog_runtime._local_updates('history-chart', True):
                raise RerunException(merged)

    redraw = result.value.rerun_data
    if select_transactions:
        assert redraw is merged
        assert redraw.fragment_id_queue == [] and redraw.widget_states == selection
    else:
        assert redraw.fragment_id_queue == ['history-chart'] and redraw.is_fragment_scoped_rerun
