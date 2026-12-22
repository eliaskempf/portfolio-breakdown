"""Settlement-currency results for a shared futures pool and its products.

Trading gains include settled and open claims. Funding is external to this
scope only. The optional target capital is a comparison scenario, never cash.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from portfolio_app.derivatives.derivative_types import ZERO, decimal, money
from portfolio_app.ledger.account_journal import effective_events
from portfolio_app.performance.history_irr import solve_xirr
from portfolio_app.performance.history_valuation import price_at
from portfolio_app.performance.personal_performance import ExternalFlow, HistoryCalculation
from portfolio_app.portfolio.holdings import DataError


@dataclass(frozen=True)
class ProductResult:
    member: str
    gain: Decimal | None
    active_days: int
    average_target: Decimal | None
    contribution_pp: Decimal | None

    @property
    def relative_pct(self):
        if self.average_target and self.gain is not None:
            return self.gain * 100 / self.average_target
        return None


@dataclass(frozen=True)
class StrategyResult:
    currency: str
    products: tuple[ProductResult, ...]
    gain: Decimal | None
    twr: float | None
    xirr: float | None
    issue: str
    xirr_issue: str


def _peak_notional(positions, marks, trades):
    """Opening marked exposure, updated for fills in execution order.

    Surviving units retain the opening basis. Added units use fill prices.
    Linked roll legs replace one another as a unit.
    """
    quantities = {p: b.quantity for p, b in positions.items()}
    active = any(quantities.values()) or bool(trades)
    if any(marks[p] is None for p, q in quantities.items() if q):
        return active, None
    values = {p: abs(b.notional(marks[p])) if b.quantity else ZERO for p, b in positions.items()}
    peak = sum(values.values(), ZERO)
    groups = {}
    for index, event in enumerate(trades):
        groups.setdefault(event.group_id or index, []).append(event)
    for events in groups.values():
        for event in events:
            p = event.position_id
            old = quantities[p]
            new = 0 if event.kind == 'final_settlement' else old + event.quantity
            retained = min(abs(old), abs(new)) if old * new > 0 else 0
            remaining = values[p] * retained / abs(old) if retained else ZERO
            values[p] = remaining + (abs(new) - retained) * positions[p].contract.multiplier * event.price
            quantities[p] = new
        peak = max(peak, sum(values.values(), ZERO))
    return active, peak


def _product_events(journal, pool, currency, end):
    members = defaultdict(list)
    owners = {}
    for position in journal.positions:
        if position.investment_id in pool.members:
            members[position.investment_id].append(position.id)
            owners[position.id] = position.investment_id
    trades = defaultdict(list)
    settlements = {}
    expenses = defaultdict(lambda: ZERO)
    unsupported = set()
    for event in effective_events(journal):
        if event.position_id not in owners or event.date > end:
            continue
        member = owners[event.position_id]
        if event.kind in ('fee', 'tax', 'interest'):
            if event.currency and event.currency != currency:
                unsupported.add(member)
            expenses[member, max(pool.start, event.date)] += money(
                event.amount if event.kind == 'interest' else -event.amount)
        elif event.kind == 'settlement':
            settlements[event.position_id, event.date] = event.price
        elif event.kind in ('trade', 'final_settlement', 'snapshot'):
            if event.kind == 'snapshot' and event.date > pool.start:
                unsupported.add(member)
            trades[member, event.date].append(event)

    return members, trades, settlements, expenses, unsupported


def _closing_mark(observations, contract, position, stamp, settlement):
    quote = price_at(observations, (position, contract.id), stamp, contract=contract)
    if settlement is not None and (quote is None or quote.date < stamp):
        return settlement
    if quote is not None and quote.currency == contract.currency:
        return quote.amount
    return None


def strategy_performance(journal, pool, observations, end, rate):
    """From the close on the grouping date through the selected close.

    The initial attributed principal is fixed while grouped. New cash is dated
    independently. Reuse one ascending account timeline across all products.
    """
    start = date.fromisoformat(pool.start)
    finish = date.fromisoformat(end)
    rate = decimal(rate)
    if pool not in journal.strategies or finish > date.today() or finish <= start or rate <= 0 or (pool.end and end > pool.end):
        raise DataError('Choose a closing date within the strategy history and a positive comparison rate.')
    items = {i.id: i for i in journal.investments}
    currency = items[pool.members[0]].currency
    principal = pool.original_principal if pool.end else sum(
        (items[i].allocated_capital for i in pool.members), ZERO)
    members, trades, settlements, expenses, unsupported = _product_events(journal, pool, currency, end)
    flows = []
    incoming, outgoing = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO)
    for index, change in enumerate(pool.funding):
        if change.date == pool.start:
            principal += change.amount
        elif change.date <= end:
            flows.append(ExternalFlow(pool.id, change.date, index, change.amount))
            if change.amount > 0:
                incoming[change.date] += change.amount
            else:
                outgoing[change.date] -= change.amount

    calculation = HistoryCalculation(journal, observations)
    costs = defaultdict(lambda: ZERO)
    totals, days = defaultdict(lambda: ZERO), defaultdict(int)
    missing = set()
    contribution = dict.fromkeys(pool.members, ZERO)
    factor = Decimal(1)
    issue = ''
    negative = False
    previous = None
    previous_marks = {}
    day = start
    while day <= finish:
        stamp = day.isoformat()
        state = calculation.accounts(stamp)
        marks, gains = {}, {}
        for member in pool.members:
            ids = members[member]
            if previous is not None:
                active, peak = _peak_notional({p: previous.positions[p] for p in ids},
                                              previous_marks, trades.get((member, stamp), ()))
                if active:
                    days[member] += 1
                    if peak is None:
                        missing.add(member)
                    else:
                        totals[member] += rate * peak
            costs[member] += expenses.get((member, stamp), ZERO)
            gain = costs[member]
            for p in ids:
                balance = state.positions[p]
                gain += balance.realized_pnl
                if balance.quantity:
                    mark = _closing_mark(calculation.observations, balance.contract, p, stamp,
                                         settlements.get((p, stamp)))
                    marks[p] = mark
                    if mark is not None:
                        gain += balance.unsettled_pnl(mark)
            gaps = any(marks.get(p) is None for p in ids if state.positions[p].quantity)
            gains[member] = None if gaps or member in unsupported else gain

        deposit = incoming.get(stamp, ZERO)
        withdrawal = outgoing.get(stamp, ZERO)
        principal += deposit - withdrawal
        equity = None if None in gains.values() else principal + sum(gains.values(), ZERO)
        if previous is None:
            opening, initial = equity, gains
            boundary, base = gains, opening
        negative |= equity is not None and equity < 0
        if not issue:
            if negative:
                issue = 'Negative strategy equity'
            elif unsupported:
                issue = 'Cross-currency costs or an incomplete opening snapshot'
            elif previous is None and opening is None:
                issue = f'{stamp} · Missing opening prices'
            elif previous is not None:
                # The previous close was already linked if today has an inflow.
                base += deposit
                next_day = (day + timedelta(days=1)).isoformat()
                if withdrawal or incoming.get(next_day) or day == finish:
                    if equity is None:
                        issue = f'{stamp} · Missing closing prices'
                    elif base <= 0:
                        issue = 'No positive strategy equity'
                    else:
                        for member in pool.members:
                            contribution[member] += factor * (gains[member] - boundary[member]) / base
                        factor *= (equity + withdrawal) / base
                        boundary, base = gains, equity
        previous, previous_marks = state, marks
        day += timedelta(days=1)

    products = tuple(ProductResult(
        member, gains[member] - initial[member] if None not in (gains[member], initial[member]) else None,
        days[member], totals[member] / days[member] if days[member] and member not in missing else None,
        None if issue else 100 * contribution[member],
    ) for member in pool.members)
    total = sum((p.gain for p in products), ZERO) if all(p.gain is not None for p in products) else None
    annual = solve_xirr(opening, equity, flows, pool.start, end) if (
        opening is not None and equity is not None and not negative) else None
    return StrategyResult(currency, products, total, None if issue else float(factor - 1),
                          annual.value if annual else None, issue, annual.reason if annual else issue)
