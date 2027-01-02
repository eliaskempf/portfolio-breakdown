"""Dated option results. Reuse account checkpoints and the portfolio return conventions."""

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal

from portfolio_app.derivatives.derivative_types import ZERO
from portfolio_app.ledger.account_journal import OptionEvent, effective_events
from portfolio_app.ledger.futures_strategy import FundingChange
from portfolio_app.ledger.options import execution_cash
from portfolio_app.performance.history_irr import solve_xirr
from portfolio_app.performance.history_twr import daily_time_weighted
from portfolio_app.performance.history_valuation import option_price_at, valuation_fx_quotes
from portfolio_app.performance.personal_performance import AmountResult, ExternalFlow, HistoryCalculation, convert
from portfolio_app.portfolio.holdings import DataError


def fund_strategy(journal, identity, stamp, amount):
    """Earmark existing cash, including a debit spent on the attribution date."""
    from portfolio_app.derivatives.futures_investments import attributed_cash

    strategy = next((s for s in journal.option_strategies if s.id == identity), None)
    if strategy is None:
        raise DataError('Unknown option strategy.')
    change = FundingChange(stamp, amount)
    first = next(
        (e.date for e in effective_events(journal) if isinstance(e, OptionEvent) and e.strategy_id == identity),
        None,
    )
    if not first or not strategy.funding and stamp > first:
        raise DataError('Date the initial funding on or before the first trade.')
    updated = replace(strategy, funding=tuple(sorted((*strategy.funding, change), key=lambda x: x.date)))
    if updated.funding[0].amount <= 0:
        raise DataError('Start with positive capital.')
    candidate = replace(
        journal, option_strategies=tuple(updated if s.id == identity else s for s in journal.option_strategies)
    )
    key = strategy.account_id, strategy.currency
    from portfolio_app.ledger.account_timeline import AccountTimeline
    from portfolio_app.ledger.security_history import cash_postings

    timeline = AccountTimeline(candidate, cash_postings(candidate))
    dates = {d for d in timeline.dates if d >= stamp}
    for day in sorted(
        {
            stamp,
            date.today().isoformat(),
            *dates,
            *(f.date for s in candidate.option_strategies for f in s.funding if f.date >= stamp),
        }
    ):
        state = timeline.at(day)
        amounts = attributed_cash(candidate, state, *key, as_of=day)
        if key in state.unknown_cash or (
            change.amount > 0 and sum(amounts.values(), ZERO) > state.cash.get(key, ZERO)
        ):
            raise DataError('Allocation exceeds available account cash.')
        if change.amount < 0:
            previous = attributed_cash(journal, state, *key, as_of=day).get(identity, ZERO)
            if previous + change.amount < 0:
                raise DataError('Withdrawal exceeds strategy cash.')
    return candidate


@dataclass(frozen=True)
class Point:
    day: str
    mark: Decimal | None
    gain: Decimal | None
    contribution: Decimal | None
    equity: Decimal | None
    capital: Decimal | None
    missing: tuple[str, ...]
    invested: Decimal | None = None


@dataclass(frozen=True)
class Report:
    points: tuple[Point, ...]
    period_gain: Decimal | None
    twr: float | None
    xirr: float | None
    reasons: tuple[str, ...]


