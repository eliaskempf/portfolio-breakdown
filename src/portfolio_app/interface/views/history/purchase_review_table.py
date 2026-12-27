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
.scroll{max-width:70rem;container-type:inline-size}
th{position:static}
tbody th{background:transparent;text-align:left;font-weight:500}
thead th,tbody th,td{padding:9px 14px}
thead .group{text-align:center}
.group,.batch .before{border-left:1px solid color-mix(in srgb,currentColor 16%,transparent)}
.batch thead .number{font-weight:500;font-size:.88em}
.batch tbody :is(th,td){vertical-align:top}
tbody tr:last-child th{border-bottom:0}
.single tr>th:first-child{white-space:normal;overflow-wrap:anywhere}
.change{font-weight:650}
td.change[data-empty]{opacity:.5;font-weight:400}
span.change{display:block;font-size:.9em;margin-top:3px}
@container(max-width:580px){
  .single :is(th,td){padding:8px 6px}
  .single{font-size:13px}
}
@container(max-width:360px){
  .single :is(th,td){padding:7px 3px}
  .single{font-size:12px}
}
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


def _format_quantity(value):
    text = compact_decimal(value)
    return format_message('{value:,f}', value=Decimal(text)) if 'E' not in text else text


def _quantities(old, new, known):
    before, after = (format(v, '.8g') for v in (old, new))
    if old != new and Decimal(before) == Decimal(after):
        before, after = old, new
    delta = new - old
    tolerance = min(Decimal('1e-9'), abs(old)*Decimal('1e-9'))
    change = ''
    if known and abs(delta) > tolerance:
        change = ('+' if delta > 0 else '') + _format_quantity(delta)
    return _format_quantity(before), _format_quantity(after), change


def _cost_change(before, after, currency):
    if before is None or after is None:
        return ''
    # Compare the cents users see, including for averages rounded for display.
    delta = Decimal(f'{after:.2f}') - Decimal(f'{before:.2f}')
    return format_money(delta, currency, signed=True) if delta else ''


def _comparison_values(item, known, purchase_costs):
    """Yield the displayed before, after and signed difference for each metric."""
    units = [Decimal(item[side+'_quantity']) for side in ('before', 'after')]
    yield _quantities(*units, known)
    currency = item['currency']
    if purchase_costs:
        purchases = [item['before_purchases'], item['after_purchases']]
        complete = known and not any(summary.partial for summary in purchases)
        for field in ('paid', 'average'):
            pair = [getattr(summary, field) for summary in purchases]
            before, after = (_money(summary, value, currency) for summary, value in zip(purchases, pair))
            yield before, after, _cost_change(*pair, currency) if complete else ''
    else:
        costs = [item[side+'_cost'] for side in ('before', 'after')]
        averages = [Decimal(str(cost))/qty if cost is not None and qty else None
                    for cost, qty in zip(costs, units)]
        for pair in (costs, averages):
            before, after = (format_money(value, currency) if value is not None else tr('Unknown')
                             for value in pair)
            yield before, after, _cost_change(*pair, currency) if known else ''


def holding_balances(comparisons, known_positions, key, *, purchase_costs, label=None):
    """Render the review and indicate when a single holding has no numeric differences."""
    from portfolio_app.ingestion.transaction_csv import digest
    metrics = [
        (tr('Quantity'), tr('All units held, including rewards.')),
        (tr('Total cost'), tr('Cost of purchased units still held, including units bought with another asset.')),
        (tr('Avg. buy-in'), tr('Total cost divided by the purchased units still held.')),
    ]
    if not purchase_costs:
        metrics[1:] = [(tr('Remaining cost basis'), tr('Acquisition cost of all remaining units.')),
                       (tr('Average cost per unit'), tr('Remaining cost basis divided by all units held.'))]
    single = len(comparisons) == 1 and not purchase_costs
    if single:
        name = holding_label(comparisons[0])
        headings = ''.join(f'<th class="number" scope="col">{escape(title)}</th>'
                           for title in (tr('Before'), tr('After'), tr('Change')))
        header = f'<tr><th scope="col">{escape(name)}</th>{headings}</tr>'
    else:
        headings = ''.join(f'<th class="group" scope="colgroup" colspan="2" title="{escape(tip)}">{escape(title)}</th>'
                           for title, tip in metrics)
        subheads = (f'<th class="number before" scope="col">{escape(tr("Before"))}</th>'
                    f'<th class="number" scope="col">{escape(tr("After"))}</th>') * len(metrics)
        header = (f'<tr><th scope="col" rowspan="2">{escape(tr("Holding"))}</th>{headings}</tr>'
                  f'<tr>{subheads}</tr>')
    unchanged = False
    rows = []
    estimate_notes = []
    for item in comparisons:
        known = item['position_id'] in known_positions
        name = holding_label(item)
        if purchase_costs:
            purchases = [item['before_purchases'], item['after_purchases']]
            estimated = [summary for summary, shown in zip(purchases, (known, True)) if shown and summary.estimated]
            if estimated:
                dates = sorted({day for summary in estimated for day in summary.estimate_dates})
                period = ' – '.join(dates) if len(dates) <= 2 else f'{dates[0]} – {dates[-1]}'
                note = format_message('{name} · Purchase cost includes an estimated price.', name=name)
                estimate_notes.append(' · '.join(filter(None, (note, period))))
        cells = []
        values = _comparison_values(item, known, purchase_costs)
        unchanged = single and known
        for index, ((title, tip), (before, after, change)) in enumerate(zip(metrics, values, strict=True)):
            if change:
                unchanged = False
            old = escape(before) if known else '—'
            new = escape(after)
            old_title = escape(item['before_quantity']) if known and index == 0 else ''
            new_title = escape(item['after_quantity']) if index == 0 else ''
            difference = escape(change)
            if not single and difference:
                new += f'<span class="change" title="{escape(tr("Change"))}">{difference}</span>'
            pair = (f'<td class="number before" title="{old_title}">{old}</td>'
                    f'<td class="number after" title="{new_title}">{new}</td>')
            if single:
                empty = '' if difference else ' data-empty="true"'
                rows.append(f'<tr><th scope="row" title="{escape(tip)}">{escape(title)}</th>'
                            f'{pair}<td class="number change"{empty}>{difference or "—"}</td></tr>')
            else:
                cells.append(pair)
        if not single:
            rows.append(f'<tr><th scope="row">{escape(name)}</th>{"".join(cells)}</tr>')
    layout = 'single' if single else 'batch'
    table = (f'<div><table class="{layout}" aria-label="{escape(label or tr("Before import → After import"))}">'
             f'<thead>{header}</thead><tbody>{"".join(rows)}</tbody></table></div>')
    component = st.components.v2.component('purchase_review_table', html='<div class="scroll"></div>', css=CSS, js=JS)
    component(key=key, data={'table': table, 'revision': digest(table)})
    for note in estimate_notes:
        st.caption(note)
    return unchanged
