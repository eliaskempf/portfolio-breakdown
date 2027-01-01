"""Option execution and account cash summary, shared by entry and management."""

from datetime import date
from html import escape

import streamlit as st

from portfolio_app.interface.shared.language import display_date, tr
from portfolio_app.interface.shared.money import format_money
from portfolio_app.ledger.account_journal import OptionEvent
from portfolio_app.ledger.options import execution_cash


_STYLE = """
<style>
.option-review {container-type:inline-size;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.option-review dl {display:flex;flex-wrap:wrap;gap:12px 24px;margin:0;padding:0;align-items:start}
.option-review dl+dl {margin-top:16px}
.option-review dl>div {min-width:0;max-width:100%}
.option-review .identity>div:first-child {flex:1 1 270px}
.option-review dt {font-size:13px;font-weight:400;opacity:.76;line-height:1.4}
.option-review dd {margin:3px 0 0;font-size:15px;line-height:1.4;font-weight:550}
.option-review .identity>div:first-child dd {font-size:19px;font-weight:600}
.option-review .cash {background:var(--secondary-background-color, color-mix(in srgb,currentColor 5%,transparent));
  padding:14px 18px;border-radius:8px;gap:14px}
.option-review .cash>div {flex:1 1 150px}
.option-review .cash dd {font-size:20px;font-weight:600}
.option-review .net dd {color:var(--primary-color,#526bc6)}
@container (max-width:550px) {
  .option-review .identity>div:first-child,.option-review .cash .net {flex-basis:100%}
  .option-review .cash {padding:12px}
  .option-review .cash>div {flex-basis:115px}
  .option-review .cash dd {font-size:17px}
}
</style>
"""


def _field(label, value, *, primary=False):
    style = ' class="net"' if primary else ''
    return f'<div{style}><dt>{escape(label)}</dt><dd>{escape(value)}</dd></div>'


def _date(stamp):
    return display_date(date.fromisoformat(stamp))


def review_summary(strategy, account, previous, prior, state, events, contracts):
    currency = strategy.currency
    key = strategy.account_id, currency
    identity = [_field(tr('Review transaction'), strategy.name), _field(tr('Cash account'), account.name if account else tr('Not tracked'))]
    balances, details = [], []
    for event in events:
        if isinstance(event, OptionEvent):
            identity.append(_field(tr('Trade date'), _date(event.date)))
            if event.reference:
                details.append(_field(tr('Broker trade ID'), event.reference))
            if event.value_date:
                details.append(_field(tr('Deferred cash date'), _date(event.value_date)))
            cash = execution_cash(event, contracts)
            balances.append(_field(tr('Net cash'), format_money(cash, currency, signed=True), primary=True))
        elif event.kind == 'receive':
            amount = prior.pending[event.reference].amount
            balances.append(_field(tr('Post cash'), format_money(amount, currency, signed=True), primary=True))
            identity.append(_field(tr('Date'), _date(event.date)))
        elif event.kind == 'cash_open':
            label = f'{tr("Actual opening cash")} · {_date(event.date)}'
            details.append(_field(label, format_money(event.amount, currency)))
    identity.append(_field(tr('Currency'), currency))
    if strategy.account_id:
        balances.append(_field(tr('Posted cash before'), format_money(prior.cash.get(key, 0), currency)))
        balances.append(_field(tr('Posted cash after'), format_money(state.cash.get(key, 0), currency)))
        pending = [p.amount for p in state.pending.values() if (p.account_id, p.currency) == key]
        if pending:
            balances.append(_field(tr('Pending cash'), format_money(sum(pending), currency, signed=True)))
    if strategy.funding:
        for change in strategy.funding:
            if not previous or change not in previous.funding:
                label = f'{tr("Capital allocation")} · {_date(change.date)}'
                details.append(_field(label, format_money(change.amount, currency, signed=True)))
        if len(strategy.funding) > 1 or previous:
            total = sum(change.amount for change in strategy.funding)
            details.append(_field(tr('Allocated capital'), format_money(total, currency)))
    parts = [('identity', identity), ('cash', balances), ('details', details)]
    content = ''.join(f'<dl class="{name}">{"".join(fields)}</dl>' for name, fields in parts if fields)
    st.html(f'{_STYLE}<section class="option-review">{content}</section>')
