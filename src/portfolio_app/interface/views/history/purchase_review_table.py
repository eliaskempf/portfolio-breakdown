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
.scroll{container-type:inline-size}
th{position:static;overflow-wrap:anywhere}
th,td{padding:8px 12px;white-space:normal}
th[scope="row"]{background:transparent;max-width:16rem}
tbody tr:last-child th{border-bottom:0}
.number{border-left:1px solid color-mix(in srgb,currentColor 14%,transparent)}
.number span{white-space:nowrap}
.before{opacity:.8}
.change{font-size:.92em;font-weight:600}
@container(max-width:800px){
  th,td{padding:8px 6px}
  table{font-size:13px}
}
@container(max-width:420px){
  th,td{padding:7px 3px}
  table{font-size:12px}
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


def _money(value, currency, units, partial):
    if value is None:
        return '—' if not units and not partial else tr('Unknown')
    text = format_money(value, currency)
    if 0 < value < Decimal('0.005'):
        text = '<' + format_money(Decimal('0.01'), currency)
    return format_message('{value} (partial)', value=text) if partial else text


def format_quantity(value):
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
        change = ('+' if delta > 0 else '') + format_quantity(delta)
    return format_quantity(before), format_quantity(after), change


def _cost_change(before, after, currency):
    if before is None or after is None:
        return ''
    # Compare the cents users see, including for averages rounded for display.
    delta = Decimal(f'{after:.2f}') - Decimal(f'{before:.2f}')
    return format_money(delta, currency, signed=True) if delta else ''


def _comparison_values(item, known, *, purchases=False):
    """Compare quantities and costs using the same set of units for each metric."""
    sides = ('before', 'after')
    if purchases:
        summaries = [item[side+'_purchases'] for side in sides]
        units = [summary.units for summary in summaries]
        costs = [summary.paid for summary in summaries]
        partial = [summary.partial for summary in summaries]
    else:
        units = [Decimal(item[side+'_quantity']) for side in sides]
        costs = [Decimal(value) if value is not None else None
                 for value in (item['before_cost'], item['after_cost'])]
        partial = [False, False]
    complete = known and not any(partial)
    before, after, change = _quantities(*units, complete)
    if any(partial):
        before, after = (text if not incomplete else
                         format_message('{value} (partial)', value=text) if qty else tr('Unknown')
                         for text, qty, incomplete in zip((before, after), units, partial))
    yield before, after, change
    currency = item['currency']
    averages = [cost/qty if cost is not None and qty else None for cost, qty in zip(costs, units)]
    for pair in (costs, averages):
        before, after = (_money(value, currency, qty, incomplete)
                         for value, qty, incomplete in zip(pair, units, partial))
        yield before, after, _cost_change(*pair, currency) if complete else ''


def _comparison_cell(before, after, change, *, old_title='', new_title=''):
    content = f'<span class="after" title="{escape(new_title)}">{escape(after)}</span>'
    if before != after:
        content = f'<span class="before" title="{escape(old_title)}">{escape(before)}</span> → ' + content
    if change:
        content += f' <span class="change">({escape(change)})</span>'
    return f'<td class="number">{content}</td>'


def _table(rows, metrics, key, label):
    from portfolio_app.ingestion.transaction_csv import digest
    headings = ''.join(f'<th class="number" scope="col" title="{escape(tip)}">{escape(title)}</th>'
                       for title, tip in metrics)
    table = (f'<div><table aria-label="{escape(label)}"><thead>'
             f'<tr><th scope="col">{escape(tr("Holding"))}</th>{headings}</tr></thead>'
             f'<tbody>{"".join(rows)}</tbody></table></div>')
    component = st.components.v2.component('purchase_review_table', html='<div class="scroll"></div>', css=CSS, js=JS)
    component(key=key, data={'table': table, 'revision': digest(table)})


def _estimate_note(item, name, known):
    purchases = [item.get(side+'_purchases') for side in (('before', 'after') if known else ('after',))]
    estimated = [summary for summary in purchases if summary and summary.estimated]
    if item.get('estimated'):
        note = format_message('{name} · Cost basis includes an estimate.', name=name)
    elif estimated:
        note = format_message('{name} · Purchase cost includes an estimated price.', name=name)
    else:
        return ''
    dates = set(item.get('estimate_dates', ()))
    for summary in estimated:
        dates.update(summary.estimate_dates)
    period = ' – '.join(sorted({min(dates), max(dates)})) if dates else ''
    return ' · '.join(filter(None, (note, period)))


def holding_balances(comparisons, known_positions, key, *, label=None) -> tuple[bool, str]:
    """Render the table and return single-holding match status and any quantity warning."""
    metrics = [
        (tr('Quantity'), tr('All units held, including rewards.')),
        (tr('Remaining cost basis'), tr('Acquisition cost of all remaining units.')),
        (tr('Average cost per unit'), tr('Remaining cost basis divided by all units held.')),
    ]
    single = len(comparisons) == 1
    rows = []
    unchanged = False
    mismatches = 0
    quantity_warning = ''
    estimate_notes = []
    for item in comparisons:
        known = item['position_id'] in known_positions
        name = holding_label(item)
        if note := _estimate_note(item, name, known):
            estimate_notes.append(note)
        cells = []
        unchanged = single and known
        for index, (before, after, change) in enumerate(_comparison_values(item, known)):
            if change:
                unchanged = False
            if index == 0 and change:
                mismatches += 1
                if single:
                    quantity_warning = format_message('Quantity mismatch · {before} → {after}',
                                                      before=before, after=after)
            cells.append(_comparison_cell(before if known else '—', after, change,
                                          old_title=item['before_quantity'] if known and index == 0 else '',
                                          new_title=item['after_quantity'] if index == 0 else ''))
        rows.append(f'<tr><th scope="row">{escape(name)}</th>{"".join(cells)}</tr>')
    if mismatches and not single:
        quantity_warning = format_message('Quantity mismatch · {count} of {total} holdings',
                                          count=mismatches, total=len(comparisons))
    _table(rows, metrics, key, label or tr('Before import → After import'))
    for note in estimate_notes:
        st.caption(note)
    return unchanged, quantity_warning


def _distinct_purchases(item):
    if 'after_purchases' not in item:
        return False
    before, after = item['before_purchases'], item['after_purchases']
    return (before.units or after.units) and (
        before.partial or after.partial or before.units != Decimal(item['before_quantity'])
        or after.units != Decimal(item['after_quantity']))


def purchase_details(comparisons, known_positions, key):
    """Keep the purchase breakdown separate from whole-holding match decisions."""
    different = [item for item in comparisons if _distinct_purchases(item)]
    if not different:
        return
    title = tr('Purchased units only')
    section = st.expander(title, key=key+'purchases', on_change='rerun')
    if section.open:
        with section:
            metrics = [
                (tr('Quantity'), title),
                (tr('Total cost'), tr('Cost of purchased units still held, including units bought with another asset.')),
                (tr('Avg. buy-in'), tr('Total cost divided by the purchased units still held.')),
            ]
            rows = []
            for item in different:
                known = item['position_id'] in known_positions
                cells = ''.join(_comparison_cell(before if known else '—', after, change)
                                for before, after, change in _comparison_values(item, known, purchases=True))
                rows.append(f'<tr><th scope="row">{escape(holding_label(item))}</th>{cells}</tr>')
            _table(rows, metrics, key+'purchase_balances', title)
