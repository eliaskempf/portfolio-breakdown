"""Selector and management dialog for personal portfolios in a managed app."""
from html import escape
import re

import streamlit as st

from portfolio_app.interface.shared.language import control_labels, format_message, tr
from portfolio_app.interface.shared.command_menu import command_menu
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


def _select(value, generation):
    st.session_state.active_portfolio = value
    if value != DEMO:
        st.session_state['portfolio_switch'] = (value, generation)


def _literal(label):
    # Button and popover labels accept Markdown, but portfolio names are plain text.
    return re.sub(r'([\\`*_{}\[\]()<>#+.!|~$:=-])', r'\\\1', label)


def selector(launch, chosen, *, demo, touring, demo_available):
    state = st.session_state
    active = chosen.active.key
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
        controls.update(create=tr('New portfolio'), manage=tr('Manage portfolios'))
    names = {p.key: display_name(p) for p in chosen.entries if not p.archived and (launch or p.key == active)}
    labels = control_labels(controls, names)
    choices = [active, *(key for key in names if key != active), *controls]
    if demo and DEMO in choices:
        choices.remove(DEMO)
        choices.insert(0, DEMO)
    if current not in (active, DEMO) or current not in choices:
        current = state.active_portfolio = active
    help_text = tr('Switching portfolios closes unsaved forms.')
    if not launch:
        # Standalone and recovery views have no launcher commands.
        return st.selectbox(tr('Portfolio workspace'), choices, format_func=labels.__getitem__,
            help=help_text, index=0, key='active_portfolio', label_visibility='collapsed',
            width=200, disabled=touring) == DEMO

    # Old tabs must never turn a delayed choice into a switch on a newer list.
    generation = chosen.generation
    with command_menu(_literal(labels[current]), key='portfolio_picker', width=200,
                      help=help_text, disabled=touring, wrap=False):
        for key in choices:
            if key == 'create':
                st.divider()
            if key in ('create', 'manage'):
                st.button(labels[key], key=f'portfolio_{key}_{generation}', width='stretch',
                          on_click=_open, args=(key,))
            else:
                with st.container(key='portfolio_current' if key == current else None):
                    st.button(_literal(labels[key]), key=f'portfolio_pick_{generation}_{key}',
                              width='stretch', on_click=_select, args=(key, generation))
    return current == DEMO


def _row(entry, active):
    token = 'original' if entry.key == 'My portfolio' else entry.key
    with st.container(horizontal=True, vertical_alignment='center', gap='small'):
        status = f'<span>{escape(tr("Active"))}</span>' if active else ''
        st.html(f'<div class="portfolio-name">{escape(display_name(entry))}{status}</div>')
        with command_menu(tr('Actions'), key='portfolio_actions_' + token):
            def command(action, label):
                st.button(label, key=f'portfolio_{action}_{token}', width='stretch',
                          on_click=_open, args=(action, entry.key))

            if entry.archived:
                command('unarchive', tr('Unarchive'))
            else:
                command('rename', tr('Rename'))
                command('duplicate', tr('Duplicate'))
                st.divider()
                command('archive', tr('Archive'))
            if entry.directory.exists():
                command('delete', tr('Delete'))
            else:
                command('forget', tr('Remove from list'))


def _list(chosen):
    with st.container(key='portfolio_list', gap='small'):
        with st.container(horizontal=True, vertical_alignment='center'):
            st.subheader(tr('Portfolios'), anchor=False)
            st.button(tr('New portfolio'), on_click=_open, args=('create',), icon=':material/add:')
        st.divider()
        active = chosen.active
        for entry in chosen.entries:
            if not entry.archived:
                _row(entry, entry == active)
        archived = [p for p in chosen.entries if p.archived]
        if archived:
            with st.expander(f"{tr('Archived portfolios')} ({len(archived)})"):
                for entry in archived:
                    _row(entry, False)
        if chosen.entries:
            st.divider()
    visible = show_demo()
    value = st.checkbox(tr('Show demo portfolio in selector'), value=visible, key='portfolio_show_demo')
    if value != visible:
        try:
            save_choice('demo', 'show' if value else 'hide')
        except OSError:
            st.error(tr('Could not save this preference.'))


