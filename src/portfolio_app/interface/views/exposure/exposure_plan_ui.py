"""Hypothetical exposure trades with explicitly permitted instruments."""
from portfolio_app.interface.shared.language import format_message, tr
import streamlit as st
from portfolio_app.interface.shared.display_names import position_names
from portfolio_app.interface.shared.money import format_money
from portfolio_app.interface.shared.planning_ui import plan_preview
from portfolio_app.interface.shared.planning_labels import style_editor_labels

from portfolio_app.exposure.exposure_planning import plan_exposure
from portfolio_app.exposure.exposure_targets import load_exposure_targets
from portfolio_app.portfolio.holdings import DataError


def render_exposure_plan(directory, result, allocation, valued, *, future=None, exposure_signature):
    if allocation is None:
        st.info(tr('Save strategic categories and an exposure policy first.'))
        return
    try:
        targets, target_revision = load_exposure_targets(directory, allocation)
        if targets is None:
            raise DataError('The active exposure policy is missing. Save targets or activate capital planning.')
    except DataError as exc:
        st.error(str(exc))
        return
    st.caption(format_message('Exposure plan · {universe} universe · {multiple:g}× net equity · Gap = desired − planned',
        universe=targets.universe, multiple=targets.multiple))
    names = position_names(valued)
    if future:
        names['future:overlay'] = future.instrument + ' future'
    permitted = st.multiselect(tr('Permitted instruments'), list(names), format_func=names.get, key='planning_exposure_instruments')
    contribution = st.number_input(format_message('External contribution ({reporting_currency})', reporting_currency=result.reporting_currency), min_value=0., value=0., key='planning_exposure_contribution')
    with st.expander(tr('Funding, fees & execution constraints'), expanded=True):
        sales = st.checkbox(tr('Allow funded-asset sales'), value=False, key='planning_exposure_sales')
        fee = st.number_input(format_message('Funded trade fee per unit ({reporting_currency})',
            reporting_currency=result.reporting_currency), min_value=0., value=0., key='planning_exposure_fee')
        future_fee = collateral = funding = 0.
        margin, limit, shorts = None, 10000, False
        if 'future:overlay' in permitted:
            collateral = st.number_input(format_message('Eligible existing future collateral ({reporting_currency})',
                reporting_currency=result.reporting_currency), min_value=0., value=None, key='planning_exposure_collateral')
            funding = st.number_input(format_message('Contribution dedicated to future ({reporting_currency})',
                reporting_currency=result.reporting_currency), min_value=0., value=0., key='planning_exposure_funding')
            margin = st.number_input(format_message('Declared initial margin per contract ({reporting_currency})',
                reporting_currency=result.reporting_currency), min_value=0., value=None, key='planning_exposure_margin')
            future_fee = st.number_input(format_message('Future fee per traded contract ({reporting_currency})',
                reporting_currency=result.reporting_currency), min_value=0., value=0., key='planning_exposure_future_fee')
            limit = st.number_input(tr('Maximum absolute contracts'), min_value=0, max_value=10000, value=max(1, abs(future.contracts)), key='planning_exposure_limit')
            shorts = st.checkbox(tr('Permit short futures'), value=False, key='planning_exposure_shorts')
        st.caption(tr('Purchases use only the contribution and permitted sale proceeds. Future funding is part of that contribution; notional never consumes a cash purchase budget. '
                   'Declare eligible collateral and initial margin; no automatic transfers or broker eligibility are assumed. Funded units may be fractional; contracts are whole. Fees reduce equity.'))
    options = dict(permitted=permitted, future=future, contribution=contribution, allow_sales=sales,
                   fee_per_unit=fee, future_fee=future_fee, collateral_limit=collateral,
                   future_funding=funding, margin_per_contract=margin, max_contracts=int(limit), allow_short=shorts)
    try:
        plan = plan_preview('planning_exposure_preview', (exposure_signature, target_revision, options),
                            st.button(tr('Calculate exposure plan'), type='primary'),
                            lambda: plan_exposure(result, targets, allocation, valued, **options))
    except DataError as exc:
        st.error(str(exc))
        return
    if plan is not None:
        st.subheader(tr('Suggested exposure trades'))
        if plan.trades.empty:
            st.info(tr('No improving trades within the permitted instruments and constraints.'))
        else:
            trades = plan.trades.drop(columns='Position ID')
            st.dataframe(style_editor_labels(trades, 'Instrument', names, identities=plan.trades['Position ID']),
                         hide_index=True, width='stretch')
        st.success(format_message('Targets reached within {reporting_currency} 0.01.',
            reporting_currency=result.reporting_currency)) if plan.complete else st.warning(tr('Remaining target gaps: the permitted trades and constraints do not reach every target.'))
        gaps = plan.gaps.drop(columns=['Bucket ID', 'Owner ID', 'Position ID'], errors='ignore')
        if 'Position ID' in plan.gaps:
            gaps = style_editor_labels(gaps, 'Category', names, identities=plan.gaps['Position ID'])
        st.dataframe(gaps, hide_index=True, width='stretch')
        st.caption(format_message('Planned equity {equity} · Fees {fees} · Unallocated contribution / sale proceeds '
            '{unallocated_cash}',
            equity=format_money(plan.equity, result.reporting_currency), fees=format_money(plan.fees, result.reporting_currency), unallocated_cash=format_money(plan.unallocated_cash, result.reporting_currency)))
        if 'future:overlay' in permitted:
            st.caption(format_message('Initial margin {margin_required} · Declared collateral after fees {collateral_remaining}',
                margin_required=format_money(plan.margin_required, result.reporting_currency), collateral_remaining=format_money(plan.collateral_remaining, result.reporting_currency)))
        st.caption(tr('Preview only, at current marks. Minimizes total absolute category gaps, then turnover. Residual cash remains in net equity with zero risk-bearing exposure. No orders or funding transactions are saved.'))
