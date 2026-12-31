"""Choose the recorded scope before editing hypothetical assumptions."""
import streamlit as st

from portfolio_app.derivatives.futures_valuation import summarize_freshness
from portfolio_app.derivatives.planning_contracts import bind_recorded
from portfolio_app.derivatives.strategy_cash import strategy_members
from portfolio_app.derivatives.strategy_policy import load_policy
from portfolio_app.interface.shared.background_ui import status_fragment
from portfolio_app.interface.shared.currency_display import reporting_currency
from portfolio_app.interface.shared.language import control_labels, format_message, tr
from portfolio_app.interface.shared.money import format_money
from portfolio_app.interface.shared.visible_choices import choose
from portfolio_app.interface.views.derivatives.margin_ui import _overnight, _verified
from portfolio_app.interface.views.studies.generalized_studies_ui import render_generalized_studies
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.studies.study_start import study_groups, study_start


def render_strategy_study(directory, journal, state, valued, key):
    groups = study_groups(journal, state)
    manual, example = ('manual',), ('example',)
    labels = control_labels({manual: tr('Manual contract'), example: tr('Synthetic example')},
                            {k: v[0] for k, v in groups.items()})
    options = [*groups, example, manual]
    source = key+'advanced_source'
    previous = st.session_state.get(key+'pool')
    if previous in groups:
        st.session_state[source] = previous
    left, right = st.columns([3, 1], vertical_alignment='bottom')
    with left:
        identity = choose(tr('Strategy or investment'), {k: labels[k] for k in options}, source)
    if identity is None:
        return
    unit = reporting_currency()
    if identity == example:
        st.caption(tr('Synthetic example · Invented prices, cash and margins'))
        render_generalized_studies(reporting_currency=unit, example=True)
        return

    def show_example():
        st.session_state[source] = example
        st.session_state.pop(source + '_filter', None)

    right.button(tr('Try example'), on_click=show_example, key=key+'example')
    if identity == manual:
        render_generalized_studies(directory, reporting_currency=unit)
        return

    holdings = groups[identity][1]
    try:
        policy, _ = load_policy(directory)
        reserve = bind_recorded(policy, strategy_members(journal), state).reserve(identity)
    except DataError as exc:
        st.warning(tr(str(exc)))
        reserve = None
    rows = valued.loc[valued.position_id.isin([p.spec.id for p in holdings])]
    label, detail, qualified = summarize_freshness(rows)
    if qualified:
        st.caption(label, help=detail)

    @status_fragment()
    def inputs(poll):
        book = None
        if any(_verified(p.contract) for p in holdings):
            book, pending, stale = _overnight(poll)
            if pending:
                st.caption(tr('Updating margins…'))
            if stale:
                st.caption(tr('Stale estimates') if book else tr('Margin estimates unavailable'))
                book = None
        start = study_start(journal, state, rows, identity, holdings, reserve, book)
        native = holdings[0].contract.currency
        cash = format_money(start.cash, native, missing=tr('Unavailable'))
        summary = [format_message('Cash at current marks · {cash}', cash=cash)]
        if band := start.positions[0]['band']:
            summary.append(format_message('Minimum {minimum:.1%} · Target {target:.1%}',
                                          minimum=band.minimum, target=band.target))
        st.caption(' · '.join(summary), help=tr('Allocated cash after settling open P&L at current marks and allowing for pending debits.'))
        if start.issue:
            st.caption(tr(start.issue))
        if len(holdings) > 1:
            st.dataframe([{tr('Contract'): p['name'], tr('Contracts'): p['quantity'], tr('Mark'): p['last_price'],
                           tr('Initial / contract'): p.get('initial_margin'),
                           tr('Maintenance / contract'): p.get('maintenance_margin')} for p in start.positions],
                         hide_index=True)
            st.info(tr('Single contract only. Enter its broker cash separately. Other contracts and shared cash are excluded.'))
        render_generalized_studies(directory, positions=start.positions, reporting_currency=unit)
    inputs()
