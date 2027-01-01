"""Standard share options. Lot costs are signed, cash includes premiums and charges.

A leg is owned by (strategy, series). The broker nets by (account, series).
The execution ID identifies its opening lot within a leg, even after a reversal.
"""

from collections import deque
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from functools import cached_property
from urllib.parse import quote

from portfolio_app.derivatives.derivative_types import ZERO, currency, decimal, identifier, iso_date, money
from portfolio_app.ledger.futures_strategy import FundingChange
from portfolio_app.portfolio.holdings import DataError


@dataclass(frozen=True)
class OptionSeries:
    underlying_id: str
    listing: str
    currency: str
    expiry: str
    strike: Decimal
    right: str
    multiplier: int
    exercise: str = 'american'
    settlement: str = 'physical'
    revision: str = 'standard'
    provider_symbol: str = ''

    def __post_init__(self):
        identifier(self.underlying_id, 'Underlying')
        identifier(self.listing, 'Listing class')
        identifier(self.revision, 'Deliverable revision')
        if self.provider_symbol != '':
            identifier(self.provider_symbol, 'Option quote symbol')
        currency(self.currency)
        iso_date(self.expiry, 'Expiry')
        if self.expiry != date.fromisoformat(self.expiry).isoformat():
            raise DataError('Use YYYY-MM-DD for option expiry.')
        strike = decimal(self.strike, 'Strike')
        if strike <= 0 or strike.as_tuple().exponent < -18:
            raise DataError('Invalid option strike.')
        object.__setattr__(self, 'strike', strike)
        if self.right not in ('call', 'put') or self.exercise not in ('american', 'european'):
            raise DataError('Invalid option right or exercise style.')
        if self.settlement not in ('physical', 'cash'):
            raise DataError('Invalid option settlement type.')
        if type(self.multiplier) is not int or self.multiplier <= 0:
            raise DataError('A standard option needs a positive whole share multiplier.')

    @cached_property
    def id(self):
        # Numeric strike spelling and changing provider symbols are not identities.
        fields = (
            self.underlying_id,
            self.listing,
            self.currency,
            self.expiry,
            format(self.strike.normalize(), 'f'),
            self.right,
            str(self.multiplier),
            self.exercise,
            self.settlement,
            self.revision,
        )
        return 'option:' + ':'.join(quote(field, safe='') for field in fields)

    @property
    def label(self):
        return f'{self.listing} {self.expiry} {self.strike} {self.right}'


def option_scope_id(strategy_id):
    return 'option-strategy:' + strategy_id


@dataclass(frozen=True)
class OptionStrategy:
    id: str
    name: str
    account_id: str
    currency: str
    bucket_id: str = ''
    funding: tuple[FundingChange, ...] = ()

    @property
    def performance_id(self):
        """Strategy-only return boundary, even when the broker also tracks cash."""
        return option_scope_id(self.id)

    @property
    def scope_id(self):
        """A standalone strategy has its own performance boundary, never a cash balance."""
        return self.account_id or option_scope_id(self.id)

    def __post_init__(self):
        identifier(self.id, 'Option strategy ID')
        identifier(self.name, 'Option strategy name')
        if self.account_id != '':
            identifier(self.account_id, 'Broker account')
        elif self.funding:
            raise DataError('Allocating existing cash requires a linked broker account.')
        currency(self.currency)
        if self.bucket_id != '':
            identifier(self.bucket_id, 'Category')
        object.__setattr__(self, 'funding', tuple(self.funding))
        for change in self.funding:
            if not isinstance(change, FundingChange) or change.replaces or change.date > date.today().isoformat():
                raise DataError('Use a dated option capital adjustment.')


@dataclass(frozen=True)
class OptionFill:
    contract_id: str
    quantity: int
    price: Decimal | None
    effect: str
    fee: Decimal = ZERO
    tax: Decimal = ZERO

    def __post_init__(self):
        identifier(self.contract_id, 'Option series')
        if type(self.quantity) is not int or not 0 < abs(self.quantity) <= 1_000_000:
            raise DataError('An option fill needs nonzero signed whole contracts within one million.')
        if self.effect not in (
            'open',
            'close',
            'reverse',
            'expire',
            'exercise',
            'assign',
            'settle',
            'replace_out',
            'replace_in',
        ):
            raise DataError('Choose an option transaction type.')
        if self.price is None:
            if self.effect not in ('open', 'close'):
                raise DataError('This event needs an individual price.')
        else:
            price = decimal(self.price, 'Option premium')
            if self.effect == 'expire' and price or self.effect in ('open', 'close', 'reverse') and price <= 0:
                raise DataError('Use positive trade prices and zero for worthless expiry.')
            if price < 0 and self.effect not in ('exercise', 'assign'):
                raise DataError('Option settlement cannot be negative.')
            object.__setattr__(self, 'price', price)
        for name in ('fee', 'tax'):
            value = decimal(getattr(self, name), name)
            if value < 0 or value != money(value):
                raise DataError('Option charges must be nonnegative currency amounts in cents.')
            object.__setattr__(self, name, value)

    def cost(self, contract):
        if self.price is None:
            return None
        return money(self.price * contract.multiplier * self.quantity) + self.fee + self.tax


