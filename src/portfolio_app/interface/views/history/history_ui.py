"""Optional history editors; financial transformations live in pure modules."""
from portfolio_app.interface.shared.language import column_labels, format_message, tr
from portfolio_app.interface.shared.chart_hover import chart_hover, money_history_axes
from dataclasses import asdict, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from uuid import uuid4, uuid5, NAMESPACE_URL

import pandas as pd
import streamlit as st
from portfolio_app.interface.shared.display_names import position_names

from portfolio_app.interface.shared.dialog_runtime import rerun_after_dialog_edit
from portfolio_app.interface.shared.render_sections import render_sections

from portfolio_app.ingestion.transaction_matching import holding_label
from portfolio_app.ledger.account_journal import load_journal
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.ledger.history_commands import book_for, covered_snapshots, preview_history_changes, save_history, reconstruction_candidate
from portfolio_app.performance.history_observations import (
    HistoryScope, Observation, add_observation,
    load_observations, save_observations,
)
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.ledger.security_history import (
    Charge, SecurityEvent, SecurityLot, append_evidence,
    current_records, history_holding, opening_defaults, selected_events,
)


def _decimal(value, *, optional=False, field=None):
    if value is None or str(value).strip() in ('', 'None', 'nan'):
        return None if optional else Decimal(0)
    try:
        result = Decimal(str(value).replace(',', '.'))
        if not result.is_finite():
            raise ValueError
        return result
    except (InvalidOperation, ValueError):
        if field:
            raise DataError(f'{field} needs a finite decimal number without thousands separators.') from None
        raise DataError('Enter a finite decimal number without thousands separators.') from None


def _money(value, currency=''):
    if value is None:
        return 'Unknown'
    return f'{value:.2f}' + (' '+currency if currency else '')


def _recorded_money(value, currency=''):
    """Retain significant subcent digits on an individual source amount."""
    if value is not None and value.as_tuple().exponent < -2:
        from portfolio_app.portfolio.position_entry import compact_decimal
        exact = compact_decimal(value)
        if 'E' in exact or len(exact.partition('.')[2]) > 2:
            return exact + (' ' + currency if currency else '')
    return _money(value, currency)


def _key(directory, identity):
    return 'personal_history_' + sha256((str(directory.resolve())+identity).encode()).hexdigest()[:12] + '_'


def discard_position_history_draft(directory, position_id):
    """Clear the closing position's transaction screen and its unsaved widgets."""
    prefix = _key(directory, position_id)
    for field in list(st.session_state):
        if field.startswith(prefix):
            del st.session_state[field]


def prepared_history_fingerprint(directory, journal, journal_revision):
    from portfolio_app.ledger.security_history import history_fingerprint
    if journal_revision is None:
        return history_fingerprint(journal)
    from portfolio_app.interface.shared.input_cache import cached_input
    return cached_input('journal_history_fingerprint', (str(directory.resolve()), journal_revision),
                        lambda: history_fingerprint(journal), immutable=True)


def prepared_history_calculation(directory, journal, observations, revision, *, target=None, journal_revision=None):
    """One session-owned ledger context across scopes and range switches."""
    from portfolio_app.interface.shared.currency_display import reporting_currency
    from portfolio_app.performance.personal_performance import HistoryCalculation
    target = target or reporting_currency()
    cache = st.session_state.setdefault('parsed_inputs', {})
    previous = cache.get('history_calculation')
    workspace = str(directory.resolve())
    fingerprint = prepared_history_fingerprint(directory, journal, journal_revision)
    signature = workspace, fingerprint, revision, target, date.today()
    if previous is None or previous[0] != signature:
        # Results and ledger facts must expire together when evidence changes.
        for key in list(cache):
            if key.startswith('history_view_'):
                del cache[key]
        previous = (signature, HistoryCalculation(journal, observations))
        cache['history_calculation'] = previous
    return previous[1]


def _view_cache_entry(directory, calculation, revision, scope, period, target, stamp, include_points, annualized):
    signature = str(directory.resolve()), calculation.fingerprint, revision, scope, period, target, stamp, include_points, annualized
    key = 'history_view_'+scope.key+'_'+period+('_chart' if include_points else '_summary')+('_annualized' if annualized else '_twr')
    return key, signature


def prepared_history_view(directory, journal, scope, observations, revision, period='1Y', *, target=None, include_points=True, calculation=None, annualized=True, persist=False):
    """Reuse a chart across dialog interactions until its actual inputs change."""
    from portfolio_app.interface.shared.currency_display import reporting_currency
    from portfolio_app.performance.history_view import history_view
    from portfolio_app.interface.shared.input_cache import cached_input
    target = target or reporting_currency()
    calculation = calculation or prepared_history_calculation(directory, journal, observations, revision, target=target)
    stamp = date.today()
    key, signature = _view_cache_entry(directory, calculation, revision, scope, period, target, stamp, include_points, annualized)
    def compute():
        return history_view(journal, scope, observations, period, today=stamp, target=target,
            include_points=include_points, calculation=calculation, annualized=annualized, period_annualized=False)

    def load():
        if persist:
            from portfolio_app.performance.history_view_cache import load_or_compute
            return load_or_compute(directory, signature[1:], compute)
        return compute()

    view = cached_input(key, signature, load)
    cache = st.session_state['parsed_inputs']
    cache[key] = cache.pop(key)
    entries = [name for name in cache if name.startswith('history_view_')]
    for name in entries[:-32]:
        del cache[name]
    return view


def _record_id(key, record):
    return uuid5(NAMESPACE_URL, key+json.dumps(record, default=str, sort_keys=True)).hex


def _show_error(exc):
    st.error(str(exc))


_TRADE_SCREENS = {'buy': 'buy', 'sell': 'sell', 'review_buy': 'buy', 'review_sell': 'sell'}
_REVIEW_EDITORS = ('review_buy', 'review_sell', 'review_opening', 'review_editor')


def _history_action(key, action):
    st.session_state.pop(key+'trade_continue', None)
    # The route owns the side. The Other transaction widget can disappear on any rerun.
    if action in _TRADE_SCREENS or action == 'add':
        # A new entry starts clean; returning to the list never changes saved evidence.
        for field in list(st.session_state):
            if field.startswith((key+'new_', key+'trade_')):
                del st.session_state[field]
    if action == 'replace':
        for field in list(st.session_state):
            if field.startswith(key+'replace_'):
                del st.session_state[field]
    if action not in _REVIEW_EDITORS:
        draft = st.session_state.pop(key+'review_draft', None)
        st.session_state.pop(key+'review_return', None)
        if action == 'review' and st.session_state.get(key+'screen') in _REVIEW_EDITORS and draft is not None:
            st.session_state[key+'review_return'] = draft
    if action == 'list':
        st.session_state.pop(key+'edit_comparison', None)
        for field in list(st.session_state):
            if field.startswith((key+'included_', key+'remembered_')) or field in (key+'selection_base', key+'edit_selection', key+'review_account'):
                del st.session_state[field]
    st.session_state[key+'screen'] = action


def _save_evidence(directory, candidate, journal_revision, holdings_revision, *, screen=None):
    """Save before rendering the next dialog view, without a full-app rerun."""
    key = _key(directory, candidate.position_id)
    try:
        save_history(directory, candidate, expected_journal_revision=journal_revision,
                     expected_holdings_revision=holdings_revision)
    except (DataError, ValueError, OSError) as exc:
        st.session_state[key+'save_error'] = str(exc)
        return False
    st.session_state.pop(key+'save_error', None)
    if screen is not None:
        _history_action(key, screen)
    return True


def _capture_submit_revision(key, journal_revision, holdings_revision):
    # Preserve the version the user saw, while fields come from the submission.
    st.session_state[key+'submitted_revision'] = (journal_revision, holdings_revision)


def _recorded_charges(event, *, summarize_zero=False):
    if (summarize_zero and event.currency and event.charges_known and not event.asset_charges
            and all(charge.amount == 0 for charge in event.charges)):
        return _recorded_money(Decimal(0), event.currency)
    entries = []
    for charge in event.charges:
        value = _recorded_money(charge.amount, charge.currency) if charge.amount is not None else f'Unknown {charge.currency}'
        details = [charge.kind.title() + ' ' + value]
        if charge.date:
            details.append(charge.date)
        if charge.external:
            details.append('paid externally')
        entries.append(' · '.join(details))
    entries.extend(f'Fee {c.quantity} asset units' for c in event.asset_charges)
    if not event.charges_known and event.kind in ('buy', 'sell', 'distribution'):
        entries.append('Additional charges unknown' if entries else 'Unknown')
    return ' / '.join(entries) or (_recorded_money(Decimal(0), event.currency) if event.charges_known else '—')


def _distribution_receipt(event):
    gross = 'Gross ' + _recorded_money(event.amount, event.currency)
    if (event.amount is None or not event.charges_known or event.asset_charges
            or any(c.amount is None or c.external or c.currency != event.currency
                   or (c.date or event.date) != (event.value_date or event.date) for c in event.charges)):
        return gross
    net = event.amount - sum(c.amount for c in event.charges)
    return gross + ' · Net ' + _recorded_money(net, event.currency)


def _transaction_table(records, book, *, owners=None):
    columns = ['Date', 'Transaction', 'Shares', 'Trade value', 'Charges', 'Status']
    entries = []
    for e in records:
        owner = owners[e.id] if owners is not None else book
        trade_value = _recorded_money(e.amount, e.currency) if e.amount is not None else _money(e.gross, e.currency)
        entries.append(dict(zip(columns, [e.date or 'Unknown', _transaction_kind(e),
            f'{e.quantity} → {e.received_quantity}' if e.kind == 'swap' else str(e.quantity) if e.quantity or e.kind in ('opening','checkpoint') else '—', '—' if e.kind in ('swap','reward','asset_fee','checkpoint','inventory_in','inventory_out') else trade_value,
            _recorded_charges(e, summarize_zero=True),
            'Applied' if e.id in owner.active_ids else 'Changes saved; not applied' if e.replaces else 'Saved; not applied'])))
        if e.kind == 'opening':
            entries[-1]['Charges'] = '—'
            if e.costs:
                entries[-1]['Trade value'] = ' + '.join(_recorded_money(_decimal(p['amount'], optional=True), p['currency']) for p in e.costs)
        if e.kind == 'distribution':
            entries[-1]['Trade value'] = _distribution_receipt(e)
        if e.kind in ('swap','reward'):
            format_valuation = _money if e.valuation_quality == 'estimated' else _recorded_money
            entries[-1]['Monetary valuation'] = format_valuation(e.valuation_amount, e.valuation_currency)
            if e.valuation_quality == 'estimated':
                entries[-1]['Monetary valuation'] += ' · estimated'
    return pd.DataFrame(entries).fillna('—') if entries else pd.DataFrame(columns=columns)


def _request_removal(key, identities, revision):
    st.session_state[key+'removal'] = (tuple(identities), revision)
    _history_action(key, 'remove')


def _remove_transactions(directory, journal, revision, snapshot, book, row, key):
    from portfolio_app.ledger.history_commands import remove_transactions
    identities, selected_revision = st.session_state.get(key+'removal', ((), None))
    if selected_revision != revision:
        st.warning(tr('History changed. Return to the list and select the transactions again.'))
        return
    candidates, frames = [], []
    for owner in journal.securities:
        records = [e for e in current_records(owner) if e.id in identities]
        if records:
            frame = _transaction_table(records, owner)
            holding = row if owner.position_id == row.position_id else history_holding(snapshot.holdings, owner.position_id)
            frame.insert(0, 'Holding', holding_label(holding))
            frames.append(frame)
            candidates.append(remove_transactions(owner, [e.id for e in records]))
    if not candidates:
        raise DataError('Choose current transactions to remove.')
    subject = 'transaction' if len(identities) == 1 else 'transactions'
    st.markdown(format_message('**Remove {identities_count} {subject}?**', identities_count=len(identities), subject=subject))
    st.dataframe(pd.concat(frames, ignore_index=True).fillna('—'), hide_index=True, width='stretch')
    from portfolio_app.ledger.history_commands import changed_positions
    if not changed_positions(journal, candidates):
        st.caption(tr('These entries are not applied. Your portfolio balances stay unchanged.'))
        with st.container(horizontal=True):
            st.button(tr('Keep transactions'), key=key+'keep_pending', on_click=_history_action, args=(key, 'list'))
            remove = st.button(tr('Remove transactions'), key=key+'remove_pending')
        if remove:
            save_history(directory, candidates[0], other_changes=tuple(candidates[1:]),
                expected_journal_revision=revision, expected_holdings_revision=snapshot.revision, activate=True)
            _history_action(key, 'list')
            rerun_after_dialog_edit()
        return
    owner = candidates[0]
    source_row = history_holding(snapshot.holdings, owner.position_id)
    _activation(directory, journal, revision, snapshot, owner, source_row, key+'remove_',
        resolution='accept', show_review=True, removal=True, other_changes=tuple(candidates[1:]),
        return_key=key)


