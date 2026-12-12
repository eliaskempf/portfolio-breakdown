"""Explicit portfolio and category planning scopes."""

from portfolio_app.interface.shared.language import control_labels, format_message, option_labels, tr
from portfolio_app.interface.shared.currency_display import money, money_label, reporting_currency
from dataclasses import dataclass, replace
from hashlib import sha256

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.view_state import persistent_editor
from portfolio_app.portfolio.strategic import category_labels
from portfolio_app.interface.shared.planning_labels import planning_category_labels, planning_position_labels, style_editor_labels
from portfolio_app.interface.shared.planning_ui import contribution_submit, minimum_purchase_input, plan_message, planning_inputs, planning_positions, positions_for_options, restriction_summary, show_plan_error
from portfolio_app.interface.views.portfolio.rebalance_ui import render_rebalancing
from portfolio_app.portfolio.rebalance_tables import allocation_table, category_budgets, position_labels
from portfolio_app.interface.views.portfolio.rebalance_results_ui import render_impact, render_summary, render_trades, show_table
from portfolio_app.portfolio.rebalancing import fixed_cash, RebalanceError
from portfolio_app.portfolio.scoped_rebalancing import portfolio_contribution, portfolio_tradeoffs, sleeve_positions


@dataclass(frozen=True)
class _ContributionOptions:
    solver: dict
    max_trades: int
    by_level: bool
    relative: bool
    fewer: bool
    redistribute: bool


def contribution_destination(config, *, exposure_policy=False):
    names = control_labels({'': tr('Whole portfolio')}, planning_category_labels(config))
    if 'planning_destination' not in st.session_state and st.session_state.get('planning_scope') in ('Within a bucket', 'Within a category'):
        st.session_state['planning_destination'] = st.session_state.get('planning_bucket', '')
    if st.session_state.get('planning_destination', '') not in names:
        st.session_state['planning_destination'] = ''
    return st.selectbox(tr('Invest in'), ['', *sorted(config.descendants(), key=names.get)],
                        format_func=names.get, key='planning_destination',
                        help=(tr('Whole portfolio uses exposure targets. Individual categories use capital targets.')
                              if exposure_policy else tr('Uses category capital targets.')))


def render_scoped_rebalancing(valued, config, selected, *, purchases, accounts, directory=None, current_view=None):
    if valued is None or valued.empty:
        st.info(tr('Load positions before planning.'))
        return
    objective = 'Contribution'
    if selected:
        objective = st.segmented_control(tr('Objective'), ['Contribution', 'Rebalance holdings'], format_func=option_labels(), default='Contribution',
                                         key='planning_objective', required=True, label_visibility='collapsed')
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
                               portfolio_positions=valued, allocation=config, target_scope=selected, directory=directory)
        except RebalanceError as exc:
            st.info(plan_message(exc))
        return
    def contribution():
        _render_contribution(valued, config, selected, purchase_ids=tuple(purchases.position_id), accounts=accounts, directory=directory)

    if current_view is None:
        contribution()
    else:
        from portfolio_app.interface.shared.overview_navigation import render_panel
        render_panel(contribution, current_view)


