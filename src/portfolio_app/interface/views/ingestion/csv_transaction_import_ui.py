"""CSV extraction and mapping feeding the ordinary transaction history."""
from portfolio_app.interface.shared.language import format_message, localized_dialog, tr
from concurrent.futures import Future
from datetime import date
from pathlib import Path
from uuid import uuid4
import re

import pandas as pd
import streamlit as st

from portfolio_app.ledger.account_journal import load_journal
from portfolio_app.ingestion.csv_transaction_imports import event_for, prepare_import
from portfolio_app.portfolio.holdings import DataError, parse_holdings
from portfolio_app.interface.shared.import_state import review_control, clear_transaction_draft
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.workspace.storage import revision as file_revision
from portfolio_app.ingestion.transaction_csv import SIMPLE_FIELDS, TransactionRow, digest, read_csv, repeated_upload_rows, retain_import_interpretations
from portfolio_app.ledger.transaction_import_commands import positions_content, save_transaction_import


def control(widget, *args, key, **kwargs):
    return review_control(widget, *args, key='import_tx_'+key, **kwargs)


def _saved_source_labels(receipts):
    groups = {}
    for receipt in receipts:
        groups.setdefault(receipt.facts['source_id'], []).append(receipt)
    labels = {}
    for number, (source, entries) in enumerate(groups.items(), 1):
        label = f'Saved transactions {number}'
        # Only display a short, word-like name explicitly supplied by the file.
        # Older importers also generated source keys, including account IDs.
        if (len(source) <= 64 and source.casefold() != 'transactions'
                and re.fullmatch(r"[^\W_]+(?:[ ’'.&-]+[^\W_]+)*", source)
                and re.search(r'\b[^\W\d_]{2,}\b', source)
                and not re.search(r'\d{5,}', source)
                and not re.fullmatch(r'[a-fA-F0-9-]{8,}', source)
                and all(entry.raw.get('source_id') == source for entry in entries)):
            label = source + ' (CSV source)' if re.fullmatch(r'Saved transactions \d+', source, re.I) else source
        dates = [entry.facts.get('effective_date') or entry.facts.get('timestamp_utc', '')[:10]
                 for entry in entries]
        dates = [day for day in dates if day]
        labels[source] = label + (f' · {min(dates)} – {max(dates)}' if dates else '')
    return labels


def _rows(journal):
    mode = control(st.radio, 'Transactions', ['Upload CSV', 'Saved imports'], horizontal=True,
                   key='input') if journal.transaction_imports else 'Upload CSV'
    if mode == 'Saved imports':
        labels = _saved_source_labels(journal.transaction_imports)
        source = control(st.selectbox, 'Import', list(labels), format_func=labels.get, key='saved_source')
        if journal.kept_imports:
            accepted = {r.id for r in journal.transaction_imports}
            kept = {r.id: r for r in journal.kept_imports if r.facts['source_id'] == source and r.id not in accepted}
            if kept:
                choices = {r.id: f'{i}. {r.facts["event_id"]} · {r.facts["asset_id"]} · '
                           f'{r.facts.get("effective_date") or r.facts["timestamp_utc"][:10]}'
                           for i, r in enumerate(kept.values(), 1)}
                chosen = control(st.selectbox, 'Reconsider kept correction', list(kept), index=None,
                                 placeholder='Choose a saved decision', format_func=choices.get,
                                 key='kept_choice_'+digest(list(kept))[:16],
                                 help='Compare the previously declined source with the current transaction.')
                if chosen:
                    receipt = kept[chosen]
                    return (TransactionRow(receipt.raw, receipt.facts, receipt.issues),), receipt.id
        replaced = {r.replaces for r in journal.transaction_imports if r.replaces}
        return tuple(TransactionRow(r.raw, r.facts, r.issues) for r in journal.transaction_imports
                     if r.facts['source_id'] == source and r.id not in replaced), None
    upload_key = f"import_tx_upload_{st.session_state.get('import_upload_generation', 0)}"
    def remember_upload():
        if upload := st.session_state.get(upload_key):
            st.session_state['import_tx_content'] = (upload.name, upload.getvalue())
    st.file_uploader(tr('Transaction CSV'), type=['csv'], key=upload_key, on_change=remember_upload)
    content = st.session_state.get('import_tx_content')
    if content:
        st.caption(content[0])
        rows = read_csv(content[1])
        repeated = repeated_upload_rows(rows)
        if repeated:
            with st.expander(format_message('Repeated CSV rows skipped · {repeated_count}', repeated_count=len(repeated))):
                st.caption(tr('Each reference identifies one trade. Give separate trades their own references in the CSV.'))
                st.table(pd.DataFrame([
                    {'Reference': row.key[1], 'First CSV row': repeated[row.row_number], 'Skipped CSV row': row.row_number}
                    for row in rows if row.row_number in repeated
                ]), hide_index=True)
            rows = tuple(row for row in rows if row.row_number not in repeated)
        return rows, None
    st.download_button(tr('Download CSV template'), ','.join(SIMPLE_FIELDS)+'\n',
                       file_name='transactions.csv', mime='text/csv')
    return (), None


