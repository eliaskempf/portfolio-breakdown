"""Selections round-trip through Streamlit's formatted option labels."""

import pytest
from streamlit.testing.v1 import AppTest


_CHOICES = {
    'a': 'Desk', 'b': 'Desk', 'c': 'Desk · a', 'd': 'Desk · a · 2',
    'e': 'Desk · 1', 'f': 'Desk · 2', 'g': 'Separate',
}


@pytest.mark.parametrize('multiple', [False, True])
def test_generated_label_cannot_shadow_a_real_choice_even_after_filtering(multiple):
    app = AppTest.from_string(f"""
import streamlit as st
from portfolio_app.interface.shared.visible_choices import choose, select_scope
choices = {_CHOICES!r}
if {multiple!r}:
    selected, _ = select_scope('Accounts', choices, 'display')
else:
    selected = choose('Broker', choices, 'display')
st.session_state.selected = selected
""").run()

    def control():
        assert not app.exception
        return app.pills[0] if multiple else app.radio[0]

    labels = control().options
    assert len(set(labels)) == len(_CHOICES)
    assert labels[2:] == list(_CHOICES.values())[2:]
    for key in ('b', 'a', 'c'):
        value = [key] if multiple else key
        control().set_value(value).run()
        assert app.session_state.selected == value

    app.text_input[0].set_value(labels[0]).run()
    assert control().options == [labels[0]]
    control().set_value(['a'] if multiple else 'a').run()
    assert app.session_state.selected == (['a', 'c'] if multiple else 'a')
    app.text_input[0].set_value('').run()
    assert control().options == labels
    assert app.session_state.selected == (['a', 'c'] if multiple else 'a')


def test_shared_tuple_prefixes_stay_distinct():
    app = AppTest.from_string("""
import streamlit as st
from portfolio_app.interface.shared.visible_choices import choose
choices = {('Index', 'EUR'): 'Fund', ('Index', 'GBP'): 'Fund', ('Other', 'GBP'): 'Fund · Index'}
st.session_state.selected = choose('Market', choices, 'market')
""").run()
    assert len(set(app.radio[0].options)) == 3
    for key in (('Index', 'GBP'), ('Index', 'EUR'), ('Other', 'GBP')):
        app.radio[0].set_value(key).run()
        assert not app.exception and app.session_state.selected == key
