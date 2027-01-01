"""Filter futures quantities before pricing and funding combinations."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from decimal import Decimal
from itertools import product

from portfolio_app.derivatives.strategy_cash import cents
from portfolio_app.derivatives.strategy_policy import Rule, units


@dataclass(frozen=True)
class Minimum:
    weights: dict[str, int]
    direction: str
    minimum: int
    rule: Rule
    origins: dict[str, int] | None = None

    def accepts(self, quantities):
        return all(k in quantities for k in self.weights) and sum(
            w * units(quantities[k] - (self.origins[k] if self.origins else 0), self.direction) for k, w in self.weights.items()
        ) >= self.minimum


def active_rules(rules, trigger):
    for rule in rules:
        if rule.condition == '>' and trigger <= cents(rule.threshold):
            continue
        if rule.condition == '>=' and trigger < cents(rule.threshold):
            continue
        yield rule


def quantity_limits(rules, notionals, holdings):
    for rule in rules:
        if rule.kind == 'improvement':
            continue  # Requires final funded leverage.
        if rule.kind == 'turnover':
            yield Minimum(dict.fromkeys(holdings, -1), 'gross', -rule.maximum, rule, holdings)
            continue
        if rule.kind == 'quantity':
            yield Minimum(dict.fromkeys(rule.products, 1), rule.direction, rule.minimum, rule)
            continue
        primary, *others = rule.products
        if rule.kind == 'ratio':
            yield Minimum({primary: 1, **dict.fromkeys(others, -rule.minimum)}, 'long', 0, rule)
            continue

        # Integer cross multiplication preserves equality at fractional percentages.
        # An empty group meets a cap but cannot meet a positive minimum.
        if rule.kind == 'share':
            yield Minimum({primary: notionals.get(primary, 0)}, 'long', 1, rule)
        percent = rule.minimum if rule.kind == 'share' else rule.maximum
        numerator, denominator = Decimal(str(percent)).as_integer_ratio()
        weights = {k: -numerator * notionals.get(k, 0) for k in others}
        weights[primary] = (100 * denominator - numerator) * notionals.get(primary, 0)
        if rule.kind == 'max_share':
            weights = {k: -w for k, w in weights.items()}
        yield Minimum(weights, 'long', 0, rule)


def _allowed(values, terms, slack):
    """Project the remaining requirements onto one ascending signed range."""
    start, stop, absolute = 0, len(values), 0
    for i, weight, direction, best, origin in terms:
        needed = best - slack[i]
        if weight < 0:
            # Turnover bounds the change in either direction around the holding.
            cap = needed // weight
            if direction == 'gross':
                start = bisect_left(values, origin - cap, start, stop)
            stop = bisect_right(values, origin + cap, start, stop)
            continue
        if needed <= 0:
            continue
        count = (needed + weight - 1) // weight
        if direction == 'long':
            start = bisect_left(values, count, start, stop)
        elif direction == 'short':
            stop = bisect_right(values, -count, start, stop)
        else:
            absolute = max(absolute, count)
    for index in range(start, stop):
        if abs(values[index]) >= absolute:
            yield values[index]


def combinations(ranges, limits, expired):
    """Prune a branch if even the best remaining quantities cannot meet a limit."""
    if not limits:
        yield from product(*ranges.values())
        return
    if not all(ranges.values()):
        return
    terms = {}
    slack = []
    for i, limit in enumerate(limits):
        surplus = -limit.minimum
        for key, weight in limit.weights.items():
            if key not in ranges:
                return
            values = ranges[key]
            origin = 0
            if limit.origins:
                # The closest allowed quantity can be inside the range or across
                # a minimum-size gap. A fixed target may consume budget up front.
                origin = limit.origins[key]
                pos = bisect_left(values, origin)
                best = -min(abs(q - origin) for q in values[max(0, pos-1):pos+1])
            else:
                best = max(weight * units(q, limit.direction) for q in (values[0], values[-1]))
            surplus += best
            terms.setdefault(key, []).append((i, weight, limit.direction, best, origin))
        if surplus < 0:
            return
        slack.append(surplus)

    # Defer the unconstrained Cartesian product until all relevant legs pass.
    # Preserve the original tuple order for ranking and deterministic ties.
    domains = list(ranges.values())
    keys = list(ranges)
    indices = sorted((i for i, k in enumerate(keys) if k in terms), key=lambda i: len(domains[i]))
    other = [i for i, k in enumerate(keys) if k not in terms]
    remaining = [tuple(domains[i]) for i in other]
    current = [0] * len(keys)

    def visit(depth):
        if depth == len(indices):
            for rest in product(*remaining):
                for index, value in zip(other, rest):
                    current[index] = value
                yield tuple(current)
            return
        index = indices[depth]
        costs = terms[keys[index]]
        for q in _allowed(domains[index], costs, slack):
            if expired():
                return
            current[index] = q
            for i, weight, direction, best, origin in costs:
                slack[i] -= best - weight * units(q - origin, direction)
            yield from visit(depth + 1)
            for i, weight, direction, best, origin in costs:
                slack[i] += best - weight * units(q - origin, direction)

    yield from visit(0)