def _changed_sources(rows, journal, token, revision, reconsider):
    latest = {(r.facts['source_id'], r.facts['event_id']): r for r in journal.transaction_imports}
    retained = {r.id for r in journal.transaction_imports}
    kept = {r.id for r in journal.kept_imports} - retained
    conflicts = {r.identity: r for r in rows if all(r.key) and r.key in latest
                 and r.identity not in retained and (r.identity not in kept or r.identity == reconsider)}
    corrections, decisions = [], []
    pending = 0
    if conflicts:
        owners = {e.id: b for b in journal.securities for e in b.records}
        events_by_id = {(b.position_id, e.id): e for b in journal.securities for e in b.records}
        from portfolio_app.ledger.security_history import latest_records
        lineages = {b.position_id: latest_records(b) for b in journal.securities}
        receipts = {r.id: r for r in journal.transaction_imports}
        for row in conflicts.values():
            previous = latest[row.key]
            label = f'{row.date} · {row.facts["asset_id"]} · {row.facts["event_type"].replace("_", " ").title()}'
            with st.expander(format_message('Changed transaction · {label} · {key}', label=label, key=row.key[1])):
                changes = [{'Field': key.replace('_', ' ').capitalize(),
                            'Saved source': previous.facts.get(key) or 'Unknown',
                            'New source': value or 'Unknown'}
                           for key, value in row.facts.items() if value != previous.facts.get(key)
                           and key not in ('source_id', 'event_id', 'schema_version', 'group_id')]
                st.table(pd.DataFrame(changes), hide_index=True)
                ancestor = previous
                while ancestor.id not in owners and ancestor.replaces:
                    ancestor = receipts[ancestor.replaces]
                book = owners.get(ancestor.id)
                current = events_by_id.get((book.position_id, ancestor.id)) if book else None
                if current is not None:
                    roots, latest_events = lineages[book.position_id]
                    current = latest_events.get(roots[current.id], current)
                    # A pending source revision may itself replace a user's
                    # active edit/removal. Stop at accepted source authority;
                    # older superseded edits were already reviewed then.
                    while current.id in receipts and current.id not in book.active_ids and current.replaces:
                        current = events_by_id[book.position_id, current.replaces]
                if current is not None and current.id not in receipts:
                    if current.kind == 'void':
                        st.warning(tr('Use correction restores your removed transaction.'))
                    else:
                        st.warning(tr('Use correction replaces your later edit.'))
                        from portfolio_app.interface.views.history.history_ui import _transaction_table
                        events, labels = [current], ['Current history']
                        try:
                            mapped = {(a, asset): p for a, asset, p in previous.positions}
                            events.append(event_for(row, mapped))
                            labels.append('New source')
                        except (DataError, ValueError):
                            pass  # The ordinary row validation below shows the problem.
                        table = _transaction_table(events, book).drop(columns='Status')
                        table.insert(0, 'Version', labels)
                        st.table(table, hide_index=True)
                choice = control(st.radio, 'Source decision', ['Keep current', 'Use correction'], horizontal=True,
                                 index=0 if row.identity == reconsider else None, label_visibility='collapsed',
                                 key=f'{token}correction_{row.identity}_{revision}',
                                 help='Keep current remembers these exact source facts. Use correction sends them to review.')
                if choice is None:
                    pending += 1
                elif choice == 'Use correction':
                    corrections.append(row.identity)
                elif row.identity not in kept:
                    decisions.append(row.identity)
    return corrections, decisions, kept.difference(corrections).union(decisions), pending


