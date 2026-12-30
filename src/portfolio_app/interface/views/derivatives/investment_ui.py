"""Persistent futures investment presentation over the native account journal."""
from portfolio_app.interface.shared.language import format_message, tr
from dataclasses import replace
from uuid import uuid4, uuid5, NAMESPACE_URL

import pandas as pd
import streamlit as st

from portfolio_app.derivatives.derivative_market import contract_product_label
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.interface.views.derivatives.strategy_ui import action_panel
from portfolio_app.interface.shared.money import format_money


def investment_review_rows(before, after):
    """Describe allocation and membership changes alongside reviewed postings."""
    previous = {item.id: item for item in before.investments}
    records = []
    for item in after.investments:
        old = previous.get(item.id)
        old_positions = {p.id for p in before.positions if p.investment_id == item.id}
        positions = {p.id for p in after.positions if p.investment_id == item.id}
        if old == item and old_positions == positions:
            continue
        records.append({'Investment': item.name, 'Currency': item.currency,
            'Initial capital': str(item.reference_capital),
            'Previous allocated principal': str(old.allocated_capital) if old else 'New investment',
            'Allocated principal after change': str(item.allocated_capital),
            'Contract records': len(positions), 'Cash posting': 'None; existing cash is attributed'})
    return records


def _preferred_position(journal, investment_id, state=None):
    from portfolio_app.ledger.account_journal import replay
    state = replay(journal) if state is None else state
    positions = [p.id for p in journal.positions if p.investment_id == investment_id]
    return next((identity for identity in reversed(positions) if state.positions[identity].quantity),
                positions[-1] if positions else None)


def route_investment_request(journal, identity, key):
    """Open the logical investment and its latest active contract together."""
    identity = next((s.members[0] for s in journal.active_strategies if s.id == identity), identity)
    if identity not in {item.id for item in journal.investments}:
        return False
    st.session_state[key+'investment'] = identity
    position = _preferred_position(journal, identity)
    if position:
        st.session_state[key+'transaction_position'] = position
    return True


def sync_contract_investment(journal, key):
    """Keep investment details in step with an explicitly selected contract."""
    identity = st.session_state.get(key+'transaction_position')
    position = next((item for item in journal.positions if item.id == identity), None)
    if position is not None and position.investment_id:
        st.session_state[key+'investment'] = position.investment_id
        st.session_state[key+'previous_investment'] = position.investment_id


def _investment_history(journal, investment, state):
    from portfolio_app.derivatives.investment_history import contract_fees
    fees = contract_fees(journal, state)
    rows = []
    for position in journal.positions:
        if position.investment_id != investment.id:
            continue
        balance = state.positions[position.id]
        rows.append({'Product': balance.contract.product, 'Maturity': balance.contract.expiry,
            'Contracts': balance.quantity, 'Status': 'Open' if balance.quantity else 'Closed',
            'Settled trading P&L': str(balance.realized_pnl), 'Fees': str(fees[position.id]),
            'Entered taxes': str(balance.taxes), 'Currency': balance.contract.currency})
    st.markdown(tr('**Contract history**'))
    st.dataframe(pd.DataFrame(rows), hide_index=True)


