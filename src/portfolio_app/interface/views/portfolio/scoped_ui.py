"""Explicit portfolio and category planning scopes."""

from portfolio_app.interface.shared.currency_display import money, money_label
from hashlib import sha256

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.view_state import persistent_editor
from portfolio_app.portfolio.strategic import category_labels
from portfolio_app.interface.shared.planning_ui import cash_plan_summary, PLANNING_HELP, planning_positions, restriction_summary, show_plan_error
from portfolio_app.interface.views.portfolio.rebalance_ui import render_rebalancing
from portfolio_app.portfolio.rebalance_tables import allocation_table, category_budgets, position_labels
from portfolio_app.interface.views.portfolio.rebalance_results_ui import render_impact, render_summary, render_trades, show_table
from portfolio_app.portfolio.rebalancing import fixed_cash, RebalanceError
from portfolio_app.portfolio.scoped_rebalancing import portfolio_contribution, sleeve_positions


def render_scoped_rebalancing(valued, config):
    if st.session_state.get('planning_scope') == 'Within a bucket':
        st.session_state['planning_scope'] = 'Within a category'
    workflow = st.segmented_control('Planning scope', help='Choose the part of the portfolio whose targets the plan should address.', key='planning_scope',
        options=['Portfolio contribution', 'Within a category'], required=True, default='Portfolio contribution') or 'Portfolio contribution'
    if valued is None or valued.empty:
        st.info('Load positions before planning.')
        return
    total = float(valued.current_value_reporting.sum()) if valued.current_value_reporting.notna().all() else None
    if workflow == 'Within a category':
        names = category_labels(config)
        leaves = sorted(config.descendants(), key=names.get)
        if not leaves:
            st.info('This portfolio has no planning categories.')
            st.button('Set up categories', on_click=st.session_state.update,
                      kwargs={'rebalance_tabs': 'Targets', 'exposure_target_mode': 'Category targets'})
            return
        if st.session_state.get('planning_bucket') not in leaves:
            st.session_state['planning_bucket'] = leaves[0]
        selected = st.selectbox('Planning category', help='Category within which purchases and target deviations are calculated.', key='planning_bucket', options=leaves, format_func=names.get)
        if st.toggle('Plan by level', key='planning_category_by_level',
                     help='Reserve an outside contribution here, then choose which branches to distribute.'):
            _render_contribution(valued, config, selected, by_level=True)
            return
        from portfolio_app.portfolio.category_rebalancing import needs_category_planner
        if needs_category_planner(config, valued, selected):
            from portfolio_app.interface.views.portfolio.category_plan_ui import render_category_plan
            render_category_plan(valued, config, selected)
            return
        try:
            positions = sleeve_positions(valued, config, selected)
            protected = False
            node = next(b for b in config.buckets if b.id == selected)
            while True:
                protected |= node.sell_protected
                if not node.parent:
                    break
                node = next(b for b in config.buckets if b.id == node.parent)
            render_rebalancing(positions, scope=names[selected], portfolio_value=total, sell_protected=protected,
                               portfolio_positions=valued, allocation=config, target_scope=selected)
        except RebalanceError as exc:
            st.info(str(exc))
        return
    by_level = st.toggle('Plan by level', key='planning_portfolio_by_level',
                         help='Review each category budget and distribute it by targets, priority or one-time amounts.')
    _render_contribution(valued, config, '', by_level=by_level)


