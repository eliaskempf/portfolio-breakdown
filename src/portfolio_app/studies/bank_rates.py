"""Dated study bank yields and their saved publisher evidence."""
from bisect import bisect_left
from dataclasses import asdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

import pandas as pd

from portfolio_app.market.acquisition import read_source
from portfolio_app.market.rate_evidence import can_supersede
from portfolio_app.market.rate_feeds import can_correct_overnight
from portfolio_app.market.rate_windows import opening_rate_day
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.studies.study_market import BENCHMARKS


def benchmark_start(currency: str, opening: date, last: date) -> date:
    """Retain the recent month and the rate applicable to the first accrual."""
    recent = last - timedelta(days=30)
    if (opening - recent).days >= 7:
        return recent
    return min(recent, opening_rate_day(currency, opening))


def _check_import(existing, evidence, observed, updates):
    """Compare only within an explicitly requested window, before editing any row."""
    currency = observed.currency
    if observed.source != BENCHMARKS[currency][2]:
        return
    request = observed.requested or (min(updates), max(updates))
    rates = {row['date']: row['bank_credit'] for row in existing if row.get('currency') == currency
             and row.get('date') and row.get('source') == observed.source}
    if not rates:
        return
    prior = {}
    for item in evidence:
        if item['currency'] == currency and item['source'] == observed.source and item['dates']:
            source = read_source(item.get('provenance'))
            since = item.get('start', min(item['dates']))
            for day in item['dates']:
                prior.setdefault(day, (source, since, item.get('percent', {}).get(day)))

    def conflict():
        raise DataError('The benchmark conflicts with saved rates. The schedule is unchanged.')

    if any(request[0] <= day <= request[1] and day not in updates for day in rates):
        conflict()
    published = dict(observed.published)
    history = sorted(rates)
    for day, rate in updates.items():
        if day in rates:
            owner, _, raw = prior.get(day, (None, day, None))
            if not can_supersede(owner, observed.provenance) or (raw is not None and day not in published):
                conflict()
            if rate == rates[day] and (raw is None or Decimal(raw) == Decimal(published[day])):
                continue
        else:
            # Only a covered gap is a change. Do not compare unrelated
            # acquisitions or a new release beyond the previous last date.
            i = bisect_left(history, day)
            if i == len(history):
                continue
            next_day = history[i]
            owner, first, _ = prior.get(next_day, (None, history[0], None))
            if day < first:
                continue
        if not can_correct_overnight(currency, owner, observed.provenance):
            conflict()


def bank_rate_rows(existing, observed, pool, evidence=()):
    """Update observed bank rates while preserving other dated assumptions."""
    if pool is None or any(pd.isna(pool.get(field)) for field in ('broker_credit', 'broker_debit')):
        raise DataError(f'Enter broker credit and debit rates for {observed.currency} in the cash table.')
    updates = {stamp.date().isoformat(): float(rate) for stamp, rate in observed.values.items()}
    # Explicit manual bank rates are pinned. A dated row containing only
    # broker assumptions can receive a new bank observation.
    for row in existing:
        if (row.get('currency') == observed.currency and row.get('source') != observed.source
                and row.get('bank_credit') is not None):
            updates.pop(row.get('date'), None)
    if not updates:
        return list(existing)
    try:
        _check_import(existing, evidence, observed, updates)
    except DataError:
        raise
    except (KeyError, TypeError, InvalidOperation, AttributeError, ValueError) as exc:
        raise DataError('Could not verify the saved bank rates. The schedule is unchanged.') from exc
    rows = []
    matched = set()
    for row in existing:
        day = row.get('date')
        if row.get('currency') == observed.currency and day in updates:
            row = {**row, 'bank_credit': updates[day], 'source': observed.source}
            matched.add(day)
        rows.append(row)
    for day, rate in updates.items():
        if day not in matched:
            rows.append(dict(date=day, currency=observed.currency, bank_credit=rate,
                broker_credit=pool['broker_credit'], broker_debit=pool['broker_debit'], source=observed.source))
    return rows


def bank_evidence(observed):
    # Keep one record per publication request, including only its actual effective dates.
    entry = dict(currency=observed.currency, benchmark=observed.benchmark, source=observed.source,
                 day_count=observed.day_count, qualification=observed.qualification,
                 provenance=asdict(observed.provenance) if observed.provenance else None,
                 dates=observed.values.index.strftime('%Y-%m-%d').tolist())
    if observed.requested:
        entry['start'] = observed.requested[0]
    if observed.published:
        entry['percent'] = dict(observed.published)
    return entry


def retain_bank_evidence(records, previous, rows):
    """Keep only unchanged bank observations. Broker assumptions have no publisher."""
    def key(row):
        return row.get('currency'), row.get('date'), row.get('source')

    before = {key(row): row.get('bank_credit') for row in previous}
    downloaded = {record['source'] for record in records}
    # Earlier versions saved only the benchmark URL in the editable table.
    downloaded.update(url for _, _, url in BENCHMARKS.values())
    reset = False
    valid = set()
    for row in rows:
        if row.get('source') in downloaded:
            if key(row) in before and row.get('bank_credit') == before[key(row)]:
                valid.add(key(row))
            else:
                row['source'] = 'Manual'
                reset = True
    kept = []
    # A shorter matching import can change delivery, but it does not erase
    # earlier knowledge of gaps before a shared observation.
    earliest = {}
    for record in records:
        if record.get('start'):
            for day in record['dates']:
                identity = record['currency'], day, record['source']
                earliest[identity] = min(record['start'], earliest.get(identity, day))
    # New imports come first. Repeated downloads may overlap by just a few days.
    for record in records:
        days = []
        for day in record['dates']:
            identity = record['currency'], day, record['source']
            if identity in valid:
                days.append(day)
                valid.remove(identity)
        if days:
            saved = {**record, 'dates': days}
            if record.get('start'):
                saved['start'] = min(earliest[record['currency'], day, record['source']] for day in days)
            if isinstance(record.get('percent'), dict):
                saved['percent'] = {day: record['percent'][day] for day in days if day in record['percent']}
            kept.append(saved)
    return kept, reset