@dataclass(frozen=True)
class OptionLot:
    event_id: str
    date: str
    quantity: int
    cost: Decimal | None


@dataclass(frozen=True)
class OptionBalance:
    strategy: OptionStrategy
    contract: OptionSeries
    quantity: int = 0
    lots: tuple[OptionLot, ...] = ()
    realized: Decimal | None = ZERO

    @property
    def id(self):
        return f'leg:{quote(self.strategy.id, safe="")}:{self.contract.id}'

    @property
    def cost(self):
        if any(lot.cost is None for lot in self.lots):
            return None
        return sum((lot.cost for lot in self.lots), ZERO)

    def market_value(self, price):
        if not self.quantity:
            return ZERO
        if price is None:
            return None
        mark = decimal(price, 'Option mark')
        if mark < 0:
            raise DataError('Option mark cannot be negative.')
        return self.quantity * self.contract.multiplier * mark

    def apply(self, event, fill):
        """Allocate signed net consideration to closed and newly opened units."""
        opposite = self.quantity * fill.quantity < 0
        if fill.effect == 'open':
            if opposite:
                raise DataError('Close existing option contracts before opening the opposite side.')
        elif not opposite:
            raise DataError('The selected strategy has no matching opposite option lot.')
        elif (abs(fill.quantity) > abs(self.quantity)) != (fill.effect == 'reverse'):
            raise DataError('Review the option quantity and explicitly confirm any reversal.')
        if fill.effect in ('exercise', 'assign'):
            if self.contract.settlement != 'physical' or (self.quantity > 0) != (fill.effect == 'exercise'):
                raise DataError('Exercise a long physical option or assign a written physical option.')
            if event.date > self.contract.expiry or (
                self.contract.exercise == 'european' and event.date != self.contract.expiry
            ):
                raise DataError('Invalid exercise date for this series.')
        elif fill.effect == 'settle':
            if (
                self.contract.settlement != 'cash'
                or event.date != self.contract.expiry
                or self.quantity != -fill.quantity
            ):
                raise DataError('Cash settlement requires the remaining cash-settled leg at expiry.')
        elif fill.effect == 'expire':
            if event.date != self.contract.expiry or self.quantity != -fill.quantity:
                raise DataError('Confirm the full remaining leg on its effective expiry date.')
        elif event.date > self.contract.expiry:
            raise DataError('Cannot trade after option expiry.')

        cost = fill.cost(self.contract)
        lots = deque(self.lots)
        remaining = fill.quantity
        closed_cost = ZERO
        while opposite and lots and remaining:
            lot = lots.popleft()
            closed = min(abs(remaining), abs(lot.quantity))
            signed = closed if lot.quantity > 0 else -closed
            taken = (
                lot.cost if lot.cost is None or signed == lot.quantity else money(lot.cost * signed / lot.quantity)
            )
            closed_cost = None if taken is None or closed_cost is None else closed_cost + taken
            remaining += signed
            if signed != lot.quantity:
                lots.appendleft(
                    replace(lot, quantity=lot.quantity - signed, cost=None if taken is None else lot.cost - taken)
                )
        opening_cost = ZERO
        if remaining:
            opening_cost = cost if remaining == fill.quantity else money(cost * remaining / fill.quantity)
            lots.append(OptionLot(event.id, event.date, remaining, opening_cost))
        realized = self.realized
        if remaining != fill.quantity:
            realized = (
                None if None in (realized, closed_cost, cost) else realized - closed_cost - (cost - opening_cost)
            )
        updated = replace(self, quantity=self.quantity + fill.quantity, lots=tuple(lots), realized=realized)
        return updated