def _edit_investment(directory, journal, revision, investment, key, *, show_toggle=True):
    from portfolio_app.interface.views.derivatives.accounts_ui import _money_input, _save_review
    from portfolio_app.derivatives.futures_investments import assign_investment
    edit_key = key + 'edit_' + investment.id + '_'
    if show_toggle and not action_panel('Edit investment allocation', edit_key+'open'):
        return
    shared = any(investment.id in s.members for s in journal.active_strategies)
    name = st.text_input(tr('Investment name'), value=investment.name, key=edit_key+'name')
    from datetime import date
    if shared:
        if not name.strip():
            st.info(tr('Enter an investment name.'))
            return
        _save_review(directory, journal, revision, replace(journal, investments=tuple(
            replace(i, name=name.strip()) if i.id == investment.id else i for i in journal.investments
        )), edit_key, review_label='Review investment changes', save_label='Save investment changes')
        return
    allocation_date = st.date_input(tr('Allocation effective date'), max_value=date.today(), key=edit_key+'date')
    capital = _money_input(f'Allocated principal ({investment.currency})', edit_key+'capital', str(investment.allocated_capital))
    st.caption(tr('Enter total contributed principal, excluding investment gains or losses. Changing this attribution moves capital between the investment and unallocated account cash; it does not post a deposit or withdrawal. Initial capital remains fixed.'))
    try:
        candidate = assign_investment(journal, replace(investment, name=name.strip(), allocated_capital=capital),
                                      [p.id for p in journal.positions if p.investment_id == investment.id])
        if capital != investment.allocated_capital:
            from portfolio_app.ledger.security_history import CapitalAllocation
            candidate = replace(candidate, version=max(2, candidate.version), capital_history=(*candidate.capital_history,
                CapitalAllocation('allocation:'+uuid5(NAMESPACE_URL,str(revision)+investment.id+allocation_date.isoformat()+str(capital)).hex, investment.id, allocation_date.isoformat(), capital)))
        _save_review(directory, journal, revision, candidate, edit_key,
                     review_label='Review investment changes', save_label='Save investment changes')
    except (DataError, ValueError) as exc:
        st.info(str(exc))


def _create_investment(directory, journal, revision, key):
    from portfolio_app.ledger.account_journal import InvestmentSpec
    from portfolio_app.interface.views.derivatives.accounts_ui import _money_input, _save_review
    from portfolio_app.derivatives.futures_investments import assign_investment, roll_position_ids
    positions = [p for p in journal.positions if not p.investment_id]
    if not positions:
        return
    create_key = key + 'create_investment_'
    if not action_panel('Group an existing contract history as an investment', create_key+'open'):
        return
    contracts = {c.id: c for c in journal.contracts}
    lookup = {p.id: p for p in positions}
    identity = st.selectbox(tr('Contract history to group'), list(lookup),
        format_func=lambda p: f'{contracts[lookup[p].contract_id].product} {contracts[lookup[p].contract_id].expiry}',
        key=create_key+'position')
    position = lookup[identity]
    contract = contracts[position.contract_id]
    name = st.text_input(tr('Investment name'), value=contract_product_label(contract), key=create_key+'name')
    from datetime import date
    from portfolio_app.ledger.futures_strategy import first_trade_date
    identifiers = roll_position_ids(journal, identity)
    first = first_trade_date(journal, set(identifiers))
    allocation_date = st.date_input(tr('Initial allocation date'), value=date.fromisoformat(first) if first else None,
                                    max_value=date.today(), key=create_key+'allocation_date_'+identity)
    capital = _money_input(f'Initial allocated capital at recorded start ({contract.currency})', create_key+'capital')
    st.caption(tr('Use the capital allocated at the start of the recorded contract history, before its recorded profits, losses and fees. Linked rolls are included automatically. For a snapshot, earlier performance remains unknown.'))
    try:
        if not allocation_date:
            st.info(tr('Select the first confirmed closing balance for this strategy.'))
            return
        investment_id = st.session_state.setdefault(create_key+'id_' + identity, 'investment:' + uuid4().hex)
        investment = InvestmentSpec(investment_id, name.strip(), position.account_id, contract.currency, capital, capital)
        candidate = assign_investment(journal, investment, identifiers)
        from portfolio_app.ledger.security_history import CapitalAllocation
        candidate = replace(candidate, version=max(2, candidate.version), capital_history=(*candidate.capital_history,
            CapitalAllocation('allocation:'+investment_id, investment_id, allocation_date.isoformat(), capital)))
        _save_review(directory, journal, revision, candidate, create_key,
                     review_label='Review investment changes', save_label='Save investment changes')
    except (DataError, ValueError) as exc:
        st.info(str(exc))


