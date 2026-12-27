"""Read-only explanation of the proposed share balances, independent of the portfolio delta."""
from datetime import date
from decimal import Decimal

import pandas as pd
import streamlit as st

from portfolio_app.ingestion.transaction_matching import holding_label
from portfolio_app.interface.shared.language import display_date, format_message, tr
from portfolio_app.interface.shared.money import format_money
from portfolio_app.interface.views.history.purchase_review_table import format_quantity
from portfolio_app.ledger.review_activity import balance_change, reviewed_activity, unit_change


def _signed(value):
    return ('+' if value > 0 else '') + format_quantity(value)


def _price(event):
    if event.kind not in ('buy', 'sell'):
        return '—'
    price = event.price
    if price is None and event.amount is not None:
        # A gross-only import may imply a recurring decimal.
        price = Decimal(format(event.amount / event.quantity, '.10g'))
    if price is not None and price != Decimal(f'{price:.2f}'):
        return f'{format_quantity(price)} {event.currency}'
    return format_money(price, event.currency)


def _holding_activity(item, entries):
    from portfolio_app.interface.views.history.history_ui import _transaction_kind

    position = item['position_id']
    opening = None
    rows = []
    for owner, event in sorted(entries, key=lambda pair: (pair[1].date, pair[1].sequence, pair[0])):
        kind = _transaction_kind(event)
        if owner == position and event.kind in ('opening', 'checkpoint'):
            # A later checkpoint replaces the running quantity. Keep it visible
            # among the rows and measure the final movement from that date.
            opening = event
            if not rows:
                continue
            shares = '= ' + format_quantity(event.quantity)
        elif owner == position and event.kind == 'split':
            shares = '×' + format_quantity(event.quantity)
        else:
            change = unit_change(owner, event, position)
            shares = _signed(change) if change is not None else '—'
            if owner != position and event.other_position_id != position:
                kind = 'Fee in units'
        rows.append((display_date(date.fromisoformat(event.date)), tr(kind), shares,
                     _price(event) if owner == position else '—'))
    if rows:
        columns = [tr('Date'), tr('Transaction'), tr('Shares'), tr('Unit price')]
        st.table(pd.DataFrame(rows, columns=columns), hide_index=True, border='horizontal',
                 height=360 if len(rows) > 10 else 'content')
    start = opening.quantity
    end = Decimal(item['after_quantity'])
    net = balance_change(opening, end)
    label = tr('Opening balance') if opening.source == 'confirmed_zero_start' else format_message(
        'Opening balance · {date}', date=date.fromisoformat(opening.date))
    totals = {label: format_quantity(start), tr('Net change'): _signed(net),
              tr('Resulting balance'): format_quantity(end)}
    st.table(pd.DataFrame([totals]), hide_index=True, border='horizontal')


def render_review_transactions(preview, key):
    count, grouped = reviewed_activity(preview.journal.securities,
                                       (c['position_id'] for c in preview.comparisons))
    if not count:
        # Keep the effective date visible on a balance-only review.
        from portfolio_app.interface.views.history.history_ui import _event_label
        for item in preview.comparisons:
            entries = grouped[item['position_id']]
            if entries:
                opening = max((event for _, event in entries), key=lambda e: (e.date, e.sequence))
                if opening.source != 'confirmed_zero_start':
                    label = _event_label(opening)
                    st.caption(label if len(grouped) == 1 else f'{holding_label(item)} · {label}')
        return
    section = st.expander(format_message('Transactions ({count})', count=count),
                          key=key+'transactions', on_change='rerun')
    if section.open:
        with section:
            for item in preview.comparisons:
                if len(preview.comparisons) > 1:
                    st.text(holding_label(item))
                _holding_activity(item, grouped[item['position_id']])
