"""Strategic allocation setup and balance replacement controls."""
from portfolio_app.interface.shared.language import guide_link, column_labels, control_labels, localized_dialog, format_message, option_labels, tr
from datetime import date
from uuid import uuid4
from dataclasses import replace
from portfolio_app.interface.shared.planning_labels import planning_category_labels, style_editor_labels
from portfolio_app.portfolio.strategic import category_labels
from pathlib import Path

from hashlib import sha256

import pandas as pd
import streamlit as st
from portfolio_app.interface.shared.display_names import position_names
from portfolio_app.interface.shared.view_state import persistent_editor

from portfolio_app.portfolio.allocation import (Allocation, Bucket, migrate, migration_preview, save_allocation,
                                     target_plan_positions, validate_allocation)
from portfolio_app.portfolio.balances import patch_holdings, preview_replacement, replacement_changes
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.storage import revision


def render_balances(path, snapshot):
    st.subheader(tr('Update balances'))
    st.caption(tr('Replace current quantities and optional buy-ins. Holdings confirmation is separate from quote freshness.'))
    if snapshot.holdings.empty:
        return
    rows = snapshot.holdings.copy()
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.ledger.holding_commands import confirmation_status, convert_summaries
    from portfolio_app.ledger.security_history import effective_holdings
    journal, journal_revision = load_journal(path.parent)
    if rows.attrs.get('history_journal_revision', journal_revision) != journal_revision:
        st.warning(tr('History or holdings changed. Reload and review again.'))
        return
    if 'history_journal_revision' not in rows.attrs:
        rows = effective_holdings(rows, journal.securities)
    books = {b.position_id: b for b in journal.securities}
    linked = {link.position_id for link in journal.cash_links}
    managed = rows.loc[rows.position_id.isin(linked | {b.position_id for b in books.values() if b.active or b.records})]
    if not managed.empty:
        from portfolio_app.interface.views.positions.position_list import list_context
        labels = position_names(managed, account='always')
        with st.container(horizontal=True, vertical_alignment='bottom'):
            identity = (next(iter(labels)) if len(labels) == 1 else
                        st.selectbox(tr('Managed position'), list(labels), format_func=labels.get))
            cash = identity in linked
            route = dict(id=identity, context=list_context(path), revision=snapshot.revision,
                         action='details', history_target='accounts' if cash else 'transactions')
            st.button(tr('Open cash & financing') if cash else tr('Open transactions'),
                      on_click=st.session_state.update, kwargs={'position_edit_open_request': route})
    rows = rows.loc[~rows.position_id.isin(linked)].copy()
    if linked:
        st.caption(tr('Manage linked balances in Cash & financing.'))
    if rows.empty:
        return
    statuses = ['Cash' if row.get('instrument_type') == 'cash' else
                confirmation_status(row, books.get(row.position_id)) for _, row in rows.iterrows()]
    rows['coverage'] = [tr(status) for status in statuses]
    eligible = rows.loc[[s in ('Dated holding', 'Verify replacement date') for s in statuses]]
    if not eligible.empty and st.toggle(tr('Review dated holdings'), key=f'balance_convert_{snapshot.revision}_{journal_revision}'):
        st.caption(tr('Confirm the closing quantities and dates. Earlier returns remain unknown. No payment is recorded.'))
        names = position_names(eligible, account='separate')
        selected = []
        from portfolio_app.ledger.security_history import recorded_balance
        for _, row in eligible.iterrows():
            quantity, costs = recorded_balance(row, None)
            cost = ' + '.join(f"{part['amount']} {part['currency']}" if part['amount'] else '—' for part in costs)
            label = ' · '.join(filter(None, (names[row.position_id], row.account, row.holdings_confirmed_on,
                                             str(quantity), cost, row.coverage)))
            if st.checkbox(label, key=f'convert_{snapshot.revision}_{journal_revision}_{row.position_id}'):
                selected.append(row.position_id)
        if st.button(tr('Apply selected openings'), type='primary', disabled=not selected):
            try:
                convert_summaries(path, selected, expected_revision=snapshot.revision,
                                  expected_journal_revision=journal_revision)
            except (DataError, OSError) as exc:
                st.error(tr(str(exc)))
            else:
                st.rerun()
        return
    for column, default in [('holdings_confirmed_on', ''), ('acquisition_currency', '')]:
        if column not in rows:
            rows[column] = default
    total_buy_in = st.radio(tr('Buy-in entry'), ['Average per unit', 'Total buy-in'], format_func=option_labels(), help=tr('Enter average cost per unit or total cost of the remaining holding.'), horizontal=True,
                           key=f'balance_buy_in_mode_{path}') == 'Total buy-in'
    cost_field = 'total_buy_in' if total_buy_in else 'acquisition_price'
    if total_buy_in:
        rows['total_buy_in'] = rows.shares * rows.acquisition_price
    generation_key = f'balance_generation_{path}'
    generation = st.session_state.get(generation_key, 0)
    key = f'balance_editor_{path}_{snapshot.revision}_{journal_revision}_{cost_field}_{generation}'
    fields = ['shares', cost_field, 'acquisition_currency', 'holdings_confirmed_on']
    with st.form(key):
        names = position_names(rows, account='separate')
        edited = persistent_editor(rows[['position_id', 'name', 'account', 'coverage', *fields]],
                                display_style=lambda data: style_editor_labels(data, 'name', names),
                                key=key + '_rows', hide_index=True,
                                disabled=['position_id', 'name', 'account', 'coverage'], width='stretch',
                                column_config={**column_labels('name', 'account'), 'coverage': tr('History'), 'position_id': None, 'shares': st.column_config.NumberColumn(tr('Quantity'), help=tr('Number of held units, including fractional quantities.'), min_value=0., format='%.10f'),
                                               cost_field: st.column_config.NumberColumn(tr('Total buy-in (optional)') if total_buy_in else tr('Average buy-in (optional)'), min_value=0., format='%.8f',
                                                                                        help=tr('Cost of the quantity currently held, in the buy-in currency.') if total_buy_in else None),
                                               'acquisition_currency': tr('Buy-in currency'),
                                               'holdings_confirmed_on': tr('Holdings confirmed (YYYY-MM-DD)')})
        confirm_today = st.checkbox(tr('Confirm all displayed balances as of today'), help=tr('Mark today as the date these quantities were checked against your records.'), key=key+'_confirm_today')
        preview = st.form_submit_button(tr('Preview changes'), type='primary')
    review_key = key, tuple(rows.position_id)
    if preview:
        try:
            changes = replacement_changes(edited, rows, total_buy_in=total_buy_in,
                                          confirmed_on=date.today().isoformat() if confirm_today else None)
            differences = preview_replacement(path, changes, expected_revision=snapshot.revision, expected_journal_revision=journal_revision)
            st.session_state['balance_pending_review'] = review_key, changes, differences
        except (DataError, OSError) as exc:
            _dismiss_balance_review()
            st.error(tr(str(exc)))
    pending = st.session_state.get('balance_pending_review')
    if pending:
        if pending[0] == review_key:
            _balance_review(path, snapshot.revision, journal_revision, rows, *pending[1:], key, generation_key)
        else:
            _dismiss_balance_review()


