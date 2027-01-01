"""Select saved scenarios without confusing new drafts with existing names."""
import streamlit as st

from portfolio_app.interface.shared.language import control_labels, tr
from portfolio_app.interface.shared.visible_choices import choose


def scenario_choice(names, key):
    """The selected name is also the storage key, independent of display language."""
    create = ('new',)
    saved = {name: name for name in names if name != 'Default'}
    labels = control_labels({'Default': tr('Default'), create: tr('New scenario')}, saved)
    if selected := st.session_state.pop(key + '_created', None):
        st.session_state[key] = selected
        st.session_state.pop(key + '_filter', None)
        st.session_state.pop(key + '_name', None)
    options = {name: labels[name] for name in (*names, create)}
    choice = choose(tr('Saved scenario'), options, key)
    if choice != create:
        return choice
    name = st.text_input(tr('New scenario name'), key=key + '_name').strip()
    if name in names:
        st.warning(tr('That name is already saved. Select the existing scenario or enter another name.'))
        return None
    return name or None
