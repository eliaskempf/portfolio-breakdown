"""One reconciliation screen for manual, PDF and CSV transaction histories."""
from portfolio_app.interface.shared.language import format_message, tr
from dataclasses import dataclass
from decimal import Decimal
from types import SimpleNamespace

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.import_state import review_control
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.ingestion.transaction_csv import digest


@dataclass(frozen=True)
class ReviewPreview:
    journal: object
    comparisons: tuple
    cash: tuple = ()
    matches: tuple = ()
    editable: frozenset = frozenset()
    known_positions: frozenset = frozenset()
    checkpoints: tuple = ()
    warnings: tuple = ()
    starting_note: str = ''
    excluded: int = 0


def comparison_status(item):
    old, new = Decimal(item['before_quantity']), Decimal(item['after_quantity'])
    tolerance = min(Decimal('1e-9'), abs(old)*Decimal('1e-9'))
    if abs(old-new) > tolerance:
        return 'Units differ'
    before, after = item['before_cost'], item['after_cost']
    if before is not None and after is None:
        return 'Units match · cost becomes unknown'
    if before is None or after is None:
        return 'Units match · cost unavailable'
    if abs(Decimal(str(before))-Decimal(str(after))) > Decimal('.01'):
        return 'Units match · cost differs'
    return 'Units and cost match'


def _groups(matches):
    groups = []
    for position, first, second in matches:
        members = {first, second}
        joined = [(p, ids) for p, ids in groups if p == position and ids & members]
        for group in joined:
            groups.remove(group)
            members.update(group[1])
        groups.append((position, members))
    return groups


def _similar_transactions(preview, key):
    from portfolio_app.interface.views.history.history_ui import _transaction_table, _event_label
    books = {b.position_id: b for b in preview.journal.securities}
    comparisons = {c['position_id']: c for c in preview.comparisons}
    excluded = set()
    for position, members in _groups(preview.matches):
        records = [e for e in books[position].records if e.id in members]
        item = comparisons[position]
        group_key = key+'similar_'+digest(sorted(members))[:16]
        with st.expander(format_message('{records_count} similar transactions · {name}', records_count=len(records), name=item['name'])):
            table = _transaction_table(records, SimpleNamespace(active_ids=()))
            table.insert(0, 'Entry', range(1, len(records)+1))
            table['Status'] = ['Included in review' if e.id in preview.editable else 'Already recorded' for e in records]
            st.dataframe(table, hide_index=True, width='stretch')
            labels = {e.id: f'{n}. {_event_label(e)}' for n, e in enumerate(records, 1)}
            options = [e.id for e in records if e.id in preview.editable]
            if options:
                kept = review_control(st.multiselect, 'Keep transactions · '+item['name'], options,
                    default=options, format_func=labels.get, key=group_key,
                    help='Repeated fills can share dates and amounts. Applying retains the selected entries; excluded source evidence stays saved.')
                excluded.update(set(options)-set(kept))
            if position in preview.known_positions and comparison_status(item) != 'Units differ':
                st.caption(tr('All entries: units reconcile'), help=tr('The selected entries reconstruct the recorded holding.'))
            elif position not in preview.known_positions:
                st.caption(tr('No reference balance'))
    return excluded