def _dismiss_balance_review():
    st.session_state.pop('balance_pending_review', None)


@localized_dialog('Preview balance changes', width='large', on_dismiss=_dismiss_balance_review)
def _balance_review(path, reviewed_revision, journal_revision, rows, changes, differences, key, generation_key):
    changed_ids = {position_id for position_id, *_ in differences}
    unchanged = len(rows) - len(changed_ids)
    st.write(format_message('{changed_ids_count} changed · {unchanged} unchanged',
        changed_ids_count=len(changed_ids), unchanged=unchanged))
    if differences:
        labels = {'shares': 'Quantity', 'acquisition_price': 'Average buy-in per unit',
                  'acquisition_currency': 'Buy-in currency', 'holdings_confirmed_on': 'Confirmation date'}
        positions = rows.set_index('position_id')
        names = position_names(rows, account='separate')
        entries = [{'Holding': names[identity], 'Account': positions.at[identity, 'account'],
                    'Field': labels[field], 'Saved': before or '—', 'Proposed': after or '—',
                    'Unit change': f'{delta:+f}' if delta is not None else '—'}
                   for identity, field, before, after, delta in differences]
        from portfolio_app.interface.shared.language import preferences
        frame = pd.DataFrame(entries)
        shown = frame.style.format({'Field': tr}) if preferences().language != 'en' else frame
        st.dataframe(shown, hide_index=True, width='stretch', column_config=column_labels(*frame.columns))
    st.caption(tr('Only changed rows are saved. A later balance restarts performance and replaces the remaining lots. Cash stays unchanged.'))
    with st.container(horizontal=True):
        if st.button(tr('Save replacement balances'), type='primary'):
            try:
                from portfolio_app.workspace.workspace_lock import workspace_lock
                with workspace_lock(path.parent):
                    patch_holdings(path, changes, expected_revision=reviewed_revision, replacement=True,
                                   expected_journal_revision=journal_revision)
            except (DataError, OSError) as exc:
                st.error(tr(str(exc)))
            else:
                _dismiss_balance_review()
                st.session_state['portfolio_save_notice'] = 'Replacement balances saved.'
                st.rerun()
        if st.button(tr('Back to editing')):
            _dismiss_balance_review()
            st.rerun()
        if st.button(tr('Discard changes'), type='tertiary', on_click=_discard_draft, args=(key,)):
            _dismiss_balance_review()
            # Give the mounted grid a fresh widget identity as well as clearing its server draft.
            st.session_state[generation_key] = st.session_state.get(generation_key, 0) + 1
            st.rerun()


