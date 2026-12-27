"""Purchase cost and share movements for the proposed history in a review."""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from portfolio_app.ledger.security_history import SecurityEvent, TradeLot, _exact_sum, affected_positions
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


def remaining_purchases(state, row, quantity, target, historical, *, holding_cost=...):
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
        partial = any(not isinstance(lot, TradeLot) for lot in state.lots)
        estimated = any(lot.estimated for lot in purchases)
        if estimated:
            estimate_dates = tuple(sorted({lot.date for lot in purchases if lot.estimated and lot.date}))
        # Pure purchase histories already had every cost converted in reconciliation.
        if len(purchases) == len(state.lots) and holding_cost is not ...:
            from portfolio_app.performance.cost_basis import uses_latest_fx_estimate
            estimated |= any(uses_latest_fx_estimate(p, target) or p.get('quality') == 'estimated'
                             for lot in purchases for p in lot.costs)
            return RemainingPurchases(units, holding_cost, estimated, partial, estimate_dates)
        parts = [part for lot in purchases for part in lot.costs]
    cost = resolve_cost(parts, target, historical)
    return RemainingPurchases(units, None if partial and not units else cost.exact_amount,
                              estimated or cost.estimated, partial, estimate_dates)


@dataclass
class HoldingActivity:
    entries: list[tuple[str, SecurityEvent, date | None]] = field(default_factory=list)
    opening: SecurityEvent | None = None
    undated: bool = False

    @property
    def complete(self):
        return self.opening is not None and not self.undated


def reviewed_activity(books, positions):
    """Group selected evidence by affected holding. Count a multi-leg trade once."""
    grouped = {position: HoldingActivity() for position in positions}
    count = 0
    for book in books:
        # Check the breakdown even when collapsed. Defer sorting and formatting
        # until expansion and never infer an opening from another holding's leg.
        selected = set(book.active_ids)
        if not selected:
            continue
        for event in book.records:
            if event.id not in selected or event.kind == 'void':
                continue
            affected = affected_positions(book, event).intersection(grouped)
            if not affected:
                continue
            try:
                stamp = date.fromisoformat(event.date)
            except (TypeError, ValueError):
                stamp = None
            boundary = event.kind in ('opening', 'checkpoint')
            if not boundary:
                count += 1
            for position in affected:
                activity = grouped[position]
                activity.entries.append((book.position_id, event, stamp))
                if stamp is None:
                    activity.undated = True
                elif boundary and book.position_id == position:
                    previous = activity.opening
                    if previous is None or (event.date, event.sequence) >= (previous.date, previous.sequence):
                        activity.opening = event
    return count, grouped


def balance_change(opening: SecurityEvent, result: Decimal) -> Decimal:
    """Use replay's final quantity so splits and linked legs are accounted for once."""
    return _exact_sum((result, opening.quantity.copy_negate()))


def unit_change(owner: str, event: SecurityEvent, position: str) -> Decimal | None:
    """Signed units for one leg, including any charges paid from this holding."""
    amounts = [c.quantity.copy_negate() for c in event.asset_charges if c.position_id == position]
    if owner == position:
        if event.kind in ('buy', 'transfer_in', 'inventory_in', 'reward'):
            amounts.append(event.quantity)
        elif event.kind in ('sell', 'transfer', 'transfer_out', 'inventory_out', 'swap', 'asset_fee'):
            amounts.append(event.quantity.copy_negate())
    if event.other_position_id == position and event.kind in ('transfer', 'swap'):
        amounts.append(event.received_quantity if event.kind == 'swap' else event.quantity)
    return _exact_sum(amounts) if amounts else None
