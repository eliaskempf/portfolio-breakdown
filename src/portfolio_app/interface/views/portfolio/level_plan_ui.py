"""Allocate a contribution one sibling group at a time."""
from hashlib import sha256

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.currency_display import money, money_label, reporting_currency
from portfolio_app.interface.shared.input_cache import cached_input
from portfolio_app.interface.shared.planning_ui import show_plan_error
from portfolio_app.interface.shared.view_state import persistent_editor
from portfolio_app.interface.views.portfolio.rebalance_results_ui import render_impact, render_trades
from portfolio_app.portfolio.level_planning import LevelPlanner, LevelRules
from portfolio_app.portfolio.rebalancing import RebalanceError, _positive_cents
from portfolio_app.portfolio.strategic import category_labels


def _cents(value, label):
    return 0 if pd.isna(value) or value == 0 else _positive_cents(value, label)


def _clear_split(key, draft, group, config, signature):
    remove = config.descendants(group) | {group}
    remaining = {node: split for node, split in draft.splits.items() if node not in remove}
    st.session_state[key+'_result'] = (signature, type(draft)(draft.root, draft.cents, remaining))
    revisions = st.session_state.setdefault(key+'_edits', {})
    for node in remove:
        revisions[node] = revisions.get(node, 0) + 1
    st.session_state.pop(key+'_issues', None)


def _rules(children, key, saved):
    if not children:
        return LevelRules()
    with st.popover('Category limits'):
        maximum = st.number_input('Maximum categories to fund', min_value=0, max_value=len(children),
                                  value=saved.maximum_categories if saved.maximum_categories is not None else len(children), key=key+'_count')
        minimum = st.number_input(money_label('Minimum per funded category'), min_value=0., value=saved.minimum/100,
                                  key=key+'_floor', help='Applies to the new contribution in each selected category.')
        overrides = {}
        if st.toggle('Set individual minimums', value=bool(saved.overrides), key=key+'_overrides'):
            data = pd.DataFrame({'Category': [b.name for b in children],
                                 'Minimum': [saved.overrides.get(b.id, float('nan'))/100 for b in children]})
            edited = persistent_editor(data, key=key+'_floors', hide_index=True, disabled=['Category'],
                column_config={'Minimum': st.column_config.NumberColumn(money_label('Minimum'), min_value=0.,
                                                                        help='Blank uses the shared minimum.')})
            overrides = {child.id: _cents(value, 'category minimum') for child, value in zip(children, edited.Minimum)
                         if pd.notna(value)}
    return LevelRules(None if maximum == len(children) else maximum, _cents(minimum, 'category minimum'), overrides)


def _manual_amounts(entries, frame, columns, key, signature):
    revision = sha256(repr(signature).encode()).hexdigest()[:14]
    saved_revision, saved = st.session_state.get(key+'_amounts', (None, {}))
    previous = saved if saved_revision == revision else {}
    frame['Amount'] = [previous.get(e.key, amount) for e, amount in zip(entries, frame.Amount)]
    if len(entries) <= 6:
        values = []
        for i, (entry, amount) in enumerate(zip(entries, frame.Amount)):
            if i % 2 == 0:
                row = st.columns(2)
            target = f' · Target {entry.target:.1%}' if pd.notna(entry.target) else ''
            values.append(row[i % 2].number_input(money_label(entry.name), min_value=0., value=float(amount),
                          step=.01, key=f'{key}_amount_{revision}_{i}', help=f'Current {money(entry.current)}{target}'))
    else:
        edited = persistent_editor(frame, disabled=['Destination', 'Type', 'Current', 'Target'], hide_index=True,
                                   column_config=columns, key=key+'_manual_'+revision, width='stretch')
        values = edited.Amount
    amounts = {e.key: v for e, v in zip(entries, values)}
    st.session_state[key+'_amounts'] = revision, amounts
    return amounts


