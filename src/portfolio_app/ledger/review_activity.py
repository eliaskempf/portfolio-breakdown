"""Purchase cash paid by the transactions changed in a review."""
from dataclasses import dataclass
from decimal import Decimal

from portfolio_app.performance.cost_basis import component, resolve_cost


@dataclass(frozen=True)
class ReviewAmount:
    amount: Decimal | None = Decimal(0)
    estimated: bool = False


def purchase_cash_changes(before, after, positions, target, historical):
    def purchases(state):
        return {posting.event_id for posting in state.cash
                if posting.kind == 'buy' and posting.position_id in positions}

    old, new = purchases(before), purchases(after)
    totals = {position: ReviewAmount() for position in positions}
    for state, changed, sign in ((before, old - new, -1), (after, new - old, 1)):
        if not changed:
            continue
        for posting in state.cash:
            if posting.event_id not in changed:
                continue
            paid = -posting.amount if posting.amount is not None else None
            value = resolve_cost([component(0, paid, posting.currency, posting.date)], target, historical)
            previous = totals[posting.position_id]
            amount = None
            if previous.amount is not None and value.exact_amount is not None:
                amount = previous.amount + sign * value.exact_amount
            totals[posting.position_id] = ReviewAmount(amount, previous.estimated or posting.estimated or value.estimated)
    return totals
