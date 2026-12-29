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
        if strike <= 0 or strike != strike.normalize():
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
        fields = (self.underlying_id, self.listing, self.currency, self.expiry,
                  str(self.strike.normalize()), self.right, str(self.multiplier),
                  self.exercise, self.settlement, self.revision)
        return 'option:' + ':'.join(quote(field, safe='') for field in fields)

    @property
    def label(self):
        return f'{self.listing} {self.expiry} {self.strike} {self.right}'


@dataclass(frozen=True)
class OptionStrategy:
    id: str
    name: str
    account_id: str
    currency: str
    bucket_id: str = ''

    def __post_init__(self):
        identifier(self.id, 'Option strategy ID')
        identifier(self.name, 'Option strategy name')
        identifier(self.account_id, 'Broker account')
        currency(self.currency)
        if self.bucket_id != '':
            identifier(self.bucket_id, 'Category')


@dataclass(frozen=True)
class OptionFill:
    contract_id: str
    quantity: int
    price: Decimal
    effect: str
    fee: Decimal = ZERO
    tax: Decimal = ZERO

    def __post_init__(self):
        identifier(self.contract_id, 'Option series')
        if type(self.quantity) is not int or not 0 < abs(self.quantity) <= 1_000_000:
            raise DataError('An option fill needs nonzero signed whole contracts within one million.')
        if self.effect not in ('open', 'close', 'reverse', 'expire'):
            raise DataError('Specify whether the option fill opens, closes, reverses or expires.')
        price = decimal(self.price, 'Option premium')
        if price < 0 or (price == 0) != (self.effect == 'expire'):
            raise DataError('Only a confirmed worthless expiry takes a zero premium.')
        object.__setattr__(self, 'price', price)
        for name in ('fee', 'tax'):
            value = decimal(getattr(self, name), name)
            if value < 0 or value != money(value):
                raise DataError('Option charges must be nonnegative currency amounts in cents.')
            object.__setattr__(self, name, value)

    def cost(self, contract):
        return money(self.price * contract.multiplier * self.quantity) + self.fee + self.tax


@dataclass(frozen=True)
class OptionLot:
    event_id: str
    date: str
    quantity: int
    cost: Decimal


@dataclass(frozen=True)
class OptionBalance:
    strategy: OptionStrategy
    contract: OptionSeries
    quantity: int = 0
    lots: tuple[OptionLot, ...] = ()
    realized: Decimal = ZERO
    first_entry: str = ''
    # Further openings make the simple return denominator ambiguous.
    entry_cost: Decimal | None = ZERO

    @property
    def id(self):
        return f'leg:{quote(self.strategy.id, safe="")}:{self.contract.id}'

    @property
    def cost(self):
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
        if fill.effect == 'expire':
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
            taken = lot.cost if signed == lot.quantity else money(lot.cost * signed / lot.quantity)
            closed_cost += taken
            remaining += signed
            if signed != lot.quantity:
                lots.appendleft(replace(lot, quantity=lot.quantity - signed, cost=lot.cost - taken))
        first_entry, entry_cost = self.first_entry, self.entry_cost
        opening_cost = ZERO
        if remaining:
            opening_cost = cost if remaining == fill.quantity else money(cost * remaining / fill.quantity)
            entry_cost = None if first_entry else opening_cost
            first_entry = first_entry or event.id
            lots.append(OptionLot(event.id, event.date, remaining, opening_cost))
        realized = self.realized - closed_cost - (cost - opening_cost)
        updated = replace(self, quantity=self.quantity + fill.quantity, lots=tuple(lots),
                          realized=realized, first_entry=first_entry, entry_cost=entry_cost)
        return updated, -cost


class OptionReplay:
    """Incremental state private to one journal replay. Snapshots share immutable balances."""

    def __init__(self, journal):
        self.series = {item.id: item for item in journal.option_series}
        self.strategies = {item.id: item for item in journal.option_strategies}
        self.balances = {}
        self.net = {}

    def execute(self, event):
        strategy = self.strategies.get(event.strategy_id)
        if not strategy or (strategy.account_id, strategy.currency) != (event.account_id, event.currency):
            raise DataError('Option execution requires its strategy account and currency.')
        cash = ZERO
        for fill in event.fills:
            contract = self.series.get(fill.contract_id)
            if not contract or contract.currency != strategy.currency:
                raise DataError('Unknown or incompatible option series.')
            key = strategy.id, fill.contract_id
            prior = self.balances.get(key) or OptionBalance(strategy, contract)
            updated, amount = prior.apply(event, fill)
            broker_key = strategy.account_id, fill.contract_id
            others = self.net.get(broker_key, 0) - prior.quantity
            if others * updated.quantity < 0:
                raise DataError('Close the offsetting contracts in the other strategy first.')
            self.net[broker_key] = others + updated.quantity
            self.balances[key] = updated
            cash += amount
        return cash
