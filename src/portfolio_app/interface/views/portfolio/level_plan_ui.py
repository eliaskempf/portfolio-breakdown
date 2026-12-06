"""Allocate a contribution one sibling group at a time."""
from dataclasses import replace
from hashlib import sha256

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.currency_display import money, money_format, money_label, reporting_currency
from portfolio_app.interface.shared.input_cache import cached_input
from portfolio_app.interface.shared.planning_ui import show_plan_error
from portfolio_app.interface.shared.view_state import persistent_editor
from portfolio_app.interface.views.portfolio.rebalance_results_ui import render_impact
from portfolio_app.portfolio.level_planning import LevelPlanner, LevelRules
from portfolio_app.portfolio.level_routing import sharing_thresholds, unrestricted_categories
from portfolio_app.portfolio.rebalancing import RebalanceError, TargetSplitError, _positive_cents
from portfolio_app.portfolio.strategic import category_labels


def _cents(value, label):
    return 0 if pd.isna(value) or value == 0 else _positive_cents(value, label)


def _clear_split(key, draft, group, config, signature):
    remove = config.descendants(group) | {group}
    remaining = {node: split for node, split in draft.splits.items() if node not in remove}
    if group == draft.root:
        st.session_state.pop(key+'_result', None)
    else:
        exclusions = {p: ids for p, ids in draft.exclusions.items() if p not in remove}
        held = {p: amount for p, amount in draft.held_cash.items() if p not in remove}
        rules = {p: rule for p, rule in draft.category_rules.items() if p not in remove}
        st.session_state[key+'_result'] = (signature, replace(draft, splits=remaining, exclusions=exclusions,
                                                             held_cash=held, category_rules=rules))
    st.session_state.pop(key+'_skip_history', None)
    revisions = st.session_state.setdefault(key+'_edits', {})
    for node in remove:
        revisions[node] = revisions.get(node, 0) + 1
    st.session_state[key+'_issues'] = {node: issue for node, issue in st.session_state.get(key+'_issues', {}).items()
                                      if node not in remove}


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


def _complete_plan(planner, draft):
    try:
        return planner.distribute_ready(draft)
    except RebalanceError as error:
        return draft, {draft.root: error.with_traceback(None)}


def render_level_plan(valued, config, root, amount, options, *, signature, portfolio=None, entry='plan'):
    portfolio = valued if portfolio is None else portfolio
    workspace = st.session_state.get('portfolio_workspace_context', '')
    # Portfolio impact also uses rows outside the selected category.
    impact_fields = ['position_id', 'bucket_id', 'name', 'account', 'current_value_reporting', 'fixed_cash']
    capital_revision = sha256(portfolio.filter(items=impact_fields).to_json(double_precision=15).encode()).hexdigest()
    signature = (signature, capital_revision)
    names = {'': 'Portfolio', **category_labels(config)}
    key = ('planning_invest_level_' if entry == 'invest' else 'planning_level_') + sha256(
        repr((workspace, reporting_currency(), root)).encode()).hexdigest()[:14]
    saved = st.session_state.get(key+'_result')
    if saved and saved[0] != signature:
        del st.session_state[key+'_result']
        st.session_state.pop(key+'_issues', None)
        st.session_state.pop(key+'_skip_history', None)
        st.caption('Inputs changed · Calculate a new plan.')
    from portfolio_app.interface.views.onboarding.tour import demo_plan_requested
    current = saved and saved[0] == signature
    calculate_key = 'planning_calculate' if entry == 'plan' and not root else key+'_calculate'
    requested = st.button('Update plan' if current else 'Calculate plan', type='primary', key=calculate_key,
                          help='Fill any open branches using the current inputs. Accepted allocations stay in place.')
    if not current and not requested and not demo_plan_requested():
        return
    try:
        planner = cached_input('level_planner_'+entry, (workspace, reporting_currency(), signature),
                               lambda: LevelPlanner(valued, config, root, amount, portfolio=portfolio, **options),
                               immutable=True)
    except RebalanceError as error:
        st.error(str(error))
        return
    draft = saved[1] if current else planner.empty
    if requested or not current:
        with st.spinner('Calculating category budgets and purchases…'):
            draft, issues = _complete_plan(planner, draft)
        st.session_state[key+'_result'] = (signature, draft)
        st.session_state[key+'_issues'] = issues

    buys = draft.purchases()
    spent = sum(buys.values())
    pending = planner.pending(draft)
    issues = st.session_state.get(key+'_issues', {})
    with st.container(key='tour_plan_results'):
        counters = st.columns(2)
        counters[0].metric('Provisional purchases' if pending else 'Proposed purchases', money(spent/100))
        counters[1].metric('Undistributed', money((draft.cents-spent)/100))
        if planner.posted is not None:
            st.caption(f'Posted balance {money(planner.posted)} · After proposed purchases {money(planner.posted-spent/100)}')
            if draft.cents/100 > planner.posted:
                st.caption(f'The requested budget exceeds posted cash by {money(draft.cents/100-planner.posted)}.')
        for reason in pending:
            st.info(reason)
        _show_breakdown(planner, draft, names, issues, provisional=bool(pending))
        _skip_actions(planner, draft, issues, names, key, signature)
        _explain_split(planner, draft, names)
    repair = [group for group, issue in issues.items() if isinstance(issue, TargetSplitError)]
    if repair:
        with st.container(horizontal=True):
            for group in repair:
                st.button('Review targets' if len(repair) == 1 else f'Review targets · {names[group]}',
                          key=key+'_'+group+'_review', on_click=st.session_state.update, kwargs={
                              'main_tabs': 'Rebalance', 'rebalance_tabs': 'Targets',
                              'exposure_target_mode': 'Category targets', 'targets_allocation_scope': group})
    editor = st.expander('Adjust allocations', on_change='rerun', key=key+'_adjust')
    if editor.open:
        with editor:
            _edit_split(planner, draft, names, key, signature)
    if buys and not pending:
        render_impact(portfolio, planner.after(draft), config,
                      cash=(draft.cents-spent)/100 if planner.funding is None else 0., key=key+'_impact')


