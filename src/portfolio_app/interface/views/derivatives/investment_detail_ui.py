"""Compact futures details and an explicit two-leg roll inside the position dialog."""
from portfolio_app.interface.shared.language import column_labels, format_message, tr
from portfolio_app.interface.shared.number_format import return_percent
from dataclasses import replace
from datetime import date
from uuid import uuid4

import pandas as pd
import streamlit as st

from portfolio_app.ledger import account_journal as ledger
from portfolio_app.interface.views.derivatives.accounts_ui import _event, _key, _save_review
from portfolio_app.interface.shared.command_menu import command_menu
from portfolio_app.interface.shared.currency_display import reporting_currency
from portfolio_app.derivatives.futures_investments import investment_positions
from portfolio_app.derivatives.derivative_market import investment_label, next_maturity, recorded_product
from portfolio_app.interface.views.derivatives.execution_ui import index_terms, method_input
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.derivatives.investment_history import contract_fees, pnl_breakdown, roll_fees, settlement_history
from portfolio_app.interface.shared.money import format_money
from portfolio_app.interface.shared.presentation import performance_metric


def _terms(contract):
    if product := recorded_product(contract):
        label = f'Eurex · {product.as_of}'
        return label + ' · ' + index_terms(product) if product.index_code else label
    if contract.source == 'Manual specification':
        return tr('Manual specification')
    return tr('Other or unknown')


def _price_type(context):
    if context.fallback:
        return tr('Recorded price')
    observation = context.observation
    if observation.kind == 'mark':
        return tr('Delayed price') if observation.delay_minutes else tr('Mark')
    return tr({
        'provisional_settlement': 'Provisional settlement',
        'indicative': 'Indicative price', 'daily_settlement': 'Daily settlement',
        'final_settlement': 'Final settlement', 'manual': 'Manual',
    }.get(observation.kind, 'Unknown'))


def _price_details(row, contract, context):
    if row.get('contract_id') != contract.id:
        return {}
    details = {'Valuation price': row.get('mark_price'), 'Price source': row.get('price_source', '')}
    observation = context.observation if context else None
    if (observation and observation.contract_id == contract.id
            and observation.date == row.get('quote_date') and observation.quote_at == row.get('quote_at')
            and observation.source == details['Price source']
            and float(observation.price) == details['Valuation price']):
        details['Price type'] = _price_type(context)
        details['Price date'] = observation.date
        details['Quote time'] = observation.quote_at
        details['Retrieved or entered'] = observation.observed_at
    return details


def _history(journal, state, members, valued):
    fees = contract_fees(journal, state)
    rows = []
    indexed = valued.set_index('position_id') if valued is not None else None
    contexts = valued.attrs.get('futures_freshness', {}) if valued is not None else {}
    for identity in members:
        balance = state.positions[identity]
        record = {'Contract': balance.contract.product, 'Maturity': balance.contract.expiry,
            'Contracts': balance.quantity, 'Status': tr('Open') if balance.quantity else tr('Closed'),
            'Settled trading P&L': str(balance.realized_pnl), 'Fees': str(fees[identity]),
            'Entered taxes': str(balance.taxes), 'Currency': balance.contract.currency}
        if indexed is not None and identity in indexed.index:
            record.update(_price_details(indexed.loc[identity], balance.contract, contexts.get(identity)))
        record['Contract terms'] = _terms(balance.contract)
        rows.append(record)
    return pd.DataFrame(rows)


