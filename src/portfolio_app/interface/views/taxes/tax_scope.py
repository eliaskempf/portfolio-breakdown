"""Keep tax scope independent of the visible search results and year."""
from hashlib import sha256

import streamlit as st

from portfolio_app.interface.shared.language import tr
from portfolio_app.interface.shared.listing_picker import literal_label


def select_scope(label, options, key):
    """None follows all eligible holdings. An explicit empty selection stays empty."""
    intent_key = 'tax_filter_intent_' + key
    intent = st.session_state.get(intent_key)
    selected = options if intent is None else intent
    available = [value for value in options if value in selected]
    unavailable = [name for value, name in selected.items() if value not in options]
    query = ''
    if len(options) > 6:
        query = st.text_input(f"{tr('Search')} · {tr(label)}", key=key + '_search').strip().casefold()
    visible = {value: name for value, name in options.items() if query in name.casefold()}
    if not visible:
        if query:
            st.caption(tr('No matching rows.'))
        return available, unavailable
    widget = key + '_' + sha256(repr(visible).encode()).hexdigest()[:16]

    def remember():
        chosen = st.session_state[widget]
        # Filtered edits affect only the matching rows. Retain the identity
        # of selected holdings outside the currently eligible year or broker.
        updated = {k: v for k, v in selected.items() if k not in visible}
        updated.update((k, visible[k]) for k in chosen)
        if updated.keys() == options.keys():
            st.session_state.pop(intent_key, None)
        else:
            st.session_state[intent_key] = updated

    def change_all(value):
        st.session_state[widget] = list(visible) if value else []
        if query:
            remember()
        elif value:
            st.session_state.pop(intent_key, None)
        else:
            st.session_state[intent_key] = {}

    if len(options) > 6:
        with st.container(horizontal=True, gap='small'):
            st.button(tr('Select matches') if query else tr('Select all'), type='tertiary',
                      key='tax_select_' + key, on_click=change_all, args=(True,))
            st.button(tr('Clear matches') if query else tr('Clear selection'), type='tertiary',
                      key='tax_clear_' + key, on_click=change_all, args=(False,))
    panel = st.container(height=176) if len(visible) > 6 else st
    panel.pills(tr(label), list(visible), selection_mode='multi', wrap=True,
                default=[v for v in visible if v in selected], key=widget,
                format_func=lambda value: literal_label(visible[value]), on_change=remember)
    return available, unavailable
