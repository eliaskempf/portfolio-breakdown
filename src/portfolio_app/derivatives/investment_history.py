"""Read-only futures P&L and settlement presentation from the account journal."""
from collections import defaultdict
from decimal import ROUND_HALF_UP

import pandas as pd

from portfolio_app.ledger.account_journal import effective_events, replay
from portfolio_app.derivatives.derivative_types import ZERO, decimal, money
from portfolio_app.portfolio.holdings import DataError


def roll_fees(total, closing=None):
    """Split the posted total once. The closing leg takes an odd cent."""
    total = decimal(total)
    closing = (total / 2).quantize(money(0), rounding=ROUND_HALF_UP) if closing is None else decimal(closing)
    if total < 0 or not 0 <= closing <= total or money(total) != total or money(closing) != closing:
        raise DataError('Use nonnegative amounts in cents. Closing fees cannot exceed total roll fees.')
    return money(closing), money(total - closing)


def contract_fees(journal, state):
    """Attribute old single-charge rolls in reports only. Preserve broker and corrected charges."""
    fees = {pid: b.fees for pid, b in state.positions.items()}
    for event, destination, amount in roll_fee_transfers(journal, effective_events(journal)):
        fees[event.position_id] -= amount
        fees[destination] += amount
    return fees


def roll_fee_transfers(journal, events):
    """Recognize only the previous editor's exact, uncorrected three-event roll."""
    positions = {p.id: p for p in journal.positions}
    contracts = {c.id: c for c in journal.contracts}
    groups = defaultdict(list)
    for event in events:
        if event.group_id:
            groups[event.group_id].append(event)
    for events in groups.values():
        if len(events) != 3 or any(e.replaces for e in events):
            continue
        close, opening, charge = sorted(events, key=lambda e: e.sequence)
        if ((close.kind, opening.kind, charge.kind) != ('trade', 'trade', 'fee')
                or charge.note != 'Roll transaction fees'
                or close.note != 'Roll: close current maturity' or opening.note != 'Roll: open new maturity'
                or close.position_id != charge.position_id or close.position_id == opening.position_id
                or close.quantity != -opening.quantity or not close.date == opening.date == charge.date
                or money(charge.amount) != charge.amount):
            continue
        old, new = positions[close.position_id], positions[opening.position_id]
        first, second = contracts[old.contract_id], contracts[new.contract_id]
        if (old.account_id != new.account_id or old.investment_id != new.investment_id
                or first.product != second.product or first.exchange != second.exchange
                or first.expiry >= second.expiry or not first.currency == second.currency == charge.currency):
            continue
        _, moved = roll_fees(charge.amount)
        yield charge, opening.position_id, moved


def pnl_breakdown(journal, members, valued):
    """Gross realized/unrealized trading P&L at current reporting FX.

    Realized belongs to FIFO-closed quantities; unrealized measures remaining
    lots from entry, including their daily settlements. Settlement basis is
    retained separately for cash accounting. Snapshots start at their recorded
    basis, so earlier performance remains unknown.
    """
    state = replay(journal)
    indexed = valued.set_index('position_id')
    rates = valued.attrs.get('account_fx_rates', {})
    realized, unrealized = 0., 0.
    for identity in members:
        balance = state.positions[identity]
        rate = rates.get(balance.contract.currency)
        # The ledger's realized_pnl is settlement/close cash, including pending
        # claims. Remove the settled movement attributable to still-open lots
        # to recover closed-trade performance without replaying FIFO matching.
        open_settled = sum((lot.quantity * balance.contract.multiplier *
                            (lot.basis-lot.entry_price) for lot in balance.lots), ZERO)
        closed_pnl = balance.realized_pnl-open_settled
        realized += (float(closed_pnl) * rate if rate is not None
                     else 0. if not closed_pnl else float('nan'))
        if balance.quantity:
            mark = indexed.loc[identity].get('mark_price') if identity in indexed.index else None
            unrealized += (float(balance.unsettled_pnl(mark)+open_settled) * rate
                           if pd.notna(mark) and rate is not None else float('nan'))
    return realized, unrealized


def settlement_history(journal, members):
    """Effective daily/final settlements across every linked expiry.

    Use the journal's derived postings, including receipts of deferred claims,
    instead of reconstructing gains from prices or today's contract quantity.
    Corrections retain their original claim identity.
    """
    state = replay(journal)
    events = effective_events(journal)
    roots = {}
    for event in journal.events:
        roots[event.id] = roots[event.replaces] if event.replaces else event.id
    receipts = {event.id: roots.get(event.reference, event.reference)
                for event in events if event.kind == 'receive'}
    amounts = defaultdict(lambda: ZERO)
    posted = {}
    for movement in state.cash_movements:
        root = receipts.get(movement.event_id, roots[movement.event_id])
        amounts[root] += movement.amount
        posted[root] = movement.date
    for root, claim in state.pending.items():
        amounts[root] += claim.amount
    quantities, rows = defaultdict(int), []
    for event in events:
        identity = event.position_id
        if identity not in members:
            continue
        if event.kind == 'snapshot':
            quantities[identity] = event.quantity
        elif event.kind == 'trade':
            quantities[identity] += event.quantity
        elif event.kind in ('settlement', 'final_settlement'):
            root = roots[event.id]
            contract = state.positions[identity].contract
            rows.append({'Date': event.date, 'Contract': contract.product,
                'Maturity': contract.expiry,
                'Type': 'Final settlement' if event.kind == 'final_settlement' else 'Daily settlement',
                'Contracts': quantities[identity], 'Settlement price': float(event.price),
                'Settlement P&L': float(amounts[root]), 'Currency': contract.currency,
                'Cash status': 'Pending' if root in state.pending else 'Posted',
                'Value date': event.value_date or event.date,
                'Posted on': posted.get(root, ''), 'Source': event.source, 'Note': event.note})
            if event.kind == 'final_settlement':
                quantities[identity] = 0
    return pd.DataFrame(rows)
