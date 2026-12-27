"""Generate synthetic v2 batch files for compatibility tests only."""
from decimal import Decimal
import json
from uuid import uuid4

from portfolio_app.performance.cost_basis import (
    FIELD, ReconciledPurchases, active_components, component, encode_components, freeze_historical, supplied_conversion,
)
from portfolio_app.portfolio.positions import save_position
from portfolio_app.portfolio.purchases import Purchase, read_opening, read_purchase_history, summarize_purchases


def purchases(rows):
    return [Purchase(r.get('date', ''), Decimal(r['shares']), Decimal(r['price']) if r.get('price') else None,
                     Decimal(r.get('fees') or '0')) for r in rows]


def seed_legacy_batch(path, fields, rows, *, currency, expected_revision, position_id=None, mode='add',
                      reporting_currency='EUR', historical=None):
    opening = read_opening(path, expected_revision, position_id)
    items = purchases(rows)
    summary = summarize_purchases(items, currency, opening, mode=mode)
    parts = active_components(opening) if mode == 'add' and summary.previous_shares else []
    records = []
    for item, raw in zip(items, rows, strict=True):
        amount = item.shares * item.price + item.fees if item.price is not None else None
        part = component(item.shares, amount, summary.currency, item.date)
        record = dict(date=item.date, shares=str(item.shares), price=raw.get('price', ''), fees=str(item.fees))
        if raw.get('fx_rate'):
            record['fx_rate'] = raw['fx_rate']
            supplied_conversion(part, reporting_currency, rate=Decimal(raw['fx_rate']))
        records.append(record)
        parts.append(part)
    if mode == 'reconcile' and summary.batch_shares != summary.total_shares:
        parts = ReconciledPurchases(parts, len(parts), summary.total_shares)
    parts = freeze_historical(parts, reporting_currency, historical)
    history = read_purchase_history(opening.get('purchase_history', ''))
    average = '' if summary.average is None else str(summary.average)
    history.append(dict(version=2, batch_id=uuid4().hex, saved_at='2026-10-01T12:00:00+00:00', mode=mode,
        currency=summary.currency, purchases=records, result_shares=str(summary.total_shares), result_average=average,
        opening={key: opening.get(key, '') for key in ('shares', 'acquisition_price', 'acquisition_currency')}))
    values = dict(fields, shares=str(summary.total_shares), acquisition_price=average,
                  acquisition_currency=summary.currency if average else '', purchase_history=json.dumps(history))
    values[FIELD] = encode_components(parts, values, csv_values=True)
    return save_position(path, values, expected_revision=expected_revision, position_id=position_id)
