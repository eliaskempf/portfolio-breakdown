"""One reconciliation screen for manual, PDF and CSV transaction histories."""
from portfolio_app.interface.shared.language import format_message, tr
from dataclasses import dataclass
from decimal import Decimal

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
    starting_note: str = ''
    excluded: int = 0
    applied: int = 0


def _quantity_changed(item):
    old, new = Decimal(item['before_quantity']), Decimal(item['after_quantity'])
    tolerance = min(Decimal('1e-9'), abs(old)*Decimal('1e-9'))
    return abs(old-new) > tolerance


def _apply_history_label(comparisons):
    from portfolio_app.portfolio.position_entry import compact_decimal
    if not any(map(_quantity_changed, comparisons)):
        return tr('Apply history')
    if len(comparisons) > 1:
        return tr('Apply history · quantities change')
    item = comparisons[0]
    before = Decimal(compact_decimal(item['before_quantity']))
    after = Decimal(compact_decimal(item['after_quantity']))
    if after == 1:
        return format_message('Apply history · {before:,f} → {after:,f} unit', before=before, after=after)
    return format_message('Apply history · {before:,f} → {after:,f} units', before=before, after=after)


def comparison_status(item):
    if _quantity_changed(item):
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


def _match_notes(preview):
    names = {item['position_id']: item['name'] for item in preview.comparisons}
    for position, ids in _groups(preview.matches):
        if preview.editable.intersection(ids):
            st.caption(format_message('{records_count} similar transactions · {name}',
                                      records_count=len(ids), name=names[position]))


def cash_balances(journal, changes):
    if not changes:
        return

    def amount(value):
        return tr('Unknown') if value is None else format_message('{value:.2f}', value=value)

    names = {a.id: a.name for a in journal.accounts}
    st.markdown(tr('**Cash balance changes**'))
    rows = [{tr('Account'): names.get(c['account'], tr('Linked account')), tr('Currency'): c['currency'],
             tr('Current balance'): amount(c['before']), tr('After applying'): amount(c['after'])} for c in changes]
    st.table(pd.DataFrame(rows), hide_index=True, border='horizontal')


def render_history_review(build_preview, *, key, apply, keep, removal=False, apply_label=None, keep_label='Keep portfolio unchanged',
                          selection_revision=None, decisions_pending=False, csv_exclusions=None, deferred_transactions=(), balances=None, footer=None):
    """Build from unchanged evidence, then recompute exclusions before final acceptance."""
    if balances is None:
        balances = st.container()
    if footer is None:
        footer = st
    try:
        excluded = set(csv_exclusions or ())
        preview = build_preview(excluded)
        if excluded:
            st.caption(format_message('{excluded_count} excluded', excluded_count=len(excluded)))
    except (DataError, ValueError) as exc:
        from portfolio_app.ledger.history_order import OrderReviewRequired
        if isinstance(exc, OrderReviewRequired):
            with balances:
                _review_order(exc.groups, key)
        else:
            balances.warning(str(exc))
        footer.button(keep_label, key=key+'keep', on_click=keep)
        return None
    # A click from a previous selection must not submit a different reconstruction.
    selection = digest([selection_revision, sorted(excluded), st.session_state.get(key+'order', {}), sorted(deferred_transactions)])[:16]
    if not preview.comparisons:
        balances.caption(tr('No new transactions selected'))
        with footer.container(horizontal=True, key=key+'actions'):
            if preview.excluded:
                if st.button(tr('Save exclusions'), key=key+'exclude_'+selection, type='primary'):
                    apply(excluded)
            elif deferred_transactions and not decisions_pending:
                st.button(tr('Apply import'), key=key+'empty_'+selection, disabled=True)
            elif decisions_pending and st.button(tr('Save decisions'), key=key+'decisions_'+selection, type='primary'):
                apply(excluded)
            st.button(keep_label, key=key+'keep', on_click=keep)
        return preview
    purchase_review = csv_exclusions is not None
    from portfolio_app.interface.views.history.purchase_review_table import holding_balances
    with balances:
        holding_balances(preview.comparisons, preview.known_positions, key+'balances', purchase_costs=purchase_review)
        if not purchase_review:
            if len(preview.comparisons) == 1:
                st.caption(tr(comparison_status(preview.comparisons[0])))
            _match_notes(preview)
        cash_balances(preview.journal, preview.cash)
    if preview.starting_note:
        st.caption(preview.starting_note)
    checkpoints = True
    if preview.checkpoints:
        table = pd.DataFrame(preview.checkpoints)
        names = {c['position_id']:c['name'] for c in preview.comparisons}
        table.insert(0, 'Position', table.position_id.map(names))
        st.dataframe(table.drop(columns=['position_id']), hide_index=True, width='stretch')
        checkpoints = review_control(st.checkbox, 'Accept the displayed replacement balances', key=key+'checkpoints'+(selection if purchase_review else ''))
    blocked = not checkpoints or any(c['after'] is None for c in preview.cash)
    if blocked:
        st.caption(tr('Confirm replacement balances') if not checkpoints else tr('Cash amounts missing'))
    with footer.container(horizontal=True, key=key+'actions'):
        if removal:
            st.button(tr('Keep transactions'), key=key+'keep', on_click=keep)
            if st.button(tr('Remove transactions'), key=key+'save_'+selection, disabled=blocked):
                apply(excluded)
        else:
            apply_label = apply_label or (tr('Apply import') if purchase_review else _apply_history_label(preview.comparisons))
            if st.button(apply_label, key=key+'save_'+selection, disabled=blocked, type='primary',
                         help=tr('Apply the displayed balances and retain selected similar entries.')) and not blocked:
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