def render_position_history(directory, row, *, editing_position=False):
    """Transactions can be entered before a starting balance or reconstruction is known."""
    if row.get('instrument_type') == 'cash':
        st.caption(tr('Cash history is available in Accounts & futures.'))
        return
    try:
        journal, revision = load_journal(directory)
        snapshot = read_snapshot(directory / 'holdings.csv')
        raw = snapshot.holdings.loc[snapshot.holdings.position_id == row.position_id]
        if raw.empty:
            return
        book = book_for(journal, raw.iloc[0])
        key = _key(directory, row.position_id)
        if error := st.session_state.pop(key+'save_error', None):
            st.error(error)
        screen = st.session_state.get(key+'screen', 'list')
        if screen == 'replace' and not (editing_position and book.active):
            _history_action(key, 'list')
            screen = 'list'
        # Give each screen a fixed slot. Clearing and immediately repopulating
        # one placeholder can be coalesced into a block update by Streamlit,
        # retaining review children inside the shorter transaction-list layout.
        # Inactive slots stay empty for this entire render, so their old blocks
        # are replaced rather than reused by a different screen.
        slots = {name: st.empty() for name in
                 ('list', *_REVIEW_EDITORS, 'add', 'buy', 'sell', 'import_pdf', 'edit', 'remove', 'replace', 'fix', 'review')}
        with slots.get(screen, slots['list']).container(key=key+'screen_'+screen):
            if continuation := st.session_state.get(key+'trade_continue'):
                st.button(format_message('Review transactions ({count})', count=continuation['count']),
                          icon=':material/arrow_back:', key=key+'back_review',
                          help=tr('Review saved transactions without saving this entry.'),
                          on_click=_history_action, args=(key, 'review'))
            elif screen in _REVIEW_EDITORS:
                st.button(tr('Back to review'), icon=':material/arrow_back:', key=key+'back_review',
                          on_click=_history_action, args=(key, 'review'))
            elif screen == 'replace':
                st.button(tr('Back to position'), icon=':material/arrow_back:', key=key+'back',
                          on_click=_history_action, args=(key, 'list'))
            elif screen not in ('list', 'review', 'fix', 'import_pdf'):
                st.button(tr('Back to transactions'), icon=':material/arrow_back:', key=key+'back',
                    on_click=_history_action, args=(key, 'list'))
            if screen == 'review_opening':
                _opening_form(directory, journal, revision, snapshot, book, key, from_review=True)
            elif screen == 'review_editor':
                st.subheader(tr('Edit transactions, starting lots and fees'))
                draft = st.session_state.get(key+'review_draft')
                account = book.account_id if book.active or draft is None else draft[2]
                if account is None or (account and account not in {a.id for a in journal.accounts}):
                    st.warning(tr('The selected cash account is unavailable. Review the cash destination before applying.'))
                else:
                    _fix_history(directory, journal, revision, snapshot, book, row, key+'advanced_',
                                 account=account, review_draft=draft)
            elif screen == 'add' or screen in _TRADE_SCREENS:
                _add_transaction(directory, journal, revision, snapshot, book, key, screen)
            elif screen == 'import_pdf':
                from portfolio_app.interface.views.ingestion.transaction_import_ui import render_pdf_import
                body = st.container()
                footer = st.container(horizontal=True)
                with body:
                    render_pdf_import(directory, row, book, journal, revision, snapshot, key, footer=footer)
                footer.button(tr('Back to transactions'), key=key+'back', on_click=_history_action, args=(key, 'list'))
            elif screen == 'edit':
                owner = next((b for b in journal.securities if b.position_id == st.session_state.get(key+'event_owner')), book)
                _edit_transaction(directory, journal, revision, snapshot, owner, key)
            elif screen == 'remove':
                _remove_transactions(directory, journal, revision, snapshot, book, row, key)
            elif screen == 'replace':
                _correct_balance(directory, journal, revision, snapshot, book, row, key)
            elif screen in ('fix', 'review'):
                _review_history(directory, journal, revision, snapshot, book, row, key)
            else:
                from portfolio_app.ledger.security_history import affected_positions
                entries = [(event, owner) for owner in journal.securities for event in current_records(owner)
                           if row.position_id in affected_positions(owner, event)]
                records = [event for event, _ in entries]
                owners = {event.id: owner for event, owner in entries}
                pending = next((owner for event, owner in entries if event.id not in owner.active_ids), None)
                review_owner = pending or next((owner for _, owner in entries if owner.position_id == row.position_id), None)

                def review():
                    owner = (review_owner or owners[records[0].id]).position_id
                    _history_action(_key(directory, owner), 'review')
                    if owner != row.position_id:
                        from portfolio_app.interface.views.positions.position_ui import request_position
                        request_position(owner, local=False)
                        st.session_state[f'position_edit_detail_view_{owner}'] = 'Transactions'

                if editing_position and book.active:
                    st.button(tr('Replace balance'), icon=':material/edit:', type='secondary', key=key+'replace',
                              help=tr('Set the total quantity and acquisition cost as of a date. Earlier transactions stay saved.'),
                              on_click=_history_action, args=(key, 'replace'))
                if pending:
                    st.button(tr('Review against portfolio'), type='primary', key=key+'review_list', on_click=review,
                              help=tr('Saved transactions do not change your holding until you review and apply them.'))
                with st.container(horizontal=True):
                    st.button(tr('Add buy'), icon=':material/add:', key=key+'buy', on_click=_history_action, args=(key,'buy'))
                    st.button(tr('Add sell'), icon=':material/remove:', key=key+'sell', on_click=_history_action, args=(key,'sell'))
                    st.button(tr('Import PDFs'), key=key+'import_pdf', on_click=_history_action, args=(key,'import_pdf'))
                    st.button(tr('Other transaction'), key=key+'add', on_click=_history_action, args=(key,'add'))
                if records:
                    from portfolio_app.interface.views.history.transaction_list_ui import render_transaction_list
                    def edit(identity):
                        owner = owners[identity].position_id
                        owner_key = _key(directory, owner)
                        st.session_state[owner_key+'edit_record'] = identity
                        # A quick reopen may still carry widget values from a cancelled edit.
                        st.session_state[owner_key+'edit_instance'] = uuid4().hex
                        _history_action(owner_key, 'edit')
                        if owner != row.position_id:
                            from portfolio_app.interface.views.positions.position_ui import request_position
                            request_position(owner, local=False)
                            st.session_state[f'position_edit_detail_view_{owner}'] = 'Transactions'
                    frame = _transaction_table(records, book, owners=owners)
                    render_transaction_list(records, frame, key=key+'transactions_'+str(revision),
                        revision=revision, on_edit=edit, on_remove=lambda ids: _request_removal(key, ids, revision))
                    if not pending:
                        st.button(tr('Review against portfolio'), type='secondary', key=key+'review_list', on_click=review)
                else:
                    st.caption(tr('No transactions yet.'))
    except (DataError, ValueError, OSError) as exc:
        _show_error(exc)


def _review_selection(records, draft=None):
    """Keep surviving choices and let corrected evidence inherit its original's choice."""
    superseded = {e.replaces for e in records if e.replaces}
    if draft is None:
        candidates = [e for e in records if e.id not in superseded]
        covered = covered_snapshots(candidates)
        return [e.id for e in candidates if e.id not in covered]
    previous_ids, selected, _ = draft
    included = set(selected)
    added = []
    for event in records:
        if event.id not in previous_ids and (not event.replaces or event.replaces in included):
            included.add(event.id)
            added.append(event)
    if added:
        included.difference_update(covered_snapshots([e for e in records if e.kind == 'opening'] + added))
    return [event.id for event in records if event.id in included
            and (event.id not in superseded or event.id in selected)]


def _next_trade(key, candidate, event, *, advanced=False):
    """Continue with fresh widget identities, retaining the review's selection and account."""
    records = current_records(candidate)
    included = set(_review_selection(records, st.session_state.get(key+'review_draft')))
    count = sum(e.id in included and e.kind not in ('opening', 'checkpoint') for e in records)
    _history_action(key, 'add' if advanced else 'review_'+event.kind)
    st.session_state[key+'trade_continue'] = dict(id=event.id, currency=event.currency,
                                                  kind=event.kind, count=count)


