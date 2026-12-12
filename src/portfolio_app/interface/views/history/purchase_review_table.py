"""CSV holding comparisons and selection of holdings to import."""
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
.group,.before,.inclusion{border-left:1px solid color-mix(in srgb,currentColor 16%,transparent)}
thead .number{font-weight:500;font-size:.88em}
.inclusion{text-align:center;width:1%}
.inclusion label{display:inline-grid;place-items:center;min-height:28px;min-width:40px;cursor:pointer}
.inclusion input{appearance:auto;width:17px;height:17px;margin:0;padding:0;accent-color:var(--st-primary-color)}
tbody tr:last-child th{border-bottom:0}
"""
JS = """
export default function({parentElement, data, setStateValue}) {
  const root = parentElement.querySelector('.scroll');
  if (root.dataset.revision === data.revision) return;
  const focused = root.getRootNode().activeElement?.value;
  root.dataset.revision = data.revision;
  root.innerHTML = data.table;
  root.querySelectorAll('input').forEach(input => {
    input.checked = !data.skipped.includes(input.value);
    if (input.value === focused) input.focus({preventScroll:true});
  });
  root.onchange = () => {
    const skipped = Array.from(root.querySelectorAll('input:not(:checked)'), input => input.value);
    setStateValue('skipped', skipped);
  };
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


def purchase_balances(available, preview, known_positions, skipped, key):
    from portfolio_app.ingestion.transaction_csv import digest
    multiple = len(available) > 1
    changes = {item['position_id']: item for item in preview.comparisons} if preview else {}
    metrics = [
        (tr('Quantity'), tr('All units held, including rewards.')),
        (tr('Total cost'), tr('Cost of purchased units still held, including units bought with another asset.')),
        (tr('Avg. buy-in'), tr('Total cost divided by the purchased units still held.')),
    ]
    headings = ''.join(f'<th class="group" scope="colgroup" colspan="2" title="{escape(tip)}">{escape(label)}</th>'
                       for label, tip in metrics)
    subheads = (f'<th class="number before" scope="col">{escape(tr("Before"))}</th>'
                f'<th class="number" scope="col">{escape(tr("After"))}</th>') * len(metrics)
    inclusion = f'<th class="inclusion" scope="col" rowspan="2">{escape(tr("Include"))}</th>' if multiple else ''
    rows = []
    for baseline in available:
        position = baseline['position_id']
        known = position in known_positions
        item = changes.get(position)
        if item is None:
            item = {**baseline, 'after_quantity': baseline['before_quantity'],
                    'after_purchases': baseline['before_purchases']}

        previous, following = item['before_purchases'], item['after_purchases']
        currency = item['currency']
        columns = [_quantities(item),
                   [_money(previous, previous.paid, currency), _money(following, following.paid, currency)],
                   [_money(previous, previous.average, currency), _money(following, following.average, currency)]]
        if item['position_id'] not in changes and (not known or preview is None):
            columns = [(before, '—') for before, _ in columns]
        cells = []
        for index, (before, after) in enumerate(columns):
            exact_before = item['before_quantity'] if index == 0 and known else ''
            exact_after = item['after_quantity'] if index == 0 else ''
            cells.append(f'<td class="number before" title="{escape(exact_before)}">{escape(before) if known else "—"}</td>'
                         f'<td class="number" title="{escape(exact_after)}">{escape(after)}</td>')
        name = holding_label(item)
        note = ''
        before_estimated = known and previous.estimated
        if before_estimated or following.estimated:
            if before_estimated and following.estimated:
                detail = tr('Both cost comparisons include an estimated purchase value.')
            elif before_estimated:
                detail = tr('The cost figures before import include an estimated purchase value.')
            else:
                detail = tr('The cost figures after import include an estimated purchase value.')
            dates = set(previous.estimate_dates if known else ()) | set(following.estimate_dates)
            if len(dates) == 1:
                detail += ' ' + format_message('Estimated transaction value on {date}.', date=next(iter(dates)))
            note = f'<span class="secondary" title="{escape(detail)}">{escape(tr("Estimated cost"))}</span>'
        if multiple:
            label = format_message('Include {name}', name=name)
            cells.append(f'<td class="inclusion"><label><input type="checkbox" aria-label="{escape(label)}" '
                         f'value="{escape(item["position_id"])}" /></label></td>')
        rows.append(f'<tr><th scope="row">{escape(name)}{note}</th>{"".join(cells)}</tr>')
    table = (f'<table aria-label="{escape(tr("Before import → After import"))}"><thead>'
             f'<tr><th scope="col" rowspan="2">{escape(tr("Holding"))}</th>{headings}{inclusion}</tr>'
             f'<tr>{subheads}</tr></thead><tbody>{"".join(rows)}</tbody></table>')
    component = st.components.v2.component('purchase_review_table', html='<div class="scroll"></div>', css=CSS, js=JS)
    component(key=key, data={'table': table, 'revision': digest([table, sorted(skipped)]), 'skipped': sorted(skipped)},
              default={'skipped': []}, on_skipped_change=lambda: None)
