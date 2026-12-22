"""Account-only exposure planner for workspaces without active cash routing."""
import streamlit as st

from portfolio_app.derivatives.account_planning import plan_account_futures
from portfolio_app.exposure.exposure_targets import load_exposure_targets
from portfolio_app.interface.shared.language import tr
from portfolio_app.interface.shared.money import format_money
from portfolio_app.interface.shared.planning_ui import plan_preview
from portfolio_app.ledger.account_journal import replay
from portfolio_app.portfolio.holdings import DataError


def render_account_plan(directory, result, allocation, valued, journal, *, exposure_signature, state=None):
    if allocation is None:
        st.info(tr('Save categories and an exposure target before planning futures trades.'))
        return
    targets, target_revision = load_exposure_targets(directory, allocation)
    if targets is None:
        st.info(tr('Save an exposure target first.'))
        return
    state = replay(journal) if state is None else state
    accounts = {a.id: a.name for a in journal.accounts}
    names = {i: f'{p.contract.product} · {p.contract.expiry} · {accounts[p.spec.account_id]}'
             for i, p in state.positions.items()}
    permitted = st.multiselect(tr('Permitted actual futures'), list(names), format_func=names.get, key='planning_actual_permitted')
    margins, fees, limits = {}, {}, {}
    for identity in permitted:
        p = state.positions[identity]
        with st.expander(names[identity], expanded=True):
            margins[identity] = st.number_input(tr('Margin per contract')+f' ({p.contract.currency})',
                                                min_value=0., value=0., key=f'planning_actual_margin_{identity}')
            fees[identity] = st.number_input(tr('Fee per contract')+f' ({p.contract.currency})',
                                             min_value=0., value=0., key=f'planning_actual_fee_{identity}')
            limits[identity] = st.number_input(tr('Maximum absolute contracts'), min_value=0, max_value=10000,
                                               value=max(1, abs(p.quantity)), key=f'planning_actual_limit_{identity}')
    short = st.checkbox(tr('Permit short positions'), key='planning_actual_short')
    options = dict(permitted=permitted, margins=margins, fees=fees, limits=limits, allow_short=short)
    try:
        plan = plan_preview('planning_actual_preview', (exposure_signature, target_revision, options),
                            st.button(tr('Calculate actual futures plan'), key='planning_actual_calculate',
                                      help=tr('Uses posted account cash after pending debits, open losses and margin. Each currency stays separate.')),
                            lambda: plan_account_futures(result, targets, allocation, valued, journal, **options))
    except DataError as exc:
        st.error(tr(str(exc)))
        return
    if plan is not None:
        st.dataframe(plan.trades, hide_index=True)
        st.dataframe(plan.gaps, hide_index=True)
        unit = result.reporting_currency
        st.caption(tr('Planned equity')+' '+format_money(plan.equity, unit)+' · '+tr('Fees')+' '+format_money(plan.fees, unit))
        if plan.complete:
            st.success(tr('Targets reached within 0.01 reporting-currency units.'))
        else:
            st.warning(tr('Whole contracts and funding limits leave target gaps.'))