def _review_history(directory, journal, revision, snapshot, book, row, key):
    from portfolio_app.ledger.security_history import duplicate_candidates
    from portfolio_app.ledger.history_commands import exclude_transactions

    records = current_records(book)
    by_id = {e.id: e for e in records}
    selection_key = key+'included_'+str(revision)
    account_key = key+'review_account'
    editing_key = key+'edit_selection'
    restored = st.session_state.pop(key+'review_return', None)
    if restored is not None:
        st.session_state[selection_key] = _review_selection(records, restored)
        if not book.active:
            st.session_state[account_key] = restored[2]
    if selection_key not in st.session_state:
        st.session_state[selection_key] = _review_selection(records)
    selected = st.session_state[selection_key]
    account = book.account_id if book.active else st.session_state.get(account_key, book.account_id)
    accounts = {'': tr('Do not change cash balances'), **{a.id:a.name for a in journal.accounts}}
    if account not in accounts:
        account = None
    if account is None or not selected:
        st.session_state[editing_key] = True
    editing = st.session_state.get(editing_key, False)
    st.subheader(tr('Edit selection') if editing else tr('Review against portfolio'))
    if st.session_state.pop(key+'opening_saved', False):
        st.caption(tr('Starting balance saved for review.'))

    def edit_selection():
        st.session_state[editing_key] = True
        st.session_state.pop(key+'selection_base', None)

    def open_editor(screen):
        st.session_state[key+'review_draft'] = (frozenset(by_id), tuple(selected), account)
        st.session_state.pop(key+'selection_base', None)
        _history_action(key, screen)

    decision_key = key+'remembered_'+str(revision)
    if editing:
        candidates = replace(book, active_ids=tuple(_review_selection(records)))
        similar = {i for pair in duplicate_candidates(candidates) for i in pair}
        base_key = key+'selection_base'
        base = st.session_state.get(base_key)
        if base is None or base[0] != revision:
            base = st.session_state[base_key] = revision, set(selected)
        table = _transaction_table(records, book)
        table.insert(0, 'Include', [e.id in base[1] for e in records])
        if similar:
            table['Review note'] = [tr('Possible duplicate') if e.id in similar else '' for e in records]
        grid = st.data_editor(table, key=key+'selection_grid_'+str(revision), hide_index=True,
                              disabled=list(table.columns[1:]), column_config=column_labels(*table.columns),
                              width='stretch')
        selected = st.session_state[selection_key] = [e.id for e, use in zip(records, grid.Include) if use]
        previous = st.session_state.get(decision_key, ())
        skipped_matches = similar.difference(selected, book.active_ids)
        remembered = set()
        for number, event in enumerate(records, 1):
            if event.id in skipped_matches and st.checkbox(
                    format_message('Remember entry {number} as a duplicate · {entry}', number=number, entry=_event_label(event)),
                    value=event.id in previous, key=key+'remember_'+str(revision)+'_'+event.id):
                remembered.add(event.id)
        st.session_state[decision_key] = remembered
        if not book.active and (journal.accounts or account is None):
            account = st.selectbox(tr('Linked cash account'), list(accounts),
                index=list(accounts).index(account) if account in accounts else None,
                format_func=accounts.get, key=key+'editing_account')
            st.session_state[account_key] = account
        actions = st.container(horizontal=True)
        actions.button(tr('Record opening position'), key=key+'review_start', on_click=open_editor, args=('review_opening',))
        actions.button(tr('Edit transactions, starting lots and fees'), key=key+'advanced',
                       on_click=open_editor, args=('review_editor',))
        if account is None:
            st.warning(tr('The selected cash account is unavailable. Review the cash destination before applying.'))
        if not selected:
            st.caption(tr('Select transactions to compare them with your portfolio.'))
        with st.container(horizontal=True):
            if remembered and not selected:
                if st.button(tr('Save exclusions'), type='primary', key=key+'save_exclusions_'+str(revision)):
                    evidence = exclude_transactions(book, remembered, accepted_ids=book.active_ids)
                    if _save_evidence(directory, evidence, revision, snapshot.revision, screen='list'):
                        rerun_after_dialog_edit()
            else:
                st.button(tr('Review against portfolio'), type='primary', disabled=not selected or account is None,
                          key=key+'preview_selection', on_click=st.session_state.update, args=({editing_key: False},))
            st.button(tr('Back to transactions'), key=key+'keep', on_click=_history_action, args=(key,'list'))
        return

    balances = st.container()
    start = st.empty()
    if account:
        st.caption(format_message('Linked cash account: {account}', account=accounts[account]))
    with st.container(horizontal=True):
        st.button(tr('Add buy'), key=key+'review_buy', on_click=open_editor, args=('review_buy',))
        st.button(tr('Add sell'), key=key+'review_sell', on_click=open_editor, args=('review_sell',))
        st.button(tr('Edit selection'), key=key+'choose', on_click=edit_selection)
    try:
        excluded = set(st.session_state.get(decision_key, ())).difference(selected, book.active_ids)
        # Keep existing balances authoritative when a pending correction is deferred.
        accepted = set(book.active_ids)
        chosen_ids = list(selected)
        chosen_ids.extend(e.id for e in book.records if e.kind == 'void' and e.id in accepted)
        predecessors = {e.id: e.replaces for e in book.records if e.replaces}
        for identity in by_id.keys() - set(selected) - excluded:
            ancestor = predecessors.get(identity)
            while ancestor and ancestor not in accepted:
                ancestor = predecessors.get(ancestor)
            if ancestor and ancestor not in chosen_ids:
                chosen_ids.append(ancestor)
        chosen = exclude_transactions(replace(book, active_ids=tuple(chosen_ids)), excluded, accepted_ids=accepted)
        events = selected_events(chosen)
        openings = [e for e in events if e.kind in ('opening', 'checkpoint')]
        if openings and covered_snapshots(events):
            raise DataError(tr('This balance already includes earlier trades. Use Edit selection to exclude it or the overlapping trades.'))
        if not openings and any(e.kind in ('opening', 'checkpoint') for e in records):
            start.warning(tr('Starts at zero · saved opening balance excluded'))
        from portfolio_app.ledger.security_history import CONFIRMED_SOURCES
        dropped = [e for e in selected_events(book) if e.source in CONFIRMED_SOURCES
                   and e.id not in chosen.active_ids]
        if dropped:
            label = tr('Replace the saved opening with the selected history') if openings else tr('Zero holdings before the first transaction')
            if not st.checkbox(label, key=key+'replace_opening_'+_record_id(str(revision), chosen.active_ids)):
                return
        candidate = reconstruction_candidate(replace(chosen, account_id=account), chosen.active_ids,
                                             starts_at_zero=not openings)
        _activation(directory, journal, revision, snapshot, candidate, row, key+'fix_', resolution='accept',
                    show_review=True, balances=balances)
    except (DataError, ValueError) as exc:
        balances.warning(str(exc))
        st.button(tr('Back to transactions'), key=key+'keep', on_click=_history_action, args=(key,'list'))


_KIND_LABELS = {'opening':'Opening position', 'buy':'Buy', 'sell':'Sell', 'distribution':'Distribution',
    'swap':'Exchange', 'reward':'Income in units', 'asset_fee':'Fee in units', 'fee':'Fee', 'tax':'Tax', 'split':'Share split', 'transfer':'Transfer between holdings',
    'transfer_in':'Transfer in', 'transfer_out':'Transfer out', 'cost':'Remaining acquisition cost', 'note':'Unresolved event'}
_KIND_LABELS.update(checkpoint='Balance checkpoint', inventory_in='Inventory received', inventory_out='Inventory removed')


def _transaction_kind(event):
    if event.kind == 'opening' and event.source == 'balance_correction':
        return 'Balance correction'
    return _KIND_LABELS.get(event.kind, event.kind.title())


def _event_label(event):
    if event.source == 'confirmed_zero_start':
        return 'From first purchase (zero starting shares)'
    return f'{event.date or "Undated"} · {tr(_transaction_kind(event))} · {event.quantity:g} units'


def _csv_reference(journal, book, event):
    from portfolio_app.ingestion.transaction_csv import source_reference
    if not journal.transaction_imports:
        return ''
    # Look up only the selected entry and its predecessors, newest first.
    lineage = [event.id]
    previous = event.replaces
    if previous:
        for record in reversed(book.records):
            if record.id == previous:
                lineage.append(record.id)
                previous = record.replaces
                if not previous:
                    break
    ids = set(lineage)
    references = {r.id: source_reference(r.raw) for r in journal.transaction_imports if r.id in ids}
    return next((references[i] for i in lineage if references.get(i)), '')


def _transaction_details(journal, book, event):
    details = [tr(_source_label(event.source))]
    if reference := _csv_reference(journal, book, event):
        details.append(f"{tr('CSV reference')} · {reference}")
    if event.estimated or event.valuation_quality == 'estimated' or any(p.get('quality') == 'estimated' for p in event.costs):
        details.append(tr('Estimated amounts'))
    if event.observed_at or event.kind == 'checkpoint' and event.source != 'confirmed_replacement':
        details.append(f"{tr('Observation date')} · {event.observed_at or tr('Unknown')}")
    if event.costs:
        costs = ' + '.join(_recorded_money(_decimal(p.get('amount'), optional=True), p.get('currency', '')) for p in event.costs)
        details.append(f"{tr('Acquisition cost')} · {costs}")
        sources = dict.fromkeys(p['source'] for p in event.costs if p.get('source'))
        if sources:
            details.append(f"{tr('Cost source')} · {', '.join(sources)}")
    if event.valuation_source:
        details.append(f"{tr('Valuation source')} · {event.valuation_source}")
    if event.charges or event.asset_charges:
        details.append(f"{tr('Charges')} · {_recorded_charges(event)}")
    # Imported references and sources are plain text, never Markdown.
    st.text(' · '.join(details))
    if event.note:
        st.text(event.note)


def _source_label(source):
    if source.startswith('consors_pdf:'):
        return 'PDF import'
    if source.startswith('transaction_csv_v'):
        return 'CSV import'
    if source.startswith('legacy:'):
        return 'Imported purchase history'
    return {'manual':'Manual entry', 'confirmed_zero_start':'Starting balance',
            'holding_snapshot':'Existing holding', 'holding_confirmation':'Confirmed holding', 'holdings_import':'Holdings snapshot',
            'legacy_confirmation':'Dated holding', 'confirmed_replacement':'Replace balance',
            'balance_correction':'Balance correction'}.get(source, 'Recorded history')


def _retain_opening_costs(fields, defaults):
    if fields['quantity'] != defaults['quantity'] or fields['amount'] != defaults['amount']:
        return
    costs = defaults['costs']
    if fields['currency'] == defaults['currency']:
        fields['costs'] = costs
    elif not defaults['currency'] and fields['currency']:
        if (len(costs) == 1 or fields['amount'] is not None) and all(not p['currency'] for p in costs):
            # The user explicitly supplied the missing denomination.
            fields['costs'] = tuple({**p, 'currency': fields['currency']} for p in costs)
        elif fields['amount'] is None:
            raise DataError('Enter a total cost in the selected currency to replace the original costs.')


def _opening_form(directory, journal, revision, snapshot, book, key, *, from_review=False):
    if from_review:
        st.subheader(tr('Record opening position'))
    st.caption(tr('Optional: what you held at the end of this date, before your recorded transactions.'))
    key += 'opening_'
    defaults = opening_defaults(journal, book, snapshot.holdings)
    left, right = st.columns(2)
    stamp = left.date_input(tr('Balance date'), max_value=date.today(), key=key+'date')
    quantity = right.text_input(tr('Units held'), value=str(defaults['quantity']), key=key+'quantity')
    left, right = st.columns([3,1])
    total = defaults['amount']
    cost = left.text_input(tr('Total acquisition cost'), value=str(total) if total is not None else '',
        help=tr('What you paid for this holding, including purchase fees. Leave blank if unknown.'), key=key+'cost')
    currency = right.text_input(tr('Currency'), value=defaults['currency'], key=key+'currency').upper()
    if not from_review and not book.active and journal.accounts:
        names = {'':'Cash not tracked', **{a.id:a.name for a in journal.accounts}}
        account = st.selectbox(tr('Cash account'), list(names), index=list(names).index(book.account_id), format_func=names.get, key=key+'account')
        book = replace(book, account_id=account)
    try:
        fields = dict(kind='opening', date=stamp.isoformat(), quantity=_decimal(quantity), amount=_decimal(cost, optional=True), currency=currency)
        _retain_opening_costs(fields, defaults)
        event = SecurityEvent(_record_id(key+str(revision), fields), **fields)
        candidate = append_evidence(book, (event,))
        if st.button(tr('Save and review'), key=key+'evidence', type='primary',
                     on_click=_capture_submit_revision, args=(key, revision, snapshot.revision)):
            expected = st.session_state.pop(key+'submitted_revision')
            if _save_evidence(directory, candidate, *expected, screen='review') and from_review:
                st.session_state[_key(directory, book.position_id)+'opening_saved'] = True
            rerun_after_dialog_edit()
    except (DataError, ValueError) as exc:
        st.caption(str(exc))


def _event_rows(book, included):
    replaced = {e.replaces for e in book.records if e.replaces}
    result = []
    for e in book.records:
        if e.source == 'confirmed_zero_start' or e.kind == 'void' or (e.id in replaced and e.id not in book.active_ids):
            continue
        result.append(dict(record=e.id, Use=e.id in included, Kind=e.kind, Date=e.date,
            Order=e.sequence, Quantity=str(e.quantity), Price='' if e.price is None else str(e.price),
            Gross='' if e.amount is None else str(e.amount), Currency=e.currency,
            Fees='' if not e.charges else str(e.charges[0].amount) if e.charges[0].amount is not None else '',
            Fee_currency=e.charges[0].currency if e.charges else '', Fee_date=e.charges[0].date if e.charges else '',
            Charges_known=e.charges_known, Destination=e.other_position_id, Note=e.note))
    return result


def _holding_choices(snapshot, book):
    choices = {'': 'Choose a holding'}
    names = position_names(snapshot.holdings)
    for index, row in enumerate(snapshot.holdings.itertuples(), 1):
        if row.position_id != book.position_id:
            choices[row.position_id] = f'{index}. {names[row.position_id]}'
    for event in book.records:
        if event.other_position_id and event.other_position_id not in choices:
            choices[event.other_position_id] = f'Unavailable holding {len(choices)}'
    return choices


