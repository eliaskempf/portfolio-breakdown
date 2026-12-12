"""CSV transaction list, source details and optional selection."""
from decimal import Decimal

import pandas as pd
import streamlit as st

from portfolio_app.ingestion.transaction_csv import digest, source_reference
from portfolio_app.interface.views.history.history_ui import _KIND_LABELS
from portfolio_app.interface.shared.import_state import review_control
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
            if estimated:
                value = format_message('{value} · estimated', value=value)
            break
    else:
        if event.kind in ('buy', 'sell', 'reward', 'swap'):
            value = tr('Unknown')
    if facts['fee_asset_id']:
        fee = _amount(facts['fee_amount'], '') + ' ' + facts['fee_asset_id']
    else:
        fee = _amount(facts['fee_amount'], facts['fee_currency'] or facts['currency'])
    return {'Date': row.date, 'Asset': asset, 'Type': tr(_KIND_LABELS.get(event.kind, event.kind.title())),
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
    assets = sorted({asset for row, _ in valid for _, asset in row.pairs})
    heading, filter_col = st.columns([4, 2], vertical_alignment='center')
    asset = review_control(filter_col.selectbox, 'Show transactions for', ['', *assets],
        format_func=lambda value: value or 'All assets', key='import_tx_'+token+'view_asset',
        filter_mode=None, label_visibility='collapsed',
        help='Filters this table only. Exchanges and asset fees also appear under the asset they affect.')
    visible = [(r, e) for r, e in valid if not asset or any(symbol == asset for _, symbol in r.pairs)]
    entries = []
    for row, event in visible:
        entry = _entry(row, event)
        if event.id in superseded:
            entry['Status'] = tr('Superseded')
        elif event.id in retained:
            entry['Status'] = tr('Applied') if event.id in active else tr('Saved; not applied')
        entries.append(entry)
    ready = sum(e.id not in active and e.id not in superseded for _, e in visible)
    heading.markdown('**' + tr('Transactions') + '** · ' + format_message('{count} ready', count=ready))
    selection = st.dataframe(pd.DataFrame(entries).fillna(''), hide_index=True, width='stretch',
        selection_mode='single-row', on_select='rerun', key='import_tx_'+token+'details_'+digest([e.id for _, e in visible])[:16])
    if selection.selection.rows:
        _source_detail(visible[selection.selection.rows[0]][0])
    else:
        st.caption(tr('Select a row for its CSV reference and exact amounts.'))


def choose_transactions(rows, eligible, holding_deferred, key, draft):
    """Keep row deferrals in the draft even when the chooser is collapsed."""
    skipped = draft.setdefault('skipped_transactions', set())
    panel = st.expander(tr('Choose transactions'), key=key+'chooser', on_change='rerun')
    if not panel.open:
        return skipped
    groups = {}
    for row in rows:
        group = row.facts['group_id']
        group_key = (row.key[0], group) if group else (row.identity,)
        groups.setdefault(group_key, []).append(row)
    with panel:
        for members in groups.values():
            ids = {row.identity for row in members}
            if ids.isdisjoint(eligible):
                continue
            labels = []
            for row in members:
                f = row.facts
                label = f"{row.date} · {f['event_type'].replace('_', ' ').title()} · {f['quantity']} {f['asset_id']}"
                if f['received_asset_id']:
                    label += f" → {f['received_quantity']} {f['received_asset_id']}"
                if f['gross_amount']:
                    label += ' · ' + _amount(f['gross_amount'], f['currency'])
                labels.append(label)
            blocked = not ids.isdisjoint(holding_deferred)
            widget_key = key+'row_'+digest(sorted(ids))[:16]
            if blocked:
                st.checkbox(' / '.join(labels), key=widget_key+'_holding', value=False, disabled=True)
                continue
            def change(ids=ids, widget_key=widget_key):
                if st.session_state[widget_key]:
                    skipped.difference_update(ids)
                else:
                    skipped.update(ids)
            references = [source_reference(row.raw) for row in members]
            st.checkbox(' / '.join(labels), value=ids.isdisjoint(skipped), key=widget_key, on_change=change,
                        help=' · '.join(filter(None, references)) or None)
    return skipped