def _discard_draft(key):
    st.session_state.get('targets_drafts', {}).pop(key, None)
    for store in ('view_editor_drafts', 'view_editor_bases'):
        for widget in list(st.session_state.get(store, {})):
            if widget.startswith(key):
                st.session_state[store].pop(widget, None)
    for widget in list(st.session_state):
        if widget.startswith(key):
            del st.session_state[widget]


def _bucket_editor(config, key, holdings=None, *, migration=False):
    labels = category_labels(config)
    parent_labels = control_labels({'': tr('Portfolio')}, planning_category_labels(config))
    parent_options = {'Portfolio': parent_labels[''], **{text: parent_labels[key] for key, text in labels.items()}}
    frame = pd.DataFrame([{'ID': b.id, 'Name': b.name, 'Parent': labels.get(b.parent, 'Portfolio'),
                           'Target (% of parent)': None if b.target is None else 100 * b.target,
                           'Protect from selling': b.sell_protected} for b in config.buckets],
                         columns=['ID', 'Name', 'Parent', 'Target (% of parent)', 'Protect from selling'])
    frame['Target (% of parent)'] = pd.to_numeric(frame['Target (% of parent)'])
    drafts = st.session_state.setdefault('targets_drafts', {})
    draft = drafts.setdefault(key, {'rows': frame, 'generation': 0})
    def add_to_draft():
        # Record the submitted form before a following Save can interrupt the render.
        name = st.session_state[key + '_add_name'].strip()
        if not name:
            draft['add_error'] = 'Enter a category name.'
            return
        parent = st.session_state[key + '_add_parent']
        row = {'ID': uuid4().hex, 'Name': name, 'Parent': labels.get(parent, 'Portfolio'),
               'Target (% of parent)': st.session_state[key + '_add_target'],
               'Protect from selling': st.session_state[key + '_add_protected']}
        draft['rows'] = pd.concat([draft['rows'], pd.DataFrame([row])], ignore_index=True)
        draft['generation'] += 1

    add, delete, _ = st.columns([1, 1, 3])
    with add.popover(tr('Add category'), help=tr('Add a category to the draft hierarchy; save to make it persistent.'), width='stretch'):
        with st.form(key + '_add'):
            st.text_input(tr('Category name'), help=tr('Display name for this category in charts and target editors.'), key=key + '_add_name')
            st.selectbox(tr('Parent category'), ['', *labels], format_func=parent_labels.get,
                         help=tr('Save a new category before selecting it as a parent.'), key=key + '_add_parent')
            st.number_input(tr('Target (% of parent)'), help=tr('Desired share of the parent category; top-level categories use the whole portfolio.'),
                            min_value=0., max_value=100., value=None, key=key + '_add_target')
            st.toggle(tr('Protect from selling'), help=tr('Prevent sell suggestions when rebalancing this category or its descendants.'),
                      key=key + '_add_protected')
            st.form_submit_button(tr('Add to draft'), on_click=add_to_draft)
            if error := draft.pop('add_error', None):
                st.error(tr(error))
    with delete.popover(tr('Delete categories'), help=tr('Choose categories to remove from the draft hierarchy.'), width='stretch'):
        names = dict(zip(draft['rows'].ID, draft['rows'].Name))
        selected = st.multiselect(tr('Categories to delete'), list(names), help=tr('Select the categories to remove; review the remaining hierarchy before saving.'), format_func=lambda v: parent_labels.get(v, names[v]),
                                  key=key + '_delete_selection')
        if st.button(tr('Remove from draft'), help=tr('Remove the selected categories from this unsaved draft.'), disabled=not selected, key=key + '_delete'):
            try:
                candidate = _config_from_rows(draft['rows'], config, migration=migration)
                candidate = Allocation(tuple(b for b in candidate.buckets if b.id not in selected))
                validate_allocation(candidate, holdings)
            except (DataError, ValueError) as exc:
                st.error(format_message('Move positions and child categories before deleting. {error}', error=tr(str(exc))))
            else:
                draft['rows'] = draft['rows'].loc[~draft['rows'].ID.isin(selected)].reset_index(drop=True)
                draft['generation'] += 1
                st.session_state.pop(key + '_delete_selection', None)
                st.rerun()
    edited = persistent_editor(draft['rows'], num_rows='fixed', hide_index=True, width='stretch', height='content',
        key=f"{key}_rows_{draft['generation']}", disabled=['ID'] if migration else ['ID','Target (% of parent)'],
        column_config={'ID': None, 'Name': st.column_config.TextColumn(tr('Name'), required=True),
            'Parent': st.column_config.SelectboxColumn(tr('Parent'), options=['Portfolio', *labels.values()], required=True,
                format_func=parent_options.get),
            'Target (% of parent)': None if not migration else st.column_config.NumberColumn(tr('Target (% of parent)'), min_value=0., max_value=100.,
                help=tr('Blank means unspecified; zero is an explicit target. Sibling targets should total 100%.')),
            'Protect from selling': st.column_config.CheckboxColumn(tr('Protect from selling')) if migration else None})
    draft['rows'] = edited
    if migration:
        _category_summary(edited, holdings, config)
    return edited


