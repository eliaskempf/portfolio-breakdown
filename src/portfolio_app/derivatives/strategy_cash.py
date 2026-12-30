"""One account snapshot per preview. All money in integer settlement cents."""
from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal
from math import isfinite

from portfolio_app.ledger.futures_strategy import accounting_key
from portfolio_app.derivatives.contract_margin import maintenance_total
from portfolio_app.derivatives.derivative_market import contract_product_label, product_label
from portfolio_app.derivatives.derivative_types import decimal, money
from portfolio_app.derivatives.futures_investments import attributed_cash
from portfolio_app.derivatives.planning_contracts import MissingPlanningData, resolve
from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve
from portfolio_app.portfolio.holdings import DataError


def cents(value):
    return int(money(value) * 100)


@dataclass(frozen=True)
class Leg:
    spec: Product
    name: str
    bucket: str
    quantity: int
    unit: int
    position: str = ''
    floor: int = 0
    expired: bool = False
    settlement_day: str = ''
    unavailable: str = ''

    @property
    def saved(self):
        return self.quantity if self.spec.target is None else self.spec.target


@dataclass(frozen=True)
class Pool:
    reserve: Reserve
    band: Band
    name: str
    account: tuple[str, str]
    legs: tuple[Leg, ...]
    cash: int
    equity: int


@dataclass(frozen=True)
class Account:
    cash: int
    floor: int
    other_margin: int
    pending: bool
    issue: str = ''


@dataclass(frozen=True)
class Coverage:
    gross: int
    minimum: int
    target: int
    upper: int | None
    fees: int
    margin: int
    usable: int
    matches: bool
    issue: str

    @property
    def to_minimum(self):
        return max(0, self.minimum - self.usable)

    @property
    def to_target(self):
        return max(0, self.target - self.usable)

    @property
    def excess(self):
        return max(0, self.usable - self.upper) if self.upper is not None else 0


def maintenance_buffer(pool, state, book) -> Decimal | None:
    """Cash above estimated maintenance for the held contracts, in settlement currency."""
    if pool.account in state.unknown_cash or any(leg.expired and leg.quantity for leg in pool.legs):
        return None
    held = (state.positions[leg.position] for leg in pool.legs if leg.quantity)
    required = maintenance_total(held, book)
    return None if required is None else Decimal(pool.cash) / 100 - required


def coverage(pool, quantities):
    gross = fees = margin = 0
    issue = ''
    matches = True
    for leg in pool.legs:
        p = leg.spec
        q = quantities.get(p.id, leg.quantity)
        matches &= q == leg.quantity
        gross += abs(q) * leg.unit
        fees += abs(q - leg.quantity) * cents(p.fee)
        if q or leg.quantity:
            if not leg.unit:
                raise DataError('A current price is missing for a planned contract.')
            if leg.expired:
                issue = 'Review the expiry and settlement status.'
            if not cents(p.margin) and (not leg.floor or q != leg.quantity):
                issue = 'Enter initial margin per contract before changing or releasing collateral.'
        margin += max(abs(q) * cents(p.margin), leg.floor if q else 0)
    band = pool.band
    def required(rate):
        return round(gross * decimal(rate))
    return Coverage(gross, required(band.minimum), required(band.target),
                    None if band.upper is None else required(band.upper),
                    fees, margin, pool.cash - fees, matches, issue)


def planned_releases(pools, accounts, levels, priority):
    """Apply the funding settings to the whole account for a given allocation."""
    if priority == 'off':
        return dict.fromkeys(levels, 0)
    return releases(pools, accounts, levels)


def releases(pools, accounts, levels, *, conditional=False, automate=True):
    """Allocate joint headroom once, in explicit funding order. Never spend a pending receipt."""
    available = {}
    for key, account in accounts.items():
        group = [levels[p.reserve.id] for p in pools if p.account == key]
        blocked = account.pending or account.issue or any(c.issue or (
            not conditional and not c.matches) for c in group)
        available[key] = 0 if blocked else max(0, account.cash - sum(c.fees for c in group)
            - max(account.floor, account.other_margin + sum(c.margin for c in group)))
    result = {}
    for pool in pools:
        r = pool.reserve
        c = levels[r.id]
        trigger = not automate or r.release == 'target' or r.release == 'upper' and c.excess
        # A completely closed strategy needs a separate explicit funding review.
        amount = max(0, c.usable - max(c.target, c.margin)) if trigger and c.gross else 0
        result[r.id] = min(amount, available[pool.account])
        available[pool.account] -= result[r.id]
    return result


def strategy_members(journal):
    groups = {s.planning_key: (s.name, s.members) for s in journal.active_strategies}
    owned = {i for _, ids in groups.values() for i in ids}
    groups.update({i.id: (i.name, (i.id,)) for i in journal.investments if i.id not in owned})
    return groups