def _fix_history(directory, journal, revision, snapshot, book, row, key, *, account=None, review_draft=None):
    st.caption(tr('Use selects the reconstruction to activate. Saving evidence alone leaves balances unchanged.'))
    included = _review_selection(current_records(book), review_draft) if review_draft is not None else book.active_ids
    rows = _event_rows(book, set(included))
    defaults = None
    if not rows:
        defaults = opening_defaults(journal, book, snapshot.holdings)
        rows = [dict(record='', Use=review_draft is None, Kind='opening', Date='', Order=0, Quantity=str(defaults['quantity']),
            Price='', Gross=str(defaults['amount']) if defaults['amount'] is not None else '',
            Currency=defaults['currency'], Fees='', Fee_currency='', Fee_date='',
            Charges_known=False, Destination='', Note='')]
    destinations = _holding_choices(snapshot, book)
    destination_ids = {label: identity for identity, label in destinations.items()}
    for entry in rows:
        entry['Destination'] = destinations.get(entry['Destination'], 'Choose a holding')
    edited = st.data_editor(pd.DataFrame(rows), num_rows='dynamic', hide_index=True,
        key=key+'evidence_'+str(revision), column_config={
            'record': None, 'Kind': st.column_config.SelectboxColumn(options=['opening','buy','sell','distribution','split','transfer','transfer_in','transfer_out','fee','tax','cost','note','swap','reward','asset_fee','inventory_in','inventory_out','checkpoint']),
            'Date': st.column_config.TextColumn(help=tr('YYYY-MM-DD; blank evidence is retained but cannot be activated.')),
            'Gross': st.column_config.TextColumn(help=tr('Opening/remaining total cost, or gross trade/income amount before fees.')),
            'Quantity': st.column_config.TextColumn(help=tr('Units; for a split, new units per old unit.')),
            'Fees': st.column_config.TextColumn(help=tr('Enter 0 for no fee; a blank amount is unknown.')),
            'Charges_known': st.column_config.CheckboxColumn(tr('Fees confirmed'), help=tr('All fees for this transaction are entered, including an explicit zero if there were none.')),
            'Destination': st.column_config.SelectboxColumn(tr('Destination holding'), options=list(destination_ids))})
    with st.expander(tr('Starting lots, fees and taxes')):
        st.caption(tr('Opening lots are optional. Supply actual lot costs and ordering for FIFO after partial sales. Separate fees and taxes can also be entered as dated fee/tax rows.'))
        opening_id = st.selectbox(tr('Opening record'), ['']+[e.id for e in book.records if e.kind == 'opening' and e.source != 'confirmed_zero_start'],
            format_func=lambda x: 'Save the opening evidence first' if not x else next(e.date or 'Undated opening' for e in book.records if e.id == x), key=key+'lot_open')
        existing = next((e for e in book.records if e.id == opening_id), None)
        lot_rows = [dict(Date=l.date, Quantity=str(l.quantity), Cost=l.costs[0]['amount'] if l.costs else '',
            Currency=l.costs[0]['currency'] if l.costs else '') for l in existing.lots] if existing else []
        lot_table = st.data_editor(pd.DataFrame(lot_rows, columns=['Date','Quantity','Cost','Currency']), column_config=column_labels('Date','Quantity','Cost','Currency'),
            num_rows='dynamic', key=key+'lots_'+str(revision), hide_index=True)
        charge_id = st.selectbox(tr('Fees and taxes for transaction'), ['']+[e.id for e in book.records],
            format_func=lambda x: 'Choose a saved record' if not x else next((e.date or 'Undated')+' · '+e.kind for e in book.records if e.id == x), key=key+'charges_record')
        charged = next((e for e in book.records if e.id == charge_id), None)
        charge_table = st.data_editor(pd.DataFrame([dict(Amount='' if c.amount is None else str(c.amount), Currency=c.currency,
            Date=c.date, Kind=c.kind, External=c.external) for c in charged.charges] if charged else [],
            columns=['Amount','Currency','Date','Kind','External']), num_rows='dynamic', hide_index=True, key=key+'charges_'+str(revision),
            column_config={**column_labels('Amount', 'Currency', 'Date', 'External'), 'Kind':st.column_config.SelectboxColumn(tr('Kind'), options=['fee','tax']), 'External':st.column_config.CheckboxColumn()})
    try:
        selected, additions = [], []
        known = {e.id: e for e in book.records}
        for record in edited.to_dict('records'):
            def text(field):
                value = record.get(field)
                return '' if value is None or pd.isna(value) else str(value).strip()
            if not text('Kind'):
                continue
            old = known.get(text('record'))
            fees = _decimal(text('Fees'), optional=True)
            charges = (Charge(fees, text('Fee_currency') or text('Currency'), text('Fee_date')),) if text('Fees') else ()
            # Preserve multi-charge/FX evidence when its simplified table fields are unchanged.
            if old and (str(old.charges[0].amount) if old.charges and old.charges[0].amount is not None else '') == text('Fees') and old.charges:
                if text('Fee_currency') == old.charges[0].currency and text('Fee_date') == old.charges[0].date:
                    charges = old.charges
            fields = dict(kind=text('Kind'), date=text('Date'), sequence=int(_decimal(text('Order'))),
                quantity=_decimal(text('Quantity')), price=_decimal(text('Price'), optional=True), amount=_decimal(text('Gross'), optional=True),
                currency=text('Currency').upper(), charges=charges, charges_known=bool(record.get('Charges_known') or False),
                other_position_id=destination_ids.get(text('Destination'), ''), note=text('Note'))
            if old:
                same_cost = (fields['quantity'], fields['amount'], fields['currency']) == (old.quantity, old.amount, old.currency)
                fields.update(lots=old.lots if same_cost else (), costs=old.costs if same_cost else (), value_date=old.value_date, source=old.source)
            elif fields['kind'] == 'opening':
                if defaults is None:
                    defaults = opening_defaults(journal, book, snapshot.holdings)
                _retain_opening_costs(fields, defaults)
            if old and old.id == opening_id and not lot_table.empty:
                from portfolio_app.performance.cost_basis import component
                fields['lots'] = tuple(SecurityLot(_record_id(key, lot), _decimal(lot['Quantity']),
                    (component(_decimal(lot['Quantity']), _decimal(lot['Cost'], optional=True), str(lot['Currency']).upper(), str(lot['Date'] or '')),),
                    True, str(lot['Date'] or '')) for lot in lot_table.to_dict('records') if str(lot.get('Quantity') or '').strip())
            if old and old.id == charge_id:
                fields['charges'] = tuple(Charge(_decimal(c['Amount'], optional=True), str(c['Currency']).upper(), str(c.get('Date') or ''),
                    str(c.get('Kind') or 'fee'), bool(c.get('External') or False)) for c in charge_table.to_dict('records') if c.get('Currency'))
            identity = old.id if old else _record_id(key+str(revision), fields)
            if old and fields['date'] != old.date:
                fields.update(timestamp_utc='', order_domain='', order_time='')
            if old and fields['sequence'] != old.sequence:
                fields['order_domain'] = 'reviewed'
            candidate = replace(old, **fields) if old else SecurityEvent(identity, **fields)
            if old and candidate != old:
                candidate = replace(candidate, id=_record_id(key+str(revision), fields), replaces=old.id)
            if candidate != old:
                additions.append(candidate)
            if bool(record.get('Use')):
                selected.append(candidate.id)
        candidate = append_evidence(book, additions)
        st.button(tr('Save evidence'), key=key+'save_evidence', on_click=_save_evidence,
            args=(directory, candidate, revision, snapshot.revision))
        if selected:
            selected_ids = set(selected)
            has_opening = any(e.id in selected_ids and e.kind in ('opening', 'checkpoint') for e in candidate.records)
            candidate = reconstruction_candidate(replace(candidate, account_id=book.account_id if account is None else account),
                                                 selected, starts_at_zero=not has_opening)
            _activation(directory, journal, revision, snapshot, candidate, row, key+'fix_', resolution='accept')
        if book.records:
            with st.expander(tr('Retained evidence')):
                st.dataframe(pd.DataFrame([dict(Date=e.date, Kind=e.kind, Quantity=str(e.quantity), Source=_source_label(e.source),
                    Status='Active' if e.id in book.active_ids else 'Evidence', Note=e.note) for e in book.records]), hide_index=True)
        if row.get('purchase_history'):
            from portfolio_app.interface.views.positions.purchase_ui import render_purchase_history
            render_purchase_history(row.to_dict() if hasattr(row, 'to_dict') else row)
            _legacy_evidence(directory, journal, revision, snapshot, book, row, key)
    except (DataError, ValueError, TypeError) as exc:
        st.caption(str(exc))


def _legacy_evidence(directory, journal, revision, snapshot, book, row, key):
    from portfolio_app.portfolio.purchases import read_purchase_history
    batches = read_purchase_history(row['purchase_history'])
    index = st.selectbox(tr('Saved batch to review'), range(len(batches)), format_func=lambda i: f'Batch {i+1} · {batches[i]["mode"]}', key=key+'legacy_batch')
    if st.button(tr('Copy batch to evidence'), key=key+'legacy_copy'):
        batch = batches[index]
        additions = []
        for number, purchase in enumerate(batch['purchases']):
            source = 'legacy:'+str(batch.get('batch_id', index))+':'+str(number)
            if any(e.source == source for e in book.records):
                continue
            additions.append(SecurityEvent(_record_id(book.position_id, source), 'buy', purchase['date'],
                quantity=_decimal(purchase['shares']), price=_decimal(purchase['price'], optional=True),
                currency=batch['currency'], charges=(Charge(_decimal(purchase['fees']), batch['currency']),),
                charges_known=True, source=source, note='Review overlap: legacy '+batch['mode']))
        save_history(directory, append_evidence(book, additions), expected_journal_revision=revision, expected_holdings_revision=snapshot.revision)
        rerun_after_dialog_edit()


def _activation(directory, journal, revision, snapshot, candidate, row, key, *, resolution, review_container=None, show_review=False, removal=False, other_changes=(), return_key=None, balances=None, replacement=False):
    from portfolio_app.interface.shared.currency_display import reporting_currency
    from portfolio_app.performance.history_observations import ObservationFX
    observations, observation_revision = load_observations(directory)
    historical = ObservationFX(observations)
    target = reporting_currency()
    signature = sha256(json.dumps([asdict(candidate), *[asdict(b) for b in other_changes]], default=str, sort_keys=True).encode()).hexdigest()
    reviewed = (signature, revision, snapshot.revision, observation_revision, target)
    displayed = st.session_state.get(key+'reviewed')
    correction = resolution == 'boundary'
    review_label = tr('Review replacement') if replacement else tr('Review correction') if correction else tr('Review history')
    apply_label = tr('Apply replacement') if replacement else tr('Apply correction') if correction else None
    if show_review or (review_container or st).button(review_label, key=key+'review'):
        st.session_state[key+'reviewed'] = reviewed
    if st.session_state.get(key+'reviewed') != reviewed:
        return
    from portfolio_app.interface.views.history.history_review_ui import ReviewPreview, render_history_review
    from portfolio_app.ledger.security_history import duplicate_candidates
    from portfolio_app.ledger.history_order import editable_order_ids
    originals = (candidate, *other_changes)
    active = {i for b in journal.securities for i in b.active_ids}
    def chosen():
        from portfolio_app.ledger.history_order import apply_order
        selected = originals
        merged = {b.position_id: b for b in journal.securities}
        merged.update({b.position_id: b for b in selected})
        ordered = apply_order(journal, merged.values(), st.session_state.get(key+'order', {}))
        old = {b.position_id: b for b in journal.securities}
        changed = [b for b in ordered if b.position_id == candidate.position_id or old.get(b.position_id) != b]
        return tuple(sorted(changed, key=lambda b: b.position_id != candidate.position_id))
    def build(excluded):
        selected = chosen()
        proposed, comparisons, changes = preview_history_changes(journal, selected, snapshot.holdings,
            target=target, historical=historical)
        touched = {item['position_id'] for item in comparisons}
        matches = tuple((b.position_id, a, z) for b in selected for a,z in duplicate_candidates(b) if b.position_id in touched)
        return ReviewPreview(proposed, comparisons, cash=changes, matches=matches,
            editable=editable_order_ids(selected, {i for b in originals for i in b.active_ids}-active,
                st.session_state.get(key+'order', {})),
            known_positions=frozenset(snapshot.holdings.position_id))
    def keep():
        _history_action(_key(directory, candidate.position_id), 'list')
    def apply(excluded):
        # Streamlit delivers the click on a rerun that can see newer files.
        if displayed != reviewed:
            st.warning(tr('The comparison changed. Review the updated balances before applying.'))
            return
        selected = chosen()
        save_history(directory, selected[0], expected_journal_revision=revision, expected_holdings_revision=snapshot.revision,
            activate=True, resolution=resolution, accept_balance_change=True, accept_cash_change=True,
            accept_duplicates=True, other_changes=selected[1:],
            expected_observations_revision=observation_revision, expected_reporting_currency=target)
        st.session_state.pop(key+'reviewed', None)
        _history_action(return_key or _key(directory, candidate.position_id), 'list')
        rerun_after_dialog_edit()
    review = st.container()
    repairs = st.container()
    footer = st.container()
    with review:
        preview = render_history_review(build, key=key, selection_revision=signature, apply=apply, keep=keep, removal=removal,
            correction=correction, apply_label=apply_label,
            keep_label=tr('Back to transactions') if balances is not None else tr('Keep portfolio unchanged'),
            balances=balances, footer=footer)
    if preview is None:
        return
    with repairs:
        candidate = next(b for b in preview.journal.securities if b.position_id == candidate.position_id)
        _complete_fees(directory, journal, revision, snapshot, candidate, key)
        comparison = next(c for c in preview.comparisons if c['position_id'] == candidate.position_id)
        if comparison['after_cost'] is None:
            from portfolio_app.ledger.security_history import replay_securities
            from portfolio_app.performance.cost_basis import resolve_cost
            state = replay_securities(preview.journal.securities).positions[candidate.position_id]
            remaining_lots = {lot.id for lot in state.lots}
            missing_fees = any(e.id in remaining_lots and e.kind == 'buy' and not e.charges_known for e in selected_events(candidate))
            reason = ('Purchase fees unconfirmed' if missing_fees else resolve_cost(list(state.costs), comparison['currency'], historical).note)
            st.caption(format_message('Cost unavailable · {reason}', reason=tr(reason)))
            _complete_cost_fx(directory, state.costs, comparison['currency'], historical, key)