def render_investments(directory, journal, revision, valued, *, key, allocation=None, state=None, snapshot=None):
    """Show attributed capital and lifetime recorded performance, then exact history."""
    from portfolio_app.derivatives.futures_investments import investment_positions
    if journal.investments:
        if state is None:
            from portfolio_app.ledger.account_journal import replay
            state = replay(journal)
        names = {item.id: item.name for item in journal.investments}
        from portfolio_app.derivatives.strategy_cash import strategy_members
        groups = strategy_members(journal)
        owners = {i: k for k, (_, members) in groups.items() for i in members}
        selected = st.session_state.get(key+'investment')
        if selected in owners:
            st.session_state[key+'strategy'] = owners[selected]
        elif st.session_state.get(key+'strategy') not in groups:
            st.session_state.pop(key+'strategy', None)

        def select_strategy():
            st.session_state[key+'investment'] = groups[st.session_state[key+'strategy']][1][0]

        strategy = st.selectbox(tr('Futures strategy'), list(groups), format_func=lambda k: groups[k][0],
                                key=key+'strategy', on_change=select_strategy)
        members = groups[strategy][1]
        if len(members) > 1:
            identity = st.selectbox(tr('Futures investment'), list(members), format_func=names.get,
                                    key=key+'investment')
        else:
            identity = members[0]
            st.session_state[key+'investment'] = identity
        if st.session_state.get(key+'previous_investment') != identity:
            position = _preferred_position(journal, identity, state)
            if position:
                st.session_state[key+'transaction_position'] = position
            st.session_state[key+'previous_investment'] = identity
        investment = next(item for item in journal.investments if item.id == identity)
        from portfolio_app.interface.views.derivatives.strategy_ui import (
            compare_products, create_strategy, edit_strategy, strategy_summary,
        )
        from portfolio_app.ledger.futures_strategy import investment_strategy
        from portfolio_app.interface.views.derivatives.strategy_ui import _transactions
        pool = investment_strategy(journal, identity)
        pool_key = key + pool.planning_key + '_strategy_'
        with st.container(horizontal=True):
            editing = not st.session_state.get(pool_key+'add') and action_panel('Edit strategy', pool_key+'edit')
            adding = snapshot is not None and not editing and action_panel('Add product', pool_key+'add')
        if adding:
            from portfolio_app.interface.views.derivatives.accounts_ui import render_future_entry
            render_future_entry(directory, snapshot, valued=valued, allocation=allocation, strategy=pool)
            return True
        if editing:
            edit_strategy(directory, journal, revision, pool, allocation, pool_key+str(revision))
        view = st.segmented_control(tr('Strategy view'), ['Key metrics', 'Performance', 'Transactions'],
                                    default='Key metrics', format_func=tr, required=True, key=pool_key+'view')
        if view == 'Performance':
            compare_products(directory, journal, revision, pool, pool_key, product_key=key+'investment',
                             state=state, edit_request=None if editing else (pool_key+'edit', True))
        elif view == 'Transactions':
            _transactions(journal, pool, {i: names[i] for i in pool.members}, pool_key)
        elif valued is not None:
            strategy_summary(investment_positions(valued, journal, state=state), pool, pool_key,
                             product_key=key+'investment')
        _investment_history(journal, investment, state)
        if pool not in journal.active_strategies and not editing:
            _edit_investment(directory, journal, revision, investment, key)
        if len(pool.members) == 1 and not editing:
            create_strategy(directory, journal, revision, investment, allocation, key)
        previous = {s.id: s for s in journal.strategies if s.end and identity in s.members}
        if previous and action_panel('Previous strategies', key+identity+'previous_strategies'):
            selected = st.selectbox(tr('Strategy'), list(previous), key=key+'previous_pool',
                                    format_func=lambda i: f'{previous[i].name} · {previous[i].start} – {previous[i].end}')
            compare_products(directory, journal, revision, previous[selected], key+selected+'_archive_')
    _create_investment(directory, journal, revision, key)