def _skip_actions(planner, draft, issues, names, key, signature):
    choices = [(parent, child) for parent, split in draft.splits.items()
               for (kind, child), cents in split.amounts.items() if kind == 'category' and cents]
    history = st.session_state.get(key+'_skip_history', [])
    skipped = sorted(names[child] for ids in draft.exclusions.values() for child in ids)
    if skipped:
        st.caption('Skipped for this contribution · ' + ', '.join(skipped))
    with st.container(horizontal=True):
        if choices:
            with st.popover('Skip a category'):
                labels = {(p, c): f'{names[c]} · {money(draft.splits[p].amounts[("category", c)]/100)}'
                          for p, c in choices}
                parent, child = st.selectbox('Category to skip', choices, format_func=labels.get,
                                             key=key+'_skip_choice')
                st.caption('Existing holdings and targets stay in the calculation. Siblings receiving more money '
                           'recalculate their underlying purchases using their category limits.')
                move = st.button('Redistribute to siblings', key=key+'_skip_move')
                hold = st.button('Keep as cash', key=key+'_skip_cash')
                if move or hold:
                    try:
                        new = planner.skip_category(draft, parent, child, redistribute=move)
                        if move:
                            new, remaining = _complete_plan(planner, new)
                        else:
                            remaining = {node: issue for node, issue in issues.items() if node in new.budgets()}
                    except RebalanceError as error:
                        st.info(str(error))
                    else:
                        st.session_state[key+'_skip_history'] = [*history, (draft, issues)]
                        st.session_state[key+'_result'] = signature, new
                        st.session_state[key+'_issues'] = remaining
                        st.rerun()
        if history and st.button('Undo last skip', key=key+'_undo_skip'):
            previous, previous_issues = history[-1]
            st.session_state[key+'_skip_history'] = history[:-1]
            st.session_state[key+'_result'] = signature, previous
            st.session_state[key+'_issues'] = previous_issues
            st.rerun()
        if skipped and not history:
            st.button('Reset plan', key=key+'_clear', on_click=_clear_split,
                      args=(key, draft, draft.root, planner.config, signature),
                      help='Clear manual allocations and include all categories again.')


def _show_breakdown(planner, draft, names, issues, *, provisional):
    positions = planner.rows.set_index('position_id')
    rows = []
    for group, pid, cents in draft.breakdown():
        row = {'Category': names[group], 'Investment': None, 'Purchase': None, 'Still to assign': None}
        if pid is None:
            row['Still to assign'] = cents/100
            reason = 'Cash remaining after category skip' if draft.exclusions.get(group) else 'Unassigned at this level'
            row['Reason'] = str(issues.get(group, reason))
        else:
            member = positions.loc[pid]
            row['Investment'] = member['name']
            row['Account'] = member.get('account', '')
            row['Purchase'] = cents/100
        rows.append(row)
    st.subheader('Contribution breakdown')
    purchase_label = 'Provisional purchase' if provisional else 'Purchase'
    st.dataframe(pd.DataFrame(rows).dropna(axis=1, how='all'), hide_index=True, width='stretch',
                 column_config={'Purchase': st.column_config.NumberColumn(money_label(purchase_label), format=money_format()),
                                'Still to assign': st.column_config.NumberColumn(money_label('Still to assign'), format=money_format())})