def render_roll(directory, journal, revision, members, *, key):
    """User-entered executed fills; never infer a roll price or submit an order."""
    state = ledger.replay(journal)
    active = [identity for identity in members if state.positions[identity].quantity]
    st.markdown(tr('**Roll contracts**'))
    st.caption(tr('Record an executed close and opening in a new maturity together.'))
    if not active:
        st.info(tr('There are no open contracts to roll.'))
        return
    identity = (st.selectbox(tr('Contract to roll'), active,
        format_func=lambda p: f'{state.positions[p].contract.product} · {state.positions[p].contract.expiry} · {state.positions[p].quantity:+d} contracts',
        key=key+'position') if len(active) > 1 else active[0])
    balance = state.positions[identity]
    contract = balance.contract
    # A different source contract gets its own draft, including the correct maximum quantity.
    key += identity + '_'
    when, quantity = st.columns(2)
    day = when.date_input(tr('Roll date'), value=date.today(), max_value=date.today(), key=key+'date')
    count = quantity.number_input(tr('Contracts to roll'), min_value=1, max_value=abs(balance.quantity),
        value=abs(balance.quantity), step=1, key=key+'quantity',
        help=tr('The same quantity and direction opens in the new maturity. The expiry price gap is not an immediate gain or loss. '
                'Your investment, allocated capital and accumulated P&L remain together.'))
    left, right = st.columns(2)
    with left:
        st.markdown(tr('**1. Close the current contract**'))
        st.caption(format_message('{product} · {expiry} · {currency} {multiplier} per point',
            product=contract.product, expiry=contract.expiry, currency=contract.currency, multiplier=contract.multiplier))
        closing_method = method_input(contract, key+'closing_method', label=tr('Closing execution method'))
        closing_text = st.text_input(tr('Closing execution price'), key=key+'close_price')
    with right:
        st.markdown(tr('**2. Open the new maturity**'))
        from portfolio_app.interface.views.derivatives.contract_maturity_ui import maturity_input
        expiry = maturity_input(contract.product if contract.exchange == 'EUREX' else None,
            label='New contract maturity', key=key+'expiry_', after=contract.expiry)
        opening_method = method_input(contract, key+'opening_method', label=tr('Opening execution method'))
        opening_text = st.text_input(tr('Opening execution price'), key=key+'open_price')
    total, split = st.columns(2)
    fees_text = total.text_input(format_message('Total roll fees ({currency})', currency=contract.currency), value='0', key=key+'fees')
    close_text = split.text_input(format_message('Closing fees ({currency})', currency=contract.currency),
                                  placeholder=tr('Split equally'), key=key+'close_fees',
                                  help=tr('Leave blank to split the total equally. Any odd cent goes to the closing contract.'))
    value_day = day
    if st.checkbox(tr('Cash is posted on a later date'), key=key+'deferred'):
        value_day = st.date_input(tr('Cash value date'), value=day, min_value=day, key=key+'value_date')
    if not closing_text.strip() or not opening_text.strip() or expiry is None:
        st.caption(tr('Enter both executed prices and the exact new maturity to review the roll.'))
        return
    try:
        from portfolio_app.derivatives.derivative_types import decimal
        closing = decimal(closing_text, 'Closing execution price')
        opening = decimal(opening_text, 'Opening execution price')
        charges = roll_fees(fees_text, close_text.strip() or None)
        if expiry.isoformat() <= contract.expiry:
            raise DataError('Choose a new maturity later than the current contract.')
        next_contract = next_maturity(contract, expiry.isoformat())
        next_id = st.session_state.setdefault(key+'next_'+expiry.isoformat(), uuid4().hex)
        group = st.session_state.setdefault(key+'group_'+expiry.isoformat(), uuid4().hex)
        candidate = ledger.add_contract(journal, next_contract)
        candidate = ledger.add_position(candidate, replace(balance.spec, id=next_id, contract_id=next_contract.id))
        signed = int(count) if balance.quantity > 0 else -int(count)
        base = dict(account_id=balance.spec.account_id, currency=contract.currency,
                    group_id=group, value_date=value_day.isoformat())
        close = _event(candidate, 'trade', day, position_id=identity, quantity=-signed, price=closing,
                       execution_method=closing_method, note='Roll: close current maturity', **base)
        new = _event(candidate, 'trade', day, position_id=next_id, quantity=signed, price=opening,
                     execution_method=opening_method, note='Roll: open new maturity', **base)
        fees = [replace(_event(candidate, 'fee', day, position_id=pid, amount=amount,
                               note=note, **base), sequence=close.sequence+offset)
                for offset, (pid, amount, note) in enumerate(((identity, charges[0], 'Roll closing fees'),
                                                              (next_id, charges[1], 'Roll opening fees')), start=2)
                if amount]
        candidate = ledger.roll(candidate, close=close, opening=replace(new, sequence=close.sequence+1), charges=fees)
        st.caption(format_message('{count} contract(s) roll from {expiry} to {expiry_next}; {abs} remain in the old maturity.',
            count=count, expiry=contract.expiry, expiry_next=expiry.isoformat(), abs=abs(balance.quantity) - count))
        _save_review(directory, journal, revision, candidate, key,
                     review_label='Review roll', save_label='Save roll')
    except (DataError, ValueError) as exc:
        st.info(tr(str(exc)))


