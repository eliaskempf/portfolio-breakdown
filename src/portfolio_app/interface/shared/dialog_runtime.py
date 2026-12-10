"""Position-dialog lifetime and refresh boundary shared by all child workflows.

The narrow Streamlit control-flow adapter is kept here: an ordinary child
``st.rerun()`` refreshes an open dialog. A combined browser interaction keeps
its requested scope so navigation and dismissal can complete. Tests cover native
dismissal, nested views and financial writes against the supported runtime.
"""
from contextlib import contextmanager
from dataclasses import replace

import streamlit as st
from streamlit.runtime.scriptrunner import RerunException
from streamlit.runtime.scriptrunner_utils.script_run_context import RunLocation, ThreadState, get_script_run_ctx

HOST = 'position_dialog_host'


def route_position_callback():
    """Replace an opener/dismiss callback's default whole-application rerun."""
    if st.session_state.get('position_dialog_host_ready'):
        route_dialog_callback(HOST)


def route_dialog_callback(host):
    if ThreadState.get().run_location == RunLocation.CALLBACK:
        st.rerun(host)


def rerun_after_dialog_edit():
    """Request the editor's redraw before Streamlit combines it with pending polls."""
    ctx = get_script_run_ctx()
    if (st.session_state.get('position_edit_dialog') and ctx and
            ThreadState.get().fragment_id in (ctx.fragment_ids_this_run or ())):
        st.rerun(scope='fragment')
    else:
        st.rerun()


def local_dialog_updates():
    # Capture the owner when the context/decorator is declared. A nested polling
    # fragment must rebuild that owner on an explicit retry so its timer and
    # closed-over download state are initialized again.
    return local_fragment_updates(dialog_only=True)


def local_fragment_updates(*, dialog_only=False):
    """Capture the owning result region before declaring its nested status fragment."""
    return _local_updates(ThreadState.get().fragment_id, dialog_only)


@contextmanager
def _local_updates(fragment, dialog_only):
    try:
        yield
    except RerunException as exc:
        request = exc.rerun_data
        # A local st.rerun() carries no widget states. If Streamlit merged a
        # browser request into it, its full redraw also owns that interaction.
        # Narrowing it to a chart can strand a tab click outside the chart.
        if (fragment and request.widget_states is None and not request.fragment_id_queue
                and (not dialog_only or st.session_state.get('position_edit_dialog'))):
            raise RerunException(replace(request, fragment_id_queue=[fragment],
                                        is_fragment_scoped_rerun=True)) from None
        raise


def render_position_modal(title, content, on_dismiss):
    """Give each opening its own native dismissal event, including same-position reopens."""
    from uuid import uuid4

    from streamlit.delta_generator_singletons import get_dg_singleton_instance
    from streamlit.elements.lib.utils import compute_and_register_element_id
    from streamlit.runtime.fragment import _fragment, _FragmentLifetime
    from streamlit.runtime.state import register_widget

    if 'position_dialog_instance' not in st.session_state:
        st.session_state['position_dialog_instance'] = uuid4().hex
    instance = st.session_state['position_dialog_instance']
    parent = get_dg_singleton_instance().event_dg
    modal = parent._dialog(title=title, width='large', dismissible=True)
    # st.dialog keys its dismissal by title. A replay of the previous
    # opening must never run the callback of a newly opened editor.
    widget_id = compute_and_register_element_id('dialog', user_key=None, key_as_main_identity=False,
                                                dg=parent, title=title, instance=instance)

    def dismiss():
        if st.session_state.get('position_dialog_instance') == instance:
            on_dismiss()

    register_widget(widget_id, deserializer=bool, serializer=bool, ctx=get_script_run_ctx(),
                    on_change_handler=dismiss, value_type='trigger_value')
    modal._current_proto.id = modal._current_proto.dialog.id = widget_id
    modal.open()
    # The native dialog's children outlive reruns of its opener fragment.
    with modal:
        _fragment(content, lifetime=_FragmentLifetime.FULL_APP_SCOPED)()


def preserve_position_dismissal():
    """Restore a client dismissal when a previously issued open arrives late."""
    instance = st.session_state['position_dialog_instance']
    guard = st.components.v2.component('portfolio_position_dismissal', js=_POSITION_DISMISSAL)
    render = st.session_state.get('position_dialog_render', 0) + 1
    st.session_state['position_dialog_render'] = render
    guard(key='position_dialog_dismissal_'+instance, data={'instance': instance, 'render': render})


_POSITION_DISMISSAL = r"""
export default function({parentElement, data: {instance, render}}) {
    const host = parentElement.getRootNode().host || parentElement;
    const modal = host.closest('[role="dialog"]');
    if (!modal) return;
    const nativeClose = () => modal.querySelector('button[aria-label="Close"],button[data-portfolio-dismiss]');
    const state = window.portfolioPositionDismissal ??= {};
    const listeners = new AbortController();
    const options = {capture:true, signal:listeners.signal};
    const restore = () => {
        // Streamlit can briefly mount the previous contents on a new open.
        // Only a later render of the dismissed opening can be stale.
        if (state.closed?.instance !== instance || render <= state.closed.render ||
            !modal.isConnected || modal.dataset.dismissedPosition === instance) return;
        const button = nativeClose();
        if (button) {
            modal.dataset.dismissedPosition = instance;
            button.click();
        }
    };
    state.restore = restore;
    if (state.closed?.instance === instance) restore();
    else {
        const observeDismissal = () => {
            requestAnimationFrame(() => {
                if (modal.isConnected && !modal.closest('[data-exiting]')) return;
                state.closed = {instance, render};
                if (state.restore !== restore) state.restore?.();
            });
        };
        document.addEventListener('click', event => {
            if (event.composedPath().includes(nativeClose())) observeDismissal();
        }, options);
        document.addEventListener('pointerup', event => {
            if (event.target === modal.closest('[data-testid="stDialog"]')) observeDismissal();
        }, options);
        document.addEventListener('keydown', event => {
            if (event.key === 'Escape') observeDismissal();
        }, options);
    }
    return () => {
        listeners.abort();
        if (state.restore === restore) state.restore = null;
    };
}
"""


def close_dialog_button(label, *, key):
    """Use native dismissal for both X and Close, without a second server roundtrip."""
    component = st.components.v2.component('portfolio_dialog_close',
        html='<button type="button"></button>',
        css='button {font:inherit;color:inherit;background:transparent;border:1px solid color-mix(in srgb,currentColor 25%,transparent);border-radius:6px;padding:.4rem .8rem;cursor:pointer;} button:focus-visible {outline:2px solid #5470c6;outline-offset:2px;}',
        js='''export default function(component) {
            const button=component.parentElement.querySelector('button');
            button.textContent=component.data;
            const close=()=>{
                let element=button;
                while(element){
                    const dialog=element.closest('[role="dialog"]');
                    if(dialog){dialog.querySelector('button[aria-label="Close"],button[data-portfolio-dismiss]')?.click();return;}
                    element=element.getRootNode().host;
                }
            };
            button.addEventListener('click',close);
            return ()=>button.removeEventListener('click',close);
        }''')
    component(key=key, data=label)
