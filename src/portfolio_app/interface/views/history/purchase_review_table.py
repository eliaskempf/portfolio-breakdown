"""Read-only projected holding balances for CSV import."""
from decimal import Decimal
from html import escape

import streamlit as st

from portfolio_app.ingestion.transaction_matching import holding_label
from portfolio_app.interface.shared.language import format_message, tr
from portfolio_app.interface.shared.list_ui import CSS as LIST_CSS
from portfolio_app.interface.shared.money import format_money
from portfolio_app.portfolio.position_entry import compact_decimal


CSS = LIST_CSS + """
.scroll{max-width:70rem}
th{position:static}
tbody th{background:transparent;text-align:left}
thead th,tbody th,td{padding:8px 14px}
thead .group{text-align:center}
.group,.before{border-left:1px solid color-mix(in srgb,currentColor 16%,transparent)}
thead .number{font-weight:500;font-size:.88em}
tbody tr:last-child th{border-bottom:0}
"""
JS = """
export default function({parentElement, data}) {
  const root = parentElement.querySelector('.scroll');
  if (root.dataset.revision === data.revision) return;
  root.dataset.revision = data.revision;
  root.innerHTML = data.table;

}
"""


def _money(summary, value, currency):
    if value is None:
        return '—' if not summary.units and not summary.partial else tr('Unknown')
    text = format_money(value, currency)
    if 0 < value < Decimal('0.005'):
        text = '<' + format_money(Decimal('0.01'), currency)
    return format_message('{value} (partial)', value=text) if summary.partial else text


def _quantities(item):
    amounts = [Decimal(item[key]) for key in ('before_quantity', 'after_quantity')]
    rounded = [compact_decimal(format(v, '.8g')) for v in amounts]
    if amounts[0] != amounts[1] and rounded[0] == rounded[1]:
        return [compact_decimal(v) for v in amounts]
    return rounded


def purchase_balances(comparisons, known_positions, key):
    from portfolio_app.ingestion.transaction_csv import digest
    metrics = [
        (tr('Quantity'), tr('All units held, including rewards.')),
        (tr('Total cost'), tr('Cost of purchased units still held, including units bought with another asset.')),
        (tr('Avg. buy-in'), tr('Total cost divided by the purchased units still held.')),
    ]
    headings = ''.join(f'<th class="group" scope="colgroup" colspan="2" title="{escape(tip)}">{escape(label)}</th>'
                       for label, tip in metrics)
    subheads = (f'<th class="number before" scope="col">{escape(tr("Before"))}</th>'
                f'<th class="number" scope="col">{escape(tr("After"))}</th>') * len(metrics)
    rows = []
    estimate_notes = []
    for item in comparisons:
        known = item['position_id'] in known_positions
        previous, following = item['before_purchases'], item['after_purchases']
        currency = item['currency']
        columns = [_quantities(item),
                   [_money(previous, previous.paid, currency), _money(following, following.paid, currency)],
                   [_money(previous, previous.average, currency), _money(following, following.average, currency)]]
        cells = []
        for index, (before, after) in enumerate(columns):
            for side, value, purchases in [('before', before, previous), ('after', after, following)]:
                exact = item[side+'_quantity'] if index == 0 else ''
                shown = known if side == 'before' else value != '—'
                content = escape(value) if shown else '—'
                if shown and index and purchases.estimated and purchases.paid is not None:
                    content = '≈' + content
                cells.append(f'<td class="number {side}" title="{escape(exact) if shown else ""}">{content}</td>')
        name = holding_label(item)
        estimated = [summary for summary, shown in ((previous, known), (following, True))
                     if shown and summary.estimated]
        if estimated:
            dates = sorted({day for summary in estimated for day in summary.estimate_dates})
            period = ' – '.join(dates) if len(dates) <= 2 else f'{dates[0]} – {dates[-1]}'
            note = format_message('{name} · Purchase cost includes an estimated price.', name=name)
            estimate_notes.append(' · '.join(filter(None, (note, period))))
        rows.append(f'<tr><th scope="row">{escape(name)}</th>{"".join(cells)}</tr>')
    table = (f'<div><table aria-label="{escape(tr("Before import → After import"))}"><thead>'
             f'<tr><th scope="col" rowspan="2">{escape(tr("Holding"))}</th>{headings}</tr>'
             f'<tr>{subheads}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>')
    component = st.components.v2.component('purchase_review_table', html='<div class="scroll"></div>', css=CSS, js=JS)
    component(key=key, data={'table': table, 'revision': digest(table)})
    for note in estimate_notes:
        st.caption(note)
