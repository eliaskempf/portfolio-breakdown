"""Read-only holding changes for transaction import and history review."""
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
td[data-quantity-change]{background:color-mix(in srgb,var(--st-primary-color) 12%,transparent)}
td.after[data-quantity-change]{font-weight:700;position:relative}
td.after[data-quantity-change]::before{content:"→";position:absolute;left:0;transform:translateX(-50%)}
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


def quantity_changed(item):
    old, new = Decimal(item['before_quantity']), Decimal(item['after_quantity'])
    tolerance = min(Decimal('1e-9'), abs(old)*Decimal('1e-9'))
    return abs(old-new) > tolerance


def _quantities(item):
    amounts = [Decimal(item[key]) for key in ('before_quantity', 'after_quantity')]
    rounded = [compact_decimal(format(v, '.8g')) for v in amounts]
    if amounts[0] != amounts[1] and rounded[0] == rounded[1]:
        rounded = [compact_decimal(v) for v in amounts]
    return [format_message('{value:,f}', value=Decimal(v)) if 'E' not in v else v for v in rounded]


def holding_balances(comparisons, known_positions, key, *, purchase_costs, label=None):
    from portfolio_app.ingestion.transaction_csv import digest
    metrics = [
        (tr('Quantity'), tr('All units held, including rewards.')),
        (tr('Total cost'), tr('Cost of purchased units still held, including units bought with another asset.')),
        (tr('Avg. buy-in'), tr('Total cost divided by the purchased units still held.')),
    ]
    if not purchase_costs:
        metrics[1:] = [(tr('Remaining cost basis'), tr('Acquisition cost of all remaining units.')),
                       (tr('Average cost per unit'), tr('Remaining cost basis divided by all units held.'))]
    headings = ''.join(f'<th class="group" scope="colgroup" colspan="2" title="{escape(tip)}">{escape(label)}</th>'
                       for label, tip in metrics)
    subheads = (f'<th class="number before" scope="col">{escape(tr("Before"))}</th>'
                f'<th class="number" scope="col">{escape(tr("After"))}</th>') * len(metrics)
    rows = []
    estimate_notes = []
    for item in comparisons:
        known = item['position_id'] in known_positions
        name = holding_label(item)
        changed = known and quantity_changed(item)
        columns = [_quantities(item)]
        currency = item['currency']
        if purchase_costs:
            purchases = [item['before_purchases'], item['after_purchases']]
            for field in ('paid', 'average'):
                columns.append([_money(summary, getattr(summary, field), currency) for summary in purchases])
            estimated = [summary for summary, shown in zip(purchases, (known, True)) if shown and summary.estimated]
            if estimated:
                dates = sorted({day for summary in estimated for day in summary.estimate_dates})
                period = ' – '.join(dates) if len(dates) <= 2 else f'{dates[0]} – {dates[-1]}'
                note = format_message('{name} · Purchase cost includes an estimated price.', name=name)
                estimate_notes.append(' · '.join(filter(None, (note, period))))
        else:
            costs = [item[side+'_cost'] for side in ('before', 'after')]
            units = [Decimal(item[side+'_quantity']) for side in ('before', 'after')]
            averages = [Decimal(str(cost))/qty if cost is not None and qty else None
                        for cost, qty in zip(costs, units)]
            for pair in (costs, averages):
                columns.append([format_money(value, currency) if value is not None else tr('Unknown')
                                for value in pair])
        cells = []
        for index, (before, after) in enumerate(columns):
            for side, value in [('before', before), ('after', after)]:
                exact = item[side+'_quantity'] if index == 0 else ''
                shown = known if side == 'before' else value != '—'
                content = escape(value) if shown else '—'
                marker = ''
                if index == 0 and changed:
                    marker = ' data-quantity-change="true"'
                    if side == 'after':
                        marker += f' aria-label="{content} · {escape(tr("Units differ"))}"'
                cells.append(f'<td class="number {side}"{marker} title="{escape(exact) if shown else ""}">{content}</td>')
        rows.append(f'<tr><th scope="row">{escape(name)}</th>{"".join(cells)}</tr>')
    table = (f'<div><table aria-label="{escape(label or tr("Before import → After import"))}"><thead>'
             f'<tr><th scope="col" rowspan="2">{escape(tr("Holding"))}</th>{headings}</tr>'
             f'<tr>{subheads}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>')
    component = st.components.v2.component('purchase_review_table', html='<div class="scroll"></div>', css=CSS, js=JS)
    component(key=key, data={'table': table, 'revision': digest(table)})
    for note in estimate_notes:
        st.caption(note)
