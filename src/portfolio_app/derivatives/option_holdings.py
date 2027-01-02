"""Reporting-currency results for current positions, independent of broker cash."""
from collections import defaultdict
from decimal import Decimal
from functools import cache
from math import gcd, isfinite

from portfolio_app.ledger.account_journal import effective_events
from portfolio_app.ledger.options import execution_cash


def _terms(legs, original):
    """Recognize intact verticals only. Leave custom names intact."""
    first = legs[0].contract
    name = legs[0].strategy.name
    if len(legs) == 1:
        # An automatically generated list of original strikes describes a closed
        # spread poorly after a partial exit. Keep the actual remaining contract.
        if len(original) > 1:
            terms = ' / '.join(f'{c.strike.normalize():f} {c.right}' for c in original)
            if name == f'{first.listing} {first.expiry} · {terms}':
                name = first.label
        return first.label if name == first.label else f'{name} · {first.label}', legs[0].quantity
    units = gcd(*(leg.quantity for leg in legs))
    if len(legs) == 2:
        low, high = sorted(legs, key=lambda x: x.contract.strike)
        other = legs[1].contract
        if (first.expiry == other.expiry and first.right == other.right
                and first.multiplier == other.multiplier and low.quantity == -high.quantity
                and low.contract.strike < high.contract.strike):
            terms = ' / '.join(f'{leg.contract.strike.normalize():f} {leg.contract.right}' for leg in legs)
            if name == f'{first.listing} {first.expiry} · {terms}':
                side = 'Bull' if low.quantity > 0 else 'Bear'
                strikes = f'{low.contract.strike.normalize():f}/{high.contract.strike.normalize():f}'
                name = f'{first.listing} {side} {first.right} spread · {strikes} · {first.expiry}'
    return name, units


def option_figures(journal, state, rows, target, historical):
    """Keep strategy lifetime P&L separate from individual open-lot gains.

    Net fills need no invented per-leg allocation. Convert each execution once at
    its own date. Never substitute a current or previous close for purchase FX.
    """
    series = {c.id: c for c in journal.option_series}
    groups = defaultdict(list)
    for leg in state.options.values():
        if leg.quantity:
            groups[leg.strategy.id].append(leg)
    if not groups:
        return
    by_id = {row['position_id']: row for row in rows}

    @cache
    def rate(currency, day):
        if currency == target:
            return Decimal(1)
        if historical:
            quote = historical.get(currency, target, day)
            if quote.rate is not None and quote.observed_on == day:
                return Decimal(str(quote.rate))
        return None

    def convert(amount, currency, day):
        if amount is None or not amount:
            return amount
        fx = rate(currency, day)
        return amount * fx if fx is not None else None

    net = dict.fromkeys(groups, Decimal(0))
    debit = {}
    originals = {}
    for event in effective_events(journal):
        if event.kind != 'option_trade' or event.strategy_id not in groups:
            continue
        key = event.strategy_id
        if key not in originals:
            originals[key] = [series[f.contract_id] for f in event.fills]
        if event.fills[0].effect == 'replace_out':
            continue
        amount = convert(execution_cash(event, series), event.currency, event.date)
        if amount is None:
            net[key] = None
        elif net[key] is not None:
            net[key] += amount
            if state.option_cash[key].opening_debit is not None and key not in debit:
                debit[key] = -amount

    for key, legs in groups.items():
        name, units = _terms(legs, originals[key])
        values = [by_id[leg.id]['current_value_reporting'] for leg in legs]
        cash = state.option_cash[key]
        gain = None
        if net[key] is not None and not cash.transfer_pending and all(isfinite(x) for x in values):
            gain = sum(values) + float(net[key])
        basis = debit.get(key)
        pct = 100 * gain / float(basis) if gain is not None and basis and basis > 0 else None
        for leg, value in zip(legs, values):
            row = by_id[leg.id]
            costs = [convert(lot.cost, leg.contract.currency, lot.date) for lot in leg.lots]
            cost = float(sum(costs)) if None not in costs else None
            unrealized = value - cost if cost is not None and isfinite(value) else None
            row.update(
                name=f'{leg.strategy.name} · {leg.contract.label}' if len(legs) > 1 else name,
                option_strategy_name=name, option_units=units, option_leg_count=len(legs),
                option_contract=leg.contract.label, option_gain=gain, option_return=pct,
                option_opening_debit=float(basis) if basis is not None else None,
                option_missing_fx=net[key] is None, option_transfer_pending=cash.transfer_pending,
                cost_basis_reporting=cost, unrealized_gain_reporting=unrealized,
                return_pct=100 * unrealized / cost if unrealized is not None and cost > 0 else None,
                performance_note='',
            )