def render_investment_detail(directory, journal, revision, valued, identity, *, allocation=None, editing=False,
                             dialog_instance=None):
    """Rendered inside the same large Position details dialog as ordinary holdings."""
    pool = next((s for s in journal.active_strategies if s.id == identity), None)
    if pool:
        from portfolio_app.interface.views.derivatives.strategy_ui import strategy_detail
        return strategy_detail(directory, journal, revision, valued, pool, allocation, editing)
    state = ledger.replay(journal)
    investment = next((item for item in journal.investments if item.id == identity), None)
    if investment is None and identity in state.positions:
        owner = state.positions[identity].spec.investment_id
        investment = next((item for item in journal.investments if item.id == owner), None)
    members = [p.id for p in journal.positions if investment and p.investment_id == investment.id]
    if investment is None:
        members = [identity] if identity in state.positions else []
    if not members:
        st.warning(tr('This futures position no longer exists.'))
        return
    identity = investment.id if investment else identity
    shared = next((s for s in journal.active_strategies if identity in s.members), None)
    key = _key(directory)+'detail_'+identity+'_'
    balances = [state.positions[p] for p in members]
    account = next(a.name for a in journal.accounts if a.id == balances[0].spec.account_id)
    names = {b.id:b.name for b in allocation.buckets} if allocation else {}
    category = names.get(balances[0].spec.bucket_id, 'Unassigned')
    views = ['Chart', 'Settlements', 'Contract history']
    if investment and not shared:
        from portfolio_app.ledger.futures_strategy import investment_strategy
        from portfolio_app.interface.views.derivatives.strategy_ui import compare_products, edit_strategy
        single = investment_strategy(journal, identity)
        views.insert(1, 'Performance')
    views.append('Details')
    if st.session_state.pop('position_edit_detail_requested', False):
        st.session_state[key+'action'] = 'Edit allocation' if editing and investment else None
        st.session_state[key+'selected_view'] = 'Chart'
        st.session_state[key+'view'] = 'Chart'
    if st.session_state.get(key+'view') not in views:
        st.session_state[key+'view'] = st.session_state.get(key+'selected_view', 'Chart')
    from portfolio_app.interface.views.positions.position_detail import position_header
    title = investment_label(balances[0].contract, investment.name) if investment else f'{balances[0].contract.product} futures'
    actions = position_header(title)
    active = [b for b in balances if b.quantity]
    action = st.session_state.get(key+'action')
    if not action:
        if investment:
            from portfolio_app.interface.views.derivatives.strategy_policy_ui import held_settings
            instance = dialog_instance or st.session_state.get('position_dialog_instance')
            settings = held_settings(directory, journal, revision, state, allocation, identity, instance)
            if settings:
                select, render_editor = settings
                if select in st.session_state:
                    render_editor()
                    return
            with actions, command_menu(tr('Edit'), icon=':material/edit:', key='futures_position_edit'):
                if settings:
                    st.button(tr('Contract settings'), key=select+'edit', width='stretch',
                              on_click=st.session_state.__setitem__, args=(select, identity))
                if not shared:
                    st.button(tr('Strategy name & funding'), key=key+'edit_strategy', width='stretch',
                              on_click=st.session_state.__setitem__, args=(key+'action', 'Edit strategy'))
                st.button(tr('Investment name') if shared else tr('Investment name & allocation'),
                          key=key+'edit_position', width='stretch', on_click=st.session_state.__setitem__,
                          args=(key+'action', 'Edit allocation'))
        with actions, command_menu(tr('Trade'), key='futures_position_trade'):
            st.button(tr('Record transaction'), key=key+'record', width='stretch',
                      on_click=st.session_state.__setitem__, args=(key+'action', 'Record transaction'))
            st.button(tr('Roll contracts'), key=key+'roll', width='stretch', disabled=not active,
                      on_click=st.session_state.__setitem__, args=(key+'action', 'Roll contracts'))
    contract_label = (f'{active[0].quantity:+d} {active[0].contract.product} · {active[0].contract.expiry}'
                      if len(active) == 1 else f'{len(active)} open maturities' if active else 'Closed')
    st.caption(f'{contract_label} · {account}')
    if action:
        actions.button(tr('Back to position'), icon=':material/arrow_back:', key=key+'back',
            on_click=st.session_state.__setitem__, args=(key+'action', None))
        if action == 'Edit strategy' and investment and not shared:
            edit_strategy(directory, journal, revision, single, allocation, key+'strategy_'+str(revision))
        elif action == 'Roll contracts':
            render_roll(directory,journal,revision,members,key=key+'roll_')
        elif action == 'Retrieve settlements':
            from portfolio_app.interface.views.derivatives.settlement_backfill_ui import render_settlement_backfill
            render_settlement_backfill(directory,journal,revision,members,key=key+'backfill_')
        elif action == 'Record transaction':
            from portfolio_app.interface.views.derivatives.accounts_ui import render_transaction
            render_transaction(directory,journal,revision,position_ids=members,key_prefix=key+'transaction_')
        elif action == 'Edit allocation' and investment:
            from portfolio_app.interface.views.derivatives.investment_ui import _edit_investment
            _edit_investment(directory,journal,revision,investment,key,show_toggle=False)
        return
    view = st.segmented_control(tr('Futures position view'), views, key=key+'view',
        required=True, format_func=tr, label_visibility='collapsed') or 'Chart'
    st.session_state[key+'selected_view'] = view
    row = None
    currency = reporting_currency()
    if valued is not None:
        display = investment_positions(valued, journal, state=state) if investment else valued
        if shared:
            products = display.attrs['strategy_products'][shared.id]
            product = next(item for item in products if item['position_id'] == identity)
            pnl, exposure = st.columns(2)
            pnl.metric(tr('Net P&L'), format_money(product['unrealized_gain_reporting'], currency, signed=True))
            exposure.metric(tr('Market exposure'), format_money(product['signed_notional_reporting'], currency))
            st.caption(format_message('Shared capital · {name}', name=shared.name))
        matches = display.loc[display.position_id.eq(identity)]
        if not matches.empty:
            row = matches.iloc[0]
            from portfolio_app.interface.shared.freshness_ui import render_freshness
            realized, unrealized = pnl_breakdown(journal, members, valued)
            def render_metrics(current):
                row = current.iloc[0]
                capital, gain, exposure = st.columns(3)
                capital.metric(tr('Capital value') if investment else tr('Unsettled value'), format_money(row.current_value_reporting,currency),
                    help=row.get('valuation_detail', ''))
                if row.get('valuation_label', ''):
                    capital.caption(row.valuation_label, help=row.get('valuation_detail', ''))
                with gain:
                    performance_metric('Net P&L', format_money(row.unrealized_gain_reporting,currency,signed=True),
                        row.unrealized_gain_reporting,key=key+'gain',
                        help=row.get('valuation_detail', ''))
                    st.caption(format_message('Unrealized {unrealized} · Realized {realized}',
                        unrealized=format_money(unrealized, currency, signed=True), realized=format_money(realized, currency, signed=True)))
                exposure.metric(tr('Market exposure'), format_money(row.signed_notional_reporting,currency),
                    help=tr('Signed contract notional, separate from allocated capital.'))
            render_freshness(matches, render_metrics)
    if view == 'Chart':
        from portfolio_app.interface.views.derivatives.futures_chart_ui import render_futures_chart
        render_futures_chart(directory, [balance.contract for balance in balances], key=key+'chart_')
    elif view == 'Performance':
        compare_products(directory, journal, revision, single, key+'performance_',
                         state=state, edit_request=(key+'action', 'Edit strategy'))
    elif view == 'Settlements':
        from portfolio_app.interface.views.derivatives.settlement_archive_ui import render_history_checks
        render_history_checks(directory,journal,members,key=key+'archive_')
        st.button(tr('Retrieve settlements'), icon=':material/download:', key=key+'retrieve_settlements',
            help=tr('Retrieve missing daily prices for this exact contract and review their cash postings.'),
            on_click=st.session_state.__setitem__, args=(key+'action', 'Retrieve settlements'))
        history = settlement_history(journal, members)
        if history.empty:
            st.info(tr('No settlements recorded yet.'))
        else:
            columns = ['Date', 'Contract', 'Maturity', 'Contracts', 'Settlement price', 'Settlement P&L', 'Currency', 'Cash status']
            st.dataframe(history[columns],hide_index=True,width='stretch')
            with st.expander(tr('Posting details')):
                st.dataframe(history,hide_index=True,width='stretch')
                st.caption(tr('Effective recorded daily and final settlements. Cash posts only when recorded; '
                    'a value date alone does not post a receipt. Corrections retain the original journal facts. '
                    'Closing-trade P&L and downloaded price observations are separate from this settlement history.'))
    elif view == 'Contract history':
        history = _history(journal, state, members, valued)
        columns = ['Contract', 'Maturity', 'Contracts', 'Status']
        if 'Valuation price' in history:
            columns.append('Valuation price')
        st.dataframe(history[columns], hide_index=True, width='stretch', column_config=column_labels(*columns))
        if active:
            from portfolio_app.interface.views.derivatives.margin_ui import contract_estimates
            contract_estimates(active, key+'rates_')
        st.caption(tr('Contract accounting and price sources'),
                   help=tr('The date under Contract terms is the catalogue review date. The maturity and price have their own dates.'))
        details = history.drop(columns=['Contracts', 'Status'])
        st.dataframe(details, hide_index=True, width='stretch', column_config=column_labels(*details))
    elif view == 'Details':
        st.caption(format_message('{category} · {currency} settlement',
            category=category, currency=balances[0].contract.currency))
        if row is not None:
            left, right = st.columns(2)
            left.metric(tr('Realized P&L'), format_money(realized,currency,signed=True))
            right.metric(tr('Unrealized P&L'), format_money(unrealized,currency,signed=True))
            st.caption(tr('Realized: closed quantities, matched FIFO. Unrealized: open quantities since entry, '
                'including daily settlements. Both exclude costs; pre-snapshot performance is unknown.'))
            st.write('Fees, interest & entered taxes: '+format_money(
                row.unrealized_gain_reporting-realized-unrealized,currency,signed=True))
            amount = row.return_pct
            st.write(tr('Return on initial capital')+' · '+return_percent(amount))
            if investment:
                st.write(format_message('Initial capital: {reference_capital}',
                    reference_capital=format_money(investment.reference_capital, investment.currency)))
                st.write(format_message('Net additional allocation: {allocated_capital}',
                    allocated_capital=format_money(investment.allocated_capital - investment.reference_capital, investment.currency, signed=True)))
                st.caption(row.performance_note)
                st.caption(tr('Attributed account cash is counted once in portfolio value.'))
        if shared and valued is not None and investment.reference_capital > 0:
            rate = valued.attrs.get('account_fx_rates', {}).get(investment.currency)
            if rate and not pd.isna(product['unrealized_gain_reporting']):
                initial = float(investment.reference_capital) * float(rate)
                st.write(tr('Return on initial capital')+' · '+return_percent(
                    100 * product['unrealized_gain_reporting'] / initial))
        if not investment:
            st.caption(tr('Group this contract history as an investment in Accounts & futures to assign capital and cumulative performance.'))