def _superseded(journal):
    return ({e.replaces for book in journal.securities for e in book.records if e.replaces}
            | {r.replaces for r in journal.transaction_imports if r.replaces})


def _discard():
    st.button(tr('Discard'), type='tertiary', key='import_tx_discard', on_click=clear_transaction_draft,
              help=tr('Clear this review and return to upload. Saved transactions are retained.'))


def render_transaction_import(directory, *, demo=False):
    directory = Path(directory)
    _select_transactions(directory, demo=demo)
    if st.session_state.get('import_tx_review'):
        _review_dialog(directory)


def _select_transactions(directory, *, demo):
    discard_shown = False
    try:
        st.subheader(tr('Import transactions'))
        journal, revision = load_journal(directory)
        snapshot = read_snapshot(directory/'holdings.csv')
        source_rows, reconsider = _rows(journal)
        # Saved decisions already carry the exact source interpretation.
        rows = source_rows if reconsider else retain_import_interpretations(source_rows, journal.transaction_imports, journal.kept_imports)
        if not rows:
            if st.session_state.get('import_tx_content') or st.session_state.get('import_tx_input') == 'Saved imports':
                _discard()
            return
        if len({r.facts['source_id'] for r in rows}) != 1:
            raise DataError('Review one source ledger at a time.')
        token = digest([r.identity for r in rows])[:16]+'_'
        from portfolio_app.performance.history_observations import load_observations
        from portfolio_app.portfolio.portfolio_settings import load_settings
        observations, observation_revision = load_observations(directory)
        target = load_settings(directory).reporting_currency
        baseline = revision, snapshot.revision, observation_revision, target, file_revision(directory/'allocation.yaml')
        baseline_key = 'import_tx_baseline_'+token
        if st.session_state.setdefault(baseline_key, baseline) != baseline:
            if st.session_state.get('import_tx_review'):
                return  # The open dialog owns the reload action.
            st.warning(tr('Portfolio changed. Reload this review before applying.'))
            if st.button(tr('Reload transaction review')):
                st.session_state.pop(baseline_key, None)
                st.rerun()
            _discard()
            return
        corrections, keep_ids, kept, pending = _changed_sources(rows, journal, token, revision, reconsider)
        reconsider_ids = [reconsider] if reconsider in corrections else []
        working_rows = [r for r in rows if r.identity not in kept] if kept else rows
        previously_kept = len({r.identity for r in rows if r.identity in kept} - set(keep_ids)) if kept else 0
        if previously_kept:
            st.caption(format_message('Kept current · {previously_kept}', previously_kept=previously_kept), help=tr('Reconsider a saved decision under Saved imports.'))
        if keep_ids:
            st.caption(format_message('Keep on save · {keep_ids_count}', keep_ids_count=len(keep_ids)))
        def save_decisions():
            if st.button(tr('Save decisions'), type='primary', key='import_tx_save_decisions'):
                decisions = set(keep_ids)
                save_transaction_import(directory, [r for r in rows if r.identity in decisions], {},
                                        expected_journal_revision=revision, expected_holdings_revision=snapshot.revision,
                                        keep_ids=decisions)
                st.session_state.pop(baseline_key, None)
                st.rerun()
        if not working_rows:
            if keep_ids:
                save_decisions()
            _discard()
            return
        from portfolio_app.interface.views.ingestion.transaction_mapping_ui import render_mapping
        mapping, additions, listing_changes = render_mapping(directory, snapshot, journal, working_rows, token, currency=target, demo=demo)
        content = positions_content((directory/'holdings.csv').read_text(encoding='utf-8-sig')
                                    if (directory/'holdings.csv').exists() else '', snapshot, additions, listing_changes=listing_changes)
        proposed_holdings = parse_holdings(content)
        from portfolio_app.ledger.transaction_import_commands import _validate_categories
        _validate_categories(directory, proposed_holdings)
        valid, errors = [], []
        for row in working_rows:
            try:
                valid.append((row, event_for(row, mapping)))
            except (DataError, ValueError) as exc:
                problem = 'Choose a holding for every asset used by this transaction.' if str(exc).startswith('Map the custody position') else str(exc)
                errors.append({'Date': row.date or 'Unknown', 'Asset': row.facts['asset_id'], 'Problem': problem})
        from portfolio_app.interface.views.ingestion.transaction_review_ui import render_transactions
        active = {i for b in journal.securities for i in b.active_ids}
        selected = [r.identity for r, _ in valid]
        positions = set(mapping.values()) if selected else set()
        books = {b.position_id: b for b in journal.securities}
        from portfolio_app.ledger.security_history import selected_events
        supplied_starts = {mapping[r.facts['account_id'], r.facts['asset_id']] for r in working_rows
            if r.identity in selected and r.facts['event_type'] in ('opening', 'checkpoint')}
        needs_start = [p for p in sorted(positions) if p not in supplied_starts and
            (p not in books or not any(e.kind in ('opening', 'checkpoint') for e in selected_events(books[p])))]
        from portfolio_app.ledger.security_history import CONFIRMED_SOURCES
        from portfolio_app.ingestion.transaction_matching import holding_label
        replaced = []
        zero = False
        for pos in sorted(positions & books.keys()):
            for opening in selected_events(books[pos]):
                if opening.source not in CONFIRMED_SOURCES:
                    continue
                new = [event for r, event in valid if r.identity not in active and
                       any(mapping.get(pair) == pos for pair in r.pairs)]
                supply = any(e.kind == 'opening' for e in new)
                if not supply and not any(e.date <= opening.date and e.kind != 'checkpoint' for e in new):
                    continue
                name = holding_label(proposed_holdings.loc[proposed_holdings.position_id.eq(pos)].iloc[0])
                label = format_message('Replace the opening for {name} on {date}', name=name, date=opening.date)
                if not supply:
                    label += ' · ' + tr('Zero holdings before the first transaction')
                if control(st.checkbox, label, key=token+'replace_'+opening.id):
                    replaced.append(opening.id)
                    if not supply:
                        zero = True
        if needs_start:
            names = proposed_holdings.set_index('position_id')['name']
            start = control(st.radio, format_message('Starting balance · {names}', names=', '.join(names[p] for p in needs_start)),
                ['Zero holdings', 'Earlier holdings'], horizontal=True,
                key=token+'start', help='Use zero only when the export starts at the first acquisition. An incomplete export needs a recorded starting balance.')
            zero = start == 'Zero holdings'
        # Collapse multiple owned locations only for genuinely unmapped legacy
        # files; existing bindings and linked cash keep their reviewed semantics.
        aggregate = tuple(sorted({a for a, _ in mapping})) if len({a for a, _ in mapping}) > 1 and not any(b.custody_id for b in books.values() if b.position_id in positions) else ()
        options = dict(selected_ids=selected, starts_at_zero=zero, replace_openings=tuple(replaced), allow_incomplete=True,
                       correction_ids=corrections, keep_ids=keep_ids, reconsider_ids=reconsider_ids, aggregate_accounts=aggregate)
        blockers = []
        if errors:
            blockers.append(f'Resolve the {len(errors)} transaction {"row" if len(errors) == 1 else "rows"} needing attention.')
        if pending:
            blockers.append(f'Choose a decision for {pending} changed transaction' + ('s.' if pending != 1 else '.'))
        keep_only = bool(keep_ids and not selected and not pending and not corrections)
        if not selected and not errors and not keep_only:
            blockers.append('No transactions available to review.')
        if needs_start and not zero:
            blockers.append('Record the earlier starting balance in the position’s Transactions view, or include it in the CSV.')
        if blockers:
            st.caption(' '.join(blockers))
        eligible = set(selected) - active - _superseded(journal)
        fields = dict(rows=rows, mapping=mapping, additions=additions, listing_changes=listing_changes,
                      options=options, token=token, baseline=baseline, needs_start=needs_start, zero=zero)
        review = st.session_state.get('import_tx_parked_review')
        if review is None or any(review[k] != value for k, value in fields.items()):
            fields['review_revision'] = uuid4().hex
            if review and review['token'] == token:
                marked = eligible.intersection(review.get('excluded_duplicates', ()))
                skipped = eligible.intersection(review.get('skipped_transactions', ()))
                if review['baseline'] == baseline and review['mapping'] == mapping:
                    fields['excluded_duplicates'] = marked
                else:
                    # Recheck duplicate matches against the new holdings, keeping the rows unchecked.
                    skipped.update(marked)
                fields['skipped_transactions'] = skipped
            review = st.session_state['import_tx_parked_review'] = fields
        if eligible:
            from portfolio_app.interface.views.ingestion.transaction_checklist import transaction_checklist
            _prepare_checklist(review, journal, proposed_holdings, eligible, observations, target, not blockers)
            recorded = len(set(selected) - eligible)
            if recorded:
                st.caption(format_message('Already recorded · {count}', count=recorded))
            transaction_checklist(review, eligible, 'import_tx_'+token+'selection')
        elif valid:
            render_transactions(valid, active, {r.id for r in journal.transaction_imports}, _superseded(journal), token)
        if errors:
            st.markdown(tr('**Transactions needing attention**'))
            st.dataframe(pd.DataFrame(errors), hide_index=True, width='stretch')
        main, end = st.columns([4, 1])
        actions = main.container(horizontal=True)
        with end.container(horizontal=True, horizontal_alignment='right'):
            _discard()
            discard_shown = True
        if keep_only:
            with actions:
                save_decisions()
        elif actions.button(tr('Review against portfolio'), type='primary',
                          disabled=bool(blockers), key='import_tx_review_start'):
            st.session_state['import_tx_review'] = review
        if not reconsider_ids and actions.button(tr('Save upload for later'),
                help=tr('Save the entire upload. Holdings change only when you apply an import.'), disabled=bool(pending), key='import_tx_save_evidence'):
            existing_mapping = {pair: p for pair, p in mapping.items() if p in set(snapshot.holdings.position_id)}
            result = save_transaction_import(directory, rows, existing_mapping,
                expected_journal_revision=revision, expected_holdings_revision=snapshot.revision,
                correction_ids=corrections, keep_ids=keep_ids)
            st.session_state.pop(baseline_key, None)
            st.session_state['import_tx_notice'] = f'{result.added} records saved'
            st.rerun()
        if notice := st.session_state.get('import_tx_notice'):
            st.caption(notice)
    except (DataError, ValueError, UnicodeError, OSError) as exc:
        st.warning(str(exc))
        if not discard_shown and not st.session_state.get('import_tx_review') and (
                st.session_state.get('import_tx_content') or st.session_state.get('import_tx_input') == 'Saved imports'):
            _discard()