def _complete_fees(directory, journal, revision, snapshot, candidate, key):
    stored = next((b for b in journal.securities if b.position_id == candidate.position_id), None)
    if stored is None:
        return
    saved_ids = {e.id for e in stored.records}
    missing = [e for e in selected_events(candidate) if e.id in saved_ids and e.kind in ('buy','sell','distribution') and not e.charges_known
               and (not e.charges or (len(e.charges) == 1 and e.charges[0].kind == 'fee'))]
    if not missing:
        return
    with st.expander(tr('Complete transaction fees'), expanded=True):
        event_id = st.selectbox(tr('Transaction with unconfirmed fees'), [e.id for e in missing],
            format_func=lambda i: _event_label(next(e for e in missing if e.id == i)), key=key+'fee_record')
        event = next(e for e in missing if e.id == event_id)
        previous = event.charges[0] if event.charges else None
        currency = previous.currency if previous else event.currency
        amount = st.text_input('Fees ('+currency+')', value=str(previous.amount) if previous and previous.amount is not None else '',
            placeholder=tr('0 if none; blank if unknown'), key=key+'fee_amount_'+event_id)
        if st.button(tr('Save fees'), key=key+'save_fees', disabled=not amount.strip()):
            fee = replace(previous, amount=_decimal(amount)) if previous else Charge(_decimal(amount), currency)
            fields = dict(charges=(fee,), charges_known=True, replaces=event.id)
            corrected = replace(event, id=_record_id(event.id, fields), **fields)
            # Only retain the correction here, not the candidate's temporary zero boundary.
            save_history(directory, append_evidence(stored, (corrected,)), expected_journal_revision=revision,
                expected_holdings_revision=snapshot.revision)
            rerun_after_dialog_edit()


def _complete_cost_fx(directory, costs, target, historical, key):
    missing = sorted({(p['currency'], p['date']) for p in costs
        if p['currency'] and p['currency'] != target and p['date'] and p['amount'] is not None
        and _decimal(p['amount']) != 0 and target not in p.get('conversions', {})
        and historical.get(p['currency'], target, p['date']).rate is None})
    if not missing:
        return
    with st.expander(tr('Complete exchange rates'), expanded=True):
        for currency, stamp in missing:
            suffix = currency+stamp
            value = st.text_input(format_message('{stamp} · {target} per 1 {currency}', stamp=stamp, target=target, currency=currency), key=key+'fx_'+suffix)
            if st.button(tr('Save exchange rate'), key=key+'save_fx_'+suffix, disabled=not value.strip()):
                store, revision = load_observations(directory)
                observation = Observation(uuid4().hex, 'fx', currency+'/'+target, stamp, _decimal(value), currency, target)
                save_observations(directory, add_observation(store, observation), revision)
                rerun_after_dialog_edit()


def _charge_label(label, currency_key, default_currency, trade_currency):
    charge_currency = st.session_state.get(currency_key, default_currency).strip().upper()
    return f'{label} ({charge_currency})' if charge_currency and charge_currency != trade_currency else label


def _add_transaction(directory, journal, revision, snapshot, book, history_key, screen):
    from portfolio_app.interface.shared.language import option_labels
    from portfolio_app.interface.views.positions.trade_entry_ui import render_trade

    reviewing = screen in _REVIEW_EDITORS
    initial = _TRADE_SCREENS.get(screen)
    key = history_key + ('trade_'+initial+'_' if initial else 'new_')
    continuation = st.session_state.get(history_key+'trade_continue')
    if continuation:
        # A late click or input from the preceding trade must not populate the next one.
        key += continuation['id']+'_'
        st.session_state.setdefault(key+'selection', continuation['kind'])
        if initial:
            st.session_state.setdefault(key+'draft', dict(currency=continuation['currency']))
    choices = ['buy', 'sell', 'distribution', 'fee', 'tax', 'split', 'transfer', 'transfer_in',
               'transfer_out', 'swap', 'reward', 'asset_fee', 'opening']
    translate = option_labels()
    # Keep the selected type independently of the widget's lifetime. Only
    # switching the selector changes it, never a field edit or an old dialog.
    selected = st.session_state.get(key+'selection', initial or 'buy')
    kind = st.selectbox(tr('Transaction'), choices, index=choices.index(selected),
        format_func=lambda value: translate(_KIND_LABELS[value]),
        key=key+'kind')
    st.session_state[key+'selection'] = kind
    if initial and kind in ('buy', 'sell'):
        render_trade(directory, snapshot, journal, revision, book.position_id, key,
            kind=kind, reviewing=reviewing, on_saved=lambda: _history_action(history_key, 'list'),
            on_review=lambda: _history_action(history_key, 'review'),
            on_another=lambda candidate, event: _next_trade(history_key, candidate, event))
        return
    if kind == 'opening':
        _opening_form(directory, journal, revision, snapshot, book, key, from_review=reviewing)
        return
    key += kind+'_'
    from portfolio_app.interface.views.history.transaction_fields_ui import KINDS as NONCASH_KINDS, render_noncash_form
    if kind in NONCASH_KINDS:
        event = SecurityEvent('draft', kind, date.today().isoformat(), charges_known=True,
            sequence=max([e.sequence for b in journal.securities for e in b.records]+[0])+1)
        render_noncash_form(directory, journal, revision, snapshot, book, event, key, editing=False,
                            return_key=history_key, reviewing=reviewing)
        return
    repeat_trade = continuation and kind in ('buy', 'sell')
    stamp = st.date_input(tr('Transaction date'), max_value=date.today(), key=key+'date')
    left, right = st.columns([3,1])
    quantity = left.text_input(tr('Quantity') if kind != 'split' else tr('New units per old unit'),
        value='0' if kind in ('distribution','fee','tax') else '', key=key+'quantity')
    currency = right.text_input(tr('Currency'), value=continuation['currency'] if repeat_trade else 'EUR',
                                key=key+'currency').upper()
    left, right = st.columns(2)
    total_label = 'Total paid (including fees)' if kind == 'buy' else 'Total received (after fees)'
    amount_mode = left.selectbox(tr('Amount entry'), ['Unit price','Trade value (excluding fees)',total_label], key=key+'amount_mode') if kind in ('buy','sell') else 'Amount'
    amount = right.text_input(amount_mode, key=key+'amount') if kind != 'split' else ''
    fee_label = _charge_label('Fees', key+'fee_currency', '', currency)
    fee = st.text_input(fee_label, placeholder=tr('0 if none; blank if unknown'),
        help=tr('Enter the total transaction fees. For a total paid or received, these fees are already included and will not be counted twice. In the transaction currency unless specified below.'), key=key+'fee')
    with st.expander(tr('Different fee currency or settlement date')):
        left, right = st.columns(2)
        fee_currency = left.text_input(tr('Fee currency'), placeholder=tr('Transaction currency'),
            help=tr('Leave empty to use the transaction currency.'), key=key+'fee_currency').strip().upper() or currency
        fee_date = right.date_input(tr('Fee date'), value=None, max_value=date.today(), key=key+'fee_date',
            help=tr('Leave empty to use the transaction date.'))
        external = st.checkbox(tr('Fee paid outside the linked cash account'), key=key+'external') if book.account_id else False
        deferred = st.checkbox(tr('Cash settles later'), key=key+'deferred') if book.account_id and kind in ('buy','sell') else False
        settlement = st.date_input(tr('Cash settlement date'), min_value=stamp, key=key+'settlement') if deferred else None
    with st.expander(tr('Fees paid in units')):
        from portfolio_app.interface.views.history.transaction_fields_ui import asset_fee_fields, parse_asset_fees
        asset_charges = asset_fee_fields(SecurityEvent('draft', kind, stamp.isoformat() if stamp else ''), snapshot, key)
    with st.expander(tr('Order and estimates')):
        estimated = st.checkbox(tr('Estimated amounts'), key=key+'estimated')
        from portfolio_app.interface.views.history.transaction_fields_ui import order_input, parse_order, transaction_actions
        sequence = order_input(max([e.sequence for b in journal.securities for e in b.records]+[0])+1, key+'sequence')
    destinations = _holding_choices(snapshot, book)
    destination = st.selectbox(tr('Destination holding'), list(destinations), format_func=destinations.get,
        key=key+'destination') if kind == 'transfer' else ''
    feedback = st.empty()
    review = reviewing or kind in ('buy', 'sell')
    save = transaction_actions(tr('Save and review') if review else tr('Save transaction'), key, history_key, revision,
                               snapshot.revision, save_key='evidence', reviewing=reviewing,
                               allow_another=kind in ('buy', 'sell'),
                               help=tr('Saved transactions do not change your holding until you review and apply them.'))
    try:
        if stamp is None:
            if save:
                feedback.error(tr('Enter a trade date.'))
            return
        qty = _decimal(quantity, field='New units per old unit' if kind == 'split' else 'Quantity')
        value = _decimal(amount, optional=True, field=amount_mode)
        charge = _decimal(fee, optional=True, field='Fees')
        sequence = parse_order(sequence)
        asset_charges = parse_asset_fees(asset_charges)
        known = charge is not None
        price, gross = (value, None) if amount_mode == 'Unit price' else (None, value)
        if amount_mode == total_label:
            if not known or fee_currency != currency or value is None:
                raise DataError('Enter the fees (0 if none) in the transaction currency to use a total paid or received.')
            gross = value-(charge or 0) if kind == 'buy' else value+(charge or 0)
        fields = dict(kind=kind, date=stamp.isoformat(), sequence=sequence, estimated=estimated, asset_charges=asset_charges,
            quantity=qty, price=price, amount=gross, currency=currency,
            charges=(Charge(charge, fee_currency, fee_date.isoformat() if fee_date else '', external=external),) if fee else (), charges_known=known,
            other_position_id=destination, value_date=settlement.isoformat() if settlement else '')
        event = SecurityEvent(_record_id(key+str(revision), fields), **fields)
        candidate = append_evidence(book, (event,))
        if save:
            expected = st.session_state.pop(key+'submitted_revision')
            if st.session_state.get(key+'save_another'):
                if _save_evidence(directory, candidate, *expected):
                    _next_trade(history_key, candidate, event, advanced=True)
            else:
                _save_evidence(directory, candidate, *expected, screen='review' if review else 'list')
            rerun_after_dialog_edit()
    except (DataError, ValueError) as exc:
        (feedback.error if save else feedback.caption)(str(exc))


