"""Session-only backup downloads and restore review, separate from holdings import."""
from portfolio_app.interface.shared.language import format_message, tr
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import streamlit as st

from portfolio_app.workspace.backup import (create_backup, inspect_backup, commit_restore,
                                   restore_destination, MAX_ARCHIVE)
from portfolio_app.portfolio.holdings import DataError


def clear_backup():
    draft = st.session_state.get('backup_draft')
    if draft is not None:
        draft.close()
    for key in list(st.session_state):
        if key.startswith('backup_'):
            del st.session_state[key]


def backup_controls(*, demo, recovery, managed):
    if demo:
        st.caption(tr('Backups are available in My portfolio.'))
        return

    def open_action(action):
        clear_backup()
        st.session_state['backup_action'] = action
        st.session_state['app_menu'] = False

    with st.container(horizontal=True):
        st.button(tr('Create backup'), on_click=open_action, args=('create',),
                  help=tr('Close external editors before capturing a complete workspace archive.'))
        st.button(tr('Restore backup'), on_click=open_action, args=('restore',), disabled=recovery or not managed)
    if recovery:
        st.caption(tr('Relaunch normally to restore a backup and switch workspaces.'))
    elif not managed:
        st.caption(tr('Launch with portfolio-app or the desktop shortcut to restore a backup.'))


def render_backup_dialog(directory: Path, launch: Path, generation: int) -> bool:
    action = st.session_state.get('backup_action')
    if not action:
        return False

    @st.dialog(tr('Create backup') if action == 'create' else tr('Restore backup'), width='large', on_dismiss=clear_backup)
    def dialog():
        if action == 'create':
            st.caption(tr('Includes all saved portfolio data, settings, ETF snapshots and document backups. Unsaved forms are not included.'))
            try:
                if 'backup_download' not in st.session_state:
                    with st.spinner(tr('Capturing and verifying portfolio…')):
                        st.session_state['backup_download'] = create_backup(directory)
                    st.session_state['backup_filename'] = datetime.now(timezone.utc).strftime('portfolio-%Y%m%d-%H%M%S.portfolio-backup.zip')
                st.caption(tr('This private archive is unencrypted. Store it somewhere safe.'))
            except (DataError, OSError) as exc:
                st.error(str(exc))
            with st.container(horizontal=True):
                if 'backup_download' in st.session_state:
                    st.download_button(tr('Download backup'), st.session_state['backup_download'],
                                       file_name=st.session_state['backup_filename'], mime='application/zip',
                                       type='primary', on_click='ignore')
                close = st.button(tr('Close backup'))
            if close:
                clear_backup()
                st.rerun()
            return

        draft = st.session_state.get('backup_draft')
        if draft is None:
            uploaded = st.file_uploader(tr('Portfolio backup archive'), type=['zip'], key='backup_upload', max_upload_size=MAX_ARCHIVE // 1024**2)
            st.caption(tr('Choose a complete Portfolio Breakdown backup; holdings CSV/Excel files use the separate importer.'))
            with st.container(horizontal=True):
                review = st.button(tr('Review backup'), type='primary', disabled=uploaded is None)
                cancel = st.button(tr('Cancel restore'))
            if review:
                try:
                    with st.spinner(tr('Validating backup…')):
                        draft = inspect_backup(uploaded.getvalue())
                    st.session_state['backup_draft'] = draft
                    st.session_state['backup_destination'] = str(directory.parent / ('portfolio-restored-' + uuid4().hex[:10]))
                    st.rerun()
                except (DataError, OSError) as exc:
                    st.error(str(exc))
        else:
            st.write(tr('Backup verified. Review before restoring and switching.'))
            st.write(format_message('Created: {created_at} · App: {app_version} · Archive format: {version}',
                created_at=draft.manifest['created_at'], app_version=draft.manifest['app_version'], version=draft.manifest['version']))
            summary = draft.summary
            st.write(format_message('Currency: {reporting_currency} · Positions: {positions} · Categories: {categories} · '
                'Classified instruments: {classifications} · ETF snapshots: {etf_snapshots}',
                reporting_currency=summary['reporting_currency'], positions=summary['positions'], categories=summary['categories'], classifications=summary['classifications'], etf_snapshots=summary['etf_snapshots']))
            st.caption(format_message('{files} files · {bytes:,} uncompressed bytes. Includes saved purchase costs, targets, '
                'overrides, caches and document backups.',
                files=summary['files'], bytes=summary['bytes']))
            st.write(tr('Current workspace will be preserved:'))
            st.code(str(directory), language=None)
            restored = st.session_state.get('backup_restored')
            target = st.text_input(tr('New workspace folder'), key='backup_destination', disabled=restored is not None,
                                   help=tr('A new folder on the computer running the app. Its parent must already exist.'))
            valid = True
            if restored is None:
                try:
                    restore_destination(Path(target), directory)
                except (DataError, OSError) as exc:
                    st.error(str(exc))
                    valid = False
            else:
                st.info(tr('The verified workspace has been restored. Switching did not complete; retry or keep it for later.'))
            st.caption(tr('Confirmation discards unsaved forms and switches this app. The same shortcut or launch path will reopen the restored workspace after restart.'))
            with st.container(horizontal=True):
                cancel = st.button(tr('Cancel restore'))
                restore = st.button(tr('Retry switch') if restored else tr('Restore and switch'), type='primary', disabled=not valid)
            if restore:
                try:
                    from portfolio_app.runtime.launcher import request_instance
                    # Do not create a destination if the launcher cannot own it.
                    info = request_instance(launch)
                    if not info or 'workspace' not in info:
                        raise DataError('Launch with portfolio-app or the desktop shortcut to restore and switch.')
                    already_switched = (restored is not None and
                                        info['workspace'] == dict(directory=str(restored), generation=generation + 1))
                    if info['workspace']['generation'] != generation and not already_switched:
                        raise DataError('The active portfolio changed. Cancel and review again.')
                    if restored is None:
                        with st.spinner(tr('Restoring verified workspace…')):
                            restored = commit_restore(draft, Path(target), directory)
                        st.session_state['backup_restored'] = str(restored)
                    result = request_instance(launch, 'activate', payload=dict(directory=str(restored), generation=generation, digests=draft.digests))
                    if result is None:
                        raise DataError('No activation response. The restored folder is preserved; retry switching.')
                    if result.get('error'):
                        raise DataError(result['error'])
                    clear_backup()
                    st.session_state['active_portfolio'] = 'My portfolio'
                    st.rerun()
                except (DataError, OSError) as exc:
                    st.error(str(exc))
        if cancel:
            clear_backup()
            st.rerun()
    dialog()
    return True
