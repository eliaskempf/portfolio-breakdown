"""Persistent futures investment identity and capital presentation.

An investment owns a declared portion of account cash plus its recorded net
trading cash flows and open claims. These are attributions of existing wealth,
not deposits, reservations, loans or another futures accounting ledger.
"""
from collections import defaultdict
from dataclasses import replace
from decimal import Decimal

import pandas as pd

from portfolio_app.ledger.account_journal import InvestmentSpec, effective_events, replay
from portfolio_app.derivatives.derivative_types import ZERO
from portfolio_app.derivatives.derivative_market import investment_label
from portfolio_app.portfolio.holdings import DataError

ATTRIBUTED_KINDS = frozenset(('trade', 'settlement', 'final_settlement', 'fee', 'tax', 'interest'))


def roll_position_ids(journal, identity):
    """Existing explicit roll links only; never infer ownership from product names."""
    groups = defaultdict(set)
    for event in effective_events(journal):
        if event.kind == 'trade' and event.group_id and event.position_id:
            groups[event.group_id].add(event.position_id)
    result = {identity}
    while True:
        expanded = result.union(*(members for members in groups.values() if members & result))
        if expanded == result:
            return tuple(p.id for p in journal.positions if p.id in result)
        result = expanded


def _contract_cash(state):
    """Index movements and pending claims once for all products and pools."""
    posted = defaultdict(lambda: defaultdict(lambda: ZERO))
    pending = defaultdict(list)
    for movement in state.cash_movements:
        if movement.position_id and movement.kind in ATTRIBUTED_KINDS:
            posted[movement.position_id][movement.currency] += movement.amount
    for claim in state.pending.values():
        if claim.position_id and claim.kind in ATTRIBUTED_KINDS:
            pending[claim.position_id].append(claim)
    return posted, pending


def attributed_cash(journal, state, account_id, currency, *, as_of=None):
    """Native cash already owned by each standalone investment or shared pool."""
    pools = journal.active_strategies if as_of is None else tuple(
        s for s in journal.strategies if s.start <= as_of and (not s.end or s.end > as_of))
    owners = {i: s.id for s in pools for i in s.members}
    balances = defaultdict(lambda: ZERO)
    items = {i.id: i for i in journal.investments}
    for strategy in pools:
        first = items[strategy.members[0]]
        if (first.account_id, first.currency) != (account_id, currency):
            continue
        principal = strategy.original_principal if strategy.end else sum(
            (items[i].allocated_capital for i in strategy.members), ZERO)
        funding = strategy.effective_funding
        if as_of is not None and strategy.plan_id:
            from portfolio_app.ledger.futures_strategy import funding_history
            principal, funding = funding_history(journal, strategy)
        balances[strategy.id] = sum((change.amount for change in funding
                                     if as_of is None or change.date <= as_of), principal)
    for investment in items.values():
        if investment.id in owners or (investment.account_id, investment.currency) != (account_id, currency):
            continue
        principal = investment.allocated_capital
        if as_of is not None:
            from portfolio_app.ledger.security_history import allocated_capital_at
            dated = allocated_capital_at(journal, investment.id, as_of)
            if dated is not None:
                principal = dated
            elif any(i.investment_id == investment.id and i.date > as_of for i in journal.capital_history):
                raise DataError('The selected date lacks an opening allocation for another investment.')
        balances[investment.id] = principal
    for movement in state.cash_movements:
        if movement.currency != currency or movement.kind not in ATTRIBUTED_KINDS:
            continue
        position = state.positions.get(movement.position_id)
        if position and position.spec.account_id == account_id and position.spec.investment_id:
            member = position.spec.investment_id
            balances[owners.get(member, member)] += movement.amount
    for strategy in journal.option_strategies:
        if not strategy.funding or (strategy.account_id, strategy.currency) != (account_id, currency):
            continue
        capital = sum((change.amount for change in strategy.funding if as_of is None or change.date <= as_of), ZERO)
        posted = sum((m.amount for m in state.cash_movements if m.kind == 'option_trade'
                      and m.position_id == strategy.id), ZERO)
        balances[strategy.id] = max(ZERO, capital + posted)
    return balances


