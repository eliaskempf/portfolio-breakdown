"""Since-first-purchase estimates for the currently selected exposure sources."""
from dataclasses import dataclass, replace
from datetime import date
from math import fsum

from portfolio_app.exposure.stock_contribution import Estimate, estimate_contribution, opening_weights
from portfolio_app.ledger.security_history import selected_events


@dataclass(frozen=True)
class Lifetime:
    gain: Estimate | None
    cost: float | None
    reason: str = ''
    covered_period: Estimate | None = None

    @property
    def return_on_cost(self):
        if self.gain is not None and self.cost is not None and self.cost > 0:
            return self.gain.amount / self.cost
        return None


def total_lifetime(results, end):
    if not results or any(r.gain is None for r in results):
        return Lifetime(None, None)
    gain = Estimate(fsum(r.gain.amount for r in results), min(r.gain.start for r in results), end)
    cost = None if any(r.cost is None for r in results) else fsum(r.cost for r in results)
    return Lifetime(gain, cost)


def _purchase_history_issue(events):
    if not events or events[0].kind not in ('opening', 'checkpoint') or events[0].quantity:
        return 'Needs a zero opening balance and dated purchases.'
    allowed = {'buy', 'sell', 'distribution', 'split', 'fee', 'tax', 'cost'}
    if any(e.kind not in allowed or e.asset_charges for e in events[1:]):
        return 'An inventory change or balance reset interrupts purchase history.'
    return ''


def _from_purchases(source, events, end, daily, market, basis):
    buys = [e for e in events if e.kind == 'buy']
    if not buys:
        return Lifetime(Estimate(0., date.fromisoformat(events[0].date), end), 0.)
    start = date.fromisoformat(buys[0].date)
    if start < end and (daily is None or daily.start > start or daily.end != end):
        if source.weights and start < min(source.weights):
            return Lifetime(None, None, 'Saved ETF holdings start after the first purchase.')
        if basis and (basis.factor(start) is None or
                      any(start <= d < end and value is None for d, value in zip(basis.days, basis.factors))):
            return Lifetime(None, None, 'Holding units could not be verified against dated split and balance evidence.')
        return Lifetime(None, None, 'Daily exposure or market history has a gap since purchase.')
    adjustments = []
    costs = []
    stamps = sorted(source.weights or ())
    splits = {e.date for e in events if e.kind == 'split'}
    for event in events:
        direct = source.weights is None
        if event.kind != 'buy' and not (direct and event.kind == 'sell'):
            continue
        day = date.fromisoformat(event.date)
        weight = opening_weights(source, day, stamps)
        fraction = None if weight is None else fsum(w.fraction for w in weight)
        gross = event.gross
        fx = market.fx(event.currency, day) if gross is not None else None
        paid = float(gross) * fx if fx is not None else None
        if event.kind == 'buy':
            cost = 0. if fraction == 0 else None
            if fraction is not None and paid is not None:
                cost = paid * fraction
            costs.append(cost)
        if direct:
            close = market.price(source.listing, day)
            if close is None or paid is None or event.date in splits or (basis and basis.factor(day) != 1.):
                return Lifetime(None, None, 'Needs comparable trade amounts, FX and closes for every direct trade.')
            difference = float(event.quantity) * close - paid
            adjustments.append(difference if event.kind == 'buy' else -difference)
    gain = Estimate(fsum([daily.amount if start < end else 0., *adjustments]), start, end)
    cost = None if None in costs else fsum(costs)
    return Lifetime(gain, cost, 'Purchase cost, FX or purchase-date weight is missing.' if cost is None else '')


def since_first_purchase(sources, books, end, market, *, saved_price=None):
    """Use one daily replay. Each source needs coverage from its own first buy."""
    from portfolio_app.performance.personal_performance import confirmed_empty_before
    stamp = end.isoformat()
    events, before_inception = {}, set()
    for book in books:
        if book.active:
            records = selected_events(book)
            events[book.position_id] = tuple(e for e in records if e.date <= stamp)
            if confirmed_empty_before(book, stamp, events=records):
                before_inception.add(book.position_id)
    # Incoming movements may belong to another book's record.
    affected = {e.other_position_id for records in events.values() for e in records if e.kind in ('transfer', 'swap')}
    affected.update(c.position_id for records in events.values() for e in records for c in e.asset_charges)
    results = {}
    replay = []
    starts = {}
    for source in sources:
        if source.position in before_inception and source.position not in affected:
            results[source.position] = Lifetime(Estimate(0., end, end), 0.)
            continue
        records = events.get(source.position, ())
        issue = _purchase_history_issue(records)
        if source.position in affected:
            issue = 'Transferred inventory interrupts purchase history.'
        if issue:
            results[source.position] = Lifetime(None, None, issue)
            if source.weights is None or not records:
                continue
            first = records[0].date
        else:
            first = next((e.date for e in records if e.kind == 'buy'), stamp)
        starts[source.position] = date.fromisoformat(first)
        replay.append(source)
    if replay:
        daily = estimate_contribution(replay, books, min(starts.values()), end, market, saved_price=saved_price)
        for source in replay:
            position = source.position
            period = daily.by_position[position]
            if position not in results:
                results[position] = _from_purchases(source, events[position], end, period,
                                                    market, daily.unit_bases.get(position))
            if source.weights is not None and results[position].gain is None and period and period.end > starts[position]:
                results[position] = replace(results[position], covered_period=period)
    return results