def _prepare_checklist(draft, journal, holdings, eligible, observations, target, can_review):
    from portfolio_app.ingestion.csv_transaction_imports import receipt_holdings
    from portfolio_app.interface.views.ingestion.transaction_checklist import similar_rows
    from portfolio_app.performance.history_observations import ObservationFX

    order = st.session_state.get('import_tx_'+draft['token']+'review_order', {})
    if draft.get('checklist_context') == (can_review, order):
        return
    draft['checklist_context'] = can_review, dict(order)
    preview = None
    if can_review:
        try:
            preview = prepare_import(journal, holdings, draft['rows'], draft['mapping'],
                historical=ObservationFX(observations), target=target, include_activity=True,
                accept_duplicates=True, order_overrides=order, **draft['options'])
        except (DataError, ValueError):
            # A subset may still be valid. Review reports the error for the actual selection.
            pass
    draft['full_preview'] = preview
    draft['receipt_holdings'] = receipt_holdings(draft['rows'], draft['mapping'],
                                               preview.journal if preview else journal)
    draft['holding_labels'] = holdings[['position_id', 'name', 'account']].to_dict('records')
    if preview:
        draft['similar_rows'] = similar_rows(preview, draft['rows'], eligible, order)


def _return_to_import():
    if draft := st.session_state.pop('import_tx_review', None):
        st.session_state['import_tx_parked_review'] = draft


