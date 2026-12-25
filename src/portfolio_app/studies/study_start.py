"""Read-only inputs for a single-contract study of a selected allocation."""
from dataclasses import dataclass
from datetime import date
from math import isfinite

from portfolio_app.derivatives.strategy_cash import strategy_members
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.studies.collateral_stress import stress


@dataclass(frozen=True)
class StudyStart:
    positions: tuple[dict, ...]
    cash: float | None
    issue: str = ''


def study_groups(journal, state):
    groups = strategy_members(journal)
    by_member = {member: key for key, (_, members) in groups.items() for member in members}
    names = {a.id: a.name for a in journal.accounts}
    result = {}
    for item in state.positions.values():
        if not item.quantity:
            continue
        key = by_member.get(item.spec.investment_id)
        if key is not None:
            label = groups[key][0]
        else:
            key = ('contract', item.spec.id)
            label = f'{item.contract.product} · {item.contract.expiry}'
        result.setdefault(key, (f'{label} · {names[item.spec.account_id]}', []))[1].append(item)
    return result


def study_start(journal, state, valued, identity, holdings, reserve=None, book=None):
    """Only allocated cash is attributable. Account floors and pledges are not additive."""
    rows = {r.position_id: r for r in valued.itertuples()}
    marks = {}
    positions = []
    products = {p.id: p for p in reserve.products if not p.product} if reserve else {}
    band = reserve.band(date.today().isoformat()) if reserve else None
    for item in holdings:
        pid, spec = item.spec.id, item.contract
        row = rows.get(pid)
        mark = getattr(row, 'mark_price', None)
        if mark is not None and isfinite(mark) and mark > 0:
            marks[pid] = float(mark)
        product = products.get(item.spec.investment_id)
        record = dict(id=pid, name=f'{spec.product} · {spec.expiry}', contract=spec,
                      quantity=item.quantity, last_price=marks.get(pid), band=band,
                      fx=getattr(row, 'current_fx_rate', None), fee=product.fee if product else 0.)
        # Position requirements are totals. Never apportion an account snapshot.
        requirements = [m for m in journal.margin_requirements if m.position_id == pid
                        and m.currency == spec.currency and m.as_of <= date.today().isoformat()]
        if requirements:
            record.update(initial_margin=float(sum(m.initial for m in requirements)/abs(item.quantity)),
                          maintenance_margin=float(sum(m.maintenance for m in requirements)/abs(item.quantity)),
                          margin_date=min(m.as_of for m in requirements))
        elif book and (pair := book.lookup(spec, item.quantity)):
            record.update(initial_margin=float(pair.initial), maintenance_margin=float(pair.maintenance),
                          estimate=book.observed)
        elif product and product.margin:
            record.update(initial_margin=float(product.margin), planned=True)
        positions.append(record)
    cash = None
    issue = ''
    if holdings[0].spec.investment_id:
        try:
            cash = float(stress(journal, state, identity, marks, 0).baseline)
        except DataError as exc:
            issue = str(exc)
    if len(positions) == 1:
        positions[0]['broker'] = cash
    return StudyStart(tuple(positions), cash, issue)