def _explain_split(planner, draft, names):
    root = draft.root
    split = draft.splits.get(root)
    if not split or not planner.config.children(root):
        return
    entries = planner.destinations(draft, root, split.rules)
    total = sum(e.current for e in entries)
    final = total + draft.cents/100
    before = {e.key: e.current for e in entries}
    if planner.funding is not None:
        direct = planner.rows.set_index('position_id').current_value_reporting
        before = {e.key: planner.values[e.id] if e.kind == 'category' else direct[e.id] for e in entries}
    starting = sum(before.values())
    limit = split.rules.maximum_categories
    simple = unrestricted_categories(entries, draft.cents, len(entries) if limit is None else limit)
    parity_note = None
    shared_parity = None
    if simple and not split.manual and planner.funding is None:
        candidates = sorted((e for e in entries if e.target > 0), key=lambda e: e.id)
        first = max(candidates, key=lambda e: e.target*total-e.current)
        threshold, parity, shared_parity = sharing_thresholds(entries, first)
        if threshold is not None and threshold > .005:
            st.caption(f'{first.name} starts furthest below target. A second category shares the budget above '
                       f'about {money(threshold)} of total contribution to {names[root]}.')
        if parity is not None and parity > 0:
            parity_note = f'{first.name} would reach its target at {money(parity)} if it alone received the contribution.'
    with st.expander('Why this split?'):
        if draft.exclusions.get(root):
            st.caption('Skipped categories retain their holdings and targets. Only their new budget can be reassigned.')
        elif split.manual:
            st.caption('This split uses your entered amounts.')
        elif simple:
            st.caption('Each additional cent goes toward the largest remaining percentage-point gap to target. '
                       'The target values include the contribution.')
        else:
            st.caption('This split uses target ranges, purchase capacity and the limits set for this group.')
        if parity_note:
            st.caption(parity_note)
        if shared_parity is not None and shared_parity > 0:
            st.caption(f'With shared budgets, all categories can reach their exact targets at a total contribution '
                       f'of about {money(shared_parity)} to {names[root]}, before purchase limits.')
        st.dataframe(pd.DataFrame([{
            'Destination': e.name,
            'Before (%)': 100*before[e.key]/starting if starting else None,
            'Target (%)': 100*e.target if pd.notna(e.target) else None,
            'Budget': split.amounts.get(e.key, 0)/100,
            'If allocated (%)': 100*(e.current + split.amounts.get(e.key, 0)/100)/final if final else None
        } for e in entries]), hide_index=True, width='stretch', column_config={
            'Budget': st.column_config.NumberColumn(money_label('Budget'), format=money_format()),
            **{name: st.column_config.NumberColumn(format='%.2f %%')
               for name in ('Before (%)', 'Target (%)', 'If allocated (%)')}})


def _edit_split(planner, draft, names, key, signature):
    config, root = planner.config, draft.root
    budgets, buys = draft.budgets(), draft.purchases()
    active = list(budgets)
    if key+'_parent' in st.session_state and st.session_state[key+'_parent'] not in active:
        st.session_state[key+'_parent'] = root
    group = st.selectbox('Budget to distribute', active, format_func=names.get, key=key+'_parent')
    children = config.children(group)
    members = tuple(planner.direct[group].position_id) if group in planner.direct else ()
    node_key = key + '_' + sha256(repr((group, tuple(b.id for b in children), members)).encode()).hexdigest()[:14]
    split = draft.splits.get(group)
    local_left = budgets[group] - (sum(split.amounts.values()) if split else 0)
    st.caption(f'{money(budgets[group]/100)} budget · {money(local_left/100)} left to assign at this level')
    try:
        rules = _rules(children, node_key, draft.category_rules.get(group, LevelRules()))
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
                new, issues = _complete_plan(planner, new)
                st.session_state[key+'_result'] = (signature, new)
                revisions = st.session_state.setdefault(key+'_edits', {})
                revisions[group] = revisions.get(group, 0) + 1
                st.session_state[key+'_issues'] = issues
                st.session_state.pop(key+'_skip_history', None)
                st.rerun()
            except RebalanceError as error:
                show_plan_error(error, config, informational=True)
        if split:
            if not split.amounts and budgets[group]:
                st.caption('This split leaves the entire budget unassigned.')
            actions.button('Clear allocations' if group == root else 'Clear this split', key=node_key+'_clear',
                           on_click=_clear_split, args=(key, draft, group, config, signature),
                           help='Release the allocations in this branch.')
        if incomplete or isinstance(st.session_state.get(key+'_issues', {}).get(group), TargetSplitError):
            actions.button('Edit saved targets', key=node_key+'_review', on_click=st.session_state.update, kwargs={
                'main_tabs': 'Rebalance', 'rebalance_tabs': 'Targets', 'exposure_target_mode': 'Category targets',
                'targets_allocation_scope': group})
    else:
        st.info('No investments available to buy in this category.')
