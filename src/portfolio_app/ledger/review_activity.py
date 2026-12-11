"""Changes in purchase cash, reward income and basis consumed by asset fees."""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from portfolio_app.performance.cost_basis import component, resolve_cost


@dataclass(frozen=True)
class ReviewAmount:
    amount: Decimal | None = Decimal(0)
    estimated: bool = False


def review_activity(journal, proposed, before, after, positions, target, historical):
    """Compare active transactions, including replacements and cross-position fee legs."""
    changes = defaultdict(dict)

    def add(position, key, sign, parts, *, estimated=False):
        previous = changes[position].get(key, ReviewAmount())
        cost = resolve_cost(parts, target, historical)
        amount = None
        if previous.amount is not None and cost.exact_amount is not None:
            amount = previous.amount + sign * cost.exact_amount
        changes[position][key] = ReviewAmount(amount, previous.estimated or estimated or cost.estimated)

    def events(books):
        result = {}
        for book in books:
            if book.position_id in positions:
                active = set(book.active_ids)
                result.update((event.id, (book.position_id, event)) for event in book.records
                              if event.kind in ('buy', 'reward') and event.id in active)
        return result

    def fee_lots(state):
        lots = defaultdict(list)
        for disposal in state.disposals:
            if disposal.kind == 'asset_fee' and disposal.position_id in positions:
                lots[disposal.position_id, disposal.event_id].extend(disposal.lots)
        return lots

    old_events = events(journal.securities)
    new_events = events(proposed.securities)
    old_fees, new_fees = fee_lots(before), fee_lots(after)
    for sign, state, selected, other, fees, other_fees in (
        (-1, before, old_events, new_events, old_fees, new_fees),
        (1, after, new_events, old_events, new_fees, old_fees),
    ):
        buys = set()
        for identity, (position, event) in selected.items():
            if identity in other:
                continue
            if event.kind == 'buy':
                buys.add(identity)
            else:
                value = component(event.quantity, event.valuation_amount, event.valuation_currency, event.date)
                add(position, 'rewards', sign, [value], estimated=event.estimated or event.valuation_quality == 'estimated')
        for cash in state.cash:
            if cash.event_id in buys:
                paid = -cash.amount if cash.amount is not None else None
                add(cash.position_id, 'purchases', sign, [component(0, paid, cash.currency, cash.date)],
                    estimated=cash.estimated)
        for key, lots in fees.items():
            if lots != other_fees.get(key):
                parts = [part for lot in lots for part in (lot.costs or (component(lot.quantity, None, ''),))]
                add(key[0], 'fee_basis', -sign, parts)
    return changes
