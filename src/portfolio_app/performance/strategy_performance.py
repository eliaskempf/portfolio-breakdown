"""Dated results for a shared futures pool and its products.

Trading gains include settled and open claims. Funding is external to this
scope only. The optional target capital is a comparison scenario, never cash.
"""
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from portfolio_app.derivatives.derivative_types import ZERO, decimal, money
from portfolio_app.ledger.account_journal import effective_events
from portfolio_app.derivatives.investment_history import roll_fee_transfers
from portfolio_app.performance.history_irr import solve_xirr
from portfolio_app.performance.history_valuation import price_at, valuation_fx_quotes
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
    fx_gain: Decimal | None = None
    fx_pp: Decimal | None = None
    contracts: tuple[ProductResult, ...] = ()
    history: tuple[tuple[str, Decimal | None, Decimal | None], ...] = ()
    issue_date: str = ''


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
    events = effective_events(journal)
    for charge, destination, amount in roll_fee_transfers(journal, events):
        if charge.position_id in owners and destination in owners and charge.date <= end:
            day = max(pool.start, charge.date)
            expenses[charge.position_id, day] += amount
            expenses[destination, day] -= amount
    for event in events:
        if event.position_id not in owners or event.date > end:
            continue
        member = owners[event.position_id]
        if event.kind in ('fee', 'tax', 'interest'):
            if event.currency and event.currency != currency:
                unsupported.add(member)
            expenses[event.position_id, max(pool.start, event.date)] += money(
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


def latest_strategy_close(journal, pool, state, observations, reporting, today):
    """Suggest a priced close for the current holdings, never before a change.

    A suggested date must cover the latest trade and funding. Historical periods
    selected by the user always go directly to strategy_performance.
    """
    from portfolio_app.performance.history_observations import index_observations

    observations = index_observations(observations)
    currency = next(i.currency for i in journal.investments if i.id == pool.members[0])
    positions = {p.id for p in journal.positions if p.investment_id in pool.members}
    held = {p: state.positions[p].contract for p in positions if state.positions[p].quantity}
    replaced = {a.replaces for a in journal.capital_history if a.replaces}
    floor = max([pool.start, *(c.date for c in pool.effective_funding),
                 *(a.date for a in journal.capital_history if a.investment_id in pool.members and a.id not in replaced)])
    settlements = {}
    for event in effective_events(journal):
        if event.position_id not in positions:
            continue
        if event.kind == 'settlement':
            settlements[event.position_id, event.date] = event.price
        elif event.kind in ('trade', 'snapshot', 'final_settlement', 'fee', 'tax', 'interest'):
            floor = max(floor, event.date)

    def priced(stamp):
        return all(_closing_mark(observations, contract, p, stamp, settlements.get((p, stamp))) is not None
                   for p, contract in held.items()) and (
            currency == reporting or valuation_fx_quotes(observations, currency, reporting, stamp)[0] is not None)

    # Check today's ordinary valuation first. Across gaps, consider only
    # dates with relevant evidence instead of scanning years of calendar days.
    latest = today.isoformat()
    if latest >= floor and priced(latest):
        return today
    candidates = {stamp for _, stamp in settlements}
    for p, contract in held.items():
        for key in (p, contract.id):
            candidates.update(observations.price_dates.get(key, ()))
    if currency != reporting:
        candidates.update(observations.fx)
    return next((date.fromisoformat(d) for d in sorted(candidates, reverse=True)
                 if floor <= d < latest and priced(d)), None)


def strategy_performance(journal, pool, observations, end, rate=None, *, opening_date=None, reserve=None,
                         reporting=None, align_opening=False):
    """Reuse one chronological account timeline for the period and lifetime XIRR.

    Translate cumulative attributed gains at each boundary. FX on original
    principal and subsequent funding belongs to the pool. Flows use dated
    closing FX. Cash inflows enter the daily base and withdrawals leave at close.
    """
    from portfolio_app.ledger.futures_strategy import funding_history, investment_strategy, starts_before_trading

    if not pool.start:
        raise DataError('Set a dated opening allocation to calculate returns.')
    from_trade = starts_before_trading(journal, pool)
    inception = from_trade and opening_date is None
    opening_date = opening_date or pool.start
    start = date.fromisoformat(opening_date)
    finish = date.fromisoformat(end)
    rate = decimal(rate) if rate is not None else None
    projected = (pool.plan_id and pool.id == pool.plan_id
                 and any(i.id == pool.id for i in journal.investments)
                 and pool == investment_strategy(journal, pool.id))
    if (not projected and pool not in journal.strategies or finish > date.today() or finish < start
            or finish == start and not inception or opening_date < pool.start
            or rate is not None and rate <= 0 or pool.end and end > pool.end):
        raise DataError('Choose a closing date within the strategy history and a positive comparison rate.')
    items = {i.id: i for i in journal.investments}
    currency = items[pool.members[0]].currency
    reporting = reporting or currency
    principal, funding = funding_history(journal, pool)
    members, trades, settlements, expenses, unsupported = _product_events(journal, pool, currency, end)
    calculation = HistoryCalculation(journal, observations)

    def fx(stamp):
        if currency == reporting:
            return Decimal(1)
        return valuation_fx_quotes(calculation.observations, currency, reporting, stamp)[0]

    flows = []
    incoming, outgoing = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO)
    for index, change in enumerate(funding):
        if change.date == pool.start and (not from_trade or change.amount > 0):
            principal += change.amount
        elif change.date <= end:
            conversion = fx(change.date)
            amount = change.amount * conversion if conversion else None
            flows.append(ExternalFlow(pool.id, change.date, index, amount))
            if change.amount > 0:
                incoming[change.date] += change.amount
            else:
                outgoing[change.date] -= change.amount

    costs = defaultdict(lambda: ZERO)
    totals, days = defaultdict(lambda: ZERO), defaultdict(int)
    missing = set()
    contribution = defaultdict(lambda: ZERO)
    factor = Decimal(1)
    issue = issue_date = ''
    negative = False
    history = []
    # The day before the first fill supplies only the flat quantities for
    # peak exposure. No price, capital, or FX is taken from that day.
    previous = calculation.accounts((start - timedelta(days=1)).isoformat()) if inception else None
    previous_marks = {}
    day = start
    lifetime = None
    # Only the initial boundary and funding days need valuation before the selection.
    stamps = sorted({pool.start, *(c.date for c in funding if c.date < opening_date)})
    stamps = deque(s for s in stamps if s < opening_date)
    expenses_by_day = deque(sorted((day, p, cost) for (p, day), cost in expenses.items()))
    while day <= finish:
        stamp = stamps.popleft() if stamps else day.isoformat()
        while expenses_by_day and expenses_by_day[0][0] <= stamp:
            _, position, cost = expenses_by_day.popleft()
            costs[position] += cost
        state = calculation.accounts(stamp)
        multiplier = fx(stamp)
        band = reserve.band(stamp) if reserve else None
        daily = rate if rate is not None else decimal(band.target) if band else None
        marks, gains = {}, {}

        def measure(key, positions, events):
            active, peak = _peak_notional(positions, previous_marks, events)
            if active:
                days[key] += 1
                if peak is None or not daily or multiplier is None:
                    missing.add(key)
                else:
                    totals[key] += daily * peak * multiplier

        for member in pool.members:
            ids = members[member]
            events = trades.get((member, stamp), ())
            if previous is not None:
                measure(member, {p: previous.positions[p] for p in ids}, events)
            for p in ids:
                if previous is not None:
                    measure(p, {p: previous.positions[p]}, [e for e in events if e.position_id == p])
                balance = state.positions[p]
                gain = costs[p] + balance.realized_pnl
                if balance.quantity:
                    mark = _closing_mark(calculation.observations, balance.contract, p, stamp,
                                         settlements.get((p, stamp)))
                    marks[p] = mark
                    if mark is not None:
                        gain += balance.unsettled_pnl(mark)
                gaps = balance.quantity and marks.get(p) is None
                gains[p] = None if gaps or member in unsupported or multiplier is None else gain * multiplier
            gains[member] = None if any(gains[p] is None for p in ids) else sum((gains[p] for p in ids), ZERO)

        deposit, withdrawal = incoming.get(stamp, ZERO), outgoing.get(stamp, ZERO)
        principal += deposit - withdrawal
        equity = None if None in gains.values() or multiplier is None else (
            principal * multiplier + sum(gains[k] for k in pool.members))
        negative |= equity is not None and equity < 0
        if stamp == pool.start:
            # Opening deposits are already in principal. Same-day withdrawals
            # leave at the close and must stay in the day's return base.
            lifetime = (principal + withdrawal) * multiplier if from_trade and multiplier is not None else equity
            if inception:
                opening = lifetime
                initial = dict.fromkeys(gains, ZERO)
                boundary, base = initial, opening
        if stamp < opening_date:
            continue
        # A preset can begin on a day without a close. Align only its opening
        # boundary. Never skip a funding boundary within the measured period.
        if (align_opening and previous is None and opening_date > pool.start
                and equity is None and day < finish - timedelta(days=1)):
            day += timedelta(days=1)
            opening_date = day.isoformat()
            continue
        history.append((stamp, equity, principal * multiplier if multiplier else None))
        if previous is None:
            opening, initial = equity, gains
            boundary, base = gains, opening
            fx_component = ZERO
        if not issue:
            if equity is not None and equity < 0:
                issue = 'Negative strategy equity'
            elif unsupported:
                issue = 'Cross-currency costs or an incomplete opening snapshot'
            elif opening is None:
                issue = 'Missing opening prices or FX'
            elif previous is not None:
                next_day = (day + timedelta(days=1)).isoformat()
                if multiplier is None and (deposit or withdrawal):
                    issue = 'Missing funding FX'
                elif withdrawal or incoming.get(next_day) or day == finish:
                    if equity is None:
                        issue = 'Missing closing prices or FX'
                    else:
                        base += deposit * multiplier
                        if base <= 0:
                            issue = 'No positive strategy equity'
                        else:
                            for key in gains:
                                contribution[key] += factor * (gains[key] - boundary[key]) / base
                            factor *= (equity + withdrawal * multiplier) / base
                            boundary, base = gains, equity
                elif deposit:
                    base += deposit * multiplier
            if issue:
                issue_date = stamp
        previous, previous_marks = state, marks
        day += timedelta(days=1)

    def record(key):
        return ProductResult(
            key, gains[key] - initial[key] if None not in (gains[key], initial[key]) else None,
            days[key], totals[key] / days[key] if days[key] and key not in missing else None,
            None if issue else 100 * contribution[key])
    products = tuple(record(member) for member in pool.members)
    contracts = tuple(record(p) for ids in members.values() for p in ids if days[p] or initial[p] != gains[p])
    selected = [flow.amount for flow in flows if inception or flow.date > opening_date]
    total = equity - opening - sum(selected, ZERO) if None not in (equity, opening, *selected) else None
    if total is not None:
        fx_component = total - sum(p.gain for p in products)
    annual = solve_xirr(lifetime, equity, flows, pool.start, end) if (
        lifetime is not None and equity is not None and not negative and all(f.amount is not None for f in flows)) else None
    return StrategyResult(reporting, products, total, None if issue else float(factor - 1),
                          annual.value if annual else None, issue, annual.reason if annual else issue or 'Incomplete history',
                          fx_component if total is not None else None,
                          None if issue else 100 * (factor - 1) - sum(p.contribution_pp for p in products), contracts, tuple(history), issue_date)