def _config_from_rows(rows, config, *, migration=False):
    labels = {value: key for key, value in category_labels(config).items()}
    existing = {b.id: b for b in config.buckets}

    def text(value):
        return '' if pd.isna(value) else str(value).strip()
    buckets = []
    for _, row in rows.iterrows():
        name = text(row['Name'])
        parent = text(row['Parent'])
        if not name:
            raise DataError('Each category needs a name. Use Delete categories to remove a category.')
        if parent not in {'Portfolio', *labels}:
            raise DataError('Choose an existing parent category.')
        key = text(row['ID']) or uuid4().hex
        target = None if pd.isna(row['Target (% of parent)']) else float(row['Target (% of parent)']) / 100
        # Existing weights and protection have their own editors. A hierarchy
        # draft must not restore stale hidden cells after a settings change.
        previous = existing.get(key)
        if previous is None or migration:
            protected = False if pd.isna(row['Protect from selling']) else bool(row['Protect from selling'])
            previous = replace(previous or Bucket(key, name), target=target, sell_protected=protected)
        buckets.append(replace(previous, name=name, parent=labels.get(parent, '')))
    return Allocation(tuple(buckets), config.version)


def category_position_editor(positions, config, *, key, extra=(), filtered=False):
    labels = category_labels(config)
    choices = {label: identity for identity, label in labels.items() if identity in config.descendants()}
    display_labels = control_labels({'*': tr('All categories'), '': tr('Unassigned')}, planning_category_labels(config))
    category_options = {'Unassigned': display_labels[''], **{label: display_labels[key] for label, key in choices.items()}}
    display = positions.copy()
    display['Category'] = display.bucket_id.map(labels).fillna('Unassigned')
    columns = ['position_id', 'name', *extra, 'Category', 'within_bucket_target']
    drafts = st.session_state.setdefault('targets_drafts', {})
    draft = drafts.setdefault(key, {'rows': display[columns], 'generation': 0, 'filter': '*'})
    selected = '*'
    if filtered:
        options = ['*', *sorted(config.descendants(), key=labels.get)]
        if draft['rows'].Category.eq('Unassigned').any():
            options.append('')
        if st.session_state.get(key + '_filter', '*') not in options:
            st.session_state[key + '_filter'] = '*'
        selected = st.selectbox(tr('Position category'), options, help=tr('Show positions in the selected category.'),
            format_func=display_labels.get, key=key + '_filter')
    if selected != draft['filter']:
        draft['generation'] += 1
        draft['filter'] = selected
    rows = draft['rows']
    visible = rows if selected == '*' else rows.loc[rows.Category.eq(labels.get(selected, 'Unassigned'))]
    names = position_names(positions, account='separate')
    edited = persistent_editor(visible.reset_index(drop=True), hide_index=True, width='stretch', height='content', num_rows='fixed',
        display_style=lambda data: style_editor_labels(data, 'name', names),
        disabled=['position_id', 'name', *extra], key=f"{key}_rows_{draft['generation']}",
        column_config={**column_labels(*extra), 'position_id': None, 'name': tr('Investment'), 'account': tr('Account'),
            'Category': st.column_config.SelectboxColumn(tr('Category'), options=['Unassigned', *choices], required=True,
                format_func=category_options.get),
            'within_bucket_target': None if filtered else st.column_config.NumberColumn(tr('Target (% of category)'), min_value=0., max_value=100.,
                help=tr('Blank means unspecified; zero is an explicit target.'))})
    # Assignment by identity also preserves deliberately cleared target cells.
    merged = rows.set_index('position_id')
    merged.loc[edited.position_id, ['Category', 'within_bucket_target']] = edited.set_index('position_id')[['Category', 'within_bucket_target']]
    draft['rows'] = merged.reset_index()
    result = draft['rows'].copy()
    result['bucket_id'] = result.Category.map(choices).fillna('')
    return result