def _purchase_options(valued, config, complete_available, purchase_ids, directory, scope_key):
    by_level = True
    if complete_available:
        by_level = not st.toggle(tr('Compare complete plans'), key='planning_complete_tree',
                                 help=tr('Use the complete-tree planner to compare trade counts. All funded splits need targets or priorities.'))
    st.markdown(tr('**Positions**'))
    valued = planning_positions(valued, config, purchase_ids=purchase_ids)
    eligible = valued.loc[~fixed_cash(valued) & valued.position_id.isin(purchase_ids)]
    labels = position_labels(eligible, config)
    displayed = planning_position_labels(eligible, config)
    identity = sha256(repr(tuple(labels)).encode()).hexdigest()[:12]
    label_revision = sha256(repr(tuple(labels.items())).encode()).hexdigest()[:12]
    selection_key = 'planning_eligible_selection_'+scope_key
    selected = st.session_state.get(selection_key)
    default = list(labels) if selected is None else [pid for pid in labels if pid in selected]
    ids = st.multiselect(tr('Positions eligible for buying'), help=tr('Limit purchase suggestions to these positions.'), key=f'planning_eligible_{scope_key}_{label_revision}',
                        options=list(labels), default=default, format_func=displayed.get)
    st.session_state[selection_key] = None if len(ids) == len(labels) else frozenset(ids)
    no_new = st.toggle(tr('Only buy existing positions'), key='planning_no_new',
                       help=tr('Do not buy zero-quantity positions. Their targets remain unless redistribution is enabled.'))
    st.markdown(tr('**Purchase rules**'))
    buy_all = st.selectbox(tr('Selection intent'), help=tr('Choose how the selected positions participate in the contribution plan.'), key='planning_intent',
                           options=['Allow skipping positions', 'Buy every selected position'], format_func=option_labels()) == 'Buy every selected position'
    minimum = minimum_purchase_input(directory)
    max_trades = int(st.number_input(tr('Maximum trades'), help=tr('Upper limit on the number of suggested purchases.'), key=f'planning_max_trades_{len(valued)}',
                     min_value=1, max_value=max(1, len(valued)), value=max(1, len(valued))))
    fewer = not by_level and st.toggle(tr('Compare fewer trades'), key='planning_fewer')
    st.markdown(tr('**Tolerances & caps**'))
    relative = by_level and st.selectbox(tr('Tolerance type'), ['Percentage points', 'Relative to target'], format_func=option_labels(), key='planning_tolerance_type') == 'Relative to target'
    unit = tr('% of target') if relative else tr('pp of parent')
    macro_tolerance = st.number_input(format_message('Category tolerance ({unit})', unit=unit), key=f'planning_macro_tolerance_{relative}', min_value=0., max_value=100., value=5. if relative else .5,
        help=tr('Percentage of the target weight.') if relative else tr('Allowed deviation in percentage points.'))
    position_tolerance = st.number_input(format_message('Position tolerance ({unit})', unit=unit), help=tr('Percentage of the target weight.') if relative else tr('Allowed deviation in percentage points.'), key=f'planning_position_tolerance_{relative}', min_value=0., max_value=100., value=5. if relative else .5)
    caps, cap_scope = {}, 'portfolio'
    if st.toggle(tr('Temporary allocation caps'), key='planning_caps_enabled'):
        cap_scope = st.selectbox(tr('Cap denominator'), help=tr('Choose the total against which contribution caps are measured.'), key='planning_cap_scope', options=['portfolio', 'bucket'],
                                 format_func=lambda value: tr('% of portfolio') if value == 'portfolio' else tr('% of final category capital'))
        rows = pd.DataFrame({'position_id': ids, 'Position': [labels[k] for k in ids], 'Maximum %': [float('nan')] * len(ids)})
        edited = persistent_editor(rows, disabled=['position_id', 'Position'], hide_index=True, height='content',
            key='portfolio_caps_' + sha256(repr((identity, ids)).encode()).hexdigest(),
            display_style=lambda frame: style_editor_labels(frame, 'Position', displayed),
            column_config={'Position': tr('Position'), 'position_id': None, 'Maximum %': st.column_config.NumberColumn(tr('Maximum %'), min_value=0., max_value=100.,
                help=tr('Blank means no cap. Category caps use capital after proposed purchases.'))})
        caps = {r.position_id: r['Maximum %'] / 100 for _, r in edited.iterrows() if pd.notna(r['Maximum %'])}
    return valued, _ContributionOptions(
        dict(eligible_ids=tuple(ids), minimum_purchase=minimum, buy_all=buy_all, no_new_positions=no_new,
             macro_tolerance=macro_tolerance, position_tolerance=position_tolerance,
             max_allocations=caps, cap_scope=cap_scope),
        max_trades=max_trades, by_level=by_level, relative=relative, fewer=fewer,
        redistribute=bool(st.session_state.get('ignore_empty_positions')))


