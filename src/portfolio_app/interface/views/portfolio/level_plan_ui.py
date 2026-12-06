"""Allocate a contribution one sibling group at a time."""
from dataclasses import replace
from hashlib import sha256

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.currency_display import money, money_format, money_label, reporting_currency
from portfolio_app.interface.shared.input_cache import cached_input
from portfolio_app.interface.shared.planning_ui import PLANNING_HELP, show_plan_error
from portfolio_app.interface.shared.view_state import persistent_editor
from portfolio_app.interface.shared.list_ui import ListColumn, render_list
from portfolio_app.interface.views.portfolio.rebalance_results_ui import impact_dialog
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


def _complete_plan(planner, draft, *, reviewed=None):
    try:
        return planner.distribute_ready(draft, reviewed=reviewed)
    except RebalanceError as error:
        return draft, {draft.root: error.with_traceback(None)}


def render_level_plan(valued, config, root, amount, options, *, signature, portfolio=None, missing_funding=False):
    portfolio = valued if portfolio is None else portfolio
    workspace = st.session_state.get('portfolio_workspace_context', '')
    # Portfolio impact also uses rows outside the selected category.
    impact_fields = ['position_id', 'bucket_id', 'name', 'account', 'current_value_reporting', 'fixed_cash']
    capital_revision = sha256(portfolio.filter(items=impact_fields).to_json(double_precision=15).encode()).hexdigest()
    signature = (signature, capital_revision)
    names = {'': 'Portfolio', **category_labels(config)}
    key = 'planning_level_' + sha256(
        repr((workspace, reporting_currency(), root)).encode()).hexdigest()[:14]
    event = st.session_state.pop(key+'_action', None)
    saved = st.session_state.get(key+'_result')
    if saved and saved[0] != signature:
        del st.session_state[key+'_result']
        st.session_state.pop(key+'_issues', None)
        st.session_state.pop(key+'_skip_history', None)
        st.caption('Plan out of date')
    from portfolio_app.interface.views.onboarding.tour import demo_plan_requested
    current = saved and saved[0] == signature
    calculate_key = 'planning_calculate' if not root else key+'_calculate'
    requested = st.button('Update plan' if current else 'Calculate plan', type='primary', key=calculate_key,
                          help=PLANNING_HELP, disabled=missing_funding)
    if missing_funding or (not current and not requested and not demo_plan_requested()):
        return
    try:
        planner = cached_input('level_planner', (workspace, reporting_currency(), signature),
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
            if planner.funding in planner.owner and config.children(root):
                st.caption('Budget basis · Available transfer', help='Category budgets assume the available transfer. Impact debits only proposed purchases.')
            st.caption(f'Posted balance {money(planner.posted)} · After proposed purchases {money(planner.posted-spent/100)}')
            if draft.cents/100 > planner.posted:
                st.caption(f'Budget above available cash · {money(draft.cents/100-planner.posted)}')
        for reason in pending:
            st.info(reason)
        st.subheader('Contribution breakdown')
        with st.container(horizontal=True):
            view = st.button('View impact', disabled=bool(pending), key=key+'_preview',
                             help='Resolve provisional purchases first.' if pending else None)
            edit = st.button('Edit split', key=key+'_edit')
            detail = st.button('Allocation details', key=key+'_details') if config.children(root) and root in draft.splits else False
        history = st.session_state.get(key+'_skip_history', [])
        undo = bool(history) and st.button('Undo last skip', key=key+'_undo_skip')
        if not history and any(draft.exclusions.values()):
            st.button('Reset skips and allocations', key=key+'_clear', on_click=_clear_split,
                      args=(key, draft, root, config, signature))
        previous_skips = history[-1][0].exclusions if history else {}
        undo_child = next((child for parent, ids in draft.exclusions.items() for child in ids
                           if child not in previous_skips.get(parent, ())), None) if history else None
        _show_breakdown(planner, draft, issues, key, undo_child)
        if not current:
            event = None
        if undo:
            event = ('undo', undo_child)
        if view:
            # Always start at the portfolio. Drilling within this dialog is local.
            st.session_state.pop(key+'_impact_scope', None)
            before = portfolio.copy()
            in_scope = before.bucket_id.isin(config.descendants(root))
            effective = planner.rows.set_index('position_id').within_bucket_target
            before.loc[in_scope, 'within_bucket_target'] = before.loc[in_scope, 'position_id'].map(effective)
            impact_dialog(before, planner.after(draft), config, key=key+'_impact',
                          purchase_ids=planner.purchase_ids, funding=planner.funding,
                          cash=(draft.cents-spent)/100 if planner.funding is None else 0.)
        elif detail:
            _details_dialog(planner, draft)
        elif edit or event:
            action, group = ('edit', root) if edit else event
            if action == 'edit':
                _split_dialog(planner, draft, names, key, signature, group)
            elif action == 'skip':
                _apply_skip(planner, draft, issues, key, signature, group, redistribute=True)
            elif action == 'undo' and history:
                st.session_state[key+'_result'] = signature, history[-1][0]
                st.session_state[key+'_issues'] = history[-1][1]
                st.session_state[key+'_skip_history'] = history[:-1]
                st.rerun()


def _apply_skip(planner, draft, issues, key, signature, child, *, redistribute):
    parent = next(b.parent for b in planner.config.buckets if b.id == child)
    try:
        new = planner.skip_category(draft, parent, child, redistribute=redistribute)
        if redistribute:
            new, remaining = _complete_plan(planner, new, reviewed=draft.purchases())
        else:
            remaining = {node: issue for node, issue in issues.items() if node in new.budgets()}
    except RebalanceError as error:
        st.info(str(error))
        return
    st.session_state.setdefault(key+'_skip_history', []).append((draft, issues))
    st.session_state[key+'_result'] = signature, new
    st.session_state[key+'_issues'] = remaining
    st.rerun()


def _show_breakdown(planner, draft, issues, key, undo_child):
    config, root = planner.config, draft.root
    budgets = draft.budgets()
    skipped = {child for ids in draft.exclusions.values() for child in ids}
    unfunded = config.descendants(root) - budgets.keys() - skipped
    show_all = bool(unfunded) and st.checkbox(f'Show unfunded ({len(unfunded)})', key=key+'_unfunded')
    children, expanded = {}, []
    positions = planner.rows.set_index('position_id')

    def note_for(group):
        issue = issues.get(group)
        if isinstance(issue, TargetSplitError):
            return 'Incomplete targets'
        if str(issue) == 'No purchases under the remaining budget, minimums and trade limit.':
            return 'No qualifying purchase'
        return str(issue or '')

    def visit(group, name, depth):
        identity = 'category:'+group
        rows, orders = [], []
        spent = 0
        held = draft.held_cash.get(group, 0)
        split = draft.splits.get(group)
        for (kind, pid), cents in (split.amounts.items() if split else ()):
            if kind == 'position':
                member = positions.loc[pid]
                orders.append(dict(id='position:'+pid, name=member['name'], note=member.get('account', ''),
                                   purchase=cents/100, share=cents/draft.cents, unassigned=None))
                spent += cents
        branches = config.children(group)
        for child in branches:
            if child.id in budgets or child.id in skipped or show_all:
                row, subtotal, child_held = visit(child.id, child.name, depth+1)
                rows.append(row)
                spent += subtotal
                held += child_held
        if orders and branches:
            direct_id = 'orders:'+group
            children[direct_id] = orders
            rows.append(dict(id=direct_id, name=f'Direct purchases ({len(orders)})',
                             purchase=sum(row['purchase'] for row in orders), share=sum(row['share'] for row in orders), unassigned=None))
        else:
            rows.extend(orders)
        if rows:
            children[identity] = rows
            if depth == 0 and branches and group in budgets:
                expanded.append(identity)
        budget = budgets.get(group, 0)
        actions = {}
        if group in budgets and group != root:
            actions['edit'] = 'Edit split'
        if group != root and budget and not planner.required_count[group]:
            actions['skip'] = 'Skip'
        issue = issues.get(group)
        if isinstance(issue, TargetSplitError):
            actions['targets'] = 'Set targets'
        note = 'Skipped' if group in skipped else note_for(group)
        if undo_child == group:
            actions['undo'] = 'Undo'
        left = budget-spent-held
        return dict(id=identity, name=name, purchase=spent/100 if spent or (not budget and show_all) else None,
                    unassigned=left/100 if left else None, kept=held/100 or None, note=note, share=spent/draft.cents, actions=actions), spent, held

    # Whole-portfolio rows start at the first category. Cash held at the root
    # is disjoint from all child subtotals and needs its own row.
    if root:
        top = [visit(root, next(b.name for b in config.buckets if b.id == root), 0)[0]]
    else:
        top = [visit(b.id, b.name, 0)[0] for b in config.children('')
               if b.id in budgets or b.id in skipped or show_all]
        root_split = draft.splits.get('')
        remaining = draft.cents - (sum(root_split.amounts.values()) if root_split else 0)
        if remaining:
            issue = issues.get('')
            top.append(dict(id='category:', name='Whole portfolio', purchase=None,
                            unassigned=(remaining-draft.held_cash.get('', 0))/100 or None,
                            kept=draft.held_cash.get('', 0)/100,
                            note=note_for(''),
                            actions={'targets': 'Set targets'} if isinstance(issue, TargetSplitError) else {}))
    columns = [ListColumn('name', 'Category / investment', secondary='note'),
               ListColumn('purchase', money_label('To buy'), numeric=True, share_bar='share', help='Proposed purchases as a share of the contribution.'),
               ListColumn('unassigned', money_label('To assign'), numeric=True)]
    if draft.held_cash:
        columns.append(ListColumn('kept', money_label('Kept as cash'), numeric=True))
    event_key = key+'_action'

    def on_action(event):
        group = event['id'].removeprefix('category:')
        if event['action'] == 'targets':
            st.session_state.update(main_tabs='Rebalance', rebalance_tabs='Targets',
                                    exposure_target_mode='Category targets', targets_allocation_scope=group)
        else:
            st.session_state[event_key] = event['action'], group

    render_list(top, columns, key=key+'_tree', context=key, title='Contribution breakdown',
                children=children, initial_expanded=expanded, row_actions=True,
                on_open=on_action)


@st.dialog('Allocation details', width='large')
def _details_dialog(planner, draft):
    _allocation_details(planner, draft)


def _allocation_details(planner, draft):
    root = draft.root
    split = draft.splits[root]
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
    if draft.exclusions.get(root):
        st.caption('Method · Category exclusions')
    elif split.manual:
        st.caption('Method · Entered amounts')
    elif simple:
        st.caption('Method · Largest target gap')
    else:
        st.caption('Method · Target ranges and limits')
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
    if total > 0 and simple and not split.manual and planner.funding is None:
        candidates = sorted((e for e in entries if e.target > 0), key=lambda e: e.id)
        first = max(candidates, key=lambda e: e.target*total-e.current)
        sharing, solo, shared = sharing_thresholds(entries, first)
        thresholds = [('Second category starts sharing', None, sharing),
                      ('Target if funded alone', first.name, solo),
                      ('All targets with shared funding', None, shared)]
        figures = [(label, category, amount) for label, category, amount in thresholds
                   if amount is not None and amount > .005]
        if figures:
            st.dataframe(pd.DataFrame(figures, columns=['Threshold', 'Category', 'Total contribution']),
                         hide_index=True, width='stretch', column_config={
                             'Total contribution': st.column_config.NumberColumn(money_label('Approx. total contribution'),
                                 format=money_format(), help='Total new money in this scope at current prices, before purchase limits.')})

@st.dialog('Edit split', width='large')
def _split_dialog(planner, draft, names, key, signature, group):
    config, root = planner.config, draft.root
    budgets, buys = draft.budgets(), draft.purchases()
    st.subheader(names[group])
    issue = st.session_state.get(key+'_issues', {}).get(group)
    if issue:
        st.caption(str(issue))
    if group != root and not planner.required_count[group]:
        if st.button('Skip and keep as cash', key=key+'_skip_cash'):
            _apply_skip(planner, draft, st.session_state.get(key+'_issues', {}), key, signature, group, redistribute=False)
    children = config.children(group)
    members = tuple(planner.direct[group].position_id) if group in planner.direct else ()
    node_key = key + '_' + sha256(repr((group, tuple(b.id for b in children), members)).encode()).hexdigest()[:14]
    split = draft.splits.get(group)
    local_left = budgets[group] - (sum(split.amounts.values()) if split else 0)
    st.caption(f'Budget {money(budgets[group]/100)} · Left to assign {money(local_left/100)}')
    try:
        rules = _rules(children, node_key, draft.category_rules.get(group, LevelRules()))
    except RebalanceError as error:
        st.info(str(error))
        return
    entries = planner.destinations(draft, group, rules)
    unavailable = [b.name for b in children if not planner.buyable_count[b.id]]
    if unavailable:
        st.caption('No eligible purchases · ' + ', '.join(unavailable))
    amounts = split.amounts if split else {}
    if split and rules != split.rules:
        st.caption('Unapplied category limits')
    if entries:
        automatic = 'Saved priorities' if config.flexible(group) else 'Saved targets'
        incomplete = not config.flexible(group) and any(pd.isna(e.target) and not e.untargeted_cash for e in entries)
        if incomplete:
            st.caption('Incomplete target split')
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
                pins = new.purchases()
                if not manual:
                    pins = {pid: cents for pid, cents in pins.items() if planner.owner[pid] != group}
                new, issues = _complete_plan(planner, new, reviewed=pins)
                st.session_state[key+'_result'] = (signature, new)
                revisions = st.session_state.setdefault(key+'_edits', {})
                revisions[group] = revisions.get(group, 0) + 1
                st.session_state[key+'_issues'] = issues
                st.session_state.pop(key+'_skip_history', None)
                st.rerun()
            except RebalanceError as error:
                show_plan_error(error, config, informational=True)
        if split:
            if actions.button('Clear allocations' if group == root else 'Clear this split', key=node_key+'_clear'):
                _clear_split(key, draft, group, config, signature)
                st.rerun()
        if incomplete or isinstance(st.session_state.get(key+'_issues', {}).get(group), TargetSplitError):
            if actions.button('Edit saved targets', key=node_key+'_review'):
                st.session_state.update(main_tabs='Rebalance', rebalance_tabs='Targets', exposure_target_mode='Category targets',
                                        targets_allocation_scope=group)
                st.rerun()
    else:
        st.info('No investments available to buy in this category.')
