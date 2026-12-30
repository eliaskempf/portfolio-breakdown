"""One editable set of option legs. Templates supply starting values only."""

from dataclasses import dataclass, field
from uuid import uuid4

import streamlit as st

from portfolio_app.interface.shared.language import format_message, tr


@dataclass(frozen=True)
class Leg:
    quantity: int = 1
    right: str = 'call'
    strike_rank: int = 0
    # Widget identity stays with a leg when its neighbours are removed.
    id: str = field(default_factory=lambda: uuid4().hex)

    def prefix(self, key):
        return f'{key}leg_{self.id}_'


# Signed quantities, option rights and relative strike order. Never infer actual fills.
# Equal letters in the preview denote the same strike.
TEMPLATES = {
    'fly': ((1, -2, 1), (), 'ABC'),
    'calendar': ((-1, 1), (), 'AA'),
    'condor': ((1, -1, -1, 1), (), 'ABCD'),
    'iron_fly': ((1, -1, -1, 1), ('put', 'put', 'call', 'call'), 'ABBC'),
    'iron_condor': ((1, -1, -1, 1), ('put', 'put', 'call', 'call'), 'ABCD'),
    'ratio': ((1, -2), (), 'AB'),
    'straddle': ((1, 1), ('put', 'call'), 'AA'),
    'strangle': ((1, 1), ('put', 'call'), 'AB'),
    'spread': ((1, -1), (), 'AB'),
}


def template_legs(name, right='call', reverse=False):
    quantities, rights, ranks = TEMPLATES[name]
    return [
        Leg(-q if reverse else q, rights[i] if rights else right, ord(ranks[i]) - ord('A'))
        for i, q in enumerate(quantities)
    ]


def _discard_fields(key, legs):
    prefixes = tuple(leg.prefix(key) for leg in legs)
    # A dialog reattaches missing widget values from its draft at the next render.
    for state in (st.session_state, st.session_state.get('position_draft', {})):
        for name in list(state):
            if name.startswith(prefixes):
                del state[name]


def _templates(key, controls, legs):
    panel = st.popover(tr('Templates'), key=controls + 'templates', on_change='rerun')
    with panel:
        labels = {
            'fly': tr('Butterfly'),
            'calendar': tr('Calendar / diagonal'),
            'condor': tr('Condor'),
            'iron_fly': tr('Iron butterfly'),
            'iron_condor': tr('Iron condor'),
            'ratio': tr('Ratio spread'),
            'straddle': tr('Straddle'),
            'strangle': tr('Strangle'),
            'spread': tr('Vertical spread'),
        }
        name = st.selectbox(
            tr('Leg template'), sorted(labels, key=labels.get), index=None, format_func=labels.get,
            key=controls + 'preset', placeholder=tr('Choose a template'),
        )
        if name is None:
            return
        _, rights, ranks = TEMPLATES[name]
        right = 'call'
        if not rights:
            right = st.segmented_control(
                tr('Call or put'), ['call', 'put'], default='call', required=True,
                format_func=lambda value: tr('Call') if value == 'call' else tr('Put'),
                key=controls + 'kind',
            )
        reverse = st.checkbox(tr('Reverse sides'), key=controls + 'reverse')
        seeds = template_legs(name, right, reverse)
        if name == 'calendar':
            st.caption(tr('Two expiries. Use the same strike for a calendar or different strikes for a diagonal.'))
        else:
            st.caption(tr('Strikes run from low to high. Matching letters share a strike.'))
        for seed, rank in zip(seeds, ranks):
            side = tr('Buy') if seed.quantity > 0 else tr('Sell')
            kind = tr('Call') if seed.right == 'call' else tr('Put')
            st.text(f'{side} {abs(seed.quantity)} × {kind}  ·  {tr("Strike")} {rank}')

        def apply():
            _discard_fields(key, legs)
            st.session_state[key + 'legs'] = seeds
            st.session_state[key + 'individual'] = name == 'calendar'
            st.session_state[key + 'calendar'] = name == 'calendar'
            st.session_state[controls + 'templates'] = False

        st.button(tr('Replace legs'), type='primary', on_click=apply)


def leg_controls(key):
    """Keep transient button and popover state out of the saved position draft."""
    controls = key.replace('position_edit_fields_', 'position_edit_')
    if key + 'legs' not in st.session_state:
        st.session_state[key + 'legs'] = [Leg()]
    legs = st.session_state[key + 'legs']

    def add():
        st.session_state[key + 'legs'] = [*legs, Leg(strike_rank=len(legs))]
        st.session_state[key + 'calendar'] = False

    with st.container(horizontal=True, vertical_alignment='center'):
        st.button(tr('Add leg'), icon=':material/add:', disabled=len(legs) >= 24, on_click=add)
        _templates(key, controls, legs)
        individual = len(legs) > 1 and st.checkbox(tr('Different maturities'), key=key + 'individual')
    return legs, individual, individual and st.session_state.get(key + 'calendar', False)


def remove_leg(box, key, legs, index, listing, listed, individual):
    leg = legs[index]

    def remove():
        others = [row for row in legs if row.id != leg.id]
        if index == 0 and individual:
            # The first row uses the editor's shared date. Promote the next leg's own date.
            source = others[0].prefix(key)
            if listed:
                target = key + 'listed_expiry_' + listing
                st.session_state[target + '_selected'] = st.session_state.get(source + 'expiry_' + listing + '_selected')
                st.session_state[target] = None
            else:
                st.session_state[key + 'expiry'] = st.session_state.get(source + 'date')
        _discard_fields(key, [leg])
        st.session_state[key + 'legs'] = others
        st.session_state[key + 'calendar'] = False
        if len(others) == 1:
            st.session_state[key + 'individual'] = False

    box.button(format_message('Remove leg {number}', number=index + 1), type='tertiary', on_click=remove)
