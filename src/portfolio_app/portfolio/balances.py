"""Review end-of-day replacements against the applied ledger and legacy summaries."""
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from collections.abc import Mapping

import pandas as pd

from portfolio_app.portfolio.holdings import DataError, parse_holdings
from portfolio_app.portfolio.costs import average_from_total
from portfolio_app.portfolio.positions import EMPTY_CSV
from portfolio_app.workspace.storage import revision, save_document

BALANCE_FIELDS = {'shares', 'acquisition_price', 'acquisition_currency', 'holdings_confirmed_on'}


def replacement_changes(edited: pd.DataFrame, original: pd.DataFrame, *, total_buy_in: bool = False,
                        confirmed_on: str | None = None) -> dict[str, dict]:
    """Normalize balance inputs to the existing per-unit cost representation."""
    previous = original.set_index('position_id')
    changes = {}
    for _, row in edited.iterrows():
        values = {column: row[column] for column in BALANCE_FIELDS if column in row}
        if total_buy_in:
            old = previous.loc[row.position_id]
            old_total = old.shares * old.acquisition_price
            same_total = (pd.isna(row.total_buy_in) and pd.isna(old_total)) or row.total_buy_in == old_total
            if row.shares == old.shares and same_total:
                values['acquisition_price'] = old.acquisition_price
            else:
                try:
                    values['acquisition_price'] = average_from_total(row.total_buy_in, row.shares)
                    if pd.notna(row.total_buy_in):
                        values['total_buy_in'] = row.total_buy_in
                except DataError as exc:
                    raise DataError(f'{row["name"]}: {exc}') from exc
        if confirmed_on:
            values['holdings_confirmed_on'] = confirmed_on
        changes[row.position_id] = values
    return changes


def patch_holdings(path: Path, changes: Mapping[str, Mapping], *, expected_revision: str | None,
                   replacement: bool = False, expected_journal_revision=...) -> None:
    from portfolio_app.workspace.workspace_lock import workspace_lock
    with workspace_lock(path.parent):
        if replacement:
            return _review_balances(path, changes, expected_revision, expected_journal_revision, save=True)
        from portfolio_app.ledger.security_history import assert_security_editable
        for identity, fields in changes.items():
            assert_security_editable(path, [identity], fields)
            if 'holdings_confirmed_on' in fields:
                raise DataError('Use Update balances to confirm a holding date.')
        csv = _balance_patch_csv(path, changes, expected_revision=expected_revision, replacement=False)
        save_document(path, csv, expected_revision)


def preview_replacement(path, changes, *, expected_revision, expected_journal_revision=...):
    return _review_balances(path, changes, expected_revision, expected_journal_revision, save=False)


