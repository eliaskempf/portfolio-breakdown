"""Draft category rows and confirmation for first-use setup; no implicit saves."""
from portfolio_app.interface.shared.language import format_message, tr
from html import escape
import json
import math

import streamlit as st

from portfolio_app.portfolio.holdings import DataError
from portfolio_app.interface.views.onboarding.onboarding import initial_categories, save_initial_categories


CATEGORY_HELP = ('Examples: Equities, Bonds or Gold. Choose labels that fit your portfolio. '
                 'Each position can belong to one category. You can change these later in Rebalance → Targets.')
TARGET_HELP = ('Share of the whole portfolio. Leave blank if undecided; blank is not zero. '
               'Targets within a category are set separately when adding positions.')


def _rows():
    return st.session_state.setdefault('onboarding_rows', [])


def _values():
    rows = _rows()
    return [row['name'] for row in rows], [row['target'] for row in rows]


def _valid():
    try:
        initial_categories(*_values())
    except DataError:
        return False
    return True


def _complete():
    _, targets = _values()
    return (_valid() and all(value is not None for value in targets)
            and math.isclose(sum(targets), 100., abs_tol=.0001))


def _signature():
    return (st.session_state.get('onboarding_currency_value', 'EUR'), tuple((row['name'], row['target']) for row in _rows()))


def _add(index):
    name = st.session_state[f'onboarding_new_name_{index}'].strip()
    target = st.session_state[f'onboarding_new_target_{index}']
    if not name:
        st.session_state['onboarding_row_error'] = 'Enter a category name.'
        return
    if name.casefold() in {row['name'].strip().casefold() for row in _rows()}:
        st.session_state['onboarding_row_error'] = 'Use a different name for each category.'
        return
    _rows().append(dict(id=index, name=name, target=target))
    st.session_state['onboarding_next_row'] = index + 1
    st.session_state.pop('onboarding_row_error', None)


def _focus_new(index):
    # A bounded, one-shot focus adapter. Never interpolate user labels into JS.
    st.html('''<script>(() => {
      // Keep pointer help, but remove help buttons from sequential keyboard navigation.
      // Associate the same explanations with inputs for assistive technology.
      window.__categorySetupHelpObserver?.disconnect();
      const root = document.querySelector('.st-key-onboarding_new_category');
      function updateHelp() {
        root?.querySelectorAll('[data-testid="stTooltipIcon"] button').forEach(button => {
          button.tabIndex = -1;
        });
        const name = root?.querySelector('[data-testid="stTextInput"] input');
        const target = root?.querySelector('[data-testid="stNumberInput"] input');
        name?.setAttribute('aria-description', CATEGORY_DESCRIPTION);
        target?.setAttribute('aria-description', TARGET_DESCRIPTION);
      }
      updateHelp();
      if (root) {
        const observer = new MutationObserver(updateHelp);
        observer.observe(root, {childList: true, subtree: true});
        window.__categorySetupHelpObserver = observer;
      }
      const token = 'ROW_TOKEN';
      if (window.__categorySetupFocus?.token === token) return;
      window.__categorySetupFocus?.controller?.abort();
      const controller = new AbortController();
      window.__categorySetupFocus = {token, controller};
      const events = {capture: true, signal: controller.signal};
      // The dialog can focus its first control after the new row mounts.
      // Restore the row only during automatic focus placement. An interaction
      // gives the user control for the rest of this row, including future reruns.
      for (const type of ['pointerdown', 'keydown', 'beforeinput']) {
        document.addEventListener(type, () => controller.abort(), events);
      }
      document.addEventListener('focusin', event => {
        if (event.target.closest('.st-key-onboarding_currency')) requestAnimationFrame(focus);
      }, events);
      let attempts = 0;
      function focus() {
        if (controller.signal.aborted) return;
        const input = document.querySelector('.st-key-onboarding_new_name_INDEX input');
        const target = document.querySelector('.st-key-onboarding_new_target_INDEX input');
        // Streamlit can mount the two columns in different frames.
        if (input?.getClientRects().length && target?.getClientRects().length &&
            !input.disabled && !target.disabled) {
          input.focus();
          if (document.activeElement === input) return;
        }
        if (++attempts < 40) setTimeout(focus, 50);
      }
      focus();
    })();</script>'''.replace('INDEX', str(index)).replace('ROW_TOKEN',
        f"{st.session_state['onboarding_focus_session']}-{index}").replace(
            'CATEGORY_DESCRIPTION', json.dumps(tr(CATEGORY_HELP))).replace(
            'TARGET_DESCRIPTION', json.dumps(tr(TARGET_HELP))), unsafe_allow_javascript=True)