def _preview_trade_correction(directory, journal, snapshot, candidate, key):
    from portfolio_app.interface.shared.currency_display import reporting_currency
    from portfolio_app.interface.shared.input_cache import observation_snapshot
    from portfolio_app.interface.views.history.history_review_ui import cash_balances
    from portfolio_app.interface.views.history.purchase_review_table import holding_balances
    from portfolio_app.performance.history_observations import ObservationFX

    observations, observation_revision = observation_snapshot(directory)
    target = reporting_currency()
    proposed, comparisons, changes = preview_history_changes(journal, (candidate,), snapshot.holdings,
        target=target, historical=ObservationFX(observations))
    st.markdown(tr('**Holding after save**'))
    holding_balances(comparisons, frozenset(snapshot.holdings.position_id), key+'balances',
                     label=tr('Holding after save'))
    cash_balances(proposed, changes)
    return (comparisons, changes), observation_revision, target


def _edit_transaction(directory, journal, revision, snapshot, book, key):
    from portfolio_app.ledger.history_commands import correct_transaction
    records = current_records(book)
    if not records:
        st.caption(tr('No transactions to edit.'))
        return
    st.markdown(tr('**Edit transaction**'))
    by_id = {e.id:e for e in records}
    identity = st.session_state.get(key+'edit_record')
    if identity not in by_id:
        st.caption(tr('Return to transactions and choose the entry to edit.'))
        return
    event = by_id[identity]
    owner = history_holding(snapshot.holdings, book.position_id)
    st.caption(f'{holding_label(owner)} · {_event_label(event)}')
    _transaction_details(journal, book, event)
    if event.kind in ('buy', 'sell'):
        with st.popover(tr('Wrong holding or account?')):
            st.write(tr('Before removal, note the saved trade date, quantity, price or trade value, currency and charges. '
                     'Re-enter them in the intended holding after removal.'))
            st.write(tr('To preserve a separate settlement date or same-day order, choose **Other transaction** in that '
                     'holding. Set **Cash settles later** or **Order within date** as needed, then save and review.'))
            st.button(tr('Review removal'), key=key+'review_record_removal', on_click=_request_removal,
                      args=(key, (identity,), revision))
    from portfolio_app.interface.views.history.transaction_fields_ui import KINDS as NONCASH_KINDS, render_noncash_form
    instance = st.session_state.get(key+'edit_instance', '')
    field_key = f'{key}edit_{identity}_{instance}_'
    from portfolio_app.ledger.security_history import CONFIRMED_SOURCES
    if event.source in CONFIRMED_SOURCES | {'confirmed_replacement'} and event.id in book.active_ids:
        boundary_key = key + 'boundary_' + _record_id(identity, instance) + '_'
        _correct_balance(directory, journal, revision, snapshot, book, owner, boundary_key, original=event)
        return
    if event.kind in NONCASH_KINDS:
        render_noncash_form(directory, journal, revision, snapshot, book, event, field_key,
                            editing=True, return_key=key)
        return
    history_key = key
    key = field_key
    left, right = st.columns(2)
    stamp = left.date_input(tr('Transaction date'), value=date.fromisoformat(event.date) if event.date else None,
        max_value=date.today(), key=key+'date')
    quantity = right.text_input(tr('New units per old unit') if event.kind == 'split' else tr('Quantity'),
        value=str(event.quantity), key=key+'quantity')
    left, right = st.columns([3,1])
    modes = ['Unit price','Trade value (excluding fees)'] if event.kind in ('buy','sell') else ['Total acquisition cost' if event.kind in ('opening','cost') else 'Amount']
    mode = left.selectbox(tr('Amount entry'), modes, index=0 if event.price is not None else 1, key=key+'mode') if len(modes) > 1 else modes[0]
    currency = right.text_input(tr('Currency'), value=event.currency, key=key+'currency').upper()
    original_value = event.price if mode == 'Unit price' else event.gross
    amount = (st if len(modes) > 1 else left).text_input(mode, value=str(original_value) if original_value is not None else '', key=key+'amount_'+mode) if event.kind != 'split' else ''
    fees = []
    # Keep each original fee/tax separate, including its currency, date and funding.
    charges = event.charges or ((Charge(Decimal(0) if event.charges_known else None, event.currency),) if event.currency and event.kind in ('buy','sell','distribution') else ())
    for index, charge in enumerate(charges):
        suffix = str(index)
        currency_key = key+'fee_currency_'+suffix
        label = 'Fees' if len(charges) == 1 and charge.kind == 'fee' else f'{charge.kind.title()} {index+1}'
        fee = st.text_input(_charge_label(label, currency_key, charge.currency, currency),
            value=str(charge.amount) if charge.amount is not None else '', placeholder=tr('0 if none; blank if unknown'), key=key+'fee_'+suffix)
        with st.expander(tr('Fee currency and date') if len(charges) == 1 else f'{charge.kind.title()} {index+1} details'):
            left, right = st.columns(2)
            fee_currency = left.text_input(tr('Fee currency'), value=charge.currency, key=currency_key).upper()
            fee_date = right.date_input(tr('Fee date'), value=date.fromisoformat(charge.date) if charge.date else None,
                max_value=date.today(), key=key+'fee_date_'+suffix,
                help=tr('Leave empty to use the transaction date.'))
            external = st.checkbox(tr('Fee paid outside the linked cash account'), value=charge.external, key=key+'external_'+suffix) if book.account_id or charge.external else False
        fees.append((charge, fee, fee_currency, fee_date, external))
    with st.expander(tr('Fees paid in units')):
        from portfolio_app.interface.views.history.transaction_fields_ui import asset_fee_fields, parse_asset_fees
        asset_charges = asset_fee_fields(event, snapshot, key)
    with st.expander(tr('Settlement and note')):
        settlement = st.date_input(tr('Cash settlement date'), value=date.fromisoformat(event.value_date) if event.value_date else None,
            key=key+'settlement', help=tr('Leave empty for settlement on the transaction date.'))
        note = st.text_input(tr('Note'), value=event.note, key=key+'note')
        estimated = st.checkbox(tr('Estimated amounts'), value=event.estimated, key=key+'estimated')
        from portfolio_app.interface.views.history.transaction_fields_ui import order_input, parse_order, transaction_actions
        sequence = order_input(event.sequence, key+'sequence')
    preview = st.container()
    direct = identity in book.active_ids and event.kind in ('buy', 'sell')
    displayed = st.session_state.pop(history_key+'edit_comparison', None)
    save = transaction_actions('Save changes', key, history_key, revision,
                               snapshot.revision, help='Updates the holding and any linked cash immediately.' if direct else
                               'Saves the correction for review against the portfolio.')
    try:
        quantity_value = _decimal(quantity, field='New units per old unit' if event.kind == 'split' else 'Quantity')
        sequence = parse_order(sequence)
        asset_charges = parse_asset_fees(asset_charges)
        updated_fees = tuple(replace(c, amount=_decimal(v, optional=True, field=c.kind.title()), currency=currency,
            date=stamp.isoformat() if stamp else '', external=external) for c,v,currency,stamp,external in fees)
        known = all(c.amount is not None for c in updated_fees) if fees else event.charges_known
        # Preserve the absence of an explicitly confirmed zero fee on unchanged records.
        if not event.charges and known and all(c.amount == 0 for c in updated_fees):
            updated_fees = ()
        if not event.charges and event.currency and updated_fees == (Charge(None, event.currency),):
            updated_fees = ()
        price = _decimal(amount, optional=True, field=mode) if mode == 'Unit price' else None
        gross = _decimal(amount, optional=True, field=mode) if mode != 'Unit price' else None
        if mode == 'Unit price' and price == event.price and quantity_value == event.quantity:
            gross = event.amount
        candidate = correct_transaction(book, identity, date=stamp.isoformat() if stamp else '', quantity=quantity_value,
            price=price, amount=gross, currency=currency, charges=updated_fees, charges_known=known, asset_charges=asset_charges,
            value_date=settlement.isoformat() if settlement else '', note=note, estimated=estimated, sequence=sequence)
        accept_duplicate = False
        if direct and candidate != book:
            correction = candidate.records[-1]
            from portfolio_app.ledger.trade_commands import select_trade_correction
            candidate = select_trade_correction(book, candidate, identity)
            from portfolio_app.ledger.security_history import duplicate_candidates
            if any(correction.id in pair for pair in duplicate_candidates(candidate)):
                accept_duplicate = preview.checkbox(tr('This is a separate trade'), key=key+'duplicate')
            with preview:
                comparison, observation_revision, target = _preview_trade_correction(
                    directory, journal, snapshot, candidate, history_key+'edit_')
            st.session_state[history_key+'edit_comparison'] = comparison
            if save and displayed != comparison:
                preview.warning(tr('The comparison changed. Review the updated balances before saving.'))
                return
        if save:
            # Build from this submission's widget values. A callback argument
            # prepared on the previous render can silently save stale input.
            expected = st.session_state.pop(key+'submitted_revision')
            if direct and candidate != book:
                save_history(directory, candidate, expected_journal_revision=expected[0],
                    expected_holdings_revision=expected[1], activate=True, resolution='record',
                    accept_balance_change=True, accept_cash_change=True, accept_duplicates=accept_duplicate,
                    expected_observations_revision=observation_revision, expected_reporting_currency=target)
                _history_action(_key(directory, book.position_id), 'list')
            elif candidate != book or expected != (revision, snapshot.revision):
                _save_evidence(directory, candidate, *expected, screen='list')
            else:
                _history_action(_key(directory, book.position_id), 'list')
            rerun_after_dialog_edit()
        if not direct:
            preview.caption(tr('Full precision is preserved. Changes affect your holding only after Review against portfolio.'))
    except (DataError, ValueError) as exc:
        (preview.error if save else preview.caption)(str(exc))


