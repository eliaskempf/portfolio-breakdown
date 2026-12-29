"""Allocate a contribution one sibling group at a time."""
from dataclasses import replace
from hashlib import sha256

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.currency_display import money, money_format, money_label, reporting_currency
from portfolio_app.interface.shared.language import column_labels, format_message, localized_dialog, option_labels, preferences, tr
from portfolio_app.interface.shared.number_format import percentage
from portfolio_app.interface.shared.input_cache import cached_input
from portfolio_app.interface.shared.planning_ui import contribution_submit, open_category_targets, plan_message, priority_action, priority_shortcut, show_plan_error
from portfolio_app.interface.shared.view_state import persistent_editor
from portfolio_app.interface.shared.list_ui import ListColumn, render_list
from portfolio_app.interface.views.portfolio.rebalance_results_ui import open_impact
from portfolio_app.portfolio.level_planning import LevelPlanner, LevelRules
from portfolio_app.portfolio.level_routing import sharing_thresholds, unrestricted_categories
from portfolio_app.portfolio.rebalancing import RebalanceError, TargetSplitError, _positive_cents
from portfolio_app.interface.shared.planning_labels import planning_category_labels


def _cents(value, label):
    return 0 if pd.isna(value) or value == 0 else _positive_cents(value, label)


def _clear_split(key, draft, group, planner, signature):
    remove = planner.config.descendants(group) | {group}
    remaining = {node: split for node, split in draft.splits.items() if node not in remove}
    if group == draft.root:
        # Clear the split without discarding the funding decision that supplied its budget.
        st.session_state[key+'_result'] = (signature, planner.empty)
    else:
        exclusions = {p: ids for p, ids in draft.exclusions.items() if p not in remove}
        held = {p: amount for p, amount in draft.held_cash.items() if p not in remove}
        rules = {p: rule for p, rule in draft.category_rules.items() if p not in remove}
        skipped_positions = frozenset(pid for pid in draft.skipped_positions if planner.owner[pid] not in remove)
        st.session_state[key+'_result'] = (signature, replace(draft, splits=remaining, exclusions=exclusions,
                                                             held_cash=held, category_rules=rules, skipped_positions=skipped_positions))
    st.session_state.pop(key+'_skip_history', None)
    revisions = st.session_state.setdefault(key+'_edits', {})
    for node in remove:
        revisions[node] = revisions.get(node, 0) + 1
    st.session_state[key+'_issues'] = {node: issue for node, issue in st.session_state.get(key+'_issues', {}).items()
                                      if node not in remove}


