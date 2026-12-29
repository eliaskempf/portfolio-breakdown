"""Value signed options from caller-selected evidence, without posting cash."""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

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

    def __post_init__(self):
        iso_date(self.date)
        for key in ('premium', 'spot', 'delta'):
            value = getattr(self, key)
            if value is not None:
                object.__setattr__(self, key, decimal(value, key))
        if ((self.premium is not None and self.premium <= 0)
                or (self.spot is not None and self.spot <= 0)):
            raise DataError('Option and underlying quotes must be positive.')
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
        return None if self.value is None else self.value - self.balance.cost


def value_leg(balance, marks, as_of):
    """Use only the requested date. Never fill gaps from the opening premium."""
    if not balance.quantity:
        return LegValue(balance, None, ZERO, ZERO, ZERO)
    contract = balance.contract
    mark = marks.get(contract.id)
    if mark is not None and mark.contract.id != contract.id:
        raise DataError('Wrong series for option mark.')
    if mark is None or mark.date != as_of or as_of > contract.expiry:
        return LegValue(balance, None, None, None, None)
    shares = None if mark.delta is None else mark.delta * balance.quantity * contract.multiplier
    exposure = None if shares is None or mark.spot is None else shares * mark.spot
    return LegValue(balance, mark, balance.market_value(mark.premium), shares, exposure)


@dataclass(frozen=True)
class OptionResult:
    currency: str
    legs: tuple[LegValue, ...]
    realized: Decimal
    unrealized: Decimal | None
    initial_debit: Decimal | None

    @property
    def gain(self):
        return None if self.unrealized is None else self.realized + self.unrealized

    @property
    def return_on_debit(self):
        if self.initial_debit is None or self.gain is None:
            return None
        return self.gain / self.initial_debit


def _strategy_result(legs):
    realized = sum((leg.balance.realized for leg in legs), ZERO)
    unrealized = (sum((leg.unrealized for leg in legs), ZERO)
                  if all(leg.value is not None for leg in legs) else None)
    debit = None
    if (len({leg.balance.first_entry for leg in legs}) == 1
            and all(leg.balance.entry_cost is not None for leg in legs)):
        cost = sum(leg.balance.entry_cost for leg in legs)
        if cost > 0:
            debit = cost
    return OptionResult(legs[0].balance.strategy.currency, tuple(legs), realized, unrealized, debit)


def strategy_results(state, as_of, marks=None):
    """Native P&L across all strategies in an existing dated account checkpoint."""
    iso_date(as_of)
    grouped = defaultdict(list)
    for balance in state.options.values():
        grouped[balance.strategy.id].append(value_leg(balance, marks or {}, as_of))
    return {key: _strategy_result(legs) for key, legs in grouped.items()}
