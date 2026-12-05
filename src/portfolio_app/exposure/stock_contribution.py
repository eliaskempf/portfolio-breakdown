"""Close-to-close monetary contribution from funded shares and ETF holdings."""
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta
from math import fsum, isfinite

from portfolio_app.exposure.contribution_units import UnitBasis, unit_bases
from portfolio_app.ledger.security_history import SecurityTimeline, selected_events


MAX_WEIGHT_AGE = timedelta(days=31)


@dataclass(frozen=True)
class Weight:
    listing: str
    fraction: float


@dataclass
class Source:
    position: str
    listing: str
    # None denotes direct ownership. An empty or unknown snapshot is distinct
    # from an exhaustive snapshot that establishes zero exposure.
    weights: dict[date, tuple[Weight, ...] | None] | None = None


@dataclass(frozen=True)
class Estimate:
    amount: float
    start: date
    end: date


@dataclass(frozen=True)
class Contribution:
    direct: Estimate | None
    etf: Estimate | None
    combined: Estimate | None
    common_split: tuple[float, float] | None
    by_position: dict[str, Estimate | None]
    unit_bases: dict[str, UnitBasis] = field(default_factory=dict)


def opening_weights(source, day, stamps):
    if source.weights is None:
        return (Weight(source.listing, 1.),)
    index = bisect_right(stamps, day) - 1
    if index < 0 or day - stamps[index] > MAX_WEIGHT_AGE:
        return None
    return source.weights[stamps[index]]


def latest_interval(days, amounts):
    """Report the latest uninterrupted supported interval and its actual endpoints."""
    stop = next((i + 1 for i in reversed(range(len(amounts))) if amounts[i] is not None), 0)
    if not stop:
        return None
    start = stop - 1
    while start and amounts[start - 1] is not None:
        start -= 1
    return Estimate(fsum(amounts[start:stop]), days[start], days[stop])


def estimate_contribution(sources, books, start, end, market, *, saved_price=None):
    """Market callbacks supply as-traded opening prices and dividend-adjusted return factors in report currency."""
    days = [start + timedelta(days=n) for n in range((end - start).days + 1)]
    timeline = SecurityTimeline(books)
    from portfolio_app.performance.personal_performance import confirmed_empty_before
    resets, confirmed_starts = {}, {}
    selected = {s.position for s in sources}
    for book in books:
        if book.position_id not in selected:
            continue
        events = selected_events(book)
        resets[book.position_id] = {date.fromisoformat(e.date) for e in events
                                    if e.kind in ('opening', 'checkpoint', 'note')}
        if confirmed_empty_before(book, start.isoformat(), events=events):
            confirmed_starts[book.position_id] = date.fromisoformat(events[0].date)
    cutoff = start - MAX_WEIGHT_AGE
    owned = [s for s in sources if s.weights is None or
             any(cutoff <= day <= end and weights for day, weights in s.weights.items())]
    bases = unit_bases(owned, books, start, end, market, timeline)
    dates = {s.position: sorted(s.weights) for s in sources if s.weights is not None}
    channels = [[s for s in sources if s.weights is None], [s for s in sources if s.weights is not None]]

    def amount(source, opening, closing, balances):
        if opening < confirmed_starts.get(source.position, date.min):
            return 0.
        balance = balances.get(source.position)
        known_balance = balance and balance.boundary and not balance.has_issues and closing not in resets.get(source.position, ())
        factor = bases[source.position].factor(opening) if source.position in bases else 1.
        if known_balance and not balance.quantity and factor is not None:
            return 0.
        weights = opening_weights(source, opening, dates.get(source.position, ()))
        if weights == ():
            return 0.
        if factor is None:
            if hasattr(market, 'notes'):
                market.notes.add('Holding units could not be verified against dated split and balance evidence.')
            return None
        if weights is None or not known_balance:
            return None
        movements = []
        for weight in weights:
            change = market.change(weight.listing, opening, closing)
            if change is None:
                return None
            movements.append(weight.fraction * change)
        # Direct opening values and returns must refer to the same listing and FX marks.
        price = saved_price(source.position, opening) if saved_price and source.weights is not None and factor == 1. else None
        if price is None:
            price = market.price(source.listing, opening)
        if price is None or not isfinite(price) or price <= 0:
            return None
        return float(balance.quantity) * factor * price * fsum(movements)

    values = [[], [], []]
    by_position = {s.position: [] for s in sources}
    for opening, closing in zip(days, days[1:]):
        balances = timeline.closing_positions(selected, opening.isoformat())
        for items, amounts in zip(channels, values):
            parts = []
            for source in items:
                value = amount(source, opening, closing, balances)
                by_position[source.position].append(value)
                parts.append(value)
            amounts.append(fsum(parts) if None not in parts else None)
        direct, indirect = values[0][-1], values[1][-1]
        values[2].append(direct + indirect if direct is not None and indirect is not None else None)
    direct, indirect, combined = (latest_interval(days, amounts) for amounts in values)
    split = None
    if combined:
        first, stop = (combined.start - start).days, (combined.end - start).days
        split = tuple(fsum(channel[first:stop]) for channel in values[:2])
    return Contribution(direct, indirect, combined, split,
                        {key: latest_interval(days, amounts) for key, amounts in by_position.items()}, bases)
