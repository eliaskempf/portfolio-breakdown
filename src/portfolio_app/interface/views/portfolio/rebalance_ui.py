"""Interactive, read-only position plans, shared by legacy and category scopes."""

from portfolio_app.interface.shared.language import format_message, option_labels, preferences, tr
from portfolio_app.interface.shared.currency_display import money, money_label
from hashlib import sha256

import pandas as pd
import numpy as np
import streamlit as st
from portfolio_app.interface.shared.view_state import persistent_editor
from portfolio_app.interface.shared.planning_ui import cash_plan_summary, plan_message, planning_help, minimum_purchase_input, planning_positions, restriction_summary, show_plan_error
from portfolio_app.portfolio.rebalance_tables import allocation_table, position_labels
from portfolio_app.interface.shared.planning_labels import planning_category_labels, planning_position_labels, style_editor_labels
from portfolio_app.interface.views.portfolio.rebalance_results_ui import planned_range_status, render_impact, render_summary, render_trades, show_table
from portfolio_app.portfolio.rebalancing import (
    fixed_cash, RebalanceError, balanced_cash_tradeoffs, cash_tradeoffs, minimum_new_money, minimum_trades, prepare_rebalance, spread_new_money,
)

MODES = ["Fewest trades (buys and sells)", "Minimum new money (no sells)", "Allocate new money"]