def _rules(children, key, saved):
    if not children:
        return LevelRules()
    with st.popover(tr('Category limits')):
        maximum = st.number_input(tr('Maximum categories to fund'), min_value=0, max_value=len(children),
                                  value=saved.maximum_categories if saved.maximum_categories is not None else len(children), key=key+'_count')
        minimum = st.number_input(money_label(tr('Minimum per funded category')), min_value=0., value=saved.minimum/100,
                                  key=key+'_floor', help=tr('Applies to the new contribution in each selected category.'))
        overrides = {}
        if st.toggle(tr('Set individual minimums'), value=bool(saved.overrides), key=key+'_overrides'):
            data = pd.DataFrame({'Category': [b.name for b in children],
                                 'Minimum': [saved.overrides.get(b.id, float('nan'))/100 for b in children]})
            edited = persistent_editor(data, key=key+'_floors', hide_index=True, disabled=['Category'],
                column_config={**column_labels('Category'), 'Minimum': st.column_config.NumberColumn(money_label(tr('Minimum')), min_value=0.,
                                                                        help=tr('Blank uses the shared minimum.'))})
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
            target = format_message(' · Target {target:.1%}', target=entry.target) if pd.notna(entry.target) else ''
            values.append(row[i % 2].number_input(money_label(entry.name), min_value=0., value=float(amount),
                          step=.01, key=f'{key}_amount_{revision}_{i}', help=format_message('Current {current}{target}', current=money(entry.current), target=target)))
    else:
        edited = persistent_editor(frame, disabled=['Destination', 'Type', 'Current', 'Target'], hide_index=True,
                                   column_order=['Destination', 'Amount', 'Type', 'Current'],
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


def render_level_plan(valued, config, root, amount, options, *, signature, portfolio=None, missing_funding=False, recalculate=False):
    portfolio = valued if portfolio is None else portfolio
    workspace = st.session_state.get('portfolio_workspace_context', '')
    key = 'planning_level_' + sha256(
        repr((workspace, reporting_currency(), root)).encode()).hexdigest()[:14]
    calculate_key = 'planning_calculate' if not root else key+'_calculate'
    saved = st.session_state.get(key+'_result')
    current = saved and saved[0] == signature
    from portfolio_app.interface.views.onboarding.tour import demo_plan_requested
    requested, finish_progress = contribution_submit(root, calculate_key, current=current, disabled=missing_funding,
                                               auto_request=recalculate or (not current and (saved is not None or demo_plan_requested())))
    event = st.session_state.pop(key+'_action', None)
    submission = st.session_state.pop(key+'_split_submission', None)
    if submission and (not current or submission[0] != signature):
        st.warning(tr('Portfolio inputs changed. Reopen the split to review the updated plan.'))
        submission = None
    if saved and not current:
        del st.session_state[key+'_result']
        st.session_state.pop(key+'_issues', None)
        st.session_state.pop(key+'_skip_history', None)
    if missing_funding:
        return False
    if not current and not requested:
        failed = st.session_state.get(key+'_calculation_error')
        if failed and failed[0] == signature:
            st.error(plan_message(failed[1]))
            return True
        return False
    st.session_state.pop(key+'_calculation_error', None)
    try:
        planner = cached_input('level_planner', (workspace, reporting_currency(), signature),
                               lambda: LevelPlanner(valued, config, root, amount, portfolio=portfolio, **options),
                               immutable=True)
        draft = saved[1] if current else planner.empty
        if requested or not current:
            draft, issues = _complete_plan(planner, draft)
            st.session_state[key+'_result'] = (signature, draft)
            st.session_state[key+'_issues'] = issues
    except RebalanceError as error:
        st.session_state[key+'_calculation_error'] = (signature, error.with_traceback(None))
        st.error(plan_message(error))
        return True
    finally:
        finish_progress()
    draft, event = apply_split_submission(planner, draft, signature, key, event, submission)
    _level_results(planner, draft, portfolio, signature, key, event if current and not requested else None)
    return True


def apply_split_submission(planner, draft, signature, key, event, submission):
    if submission:
        _, group, rules, entered, selected = submission
        try:
            new = planner.distribute(draft, group, rules, manual=entered)
            pins = new.purchases()
            if entered is None:
                pins = {pid: cents for pid, cents in pins.items() if planner.owner[pid] != group}
            draft, issues = _complete_plan(planner, new, reviewed=pins)
        except RebalanceError as error:
            st.session_state[key+'_edit_error'] = error.with_traceback(None)
            st.session_state[key+'_edit_method'] = ('Enter amounts' if entered is not None else
                                                    'Saved priorities' if planner.config.flexible(group) else 'Saved targets')
            event = ('edit_position', selected) if selected is not None else ('edit', group)
        else:
            st.session_state[key+'_result'] = (signature, draft)
            revisions = st.session_state.setdefault(key+'_edits', {})
            revisions[group] = revisions.get(group, 0) + 1
            st.session_state[key+'_issues'] = issues
            st.session_state.pop(key+'_skip_history', None)
    return draft, event


def _level_results(planner, draft, portfolio, signature, key, event):
    config, root = planner.config, draft.root
    buys = draft.purchases()
    spent = sum(buys.values())
    pending = planner.pending(draft)
    with st.container(key='tour_plan_results'):
        counters = st.columns(2)
        counters[0].metric(tr('Provisionally allocated') if pending else tr('Allocated'), money(spent/100))
        counters[1].metric(tr('Unallocated'), money((draft.cents-spent)/100))
        if planner.posted is not None:
            if planner.funding in planner.owner and config.children(root):
                st.caption(tr('Budget basis · Available transfer'), help=tr('Category budgets assume the available transfer. Impact debits only proposed purchases.'))
            st.caption(format_message('Posted balance {posted} · After proposed purchases {planner_posted}', posted=money(planner.posted), planner_posted=money(planner.posted-spent/100)))
            if draft.cents/100 > planner.posted:
                st.caption(format_message('Budget above available cash · {cents}', cents=money(draft.cents/100-planner.posted)))
        for reason in pending:
            st.info(plan_message(reason))
        st.subheader(tr('Contribution breakdown'))
        with st.container(horizontal=True):
            level_actions(planner, draft, signature, key, pending)
        level_breakdown(planner, draft, signature, key, event)
        if event == ('impact', root) and not pending:
            before = portfolio.copy()
            in_scope = before.bucket_id.isin(config.descendants(root))
            effective = planner.rows.set_index('position_id').within_bucket_target
            before.loc[in_scope, 'within_bucket_target'] = before.loc[in_scope, 'position_id'].map(effective)
            open_impact(before, planner.after(draft), config, key=key+'_impact', scope=root,
                          purchase_ids=planner.purchase_ids, funding=planner.funding,
                          cash=(draft.cents-spent)/100 if planner.funding is None else 0.)


def level_actions(planner, draft, signature, key, pending):
    root, config = draft.root, planner.config
    def request(action):
        st.session_state[key+'_action'] = (action, root)

    st.button(tr('View impact'), disabled=bool(pending), key=key+'_preview',
              help=tr('Resolve provisional purchases first.') if pending else None,
              on_click=request, args=('impact',))
    st.button(tr('Edit split'), key=key+'_edit', on_click=request, args=('edit',))
    if config.children(root) and root in draft.splits:
        st.button(tr('Allocation details'), key=key+'_details', on_click=request, args=('details',))

    if st.session_state.get(key+'_skip_history'):
        st.button(tr('Undo last skip'), key=key+'_undo_skip', on_click=request, args=('undo',))
    elif any(draft.exclusions.values()) or draft.skipped_positions:
        st.button(tr('Reset skips and allocations'), key=key+'_clear', on_click=_clear_split,
                  args=(key, draft, root, planner, signature))


def level_breakdown(planner, draft, signature, key, event, *, collateral=()):
    root, config = draft.root, planner.config
    issues = st.session_state.get(key+'_issues', {})
    history = st.session_state.get(key+'_skip_history', [])
    previous_skips = history[-1][0].exclusions if history else {}
    undo_child = next((child for parent, ids in draft.exclusions.items() for child in ids
                       if child not in previous_skips.get(parent, ())), None) if history else None
    _show_breakdown(planner, draft, issues, key, undo_child, collateral)
    if event == ('details', root):
        _details_dialog(planner, draft)
    elif event:
        action, group = event
        if action in ('edit', 'edit_position'):
            selected = group if action == 'edit_position' else None
            if selected is not None:
                group = planner.owner[selected]
            if key+'_edit_error' not in st.session_state:
                st.session_state[key+'_edit_method'] = 'Enter amounts'
            _split_dialog(planner, draft, {'': tr('Portfolio'), **planning_category_labels(config)}, key, signature, group, selected)
        elif action in ('skip', 'keep', 'skip_position'):
            _apply_skip(planner, draft, issues, key, signature, group, action)
        elif action == 'undo' and history:
            st.session_state[key+'_result'] = signature, history[-1][0]
            st.session_state[key+'_issues'] = history[-1][1]
            st.session_state[key+'_skip_history'] = history[:-1]
            st.rerun()


def _apply_skip(planner, draft, issues, key, signature, child, action):
    try:
        if action == 'skip_position':
            new = planner.skip_position(draft, child)
            within = planner.config.descendants(planner.owner[child])
            new, refreshed = planner.distribute_ready(new, reviewed=draft.purchases(), within=within)
            remaining = {**{node: error for node, error in issues.items() if node not in within}, **refreshed}
        else:
            parent = next(b.parent for b in planner.config.buckets if b.id == child)
            new = planner.skip_category(draft, parent, child, redistribute=action == 'skip')
            if action == 'skip':
                new, remaining = _complete_plan(planner, new, reviewed=draft.purchases())
            else:
                remaining = {node: issue for node, issue in issues.items() if node in new.budgets()}
    except RebalanceError as error:
        st.info(plan_message(error))
        return
    st.session_state.setdefault(key+'_skip_history', []).append((draft, issues))
    st.session_state[key+'_result'] = signature, new
    st.session_state[key+'_issues'] = remaining
    st.rerun()


def _show_breakdown(planner, draft, issues, key, undo_child, collateral):
    config, root = planner.config, draft.root
    budgets = draft.budgets()
    total = draft.cents + sum(row['cents'] for row in collateral)
    skipped = {child for ids in draft.exclusions.values() for child in ids}
    unfunded = config.descendants(root) - budgets.keys() - skipped
    show_all = bool(unfunded) and st.checkbox(format_message('Show unfunded ({unfunded_count})', unfunded_count=len(unfunded)), key=key+'_unfunded')
    children, expanded = {}, []
    positions = planner.rows.set_index('position_id')
    skipped_owners = {planner.owner[pid] for pid in draft.skipped_positions}

    def note_for(group):
        issue = issues.get(group)
        if isinstance(issue, TargetSplitError):
            return tr('Incomplete targets')
        if str(issue) == 'No purchases under the remaining budget, minimums and trade limit.':
            return tr('No qualifying purchase')
        return plan_message(issue) if issue else ''

    def visit(group, name, funded_groups):
        identity = 'category:'+group
        rows, orders = [], []
        spent = 0
        held = draft.held_cash.get(group, 0)
        split = draft.splits.get(group)
        for (kind, pid), cents in (split.amounts.items() if split else ()):
            if kind == 'position':
                member = positions.loc[pid]
                actions = {'edit': tr('Edit purchase')}
                if pid not in planner.required:
                    actions['skip'] = tr('Skip purchase')
                orders.append(dict(id='position:'+pid, name=planner.names[pid], note=member.get('account', ''),
                                   purchase=cents/100, share=cents/total, unassigned=None, actions=actions))
                spent += cents
        count = len(orders)
        branches = config.children(group)
        reveal_priority = False
        for child in branches:
            if child.id in budgets or child.id in skipped or show_all:
                row, subtotal, child_held, child_count, needs_priority = visit(child.id, child.name, funded_groups)
                reveal_priority |= needs_priority
                count += child_count
                rows.append(row)
                spent += subtotal
                held += child_held
        rows.extend(orders)
        if rows:
            children[identity] = rows
            # A sibling purchase must not hide an actionable priority issue.
            if reveal_priority:
                expanded.append(identity)
            if count:
                funded_groups.append(identity)
        budget = budgets.get(group, 0)
        actions = {}
        if group in budgets and group != root:
            actions['edit'] = tr('Edit split')
        if group != root and budget and not planner.required_count[group]:
            actions['skip'] = tr('Skip and redistribute')
        issue = issues.get(group)
        if isinstance(issue, TargetSplitError):
            actions['targets'] = tr('Set targets')
        elif issue and (label := priority_action(issue)):
            actions['targets'] = label
            reveal_priority = True
        note = tr('Skipped') if group in skipped else note_for(group)
        if undo_child == group:
            actions['undo'] = tr('Undo')
        left = budget-spent-held
        return dict(id=identity, name=name, purchase=spent/100 if spent or (not budget and show_all) else None,
                    unassigned=left/100 if left else None, kept=held/100 or None, note=note, share=spent/total, actions=actions), spent, held, count, reveal_priority

    def top_row(group, name):
        funded_groups = []
        row, _, _, count, _ = visit(group, name, funded_groups)
        if count > 1 or (count and skipped_owners and not skipped_owners.isdisjoint(config.descendants(group))):
            expanded.extend(funded_groups)
        elif row['id'] in children and group in budgets and config.children(group) and not any(
                entry['id'].startswith('position:') for entry in children.get(row['id'], ())):
            expanded.append(row['id'])
        return row

    # Whole-portfolio rows start at the first category. Cash held at the root
    # is disjoint from all child subtotals and needs its own row.
    if root:
        top = [top_row(root, next(b.name for b in config.buckets if b.id == root))]
    else:
        top = [top_row(b.id, b.name) for b in config.children('')
               if b.id in budgets or b.id in skipped or show_all]
        root_split = draft.splits.get('')
        remaining = draft.cents - (sum(root_split.amounts.values()) if root_split else 0)
        if remaining:
            issue = issues.get('')
            top.append(dict(id='category:', name=tr('Whole portfolio'), purchase=None,
                            unassigned=(remaining-draft.held_cash.get('', 0))/100 or None,
                            kept=draft.held_cash.get('', 0)/100,
                            note=note_for(''),
                            actions={'targets': tr('Set targets')} if isinstance(issue, TargetSplitError) else {}))
    render_contribution_table(top, key, collateral, total, children=children, expanded=list(dict.fromkeys(expanded)),
                              show_kept=bool(draft.held_cash))


def render_contribution_table(top, key, collateral, total, *, children=None, expanded=(), show_kept=False):
    """Collateral participates in totals but has separate actions from category splits."""
    reserved = [dict(id='collateral:'+row['id'], name=row['name'], note=row['note'],
                     purchase=row['cents']/100, share=row['cents']/total, unassigned=None,
                     actions=row['actions']) for row in collateral]
    columns = [ListColumn('name', tr('Category / investment'), secondary='note'),
               ListColumn('purchase', money_label(tr('Allocated') if collateral else tr('To buy')),
                          numeric=True, share_bar='share',
                          help=tr('Shares include purchases and collateral additions.') if collateral else
                               tr('Proposed purchases as a share of the contribution.')),
               ListColumn('unassigned', money_label(tr('To assign')), numeric=True)]
    if show_kept:
        columns.append(ListColumn('kept', money_label(tr('Kept as cash')), numeric=True))
    event_key = key+'_action'

    def on_action(event):
        if event['id'].startswith('collateral:'):
            st.session_state[event_key] = event['action']+'_collateral', event['id'].removeprefix('collateral:')
            return
        if event['id'].startswith('position:'):
            st.session_state[event_key] = event['action']+'_position', event['id'].removeprefix('position:')
            return
        group = event['id'].removeprefix('category:')
        if event['action'] == 'targets':
            open_category_targets(group)
        else:
            st.session_state[event_key] = event['action'], group

    render_list(reserved + top, columns, key=key+'_tree', context=key, title=tr('Contribution breakdown'),
                children=children or {}, initial_expanded=expanded, default_sort='purchase', sort_children_only=True, row_actions=True,
                on_open=on_action)


@localized_dialog('Allocation details', width='large')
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
        st.caption(tr('Method · Category exclusions'))
    elif split.manual:
        st.caption(tr('Method · Entered amounts'))
    elif simple:
        st.caption(tr('Method · Largest target gap'))
    else:
        st.caption(tr('Method · Target ranges and limits'))
    frame = pd.DataFrame([{
        'Destination': e.name,
        'Before (%)': 100*before[e.key]/starting if starting else None,
        'Target (%)': 100*e.target if pd.notna(e.target) else None,
        'Budget': split.amounts.get(e.key, 0)/100,
        'If allocated (%)': 100*(e.current + split.amounts.get(e.key, 0)/100)/final if final else None
    } for e in entries])
    shares = ('Before (%)', 'Target (%)', 'If allocated (%)')
    regional = preferences().region == 'de-DE'
    if regional:
        frame = frame.style.format({**{name: lambda value: percentage(value, 2) for name in shares}, 'Budget': money}, na_rep='—')
    st.dataframe(frame, hide_index=True, width='stretch', column_config={
        **column_labels('Destination'),
        'Budget': st.column_config.NumberColumn(money_label(tr('Budget')), format=None if regional else money_format()),
        **{name: st.column_config.NumberColumn(tr(name), format=None if regional else '%.2f %%') for name in shares}})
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
            frame = pd.DataFrame(figures, columns=['Threshold before purchase limits', 'Category', 'Total contribution'])
            formats = {'Threshold before purchase limits': tr} if preferences().language != 'en' else {}
            if regional:
                formats['Total contribution'] = money
            st.dataframe(frame.style.format(formats) if formats else frame,
                         hide_index=True, width='stretch', column_config={**column_labels('Threshold before purchase limits', 'Category'),
                             'Total contribution': st.column_config.NumberColumn(money_label(tr('Approx. total contribution')),
                                 format=None if regional else money_format(), help=tr('Total new money in this scope at current prices, before purchase limits.'))})

@localized_dialog('Edit split', width='large')
def _split_dialog(planner, draft, names, key, signature, group, selected=None):
    config, root = planner.config, draft.root
    budgets, buys = draft.budgets(), draft.purchases()
    st.subheader(names[group])
    if error := st.session_state.pop(key+'_edit_error', None):
        show_plan_error(error, config, informational=True)
    issue = st.session_state.get(key+'_issues', {}).get(group)
    if issue and not isinstance(issue, TargetSplitError):
        if priority_action(issue):
            st.warning(plan_message(issue))
            priority_shortcut(issue, key + '_split')
        else:
            st.caption(plan_message(issue))
    children = config.children(group)
    members = tuple(planner.direct[group].position_id) if group in planner.direct else ()
    node_key = key + '_' + sha256(repr((group, tuple(b.id for b in children), members, selected)).encode()).hexdigest()[:14]
    split = draft.splits.get(group)
    local_left = budgets[group] - (sum(split.amounts.values()) if split else 0)
    st.caption(format_message('Budget {budgets} · Left to assign {local_left}', budgets=money(budgets[group]/100), local_left=money(local_left/100)))
    try:
        rules = _rules(children, node_key, draft.category_rules.get(group, LevelRules()))
    except RebalanceError as error:
        st.info(plan_message(error))
        return
    entries = planner.destinations(draft, group, rules)
    unavailable = [b.name for b in children if not planner.buyable_count[b.id]]
    if unavailable:
        st.caption(format_message('No eligible purchases · {categories}', categories=', '.join(unavailable)))
    amounts = split.amounts if split else {}
    if split and rules != split.rules:
        st.caption(tr('Unapplied category limits'))
    if entries:
        automatic = 'Saved priorities' if config.flexible(group) else 'Saved targets'
        incomplete = not config.flexible(group) and any(pd.isna(e.target) and not e.untargeted_cash for e in entries)
        manual = st.segmented_control(tr('Distribution'), ['Enter amounts', automatic], format_func=option_labels(), required=True,
                                      key=key+'_edit_method') == 'Enter amounts'
        if manual:
            entries = sorted(entries, key=lambda e: (e.key == ('position', selected), amounts.get(e.key, 0)), reverse=True)
        elif incomplete:
            st.caption(tr('Incomplete target split'))
        frame = pd.DataFrame([{'Destination': e.name, 'Type': 'Category' if e.kind == 'category' else 'Investment',
                               'Current': e.current, 'Target': None if config.flexible(group)
                               or pd.isna(e.target) else 100*e.target, 'Amount': amounts.get(e.key, 0)/100}
                              for e in entries])
        regional_preview = not manual and preferences().region == 'de-DE'
        number_format = None if regional_preview else '%.2f'
        columns = {**column_labels('Destination'), 'Current': st.column_config.NumberColumn(money_label(tr('After funding assumption') if planner.funding else tr('Current')), format=number_format),
                   'Target': st.column_config.NumberColumn(tr('Target (% of parent)'), format=number_format),
                   'Amount': st.column_config.NumberColumn(money_label(tr('Allocation')), min_value=0., step=.01)}
        if preferences().language != 'en':
            columns['Type'] = st.column_config.SelectboxColumn(tr('Type'), options=['Category', 'Investment'], format_func=option_labels())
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
                columns['Undistributed'] = st.column_config.NumberColumn(money_label(tr('Undistributed')), format=number_format)
            if regional_preview:
                # Only the read-only preview changes its numbers. Editors keep canonical numeric inputs.
                numeric = ['Current', 'Target', 'Amount', *(['Undistributed'] if 'Undistributed' in frame else [])]
                frame = frame.style.format({name: lambda value: format_message('{amount:.2f}', amount=value) for name in numeric}, na_rep='—')
            st.dataframe(frame, hide_index=True, column_config=columns, width='stretch')
        action = 'Allocate budget' if children else 'Suggest purchases'
        actions = st.container(horizontal=True)
        if actions.button(tr('Apply amounts') if manual else tr(action), type='primary', key=node_key+'_apply',
                          help=tr('Changing a category budget clears purchases previously assigned beneath it.')):
            try:
                entered = {k: _cents(v, 'allocation') for k, v in manual_amounts.items()} if manual else None
                # Refresh valuation and funding before applying the submitted amounts.
                st.session_state[key+'_split_submission'] = (signature, group, rules, entered, selected)
                st.rerun()
            except RebalanceError as error:
                show_plan_error(error, config, informational=True)
        if split:
            if actions.button(tr('Clear allocations') if group == root else tr('Clear this split'), key=node_key+'_clear'):
                _clear_split(key, draft, group, planner, signature)
                st.rerun()
        if incomplete or isinstance(st.session_state.get(key+'_issues', {}).get(group), TargetSplitError):
            if actions.button(tr('Edit saved targets'), key=node_key+'_review'):
                open_category_targets(group)
                st.rerun()
    else:
        st.info(tr('No investments available to buy in this category.'))
    if group != root and not planner.required_count[group]:
        if st.button(tr('Skip and keep as cash'), key=key+'_skip_cash'):
            st.session_state[key+'_action'] = ('keep', group)
            st.rerun()
