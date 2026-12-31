"""Visible short choices and searchable results for long lists."""
from collections import Counter
from hashlib import sha256

import streamlit as st

from portfolio_app.interface.shared.language import tr
from portfolio_app.interface.shared.source_text import literal_label


def distinct_labels(choices, *, show_key=False):
    """Reserve literal labels before disambiguating any formatted widget value."""
    counts = Counter(choices.values())
    if len(counts) == len(choices):
        return choices
    used = set(counts)
    numbers = Counter()
    result = {}
    for key, label in choices.items():
        if counts[label] == 1:
            result[key] = label
            continue
        prefix = label
        if show_key:
            detail = key[0] if isinstance(key, tuple) else key
            prefix = f"{label} · {detail if detail != '' else tr('System option')}"
        candidate = prefix
        while candidate in used:
            numbers[prefix] += 1
            candidate = f'{prefix} · {numbers[prefix]}'
        used.add(candidate)
        result[key] = candidate
    return result


def choose(label, choices, key, *, required=True, initial=None, keep_current=False, on_change=None, help=None):
    """Keep short choices visible and filter longer collections locally."""
    choices = distinct_labels(choices, show_key=True)
    visible = choices
    panel = st
    if len(choices) > 6:
        query = st.text_input(f"{tr('Search')} · {label}", key=key + '_filter').strip().casefold()
        if query:
            matches = {k for k, v in choices.items() if query in v.casefold() and (not keep_current or k != '')}
            if not matches:
                st.caption(tr('No matching rows.'))
            selected = st.session_state.get(key, initial)
            visible = {k: v for k, v in choices.items() if k in matches or keep_current and k in ('', selected)}
            if not visible:
                return None
        if len(visible) > 6:
            panel = st.container(height=216)
    keys = list(visible)
    index = keys.index(initial) if initial in visible else (0 if required else None)
    selected = panel.radio(label, keys, index=index, key=key, on_change=on_change, help=help,
                           format_func=lambda value: literal_label(visible.get(value, '')),
                           width='stretch' if keep_current else 'content',
                           horizontal=len(visible) <= (4 if keep_current else 3))
    return selected if selected in visible else None


def select_scope(label, options, key):
    """None follows all eligible holdings. An explicit empty selection stays empty."""
    options = distinct_labels(options)
    intent_key = key + '_intent'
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
                      key=key + '_select', on_click=change_all, args=(True,))
            st.button(tr('Clear matches') if query else tr('Clear selection'), type='tertiary',
                      key=key + '_clear', on_click=change_all, args=(False,))
    panel = st.container(height=176) if len(visible) > 6 else st
    panel.pills(tr(label), list(visible), selection_mode='multi', wrap=True,
                default=[v for v in visible if v in selected], key=widget,
                format_func=lambda value: literal_label(visible[value]), on_change=remember)
    return available, unavailable
