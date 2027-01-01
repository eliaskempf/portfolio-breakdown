"""Value signed options from caller-selected evidence, without posting cash."""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from datetime import date

from portfolio_app.derivatives.derivative_types import ZERO, decimal, iso_date
from portfolio_app.ledger.options import OptionBalance, OptionSeries
from portfolio_app.portfolio.holdings import DataError


@dataclass(frozen=True)
class OptionMark:
    """One exact series in native quote units. Delta is for one long option unit."""

    contract: OptionSeries
    date: str
    premium: Decimal | None
    spot: Decimal | None = None
    delta: Decimal | None = None
    source: str = 'Manual'
    retrieved: str = ''
    refresh_failed: bool = False
    inputs_incomplete: bool = False
    price_inputs: str = ''

    def __post_init__(self):
        iso_date(self.date)
        for key in ('premium', 'spot', 'delta'):
            value = getattr(self, key)
            if value is not None:
                object.__setattr__(self, key, decimal(value, key))
        if (self.premium is not None and self.premium < 0) or (self.spot is not None and self.spot <= 0):
            raise DataError('Use a nonnegative premium and a positive spot price.')
        if self.delta is not None:
            sign = 1 if self.contract.right == 'call' else -1
            if not 0 <= self.delta * sign <= 1:
                raise DataError('Use the signed delta of one long option unit.')


@dataclass(frozen=True)
class LegValue:
    balance: OptionBalance
    mark: OptionMark | None
    value: Decimal | None
    effective_shares: Decimal | None
    market_exposure: Decimal | None

    @property
    def unrealized(self):
        return None if self.value is None or self.balance.cost is None else self.value - self.balance.cost


def value_leg(balance, marks, as_of):
    """Never fill gaps from the opening premium."""
    if not balance.quantity:
        return LegValue(balance, None, ZERO, ZERO, ZERO)
    contract = balance.contract
    mark = marks.get(contract.id)
    if mark is not None and mark.contract.id != contract.id:
        raise DataError('Wrong series for option mark.')
    if (
        mark is None
        or mark.date > as_of
        or as_of > contract.expiry
        or (date.fromisoformat(as_of) - date.fromisoformat(mark.date)).days > 4
    ):
        return LegValue(balance, None, None, None, None)
    if balance.lots and mark.date < balance.lots[-1].date:
        # A local entry date can roll forward while the US market stays closed.
        from portfolio_app.performance.history_valuation import closed_interval

        if not (
            contract.provider_symbol
            and contract.currency == 'USD'
            and balance.lots[-1].date <= as_of
            and closed_interval('XNYS', mark.date, as_of)
        ):
            return LegValue(balance, None, None, None, None)
    shares = None if mark.delta is None else mark.delta * balance.quantity * contract.multiplier
    exposure = None if shares is None or mark.spot is None else shares * mark.spot
    return LegValue(balance, mark, balance.market_value(mark.premium), shares, exposure)


@dataclass(frozen=True)
class OptionResult:
    currency: str
    legs: tuple[LegValue, ...]
    realized: Decimal | None
    unrealized: Decimal | None
    initial_debit: Decimal | None
    value: Decimal | None
    net_cash: Decimal
    fees: Decimal
    taxes: Decimal
    transfer_pending: bool = False

    @property
    def gain(self):
        return None if self.value is None or self.transfer_pending else self.net_cash + self.value

    @property
    def return_on_debit(self):
        if self.initial_debit is None or self.gain is None:
            return None
        return self.gain / self.initial_debit


def _strategy_result(legs, cash):
    value = sum(leg.value for leg in legs) if all(leg.value is not None for leg in legs) else None
    # An intact combination with only a net opening price has a known total basis.
    costs = [leg.balance.cost for leg in legs]
    if None not in costs:
        realized = cash.net + sum(costs)
    elif all(leg.balance.realized is not None for leg in legs):
        realized = sum(leg.balance.realized for leg in legs)
    else:
        realized = None
    unrealized = None if realized is None or value is None else cash.net + value - realized
    if cash.transfer_pending:
        realized = unrealized = None
    return OptionResult(
        legs[0].balance.strategy.currency,
        tuple(legs),
        realized,
        unrealized,
        cash.opening_debit,
        value,
        cash.net,
        cash.fees,
        cash.taxes,
        cash.transfer_pending,
    )


def strategy_results(state, as_of, marks=None, *, strategy_id=None):
    """Native P&L for one strategy or the full book at a dated account checkpoint."""
    iso_date(as_of)
    grouped = defaultdict(list)
    for balance in state.options.values():
        if strategy_id is not None and balance.strategy.id != strategy_id:
            continue
        grouped[balance.strategy.id].append(value_leg(balance, marks or {}, as_of))
    return {key: _strategy_result(legs, state.option_cash[key]) for key, legs in grouped.items()}