def render_level_plan(valued, config, root, amount, options, *, signature, portfolio=None, entry='plan'):
    portfolio = valued if portfolio is None else portfolio
    workspace = st.session_state.get('portfolio_workspace_context', '')
    # Portfolio impact also uses rows outside the selected category.
    impact_fields = ['position_id', 'bucket_id', 'name', 'account', 'current_value_reporting', 'fixed_cash']
    capital_revision = sha256(portfolio.filter(items=impact_fields).to_json(double_precision=15).encode()).hexdigest()
    signature = (signature, capital_revision)
    try:
        planner = cached_input('level_planner_'+entry, (workspace, reporting_currency(), signature),
                               lambda: LevelPlanner(valued, config, root, amount, portfolio=portfolio, **options),
                               immutable=True)
    except RebalanceError as error:
        st.info(str(error))
        return
    names = {'': 'Portfolio', **category_labels(config)}
    key = ('planning_invest_level_' if entry == 'invest' else 'planning_level_') + sha256(
        repr((workspace, reporting_currency(), root)).encode()).hexdigest()[:14]
    saved = st.session_state.get(key+'_result')
    draft = saved[1] if saved and saved[0] == signature else planner.empty
    if saved and saved[0] != signature:
        del st.session_state[key+'_result']
        st.session_state.pop(key+'_issues', None)
        st.caption('Inputs changed · Distribute the updated budget to refresh purchases.')
    budgets = draft.budgets()
    active = [parent for parent, budget in budgets.items() if budget or parent == root]
    if key+'_parent' in st.session_state and st.session_state[key+'_parent'] not in active:
        st.session_state[key+'_parent'] = root
    buys = draft.purchases()
    spent = sum(buys.values())
    pending = planner.pending(draft)
    counters = st.columns(2)
    counters[0].metric('Provisional purchases' if pending else 'Proposed purchases', money(spent/100))
    counters[1].metric('Unassigned budget' if planner.posted is not None else 'Undistributed',
                       money((draft.cents-spent)/100))
    if planner.posted is not None:
        balance = planner.posted - spent/100
        st.caption(f'Posted balance {money(planner.posted)} · Transfer to purchases {money(spent/100)} · '
                   f'After proposed purchases {money(balance)}')
        if draft.cents/100 > planner.posted:
            st.caption(f'The requested budget exceeds posted cash by {money(draft.cents/100-planner.posted)}.')
    group = st.selectbox('Budget to distribute', active, format_func=names.get, key=key+'_parent')
    children = config.children(group)
    members = tuple(planner.direct[group].position_id) if group in planner.direct else ()
    node_key = key + '_' + sha256(repr((group, tuple(b.id for b in children), members)).encode()).hexdigest()[:14]
    split = draft.splits.get(group)
    local_left = budgets[group] - (sum(split.amounts.values()) if split else 0)
    st.caption(f'{money(budgets[group]/100)} budget · {money(local_left/100)} left to assign at this level')
    try:
        rules = _rules(children, node_key, split.rules if split else LevelRules())
    except RebalanceError as error:
        st.info(str(error))
        return
    entries = planner.destinations(draft, group, rules)
    unavailable = [b.name for b in children if not planner.buyable_count[b.id]]
    if unavailable:
        st.caption('Budget only · No eligible purchases in ' + ', '.join(unavailable))
    amounts = split.amounts if split else {}
    if split and rules != split.rules:
        st.caption('Apply the split to use the edited category limits.')
    if entries:
        automatic = 'Saved priorities' if config.flexible(group) else 'Saved targets'
        incomplete = not config.flexible(group) and any(pd.isna(e.target) and not e.untargeted_cash for e in entries)
        if incomplete:
            st.caption('Incomplete target split · Enter amounts for this contribution or leave the budget undistributed.')
        manual = st.segmented_control('Distribution', [automatic, 'Enter amounts'], required=True,
                                      default='Enter amounts' if incomplete else automatic,
                                      key=node_key+'_method') == 'Enter amounts'
        frame = pd.DataFrame([{'Destination': e.name, 'Type': 'Category' if e.kind == 'category' else 'Investment',
                               'Current': e.current, 'Target': None if config.flexible(group)
                               or pd.isna(e.target) else 100*e.target, 'Amount': amounts.get(e.key, 0)/100}
                              for e in entries])
        columns = {'Current': st.column_config.NumberColumn(money_label('After funding assumption' if planner.funding else 'Current'), format='%.2f'),
                   'Target': st.column_config.NumberColumn('Target (% of parent)', format='%.2f'),
                   'Amount': st.column_config.NumberColumn(money_label('Allocation'), min_value=0., step=.01)}
        if manual:
            manual_amounts = _manual_amounts(entries, frame, columns, node_key,
                                             (signature, budgets[group], split,
                                              st.session_state.get(key+'_edits', {}).get(group, 0)))
        else:
            if split and children:
                used = []
                for e in entries:
                    owners = config.descendants(e.id) if e.kind == 'category' else ()
                    used.append(sum(v for pid, v in buys.items() if planner.owner[pid] in owners)/100
                                if e.kind == 'category' else buys.get(e.id, 0)/100)
                frame['Undistributed'] = frame.Amount - used
                columns['Undistributed'] = st.column_config.NumberColumn(money_label('Undistributed'), format='%.2f')
            st.dataframe(frame, hide_index=True, column_config=columns, width='stretch')
        action = 'Allocate budget' if children else 'Suggest purchases'
        actions = st.container(horizontal=True)
        if actions.button('Apply amounts' if manual else action, type='primary', key=node_key+'_apply',
                          help='Changing a category budget clears purchases previously assigned beneath it.'):
            try:
                entered = {k: _cents(v, 'allocation') for k, v in manual_amounts.items()} if manual else None
                new = planner.distribute(draft, group, rules, manual=entered)
                st.session_state[key+'_result'] = (signature, new)
                revisions = st.session_state.setdefault(key+'_edits', {})
                revisions[group] = revisions.get(group, 0) + 1
                st.session_state.pop(key+'_issues', None)
                st.rerun()
            except RebalanceError as error:
                show_plan_error(error, config, informational=True)
        if group == root and split and any(k not in draft.splits for k in active):
            if actions.button('Distribute ready budgets', key=node_key+'_batch',
                              help='Use saved targets or buy priorities for remaining budgets. Reviewed splits stay fixed.'):
                try:
                    new, issues = planner.distribute_ready(draft)
                    st.session_state[key+'_result'] = (signature, new)
                    st.session_state[key+'_issues'] = issues
                    st.rerun()
                except RebalanceError as error:
                    show_plan_error(error, config, informational=True)
        if split:
            if not split.amounts and budgets[group]:
                st.caption('This split leaves the entire budget unassigned.')
            actions.button('Clear allocations' if group == root else 'Clear this split', key=node_key+'_clear',
                           on_click=_clear_split, args=(key, draft, group, config, signature),
                           help='Release the allocations in this branch.')
        if incomplete and manual:
            actions.button('Review targets', key=node_key+'_review', on_click=st.session_state.update, kwargs={
                'main_tabs': 'Rebalance', 'rebalance_tabs': 'Targets', 'exposure_target_mode': 'Category targets',
                'targets_allocation_scope': group})
    else:
        st.info('No investments available to buy in this category.')
    for reason in pending:
        st.info(reason)
    for parent, reason in st.session_state.get(key+'_issues', {}).items():
        st.caption(f'{names[parent]} · {reason}')
    if not buys:
        return
    after = planner.after(draft)
    delta = after.position_id.map(buys).fillna(0)/100
    table = pd.DataFrame({'Investment': after.name, 'Account': after.account, 'Trade': delta,
                          'Current': portfolio.current_value_reporting, 'After': after.current_value_reporting})
    if pending:
        with st.expander('Provisional purchases'):
            st.dataframe(table.loc[delta.gt(0)], hide_index=True)
    else:
        render_trades(table)
        render_impact(portfolio, after, config, cash=(draft.cents-spent)/100 if planner.funding is None else 0., key=key+'_impact')