def _review_balances(path, changes, expected, journal_expected, *, save):
    from decimal import Decimal
    from uuid import uuid4
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.ledger.holding_commands import prepare_confirmations, publish_confirmations
    from portfolio_app.ledger.security_history import SecurityEvent, effective_holdings, replay_securities
    from portfolio_app.performance.cost_basis import aggregate_component, decimal, opening_cost_row
    from portfolio_app.portfolio.positions import read_snapshot

    snapshot = read_snapshot(path)
    journal, journal_revision = load_journal(path.parent)
    if snapshot.revision != expected or (journal_expected is not ... and journal_revision != journal_expected):
        raise DataError('History or holdings changed. Reload and review again.')
    state = replay_securities(journal.securities)
    rows = effective_holdings(snapshot.holdings, journal.securities, security_state=state).set_index('position_id', drop=False)
    edits, replacements, openings, differences = {}, {}, [], []
    for key, fields in changes.items():
        if key not in rows.index or set(fields) - BALANCE_FIELDS - {'total_buy_in'}:
            raise DataError('Choose an existing holding and only edit its balance fields.')
        row = rows.loc[key]
        active = state.positions.get(key)
        original = opening_cost_row(row)
        before = {f: str(original.get(f, '') or '') for f in BALANCE_FIELDS}
        if active:
            before['shares'] = str(active.quantity)
        values = before.copy()
        changed = set()
        for field in ('shares', 'acquisition_price', 'acquisition_currency', 'holdings_confirmed_on'):
            if field not in fields:
                continue
            value = fields[field]
            new = '' if value is None or pd.isna(value) else str(value).strip()
            old = before[field]
            delta = None
            if field in ('shares', 'acquisition_price'):
                left, right = decimal(old), decimal(new)
                if new and (right is None or right < 0) or field == 'shares' and not new:
                    raise DataError('Quantity and amounts must be finite and nonnegative.')
                # An untouched grid float must never replace a more precise source token.
                if left == right or isinstance(value, float) and value == row[field]:
                    continue
                if field == 'shares':
                    delta = right - left
            elif old.upper() == new.upper():
                continue
            values[field] = new
            changed.add(field)
            differences.append((key, field, old, new, delta))
        if not changed:
            continue
        stamp = values['holdings_confirmed_on']
        if values['acquisition_price'] and not values['acquisition_currency'] and 'acquisition_price' in changed:
            raise DataError('A changed buy-in needs its recorded currency.')
        if active:
            if not stamp:
                raise DataError('Enter the confirmation date for the replacement balance.')
            quantity = Decimal(values['shares'])
            if changed == {'holdings_confirmed_on'}:
                costs = active.costs
            else:
                cost = aggregate_component(values)
                if 'total_buy_in' in fields:
                    cost['amount'] = str(fields['total_buy_in'])
                costs = (cost,)
            replacements[key] = SecurityEvent(uuid4().hex, 'checkpoint', stamp, quantity=quantity,
                                              costs=costs, source='confirmed_replacement')
        else:
            edits[key] = {f: values[f] for f in changed}
            if 'total_buy_in' in fields:
                from portfolio_app.performance.cost_basis import encode_components, FIELD
                part = dict(aggregate_component(values), amount=str(fields['total_buy_in']))
                edits[key][FIELD] = encode_components([part], values, csv_values=True)
            if stamp and row.get('instrument_type') != 'cash':
                openings.append(key)
    if not differences:
        return [] if not save else None
    content = (_balance_patch_csv(path, edits, expected_revision=expected, replacement=True) if edits
               else path.read_bytes().decode('utf-8-sig'))
    if openings or replacements:
        if save:
            publish_confirmations(path, content, openings, source='holding_confirmation', expected_revision=expected,
                                  expected_journal_revision=journal_revision, replacements=replacements)
        else:
            prepare_confirmations(journal, parse_holdings(content), openings, source='holding_confirmation',
                                  replacements=replacements)
    elif save:
        save_document(path, content, expected)
    if not save:
        return differences


def _balance_patch_csv(path, changes, *, expected_revision, replacement):
    from portfolio_app.portfolio.actual_portfolio import assert_cash_editable
    assert_cash_editable(path, changes)
    if revision(path) != expected_revision:
        raise DataError('Holdings changed. Reload before saving.')
    content = path.read_text(encoding='utf-8-sig') if path.exists() else EMPTY_CSV
    current = parse_holdings(content)
    raw = pd.read_csv(StringIO(content), dtype=str, keep_default_na=False)
    if replacement:
        for column in ('acquisition_price', 'acquisition_currency'):
            if column not in raw:
                raw[column] = ''
    if set(changes) - set(current.position_id):
        raise DataError('A selected position no longer exists. Reload before saving.')
    indices = dict(zip(current.position_id, current.index))
    for key, fields in changes.items():
        if set(fields) & {'position_key', 'position_id', 'id'}:
            raise DataError('Position identity cannot be edited.')
        index = indices[key]
        before = raw.loc[index].to_dict()
        for column, value in fields.items():
            if column not in raw:
                raw[column] = ''
            raw.at[index, column] = '' if value is None or pd.isna(value) else str(value).strip()
        from portfolio_app.performance.cost_basis import FIELD, encode_components, aggregate_component, fingerprint, same_summary
        if FIELD not in fields and not same_summary(fingerprint(before), fingerprint(raw.loc[index])):
            if FIELD not in raw:
                raw[FIELD] = ''
            raw.at[index, FIELD] = encode_components([aggregate_component(raw.loc[index])], raw.loc[index], csv_values=True)
        if replacement and 'shares' in fields:
            price, currency = raw.at[index, 'acquisition_price'], raw.at[index, 'acquisition_currency'] if 'acquisition_currency' in raw else ''
            if price and not currency:
                try:
                    unchanged = float(price) == current.at[index, 'acquisition_price']
                except ValueError:
                    unchanged = False
                if not unchanged:
                    raise DataError('A changed buy-in needs its recorded currency.')
            if 'balance_replaced_at' not in raw:
                raw['balance_replaced_at'] = ''
            raw.at[index, 'balance_replaced_at'] = datetime.now(timezone.utc).isoformat()
    csv = raw.to_csv(index=False)
    parse_holdings(csv)
    return csv
