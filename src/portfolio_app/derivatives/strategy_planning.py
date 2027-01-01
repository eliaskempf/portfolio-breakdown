"""Whole-portfolio futures proposals against a frozen evidence snapshot."""
from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal
from math import ceil, floor, inf, nextafter, prod
from time import monotonic

from portfolio_app.derivatives.strategy_cash import cents, coverage, planned_releases
from portfolio_app.derivatives.strategy_policy import validate
from portfolio_app.derivatives.strategy_rules import active_rules, combinations, quantity_limits
from portfolio_app.exposure.exposure_targets import leaf_composition
from portfolio_app.exposure.mixed_exposure_targets import source_target_key
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.rebalancing import PlanMessage
from portfolio_app.portfolio.reserve_planning import FundingShortfall, Purchases, route_cash


@dataclass(frozen=True)
class CollateralShortfall:
    strategy_id: str
    minimum_gap: int
    margin_gap: int


@dataclass(frozen=True)
class Plan:
    quantities: dict
    levels: dict
    additions: dict
    released: dict
    rejected: dict[str, FundingShortfall]
    purchases: Purchases
    remainder: int
    fees: int
    equity: int
    exposure: int
    reserve: int
    issues: tuple[str | CollateralShortfall, ...]
    score: tuple
    # Carry the unchanged portfolio comparison through purchase/collateral edits.
    maximum_gap: float | None = None

    @property
    def allocated(self):
        """Gross destinations in cents, including amounts funded by releases."""
        return sum(self.purchases.amounts.values()) + sum(self.additions.values())

    @property
    def multiple(self):
        return self.exposure / self.equity

    @property
    def trades(self):
        """One order per futures leg whose quantity changes."""
        return self.score[4]


@dataclass(frozen=True)
class Comparison:
    saved: Plan
    ideal: Plan | None
    recommendation: Plan | None
    fewest_trades: Plan | None
    lowest_collateral: Plan | None
    trigger: int
    complete: bool
    baseline: int
    alternatives_complete: bool = True


@dataclass(frozen=True)
class _AdvisoryCandidate:
    score: tuple
    quantities: tuple
    outside: bool
    trades: int
    reserve: int