def render_rebalancing(valued: pd.DataFrame | None, *, scope: str = '', portfolio_value: float | None = None,
                       sell_protected: bool = False, portfolio_positions=None, allocation=None, target_scope=None, directory=None):
    if valued is None:
        st.info(tr("A portfolio valuation is required before calculating."))
        return
    if cash_plan_summary(valued, portfolio_value=portfolio_value):
        return
    scope_label = scope
    if target_scope and allocation is not None and preferences().language != 'en':
        scope_label = planning_category_labels(allocation).get(target_scope, scope)
    original = valued
    if sell_protected:
        st.caption(tr('Sales restricted'))
    mode_col, amount_col, options_col = st.columns([3, 2, 1], vertical_alignment='bottom')
    mode = mode_col.selectbox(tr("Rebalancing mode"), MODES[:2] if target_scope else MODES, format_func=option_labels(), help=tr('Choose how purchases should move the portfolio toward its saved targets.'), key="rebalance_mode")
    new_money = amount_col.number_input(money_label(tr("New money")), help=tr("Additional cash available for this contribution plan."), min_value=0., value=500., step=100., key="rebalance_cash") if mode == MODES[2] else 0.
    with options_col.popover(tr('Trade rules'), help=tr('Configure minimum purchases, trade limits and contribution constraints.'), width='stretch'):
        st.markdown(tr('**Positions**'))
        valued = planning_positions(valued)
        no_new = st.toggle(tr("Only buy existing positions"), key="rebalance_no_new",
                           help=tr("Do not buy zero-quantity positions. Their targets remain unless redistribution is enabled."))
        distribution = "Optimize rebalancing"
        eligible_ids = None
        buy_all, prefer_fewer, minimum_purchase, extra_error = False, False, .01, 0.
        max_allocations = {}
        cap_scope = 'portfolio'
        buyable = valued.loc[~fixed_cash(valued)]
        labels = planning_position_labels(buyable)
        identity = sha256(valued[[c for c in ('position_id', 'name', 'account', 'portfolio') if c in valued]].to_json().encode()).hexdigest()[:16]
        limited = mode == MODES[2] and st.toggle(tr("Limit buys to selected positions"), help=tr('Allow purchase suggestions only for selected holdings; other targets remain in the plan.'), key="rebalance_limit_buys")
        if limited:
            eligible_ids = st.multiselect(tr("Positions eligible for buying"), list(labels), format_func=labels.get,
                                          key=f"rebalance_buy_positions_{identity}",
                                          help=tr("Unselected positions keep their targets and receive no trades."))
        st.markdown(tr('**Purchase rules**'))
        if limited:
            distribution = st.selectbox(tr("Distribution"), ["Rebalance selected positions", "Spread by target weights", "Optimize rebalancing"], format_func=option_labels(),
                key="rebalance_distribution", help=tr("Rebalance selected positions minimizes squared percentage-point gaps to exact targets. Spread by target weights divides the contribution proportionally. Optimize rebalancing minimizes deviation outside tolerance ranges."))
            if distribution == "Rebalance selected positions":
                buy_all = st.selectbox(tr("Selection intent"), ["Buy every selected position", "Allow skipping positions"], format_func=option_labels(), help=tr('Choose how the selected positions participate in the contribution plan.'),
                                       key="rebalance_buy_intent") == "Buy every selected position"
                minimum_purchase = minimum_purchase_input(directory, step=5.)
                if buy_all:
                    st.caption(format_message('Minimum contribution for this selection: {eligible_ids_count}',
                        eligible_ids_count=money(len(eligible_ids) * minimum_purchase)))
                else:
                    prefer_fewer = st.toggle(tr("Prefer fewer trades"), key="rebalance_prefer_fewer",
                        help=tr("Choose the fewest trades within your allowed extra target error, while investing as much as possible."))
                    if prefer_fewer:
                        extra_error = st.number_input(tr("Allowed extra target error (pp)"), min_value=0., value=.1, step=.05,
                            key="rebalance_extra_error", help=tr("Additional RMS target gap compared with the best plan under your trade limit. Separate from tolerance ranges."))
        spreading = distribution != "Optimize rebalancing"
        balancing = distribution == "Rebalance selected positions"
        max_trades = int(st.number_input(tr("Maximum trades"), help=tr('Upper limit on the number of suggested purchases.'), min_value=1, max_value=max(1, len(valued)),
            value=min(4, max(1, len(valued))), step=1, key=f"rebalance_max_trades_{len(valued)}")) if mode == MODES[2] and (not spreading or prefer_fewer) else len(valued)
        st.markdown(tr('**Tolerances & caps**'))
        tolerance_type = st.selectbox(tr("Tolerance type"), ["Percentage points", "Relative to target"], format_func=option_labels(), key="rebalance_tolerance_type",
            help=tr("A 10% target with ±0.5 percentage points or 5% relative tolerance has a 9.5–10.5% range. Zero targets have a zero relative range."))
        relative = tolerance_type == "Relative to target"
        tolerance = st.number_input(tr("Allowed deviation (% of target)") if relative else tr("Allowed deviation (pp)"), help=tr('Allowed distance from the target, using the unit shown in the label.'),
                                    min_value=0., max_value=100., value=5. if relative else .5, step=.1,
                                    key=f"rebalance_tolerance_{relative}")
        if balancing and st.toggle(tr("Limit allocations for this rebalance"), help=tr('Set temporary maximum allocations for this contribution plan.'), key="rebalance_limit_allocations"):
            if scope:
                cap_scope = st.selectbox(tr('Cap denominator'), ['portfolio', 'bucket'], help=tr('Choose the total against which contribution caps are measured.'), key='rebalance_cap_scope',
                                         format_func=lambda v: tr('% of portfolio') if v == 'portfolio' else tr('% of category'))
            active = valued.loc[valued.position_id.isin(eligible_ids)]
            cap_rows = active.reindex(columns=["position_id", "target_allocation"]).reset_index(drop=True)
            canonical = position_labels(buyable)
            cap_rows["Investment"] = cap_rows.position_id.map(canonical)
            cap_rows["Target %"] = cap_rows.target_allocation * 100
            cap_rows["Max allocation %"] = pd.Series([None] * len(cap_rows), dtype="float64")
            cap_key = sha256(repr((identity, tuple(active.position_id))).encode()).hexdigest()[:16]
            cap_rows = persistent_editor(cap_rows.drop(columns="target_allocation"), hide_index=True, width="stretch", height='content',
                disabled=["position_id", "Investment", "Target %"], key=f"rebalance_caps_{cap_key}",
                display_style=lambda frame: style_editor_labels(frame, 'Investment', labels),
                column_config={'Investment': tr('Investment'), "position_id": None,
                    "Target %": st.column_config.NumberColumn(format_message('Target (% of {scope})', scope=scope_label or tr('portfolio')), help=tr('Desired position share within the planning scope shown in the label.'), format="%.2f %%"),
                    "Max allocation %": st.column_config.NumberColumn(tr("Maximum allocation (%)"), min_value=0., max_value=100., step=.1, format="%.2f %%",
                        help=tr("Blank means no cap. Uses final value including unallocated contribution. Limits are temporary and reset when the selection changes."))})
            max_allocations = {row.position_id: float(row["Max allocation %"]) / 100 for _, row in cap_rows.iterrows()
                               if pd.notna(row["Max allocation %"])}
    restriction_summary(no_new=no_new, caps=max_allocations, selected=None if eligible_ids is None else len(eligible_ids),
                        maximum=max_trades if mode == MODES[2] and (not spreading or prefer_fewer) else None)
    if valued.empty:
        st.info(tr('No eligible positions. Review targets and empty-position settings.'))
        return
    try:
        problem = prepare_rebalance(valued, tolerance=tolerance, tolerance_type="relative" if relative else "pp", target_scope=target_scope)
    except RebalanceError as exc:
        show_plan_error(exc, allocation, informational=True)
        return
    fields = [column for column in ("position_id", "id", "name", "ticker", "account", "portfolio", "shares", "fixed_cash", "current_value_reporting", "target_allocation") if column in valued]
    fingerprint = sha256((valued[fields].to_json() + repr((st.session_state.get("ignore_empty_positions"), scope, portfolio_value, sell_protected, cap_scope, mode, tolerance_type, tolerance, no_new, new_money, max_trades, distribution, buy_all, minimum_purchase, prefer_fewer, extra_error, tuple(sorted(max_allocations.items())), None if eligible_ids is None else tuple(sorted(eligible_ids))))).encode()).hexdigest()
    entered_caps = max_allocations.copy()
    if scope and cap_scope == 'portfolio' and max_allocations:
        if portfolio_value is None:
            st.info(tr('Whole-portfolio caps require complete portfolio valuation; select category-relative caps instead.'))
            return
        max_allocations = {key: min(1., cap * (portfolio_value + new_money) / (problem.total + new_money)) for key, cap in max_allocations.items()}
    if st.button(tr("Calculate plan"), help=planning_help(), type="primary", key="rebalance_calculate"):
        st.session_state.pop("rebalance_result", None)
        try:
            with st.spinner(tr("Calculating your trade plan…")):
                if mode == MODES[0]:
                    plans = [minimum_trades(problem, no_new_positions=no_new,
                                            sell_allowed=np.zeros(len(problem.values), dtype=bool) if sell_protected else None)]
                elif mode == MODES[1]:
                    plans = [minimum_new_money(problem, no_new_positions=no_new)]
                elif balancing:
                    plans = balanced_cash_tradeoffs(problem, new_money, eligible_position_ids=eligible_ids,
                                                     minimum_purchase=minimum_purchase, buy_all=buy_all,
                                                     max_trades=max_trades, no_new_positions=no_new, max_allocations=max_allocations)
                    if not prefer_fewer:
                        plans = plans[-1:]
                elif spreading:
                    plans = [spread_new_money(problem, new_money, eligible_position_ids=eligible_ids,
                                               method="target", no_new_positions=no_new)]
                else:
                    bar = st.progress(0, text=tr("Comparing trade counts"))
                    try:
                        plans = cash_tradeoffs(problem, new_money, max_trades=max_trades, no_new_positions=no_new, eligible_position_ids=eligible_ids,
                                               progress=lambda done, total: bar.progress(done / total, text=format_message('Checked up to {count} trades', count=done)))
                    finally:
                        bar.empty()
            st.session_state["rebalance_result"] = (fingerprint, plans)
        except RebalanceError as exc:
            st.error(plan_message(exc))
            return
    cached = st.session_state.get("rebalance_result")
    if cached is None or cached[0] != fingerprint:
        return
    plans = cached[1]
    index = len(plans) - 1
    if prefer_fewer:
        least_cash = min(plan.unallocated_cash for plan in plans)
        best_error = min(plan.target_rms for plan in plans if plan.unallocated_cash == least_cash)
        index = next(i for i, plan in enumerate(plans) if plan.unallocated_cash == least_cash and plan.target_rms <= best_error + extra_error + 1e-10)
    results = st.container()
    with st.expander(tr('Plan details')):
        if len(plans) > 1:
            frontier = pd.DataFrame({
                "Trades": [plan.trade_count for plan in plans],
                **({"RMS target gap (pp)": [plan.target_rms for plan in plans]} if balancing else {}),
                "Unallocated cash": [plan.unallocated_cash for plan in plans],
                "Deviation outside ranges (pp)": [plan.deviation_after for plan in plans],
                "All in range after plan": [plan.within_bands for plan in plans],
            })
            show_table(frontier)
            index = st.selectbox(tr("Plan to inspect"), list(range(len(plans))), help=tr('Choose a calculated candidate plan to review.'), index=index,
                                 format_func=lambda i: format_message('{count} trades · {cash} unallocated', count=plans[i].trade_count, cash=money(plans[i].unallocated_cash)),
                                 key=f"rebalance_plan_{fingerprint}")
        plan = plans[index]
        st.metric(tr("Deviation outside ranges"), format_message('{gap:.3f} pp', gap=plan.deviation_after),
                  help=tr("Sum of the distances between projected position weights and their allowed ranges. Zero means all projected weights fall within range."))
        if balancing:
            st.metric(tr("RMS target gap"), format_message('{gap:.3f} pp', gap=plan.target_rms),
                      help=tr("Root mean squared percentage-point gap to targets. Lower is better; large gaps count more."))
        positions = original.copy()
        positions['target_allocation'] = positions.position_id.map(valued.set_index('position_id').target_allocation).where(
            positions.position_id.isin(valued.position_id), 0.)
        table = allocation_table(positions, plan.table, new_money=plan.new_money)
        for column in ('Lower %', 'Upper %'):
            table[column] = positions.position_id.map(plan.table.set_index('position_id')[column]).to_numpy()
        if entered_caps:
            table['Max allocation %'] = positions.position_id.map(entered_caps).to_numpy() * 100
        st.markdown(tr('**Full allocation**'))
        show_table(table.sort_values('After', ascending=False, kind='stable'), scope=scope_label or tr('portfolio'),
                   cap_scope='category' if cap_scope == 'bucket' else 'portfolio')
    with results:
        render_summary(table, plan.new_money, plan.unallocated_cash, minimum=mode == MODES[1])
        status = st.success if plan.within_bands else st.info
        status(planned_range_status(plan.within_bands))
        if plan.deviation_after > plan.deviation_before + 1e-5:
            st.warning(tr("This contribution increases deviation from the planning scope’s target ranges."))
        render_trades(table)
        if allocation is not None and portfolio_positions is not None:
            after = portfolio_positions.copy()
            after['current_value_reporting'] += after.position_id.map(plan.table.set_index('position_id')['Trade']).fillna(0.)
            render_impact(portfolio_positions, after, allocation, cash=plan.unallocated_cash, key='rebalance_impact_parent', scope=target_scope or '')
    return plan
