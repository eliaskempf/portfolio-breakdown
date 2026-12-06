"""Explicit portfolio and category planning scopes."""

from portfolio_app.interface.shared.currency_display import money, money_label
from hashlib import sha256

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.view_state import persistent_editor
from portfolio_app.portfolio.strategic import category_labels
from portfolio_app.interface.shared.planning_ui import contribution_submit, planning_positions, restriction_summary, show_plan_error
from portfolio_app.interface.views.portfolio.rebalance_ui import render_rebalancing
from portfolio_app.portfolio.rebalance_tables import allocation_table, category_budgets, position_labels
from portfolio_app.interface.views.portfolio.rebalance_results_ui import render_impact, render_summary, render_trades, show_table
from portfolio_app.portfolio.rebalancing import fixed_cash, RebalanceError
from portfolio_app.portfolio.scoped_rebalancing import portfolio_contribution, sleeve_positions


def contribution_destination(config):
    names = {'': 'Whole portfolio', **category_labels(config)}
    if 'planning_destination' not in st.session_state and st.session_state.get('planning_scope') in ('Within a bucket', 'Within a category'):
        st.session_state['planning_destination'] = st.session_state.get('planning_bucket', '')
    if st.session_state.get('planning_destination', '') not in names:
        st.session_state['planning_destination'] = ''
    return st.selectbox('Invest in', ['', *sorted(config.descendants(), key=names.get)],
                        format_func=names.get, key='planning_destination')


def render_scoped_rebalancing(valued, config, selected, *, purchases, accounts, current_view=None):
    if valued is None or valued.empty:
        st.info('Load positions before planning.')
        return
    objective = st.pills('Objective', ['Contribution', 'Rebalance holdings'], default='Contribution',
                         key='planning_objective', required=True, label_visibility='collapsed') if selected else 'Contribution'
    if objective == 'Rebalance holdings':
        valued = purchases
        names = category_labels(config)
        total = valued.current_value_reporting.sum() if valued.current_value_reporting.notna().all() else None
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
    def contribution():
        _render_contribution(valued, config, selected, purchase_ids=tuple(purchases.position_id), accounts=accounts)

    if current_view is None:
        contribution()
    else:
        from portfolio_app.interface.shared.overview_navigation import render_panel
        render_panel(contribution, current_view)


