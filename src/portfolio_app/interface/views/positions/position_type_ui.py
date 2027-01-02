"""Examples for each choice in the shared Add position dialog."""
from portfolio_app.interface.shared.language import option_labels, tr
from html import escape

import streamlit as st


TYPES = {
    'Listed investment': 'Shares, ETFs, ETCs and crypto holdings tracked by ticker.',
    'Cash account': 'A cash balance, such as a checking, savings or term-deposit account.',
    'Physical asset': 'An item you own directly, such as gold coins, silver bars or collectibles.',
    'Option': 'A call, put or combination of option contracts on one underlying.',
    'Future': 'A futures contract with an expiry date, such as an equity index future.',
}


def position_type(chooser):
    key = 'position_edit_fields_entry_kind'
    # Keep one native choice group, including its roving keyboard focus. Touch
    # and assistive-technology users can open the same examples from its label.
    control = chooser.container(key='position_type_control', gap=None, width='content')
    # All examples share one grid cell. The longest wrapped example reserves
    # its height, so exploring another option never moves the next form field.
    scope = '.st-key-position_type_control'
    hint = '.position-type-examples'
    styles = [f'{scope} {{position:relative}}',
              f'{hint} {{display:grid; contain:inline-size; font-size:.875rem; line-height:1.35}}',
              f'{hint} > span {{grid-area:1 / 1; visibility:hidden}}',
              # On a pointer device the examples occupy the rest of the label row,
              # above every radio, including choices that wrap onto another line.
              f'@media (hover:hover) {{'
              f'{scope} .st-key-position_edit_fields_entry_kind, {scope} .stButtonGroup {{position:static}}'
              f'{scope} [data-testid="stWidgetLabel"] {{position:absolute; inset-block-start:0; inset-inline-start:0}}'
              f'{hint} {{padding-inline-start:6.5rem; min-height:1.75rem}}'
              # Keep the all-options help available to screen readers and show it
              # when reached by keyboard. Touch users get the native help button.
              f'{scope} .stTooltipIcon:not(:focus-within) {{position:absolute; width:1px; height:1px; '
              f'overflow:hidden; clip-path:inset(50%); pointer-events:none}}'
              f'}}',
              f'@media (hover:none) {{{scope}:not(:has([role="radio"]:focus-visible)) {hint} {{display:none}}}}']
    # Keep keyboard focus as the fallback when the pointer leaves the options
    # and their explanation. Touch devices use the native help button.
    pointer = f'{scope}:has([role="radio"]:hover, {hint} > span:hover)'
    hover_styles = [f'{pointer} {hint} > span {{visibility:hidden}}',
                    f'{pointer} {hint} > span:hover {{visibility:visible}}']
    for index in range(1, len(TYPES) + 1):
        option = f'[role="radiogroup"] > [role="radio"]:nth-child({index})'
        example = f'{hint} > :nth-child({index})'
        styles.append(f'{scope}:has(:where({option}:focus-visible)) {example} {{visibility:visible}}')
        hover_styles.append(f'{scope}:has({option}:hover) {example} {{visibility:visible}}')
    # A pointer inspecting another option takes precedence over keyboard focus.
    styles.append('@media (hover:hover) {' + '\n'.join(hover_styles) + '}')
    examples = ''.join(f'<span>{escape(tr(text))}</span>' for text in TYPES.values())
    control.html('<style>' + '\n'.join(styles) + '</style>'
                 + f'<div class="position-type-examples" aria-hidden="true">{examples}</div>')
    st.session_state.setdefault(key, 'Listed investment')
    choice = control.segmented_control(tr('Position type'), list(TYPES), format_func=option_labels(), required=True,
        key=key, wrap=True,
        help='\n\n'.join(f'**{tr(label)}** — {tr(example)}' for label, example in TYPES.items()))
    return choice or 'Listed investment'
