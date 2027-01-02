"""Resolve product-level planning intent against verified standard Eurex series."""
from dataclasses import dataclass, replace
from datetime import date
from decimal import InvalidOperation

from portfolio_app.derivatives.derivative_market import (
    CATALOG, _known_product, _settlement_price, _standard_series, download,
)
from portfolio_app.derivatives.strategy_policy import Product
from portfolio_app.portfolio.holdings import DataError


class MissingPlanningData(DataError):
    """No maturity or price can currently be verified for an unopened product."""


@dataclass(frozen=True)
class Listing:
    product: str
    day: str
    # Standard expiries only. A missing settlement does not change the selected quarter.
    prices: dict[str, float | None]

    def next_quarter(self, today):
        return min((d for d in self.prices if d > today and date.fromisoformat(d).month % 3 == 0), default='')

    def settlement(self, expiry, today):
        # Match the seven-day outer limit for cached settlement evidence.
        if not self.day or not 0 <= (date.fromisoformat(today) - date.fromisoformat(self.day)).days <= 7:
            return None
        return self.prices.get(expiry)


def planning_listing(product, fetch=download):
    """One public statistics response supplies the dates and their exact settlements."""
    day, series = _standard_series(product, fetch)
    prices = {}
    for expiry, row in series.items():
        try:
            prices[expiry] = float(_settlement_price(row, CATALOG[product].price_precision))
        except (KeyError, ValueError, TypeError, InvalidOperation):
            prices[expiry] = None
    return Listing(product, day.isoformat(), prices)


def resolve(product: Product, currency: str, day: str, listing: Listing | None) -> tuple[Product, str]:
    """Freeze a single expiry and its price for a preview, never in the saved policy."""
    if not product.listed:
        return product, ''
    spec = CATALOG.get(product.product)
    if not spec or spec.currency != currency or float(spec.multiplier) != product.multiplier:
        raise DataError('Review the listed product and settlement currency in Futures targets.')
    if listing and (listing.product != product.product or listing.day > day):
        raise DataError('Review the Eurex listing in Futures targets.')
    expiry = product.expiry or (listing.next_quarter(day) if listing else '')
    if not expiry:
        raise MissingPlanningData('No upcoming quarterly maturity. Choose a planning maturity in Futures targets.')
    if product.mark and (product.expiry or product.mark_expiry) == expiry:
        return replace(product, expiry=expiry, mark_expiry=''), ''
    mark = listing.settlement(expiry, day) if listing else None
    if not mark:
        raise MissingPlanningData('No settlement for this maturity. Enter a planning price in Futures targets.')
    return replace(product, expiry=expiry, mark=mark, mark_expiry=''), listing.day


def strategy_category(journal, state, identity: str) -> str:
    """A shared strategy owns its category. A standalone investment uses its active legs."""
    for strategy in journal.active_strategies:
        if strategy.planning_key == identity:
            return strategy.bucket_id
    positions = [b for b in state.positions.values() if b.spec.investment_id == identity]
    active = [b for b in positions if b.quantity]
    categories = {b.spec.bucket_id for b in active or positions}
    return categories.pop() if len(categories) == 1 else ''


def bind_recorded(policy, groups, state):
    """Carry one newly opened product into its own strategy, including rule references."""
    pending = {p.product for r in policy.reserves for p in r.products if p.listed and not p.expiry}
    active = {}
    for balance in state.positions.values():
        contract = balance.contract
        if balance.quantity and contract.product in pending:
            try:
                spec = _known_product(contract)
            except DataError:
                continue
            if contract.return_convention == spec.return_convention:
                active.setdefault(spec.product, set()).add(balance.spec.investment_id)
    mapping = {}
    reserves = []
    for r in policy.reserves:
        members = groups.get(r.id, ('', ()))[1]
        new_members = set(members).difference(p.id for p in r.products)
        products = []
        for p in r.products:
            if p.listed and not p.expiry:
                matches = new_members.intersection(active.get(p.product, ()))
                if len(matches) == 1:
                    identity = matches.pop()
                    mapping[p.id] = identity
                    new_members.remove(identity)
                    p = replace(p, id=identity, product='', listed=False, multiplier=0,
                                mark=0, mark_expiry='', bucket='')
            products.append(p)
        # A newly recorded holding without a matching planning product starts
        # fixed at the actual quantity. Its missing margin still blocks release.
        products.extend(Product(i) for i in members if i in new_members)
        reserves.append(replace(r, products=tuple(products)))
    if not mapping and tuple(reserves) == policy.reserves:
        return policy
    rules = tuple(replace(rule, products=tuple(mapping.get(i, i) for i in rule.products)) for rule in policy.rules)
    return replace(policy, reserves=tuple(reserves), rules=rules)