def render_allocation_editor(path: Path, snapshot, config):
    from portfolio_app.portfolio.target_edit import target_holdings
    snapshot = replace(snapshot, holdings=target_holdings(snapshot.holdings))
    with st.container(horizontal=True, vertical_alignment='center'):
        st.subheader(tr('Categories and targets'))
        guide_link('User guide', 'allocation/')
    config_path = path.parent / 'allocation.yaml'
    stamp = revision(config_path)
    if config is None:
        from portfolio_app.interface.views.portfolio.target_dialog import request_target_edit, render_target_dialog
        if not snapshot.holdings.empty:
            st.button(tr('Edit targets'), key='targets_edit_capital', icon=':material/edit:',
                      on_click=request_target_edit, args=(path.parent,None,''),
                      help=tr('Edit whole-portfolio position targets.'))
        render_target_dialog(path.parent)
        proposed, preview = migration_preview(snapshot.holdings)
        has_saved_targets = preview.target_allocation.notna().any()
        if has_saved_targets:
            st.info(tr('Saved whole-portfolio target numbers are copied as percentages of their new categories. '
                    'The original targets stay in the holdings file. Category targets start blank.'))
        else:
            st.info(tr('Set up categories to organize your positions and plan allocations.'))
        rows = _bucket_editor(proposed, f'targets_migration_categories_{snapshot.revision}', preview, migration=True)
        if proposed.buckets:
            st.caption(tr('Review the proposed categories and position assignments before enabling allocation.'))
        preview = preview.copy()
        extra = ['portfolio']
        if has_saved_targets:
            preview['Legacy target (% of portfolio)'] = preview.target_allocation * 100
            extra.append('Legacy target (% of portfolio)')
        preview['within_bucket_target'] *= 100
        edited = category_position_editor(preview, proposed, key=f'targets_migration_positions_{snapshot.revision}', extra=extra)
        st.caption(tr('You can enable allocation with incomplete targets. Plans that depend on those targets require complete totals.'))
        assignments = edited.set_index('position_id')
        preview['bucket_id'] = preview.position_id.map(assignments.bucket_id).fillna('')
        preview['within_bucket_target'] = preview.position_id.map(assignments.within_bucket_target)
        _target_summary(target_plan_positions(preview, proposed), proposed)
        if st.button(tr('Enable reviewed allocation'), help=tr('Save these categories, assignments and targets.'), type='primary'):
            try:
                candidate = _config_from_rows(rows, proposed, migration=True)
                preview['within_bucket_target'] /= 100
                migrate(path, candidate, preview, expected_revision=snapshot.revision)
            except (DataError, OSError, ValueError) as exc:
                st.error(tr(str(exc)))
            else:
                st.rerun()
        return
    from portfolio_app.interface.views.portfolio.category_editor import render_category_settings, render_priorities
    from portfolio_app.interface.views.portfolio.target_dialog import request_target_edit, render_target_dialog
    from portfolio_app.interface.shared.number_format import percentage

    if st.session_state.get('targets_structure_open'):
        with st.container(key='targets_maintenance'):
            _manage_categories(path, snapshot, config, stamp)
        return
    if created := st.session_state.pop('targets_created_category', None):
        st.session_state['targets_allocation_scope'] = created
    names = control_labels({'': tr('Portfolio')}, planning_category_labels(config))
    if st.session_state.get('targets_allocation_scope', '') not in names:
        st.session_state['targets_allocation_scope'] = ''
    with st.container(key='tour_category_targets'):
        scope = st.selectbox(tr('Allocation category'), list(names), format_func=names.get, key='targets_allocation_scope')
    node = next((b for b in config.buckets if b.id == scope), None)
    dirty = False
    with st.container(key='tour_position_targets'):
        if node and node.allocation_mode == 'flexible':
            parent = names[node.parent]
            share = tr('Unset') if node.target is None else percentage(node.target * 100, 2)
            with st.container(horizontal=True, vertical_alignment='center'):
                st.caption(format_message('Flexible · {share} of {parent}', share=share, parent=parent))
                edit = st.empty()
            direct = snapshot.holdings.loc[snapshot.holdings.bucket_id.eq(scope)]
            dirty = render_priorities(path, snapshot, config, stamp, node, direct)
            edit.button(tr('Edit parent split'), icon=':material/edit:', key='targets_edit_capital',
                        on_click=request_target_edit, args=(path.parent, config, scope), disabled=dirty)
        else:
            _target_split(path, snapshot, config, stamp, scope)

    if not dirty:
        if node:
            render_category_settings(path, snapshot, config, stamp, node)
        st.button(tr('Manage categories'), icon=':material/account_tree:', on_click=st.session_state.update,
                  kwargs={'targets_structure_open': True})
    render_target_dialog(path.parent)