def _focus_dialog_control(selector):
    # Streamlit can replace or disable the field during a full dialog switch.
    # Wait for the settled control and respect focus already chosen inside.
    st.html("""<script>
    (() => {
        let frame;
        const observer = new MutationObserver(schedule);
        const timeout = setTimeout(stop, 5000);
        function stop() {
            observer.disconnect();
            cancelAnimationFrame(frame);
            clearTimeout(timeout);
        }
        function schedule() {
            if (!frame) frame = requestAnimationFrame(focus);
        }
        function focus() {
            frame = null;
            const app = document.querySelector('[data-testid=stApp]');
            if (app && app.dataset.testScriptState !== 'notRunning') return;
            const field = document.querySelector('SELECTOR');
            if (field?.dataset.initialFocus) return stop();
            const dialog = field?.closest('[role=dialog]');
            if (!dialog || dialog.closest('[inert]') || field.disabled || !field.getClientRects().length) return;
            if (document.activeElement === dialog || !dialog.contains(document.activeElement)) {
                field.focus();
                if (document.activeElement !== field) return schedule();
                field.select?.();
            }
            field.dataset.initialFocus = 'true';
            stop();
        }
        observer.observe(document.body, {subtree: true, childList: true,
            attributeFilter: ['disabled', 'inert', 'data-test-script-state', 'style', 'class']});
        schedule();
    })();
    </script>""".replace('SELECTOR', selector), unsafe_allow_javascript=True)


def render_management(launch, chosen):
    if not chosen.active:
        st.subheader(tr('No active portfolio'))
        with st.container(horizontal=True):
            st.button(tr('New portfolio'), on_click=_open, args=('create',), type='primary')
            st.button(tr('Manage portfolios'), on_click=_open, args=('manage',))
    if 'portfolio_dialog' not in st.session_state:
        return not chosen.active

    action, key = st.session_state.portfolio_dialog
    headings = {'manage': tr('Manage portfolios'), 'create': tr('New portfolio'),
                'rename': tr('Rename portfolio'), 'duplicate': tr('Duplicate portfolio'),
                'archive': tr('Archive portfolio'), 'unarchive': tr('Unarchive portfolio'),
                'delete': tr('Delete portfolio'), 'forget': tr('Remove from list')}

    @st.dialog(headings[action], on_dismiss=_open)
    def dialog():
        # A dialog callback runs only its fragment. Remount to change its title.
        if (action, key) != st.session_state.portfolio_dialog:
            st.rerun()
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
                    default = display_name(entry) if action == 'rename' else format_message(
                        'Copy of {name}', name=display_name(entry))
                # A new dialog can mount before Streamlit retires the previous widget.
                token = 'original' if key == 'My portfolio' else key or ''
                name_key = f'portfolio_name_input_{action}_{chosen.generation}_{token}'
                with st.form('portfolio_name_' + action + (key or ''), border=False):
                    name = st.text_input(tr('Portfolio name'), value=default, max_chars=80, key=name_key)
                    with st.container(horizontal=True):
                        submit = st.form_submit_button(title[action], type='primary')
                        cancel = st.form_submit_button(tr('Cancel'))
                _focus_dialog_control(f'.st-key-{name_key} input')
                if submit:
                    _submit(launch, chosen, action, entry, name)
            else:
                if action == 'forget':
                    st.text(display_name(entry))
                    st.caption(tr('Folder missing. Remove this entry from the list without deleting files?'))
                    st.code(str(entry.directory), language=None)
                elif action == 'delete':
                    st.text(format_message('Permanently delete “{name}”?', name=display_name(entry)))
                    st.error(tr('Holdings, history, settings and local document backups will be permanently deleted. This cannot be undone.'))
                    st.code(str(entry.directory), language=None)
                else:
                    st.text(display_name(entry))
                    if action == 'archive':
                        st.caption(tr('Hide this portfolio from the selector and keep all its data.'))
                with st.container(horizontal=True):
                    cancel = st.button(tr('Cancel'), key='portfolio_cancel')
                    if action == 'delete' and not entry.archived and st.button(tr('Archive instead')):
                        _submit(launch, chosen, 'archive', entry)
                    if st.button(title[action], type='primary'):
                        _submit(launch, chosen, action, entry, entry.name)
                if action == 'delete':
                    _focus_dialog_control('.st-key-portfolio_cancel button')
            if cancel:
                _open()
                st.rerun()
        except DataError as exc:
            st.error(str(exc))
    dialog()
    return True
