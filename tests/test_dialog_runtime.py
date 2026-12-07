"""A position chart refresh must preserve a concurrent tab click."""
import pytest
from streamlit.proto.WidgetStates_pb2 import WidgetStates
from streamlit.runtime.scriptrunner import RerunException
from streamlit.runtime.scriptrunner_utils.script_requests import RerunData, ScriptRequests

from portfolio_app.interface.shared import dialog_runtime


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
