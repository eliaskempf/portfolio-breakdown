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


def _direction(name, controls):
    """The first quantity pattern is bullish for verticals and short for iron spreads."""
    if name == 'spread':
        choices = {False: tr('Bull'), True: tr('Bear')}
    elif name == 'ratio':
        choices = {False: tr('Buy 1, sell 2'), True: tr('Sell 1, buy 2')}
    else:
        iron = name in ('iron_fly', 'iron_condor')
        choices = {iron: tr('Long'), not iron: tr('Short')}
    return st.segmented_control(
        tr('Direction'), list(choices), default=False, required=True,
        format_func=choices.get, key=controls + 'direction_' + name,
    )


def _templates(key, controls, legs):
    panel = st.popover(tr('Templates'), key=controls + 'templates', on_change='rerun')
    if not panel.open:
        return
    with panel, st.container(key='option_template_panel', width=490):
        labels = {
            'spread': tr('Vertical spread'),
            'calendar': tr('Calendar / diagonal'),
            'ratio': tr('Ratio spread'),
            'straddle': tr('Straddle'),
            'strangle': tr('Strangle'),
            'iron_condor': tr('Iron condor'),
            'fly': tr('Butterfly'),
            'condor': tr('Condor'),
            'iron_fly': tr('Iron butterfly'),
        }
        name = st.pills(
            tr('Leg template'), list(labels), default='spread', required=True, format_func=labels.get,
            key=controls + 'preset', label_visibility='collapsed', wrap=True, width='stretch',
        )
        _, rights, ranks = TEMPLATES[name]
        right = 'call'
        with st.container(horizontal=True):
            reverse = _direction(name, controls)
            if not rights:
                right = st.segmented_control(
                    tr('Call or put'), ['call', 'put'], default='call', required=True,
                    format_func=lambda value: tr('Call') if value == 'call' else tr('Put'),
                    key=controls + 'kind',
                )
        seeds = template_legs(name, right, reverse)
        if name == 'calendar':
            st.caption(tr('Two expiries. Use the same strike for a calendar or different strikes for a diagonal.'))
            terms = [tr('Earlier expiry'), tr('Later expiry')]
        else:
            st.caption(tr('Strikes run from low to high. Matching letters share a strike.'))
            terms = [f'{tr("Strike")} {rank}' for rank in ranks]
        preview = []
        for seed, term in zip(seeds, terms):
            side = tr('Buy') if seed.quantity > 0 else tr('Sell')
            kind = tr('Call') if seed.right == 'call' else tr('Put')
            preview.append(f'{side} {abs(seed.quantity)} × {kind}  ·  {term}')
        st.text('\n'.join(preview))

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