def _render_contribution(valued, config, root, *, purchase_ids, accounts):
    from portfolio_app.portfolio.strategic import bucket_positions
    portfolio = valued
    valued = bucket_positions(valued, config, root) if root else valued
    by_level = True
    amount_col, options_col = st.columns([3, 1], vertical_alignment='bottom')
    amount = amount_col.number_input(money_label('Contribution'), help='Additional money available for purchases within the chosen planning scope.', key='planning_amount', min_value=.01, value=500., step=50.)
    funding_control = st.empty() if accounts else None
    source = st.session_state.get('planning_funding') if accounts else None
    if source and source not in accounts:
        st.session_state.pop('planning_funding', None)
        source = None
    original = valued
    with options_col.popover('Options', help='Configure eligible positions, purchase limits and contribution constraints.', width='stretch'):
        if not root and not source and valued.position_id.isin(purchase_ids).all():
            by_level = not st.toggle('Compare complete plans', key='planning_complete_tree',
                                     help='Use the complete-tree planner to compare trade counts. All funded splits need targets or priorities.')
        st.markdown('**Positions**')
        valued = planning_positions(valued, config, purchase_ids=purchase_ids)
        labels = position_labels(valued.loc[~fixed_cash(valued) & valued.position_id.isin(purchase_ids)], config)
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
        relative = by_level and st.selectbox('Tolerance type', ['Percentage points', 'Relative to target'], key='planning_tolerance_type') == 'Relative to target'
        unit = '% of target' if relative else 'pp of parent'
        macro_tolerance = st.number_input(f'Category tolerance ({unit})', key=f'planning_macro_tolerance_{relative}', min_value=0., max_value=100., value=5. if relative else .5,
            help='Percentage of the target weight.' if relative else 'Allowed deviation in percentage points.')
        position_tolerance = st.number_input(f'Position tolerance ({unit})', help='Percentage of the target weight.' if relative else 'Allowed deviation in percentage points.', key=f'planning_position_tolerance_{relative}', min_value=0., max_value=100., value=5. if relative else .5)
        caps, cap_scope = {}, 'portfolio'
        if st.toggle('Temporary allocation caps', key='planning_caps_enabled'):
            cap_scope = st.selectbox('Cap denominator', help='Choose the total against which contribution caps are measured.', key='planning_cap_scope', options=['portfolio', 'bucket'],
                                     format_func=lambda value: '% of portfolio' if value == 'portfolio' else '% of final category capital')
            rows = pd.DataFrame({'position_id': ids, 'Position': [labels[k] for k in ids], 'Maximum %': [float('nan')] * len(ids)})
            edited = persistent_editor(rows, disabled=['position_id', 'Position'], hide_index=True, height='content',
                key='portfolio_caps_' + sha256(repr((identity, ids)).encode()).hexdigest(),
                column_config={'position_id': None, 'Maximum %': st.column_config.NumberColumn(min_value=0., max_value=100.,
                    help='Blank means no cap. Category caps use capital after proposed purchases.')})
            caps = {r.position_id: r['Maximum %'] / 100 for _, r in edited.iterrows() if pd.notna(r['Maximum %'])}
    funding_needed = bool(accounts and caps and cap_scope == 'portfolio')
    if accounts:
        funding_labels = {'': 'Outside contribution', **{pid: f'{account.name} · {account.denomination}' for pid, account in accounts.items()}}
        source = funding_control.selectbox('Funding source', list(funding_labels), format_func=funding_labels.get, key='planning_funding',
                                           index=None, placeholder='Choose funding' if funding_needed else 'Outside contribution')
    missing_funding = funding_needed and source is None
    restriction_summary(no_new=no_new, caps=caps, selected=len(ids) if len(ids) < len(labels) else None,
                        maximum=max_trades if max_trades < len(ids) else None)
    if valued.empty and not by_level:
        st.info('No eligible positions. Review targets and empty-position settings.')
        return
    fields = [c for c in ('position_id', 'id', 'name', 'ticker', 'account', 'portfolio', 'shares', 'fixed_cash', 'current_value_reporting', 'target_allocation', 'bucket_id', 'within_bucket_target') if c in valued]
    fingerprint = sha256((valued[fields].to_json(double_precision=15) + repr((config, root, amount, ids, buy_all, minimum, no_new, max_trades, macro_tolerance, position_tolerance, caps, cap_scope, fewer, relative, purchase_ids, source or None,
                                                         portfolio.current_value_reporting.sum(skipna=False),
                                                         st.session_state.get('ignore_empty_positions')))).encode()).hexdigest()
    options = dict(eligible_ids=ids, minimum_purchase=minimum, buy_all=buy_all, no_new_positions=no_new,
                   macro_tolerance=macro_tolerance, position_tolerance=position_tolerance,
                   max_allocations=caps, cap_scope=cap_scope)
    if by_level:
        from portfolio_app.interface.views.portfolio.level_plan_ui import render_level_plan
        render_level_plan(valued, config, root, amount, dict(options, max_trades=max_trades, purchase_ids=purchase_ids, funding=source or None, relative=relative),
                          signature=fingerprint, portfolio=portfolio, missing_funding=missing_funding)
        return
    from portfolio_app.interface.views.onboarding.tour import demo_plan_requested
    tour_request = demo_plan_requested() and st.session_state.get('portfolio_contribution_result', (None,))[0] != fingerprint
    calculate, finish_progress = contribution_submit(root, 'planning_calculate', disabled=missing_funding, tour_request=tour_request)
    if calculate:
        st.session_state.pop('portfolio_contribution_result', None)
        try:
            plans = []
            for limit in (range(1, max_trades + 1) if fewer else [max_trades]):
                try:
                    plans.append(portfolio_contribution(valued, config, amount, max_trades=limit, **options))
                except RebalanceError:
                    if limit == max_trades:
                        raise
            st.session_state['portfolio_contribution_result'] = (fingerprint, plans)
        except RebalanceError as exc:
            show_plan_error(exc, config)
        finally:
            finish_progress()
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
        show_table(table.sort_values('After', ascending=False, kind='stable'))
        if not plan.budgets.empty:
            st.markdown('**Category budgets**')
            show_table(category_budgets(plan.budgets, plan.trades, original, config))
        for note in plan.priority_notes:
            st.caption(note)
    with results:
        render_summary(table, amount, plan.unallocated_cash)
        render_trades(table)
        before = original.copy()
        before['within_bucket_target'] = before.position_id.map(valued.set_index('position_id').within_bucket_target)
        after = before.copy()
        after['current_value_reporting'] += after.position_id.map(plan.trades.set_index('position_id')['Trade']).fillna(0.)
        render_impact(before, after, config, cash=plan.unallocated_cash, key='planning_impact_parent')