def assign_investment(journal, investment: InvestmentSpec, position_ids):
    """Explicit creation/allocation edit, validating ownership and available cash.

    Allocation changes do not create cash or P&L. Existing reference capital is
    immutable; correcting journal transactions recomputes attributed gains.
    """
    members = set(position_ids)
    known = {p.id: p for p in journal.positions}
    if not members or not members <= known.keys():
        raise DataError('Choose existing contract positions for the investment.')
    if any(known[p].investment_id not in ('', investment.id) for p in members):
        raise DataError('A contract position already belongs to another investment.')
    existing = next((i for i in journal.investments if i.id == investment.id), None)
    if existing and investment.allocated_capital != existing.allocated_capital and any(
            investment.id in pool.members for pool in journal.active_strategies):
        raise DataError('Edit funding on the shared futures strategy.')
    if existing and (existing.account_id, existing.currency, existing.reference_capital) != (
            investment.account_id, investment.currency, investment.reference_capital):
        raise DataError('Keep the original account, currency and initial reference capital.')
    if existing and {p.id for p in journal.positions if p.investment_id == investment.id} != members:
        raise DataError('An existing investment must retain its recorded contract history.')
    investments = tuple(investment if i.id == investment.id else i for i in journal.investments)
    if existing is None:
        investments += (investment,)
    candidate = replace(journal, investments=investments,
        positions=tuple(replace(p, investment_id=investment.id) if p.id in members else p for p in journal.positions))
    state = replay(candidate)
    # Check only new/increased attribution. A withdrawal from the real account
    # can leave an allocation shortfall; naming an investment must still work.
    if existing is None or investment.allocated_capital > existing.allocated_capital:
        key = investment.account_id, investment.currency
        attributed = sum(attributed_cash(candidate, state, *key).values(), ZERO)
        if attributed > state.cash.get(key, ZERO):
            raise DataError('Allocated capital exceeds unallocated account cash after recorded investment cash flows. Record funding or reduce the allocation.')
    return candidate