class OptionHistory:
    """One ascending pass through account events. Look up only held series per close."""

    def __init__(
        self, journal, observations, identity, target, *, calculation=None, contract_id=None, current=None
    ):
        self.calculation = calculation or HistoryCalculation(journal, observations)
        self.observations = self.calculation.observations
        self.strategy = next(s for s in journal.option_strategies if s.id == identity)
        self.target = target
        self.contract_id = contract_id
        self.current = current or {}
        if contract_id:
            self.strategy = replace(self.strategy, funding=())
        self.events = [
            e for e in self.calculation._account_events if isinstance(e, OptionEvent) and e.strategy_id == identity
        ]
        if contract_id:
            self.events = [
                replace(e, fills=(f,)) for e in self.events for f in e.fills if f.contract_id == contract_id
            ]
        if not self.events:
            raise DataError('No effective option trades.')
        self.series = {c.id: c for c in journal.option_series}
        self.use_trade_flows = not self.strategy.funding and not contract_id
        self.start = self.events[0].date
        self.flows = tuple(
            ExternalFlow(f'capital-{i}', f.date, i, self.convert(f.amount, f.date))
            for i, f in enumerate(self.strategy.funding)
        )
        self.funded = bool(self.flows and self.flows[0].date <= self.start)
        if self.funded:
            self.start = self.flows[0].date
        self.points = {}

    def convert(self, amount, day):
        if amount == 0:
            return ZERO
        rate, _ = valuation_fx_quotes(self.observations, self.strategy.currency, self.target, day)
        return amount * rate if rate is not None and amount is not None else None

    def _get(self, key, build):
        return self.calculation._get(('option', self.strategy.id, self.target, key), build)

    def close(self, scope, day, target):
        point = self.points[day]
        return AmountResult(point.equity, point.missing)

    def _timeline(self, end, start):
        if end < start:
            raise DataError('The period ends before the strategy starts.')
        self.points.clear()
        trades, funding = defaultdict(list), defaultdict(list)
        executions = []
        for event in self.events:
            trades[event.date].append(event)
        for f, source in zip(self.flows, self.strategy.funding):
            funding[f.date].append((f.amount, source.amount))
        native, capital, payments = ZERO, ZERO, ZERO
        selected = []
        unallocated = False
        provisional = False
        transfer_pending = False
        day = date.fromisoformat(self.start)
        if start > self.start:
            # Retain the previous close for the first selected daily change.
            boundary = (date.fromisoformat(start) - timedelta(days=1)).isoformat()
        else:
            boundary = start
        while day.isoformat() <= end:
            stamp = day.isoformat()
            for amount, original in funding[stamp]:
                native += original
                capital = capital + amount if capital is not None and amount is not None else None
            for event in trades[stamp]:
                transfer_pending |= event.transfer_pending
                if self.contract_id and (
                    event.net_premium is not None or event.fills[0].effect.startswith('replace_')
                ):
                    unallocated = True
                    continue
                amount = convert(execution_cash(event, self.series), event.currency, self.target, stamp, self.observations)
                if self.use_trade_flows and amount != ZERO:
                    executions.append(ExternalFlow(event.id, stamp, event.sequence, -amount if amount is not None else None))
                payments = payments + amount if amount is not None and payments is not None else None
            day += timedelta(days=1)
            if stamp < boundary:
                continue
            state = self.calculation.accounts(stamp)
            mark, missing = ZERO, []
            for (owner, key), balance in state.options.items():
                if (
                    owner != self.strategy.id
                    or not balance.quantity
                    or (self.contract_id and key != self.contract_id)
                ):
                    continue
                q = option_price_at(self.observations, balance.contract, stamp, self.calculation.option_listings)
                if not q and stamp == end == date.today().isoformat():
                    from portfolio_app.derivatives.option_valuation import value_leg

                    leg = value_leg(balance, self.current, stamp)
                    if leg.value is not None:
                        mark += leg.value
                        provisional = True
                        continue
                if q is None or q.currency != self.strategy.currency:
                    missing.append(f'{balance.contract.label} · {stamp}')
                else:
                    mark += balance.market_value(q.amount)
            cash = state.option_cash.get(self.strategy.id)
            pnl = mark + (cash.net if cash else ZERO)
            value = None if missing else self.convert(mark, stamp)
            equity = None if missing or not self.funded else self.convert(native + pnl, stamp)
            if self.use_trade_flows:
                equity = value
            if not missing and (value is None or self.funded and equity is None):
                missing.append(f'{self.strategy.currency}/{self.target} · {stamp}')
            contribution = None if value is None or payments is None else value + payments
            if unallocated:
                contribution = None
                missing.append('No individual fill allocation.')
            if transfer_pending:
                equity = contribution = None
                missing.append('Missing share transfer price.')
            gain = (
                (equity - capital if equity is not None and capital is not None else None)
                if self.funded
                else contribution
            )
            if capital is None:
                missing.append('Missing funding FX.')
            if payments is None:
                missing.append('Missing execution FX.')
            point = Point(
                stamp, value, gain, contribution, equity, capital if self.funded else None, tuple(missing),
                -payments if payments is not None and not unallocated and not transfer_pending else None,
            )
            self.points[stamp] = point
            if stamp >= start:
                selected.append(point)
        return selected, boundary, executions, provisional

    def position_points(self, end, start=None):
        """Show net execution outlay alongside signed marks, independent of allocated broker cash."""
        selected, *_ = self._timeline(end, max(start or self.events[0].date, self.events[0].date))
        return selected

    def report(self, end, start=None):
        start = max(start or self.start, self.start)
        selected, boundary, executions, provisional = self._timeline(end, start)
        first, last = self.points[boundary], selected[-1]
        opening_gain = ZERO if start == self.start else first.gain
        period = last.gain - opening_gain if last.gain is not None and opening_gain is not None else None
        reasons = list(last.missing)
        if start > self.start:
            reasons.extend(first.missing)
        twr = irr = None
        if provisional:
            reasons.append('Latest mark used for the current endpoint.')
        if self.contract_id:
            reasons.append('Capital belongs to the whole strategy.')
        elif self.use_trade_flows and execution_cash(self.events[0], self.series) >= ZERO:
            reasons.append('A net credit does not establish invested capital.')
        elif any(p.equity is not None and p.equity < 0 for p in self.points.values()):
            reasons.append('Negative strategy equity.')
        else:
            opening = ZERO if start == self.start else first.equity
            source_flows = executions if self.use_trade_flows else self.flows
            flows = [f for f in source_flows if start <= f.date <= end]
            if any(f.amount is None for f in flows):
                reasons.append('Missing execution FX.' if self.use_trade_flows else 'Missing funding FX.')
            elif opening is not None and last.equity is not None:
                twr, reason, _ = daily_time_weighted(
                    self, self.strategy.id, start, end, self.target, opening, last.equity, flows
                )
                if reason:
                    reasons.append(str(reason))
                result = solve_xirr(opening, last.equity, flows, start, end)
                irr = result.value
                if result.reason:
                    reasons.append(str(result.reason))
        return Report(tuple(selected), period, twr, irr, tuple(dict.fromkeys(reasons)))