class Planner:
    def __init__(self, policy, pools, accounts, result, ordinary, amount, targets=None):
        validate(policy)
        if not pools:
            raise DataError('Review the effective date and strategy membership.')
        if (result is None or not result.denominator or not result.exposure_complete
                or result.reporting_currency != policy.currency or any(p.account[1] != policy.currency for p in pools)):
            raise DataError('Use complete valuations and the same currency for planning, reporting and settlement.')
        if type(amount) is not int or amount < 0:
            raise DataError('Enter a nonnegative contribution.')
        self.policy, self.pools, self.accounts = policy, pools, accounts
        self.legs = [leg for p in pools for leg in p.legs]
        self.saved = {leg.spec.id: leg.saved for leg in self.legs}
        self.ordinary, self.amount = ordinary, amount
        self.equity = cents(result.denominator) + (0 if ordinary.source else amount)
        self.preferred = targets.multiple if targets else policy.multiple
        self.maximum = self.preferred if policy.ceiling else policy.maximum
        if self.maximum is not None and self.maximum < self.preferred:
            raise DataError('The exposure target exceeds the hard maximum. Review portfolio leverage.')
        if not policy.lower <= self.preferred <= policy.upper and policy.sizing != 'manual':
            raise DataError('The exposure target is outside your leverage range. Review portfolio leverage.')
        allocation = ordinary.allocation
        self.protected = set().union(*(allocation.descendants(b.id) for b in getattr(allocation, "buckets", ()) if b.sell_protected))
        self.weights = leaf_composition(targets, allocation) if targets and targets.policy == 'composition' else {}
        self.overlay = targets.overlay_bucket if targets and targets.policy == 'overlay_only' else ''
        field = targets.field if targets else 'market_exposure_reporting'
        def cell(bucket, pid):
            if targets and targets.weights == 'mixed':
                return source_target_key(targets, bucket, pid)
            return bucket
        self.base = defaultdict(int)
        if targets:
            for leg in self.legs:
                if leg.bucket not in allocation.descendants():
                    raise DataError('Assign planned products to current exposure categories.')
        self.ordinary_cells = {}
        self.factors = {}
        self.cells = {leg.spec.id: cell(leg.bucket, leg.spec.id) for leg in self.legs}
        selected = {leg.position for leg in self.legs if leg.position}
        grouped = result.exposures.groupby(['source_position_id', 'bucket_id'])[field].sum()
        values = ordinary.rows.set_index('position_id').current_value_reporting.to_dict()
        for (pid, bucket), value in grouped.items():
            if pid in selected:
                continue
            key = cell(bucket, pid)
            self.base[key] += cents(value)
            if pid in values and values[pid]:
                self.ordinary_cells[pid] = key
                self.factors[pid] = value / values[pid]
        self.notionals = {leg.spec.id: leg.unit for leg in self.legs}
        self.current = {leg.spec.id: leg.quantity for leg in self.legs}
        self.trigger = 0
        self.held = {p.reserve.id: coverage(p, {}) for p in self.pools}

    @property
    def trigger(self):
        return self._trigger

    @trigger.setter
    def trigger(self, value):
        self._trigger = value
        rules = tuple(active_rules(self.policy.rules, value))
        self.limits = tuple(quantity_limits(rules, self.notionals, self.current))
        self.improvement = max((r.minimum for r in rules if r.kind == 'improvement'), default=0)
        self._unchanged = None
        self.maximum_gap = None

    def _violations(self, quantities):
        for limit in self.limits:
            if not limit.accepts(quantities):
                yield limit.rule

    def _rules(self, quantities):
        return not any(self._violations(quantities))

    def _rule_issue(self, rule):
        if rule.kind == 'quantity':
            return 'The contract quantities do not meet the active rules.'
        if rule.kind == 'turnover':
            return PlanMessage('Advanced rules limit total contracts traded to {count}, counting buys and sells.',
                               count=rule.maximum)
        names = {leg.spec.id: leg.name for leg in self.legs}
        if not names.keys() >= set(rule.products):
            return 'The contract quantities do not meet the active rules.'
        primary, *others = (names[k] for k in rule.products)
        if rule.kind == 'max_share':
            return PlanMessage('Advanced rules cap {product} at {share:g}% of long exposure across {group}.',
                               product=primary, share=rule.maximum, group=', '.join([primary, *others]))
        if rule.kind == 'share':
            return PlanMessage('Advanced rules require {product} to hold at least {share:g}% of long exposure across {group}.',
                               product=primary, share=rule.minimum, group=', '.join([primary, *others]))
        return PlanMessage('Advanced rules require at least {count} long contracts in {product} per long contract in {others}.',
                           count=rule.minimum, product=primary, others=', '.join(others))

    def _checks(self, levels, additions, released, quantities):
        issues = [self._rule_issue(r) for r in dict.fromkeys(self._violations(quantities))]
        for leg in self.legs:
            q = quantities[leg.spec.id]
            if leg.bucket in self.protected and q < leg.quantity:
                issues.append('A protected category prevents this sale.')
            if leg.spec.eligible and (not leg.spec.lower <= q <= leg.spec.highest or
                                      0 < abs(q) < leg.spec.minimum_size):
                issues.append('A quantity is outside the product limits.')
        for key, account in self.accounts.items():
            if account.issue:
                issues.append(account.issue)
            balance = account.cash
            margin = account.other_margin
            interim = account.other_margin
            for pool in self.pools:
                if pool.account != key:
                    continue
                i = pool.reserve.id
                c = levels[i]
                if c.issue:
                    issues.append(c.issue)
                if account.pending and not c.matches:
                    issues.append('Wait for pending payments before changing contracts.')
                available = c.usable + additions[i] - released[i]
                if available < max(c.minimum, c.margin):
                    issues.append(CollateralShortfall(i, max(0, c.minimum - available), max(0, c.margin - available)))
                balance += additions[i] - released[i] - c.fees
                margin += c.margin
                interim += self.held[i].margin
            if balance < max(margin, interim, account.floor):
                issues.append('The account balance cannot cover margin, reservations and charges.')
        return issues

    def evaluate(self, quantities, *, fixed=None, manual=None):
        if fixed is None and manual is None and self._unchanged is not None and quantities == self.current:
            return self._unchanged
        policy = self.policy
        levels = {p.reserve.id: coverage(p, quantities) for p in self.pools}
        released = planned_releases(self.pools, self.accounts, levels, policy.priority)
        fees = sum(c.fees for c in levels.values())
        equity = self.equity - fees
        if equity <= 0:
            raise DataError('Fees would exhaust portfolio equity.')
        # Broker initial margin and the policy cover the same cash. Only
        # the stricter floor consumes the ordinary contribution budget.
        routing = {i: replace(c, minimum=max(c.minimum, c.margin), target=max(c.target, c.margin))
                   for i, c in levels.items()}
        reserve = sum(c.target for c in routing.values())
        investable = max(0, equity - reserve)
        gaps = self.ordinary.deficits(investable)
        cash = self.amount + sum(released.values())
        added, rejected = route_cash(self.pools, routing, policy.priority, cash, sum(gaps.values()))
        budget = cash - sum(added.values())
        proportional = policy.priority in ('minimum', 'proportional')
        buys = fixed if fixed is not None else self.ordinary.buy(budget, investable, proportional, equity)
        if fixed is None and budget > sum(buys.amounts.values()) and proportional:
            added, rejected = route_cash(self.pools, routing, policy.priority, cash, sum(buys.amounts.values()))
            budget = cash - sum(added.values())
            buys = self.ordinary.buy(budget, investable, proportional, equity)
        if manual is not None:
            buys = self.ordinary.manual(budget, manual, equity)
        # Advisory first ranks with estimated purchases. Apply the improvement
        # test only when actual funding and its corresponding purchases are known.
        return self._priced(quantities, levels, added, released, rejected, buys, budget, fees, equity, reserve,
                            self.maximum_gap if fixed is None else None)

    def with_collateral(self, plan, overrides, *, draft=None):
        """Review one or more proposed top-ups in cents against the original funded plan."""
        if any(not plan.additions.get(key) or type(value) is not int or value < 0
               for key, value in overrides.items()):
            raise DataError('The plan changed. Calculate it again.')
        additions = {**plan.additions, **overrides}
        budget = self.amount + sum(plan.released.values()) - sum(additions.values())
        if budget < (sum(draft.held_cash.values()) if draft else 0):
            raise DataError('The collateral contribution exceeds the available budget.')
        restrictions = draft if draft and (draft.exclusions or draft.skipped_positions or
                                           draft.held_cash or draft.category_rules) else None
        if not overrides and not restrictions:
            return plan
        buys = self.ordinary.buy(budget, max(0, plan.equity - plan.reserve),
                                 self.policy.priority in ('minimum', 'proportional'), plan.equity,
                                 restrictions=restrictions)
        return self._priced(plan.quantities, plan.levels, additions, plan.released, plan.rejected,
                            buys, budget, plan.fees, plan.equity, plan.reserve, plan.maximum_gap)

    def with_purchase_draft(self, plan, draft, problems):
        """Reprice a reviewed split without rerouting its collateral or resizing contracts."""
        budget = sum(plan.purchases.amounts.values()) + plan.remainder
        if draft.cents != budget or draft.root or draft.cents < sum(draft.purchases().values()):
            raise DataError('The plan changed. Calculate it again.')
        return self._priced(plan.quantities, plan.levels, plan.additions, plan.released, plan.rejected,
                            Purchases.from_draft(draft, problems), budget, plan.fees, plan.equity, plan.reserve, plan.maximum_gap)

    def _priced(self, quantities, levels, added, released, rejected, buys, budget, fees, equity, reserve,
                maximum_gap):
        policy = self.policy
        investable = max(0, equity - reserve)
        issues = self._checks(levels, added, released, quantities)
        cells = self.base.copy()
        for pid, amount in buys.amounts.items():
            if pid not in self.factors:
                issues.append('Exposure per unit is unknown for a proposed purchase.')
            else:
                cells[self.ordinary_cells[pid]] += round(amount * self.factors[pid])
        turnover = preference = changes = 0
        overlay_error = 0
        for leg in self.legs:
            k = leg.spec.id
            q = quantities[k]
            cells[self.cells[k]] += q * leg.unit
            if self.overlay and leg.bucket != self.overlay:
                overlay_error += abs(q) * leg.unit
            changes += q != leg.quantity
            turnover += abs(q - leg.quantity) * leg.unit
            preference += abs(q) * leg.spec.preference
        total = sum(cells.values())
        multiple = total / equity
        if changes and maximum_gap is not None and abs(multiple - self.preferred) > maximum_gap + 1e-12:
            issues.append(PlanMessage('Trading must reduce the distance to preferred leverage by at least {points:g} percentage points.',
                                      points=self.improvement))
        if self.maximum is not None and multiple > self.maximum + 1e-10:
            issues.append('This plan exceeds the leverage ceiling.')
        if self.ordinary.options.get('buy_all') and set(self.ordinary.options['eligible_ids']) - buys.amounts.keys():
            issues.append('The budget cannot fund every required purchase.')
        composition = sum(abs(cells[k] - self.weights.get(k, 0) * self.preferred * equity)
                          for k in cells.keys() | self.weights.keys()) if self.weights else overlay_error
        outside = not policy.lower <= multiple <= policy.upper
        score = (outside, abs(multiple - self.preferred),
                 composition, sum(self.ordinary.deficits(investable, buys.amounts).values()),
                 changes, turnover, preference, tuple(quantities.values()))
        return Plan(quantities, levels, added, released, rejected, buys, budget - sum(buys.amounts.values()),
                    fees, equity, total, reserve, tuple(dict.fromkeys(issues)), score, maximum_gap)

    def _ranges(self):
        # An automatic limit must retain every fundable quantity. A strategy can
        # at most use its cash, the whole contribution and other pools' releases.
        releasable = {p.reserve.id: max(0, p.cash) for p in self.pools
                      if p.reserve.release != 'keep' and self.policy.priority != 'off'}
        available = self.amount + sum(releasable.values())
        ranges = {}
        for pool in self.pools:
            budget = max(0, pool.cash + available - releasable.get(pool.reserve.id, 0))
            for leg in pool.legs:
                p = leg.spec
                if not p.eligible:
                    ranges[p.id] = [leg.saved]
                    continue
                high = p.highest
                if p.upper is None:
                    margin = cents(p.margin)
                    # Without a margin input only an unchanged position or a
                    # close can pass the coverage checks.
                    high = min(high, budget // margin if margin else max(0, leg.quantity))
                    minimum = Decimal(str(pool.band.minimum)) * leg.unit
                    if minimum:
                        # Required collateral rounds to cents once per pool.
                        high = min(high, int((budget + Decimal('0.5')) / minimum))
                ranges[p.id] = [q for q in range(p.lower, high + 1) if not q or abs(q) >= p.minimum_size]
        return ranges

    def _bounded_candidates(self, ranges, deadline, limit):
        """Bound the first two ranking criteria before solving purchase splits."""
        base = sum(self.base.values())
        fees = {leg.spec.id: cents(leg.spec.fee) for leg in self.legs}
        # A purchase can also be zero. Unknown factors add no exposure in
        # evaluate() and still disqualify an actual purchase there.
        low = min(0., min(self.factors.values(), default=0.))
        high = max(0., max(self.factors.values(), default=0.))
        # Each purchase is rounded independently. Allow a cent per factor
        # and round the floating point products outwards.
        padding = len(self.factors)
        releases = planned_releases(self.pools, self.accounts, self.held, self.policy.priority)
        by_account = defaultdict(int)
        for pool in self.pools:
            by_account[pool.account] += releases[pool.reserve.id]
        candidates = []
        choices = combinations(ranges, self.limits, lambda: monotonic() > deadline)
        for count, values in enumerate(choices, 1):
            if count > limit or monotonic() > deadline:
                return None
            quantities = dict(zip(ranges, values))
            equity = self.equity
            exposure = base
            changed = set()
            for pool in self.pools:
                for leg in pool.legs:
                    q = quantities[leg.spec.id]
                    exposure += q * leg.unit
                    if q != leg.quantity:
                        changed.add(pool.account)
                        equity -= abs(q - leg.quantity) * fees[leg.spec.id]
            if equity <= 0:
                continue
            # A change blocks all releases in that account. The entire
            # remaining cash is an upper bound before collateral additions.
            cash = self.amount + sum(v for k, v in by_account.items() if k not in changed)
            lower = (exposure + floor(nextafter(low * cash, -inf)) - padding) / equity
            upper = (exposure + ceil(nextafter(high * cash, inf)) + padding) / equity
            above_cap = self.maximum is not None and lower > self.maximum + 1e-10
            if above_cap and self.policy.sizing == 'dynamic':
                continue
            outside = above_cap or lower > self.policy.upper or upper < self.policy.lower
            distance = max(0., lower - self.preferred, self.preferred - upper)
            if changed and self.maximum_gap is not None and distance > self.maximum_gap + 1e-12:
                continue
            candidates.append(((outside, distance), values))
        return sorted(candidates)

    def _advisory(self, ranked, ranges, saved, ideal, deadline, result):
        # The first fundable candidate in frozen score order wins. Only once
        # this ranking is final can we time out without losing the winner.
        if monotonic() > deadline:
            return result(False)
        ideal = saved if ideal.quantities == self.saved else self.evaluate(ideal.quantities)

        def fund(values):
            quantities = dict(zip(ranges, values))
            if quantities == self.saved:
                return saved
            if quantities == ideal.quantities:
                return ideal
            return self.evaluate(quantities)

        ranked.sort(key=lambda item: item.score)
        for index, candidate in enumerate(ranked):
            if monotonic() > deadline:
                return result(False)
            best = fund(candidate.quantities)
            now = monotonic()
            if now > deadline:
                return result(False)
            if not best.issues:
                break
        else:
            return result(True, ideal) if monotonic() <= deadline else result(False)

        # Only the optional comparisons remain. Each stable sort preserves
        # frozen rank for ties. Never publish a partially searched alternative.
        deadline = min(deadline, now + 1.)
        remaining = [entry for entry in ranked[index+1:] if not entry.outside]
        rejected = set()

        def alternative(objective):
            for entry in sorted(remaining, key=objective):
                if monotonic() > deadline:
                    break
                if not best.score[0] and objective(entry) >= objective(best):
                    return best
                values = entry.quantities
                if values in rejected:
                    continue
                actual = fund(values)
                if not actual.issues and not actual.score[0]:
                    return actual
                rejected.add(values)
            return None if best.score[0] else best

        fewest = alternative(lambda plan: plan.trades)
        lowest = alternative(lambda plan: plan.reserve)
        if monotonic() > deadline:
            return result(True, ideal, best, alternatives_complete=False)
        return result(True, ideal, best, fewest, lowest)

    def compare(self, *, limit=20000, seconds=8):
        ordinary = self.ordinary.buy(self.amount, self.equity, False, self.equity)
        purchases = sum(round(v * self.factors.get(k, 0)) for k, v in ordinary.amounts.items())
        baseline = sum(self.base.values()) + purchases
        max_factor = max(0., max(self.factors.values(), default=0.))
        frozen = sum(leg.saved * leg.unit for leg in self.legs if not leg.spec.eligible)
        self.trigger = max(0, Decimal(str(self.preferred)) * self.equity - baseline - frozen)
        if self.improvement:
            # Compare against keeping actual holdings with the same contribution.
            # A hard constraint failure must still allow a corrective trade.
            self._unchanged = self.evaluate(self.current)
            if not self._unchanged.issues:
                self.maximum_gap = self._unchanged.score[1] - self.improvement / 100
                self._unchanged = replace(self._unchanged, maximum_gap=self.maximum_gap)
        saved = self.evaluate(self.saved)
        def result(complete, ideal=None, best=None, fewest=None, lowest=None, *, alternatives_complete=True):
            return Comparison(saved, ideal, best, fewest, lowest, self.trigger, complete, baseline,
                              complete and alternatives_complete)
        if self.policy.sizing == 'manual':
            return result(True)
        if seconds <= 0:
            return result(False)
        ranges = self._ranges()
        if self.maximum_gap is not None and self.maximum_gap < -1e-12:
            # Even exact target leverage cannot improve enough.
            ranges = {key: [self.current[key]] if self.current[key] in values else []
                      for key, values in ranges.items()}
        if not self.limits and prod(map(len, ranges.values())) > limit:
            return result(False)
        deadline = monotonic() + seconds
        best = fewest = lowest = None
        ranked = []
        ideal = None
        fixed = ordinary if self.policy.sizing == 'advisory' else None
        if any(pid not in self.factors for pid in ordinary.amounts):
            return result(False)
        if any(leg.spec.eligible and not leg.unit for leg in self.legs):
            return result(False)
        candidates = self._bounded_candidates(ranges, deadline, limit)
        if candidates is None:
            return result(False)
        for bound, values in candidates:
            if monotonic() > deadline:
                return result(False)
            quantities = dict(zip(ranges, values))
            if fixed is None and best and bound > best.score[:2]:
                # The leverage winner is settled. Only candidates that can
                # reach the band and improve another objective need purchases.
                if bound[0]:
                    break
                trades = sum(quantities[leg.spec.id] != leg.quantity for leg in self.legs)
                if (trades, bound) > (fewest.trades, fewest.score[:2]):
                    reserve = sum(max(c.target, c.margin) for c in
                                  (coverage(pool, quantities) for pool in self.pools))
                    if (reserve, bound) > (lowest.reserve, lowest.score[:2]):
                        continue
            plan = saved if fixed is None and quantities == self.saved else self.evaluate(quantities, fixed=fixed)
            if self.maximum is not None and plan.multiple > self.maximum + 1e-10:
                continue
            if ideal is None or plan.score < ideal.score:
                ideal = plan
            if plan.issues:
                continue
            if fixed is not None:
                outside = bound[0]
                if not outside:
                    # Tighten the optimistic leverage bound after collateral routing.
                    # Proportional routing can change, but a feasible plan must
                    # still fund every pool's minimum and initial margin.
                    budget = self.amount + sum(plan.released.values())
                    if self.policy.priority in ('minimum', 'proportional'):
                        budget -= sum(max(0, max(c.minimum, c.margin) - c.usable) for c in plan.levels.values())
                    else:
                        budget -= sum(plan.additions.values())
                    upper = plan.exposure - purchases + ceil(nextafter(max_factor * budget, inf)) + len(self.factors)
                    outside = upper / plan.equity < self.policy.lower
                ranked.append(_AdvisoryCandidate(plan.score, values, outside, plan.trades, plan.reserve))
            else:
                if best is None or plan.score < best.score:
                    best = plan
                if not plan.score[0]:
                    if fewest is None or (plan.trades, plan.score) < (fewest.trades, fewest.score):
                        fewest = plan
                    if lowest is None or (plan.reserve, plan.score) < (lowest.reserve, lowest.score):
                        lowest = plan

        if fixed is not None and ideal is not None:
            return self._advisory(ranked, ranges, saved, ideal, deadline, result)
        if monotonic() > deadline:
            return result(False)
        return result(True, ideal, best, fewest, lowest)
