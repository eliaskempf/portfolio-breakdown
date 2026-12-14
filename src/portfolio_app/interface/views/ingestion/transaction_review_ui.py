"""CSV transaction list, source details and optional selection."""
from decimal import Decimal

import pandas as pd
import streamlit as st

from portfolio_app.ingestion.transaction_csv import source_reference
from portfolio_app.interface.views.history.history_ui import _KIND_LABELS
from portfolio_app.interface.shared.language import format_message, tr
from portfolio_app.interface.shared.money import format_money
from portfolio_app.portfolio.position_entry import compact_decimal


def _amount(amount, currency):
    if not amount:
        return tr('Unknown')
    if not currency:
        return compact_decimal(amount)
    value = Decimal(amount)
    if 0 < value < Decimal('.01'):
        return '< ' + format_money(Decimal('.01'), currency)
    return format_money(value, currency)


def _entry(row, event):
    facts = row.facts
    asset, quantity = facts['asset_id'], compact_decimal(event.quantity)
    if event.kind == 'swap':
        asset += ' → ' + facts['received_asset_id']
        quantity += ' → ' + compact_decimal(event.received_quantity)
    value = '—'
    for field, currency in [('gross_amount', 'currency'), ('valuation_amount', 'valuation_currency'),
                            ('acquisition_cost', 'acquisition_currency')]:
        if facts.get(field):
            value = _amount(facts[field], facts[currency])
            estimated = (event.estimated if field == 'gross_amount' else
                         event.valuation_quality == 'estimated' if field == 'valuation_amount' else
                         facts.get('cost_quality') == 'estimated')
            if estimated and not (facts[currency] and 0 < abs(Decimal(facts[field])) < Decimal('.01')):
                value = format_message('{value} · estimated', value=value)
            break
    else:
        if event.kind in ('buy', 'sell', 'reward', 'swap'):
            value = tr('Unknown')
    if facts['fee_asset_id']:
        fee = _amount(facts['fee_amount'], '') + ' ' + facts['fee_asset_id']
    else:
        fee = _amount(facts['fee_amount'], facts['fee_currency'] or facts['currency'])
    kind = {'exchange_receipt': 'Received in exchange', 'unpaid_receipt': 'Received without payment'}.get(
        facts['event_type'], _KIND_LABELS.get(event.kind, event.kind.title()))
    return {'Date': row.date, 'Asset': asset, 'Type': tr(kind),
            'Quantity': quantity, 'Value': value, 'Fee': fee}


def _source_detail(row):
    reference = source_reference(row.raw)
    if reference:
        st.caption(tr('CSV reference'))
        st.code(reference, language=None, wrap_lines=True)
    # Display the supplied precision and provenance, including older CSV schemas.
    fields = {k.replace('_', ' ').capitalize(): v for k, v in row.raw.items() if v and k not in ('reference', 'event_id', 'schema_version', 'source_id')}
    st.table(pd.DataFrame(fields.items(), columns=[tr('Field'), tr('Source value')]), hide_index=True)


def render_transactions(valid, active, retained, superseded, token):
    entries = []
    for row, event in valid:
        entry = _entry(row, event)
        if event.id in superseded:
            entry['Status'] = tr('Superseded')
        elif event.id in retained:
            entry['Status'] = tr('Applied') if event.id in active else tr('Saved; not applied')
        entries.append(entry)
    ready = sum(e.id not in active and e.id not in superseded for _, e in valid)
    st.markdown('**' + tr('Transactions') + '** · ' + format_message('{count} ready', count=ready))
    if ready:
        st.dataframe(pd.DataFrame(entries).fillna(''), hide_index=True, width='stretch')
    else:
        selection = st.dataframe(pd.DataFrame(entries).fillna(''), hide_index=True, width='stretch',
            selection_mode='single-row', on_select='rerun', key='import_tx_'+token+'details')
        if selection.selection.rows:
            _source_detail(valid[selection.selection.rows[0]][0])