def _correct_balance(directory, journal, revision, snapshot, book, row, key, *, original=None):
    """Correct a retained confirmation or append an explicitly later boundary."""
    from portfolio_app.ledger.holding_commands import latest_activity
    from portfolio_app.ledger.history_commands import correct_transaction
    from portfolio_app.ledger.security_history import balance_defaults
    if original:
        st.caption(tr('Correct this entry and review the effect on later transactions.'))
        defaults = balance_defaults(original.quantity, original.costs)
        if not original.costs:
            defaults.update(amount=original.amount, currency=original.currency)
        initial = date.fromisoformat(original.date)
    else:
        st.subheader(tr('Replace balance'))
        st.caption(tr('Tracking restarts from this date. Earlier transactions stay saved.'))
        defaults = opening_defaults(journal, book, snapshot.holdings)
        initial = date.today()
    key += 'replace_'
    stamp = st.date_input(tr('Balance date'), value=initial, max_value=date.today(), key=key+'date')
    quantity = st.text_input(tr('Total quantity'), value=str(defaults['quantity']), key=key+'quantity')
    cost = st.text_input(tr('Total acquisition cost'), value=str(defaults['amount']) if defaults['amount'] is not None else '', key=key+'cost')
    currency = st.text_input(tr('Cost currency'), value=defaults['currency'], key=key+'currency')
    if not stamp or not quantity.strip():
        st.caption(tr('Enter the balance date and total quantity.'))
        return
    try:
        fields = dict(date=stamp.isoformat(), quantity=_decimal(quantity, field='Total quantity'),
                      amount=_decimal(cost, optional=True, field='Total acquisition cost'), currency=currency.strip().upper())
        if fields['amount'] is not None and not fields['currency'] and fields['amount'] != defaults['amount']:
            raise DataError('Enter the currency for the acquisition cost.')
        _retain_opening_costs(fields, defaults)
        if original:
            if fields['quantity'] == defaults['quantity'] and fields['amount'] == defaults['amount'] and fields['currency'] == defaults['currency']:
                fields.update(amount=original.amount, currency=original.currency, costs=original.costs)
            elif fields.get('costs') == original.costs:
                fields.pop('costs')
            if original.kind == 'checkpoint' and fields['amount'] is not None:
                from portfolio_app.performance.cost_basis import component
                fields['costs'] = (component(fields['quantity'], fields['amount'], fields['currency']),)
                fields['amount'] = None
            identity = _record_id(original.id+str(revision), fields)
            candidate = correct_transaction(book, original.id, correction_id=identity, **fields)
            if candidate == book:
                return
            candidate = replace(candidate, active_ids=tuple(identity if i == original.id else i for i in book.active_ids))
        else:
            if fields['date'] <= latest_activity(journal)[book.position_id]:
                raise DataError('Choose a date after the latest activity. Edit the original entry in Transactions to correct it.')
            if 'costs' not in fields:
                from portfolio_app.performance.cost_basis import component
                fields['costs'] = (component(fields['quantity'], fields['amount'], fields['currency']),)
            fields.update(kind='checkpoint', source='confirmed_replacement', amount=None)
            event = SecurityEvent(_record_id(key+str(revision), fields), **fields)
            candidate = replace(append_evidence(book, (event,)), active_ids=(*book.active_ids, event.id))
        _activation(directory, journal, revision, snapshot, candidate, row, key, resolution='boundary',
                    replacement=original is None)
    except (DataError, ValueError) as exc:
        st.caption(tr(str(exc)))


def portfolio_history_scope(directory, holdings, config, journal, bucket, displayed):
    from portfolio_app.performance.history_scope import category_history_scope
    scope = category_history_scope(journal, holdings, config, bucket, displayed=displayed)
    unresolved = list(scope.unresolved)
    if not bucket:
        from portfolio_app.funds.leverage_settings import load_leverage_settings
        from portfolio_app.studies.futures_workspace import load_sandbox
        sandbox = load_sandbox(directory)
        settings, _ = load_leverage_settings(directory, future=sandbox[0] if sandbox else None)
        if any(item.id not in journal.adopted_liability_ids for item in settings.liabilities):
            unresolved.append('Adopt legacy liabilities into dated account records before calculating whole-portfolio history')
        if sandbox and not journal.has_broker_workspace:
            unresolved.append('Legacy futures simulations are not actual transaction history')
    return replace(scope, unresolved=tuple(unresolved))


def _overview_period(key):
    return st.session_state.get(key) or st.session_state.get(key+'_selection') or '1Y'


def _remember_overview_period(key):
    st.session_state[key+'_selection'] = st.session_state[key]


def prepare_portfolio_history(directory, holdings, *, config, journal=None, journal_revision=None, observation_snapshot=None, bucket='', displayed=None, current_valued=None, include_points=True, annualized=True):
    """Read once before choosing the initial Overview tab; no UI side effects."""
    from portfolio_app.interface.shared.currency_display import reporting_currency
    if journal is None:
        journal, _ = load_journal(directory)
    scope = portfolio_history_scope(directory, holdings, config, journal, bucket, displayed)
    if not scope.positions and not scope.accounts and not scope.unresolved:
        return None
    key = _key(directory, scope.key)
    observations, revision = observation_snapshot or load_observations(directory)
    period_key = _key(directory, '') + 'overview_period'
    period = _overview_period(period_key)
    calculation = prepared_history_calculation(directory, journal, observations, revision, journal_revision=journal_revision)
    view = prepared_history_view(directory,journal,scope,observations,revision,period,target=reporting_currency(),
                                 include_points=include_points,calculation=calculation,annualized=annualized,persist=True)
    from portfolio_app.performance.gain_accounting import current_component_values, summarize_known_gain
    current = current_values = None
    if current_valued is not None:
        current_values = current_component_values(current_valued, journal, calculation=calculation)
        # The ledger context owns the historical evidence. Only these current
        # row fields enter the supported-gain fallback for summary holdings.
        from portfolio_app.interface.shared.input_cache import cached_input
        fields = ['position_id', 'shares', 'unrealized_gain_reporting', 'cost_estimated']
        frame = current_valued.reindex(columns=fields)
        rows = tuple(frame.astype(object).where(frame.notna(), None).itertuples(index=False, name=None))
        gain_key = (calculation, scope, tuple(current_values.items()), rows)
        current = cached_input('overview_current_gain', gain_key,
            lambda: summarize_known_gain(journal, scope, observations, date.today().isoformat(), reporting_currency(),
                current_values=current_values, summary_rows=current_valued, calculation=calculation))
    return dict(journal=journal, scope=scope, key=key, period_key=period_key, observations=observations, revision=revision, view=view,
                history_holdings=holdings, current_gain=current, current_valued=current_valued, calculation=calculation, current_values=current_values,
                history_signature=(revision, period, date.today()))


def render_portfolio_history(directory, prepared, *, label='Portfolio value', percent=False, on_toggle_gain=None, automatic=False, input_revisions=None):
    render_history_results(directory, prepared['journal'], prepared['scope'], key=prepared['key'],
        label=label, prepared=prepared, percent=percent, on_toggle_gain=on_toggle_gain, automatic=automatic, input_revisions=input_revisions)


def render_history_results(directory, journal, scope, *, key, label='Historical value', prepared=None, percent=False, on_toggle_gain=None, automatic=False, show_summary=True, is_active=None, input_revisions=None, headline_repairs=None, include_inputs=True):
    options = dict(key=key, label=label, percent=percent, on_toggle_gain=on_toggle_gain, show_summary=show_summary, headline_repairs=headline_repairs)
    if not automatic:
        _render_history_results(directory, journal, scope, prepared=prepared, include_inputs=include_inputs, **options)
        return
    from portfolio_app.interface.shared.currency_display import reporting_currency
    from portfolio_app.performance.personal_history_refresh import refresher
    target = reporting_currency()
    def request_refresh(**kwargs):
        if input_revisions is not None:
            kwargs['input_revisions'] = input_revisions
            kwargs['fingerprint'] = (prepared['calculation'].fingerprint if prepared is not None else
                                     prepared_history_fingerprint(directory, journal, input_revisions[1]))
        return refresher.request(directory, journal, scope, target, **kwargs)
    refresh = request_refresh()
    cached = prepared
    signature = prepared.get('history_signature') if prepared else None
    observation_stamp, observation_snapshot = None, None
    if on_toggle_gain is not None:
        def toggle():
            on_toggle_gain()
            options['percent'] = not options['percent']
        options['on_toggle_gain'] = toggle

    from portfolio_app.interface.shared.dialog_runtime import local_dialog_updates
    @st.fragment
    @local_dialog_updates()
    def history_region():
        nonlocal cached, signature, observation_stamp, observation_snapshot
        if is_active is not None and not is_active():
            return
        from portfolio_app.interface.shared.input_cache import file_stamp, observation_snapshot as shared_observations
        read_observations = shared_observations if prepared is not None else load_observations
        current_stamp = file_stamp(directory/'history-observations.json')
        if current_stamp != observation_stamp:
            observation_snapshot = read_observations(directory)
            observation_stamp = current_stamp
        observations, revision = observation_snapshot
        period_key = prepared.get('period_key', key+'period') if prepared else key+'period'
        period = _overview_period(period_key) if prepared and 'period_key' in prepared else st.session_state.get(period_key) or '1Y'
        current = revision, period, date.today()
        if current != signature:
            same_evidence = signature is not None and (signature[0], signature[2]) == (revision, current[2])
            calculation = (cached['calculation'] if same_evidence else
                prepared_history_calculation(directory, journal, observations, revision, target=target,
                    journal_revision=input_revisions[1] if input_revisions else None))
            cached = dict(cached or {}, observations=observations, revision=revision,
                calculation=calculation, history_signature=current,
                view=prepared_history_view(directory, journal, scope, observations, revision, period, target=target,
                                           calculation=calculation))
            if not same_evidence and cached.get('current_valued') is not None:
                from portfolio_app.performance.gain_accounting import summarize_known_gain, current_component_values
                valued = cached['current_valued']
                cached['current_values'] = current_component_values(valued, journal, calculation=calculation)
                cached['current_gain'] = summarize_known_gain(journal, scope, observations, date.today().isoformat(), target,
                    current_values=cached['current_values'], summary_rows=valued, calculation=calculation)
            signature = current
        # Poll only the status element. On a revision, Overview also owns the
        # category comparison, while position charts can update locally.
        from portfolio_app.interface.shared.background_ui import owner_refresh_after_poll, refresh_allowed, status_fragment
        refresh_result = (owner_refresh_after_poll() if prepared is None and st.session_state.get('position_edit_dialog')
                          else st.rerun)
        pending_update = None
        @status_fragment()
        @local_dialog_updates()
        def status(poll):
            nonlocal refresh, observation_stamp, pending_update
            if is_active is not None and not is_active():
                return
            if refresh.pending and not refresher.pending(directory):
                refresh = request_refresh()
            latest_stamp = file_stamp(directory/'history-observations.json')
            changed = latest_stamp != observation_stamp
            if changed and prepared is not None and refresh_allowed():
                from portfolio_app.performance.history_update import start_update
                today = date.today()
                if pending_update is None:
                    future = start_update(directory, journal, revision, scope, period, target, today)
                    if future is None:
                        # Another chart or workspace currently occupies the bounded queue.
                        poll(0.25)
                        return
                    pending_update = latest_stamp, today, future
                stamp, requested_day, future = pending_update
                if not future.done():
                    poll(0.15)
                    return
                pending_update = None
                if (latest_stamp, today) != (stamp, requested_day):
                    poll(0.15)
                    return
                if future.exception() is None:
                    update = future.result()
                    if update is None:
                        observation_stamp, changed = stamp, False
                    else:
                        # The next full render verifies these identities against its own
                        # ledger, scope, dates, currency and observation revision.
                        calc = update.calculation
                        cache = st.session_state.setdefault('parsed_inputs', {})
                        identity = str(directory.resolve()), calc.fingerprint, update.revision, target, today
                        cache['history_calculation'] = identity, calc
                        entry, inputs = _view_cache_entry(directory, calc, update.revision, scope, period, target, today, True, True)
                        cache[entry] = inputs, update.view
                        st.rerun()
            if changed and read_observations(directory)[1] == revision:
                observation_stamp, changed = latest_stamp, False
            if changed and (prepared is None or refresh_allowed()):
                return refresh_result()
            if _automatic_history_status(key, refresh):
                refresh = request_refresh(force=True)
                return refresh_result()
            watch_dialog = prepared is None and st.session_state.get('position_edit_dialog')
            if refresh.pending or watch_dialog or changed:
                poll(2)
        _render_history_results(directory, journal, scope, prepared=cached,
            render_status=status, automatic=True, include_inputs=False, **options)
    history_region()
    if not include_inputs or observation_snapshot is None:
        return
    # Keep editable evidence controls outside the polling fragment.
    observations, revision = observation_snapshot
    _history_inputs(directory, journal, scope, observations, revision,
        cached['view'], target, key)


