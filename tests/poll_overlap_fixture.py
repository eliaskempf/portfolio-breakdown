"""Combine real Streamlit requests in a controlled order in synthetic browser tests."""


class OverlapNextSelectionWithPoll:
    """Combine the next user selection with a real timer snapshot from its browser."""

    def __init__(self, page):
        from streamlit.proto.BackMsg_pb2 import BackMsg
        from streamlit.runtime.scriptrunner_utils.script_requests import RerunData, ScriptRequests

        self.armed = False
        self.delivered = False

        def route(ws):
            server = ws.connect_to_server()
            pending = None

            def send(payload):
                nonlocal pending
                msg = BackMsg.FromString(payload)
                if self.armed and not self.delivered and msg.WhichOneof('type') == 'rerun_script':
                    request = msg.rerun_script
                    if pending is None and not request.is_auto_rerun:
                        pending = msg
                        return
                    if pending is not None and request.is_auto_rerun:
                        queue = ScriptRequests()
                        for incoming in (pending.rerun_script, request):
                            queue.request_rerun(RerunData(
                                fragment_id=incoming.fragment_id,
                                widget_states=incoming.widget_states,
                                is_auto_rerun=incoming.is_auto_rerun,
                            ))
                        merged = queue.on_scriptrunner_ready().rerun_data
                        pending.rerun_script.widget_states.CopyFrom(merged.widget_states)
                        server.send(pending.SerializeToString())
                        self.delivered = True
                server.send(payload)

            ws.on_message(send)

        page.route_web_socket('**/_stcore/stream', route)


def overlap_next_refresh(root, ready):
    """Enqueue a timer snapshot before the next programmatic fragment refresh."""
    import streamlit as st
    from streamlit.proto.WidgetStates_pb2 import WidgetStates
    from streamlit.runtime.scriptrunner_utils.script_requests import RerunData, ScriptRequests
    from streamlit.runtime.scriptrunner_utils.script_run_context import ThreadState, get_script_run_ctx

    @st.fragment
    def idle_timer():
        return ThreadState.get().fragment_id

    timer_id = idle_timer()
    if hasattr(ScriptRequests, '_original_request'):
        return
    original = ScriptRequests.request_rerun

    def request_with_timer(requests, data):
        ctx = get_script_run_ctx(suppress_warning=True)
        if (ctx and ctx.script_requests is requests and ctx.fragment_ids_this_run
                and data.widget_states is None and ready() and not (root/'overlapped').exists()):
            (root/'overlapped').touch()
            timer = RerunData(fragment_id=timer_id, is_auto_rerun=True,
                widget_states=WidgetStates(widgets=ctx.session_state.get_widget_states()))
            return requests.request_rerun_batch([timer, data])
        return original(requests, data)

    ScriptRequests._original_request = original
    ScriptRequests.request_rerun = request_with_timer


def overlap_dialog_dismissal_with_tab(root, tab):
    """Let a real tab request overtake the armed dialog dismissal on the server."""
    from threading import Event

    from streamlit.runtime.app_session import AppSession
    from portfolio_app.interface.views.positions import position_ui

    if hasattr(position_ui, '_portfolio_test_dismissal'):
        return
    position_ui._portfolio_test_dismissal = True
    entered, switched = Event(), Event()
    request_rerun = AppSession.request_rerun
    dismiss = position_ui._dismiss_dialog

    def request(session, client_state):
        result = request_rerun(session, client_state)
        if entered.is_set() and client_state and not client_state.fragment_id:
            if any(w.id.endswith('-main_tabs') and w.string_value == tab for w in client_state.widget_states.widgets):
                (root/'overlapped-dismissal').touch()
                switched.set()
        return result

    def hold_dismissal():
        if (root/'arm-dismissal').exists() and not entered.is_set():
            entered.set()
            (root/'dismissal-arrived').touch()
            switched.wait(5)
        dismiss()

    AppSession.request_rerun = request
    position_ui._dismiss_dialog = hold_dismissal


def overlap_demo_choice_with_poll(root):
    """Keep a personal-workspace poll pending before and during the demo choice."""
    from threading import Event

    import streamlit as st
    from streamlit.runtime.app_session import AppSession
    from streamlit.runtime.scriptrunner_utils.script_requests import ScriptRequests
    from streamlit.runtime.scriptrunner_utils.script_run_context import get_script_run_ctx

    if hasattr(AppSession, '_portfolio_test_demo_choice'):
        return
    AppSession._portfolio_test_demo_choice = True
    entered, timer_received = Event(), Event()
    receive = AppSession.request_rerun
    request = ScriptRequests.request_rerun

    def receive_with_poll(session, client_state):
        if (client_state and client_state.is_auto_rerun and not entered.is_set()
                and (root / 'hold-welcome-poll').exists()):
            (root / 'held-welcome-poll').touch()
            return
        result = receive(session, client_state)
        if entered.is_set() and client_state and client_state.is_auto_rerun:
            timer_received.set()
        return result

    def rerun_with_snapshot(requests, data):
        ctx = get_script_run_ctx(suppress_warning=True)
        if (ctx and ctx.script_requests is requests and ctx.fragment_ids_this_run
                and data.widget_states is None and not entered.is_set()
                and st.session_state.get('tour_request', {}).get('workspace') == 'demo'):
            entered.set()
            if timer_received.wait(5):
                (root/'overlapped-demo-choice').touch()
        return request(requests, data)

    AppSession.request_rerun = receive_with_poll
    ScriptRequests.request_rerun = rerun_with_snapshot