def _target_split(path, snapshot, config, stamp, scope):
    from portfolio_app.interface.views.portfolio.category_editor import render_create_category
    from portfolio_app.interface.views.portfolio.target_dialog import request_target_edit, target_split_status
    from portfolio_app.portfolio.target_edit import capital_target_rows, participating_targets
    from portfolio_app.interface.shared.list_ui import ListColumn, render_list

    holdings = snapshot.holdings
    records = capital_target_rows(config, scope, holdings)
    if not records:
        st.caption(tr('No members in this category.'))
        return
    frame = pd.DataFrame(records).sort_values('Target', ascending=False, kind='stable', ignore_index=True)
    by_id = {b.id: b for b in config.children(scope)}
    direct = holdings.loc[holdings.bucket_id.eq(scope)] if scope else holdings.iloc[:0]
    labels = position_names(holdings if not config.buckets else direct, account='separate')
    flexible = {b.id for b in by_id.values() if b.allocation_mode == 'flexible'}
    if flexible:
        members = holdings.loc[holdings.bucket_id.isin(flexible)]
        priorities = position_names(members)
        counts = members.bucket_id.value_counts()

    rows = []
    for item in frame.itertuples():
        actions = {}
        name, note = item.Investment, item.Account
        if item.kind == 'position':
            name = labels.get(item.identity, name)
        elif item.identity in flexible:
            group = by_id[item.identity]
            actions['priorities'] = tr('Buy and sell priorities')
            note = tr('Flexible')
            if counts.get(group.id, 0) > 1:
                buy = (format_message('Buy first · {name}', name=priorities[group.buy_priority[0]])
                       if group.buy_priority else tr('Buy priority unset'))
                sell = (format_message('Sell first · {name}', name=priorities[group.sell_priority[0]])
                        if group.sell_priority else tr('Sell priority unset'))
                note = ' · '.join((note, buy, sell))
        else:
            actions['open'] = tr('Open category')
        rows.append(dict(id=item.kind + ':' + item.identity, name=name, note=note,
                         target=None if pd.isna(item.Target) else item.Target, actions=actions))

    def enter(event):
        st.session_state['targets_allocation_scope'] = event['id'].removeprefix('category:')

    render_list(rows, [ListColumn('name', tr('Category or investment') if by_id else tr('Investment'), secondary='note'),
                       ListColumn('target', tr('Target (%)'), numeric=True)],
                key='targets_split', context='targets_split_' + scope, title=tr('Category targets'),
                row_actions=bool(by_id), on_open=enter if by_id else None)
    with st.container(horizontal=True, vertical_alignment='center'):
        st.caption(target_split_status(participating_targets(frame, holdings))[1])
        st.button(tr('Edit targets'), icon=':material/edit:', key='targets_edit_capital', on_click=request_target_edit,
                  args=(path.parent, config, scope))
        if not direct.empty:
            render_create_category(path, snapshot, config, stamp, scope, direct)