@localized_dialog('Review against portfolio', width='large', on_dismiss=_return_to_import)
def _review_dialog(directory):
    draft = st.session_state.get('import_tx_review')
    if not draft:
        st.rerun()
    try:
        _review_import(directory, draft)
    except (DataError, ValueError, UnicodeError, OSError) as exc:
        st.warning(str(exc))


def _review_import(directory, draft):
    from portfolio_app.performance.history_observations import load_observations, ObservationFX
    from portfolio_app.portfolio.portfolio_settings import load_settings
    from portfolio_app.interface.views.history.history_review_ui import ReviewPreview, render_history_review
    journal, revision = load_journal(directory)
    snapshot = read_snapshot(directory/'holdings.csv')
    observations, observation_revision = load_observations(directory)
    target = load_settings(directory).reporting_currency
    allocation_revision = file_revision(directory/'allocation.yaml')
    baseline = revision, snapshot.revision, observation_revision, target, allocation_revision
    if draft['baseline'] != baseline:
        st.warning(tr('Portfolio changed. Reload this review before applying.'))
        def reload():
            st.session_state.pop('import_tx_baseline_'+draft['token'], None)
            st.session_state.pop('import_tx_review', None)
        st.button(tr('Reload transaction review'), on_click=reload)
        return
    content = positions_content((directory/'holdings.csv').read_text(encoding='utf-8-sig')
        if (directory/'holdings.csv').exists() else '', snapshot, draft['additions'], listing_changes=draft['listing_changes'])
    holdings = parse_holdings(content)
    active = {i for b in journal.securities for i in b.active_ids}
    review_key = 'import_tx_'+draft['token']+'review_'
    balances = st.container()
    warnings = st.container()
    eligible = set(draft['options']['selected_ids']) - active - _superseded(journal)
    deferred = set(draft.get('skipped_transactions', ())) & eligible
    duplicates = set(draft.get('excluded_duplicates', ())) & eligible
    from portfolio_app.ledger.history_order import original_order_ids
    def options(excluded):
        excluded = original_order_ids(excluded, st.session_state.get(review_key+'order', {}))
        previously_kept = set(draft['options'].get('reconsider_ids', ())) - deferred
        stay_kept = previously_kept.intersection(excluded)
        return {**draft['options'], 'selected_ids':[i for i in draft['options']['selected_ids'] if i not in excluded and i not in deferred],
                'reconsider_ids': previously_kept - stay_kept, 'correction_ids': set(draft['options']['correction_ids']) - stay_kept - deferred,
                'keep_ids': set(draft['options']['keep_ids']) - deferred, 'deferred_ids': deferred,
                'excluded_ids': excluded - stay_kept, 'accept_duplicates':True,
                'order_overrides': st.session_state.get(review_key+'order', {})}
    def build(excluded):
        order = st.session_state.get(review_key+'order', {})
        preview = None
        if not deferred and not excluded and draft.get('checklist_context') == (True, order):
            preview = draft.get('full_preview')
        if preview is None:
            preview = prepare_import(journal, holdings, draft['rows'], draft['mapping'], target=target,
                historical=ObservationFX(observations), include_activity=True, **options(excluded))
        if 'Saved opening excluded from reconstructed history.' in preview.warnings:
            warnings.warning(tr('Saved opening excluded from reconstructed history.'))
        if preview.matches:
            from portfolio_app.interface.views.ingestion.transaction_checklist import similar_rows
            matches = similar_rows(preview, draft['rows'], eligible, order)
            draft.setdefault('similar_rows', {}).update(matches)
            for message in dict.fromkeys(matches.values()):
                warnings.caption(message)
        return ReviewPreview(preview.journal, preview.comparisons if preview.applied else (),
            cash=preview.cash_changes, known_positions=frozenset(snapshot.holdings.position_id),
            checkpoints=preview.checkpoints, excluded=preview.excluded, applied=preview.applied)
    def apply(excluded):
        reviewed_options = options(excluded)
        # A tab click can replace this script while the journal is being written.
        # Publish the outcome before touching Streamlit again after the write.
        completion = Future()
        st.session_state['import_tx_save'] = completion
        saved = False
        try:
            save_transaction_import(directory, draft['rows'], draft['mapping'], expected_journal_revision=revision,
                expected_holdings_revision=snapshot.revision, additions=draft['additions'], listing_changes=draft['listing_changes'],
                accept_reconciliation=True, accept_checkpoints=True, comparison_date=date.today().isoformat(),
                expected_observations_revision=observation_revision,
                expected_allocation_revision=allocation_revision,
                expected_reporting_currency=target, **reviewed_options)
            saved = True
        finally:
            completion.set_result(saved)
        st.rerun()
    result = render_history_review(build, key=review_key, apply=apply, keep=_return_to_import, keep_label=tr('Edit selection'), balances=balances,
                          selection_revision=draft['review_revision'], decisions_pending=bool(set(draft['options']['keep_ids']) - deferred), csv_exclusions=duplicates, deferred_transactions=deferred)
    if result and result.applied and (deferred or duplicates):
        balances.caption(format_message('Transactions to import: {count}', count=result.applied))
    if result and result.applied:
        from portfolio_app.interface.views.ingestion.transaction_checklist import selected_notes
        included = eligible - deferred - duplicates
        with warnings:
            selected_notes(row for row in draft['rows'] if row.identity in included)
