"""One hypothetical settlement of the open contracts sharing an allocation."""
from dataclasses import dataclass
from decimal import Decimal

from portfolio_app.ledger.account_journal import PositionBalance
from portfolio_app.derivatives.derivative_types import ZERO, decimal, money
from portfolio_app.derivatives.futures_investments import attributed_cash
from portfolio_app.derivatives.strategy_cash import strategy_members
from portfolio_app.portfolio.holdings import DataError


@dataclass(frozen=True)
class Shock:
    unit: str
    legs: tuple[tuple[PositionBalance, Decimal, Decimal], ...]
    baseline: Decimal
    projected: Decimal
    gross: Decimal
    minimum_gap: Decimal | None
    target_gap: Decimal | None

    @property
    def change(self):
        return sum((pnl for _, _, pnl in self.legs), ZERO)

    def maintenance(self, book):
        if not book:
            return None
        total = ZERO
        for position, _, _ in self.legs:
            pair = book.lookup(position.contract, position.quantity)
            if pair is None:
                return None
            total += abs(position.quantity)*pair.maintenance
        return total


def stress(journal, state, identity, marks, move, *, band=None, added=0):
    """Both columns settle open P&L once. Include pending debits but no pending credits."""
    move, added = decimal(move), money(added)
    if move <= -1 or added < 0:
        raise DataError('Check the market move and extra cash.')
    _, members = strategy_members(journal)[identity]
    positions = {i: p for i, p in state.positions.items() if p.spec.investment_id in members}
    active = [p for p in positions.values() if p.quantity]
    if not active:
        raise DataError('No open contracts.')
    account, unit = active[0].spec.account_id, active[0].contract.currency
    if (account, unit) in state.unknown_cash:
        raise DataError('Verify posted cash and strategy allocations.')
    cash = attributed_cash(journal, state, account, unit)[identity]
    for item in state.pending.values():
        if item.position_id in positions and item.amount < 0:
            if item.currency != unit:
                raise DataError('Settle foreign currency payments before running this study.')
            cash += item.amount
    legs = []
    gross = ZERO
    for p in active:
        mark = marks.get(p.spec.id)
        if mark is None or not decimal(mark) > 0:
            raise DataError('Every open contract needs a current mark.')
        price = decimal(mark)
        shocked = price*(1+move)
        original = money(p.unsettled_pnl(price))
        cash += original
        legs.append((p, price, money(p.unsettled_pnl(shocked))-original))
        gross += abs(p.notional(shocked))
    final = cash+added+sum(row[2] for row in legs)

    def gap(rate):
        return max(ZERO, money(gross*decimal(rate))-final)

    return Shock(unit, tuple(legs), cash, final, gross, gap(band.minimum) if band else None,
                 gap(band.target) if band else None)
