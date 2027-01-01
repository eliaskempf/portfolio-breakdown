"""Versioned planning intent. No entry here creates a position or cash flow."""
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
from math import isfinite

from portfolio_app.derivatives.derivative_types import currency, identifier, iso_date
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.storage import save_document

FILE = 'futures-policy.json'


@dataclass(frozen=True)
class Band:
    effective: str
    minimum: float
    target: float
    upper: float | None = None


@dataclass(frozen=True)
class Product:
    id: str
    target: int | None = None
    margin: float = 0
    fee: float = 0
    eligible: bool = False
    lower: int = 0
    upper: int | None = None
    minimum_size: int = 1
    preference: int = 0
    position: str = ''
    # Only for a planning-only product. Settlement currency comes from its pool.
    product: str = ''
    expiry: str = ''
    multiplier: float = 0
    mark: float = 0
    bucket: str = ''
    listed: bool = False
    # A blank listed expiry follows quarterly listings. A manual price belongs to one series.
    mark_expiry: str = ''

    @property
    def highest(self):
        # The signed quantity editor and accepted targets support at most 10,000.
        return 10000 if self.upper is None else self.upper


@dataclass(frozen=True)
class Reserve:
    id: str
    bands: tuple[Band, ...]
    products: tuple[Product, ...]
    partial: str = 'allow'
    release: str = 'keep'
    order: int = 0

    def band(self, day):
        return next((b for b in reversed(self.bands) if b.effective <= day), None)

    def with_band(self, band):
        by_date = {b.effective: b for b in (*self.bands, band)}
        return replace(self, bands=tuple(by_date[d] for d in sorted(by_date)))


@dataclass(frozen=True)
class Rule:
    """Relative rules compare the first product with the remaining products.

    For share, minimum is a percentage of combined long notional. For ratio,
    it is the number of long contracts per other long contract. Turnover and
    improvement are portfolio-wide, in contracts and percentage points respectively.
    """
    products: tuple[str, ...]
    minimum: int | float | None = None
    condition: str = 'always'
    threshold: float = 0
    direction: str = 'long'
    kind: str = 'quantity'
    maximum: int | float | None = None

    @property
    def required_products(self):
        if self.kind in ('turnover', 'improvement'):
            return 0
        return 1 if self.kind == 'quantity' else 2

    def valid_bound(self):
        if self.kind in ('turnover', 'max_share'):
            if self.minimum is not None or not _positive(self.maximum):
                return False
            return type(self.maximum) is int if self.kind == 'turnover' else self.maximum <= 100
        if self.maximum is not None or not _positive(self.minimum) or self.minimum <= 0:
            return False
        if self.kind == 'share':
            return .01 <= self.minimum <= 100
        if self.kind == 'improvement':
            return self.minimum >= .01
        return self.kind in ('quantity', 'ratio') and type(self.minimum) is int


@dataclass(frozen=True)
class Policy:
    reserves: tuple[Reserve, ...] = ()
    priority: str = 'off'
    sizing: str = 'manual'
    multiple: float = 1
    lower: float = .95
    upper: float = 1.05
    ceiling: bool = False
    rules: tuple[Rule, ...] = ()
    currency: str = 'EUR'
    version: int = 1
    archived: tuple[Reserve, ...] = ()
    maximum: float | None = None

    def history(self, identity):
        return self.reserve(identity) or next((r for r in self.archived if r.id == identity), None)

    def preserve_history(self, previous):
        archived = tuple(r for r in (*previous.archived, *previous.reserves) if not self.reserve(r.id))
        return replace(self, archived=archived)

    def reserve(self, identity):
        return next((r for r in self.reserves if r.id == identity), None)

    def accept(self, quantities):
        return replace(self, reserves=tuple(replace(r, products=tuple(
            replace(p, target=quantities[p.id]) if p.id in quantities else p
            for p in r.products)) for r in self.reserves))


def _positive(*values):
    return all(type(x) in (float, int) and isfinite(x) and x >= 0 for x in values)


