"""Reconcile the units in an applied balance with a listing's as-traded close."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import date, timedelta
from math import isclose

from portfolio_app.ledger.security_history import affected_positions, selected_events


@dataclass(frozen=True)
class UnitBasis:
    days: tuple
    factors: tuple

    def factor(self, day):
        index = bisect_right(self.days, day) - 1
        return self.factors[index] if index >= 0 else 1.


def _basis(position, anchor, end, boundaries, movements, posted, evidence, timeline):
    # Mark changes only on corporate actions, balance resets and uncovered dates.
    if evidence is None:
        first, last, market, gaps = end + timedelta(days=1), date.min, {}, set()
    else:
        first, last, market, gaps = evidence
    actions = sorted(day for day in posted.keys() | market.keys() if anchor <= day <= end)
    moves = sorted(movements | boundaries | gaps)
    # Multiple unmatched actions with no trades between them do not identify
    # which effective date corresponds to which posting.
    unmatched = {}
    for day in actions:
        if not isclose(market.get(day, 1.), posted.get(day, 1.), rel_tol=1e-10):
            segment = bisect_left(moves, day)
            unmatched[segment] = unmatched.get(segment, 0) + 1
    factors = {}
    i = 0
    while i < len(actions):
        day = actions[i]
        provider = market.get(day, 1.)
        ledger = posted.get(day, 1.)
        i += 1
        if day in posted and (day in boundaries or day in movements):
            factors[day] = None  # The execution or snapshot could use either unit basis.
            continue
        if day in boundaries or isclose(provider, ledger, rel_tol=1e-10):
            continue
        before = timeline.closing_positions((position,), str(day - timedelta(days=1))).get(position)
        if not (before and before.quantity) and ledger == 1.:
            continue  # First purchase on or after the ex-date uses the new units.
        if i < len(actions):
            other = actions[i]
            provider_next, ledger_next = market.get(other, 1.), posted.get(other, 1.)
            index = bisect_left(moves, day)
            uninterrupted = (index == len(moves) or moves[index] > other) and unmatched[index] == 2
            if (uninterrupted and ((provider == 1. and ledger_next == 1.)
                                   or (ledger == 1. and provider_next == 1.))
                    and isclose(provider * provider_next, ledger * ledger_next, rel_tol=1e-10)):
                # The same action appears on different dates, with no change in ownership.
                factors[day] = provider / ledger
                factors[other] = 1.
                i += 1
                continue
        factors[day] = None

    # A mismatch persists until an authoritative closing balance establishes a
    # fresh unit basis. A later trade using the disputed units cannot fix it.
    days = set(factors) | boundaries | gaps | {anchor}
    if anchor < first or last < end:
        days.add(max(anchor, last + timedelta(days=1)))
        for day in boundaries | movements | {anchor}:
            following = day + timedelta(days=1)
            if day < first or day > last:
                days.add(day)
            if following < first or following > last:
                days.add(following)
    valid = True
    result = {}
    for day in sorted(d for d in days if anchor <= d <= end):
        if day in boundaries:
            valid = True  # Applied closing quantity is an independent unit anchor on this date.
        elif day < first or day > last or day in gaps:
            before = timeline.closing_positions((position,), str(day - timedelta(days=1))).get(position)
            if before and before.quantity:
                valid = False
        if factors.get(day, 1.) is None:
            valid = False
        result[day] = factors.get(day, 1.) if valid else None
    return UnitBasis(tuple(result), tuple(result.values()))


def unit_bases(sources, books, start, end, market, timeline):
    """Check only owned listings. Adjusted constituent returns already handle constituent splits."""
    selected = {s.position: s for s in sources}
    if not selected:
        return {}
    boundaries = {key: set() for key in selected}
    movements = {key: set() for key in selected}
    posted = {key: {} for key in selected}
    for book in books:
        for event in selected_events(book):
            if not event.date or event.date > str(end):
                continue
            affected = affected_positions(book, event) & selected.keys()
            if not affected:
                continue
            day = date.fromisoformat(event.date)
            for key in affected:
                if key == book.position_id and event.kind in ('opening', 'checkpoint'):
                    boundaries[key].add(day)
                elif key == book.position_id and event.kind == 'split':
                    posted[key][day] = posted[key].get(day, 1.) * float(event.quantity)
                elif event.kind not in ('distribution', 'fee', 'tax', 'cost', 'note') or event.asset_charges:
                    movements[key].add(day)

    anchors, listing_starts = {}, {}
    for key, source in selected.items():
        marks = boundaries[key]
        if not marks:
            continue
        anchor = max((d for d in marks if d <= start), default=min(marks))
        balance = timeline.closing_positions((key,), str(anchor)).get(key)
        if not (balance and balance.quantity):
            anchor = min((d for d in movements[key] | marks if d > anchor), default=None)
        if anchor is not None:
            anchors[key] = anchor
            listing_starts[source.listing] = min(anchor, listing_starts.get(source.listing, end))

    split_lookup = getattr(market, 'unit_splits', None)
    # Missing action evidence is distinct from a verified empty schedule.
    evidence = {ticker: split_lookup(ticker, day, end) if split_lookup else None
                for ticker, day in listing_starts.items()}
    return {key: _basis(key, anchor, end, boundaries[key], movements[key], posted[key],
                        evidence[selected[key].listing], timeline) for key, anchor in anchors.items()}
