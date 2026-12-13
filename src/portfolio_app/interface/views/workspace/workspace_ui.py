"""Small application/workspace controls, separate from portfolio calculations."""
from portfolio_app.interface.shared.language import format_message, option_labels, tr
from pathlib import Path
from base64 import b64encode
import threading

import streamlit as st

from portfolio_app.settings import icon_path
from portfolio_app.interface.shared.view_state import reset_workspace


def app_header(data_dir: Path, demo_dir: Path | None, *, demo: bool, demo_seed: str | None = None, launcher_directory: Path | None = None, recovery=False):
    """Workspace selection and global actions; no persistent portfolio writes."""
    from portfolio_app.interface.views.onboarding.tour import active, demo_directory
    default_index = int(demo)
    touring = active()
    if touring:
        data_dir, demo = demo_directory(), True
    with st.container(key='app_header'):
        with st.container(horizontal=True, vertical_alignment='center', gap='small'):
            with st.container(width='stretch'):
                icon = icon_path('portfolio-breakdown.svg')
                image = f'<img alt="" src="data:image/svg+xml;base64,{b64encode(icon.read_bytes()).decode()}" />' if icon else ''
                st.html(f'<div class="app-brand">{image}<span>Breakdown</span></div>')
            if demo_dir is not None:
                choices = ['My portfolio', 'Demo portfolio']
                # Apply the welcome choice after queued timer snapshots, which
                # may still carry the previous workspace selector value.
                if st.session_state.pop('welcome_demo_requested', False):
                    st.session_state['active_portfolio'] = 'Demo portfolio'
                # The browser's initial value follows the launcher even before a rerun.
                # Keep it independent of later workspace switches and the guided tour.
                if 'active_portfolio' in st.session_state and st.session_state.active_portfolio is None:
                    st.session_state['active_portfolio'] = choices[default_index]
                workspace = st.selectbox(tr('Portfolio workspace'), choices, format_func=option_labels(), help=tr('Switch between your local portfolio and the separate demonstration workspace.'),
                    index=default_index, key='active_portfolio', label_visibility='collapsed', width=200, disabled=touring)
                demo = workspace == 'Demo portfolio'
                if demo and not touring:
                    data_dir = demo_dir
                    if demo_seed and not (data_dir / '.public-demo').is_file():
                        from portfolio_app.demo_data.public_demo import create_public_demo
                        create_public_demo(data_dir, live=demo_seed == 'live')
                context = (str(data_dir.resolve()), demo)
                if not touring and st.session_state.get('portfolio_workspace_context') != context:
                    from portfolio_app.interface.views.onboarding.tour import workspace_changed
                    workspace_changed(demo=demo)
                    reset_workspace()
                    st.session_state['portfolio_workspace_context'] = context
            offline = demo and not (data_dir / '.live-demo').exists()
            refresh = not offline and st.button(tr('Refresh prices'), help=tr('Request updated quotes and exchange rates.'),
                icon=':material/refresh:', type='tertiary')
            notifications = st.container(key='header_notifications', width=44)
            if touring:
                st.button(tr('App menu'), disabled=True, help=tr('Finish or leave the tour to use the app menu.'))
            else:
                menu = st.popover(tr('App menu'), key='app_menu')
                with menu, st.container(key='app_commands', gap=None):
                    _commands(data_dir, demo=demo, recovery=recovery, managed=launcher_directory is not None)
    if not touring and not offline:
        from portfolio_app.interface.shared.update_ui import watch_updates
        watch_updates()
    if error := st.session_state.pop('folder_open_error', None):
        st.error(error)
    return data_dir, demo, refresh, notifications


def open_menu_dialog(destination):
    st.session_state['app_menu_dialog'] = destination


def close_menu_dialog():
    st.session_state.pop('app_menu_dialog', None)


def open_directory(directory):
    from portfolio_app.runtime.desktop import open_folder
    try:
        open_folder(directory)
    except OSError as exc:
        st.session_state['folder_open_error'] = format_message('Could not open the folder: {error}', error=exc)


def _commands(directory, *, demo, recovery, managed):
    from html import escape
    from portfolio_app.runtime.documentation import guide_url
    from portfolio_app.interface.shared.language import preferences
    from portfolio_app.interface.views.onboarding.tour import request_tour
    from portfolio_app.interface.views.workspace.backup_ui import backup_controls
    from portfolio_app.interface.views.workspace.menu_interaction import menu_interaction

    st.button(tr('Settings') + '…', on_click=open_menu_dialog, args=('settings',), width='stretch')
    st.html(f'<button class="print-view" type="button">{escape(tr("Print current view"))}…</button>')
    st.divider()

    st.button(tr('Open portfolio folder'), on_click=open_directory, args=(directory,), width='stretch')
    backup_controls(demo=demo, recovery=recovery, managed=managed)
    st.divider()
    url = guide_url(language=preferences().language)
    if url:
        st.link_button(tr('User guide'), url, width='stretch')
    else:
        st.warning(tr('The guide bundled with this app is unavailable. Reinstall the complete app to restore version-matched help.'))
    st.button(tr('Take the tour'), on_click=request_tour, args=('demo' if demo else 'manual',),
              kwargs={'replay': True}, width='stretch')
    st.button(tr('About & updates') + '…', on_click=open_menu_dialog, args=('about',), width='stretch')
    if managed:
        st.divider()
        st.button(tr('Stop application') + '…', on_click=open_menu_dialog, args=('stop',), width='stretch')
    menu_interaction()


def workspace_error(error, directory, *, can_restore):
    from portfolio_app.interface.views.workspace.backup_ui import start_backup
    st.error(str(error))
    with st.container(horizontal=True):
        st.button(tr('Open portfolio folder'), key='recover_folder', on_click=open_directory, args=(directory,))
        if can_restore:
            st.button(tr('Restore backup') + '…', key='recover_backup', on_click=start_backup, args=('restore',))


def render_app_dialog(persistent, *, demo, offline, managed):
    destination = st.session_state.get('app_menu_dialog')
    if destination == 'about':
        @st.dialog(tr('About & updates'), on_dismiss=close_menu_dialog)
        def about():
            from portfolio_app.interface.shared.update_ui import render_update_settings
            render_update_settings(offline=offline, launcher_directory=persistent if managed and not demo else None)
        about()
    elif destination == 'stop' and managed:
        @st.dialog(tr('Stop application'), on_dismiss=close_menu_dialog)
        def stop():
            st.warning(tr('Stop the app for all open windows? Unsaved forms will close.'))
            with st.container(horizontal=True):
                if st.button(tr('Keep running'), key='keep_app_running'):
                    close_menu_dialog()
                    st.rerun()
                if st.button(tr('Confirm stop')):
                    from portfolio_app.runtime.launcher import stop_instance
                    st.info(tr('Stopping the local application. You can close this tab.'))
                    timer = threading.Timer(.5, stop_instance, args=(persistent,))
                    timer.daemon = True
                    timer.start()
            st.html("""<script>document.querySelector('.st-key-keep_app_running button')?.focus()</script>""",
                    unsafe_allow_javascript=True)
        stop()
    else:
        return False
    return True