def _render_contribution(valued, config, root, *, by_level):
    from portfolio_app.portfolio.strategic import bucket_positions
    portfolio = valued
    valued = bucket_positions(valued, config, root) if root else valued
    if cash_plan_summary(valued, portfolio_value=portfolio.current_value_reporting.sum(skipna=False)):
        return
    st.caption('Outside contribution · Buy only' if by_level else 'Buy-only plan · Allocate new money across category targets, then among their holdings.')
    amount_col, options_col = st.columns([3, 1], vertical_alignment='bottom')
    amount = amount_col.number_input(money_label('Contribution'), help='Additional money available for purchases within the chosen planning scope.', key='planning_amount', min_value=.01, value=500., step=50.)
    original = valued
    with options_col.popover('Options', help='Configure eligible positions, purchase limits and contribution constraints.', width='stretch'):
        st.markdown('**Positions**')
        valued = planning_positions(valued, config)
        labels = position_labels(valued.loc[~fixed_cash(valued)], config)
        identity = sha256(repr(tuple(labels)).encode()).hexdigest()[:12]
        ids = st.multiselect('Positions eligible for buying', help='Limit purchase suggestions to these positions.', key=f'planning_eligible_{identity}',
                            options=list(labels), default=list(labels), format_func=labels.get)
        no_new = st.toggle('Only buy existing positions', key='planning_no_new',
                           help='Do not buy zero-quantity positions. Their targets remain unless redistribution is enabled.')
        st.markdown('**Purchase rules**')
        buy_all = st.selectbox('Selection intent', help='Choose how the selected positions participate in the contribution plan.', key='planning_intent',
                               options=['Allow skipping positions', 'Buy every selected position']) == 'Buy every selected position'
        minimum = st.number_input(money_label('Minimum purchase'), help='Minimum size of each suggested purchase; this affects which plans are feasible.', key='planning_minimum', min_value=.01, value=25.)
        max_trades = int(st.number_input('Maximum trades', help='Upper limit on the number of suggested purchases.', key=f'planning_max_trades_{len(valued)}',
                         min_value=1, max_value=max(1, len(valued)), value=max(1, len(valued))))
        fewer = not by_level and st.toggle('Compare fewer trades', key='planning_fewer')
        st.markdown('**Tolerances & caps**')
        macro_tolerance = st.number_input('Category tolerance (pp of parent)', key='planning_macro_tolerance', min_value=0., max_value=100., value=.5,
            help='A 10% target with 0.5 percentage points of tolerance has a 9.5–10.5% range.')
        position_tolerance = st.number_input('Position tolerance (pp of category)', help='Allowed deviation from a position target, measured in percentage points of its category.', key='planning_position_tolerance', min_value=0., max_value=100., value=.5)
        caps, cap_scope = {}, 'portfolio'
        if st.toggle('Temporary allocation caps', key='planning_caps_enabled'):
            cap_scope = st.selectbox('Cap denominator', help='Choose the total against which contribution caps are measured.', key='planning_cap_scope', options=['portfolio', 'bucket'],
                                     format_func=lambda value: '% of portfolio' if value == 'portfolio' else '% of category including reserved budget')
            rows = pd.DataFrame({'position_id': ids, 'Position': [labels[k] for k in ids], 'Maximum %': [float('nan')] * len(ids)})
            edited = persistent_editor(rows, disabled=['position_id', 'Position'], hide_index=True, height='content',
                key='portfolio_caps_' + sha256(repr((identity, ids)).encode()).hexdigest(),
                column_config={'position_id': None, 'Maximum %': st.column_config.NumberColumn(min_value=0., max_value=100.,
                    help='Blank means no cap. Uses final value including unallocated contribution. Limits are temporary.')})
            caps = {r.position_id: r['Maximum %'] / 100 for _, r in edited.iterrows() if pd.notna(r['Maximum %'])}
        st.caption(PLANNING_HELP)
    restriction_summary(no_new=no_new, caps=caps, selected=len(ids), maximum=max_trades)
    if valued.empty:
        st.info('All positions have zero shares. Disable target redistribution to allocate new money to them.')
        return
    fields = [c for c in ('position_id', 'id', 'name', 'ticker', 'account', 'portfolio', 'shares', 'fixed_cash', 'current_value_reporting', 'target_allocation', 'bucket_id', 'within_bucket_target') if c in valued]
    fingerprint = sha256((valued[fields].to_json(double_precision=15) + repr((config, root, amount, ids, buy_all, minimum, no_new, max_trades, macro_tolerance, position_tolerance, caps, cap_scope, fewer,
                                                         portfolio.current_value_reporting.sum(skipna=False),
                                                         st.session_state.get('ignore_empty_positions')))).encode()).hexdigest()
    options = dict(eligible_ids=ids, minimum_purchase=minimum, buy_all=buy_all, no_new_positions=no_new,
                   macro_tolerance=macro_tolerance, position_tolerance=position_tolerance,
                   max_allocations=caps, cap_scope=cap_scope)
    if by_level:
        from portfolio_app.interface.views.portfolio.level_plan_ui import render_level_plan
        render_level_plan(valued, config, root, amount, dict(options, max_trades=max_trades),
                          signature=fingerprint, portfolio=portfolio)
        return
    from portfolio_app.interface.views.onboarding.tour import demo_plan_requested
    tour_result = demo_plan_requested()
    calculate = st.button('Calculate plan', help='Calculate suggestions from the current inputs; no holdings are changed and no trades are placed.', key='planning_calculate', type='primary')
    if calculate or (tour_result and st.session_state.get('portfolio_contribution_result', (None,))[0] != fingerprint):
        st.session_state.pop('portfolio_contribution_result', None)
        try:
            plans = []
            with st.spinner('Calculating your trade plan…'):
                for limit in (range(1, max_trades + 1) if fewer else [max_trades]):
                    try:
                        plans.append(portfolio_contribution(valued, config, amount, max_trades=limit, **options))
                    except RebalanceError:
                        if limit == max_trades:
                            raise
            st.session_state['portfolio_contribution_result'] = (fingerprint, plans)
        except RebalanceError as exc:
            show_plan_error(exc, config, budget_key='planning_portfolio_by_level')
    saved = st.session_state.get('portfolio_contribution_result')
    if not saved or saved[0] != fingerprint:
        return
    plans = saved[1]
    # Mount this below the main results, but obtain the selection before rendering them.
    results = st.container(key='tour_plan_results')
    with st.expander('Plan details'):
        index = st.selectbox('Plan to inspect', help='Choose a calculated candidate plan to review.', key=f'planning_plan_{fingerprint}', options=range(len(plans)), index=len(plans)-1,
            format_func=lambda i: f'{int(plans[i].trades["Trade"].ne(0).sum())} trades · {money(plans[i].unallocated_cash)} unallocated') if len(plans) > 1 else 0
        plan = plans[index]
        positions = original.copy()
        positions['target_allocation'] = positions.position_id.map(valued.set_index('position_id').target_allocation)
        positions.loc[~positions.position_id.isin(valued.position_id), 'target_allocation'] = 0.
        table = allocation_table(positions, plan.trades, new_money=amount, config=config)
        st.markdown('**Full allocation**')
        st.caption('Percentages of portfolio. Targets use the current planning options.')
        show_table(table.sort_values('After', ascending=False, kind='stable'))
        st.markdown('**Category budgets**')
        st.caption('Reserved budgets are fixed before comparing trade counts. Purchase rules can leave part of a budget unallocated.')
        show_table(category_budgets(plan.budgets, plan.trades, original, config))
        for note in plan.priority_notes:
            st.caption(note)
    with results:
        render_summary(table, amount, plan.unallocated_cash)
        render_trades(table)
        after = original.copy()
        after['current_value_reporting'] += after.position_id.map(plan.trades.set_index('position_id')['Trade']).fillna(0.)
        render_impact(original, after, config, cash=plan.unallocated_cash, key='planning_impact_parent')