def _render_contribution(valued, config, root, *, purchase_ids, accounts, directory=None):
    from portfolio_app.portfolio.strategic import bucket_positions
    portfolio = valued
    valued = bucket_positions(valued, config, root) if root else valued
    amount_col, options_col = st.columns([3, 1], vertical_alignment='bottom')
    amount = amount_col.number_input(money_label(tr('Contribution')), help=tr('Additional money available for purchases within the chosen planning scope.'), key='planning_amount', min_value=.01, value=500., step=50.)
    scope = (st.session_state.get('portfolio_workspace_context', ''), reporting_currency(), root)
    scope_key = sha256(repr(scope).encode()).hexdigest()[:14]
    applied_key = 'planning_applied_options_' + scope_key
    funding_key = 'planning_options_need_funding_' + scope_key
    prior_basis, prior_options = st.session_state.get(applied_key, (None, None))
    source = st.session_state.get('planning_funding')
    former_source = prior_basis[1] if prior_basis is not None else None
    if source and source not in accounts:
        st.session_state.pop('planning_funding', None)
        source = None
        st.session_state['planning_replace_funding'] = True
    if source is None and former_source and former_source not in accounts:
        st.session_state['planning_replace_funding'] = True
    replace_funding = st.session_state.get('planning_replace_funding', False)
    funding_control = st.empty() if accounts or replace_funding else None
    complete_available = not root and not source and valued.position_id.isin(purchase_ids).all()
    original = valued
    panel = options_col.popover(tr('Trade rules'), key='planning_options_panel', on_change='rerun', width='stretch',
                                help=tr('Changes apply when you close Trade rules.'))
    with panel:
        valued, draft_options = _purchase_options(original, config, complete_available, purchase_ids, directory, scope_key)
    if funding_control is not None:
        draft_needs_funding = draft_options.solver['max_allocations'] and draft_options.solver['cap_scope'] == 'portfolio'
        funding_labels = control_labels({'': tr('Outside contribution')}, {pid: f'{account.name} · {account.denomination}' for pid, account in accounts.items()})
        source = funding_control.selectbox(tr('Funding source'), list(funding_labels), format_func=funding_labels.get, key='planning_funding',
                                           index=None, placeholder=tr('Choose replacement funding') if replace_funding else
                                           tr('Choose funding') if draft_needs_funding else tr('Outside contribution'))
        if source is not None:
            st.session_state.pop('planning_replace_funding', None)
    # Keep only settings from a displayed calculation. Revalue from the current input
    # frame on every render, including while Options is open.
    input_revision = sha256((planning_inputs(portfolio)
                    + repr((config, root, amount, purchase_ids, reporting_currency()))).encode()).hexdigest()
    basis = (input_revision, source or None)
    changed = prior_options is not None and prior_options != draft_options
    applied = prior_options if changed and panel.open else draft_options
    if not complete_available and not applied.by_level:
        applied = replace(applied, by_level=True, fewer=False)
    # Refresh the displayed plan on new amounts, funding or valuation evidence.
    # A refresh while editing still uses the last applied purchase rules.
    recalculate = (prior_options is not None and prior_basis != basis) or (changed and not panel.open)
    if changed and panel.open:
        panel.caption(tr('Close to update the plan.'))
    if applied.redistribute != draft_options.redistribute:
        valued = positions_for_options(original, config, purchase_ids=purchase_ids, redistribute=applied.redistribute)
    if changed and panel.open and prior_basis != basis:
        # A reviewed position can disappear while Options is open. Keep surviving
        # selections and caps by identity when valuing the updated portfolio.
        available = set(valued.position_id).intersection(purchase_ids)
        solver = applied.solver
        applied = replace(applied, solver=dict(solver,
            eligible_ids=tuple(pid for pid in solver['eligible_ids'] if pid in available),
            max_allocations={pid: cap for pid, cap in solver['max_allocations'].items() if pid in available}),
            max_trades=min(applied.max_trades, max(1, len(valued))))
    options = applied.solver
    by_level, fewer, max_trades = applied.by_level, applied.fewer, applied.max_trades
    caps = options['max_allocations']
    funding_needed = bool(accounts and caps and options['cap_scope'] == 'portfolio')
    missing_funding = (replace_funding or funding_needed) and source is None
    waiting = st.session_state.pop(funding_key, False)
    if missing_funding and (recalculate or waiting):
        st.session_state[funding_key] = True
    elif waiting:
        recalculate = True
    ids = options['eligible_ids']
    available_count = (~fixed_cash(valued) & valued.position_id.isin(purchase_ids)).sum()
    restriction_summary(no_new=options['no_new_positions'], caps=caps, redistribute=applied.redistribute, selected=len(ids) if len(ids) < available_count else None,
                        maximum=max_trades if max_trades < len(ids) else None)
    if valued.empty and not by_level:
        if recalculate or prior_basis == basis:
            st.session_state[applied_key] = (basis, applied)
        else:
            st.session_state.pop(applied_key, None)
        st.info(tr('No eligible positions. Review targets and empty-position settings.'))
        return
    fingerprint = sha256(repr((basis, applied)).encode()).hexdigest()
    if by_level:
        from portfolio_app.interface.views.portfolio.level_plan_ui import render_level_plan
        displayed = render_level_plan(valued, config, root, amount, dict(options, max_trades=max_trades, purchase_ids=purchase_ids, funding=source or None, relative=applied.relative),
                          signature=fingerprint, portfolio=portfolio, missing_funding=missing_funding, recalculate=recalculate)
        if displayed or (missing_funding and (recalculate or waiting)):
            st.session_state[applied_key] = (basis, applied)
        else:
            st.session_state.pop(applied_key, None)
        return
    from portfolio_app.interface.views.onboarding.tour import demo_plan_requested
    tour_request = demo_plan_requested() and st.session_state.get('portfolio_contribution_result', (None,))[0] != fingerprint
    calculate, finish_progress = contribution_submit(root, 'planning_calculate', disabled=missing_funding, auto_request=tour_request or recalculate)
    if calculate:
        st.session_state.pop('portfolio_contribution_result', None)
        st.session_state.pop('planning_comparison_error', None)
        try:
            if fewer:
                plans = portfolio_tradeoffs(valued, config, amount, max_trades=max_trades, **options)
            else:
                plans = [portfolio_contribution(valued, config, amount, max_trades=max_trades, **options)]
            st.session_state['portfolio_contribution_result'] = (fingerprint, plans)
        except RebalanceError as exc:
            st.session_state['planning_comparison_error'] = (fingerprint, exc.with_traceback(None))
        finally:
            finish_progress()
    failed = st.session_state.get('planning_comparison_error')
    if failed and failed[0] == fingerprint and not missing_funding:
        st.session_state[applied_key] = (basis, applied)
        show_plan_error(failed[1], config)
        return
    saved = st.session_state.get('portfolio_contribution_result')
    if not saved or saved[0] != fingerprint or missing_funding:
        if missing_funding and (recalculate or waiting):
            st.session_state[applied_key] = (basis, applied)
        else:
            st.session_state.pop(applied_key, None)
        return
    st.session_state[applied_key] = (basis, applied)
    plans = saved[1]
    # Mount this below the main results, but obtain the selection before rendering them.
    results = st.container(key='tour_plan_results')
    with st.expander(tr('Plan details')):
        index = st.selectbox(tr('Plan to inspect'), help=tr('Choose a calculated candidate plan to review.'), key=f'planning_plan_{fingerprint}', options=range(len(plans)), index=len(plans)-1,
            format_func=lambda i: format_message('{count} trades · {cash} unallocated', count=int(plans[i].trades['Trade'].ne(0).sum()), cash=money(plans[i].unallocated_cash))) if len(plans) > 1 else 0
        plan = plans[index]
        positions = original.copy()
        positions['target_allocation'] = positions.position_id.map(valued.set_index('position_id').target_allocation)
        positions.loc[~positions.position_id.isin(valued.position_id), 'target_allocation'] = 0.
        table = allocation_table(positions, plan.trades, new_money=amount, config=config)
        names = planning_category_labels(config)
        names[''] = tr('Unassigned')
        displayed = {index: names[bucket] for index, bucket in enumerate(positions.bucket_id)
                     if bucket in names and table.at[index, 'Category'] != names[bucket]}
        st.markdown(tr('**Full allocation**'))
        show_table(table.sort_values('After', ascending=False, kind='stable'), category_display=displayed)
        if not plan.budgets.empty:
            st.markdown(tr('**Category budgets**'))
            budgets = category_budgets(plan.budgets, plan.trades, original, config)
            display_budgets = {index: names[row['Bucket ID']] for index, row in plan.budgets.iterrows()
                               if not row.get('Position ID') and row['Bucket ID'] in names
                               and budgets.at[index, 'Category'] != names[row['Bucket ID']]}
            show_table(budgets, category_display=display_budgets)
        for note in plan.priority_notes:
            st.caption(plan_message(note))
    with results:
        render_summary(table, amount, plan.unallocated_cash)
        render_trades(table, category_display=displayed)
        before = original.copy()
        before['within_bucket_target'] = before.position_id.map(valued.set_index('position_id').within_bucket_target)
        after = before.copy()
        after['current_value_reporting'] += after.position_id.map(plan.trades.set_index('position_id')['Trade']).fillna(0.)
        render_impact(before, after, config, cash=plan.unallocated_cash, key='planning_impact_parent')