def investment_positions(valued, journal, *, state=None):
    """Display projection only. Keep exact-contract input for exposure and risk.

    Convert every attributed native amount at current reporting FX. This reports
    recorded trading P&L, including fees/taxes, not a historical FX return on
    allocated capital. Missing FX/marks propagate instead of inventing zeroes.
    """
    if not journal.investments:
        return valued.copy()
    state = replay(journal) if state is None else state
    rates = valued.attrs.get('account_fx_rates', {})
    indexed = valued.set_index('position_id', drop=False)
    links = {(link.account_id, link.currency): link.position_id for link in journal.cash_links}
    display = valued.copy()
    removed, rows, membership, source_map, cash_map = set(), [], {}, {}, {}
    cash_changes = defaultdict(lambda: ZERO)

    def conversion(amount, currency):
        if amount == 0:
            return 0.
        rate = rates.get(currency)
        return float(amount) * float(rate) if rate is not None else float('nan')

    grouped = {i for pool in journal.active_strategies for i in pool.members}
    by_investment = defaultdict(list)
    for position in journal.positions:
        by_investment[position.investment_id].append(position.id)
    investments = {i.id: i for i in journal.investments}
    products, product_rows = {}, {}
    exposure_owners = {}
    posted, pending = _contract_cash(state)
    for investment in (*journal.investments, *journal.active_strategies):
        pool = not isinstance(investment, InvestmentSpec)
        if pool:
            children = [investments[i] for i in investment.members]
            members = tuple(p for i in investment.members for p in by_investment[i])
            products[investment.id] = tuple(product_rows[i] for i in investment.members)
            allocated = sum((i.allocated_capital for i in children), investment.net_funding)
            account, denomination = children[0].account_id, children[0].currency
            initial = ZERO
        else:
            members = tuple(by_investment[investment.id])
            exposure_owners.update(dict.fromkeys(members, investment.id))
            allocated, initial = investment.allocated_capital, investment.reference_capital
            account, denomination = investment.account_id, investment.currency
        if not members:
            continue
        membership[investment.id] = members
        cash = defaultdict(lambda: ZERO)
        for member in members:
            for unit, amount in posted[member].items():
                cash[unit] += amount
        paid = dict(cash)
        cash[denomination] += allocated
        extra_pending = [f'account-pending:{p.id}' for member in members for p in pending[member]
                         if p.currency != denomination]
        source_ids = (*members, *extra_pending)
        removed.update(source_ids)
        source_map.update({identity: investment.id for identity in source_ids})
        cash_map[investment.id] = {}
        for currency, amount in cash.items():
            if not amount:
                continue
            identity = links.get((account, currency), f'account-cash:{account}:{currency}')
            if identity not in indexed.index:
                raise DataError('An investment cash attribution has no recorded account balance.')
            if investment.id not in grouped:
                cash_changes[identity] += amount
            cash_map[investment.id][identity] = {'native': float(amount), 'reporting': conversion(amount, currency)}
        # Contract rows already contain native pending claims once. Cross-currency
        # claims are independent raw rows and join the investment here.
        claim_value = sum(float(indexed.loc[identity, 'current_value_reporting']) for identity in source_ids)
        posted_gain = sum(conversion(amount, currency) for currency, amount in paid.items())
        gain = claim_value + posted_gain
        principal = conversion(allocated, denomination)
        reference = conversion(initial, denomination)
        value = principal + gain
        rate = rates.get(denomination)
        template = indexed.loc[members[-1]].to_dict()
        from portfolio_app.derivatives.futures_valuation import summarize_freshness
        active_ids = [pid for pid in members if state.positions[pid].quantity]
        active_rows = indexed.loc[active_ids]
        if len(active_rows) == 1 and 'valuation_status' in active_rows:
            template.update({key: active_rows.iloc[0][key] for key in (
                'valuation_status', 'valuation_label', 'valuation_detail', 'valuation_qualified',
                'quote_date', 'quote_at', 'price_source', 'price_status')})
        else:
            label, detail, qualified = summarize_freshness(active_rows)
            template.update(valuation_status='mixed' if active_ids else 'closed',
                valuation_label=label if active_ids else 'Closed', valuation_detail=detail,
                valuation_qualified=qualified, quote_date='', quote_at='', price_source='Multiple contract observations')
        complete = all(state.positions[p].history_complete for p in members)
        note = ('Recorded net futures P&L including settled and open gains, fees and entered taxes; '
                'return uses fixed initial allocated capital. Allocation changes are not gains. '
                'Amounts use current FX; historical FX gains on capital are not included.')
        if not complete:
            note += ' Since recorded snapshot only; earlier performance is unknown.'
        if not initial:
            note += ' Percentage return is unavailable without initial reference capital.'
        notional = sum(float(indexed.loc[p, 'signed_notional_reporting']) for p in members)
        template.update(position_id=investment.id, id=investment.id, name=investment.name,
            short_name='', investment_id=investment.id, instrument_type='future', shares=1.,
            contracts=sum(state.positions[p].quantity for p in members),
            current_value_reporting=value,
            current_value_native=value / rate if rate else float('nan'),
            current_price=value / rate if rate else float('nan'),
            cost_basis=float(initial), cost_basis_reporting=reference,
            unrealized_gain=gain / rate if rate else float('nan'), unrealized_gain_reporting=gain,
            return_pct=100 * gain / reference if reference > 0 else float('nan'),
            native_return_pct=100 * gain / reference if reference > 0 else float('nan'),
            signed_notional_reporting=notional, history_complete=complete,
            reference_capital_native=float(initial),
            allocated_capital_native=float(allocated),
            net_funding_native=float(allocated-initial),
            investment_gain_native=gain / rate if rate else float('nan'),
            investment_cash_reporting=sum(v['reporting'] for v in cash_map[investment.id].values()),
            performance_note=note, valuation_note='Allocated capital plus recorded net futures P&L; attributed account cash is counted once.',
            contract_id='', mark_price=float('nan'), unit_exposure_reporting=float('nan'))
        if investment.id in grouped:
            # Child rows carry quantities, P&L and market sources, never a second
            # capital value, cost basis or return on the former allocation.
            template['name'] = investment_label(state.positions[members[0]].contract, investment.name)
            product_rows[investment.id] = {field: template.get(field, '') for field in (
                'position_id', 'id', 'name', 'bucket_id', 'contracts', 'signed_notional_reporting',
                'unrealized_gain_reporting', 'history_complete', 'valuation_label', 'valuation_detail')}
            del cash_map[investment.id]
            continue
        if pool:
            template.update(bucket_id=investment.bucket_id, product='', proxy_position_id='', contracts=float('nan'),
                            cost_basis=float('nan'), cost_basis_reporting=float('nan'),
                            reference_capital_native=float('nan'),
                            net_funding_native=float('nan'),
                            performance_note='Combined recorded product P&L, including history before grouping.')
        rows.append(template)
    for identity, amount in cash_changes.items():
        mask = display.position_id.eq(identity)
        original = indexed.loc[identity]
        currency = original.quote_currency
        remainder = Decimal(str(original.current_value_native)) - amount
        display.loc[mask, 'current_value_native'] = float(remainder)
        display.loc[mask, 'current_price'] = float(remainder)
        display.loc[mask, 'current_value_reporting'] = conversion(remainder, currency)
        display.loc[mask, 'name'] = f'{original.account} · unallocated {currency} cash'
        # This is a signed allocation remainder, not another debt or cash asset.
        display.loc[mask, 'instrument_type'] = 'cash'
        if remainder == 0:
            removed.add(identity)
        display.loc[mask, 'valuation_note'] = ('Account cash after investment attribution. A negative remainder indicates an allocation shortfall; it is not an additional loan.')
    display = display.loc[~display.position_id.isin(removed)].copy()
    if rows:
        display = pd.concat([display, pd.DataFrame(rows)], ignore_index=True)
    display.attrs = dict(valued.attrs, investment_members=membership,
        investment_source_map=source_map, investment_cash=cash_map)
    if products:
        display.attrs.update(strategy_products=products, exposure_owners=exposure_owners)
    return display