def render_category_setup(directory, snapshot, first_position):
    from uuid import uuid4
    st.session_state.setdefault('onboarding_focus_session', uuid4().hex)

    from portfolio_app.portfolio.portfolio_settings import load_settings, save_settings, REPORTING_CURRENCIES
    settings = load_settings(directory)
    st.session_state.setdefault('onboarding_currency_value', settings.reporting_currency)
    def remember_currency():
        st.session_state['onboarding_currency_value'] = st.session_state['onboarding_currency']
    def save_currency():
        save_settings(directory, st.session_state.get('onboarding_currency_value', settings.reporting_currency), settings.revision)

    def save():
        try:
            save_currency()
            save_initial_categories(directory, *_values(), snapshot.revision)
        except (DataError, OSError) as exc:
            st.error(str(exc))
        else:
            first_position()
            st.rerun()

    @st.dialog(tr('All set?'), dismissible=False)
    def review():
        rows = ''.join(f'<tr><th scope="row">{escape(row["name"])}</th>'
                       f'<td>{row["target"]:g}%</td></tr>' for row in _rows())
        st.html('<style>.category-review {width:100%;border-collapse:collapse;}'
                '.category-review th,.category-review td {padding:.5rem .25rem;'
                'border-bottom:1px solid color-mix(in srgb,currentColor 15%,transparent);}'
                '.category-review th {text-align:left;overflow-wrap:anywhere;}'
                '.category-review tbody th {font-weight:400;}'
                '.category-review td,.category-review th:last-child {text-align:right;'
                'font-variant-numeric:tabular-nums;white-space:nowrap;}'
                '</style><table class="category-review" aria-label="Category targets">'
                '<thead><tr><th scope="col">Category</th><th scope="col">Target</th></tr></thead>'
                f'<tbody>{rows}</tbody></table>')
        st.caption(format_message('Portfolio currency: {currency}',
            currency=st.session_state.get('onboarding_currency_value', settings.reporting_currency)))
        st.caption(tr('Continuing saves these categories. Your first position is saved separately.'))
        if st.button(tr('Continue to first position'), help=tr('Open the position form using the saved categories.'), type='primary', width='stretch'):
            save()
        if st.button(tr('Keep editing'), help=tr('Return to the category draft without saving it yet.'), width='stretch'):
            st.session_state['onboarding_reviewed'] = _signature()
            st.session_state['onboarding_review'] = False
            st.rerun()

    @st.dialog(tr('Set up your portfolio'), width='large', dismissible=False)
    def setup():
        st.caption(tr('1 of 2 · Categories and optional targets'))
        st.write(tr('Group your holdings into categories. Targets are optional.'))
        st.selectbox(tr('Portfolio currency'), REPORTING_CURRENCIES, index=REPORTING_CURRENCIES.index(st.session_state['onboarding_currency_value']), key='onboarding_currency', on_change=remember_currency)
        for number, row in enumerate(_rows(), 1):
            with st.container(border=True):
                name, target, remove = st.columns([3, 2, 1], vertical_alignment='bottom')
                row['name'] = name.text_input(format_message('Category {number}', number=number), help=tr('Name of this top-level allocation category.'), value=row['name'],
                    key=f"onboarding_name_{row['id']}")
                row['target'] = target.number_input(format_message('Target {number} (%)', number=number), help=tr('Target share of the portfolio in percent; all top-level category targets must sum to 100%.'), value=row['target'],
                    min_value=0., max_value=100., step=1., key=f"onboarding_target_{row['id']}")
                if remove.button(tr('Remove'), help=tr('Remove this category from the unsaved setup draft.'), key=f"onboarding_remove_{row['id']}"):
                    _rows().remove(row)
                    st.rerun()

        index = st.session_state.get('onboarding_next_row', 0)
        with st.container(border=True, key='onboarding_new_category'):
            st.markdown(tr('**Add a category**'))
            with st.form(f'onboarding_add_{index}', border=False):
                name, target = st.columns([3, 2])
                name.text_input(tr('Category name'), help=tr(CATEGORY_HELP), key=f'onboarding_new_name_{index}',
                                placeholder=tr('Choose a name'))
                target.number_input(tr('Target (%) · optional'), help=tr(TARGET_HELP), min_value=0., max_value=100., value=None,
                                    step=1., key=f'onboarding_new_target_{index}')
                added = st.form_submit_button(tr('Add category'), on_click=_add, args=(index,))
            if st.session_state.get('onboarding_row_error'):
                st.error(st.session_state['onboarding_row_error'])
        if added and st.session_state.get('onboarding_next_row', 0) != index:
            st.rerun()
        st.html('<style>.st-key-onboarding_new_category:focus-within {outline:2px solid '
                'var(--st-primary-color, #6366f1);outline-offset:2px;border-radius:0.5rem;}</style>')
        with st.expander(tr('Category and target help')):
            st.write(tr(CATEGORY_HELP))
            st.write(tr(TARGET_HELP))
        _focus_new(index)
        _, targets = _values()
        total = sum(value for value in targets if value is not None)
        if any(value is not None for value in targets):
            st.caption(format_message('Target total: {total:g}% of portfolio', total=total))
            if not _complete():
                st.caption(tr('You can finish targets later. Missing targets stay unknown; '
                           'rebalancing needs complete targets for its selected scope.'))
        else:
            st.caption(tr('No targets assumed. You can add them later in Rebalance → Targets.'))
        if _complete() and st.session_state.get('onboarding_reviewed') != _signature():
            st.session_state['onboarding_review'] = True
            st.rerun()
        proceed, skip = st.columns(2)
        if proceed.button(tr('Save categories & continue'), help=tr('Save the category hierarchy, then add your first holding.'), type='primary', width='stretch', disabled=not _rows()):
            save()
        if skip.button(tr('Skip setup'), help=tr('Continue without creating categories; they can be added later in Rebalance.'), width='stretch'):
            try:
                save_currency()
            except (DataError, OSError) as exc:
                st.error(str(exc))
                return
            st.session_state['onboarding_step'] = 'done'
            st.rerun()

    if st.session_state.get('onboarding_review'):
        review()
    else:
        setup()