def _manage_categories(path, snapshot, config, stamp):
    config_path = path.parent / 'allocation.yaml'
    st.button(tr('Back to targets'), icon=':material/arrow_back:', on_click=st.session_state.update,
              kwargs={'targets_structure_open': False})
    tasks = ['Edit categories', 'Move positions']
    if st.session_state.get('targets_manage_task') not in tasks:
        st.session_state['targets_manage_task'] = tasks[0]
    task = st.segmented_control(tr('Category management'), tasks, format_func=option_labels(), required=True,
                                key='targets_manage_task', label_visibility='collapsed')
    if task == 'Edit categories':
        structure = [(b.id, b.name, b.parent) for b in config.buckets]
        editor_revision = sha256(repr((config_path, config.version, structure)).encode()).hexdigest()
        category_key = f'targets_categories_{editor_revision}_{snapshot.revision}'
        rows = _bucket_editor(config, category_key, snapshot.holdings)
        save, discard, _ = st.columns([1, 1, 3])
        discard.button(tr('Discard changes'), help=tr('Restore the saved values and discard this editor’s changes.'), key=category_key + '_discard', on_click=_discard_draft, args=(category_key,))
        if save.button(tr('Save categories'), help=tr('Save the reviewed changes to the category hierarchy.'), type='primary'):
            try:
                if revision(path) != snapshot.revision:
                    raise DataError('Positions changed. Reload before saving categories.')
                save_allocation(config_path, _config_from_rows(rows, config), snapshot.holdings, stamp)
            except (DataError, OSError, ValueError) as exc:
                st.error(tr(str(exc)))
            else:
                _discard_draft(category_key)
                st.session_state['portfolio_save_notice'] = 'Categories saved.'
                st.rerun()
        return
    if snapshot.holdings.empty or not config.descendants():
        st.caption(tr('Add positions and categories to make an assignment.'))
        return
    if config.version == 3:
        render_bulk_bucket_assignment(path, snapshot, config, stamp)
        return
    with st.popover(tr('Move several to one category')):
        render_bulk_bucket_assignment(path, snapshot, config, stamp)
    positions = snapshot.holdings.copy()
    positions['bucket_id'] = positions.get('bucket_id', '')
    positions['within_bucket_target'] = positions.get('within_bucket_target', float('nan')) * 100
    position_key = f'targets_positions_{snapshot.revision}_{stamp}'
    edited = category_position_editor(positions, config, key=position_key, extra=['account'], filtered=True)
    before = snapshot.holdings.set_index('position_id').bucket_id
    moves = {r.position_id:r.bucket_id for r in edited.itertuples() if before[r.position_id] != r.bucket_id}
    choice = _moved_targets(snapshot.holdings, moves, position_key)
    save, discard, _ = st.columns([1, 1, 3])
    discard.button(tr('Discard changes'), help=tr('Restore the saved values and discard this editor’s changes.'), key=position_key + '_discard', on_click=_discard_draft, args=(position_key,))
    if save.button(tr('Save assignments'), help=tr('Save the reviewed category assignments.'), type='primary', disabled=not moves or choice is None):
        try:
            if revision(config_path) != stamp:
                raise DataError('Category settings changed. Reload before saving.')
            candidate = snapshot.holdings.copy()
            changes = edited.set_index('position_id')
            candidate['bucket_id'] = candidate.position_id.map(changes.bucket_id).fillna('')
            validate_allocation(config, candidate)
            updates = {pid:{'bucket_id':destination} for pid,destination in moves.items()}
            if choice == 'Clear targets':
                for update in updates.values():
                    update['within_bucket_target'] = None
            patch_holdings(path, updates, expected_revision=snapshot.revision)
        except (DataError, OSError) as exc:
            st.error(tr(str(exc)))
        else:
            _discard_draft(position_key)
            st.session_state['portfolio_save_notice'] = 'Assignments saved.'
            st.rerun()


def _moved_targets(holdings, moves, key):
    affected = holdings.loc[holdings.position_id.isin(moves) & holdings.within_bucket_target.notna()]
    if affected.empty:
        return 'Keep percentages'
    signature = sha256(repr(sorted(moves.items())).encode()).hexdigest()[:12]
    return st.radio(tr('Targets after moving'), ['Keep percentages','Clear targets'], format_func=option_labels(), index=None, horizontal=True,
                    key=f'{key}_moved_targets_{signature}',
                    help=tr('A kept percentage applies to the new category. Clearing leaves the target unspecified.'))