def validate(policy):
    currency(policy.currency)
    if (type(policy.version) is not int or policy.version != 1
            or policy.priority not in ('off', 'minimum', 'target', 'proportional', 'release')
            or policy.sizing not in ('manual', 'advisory', 'dynamic')
            or not _positive(policy.lower, policy.multiple, policy.upper)
            or not policy.lower <= policy.multiple <= policy.upper
            or type(policy.ceiling) is not bool
            or policy.maximum is not None and (
                policy.ceiling or not _positive(policy.maximum) or policy.maximum < policy.multiple)):
        raise DataError('Review the planning mode and leverage range.')
    seen = set()
    products = {}
    for reserve in (*policy.reserves, *policy.archived):
        if (identifier(reserve.id) in seen or not reserve.bands or not reserve.products
                or reserve.partial not in ('allow', 'minimum', 'target')
                or reserve.release not in ('keep', 'upper', 'target')
                or type(reserve.order) is not int or reserve.order < 0):
            raise DataError('Review the strategy and cash routing settings.')
        seen.add(reserve.id)
        previous = ''
        for b in reserve.bands:
            if (iso_date(b.effective) <= previous or not _positive(b.minimum, b.target)
                    or b.minimum > b.target or b.upper is not None and (
                        not _positive(b.upper) or b.target > b.upper)):
                raise DataError('Use distinct dates and ordered collateral percentages.')
            previous = b.effective
        if reserve in policy.archived:
            continue
        for p in reserve.products:
            if (identifier(p.id) in products or not _positive(p.fee, p.margin, p.multiplier, p.mark)
                    or type(p.eligible) is not bool or not isinstance(p.position, str)
                    or type(p.listed) is not bool or (p.listed and not p.product)
                    or not isinstance(p.product, str) or not isinstance(p.expiry, str)
                    or not isinstance(p.mark_expiry, str) or (p.mark_expiry and (p.expiry or not p.listed or not p.mark))
                    or any(type(i) is not int for i in (p.lower, p.highest, p.minimum_size, p.preference))
                    or not -10000 <= p.lower <= p.highest <= 10000 or p.minimum_size < 1
                    or p.target is not None and (type(p.target) is not int or abs(p.target) > 10000)
                    or p.eligible and not p.lower <= 0 <= p.highest and
                    max(abs(p.lower), abs(p.highest)) < p.minimum_size):
                raise DataError('Review quantities, fees, margins and signed contract limits.')
            if p.product:
                identifier(p.product)
                if p.expiry or not p.listed:
                    iso_date(p.expiry)
                elif p.mark:
                    iso_date(p.mark_expiry)
                identifier(p.bucket)
                if not p.multiplier or (not p.listed and not p.mark) or not p.margin or p.position:
                    raise DataError('New products need an expiry, category, price, multiplier and initial margin.')
            products[p.id] = p
    for rule in policy.rules:
        if (rule.direction not in ('long', 'short', 'gross') or rule.condition not in ('always', '>', '>=')
                or not _positive(rule.threshold) or not rule.valid_bound()
                or (rule.kind != 'quantity' and rule.direction != 'long')
                or len(rule.products) < rule.required_products
                or (not rule.required_products and rule.products)
                or len(set(rule.products)) != len(rule.products)
                or set(rule.products) - products.keys()):
            raise DataError('Review the products, direction and minimum in each rule.')
        if rule.kind != 'quantity':
            continue
        selected = [products[i] for i in rule.products]
        if all(p.eligible for p in selected) and sum(max(
                units(p.lower, rule.direction), units(p.highest, rule.direction)) for p in selected) < rule.minimum:
            raise DataError('The group minimum exceeds the permitted quantities.')


def units(q, direction):
    return abs(q) if direction == 'gross' else max(0, q if direction == 'long' else -q)


def load_policy(directory):
    path = directory / FILE
    if not path.exists():
        return Policy(), None
    try:
        data = path.read_bytes()
        doc = json.loads(data)
        # Older policies could opt out of sizing within the leverage range.
        doc.pop('keep_in_range', None)
        def parse(items):
            return tuple(Reserve(**dict(r, bands=tuple(Band(**b) for b in r['bands']),
                                        products=tuple(Product(**p) for p in r['products']))) for r in items)
        reserves = parse(doc.pop('reserves'))
        archived = parse(doc.pop('archived', ()))
        rules = tuple(Rule(**dict(r, products=tuple(r['products']))) for r in doc.pop('rules'))
        policy = Policy(**doc, reserves=reserves, rules=rules, archived=archived)
        validate(policy)
        return policy, sha256(data).hexdigest()
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        raise DataError(f'Invalid futures policy: {error}') from error


def save_policy(directory, policy, revision):
    validate(policy)
    doc = asdict(policy)
    for rule in doc['rules']:
        del rule['maximum' if rule['maximum'] is None else 'minimum']
        if rule['kind'] == 'quantity':
            del rule['kind']  # Keep ordinary group minima readable by earlier releases.
    save_document(directory / FILE, json.dumps(doc, indent=2, allow_nan=False) + '\n', revision)