def snapshot(journal, state, valued, policy, day, *, listings=None):
    groups = strategy_members(journal)
    investments = {i.id: i for i in journal.investments}
    rows = valued.set_index('position_id')
    floors = defaultdict(int)
    for m in journal.margin_requirements:
        floors[m.account_id, m.currency, m.position_id] += cents(m.initial)
    debits = defaultdict(int)
    claims = defaultdict(int)
    pending = set()
    for item in state.pending.values():
        key = item.account_id, item.currency
        pending.add(key)
        debits[key, item.position_id] += max(0, -cents(item.amount))
        claims[key, item.position_id] += cents(item.amount)
    by_member = defaultdict(list)
    by_account = defaultdict(list)
    prices = {}
    for pid, balance in state.positions.items():
        key = balance.spec.account_id, balance.contract.currency
        by_member[balance.spec.investment_id].append(pid)
        by_account[key].append(pid)
        mark = rows.loc[pid, 'mark_price'] if pid in rows.index else None
        if mark is not None and isfinite(mark) and mark > 0:
            prices[pid] = cents(balance.contract.multiplier * decimal(mark))
            pnl = cents(balance.unsettled_pnl(mark)) if balance.quantity else 0
            debits[key, pid] += max(0, -pnl)
            claims[key, pid] += pnl

    pools = []
    selected = set()
    allocations = {}
    planned = set()
    for r in sorted(policy.reserves, key=lambda x: x.order):
        band = r.band(day)
        if r.id not in groups:
            raise DataError('Strategy membership changed. Review the futures targets.')
        if not band:
            continue
        name, members = groups[r.id]
        first = investments[members[0]]
        key = first.account_id, first.currency
        if key not in allocations:
            allocations[key] = attributed_cash(journal, state, *key)
        if {p.id for p in r.products if not p.product} != set(members):
            raise DataError('Strategy membership changed. Review the futures targets.')
        cash = equity = cents(allocations[key][accounting_key(journal, r.id)])
        legs = []
        for p in r.products:
            if p.product:
                listing = (listings or {}).get(p.product)
                try:
                    p, settlement_day = resolve(p, key[1], day, listing)
                except MissingPlanningData as error:
                    if p.target or (p.eligible and not p.lower <= 0 <= p.highest):
                        raise
                    # An optional, unopened product with no evidence cannot contribute
                    # to a plan. Keep its ID for group rules and never save a forced zero.
                    legs.append(Leg(replace(p, eligible=False), product_label(p.product), p.bucket,
                                    0, 0, unavailable=str(error)))
                    continue
                if (key, p.product, p.expiry) in planned:
                    raise DataError('Select each planned expiry only once.')
                planned.add((key, p.product, p.expiry))
                if any(state.positions[i].contract.product == p.product and
                       state.positions[i].contract.expiry == p.expiry for i in by_account[key]):
                    raise DataError('A planned product now exists in the account. Review the futures targets.')
                legs.append(Leg(p, f'{product_label(p.product, listed=p.listed)} · {p.expiry}', p.bucket, 0,
                                cents(decimal(p.mark) * decimal(p.multiplier)), expired=p.expiry <= day,
                                settlement_day=settlement_day))
                continue
            ids = by_member[p.id]
            for pid in ids:
                cash -= debits[key, pid]
                equity += claims[key, pid]
            active = [i for i in ids if state.positions[i].quantity]
            if len(active) > 1 and p.position not in active:
                raise DataError('Select the adjustable expiry for each product with overlapping contracts.')
            chosen = (active[0] if len(active) == 1 else p.position if p.position in ids else
                      max(ids, key=lambda i: state.positions[i].contract.expiry))
            for pid in dict.fromkeys([chosen, *active]):
                selected.add(pid)
                b = state.positions[pid]
                spec = p if pid == chosen else Product(pid, margin=p.margin)
                legs.append(Leg(spec, f'{contract_product_label(b.contract)} · {b.contract.expiry}', b.spec.bucket_id,
                                b.quantity, prices.get(pid, 0), pid, floors[*key, pid],
                                (b.contract.last_trade_date or b.contract.expiry) < day))
        pools.append(Pool(r, band, name, key, tuple(legs), cash, equity))

    accounts = {}
    for key, attributed in allocations.items():
        cash = cents(state.cash.get(key, 0))
        issue = ''
        if key in state.unknown_cash or cash < sum(cents(a) for a in attributed.values()):
            issue = 'Verify posted cash and strategy allocations.'
        other = 0
        for pid in by_account[key]:
            if state.positions[pid].quantity:
                if pid not in prices:
                    issue = 'Every open contract needs a current mark.'
                if pid not in selected:
                    other += floors[*key, pid]
                    if not floors[*key, pid]:
                        issue = 'Record margin for other open positions in the account.'
        pledged = sum(cents(r.amount) for r in state.reservations.values()
                      if (r.account_id, r.currency) == key and not r.holding_id)
        cash -= sum(v for (group, _), v in debits.items() if group == key)
        if any(value < 0 for value in attributed.values()):
            issue = 'Verify posted cash and strategy allocations.'
        accounts[key] = Account(cash, max(pledged, floors[*key, '']), other, key in pending, issue)
    return tuple(pools), accounts