@dataclass(frozen=True)
class StrategyCash:
    net: Decimal = ZERO
    fees: Decimal = ZERO
    taxes: Decimal = ZERO
    opening_debit: Decimal | None = None
    opened: bool = False
    transfer_pending: bool = False

    def apply(self, event, cash):
        opening = any(f.effect in ('open', 'reverse') for f in event.fills)
        debit = self.opening_debit
        if opening:
            debit = -cash if not self.opened and cash < 0 else None
        return StrategyCash(
            self.net + cash,
            self.fees + sum(f.fee for f in event.fills),
            self.taxes + sum(f.tax for f in event.fills),
            debit,
            self.opened or opening,
            self.transfer_pending or event.transfer_pending,
        )


def fill_cash(fills, series, net_premium):
    """Cash after charges, shared by a completed entry draft and the posted execution."""
    if net_premium is not None:
        return net_premium - sum(f.fee + f.tax for f in fills)
    return -sum(f.cost(series[f.contract_id]) for f in fills)


def execution_cash(event, series):
    return fill_cash(event.fills, series, event.net_premium)


class OptionReplay:
    """Incremental state private to one journal replay. Snapshots share immutable balances."""

    def __init__(self, journal):
        self.series = {item.id: item for item in journal.option_series}
        self.strategies = {item.id: item for item in journal.option_strategies}
        self.balances = {}
        self.net = {}
        self.cash = {}
        self.expired = set()

    def execute(self, event):
        strategy = self.strategies.get(event.strategy_id)
        if not strategy or (strategy.account_id, strategy.currency) != (event.account_id, event.currency):
            raise DataError('Option execution requires its strategy account and currency.')
        if any(f.effect in ('replace_out', 'replace_in') for f in event.fills):
            return self._replace_terms(strategy, event)
        changes = []
        for fill in event.fills:
            contract = self.series.get(fill.contract_id)
            if not contract or contract.currency != strategy.currency:
                raise DataError('Unknown or incompatible option series.')
            key = strategy.id, fill.contract_id
            prior = self.balances.get(key) or OptionBalance(strategy, contract)
            if key in self.expired:
                raise DataError('This leg was already settled at expiry.')
            updated = prior.apply(event, fill)
            if event.transfer_pending:
                updated = replace(updated, realized=None)
            broker_key = strategy.scope_id, fill.contract_id
            others = self.net.get(broker_key, 0) - prior.quantity
            if others * updated.quantity < 0:
                raise DataError('Close the offsetting contracts in the other strategy first.')
            changes.append((key, updated, broker_key, others + updated.quantity, fill.effect))
        cash = execution_cash(event, self.series)
        for key, updated, broker_key, net, effect in changes:
            if effect in ('expire', 'settle'):
                self.expired.add(key)
            self.net[broker_key] = net
            self.balances[key] = updated
        self.cash[strategy.id] = self.cash.get(strategy.id, StrategyCash()).apply(event, cash)
        return cash

    def _replace_terms(self, strategy, event):
        """Exchange a whole standard series, preserving each FIFO lot's basis."""
        if (
            [f.effect for f in event.fills] != ['replace_out', 'replace_in']
            or any(f.price != ZERO or f.fee or f.tax for f in event.fills)
            or event.value_date
        ):
            raise DataError('A contract adjustment requires exactly two linked non-cash legs.')
        out, incoming = event.fills
        source = strategy.id, out.contract_id
        target = strategy.id, incoming.contract_id
        previous = self.balances.get(source)
        new = self.series.get(incoming.contract_id)
        if not previous or not new or out.quantity != -previous.quantity or out.quantity * incoming.quantity >= 0:
            raise DataError('Replace the full leg without changing direction.')
        old = previous.contract
        if (
            (old.currency, old.underlying_id, old.right) != (new.currency, new.underlying_id, new.right)
            or event.date > min(old.expiry, new.expiry)
            or target in self.expired
        ):
            raise DataError('Review the replacement terms and date.')
        current = self.balances.get(target) or OptionBalance(strategy, new)
        broker = strategy.scope_id, new.id
        if current.quantity or self.net.get(broker, 0) * incoming.quantity < 0:
            raise DataError('The replacement series conflicts with existing lots.')
        lots = []
        for lot in previous.lots:
            quantity, remainder = divmod(lot.quantity * incoming.quantity, previous.quantity)
            if remainder:
                raise DataError('Fractional lot adjustments require manual reconciliation.')
            lots.append(replace(lot, quantity=quantity, date=event.date))
        self.balances[source] = replace(previous, quantity=0, lots=())
        self.balances[target] = replace(current, quantity=incoming.quantity, lots=tuple(lots))
        self.net[strategy.scope_id, old.id] += out.quantity
        self.net[broker] = self.net.get(broker, 0) + incoming.quantity
        self.expired.add(source)
        return ZERO