def _render_history_results(directory, journal, scope, *, key, label='Historical value', prepared=None, percent=False, on_toggle_gain=None, automatic=False, render_status=None, include_inputs=True, show_summary=True, headline_repairs=None):
    from portfolio_app.interface.shared.currency_display import reporting_currency, money
    from portfolio_app.performance.history_view import PERIODS
    from portfolio_app.interface.shared.number_format import annualized_qualifiers, return_metric
    target = reporting_currency()
    observations, revision = (prepared['observations'],prepared['revision']) if prepared else load_observations(directory)
    # Reserve the summary above the controls, while reading the widget first.
    summary = st.container()
    period_area = (st.container(key='tour_history_period')
                   if label == 'Portfolio value' and 'tour_step' in st.session_state else st)
    period_key = prepared.get('period_key', key+'period') if prepared else key+'period'
    overview = bool(prepared and 'period_key' in prepared)
    default = _overview_period(period_key) if overview else st.session_state.get(period_key) or '1Y'
    period = period_area.segmented_control(tr('Period'), PERIODS, default=default, required=True,
        key=period_key, label_visibility='collapsed', on_change=_remember_overview_period if overview else None,
        args=(period_key,) if overview else ()) or '1Y'
    view = prepared['view'] if prepared else prepared_history_view(directory,journal,scope,observations,revision,period,target=target)
    start,end,result = view.start,view.end,view.result
    full = view.all_result
    known = (prepared.get('current_gain') if prepared else None) or view.all_known
    from portfolio_app.interface.views.history.history_data_ui import HistoryReasonFormatter, render_return_inputs, scope_names
    formatter = HistoryReasonFormatter(journal, lambda: scope_names(
        directory, journal, scope, holdings=prepared.get('history_holdings') if prepared else None))
    def explanation(reasons):
        messages = formatter.format(reasons, limit=4)
        return ' '.join(messages[:3]) + (' More reasons are available.' if len(messages) > 3 else '')
    total_value, capital = known.value, known.capital
    gain = known.amount if view.covers_full_history else result.gain
    twr = full.time_weighted if view.covers_full_history else result.time_weighted
    value_key = 'history_value_'+key
    # Position histories keep a local unit choice; Overview shares its existing
    # display preference with Allocation.
    interaction_key = 'gain'
    if on_toggle_gain is None:
        unit_key = key+'gain_percent'
        percent = st.session_state.get(unit_key, False)
        def on_toggle_gain():
            st.session_state[unit_key] = not st.session_state.get(unit_key, False)
        interaction_key = value_key
    displayed_gain = (100*twr if twr is not None else None) if percent else gain
    gain_text = return_metric(displayed_gain) if percent else (money(gain,signed=True) if gain is not None else tr('Unavailable'))
    gain_tooltip = format_message(
        'Daily TWR · {period} · Click for amount' if percent else 'Gain · {period} · Click for TWR',
        period=tr('All history') if view.covers_full_history else period)
    gain_help = (tr('Estimated TWR: uses supplied transaction estimates and the normal daily timing convention.')
                 if (full if view.covers_full_history else result).estimated else '') if percent else (
                     tr(known.coverage_help) if known.coverage_note == 'Estimated gain' else '')
    twr_result = full if view.covers_full_history else result
    hover_help = gain_help
    option_help = tr('Estimated TWR uses recorded option premiums where closing prices were missing.') if percent else ''
    if percent and twr_result.twr_option_estimate:
        gain_help = ' '.join(filter(None, (gain_help, option_help)))
    if gain_help:
        gain_tooltip += ' · '+gain_help
    indexed = prepared['calculation'].observations if prepared and prepared.get('calculation') else None
    with summary:
        if not show_summary and twr is None:
            with st.container(horizontal=True, vertical_alignment='center'):
                status = st.empty()
                # The headline and chart can refresh independently; only share removals
                # between controls rendered against the same observation revision.
                offered = headline_repairs.get(revision, ()) if headline_repairs else ()
                details = render_return_inputs(directory, journal, scope, observations, revision,
                                               twr_result.time_weighted_reasons, key+'twr_', indexed=indexed, exclude=offered)
                if details or percent:
                    status.caption(tr('TWR unavailable'), help=explanation(twr_result.time_weighted_reasons))
        if show_summary:
            cols = st.columns([2,1,1])
            with cols[0].container(key=value_key):
                st.metric(tr(label), money(total_value), delta=gain_text,
                    delta_color=('inverse' if percent and displayed_gain < 0 else 'normal') if displayed_gain else 'off', delta_arrow='off',
                    help=f"{'TWR' if percent else 'Gain'}: {'all history' if view.covers_full_history else period}. Chart hover: total to date. "
                        + ('Daily convention: inflows at day start, outflows at day end; fees included. ' if percent else '')
                        + gain_help + ' '
                        + explanation((full if view.covers_full_history else result).time_weighted_reasons if percent else known.reasons))
                if known.partial and known.coverage_note != 'Estimated gain':
                    st.caption(tr(known.coverage_note), help=tr(known.coverage_help))
            from portfolio_app.interface.shared.metric_interactions import toggle_gain_unit
            toggle_gain_unit(percent=percent, on_toggle=on_toggle_gain, container_key=value_key, interaction_key=interaction_key, tooltip=gain_tooltip)
            with cols[1].container(key=key+'hover_capital'):
                st.metric(tr('Invested capital'), money(capital),
                    help=format_message('Known opening acquisition cost (account opening equity for cash/debt/futures), plus net '
                        'external contributions. After sales this is not remaining acquisition cost and can be '
                        'negative. Snapshot market value separately seeds returns. Current basis as of {as_of}; '
                        'unchanged by chart period.',
                        as_of=known.as_of))
            cols[2].metric(tr('Annualized return · all history'), return_metric(None if full.money_weighted is None else 100*full.money_weighted),
                help=f'All history · {view.all_start} – {view.all_end}. Money-weighted; fixed across periods and hover.'
                    + annualized_qualifiers(full.money_weighted, full.days, full.estimated)
                    + (' '+explanation(full.money_weighted_reasons) if full.money_weighted is None else ''))
            annualized_repairs = set()
            if full.money_weighted is None:
                with cols[2]:
                    render_return_inputs(directory, journal, scope, observations, revision,
                                         full.money_weighted_reasons, key+'annualized_', indexed=indexed, offered=annualized_repairs)
            if percent and twr is None:
                with cols[0]:
                    render_return_inputs(directory, journal, scope, observations, revision,
                                         twr_result.time_weighted_reasons, key+'twr_', indexed=indexed, exclude=annualized_repairs)
    # Keep sibling paths stable as the chart appears and loading/retry controls
    # change. Streamlit otherwise shows the new caption beside its stale copy
    # until the fragment finishes rendering.
    sections = render_sections(key, 'plot', 'market_refresh_status', 'valuation_status')
    plot = sections['plot']
    points = view.points
    if sum(p['Value'] is not None for p in points) >= 2:
        import plotly.graph_objects as go
        from portfolio_app.interface.shared.charts import style_figure, chart_config, PALETTE
        figure = style_figure(go.Figure())
        for name in ('Value', 'Invested capital'):
            if any(p[name] is not None for p in points):
                figure.add_trace(go.Scatter(x=[p['Date'] for p in points], y=[p[name] for p in points], name=name, connectgaps=True,
                    customdata=[[p['Total gain'], p['TWR'], p['TWR option estimate']] for p in points] if name == 'Value' else None,
                    mode='lines', line=dict(shape='hv' if name == 'Invested capital' else 'linear',
                        dash='dash' if name == 'Invested capital' else 'solid',
                        width=1.5 if name == 'Invested capital' else 2.5,
                        color='#87919f' if name == 'Invested capital' else PALETTE[0])))
        figure.update_layout(yaxis_title=target, height=340, margin=dict(l=0,r=0,t=12,b=0),
            xaxis=dict(range=[view.requested_start,view.today]), legend=dict(orientation='h',y=1.12,x=0),
            meta=dict(historyInspection=dict(currency=target, symbol_money=True, metrics=[
                dict(key=value_key, trace='Value', label=label, summary=money(total_value),
                    gainSummary=gain_text, gainAmount=float(displayed_gain) if displayed_gain is not None else None,
                    gainPercent=percent, gainTooltip=gain_tooltip, gainHelp=hover_help, optionHelp=option_help),
                dict(key=key+'hover_capital', trace='Invested capital', label='Invested capital', summary=money(capital))] if show_summary else [])))
        figure = chart_hover(money_history_axes(figure, target))
        if not show_summary:
            # Keep dated personal figures in the tooltip; position headlines stay
            # on their current/all-history basis in both Price and Holdings.
            trace = next(t for t in figure.data if t.name == 'Value')
            trace.text = [f'Total gain: {money(p["Total gain"], signed=True)}<br>TWR: '
                          + return_metric(None if p['TWR'] is None else 100*p['TWR']) for p in points]
            trace.hovertemplate = trace.hovertemplate.replace('<extra>', '<br>%{text}<extra>')
        if any(p.get('Price as of') or p.get('FX as of') for p in points):
            trace = next(t for t in figure.data if t.name == 'Value')
            previous_text = list(trace.text) if trace.text is not None else [''] * len(points)
            trace.text = [text + ('<br>Quote as of: '+p['Price as of'] if p.get('Price as of') else '')
                          + ('<br>FX as of: '+p['FX as of'] if p.get('FX as of') else '')
                          for text, p in zip(previous_text, points)]
            if show_summary:
                trace.hovertemplate = trace.hovertemplate.replace('<extra>', '<br>%{text}<extra>')
        plot.plotly_chart(figure, key=key+'chart', width='stretch', config=chart_config(fullscreen=True))
    elif view.useful:
        plot.caption(tr('Not enough valuations in this period. Choose a longer period to see history.'))
    else:
        if not automatic:
            plot.caption(tr('Load historical prices to chart your saved transactions.'))
    with sections['market_refresh_status']:
        if automatic:
            render_status()
        elif not (directory / '.public-demo').is_file():
            _load_market_observations(directory, journal, scope, observations, revision, view.all_start, view.today, target, key)
    notes = []
    if view.all_end != view.today:
        notes.append(f'Latest valuation: {view.all_end}')
    carried = sorted({e.as_of for e in full.valuation_evidence if e.kind == 'price' and e.as_of != e.requested_date})
    if carried:
        notes.append('Market closed · Quotes as of '+', '.join(carried))
    carried_fx = sorted({e.as_of for e in full.valuation_evidence if e.kind == 'fx' and e.as_of != e.requested_date})
    if carried_fx:
        notes.append('Prior close · FX as of '+', '.join(carried_fx))
    if view.missing:
        notes.append('Some valuations missing · lines connect available values')
    if notes:
        sections['valuation_status'].caption(' · '.join(notes))
    if include_inputs:
        _history_inputs(directory, journal, scope, observations, revision, view, target, key)


def _history_inputs(directory, journal, scope, observations, revision, view, target, key):
    from portfolio_app.interface.views.history.history_data_ui import render_history_data
    render_history_data(directory, journal, scope, observations, revision, view, target, key)


def _load_market_observations(directory, journal, scope, observations, revision, start, end, target, key):
    from portfolio_app.performance.personal_market import download_scope_observations
    if st.button(tr('Load prices and FX'), key=key+'fetch_market',
                 help=tr('Load available dated market observations through today. Transactions stay unchanged.')):
        try:
            with st.spinner(tr('Loading historical prices and FX…')):
                updated, errors = download_scope_observations(directory, journal, scope, observations, start, end, target)
                if updated != observations:
                    save_observations(directory, updated, revision)
            st.session_state[key+'download_status'] = errors or ['Available observations saved.' if updated != observations else 'No new observations available. Supply missing dates manually.']
            st.rerun()
        except (DataError, ValueError, OSError) as exc:
            _show_error(exc)
    for message in st.session_state.get(key+'download_status', []):
        st.caption(message)


def _automatic_history_status(key, refresh):
    # Publish the empty state as well. Another fragment can start its tick
    # before the browser retires elements from the preceding status update.
    notice = st.empty()
    if refresh.pending:
        notice.caption(tr('Loading historical prices and FX…'))
    elif getattr(refresh, 'errors', ()):
        with notice.container():
            st.caption(tr('Some historical market data is unavailable'), help=' '.join(refresh.errors))
            if st.button(tr('Retry prices'), key=key+'fetch_retry'):
                return True
