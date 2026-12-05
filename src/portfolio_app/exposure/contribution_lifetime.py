"""Since-first-purchase estimates for the currently selected exposure sources."""
from dataclasses import dataclass
from datetime import date
from math import fsum

from portfolio_app.exposure.stock_contribution import Estimate, estimate_contribution, opening_weights
from portfolio_app.ledger.security_history import selected_events


@dataclass(frozen=True)
class Lifetime:
    gain: Estimate | None
    cost: float | None
    reason: str = ''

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


def _from_purchases(source, events, end, daily, market, saved_price):
    buys = [e for e in events if e.kind == 'buy']
    if not buys:
        return Lifetime(Estimate(0., date.fromisoformat(events[0].date), end), 0.)
    start = date.fromisoformat(buys[0].date)
    if start < end and (daily is None or daily.start > start or daily.end != end):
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
            close = saved_price(source.position, day) if saved_price else None
            if close is None:
                close = market.price(source.listing, day)
            if close is None or paid is None or event.date in splits:
                return Lifetime(None, None, 'Needs comparable trade amounts, FX and closes for every direct trade.')
            difference = float(event.quantity) * close - paid
            adjustments.append(difference if event.kind == 'buy' else -difference)
    gain = Estimate(fsum([daily.amount if start < end else 0., *adjustments]), start, end)
    cost = None if None in costs else fsum(costs)
    return Lifetime(gain, cost, 'Purchase cost, FX or purchase-date weight is missing.' if cost is None else '')


def since_first_purchase(sources, books, end, market, *, saved_price=None):
    """Use one daily replay. Each source needs coverage from its own first buy."""
    events = {book.position_id: tuple(e for e in selected_events(book) if e.date <= end.isoformat())
              for book in books if book.active}
    # Incoming movements may belong to another book's record.
    affected = {e.other_position_id for records in events.values() for e in records if e.kind in ('transfer', 'swap')}
    affected.update(c.position_id for records in events.values() for e in records for c in e.asset_charges)
    results = {}
    eligible = []
    for source in sources:
        records = events.get(source.position, ())
        issue = _purchase_history_issue(records)
        if source.position in affected:
            issue = 'Transferred inventory interrupts purchase history.'
        if issue:
            results[source.position] = Lifetime(None, None, issue)
        else:
            eligible.append(source)
    if eligible:
        start = min((date.fromisoformat(e.date) for s in eligible for e in events[s.position] if e.kind == 'buy'),
                    default=end)
        daily = estimate_contribution(eligible, books, start, end, market, saved_price=saved_price).by_position
        for source in eligible:
            position = source.position
            results[position] = _from_purchases(source, events[position], end, daily[position], market, saved_price)
    return results
