"""Category-aware planning using existing result components and source trades."""
from portfolio_app.interface.shared.language import format_message, option_labels, tr
from hashlib import sha256

import streamlit as st

from portfolio_app.portfolio.category_rebalancing import category_plan
from portfolio_app.portfolio.rebalancing import fixed_cash, RebalanceError
from portfolio_app.interface.shared.planning_labels import planning_category_labels, planning_position_labels
from portfolio_app.portfolio.strategic import bucket_positions
from portfolio_app.interface.views.portfolio.rebalance_results_ui import planned_range_status, render_summary, render_trades, render_impact, show_table
from portfolio_app.interface.views.portfolio.rebalance_ui import MODES
from portfolio_app.interface.shared.display_names import instrument_name
from portfolio_app.interface.shared.planning_ui import cash_plan_summary, plan_message, planning_inputs, planning_positions, show_plan_error


def render_category_plan(valued, config, scope):
    names = planning_category_labels(config)
    positions = bucket_positions(valued, config, scope)
    if cash_plan_summary(positions, portfolio_value=valued.current_value_reporting.sum(skipna=False)):
        return
    if positions.empty:
        st.info(tr('Add positions to this category before planning.'))
        return
    mode_col, options_col = st.columns([3, 1], vertical_alignment='bottom')
    mode = mode_col.selectbox(tr('Rebalancing mode'), MODES[:2], format_func=option_labels(), key='rebalance_category_rebalance_mode')
    kind = 'fewest' if mode == MODES[0] else 'minimum'
    positions, options = _rebalance_options(positions, config, scope, kind, options_col)
    if positions.empty:
        return
    fingerprint = sha256((repr((config, scope, options))+planning_inputs(positions)).encode()).hexdigest()
    if st.button(tr('Calculate plan'), type='primary', key='rebalance_category_calculate'):
        st.session_state.pop('rebalance_category_rebalance_result', None)
        try:
            with st.spinner(tr('Calculating your trade plan…')):
                plan = category_plan(positions, config, scope, **options)
            st.session_state['rebalance_category_rebalance_result'] = (fingerprint, plan)
        except RebalanceError as exc:
            show_plan_error(exc, config)
    cached = st.session_state.get('rebalance_category_rebalance_result')
    if cached is None or cached[0] != fingerprint:
        return
    plan = cached[1]
    labels = {row.position_id: instrument_name(row) for row in positions.itertuples()}
    table = plan.table.assign(name=plan.table.position_id.map(labels)).rename(columns={'name':'Investment', 'account':'Account'}).drop(columns=['position_id','id','ticker','portfolio'], errors='ignore')
    render_summary(table, plan.new_money, plan.unallocated_cash, minimum=kind == 'minimum')
    st.caption(planned_range_status(plan.within_bands))
    render_trades(table)
    after = valued.copy()
    after['current_value_reporting'] += after.position_id.map(plan.table.set_index('position_id').Trade).fillna(0.)
    render_impact(valued, after, config, cash=plan.unallocated_cash, key='rebalance_category_plan_impact', scope=scope)
    with st.expander(tr('Plan details')):
        st.metric(tr('Deviation outside ranges'), format_message('{gap:.3f} pp', gap=plan.deviation_after))
        show_table(table, scope=names[scope])
        for note in plan.priority_notes:
            st.caption(plan_message(note))


def _rebalance_options(positions, config, scope, kind, options_col):
    with options_col.popover(tr('Options'), width='stretch'):
        positions = planning_positions(positions, config)
        if positions.empty:
            st.info(tr('No eligible positions. Review targets, buy priorities and empty-position settings.'))
            return positions, {}
        can_buy = ~fixed_cash(positions)
        labels = planning_position_labels(positions.loc[can_buy], config)
        eligible = st.multiselect(tr('Positions eligible for buying'), list(labels), default=list(labels), format_func=labels.get,
                                 key=f'rebalance_category_buy_{scope}_{tuple(labels)}')
        no_new = st.toggle(tr('Only buy existing positions'), key='rebalance_category_no_new')
        maximum = int(st.number_input(tr('Maximum trades'), min_value=1, max_value=len(positions), value=len(positions), key=f'rebalance_category_trades_{len(positions)}'))
        relative = st.selectbox(tr('Tolerance type'), ['Percentage points', 'Relative to target'], format_func=option_labels(), key='rebalance_category_tolerance_type') == 'Relative to target'
        unit = tr('% of target') if relative else tr('pp of parent')
        category_tolerance = st.number_input(format_message('Category tolerance ({unit})', unit=unit), min_value=0., max_value=100., value=5. if relative else .5, key=f'rebalance_category_tolerance_{relative}')
        position_tolerance = st.number_input(format_message('Position tolerance ({unit})', unit=unit), min_value=0., max_value=100., value=5. if relative else .5, key=f'rebalance_category_position_tolerance_{relative}')
    return positions, dict(mode=kind, category_tolerance=category_tolerance, position_tolerance=position_tolerance,
                           relative=relative, eligible_ids=eligible, no_new_positions=no_new, max_trades=maximum)
