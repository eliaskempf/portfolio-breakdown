"""Purchase cost attributable to the units still held in a reviewed position."""
from dataclasses import dataclass
from decimal import Decimal

from portfolio_app.ledger.security_history import TradeLot, _exact_sum
from portfolio_app.performance.cost_basis import resolve_cost


@dataclass(frozen=True)
class RemainingPurchases:
    units: Decimal
    paid: Decimal | None
    estimated: bool = False
    partial: bool = False
    estimate_dates: tuple[str, ...] = ()

    @property
    def average(self):
        return self.paid / self.units if self.paid is not None and self.units else None


def remaining_purchases(state, row, quantity, target, historical):
    estimate_dates = ()
    if state is None:
        # A summary buy-in can include noncash receipts. Only verified purchase
        # records establish the purchased portion of an unmanaged snapshot.
        from portfolio_app.performance.cost_basis import snapshot_purchase_parts
        parts = snapshot_purchase_parts(row) if quantity else ()
        units = _exact_sum(Decimal(p['shares']) for p in parts)
        partial = units != quantity
        estimated = False
    else:
        purchases = [lot for lot in state.lots if isinstance(lot, TradeLot) and lot.purchased]
        units = _exact_sum(lot.quantity for lot in purchases)
        parts = [part for lot in purchases for part in lot.costs]
        partial = any(not isinstance(lot, TradeLot) for lot in state.lots)
        estimated = any(lot.estimated for lot in purchases)
        if estimated:
            estimate_dates = tuple(sorted({lot.date for lot in purchases if lot.estimated and lot.date}))
    cost = resolve_cost(parts, target, historical)
    return RemainingPurchases(units, None if partial and not units else cost.exact_amount,
                              estimated or cost.estimated, partial, estimate_dates)
