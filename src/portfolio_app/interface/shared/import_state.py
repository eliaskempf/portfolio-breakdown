"""Session-only import drafts, independent of mounted widget lifetimes.

Only ordinary review controls use review_control. Uploads are retained as bytes;
buttons, uploader state and editor patches are never restored as widget values.
Cancel clears the current draft. Completion and workspace switching clear the import_ namespace.
"""
from portfolio_app.interface.shared.language import format_message, tr
import streamlit as st


def clear_transaction_draft():
    """Discard only the transaction review, leaving navigation and saved history intact."""
    # Remount the browser uploader so a late widget update cannot restore the discarded file.
    st.session_state['import_upload_generation'] = st.session_state.get('import_upload_generation', 0) + 1
    for key in list(st.session_state):
        if key.startswith('import_tx_'):
            del st.session_state[key]
    controls = st.session_state.get('import_controls', {})
    for key in list(controls):
        if key.startswith('import_tx_'):
            del controls[key]


def review_control(widget, *args, key, **kwargs):
    controls = st.session_state.setdefault('import_controls', {})
    if key not in st.session_state and key in controls:
        st.session_state[key] = controls[key]
    value = widget(*args, key=key, **kwargs)
    controls[key] = value
    return value


def import_files():
    if 'import_kind' in st.session_state.get('view_unmounted_inputs', ()):
        # A delayed return request can resurrect an old upload handle after
        # the browser has unmounted it. Match the empty remounted uploader;
        # otherwise its next change falsely discards the retained draft bytes.
        st.session_state.pop('import_uploads', None)

    def remember_uploads():
        st.session_state['import_files'] = [
            (upload.name, upload.getvalue()) for upload in st.session_state.get('import_uploads', [])]

    uploads = st.file_uploader(tr('Holdings files'), type=['csv', 'txt', 'tsv', 'xls', 'xlsx'],
                              accept_multiple_files=True, key='import_uploads', on_change=remember_uploads)
    if uploads:
        st.session_state['import_files'] = [(upload.name, upload.getvalue()) for upload in uploads]
    files = st.session_state.get('import_files', [])
    if files and not uploads:
        st.caption(format_message('Reviewing retained files: {names}. Upload files to replace this selection, or cancel to discard it.', names=', '.join(name for name, _ in files)))
    return files
