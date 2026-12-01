"""Examples for each choice in the shared Add position dialog."""
from html import escape


TYPES = {
    'Listed investment': 'Shares, ETFs, ETCs and crypto holdings tracked by ticker.',
    'Cash account': 'A cash balance, such as a checking, savings or term-deposit account.',
    'Physical asset': 'An item you own directly, such as gold coins, silver bars or collectibles.',
    'Future': 'A futures contract with an expiry date, such as an equity index future.',
}


def position_type(chooser):
    key = 'position_edit_fields_entry_kind'
    # Keep one native choice group, including its roving keyboard focus. Touch
    # and assistive-technology users can open the same examples from its label.
    control = chooser.container(key='position_type_control', gap=None, width='content')
    choice = control.segmented_control('Position type', list(TYPES), required=True,
        default='Listed investment', key=key, wrap=True,
        help='\n\n'.join(f'**{label}** — {example}' for label, example in TYPES.items()))

    # All examples share one grid cell. The longest wrapped example reserves
    # its height, so exploring another option never moves the next form field.
    scope = '.st-key-position_type_control'
    hint = '.position-type-examples'
    styles = [f'{hint} {{display:grid; contain:inline-size; font-size:.875rem; line-height:1.35}}',
              f'{hint} > span {{grid-area:1 / 1; visibility:hidden}}',
              f'@media (any-hover:none) {{{scope}:not(:has([role="radio"]:focus-visible)) {hint} {{display:none}}}}']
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
    examples = ''.join(f'<span>{escape(text)}</span>' for text in TYPES.values())
    control.html('<style>' + '\n'.join(styles) + '</style>'
                 + f'<div class="position-type-examples" aria-hidden="true">{examples}</div>')
    return choice or 'Listed investment'
