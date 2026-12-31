"""Visible short choices and searchable results for long lists."""
from collections import Counter

import streamlit as st

from portfolio_app.interface.shared.language import tr
from portfolio_app.interface.shared.listing_picker import literal_label


def choose(label, choices, key, *, required=True, initial=None):
    """Keep short choices visible and filter longer collections locally."""
    counts = Counter(choices.values())
    if any(n > 1 for n in counts.values()):
        choices = {k: v if counts[v] == 1 else f'{v} · {k[0] if isinstance(k, tuple) else k}'
                   for k, v in choices.items()}
    visible = choices
    panel = st
    if len(choices) > 6:
        query = st.text_input(f"{tr('Search')} · {label}", key=key + '_filter').strip().casefold()
        if query:
            visible = {k: v for k, v in choices.items() if query in v.casefold()}
        if not visible:
            st.caption(tr('No matching rows.'))
            return None
        if len(visible) > 6:
            panel = st.container(height=216)
    keys = list(visible)
    index = keys.index(initial) if initial in visible else (0 if required else None)
    selected = panel.radio(label, keys, index=index, key=key,
                           format_func=lambda value: literal_label(visible.get(value, '')), horizontal=len(visible) <= 3)
    return selected if selected in visible else None
