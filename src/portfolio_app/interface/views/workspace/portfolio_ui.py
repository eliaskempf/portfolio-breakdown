"""Selector and management dialog for personal portfolios in a managed app."""
import streamlit as st

from portfolio_app.interface.shared.language import control_labels, format_message, tr
from portfolio_app.localization import save_choice, show_demo
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.runtime.launcher import request_instance

DEMO = 'Demo portfolio'


def display_name(entry):
    return entry.name or tr('My portfolio')


def _open(action=None, key=None):
    if action:
        st.session_state['portfolio_dialog'] = (action, key)
    else:
        st.session_state.pop('portfolio_dialog', None)


def _submit(launch, chosen, action, item=None, name=None):
    payload = dict(action=action, generation=chosen.generation, key=item.key if item else None, name=name)
    result = request_instance(launch, 'manage', payload=payload)
    if not result:
        raise DataError(tr('Could not confirm the change. Reopen the selector.'))
    if result.get('error'):
        raise DataError(tr(result['error']))
    if result.get('workspace', {}).get('cleanup_pending'):
        st.session_state['portfolio_cleanup_pending'] = True
    _open()
    st.rerun()


def _selected(widget, previous, generation):
    value = st.session_state[widget]
    if value in {'create', 'manage'}:
        st.session_state[widget] = previous
        _open(value)
    elif value:
        st.session_state.active_portfolio = value
        if value != DEMO:
            st.session_state['portfolio_switch'] = (value, generation)


def selector(launch, chosen, *, demo, touring, demo_available):
    state = st.session_state
    active = chosen.active.key
    # Retire the browser widget together with its generation. A delayed value
    # for the old list must never become a switch request for the new list.
    widget = f'portfolio_picker_{chosen.generation}' if launch else 'active_portfolio'
    if request := state.pop('portfolio_switch', None):
        key, generation = request
        if key != active and generation == chosen.generation:
            item = next((p for p in chosen.entries if p.key == key and not p.archived), None)
            if item:
                try:
                    _submit(launch, chosen, 'switch', item)
                except DataError as exc:
                    st.error(str(exc))
        state.active_portfolio = active
    if state.pop('welcome_demo_requested', False):
        state.active_portfolio = DEMO
    current = state.get('active_portfolio', DEMO if demo else active)
    controls = {}
    if demo_available and (show_demo() or current == DEMO or touring):
        controls[DEMO] = tr('Demo portfolio')
    if launch:
        controls.update(create=tr('New portfolio…'), manage=tr('Manage portfolios…'))
    names = {p.key: display_name(p) for p in chosen.entries if not p.archived and (launch or p.key == active)}
    labels = control_labels(controls, names)
    choices = [active, *(key for key in names if key != active), *controls]
    if demo and DEMO in choices:
        choices.remove(DEMO)
        choices.insert(0, DEMO)
    if current not in (active, DEMO) or current not in choices:
        current = state.active_portfolio = active
    if launch and state.get(widget) != current:
        state[widget] = current
    selected = st.selectbox(tr('Portfolio workspace'), choices, format_func=labels.__getitem__,
        help=tr('Switching portfolios closes unsaved forms.'), index=0,
        key=widget, label_visibility='collapsed', width=200, disabled=touring,
        on_change=_selected, args=(widget, current, chosen.generation))
    return selected == DEMO


def _buttons(entry):
    with st.container(border=True):
        st.text(display_name(entry))
        with st.container(horizontal=True, gap='small'):
            actions = [('rename', tr('Rename')), ('duplicate', tr('Duplicate')),
                       ('archive', tr('Archive'))] if not entry.archived else [('unarchive', tr('Unarchive'))]
            removal = (('forget', tr('Remove from list')) if not entry.directory.exists()
                       else ('delete', tr('Delete')))
            for action, label in [*actions, removal]:
                st.button(label, key=f'portfolio_{action}_{entry.key}', on_click=_open,
                          args=(action, entry.key), type='tertiary')


def _list(chosen):
    for entry in chosen.entries:
        if not entry.archived:
            _buttons(entry)
    archived = [p for p in chosen.entries if p.archived]
    if archived:
        with st.expander(tr('Archived portfolios')):
            for entry in archived:
                _buttons(entry)
    st.button(tr('New portfolio…'), on_click=_open, args=('create',))
    visible = show_demo()
    value = st.checkbox(tr('Show demo portfolio in selector'), value=visible, key='portfolio_show_demo')
    if value != visible:
        try:
            save_choice('demo', 'show' if value else 'hide')
        except OSError:
            st.error(tr('Could not save this preference.'))


def render_management(launch, chosen):
    if not chosen.active:
        st.subheader(tr('No active portfolio'))
        with st.container(horizontal=True):
            st.button(tr('New portfolio…'), on_click=_open, args=('create',), type='primary')
            st.button(tr('Manage portfolios…'), on_click=_open, args=('manage',))
    if 'portfolio_dialog' not in st.session_state:
        return not chosen.active

    @st.dialog(tr('Manage portfolios'), on_dismiss=_open)
    def dialog():
        action, key = st.session_state.portfolio_dialog
        entry = next((p for p in chosen.entries if p.key == key), None)
        if action == 'manage':
            _list(chosen)
            if st.button(tr('Done')):
                _open()
                st.rerun()
            return
        title = {'create': tr('Create portfolio'), 'rename': tr('Rename'), 'duplicate': tr('Duplicate'),
                 'archive': tr('Archive'), 'unarchive': tr('Unarchive'), 'delete': tr('Delete permanently'),
                 'forget': tr('Remove from list')}
        try:
            if action in {'create', 'rename', 'duplicate'}:
                default = ''
                if entry:
                    st.text(display_name(entry))
                    default = display_name(entry) if action == 'rename' else format_message(
                        'Copy of {name}', name=display_name(entry))
                with st.form('portfolio_name_' + action + (key or '')):
                    name = st.text_input(tr('Portfolio name'), value=default, max_chars=80)
                    with st.container(horizontal=True):
                        submit = st.form_submit_button(title[action], type='primary')
                        cancel = st.form_submit_button(tr('Cancel'))
                if submit:
                    _submit(launch, chosen, action, entry, name)
            else:
                if action == 'forget':
                    st.text(display_name(entry))
                    st.caption(tr('Folder missing. Remove this entry from the list without deleting files?'))
                    st.code(str(entry.directory), language=None)
                elif action == 'delete':
                    st.text(format_message('Permanently delete “{name}”?', name=display_name(entry)))
                    st.warning(tr('Holdings, history, settings and local document backups will be permanently deleted. This cannot be undone.'))
                    st.code(str(entry.directory), language=None)
                else:
                    st.text(display_name(entry))
                    if action == 'archive':
                        st.caption(tr('Hide this portfolio from the selector and keep all its data.'))
                with st.container(horizontal=True):
                    cancel = st.button(tr('Cancel'), key='portfolio_cancel')
                    if action == 'delete':
                        st.html('''<script>document.querySelector('.st-key-portfolio_cancel button')?.focus()</script>''',
                                unsafe_allow_javascript=True)
                    if action == 'delete' and not entry.archived and st.button(tr('Archive instead')):
                        _submit(launch, chosen, 'archive', entry)
                    if st.button(title[action], type='primary'):
                        _submit(launch, chosen, action, entry, entry.name)
            if cancel:
                _open()
                st.rerun()
        except DataError as exc:
            st.error(str(exc))
    dialog()
    return True