def _balances(preview, key, *, review_step='', reviewed=()):
    from portfolio_app.interface.views.history.history_ui import _money
    from portfolio_app.ingestion.transaction_matching import holding_label
    items = {c['position_id']: c for c in preview.comparisons}
    position = next(iter(items))
    if len(items) > 1:
        selection_key = key+'holding'
        controls = st.session_state.setdefault('import_controls', {})
        selected = st.session_state.get(selection_key, controls.get(selection_key))
        if selected is not None and selected not in items:
            st.session_state[selection_key] = position
            controls[selection_key] = position
        # Keep the destination separate from the mounted control. Delayed events
        # from the previous step must not restore its old dropdown selection.
        widget_key = selection_key+'_'+review_step if review_step else selection_key
        selected = st.session_state.get(selection_key, controls.get(selection_key, position))
        position = review_control(st.selectbox, 'Holding to review', list(items),
            index=list(items).index(selected),
            format_func=lambda p: holding_label(items[p])+(' · Reviewed' if p in reviewed else ''),
            filter_mode=None, key=widget_key)
        if review_step:
            st.session_state[selection_key] = controls[selection_key] = position
    item = items[position]
    known = position in preview.known_positions
    if len(items) == 1:
        st.markdown('**'+holding_label(item)+'**')
    def number(value):
        if value is None:
            return 'Unknown'
        from portfolio_app.portfolio.position_entry import compact_decimal
        return compact_decimal(value)
    def money(value):
        return _money(None if value is None or pd.isna(value) else Decimal(str(value)))
    old, new = Decimal(item['before_quantity']), Decimal(item['after_quantity'])
    before = None if item['before_cost'] is None else Decimal(str(item['before_cost']))
    after = None if item['after_cost'] is None else Decimal(str(item['after_cost']))
    def amount(value):
        return tr('Unknown') if value is None else format_message('{value:.2f}', value=value)

    currency = item['currency']
    rows = []
    for label, left, right, formatter in (
        (tr('Shares'), old, new, number),
        (format_message('Remaining cost basis ({currency})', currency=currency), before, after, amount),
        (format_message('Average cost basis per unit ({currency})', currency=currency),
         before / old if before is not None and old else None, after / new if after is not None and new else None, amount),
    ):
        delta = right - left if right is not None and left is not None else None
        rows.append({tr('Measure'): label, tr('Current portfolio'): formatter(left) if known else '—',
                     tr('From history'): formatter(right), tr('Change'): formatter(delta) if known else '—'})
    st.table(pd.DataFrame(rows), hide_index=True, border='horizontal')
    status = comparison_status(item)
    if not known:
        st.caption(tr('New holding · no reference balance'))
    elif status == 'Units and cost match':
        st.caption(tr('Units and cost match'))
    elif 'differ' in status or 'becomes unknown' in status:
        st.caption(status, help=tr('Applying replaces the current holding with the reconstructed balances.'))
    else:
        st.caption(status)
    if len(items) > 1:
        with st.expander(tr('All affected holdings')):
            table = pd.DataFrame(preview.comparisons).drop(columns=['before_purchases', 'after_purchases'], errors='ignore')
            table['Comparison'] = [comparison_status(c) if c['position_id'] in preview.known_positions else 'New holding' for c in preview.comparisons]
            table['before_quantity'] = [number(c['before_quantity']) if c['position_id'] in preview.known_positions else '—' for c in preview.comparisons]
            table['before_cost'] = [money(c['before_cost']) if c['position_id'] in preview.known_positions else '—' for c in preview.comparisons]
            table['after_quantity'] = table.after_quantity.map(number)
            table['after_cost'] = table.after_cost.map(money)
            st.dataframe(table.drop(columns=['position_id']).rename(columns={'name':'Position', 'account':'Account',
                'before_quantity':'Current units', 'after_quantity':'From history', 'before_cost':'Current cost',
                'after_cost':'From history cost', 'currency':'Currency'}), hide_index=True, width='stretch')
    return position


def _cash_balances(preview):
    if preview.cash:
        from portfolio_app.interface.views.history.history_ui import _money

        names = {a.id:a.name for a in preview.journal.accounts}
        st.markdown(tr('**Cash balance changes**'))
        st.table(pd.DataFrame([{'Account':names.get(c['account'], 'Linked account'), 'Currency':c['currency'],
            'Current balance':_money(c['before']), 'After applying':_money(c['after'])} for c in preview.cash]), hide_index=True, border='horizontal')