def render_bulk_bucket_assignment(path, snapshot, config, stamp):
    labels = position_names(snapshot.holdings, account='always')
    key = f'bulk_bucket_positions_{path}_{snapshot.revision}'
    current = st.session_state.get(key, [])
    all_button, clear_button, _ = st.columns([1, 1, 3])
    all_button.button(tr('Select all'), disabled=len(current) == len(labels), help=tr('Select every displayed position for this operation.'), on_click=lambda: st.session_state.update({key: list(labels)}))
    clear_button.button(tr('Clear selection'), disabled=not current, help=tr('Deselect all positions without changing saved data.'), on_click=lambda: st.session_state.update({key: []}))
    selected = st.multiselect(tr('Positions to assign'), list(labels), help=tr('Choose the holdings whose category assignment should change.'), format_func=labels.get, key=key)
    names = planning_category_labels(config)
    destination = st.selectbox(tr('Destination category'), sorted(config.descendants()),
                               format_func=lambda value: names[value],
                               help=tr('Choose the category that will own these positions.'), key=key + '_destination')
    changes = snapshot.holdings.loc[snapshot.holdings.position_id.isin(selected) &
                                    snapshot.holdings.bucket_id.ne(destination), 'position_id'].tolist()
    hint = (tr('Select positions to assign.') if not selected else tr('These positions are already in this category.')
            if not changes else tr('Save the changed category assignments to holdings.'))
    choice = _moved_targets(snapshot.holdings, dict.fromkeys(changes,destination), key)
    unit = tr('position') if len(changes) == 1 else tr('positions')
    if st.button(format_message('Assign {changes_count} {unit}', changes_count=len(changes), unit=unit), help=hint, disabled=not changes or choice is None, type='primary'):
        try:
            if revision(path.parent / 'allocation.yaml') != stamp:
                raise DataError('Category settings changed. Reload before assigning positions.')
            from portfolio_app.portfolio.category_commands import move_category_positions
            move_category_positions(path.parent, config, changes, destination, clear_targets=choice == 'Clear targets',
                                    holdings_revision=snapshot.revision, allocation_revision=stamp)
        except (DataError, OSError) as exc:
            st.error(tr(str(exc)))
        else:
            st.rerun()


def _incomplete_targets(name, total, missing):
    if missing:
        return format_message('{name}: {total:.2f}% assigned · {missing} missing targets',
                              name=name, total=total, missing=missing)
    return format_message('{name}: {total:.2f}% assigned · needs 100%', name=name, total=total)


def _category_summary(rows, holdings=None, config=None):
    issues = []
    complete = 0
    owners = {label: key for key, label in category_labels(config).items()} if config else {}
    display_labels = planning_category_labels(config) if config else {}
    if holdings is not None and config is not None:
        holdings = target_plan_positions(holdings, config)
    for parent, children in rows.groupby('Parent', sort=False, dropna=False):
        missing = int(children['Target (% of parent)'].isna().sum())
        total = children['Target (% of parent)'].sum()
        owner = owners.get(parent)
        if holdings is not None and owner:
            direct = holdings.loc[holdings.bucket_id.eq(owner)]
            total += direct.within_bucket_target.sum()*100
            missing += int(direct.within_bucket_target.isna().sum())
        if not missing and abs(total - 100) < 1e-7:
            complete += 1
        else:
            issues.append(_incomplete_targets(display_labels[owner] if owner else (tr('Portfolio') if parent == 'Portfolio' else parent), total, missing))
    if issues:
        st.caption(' / '.join(issues))
    elif complete:
        st.caption(tr('Category targets total 100% within each parent.'))


def _target_summary(positions, config):
    names = planning_category_labels(config)
    issues = []
    for bucket in sorted(config.descendants(), key=names.get):
        if config.flexible(bucket):
            continue
        rows = positions.loc[positions.bucket_id.eq(bucket)]
        missing = int(rows.within_bucket_target.isna().sum())
        total = float(rows.within_bucket_target.sum())
        for child in config.children(bucket):
            if child.target is None:
                missing += 1
            else:
                total += child.target*100
        if rows.empty and not config.children(bucket):
            issues.append(format_message('{name}: no positions · planned capacity', name=names[bucket]))
        elif missing or abs(total - 100) >= 1e-7:
            issues.append(_incomplete_targets(names[bucket], total, missing))
    unassigned = int(positions.bucket_id.eq('').sum())
    if unassigned:
        issues.append(format_message('{count} unassigned position(s) · choose a category', count=unassigned))
    if issues:
        st.caption(' / '.join(issues))
    elif config.descendants():
        st.caption(tr('Position targets total 100% in each category.'))
