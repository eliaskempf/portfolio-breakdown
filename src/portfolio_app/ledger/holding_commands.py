"""Explicit end-of-day confirmations, independent of trades and quote dates."""
from dataclasses import replace
from datetime import date
from io import StringIO
from uuid import uuid4

import pandas as pd

from portfolio_app.ledger.account_journal import load_journal
from portfolio_app.ledger.history_commands import proposed_journal, record_reviews, reviewed_holding_source
from portfolio_app.ledger.history_publication import publish_account_documents
from portfolio_app.ledger.security_history import (
    SecurityBook, SecurityEvent, affected_positions, append_evidence, current_records,
    effective_holdings, recorded_balance, selected_events,
)
from portfolio_app.portfolio.holdings import DataError, parse_holdings
from portfolio_app.workspace.workspace_lock import workspace_lock


def latest_activity(journal):
    """Include movements recorded on a counterparty, including asset fees."""
    latest = {}
    for book in journal.securities:
        for event in selected_events(book):
            for key in affected_positions(book, event):
                latest[key] = max(event.date, latest.get(key, ''))
    return latest


def confirmation_status(row, book):
    if book and book.active:
        active = set(book.active_ids)
        if any(event.id not in active for event in current_records(book)):
            return 'Applied history with pending changes'
        boundaries = [e for e in selected_events(book) if e.kind in ('opening', 'checkpoint')]
        if boundaries and boundaries[-1].source == 'confirmed_replacement':
            return 'Replacement balance'
        if boundaries and boundaries[-1].source == 'legacy_confirmation':
            return 'Converted holding'
        return 'Applied history'
    if book and (book.records or book.reviews):
        return 'Review in Transactions'
    if not row.get('holdings_confirmed_on'):
        return 'Undated holding'
    from portfolio_app.performance.cost_basis import active_components
    if any(p.get('date', '') > row['holdings_confirmed_on'] for p in active_components(row)):
        return 'Verify holding date'
    return 'Verify replacement date' if row.get('balance_replaced_at') else 'Dated holding'


def confirmed_book(row, book, source):
    stamp = row.get('holdings_confirmed_on')
    if not stamp or row.get('instrument_type') == 'cash':
        raise DataError('Confirm a dated security holding before starting history.')
    if book and (book.active or any(e.kind in ('opening', 'checkpoint') for e in current_records(book))):
        raise DataError('Review the existing starting balance in Transactions.')
    if book and book.instrument_id != row.id:
        raise DataError('The selected holding no longer matches its history.')
    quantity, costs = recorded_balance(row, None)
    if any(p.get('date', '') > stamp for p in costs):
        raise DataError('The holding date precedes a recorded cost. Check the starting balance.')
    book = (replace(book, **reviewed_holding_source(row)) if book else
            SecurityBook(row.position_id, row.id, **reviewed_holding_source(row)))
    event = SecurityEvent(uuid4().hex, 'opening', stamp, quantity=quantity,
                          costs=costs if quantity else (), source=source)
    return replace(append_evidence(book, (event,)), active_ids=(*book.active_ids, event.id))


def prepare_confirmations(journal, holdings, openings, *, source, replacements=(), cash_account_id=''):
    """Activate only the reviewed balances. Pending evidence stays pending."""
    books = {b.position_id: b for b in journal.securities}
    linked = {link.position_id for link in journal.cash_links}
    indexed = holdings.set_index('position_id', drop=False)
    changes = []
    for identity in openings:
        if identity in linked or identity not in indexed.index:
            raise DataError('Choose an existing security holding.')
        row = indexed.loc[identity]
        book = books.get(identity)
        if source == 'legacy_confirmation':
            if book and book.active and any(e.source == source for e in selected_events(book)):
                continue
            if confirmation_status(row, book) not in ('Dated holding', 'Verify replacement date'):
                raise DataError('Review the holding date and any pending transactions before conversion.')
        confirmed = confirmed_book(row, book, source)
        if cash_account_id:
            if book:
                raise DataError('History identity and active cash binding cannot change.')
            confirmed = replace(confirmed, account_id=cash_account_id)
        changes.append(confirmed)
    if replacements:
        latest = latest_activity(journal)
        for identity, event in replacements.items():
            book = books[identity]
            if event.date <= latest[identity]:
                raise DataError('Choose a date after the latest activity. Edit the original entry in Transactions to correct it.')
            changes.append(replace(append_evidence(book, (event,)), active_ids=(*book.active_ids, event.id)))
    if not changes:
        return journal
    proposed = proposed_journal(journal, changes, check_order=True)
    effective_holdings(holdings, proposed.securities)
    return record_reviews(proposed, {b.position_id for b in changes}, date.today().isoformat(), resolution='boundary')


def publish_confirmations(path, content, openings, *, source, expected_revision,
                          expected_journal_revision, replacements=(), allocation=None, cash_account_id=''):
    """Publish frozen identities, compatibility CSV and reviewed boundaries together."""
    with workspace_lock(path.parent):
        journal, revision = load_journal(path.parent)
        if expected_journal_revision is not ... and revision != expected_journal_revision:
            raise DataError('History or holdings changed. Reload and review again.')
        holdings = parse_holdings(content)
        proposed = prepare_confirmations(journal, holdings, openings, source=source, replacements=replacements, cash_account_id=cash_account_id)
        if proposed is journal:
            return
        if 'position_key' not in holdings:
            raw = pd.read_csv(StringIO(content), dtype=str, keep_default_na=False)
            raw['position_key'] = holdings.position_id
            content = raw.to_csv(index=False)
        documents = {'holdings.csv': (content, expected_revision)}
        if allocation:
            from portfolio_app.portfolio.allocation import allocation_content
            documents['allocation.yaml'] = (allocation_content(allocation[0]), allocation[1])
        publish_account_documents(path.parent, proposed, revision, documents)


def convert_summaries(path, identities, *, expected_revision, expected_journal_revision):
    """Explicit, revision-bound selection from Update balances. No write on repeat."""
    from portfolio_app.workspace.storage import revision
    with workspace_lock(path.parent):
        if revision(path) != expected_revision:
            raise DataError('Holdings changed. Reload before saving.')
        publish_confirmations(path, path.read_bytes().decode('utf-8-sig'), set(identities),
                              source='legacy_confirmation', expected_revision=expected_revision,
                              expected_journal_revision=expected_journal_revision)