def _purchase_balances(preview):
    from html import escape
    from portfolio_app.ingestion.transaction_matching import holding_label
    from portfolio_app.interface.shared.money import format_money
    from portfolio_app.portfolio.position_entry import compact_decimal

    def money(summary, value, currency):
        if value is None:
            return '—' if not summary.units and not summary.partial else tr('Unknown')
        text = format_money(value, currency)
        if 0 < value < Decimal('0.005'):
            text = '<' + format_money(Decimal('0.01'), currency)
        if summary.estimated:
            text = '≈ ' + text
        return format_message('{value} (partial)', value=text) if summary.partial else text

    headers = [
        (tr('Holding'), ''),
        (tr('Quantity'), tr('All units held, including rewards.')),
        (tr('Total cost'), tr('Cost of purchased units still held, including units bought with another asset.')),
        (tr('Avg. buy-in'), tr('Total cost divided by the purchased units still held.')),
    ]
    headings = ''.join(f'<th scope="col" title="{escape(tip)}">{escape(label)}</th>' for label, tip in headers)
    rows = []
    for item in preview.comparisons:
        known = item['position_id'] in preview.known_positions
        previous, following = item['before_purchases'], item['after_purchases']
        currency = item['currency']
        amounts = [(compact_decimal(item['before_quantity']), compact_decimal(item['after_quantity'])),
                   (money(previous, previous.paid, currency), money(following, following.paid, currency)),
                   (money(previous, previous.average, currency), money(following, following.average, currency))]
        cells = ''.join(f'<td>{escape(before) if known else "—"} → {escape(after)}</td>' for before, after in amounts)
        rows.append(f'<tr><th scope="row">{escape(holding_label(item))}</th>{cells}</tr>')
    caption = escape(tr('Before import → After import'))
    st.html(f'<div style="overflow-x:auto"><table style="width:100%"><caption style="text-align:left">'
            f'{caption}</caption><thead><tr>{headings}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


def render_history_review(build_preview, *, key, apply, keep, removal=False, keep_label='Keep portfolio unchanged',
                          decisions_pending=False):
    """Build from unchanged evidence, then recompute exclusions before final acceptance."""
    try:
        preview = build_preview(set())
        balances = st.container()
        excluded = _similar_transactions(preview, key)
        if excluded:
            preview = build_preview(excluded)
            st.caption(format_message('{excluded_count} excluded', excluded_count=len(excluded)))
    except (DataError, ValueError) as exc:
        from portfolio_app.ledger.history_order import OrderReviewRequired
        if isinstance(exc, OrderReviewRequired):
            _review_order(exc.groups, key)
            st.button(keep_label, key=key+'keep', on_click=keep)
            return None
        st.warning(str(exc))
        st.button(keep_label, key=key+'keep', on_click=keep)
        return None
    # A click from a previous selection must not submit a different reconstruction.
    selection = digest([sorted(excluded), st.session_state.get(key+'order', {})])[:16]
    if not preview.comparisons:
        st.caption(tr('No new transactions selected'))
        if preview.excluded:
            if st.button(tr('Save exclusions'), key=key+'exclude_'+selection, type='primary'):
                apply(excluded)
        elif decisions_pending and st.button(tr('Save decisions'), key=key+'decisions_'+selection, type='primary'):
            apply(excluded)
        st.button(keep_label, key=key+'keep', on_click=keep)
        return preview
    purchase_review = 'after_purchases' in preview.comparisons[0]
    multiple = len(preview.comparisons) > 1 and not removal and not purchase_review
    review_step, choices = '', {}
    if multiple:
        from portfolio_app.ledger.security_history import history_fingerprint
        signature = digest([history_fingerprint(preview.journal), str(preview.comparisons),
                            sorted(excluded)])
        state_key = key+'asset_reviews'
        state = st.session_state.get(state_key, {})
        if state.get('signature') != signature:
            state = {'signature':signature, 'choices':{}}
            st.session_state[state_key] = state
        choices = state['choices']
        review_step = digest([signature, sorted(choices)])[:16]
    with balances:
        if purchase_review:
            _purchase_balances(preview)
        else:
            position = _balances(preview, key, review_step=review_step, reviewed=choices)
        _cash_balances(preview)
    if preview.starting_note:
        st.caption(preview.starting_note)
    checkpoints = True
    if preview.checkpoints:
        table = pd.DataFrame(preview.checkpoints)
        names = {c['position_id']:c['name'] for c in preview.comparisons}
        table.insert(0, 'Position', table.position_id.map(names))
        st.dataframe(table.drop(columns=['position_id']), hide_index=True, width='stretch')
        checkpoints = review_control(st.checkbox, 'Accept the displayed replacement balances', key=key+'checkpoints')
    if preview.warnings:
        with st.expander(tr('Transaction details')):
            for warning in preview.warnings:
                st.caption(warning)
    blocked = not checkpoints or any(c['after'] is None for c in preview.cash)
    if blocked:
        st.caption(tr('Confirm replacement balances') if not checkpoints else tr('Cash amounts missing'))
    if multiple:
        identities = [c['position_id'] for c in preview.comparisons]
        complete = all(p in choices for p in identities)
        st.caption(format_message('Reviewed {choices_count} / {identities_count}',
            choices_count=len(choices), identities_count=len(identities)))
        if position in choices:
            st.caption(tr('Reviewed'))
        def decide():
            current = st.session_state.get(state_key, {})
            if (blocked or current.get('signature') != signature or position in current.get('choices', {})
                    or st.session_state.get(key+'holding_'+review_step) != position):
                return
            current['choices'][position] = True
            index = identities.index(position)+1
            remaining = identities[index:]+identities[:index]
            following = next((p for p in remaining if p not in current['choices']), position)
            st.session_state[key+'holding'] = following
            st.session_state.setdefault('import_controls', {})[key+'holding'] = following
        if not complete:
            st.button(tr('Accept this holding'), key=key+'confirm_asset_'+review_step+'_'+digest(position)[:16],
                      disabled=blocked or position in choices,
                      on_click=decide, type='primary')
        with st.container(horizontal=True, key=key+'actions'):
            pressed = st.button(tr('Apply reviewed holdings'), key=key+'save_'+review_step,
                                disabled=blocked or not complete, type='primary' if complete else 'secondary')
            if pressed and complete and not blocked:
                apply(excluded)
            st.button(keep_label, key=key+'keep', on_click=keep)
        return preview
    with st.container(horizontal=True, key=key+'actions'):
        if removal:
            st.button(tr('Keep transactions'), key=key+'keep', on_click=keep)
            if st.button(tr('Remove transactions'), key=key+'save_'+selection, disabled=blocked):
                apply(excluded)
        else:
            if st.button(tr('Apply history'), key=key+'save_'+selection, disabled=blocked, type='primary',
                         help=tr('Apply the displayed balances and retain selected similar entries.')):
                apply(excluded)
            st.button(keep_label, key=key+'keep', on_click=keep)
    return preview


def _review_order(groups, key):
    from portfolio_app.interface.views.history.history_ui import _event_label
    st.warning(tr('Review same-day order'))
    st.caption(tr('Earlier transactions first'), help=tr('Statement times have no recorded timezone. '
        'Mixed sources or separate date-only files need a reviewed order before balances can be calculated. '
        'This records order only; original timestamps remain unchanged.'))
    overrides = {}
    for group in groups:
        st.markdown('**'+group[0][1].date+'**')
        for index, (book, event) in enumerate(group, 1):
            clock = event.timestamp_utc or (event.order_time+' · timezone unknown' if event.order_time else 'Date only')
            label = f'{index}. {_event_label(event)} · {book.instrument_id} · {clock}'
            overrides[event.id] = int(review_control(st.number_input, label, min_value=1,
                value=index, step=1, key=key+'rank_'+event.id))
    def accept():
        st.session_state[key+'order'] = overrides
    st.button(tr('Use reviewed order'), key=key+'use_order', type='primary', on_click=accept)
