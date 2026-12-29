"""Manage shared capital separately from trades, settlement and margin."""
from datetime import date
from uuid import uuid4

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.currency_display import reporting_currency
from portfolio_app.interface.shared.language import format_message, option_labels, tr
from portfolio_app.interface.shared.list_ui import ListColumn, render_list
from portfolio_app.interface.shared.money import format_money
from portfolio_app.ledger.futures_strategy import (
    FuturesStrategy, combine_independent, investment_strategy, split_strategy, update_strategy,
)
from portfolio_app.derivatives.derivative_market import investment_label
from portfolio_app.portfolio.holdings import DataError


def _category(allocation, current, key):
    names = {b.id: b.name for b in allocation.buckets} if allocation else {}
    if not names:
        return current
    if current:
        names.setdefault(current, current)
    names[''] = tr('Unassigned')
    return st.selectbox(tr('Capital category'), list(names), index=list(names).index(current if current in names else ''),
                        format_func=names.get, key=key+'category')


def _review(directory, journal, revision, candidate, key):
    from portfolio_app.interface.views.derivatives.accounts_ui import _save_review
    _save_review(directory, journal, revision, candidate, key,
                 review_label=tr('Review strategy'), save_label=tr('Save strategy'))


def strategy_review_rows(before, after):
    previous = {s.id: s for s in before.strategies}
    products = {i.id: i for i in after.investments}
    rows = []
    for pool in after.strategies:
        if previous.get(pool.id) == pool:
            continue
        members = [products[i] for i in pool.members]
        principal = sum(i.allocated_capital for i in members)
        old = previous.get(pool.id)
        when = pool.start
        if pool.funding and (not old or pool.funding != old.funding):
            when = pool.funding[-1].date
        elif old:
            when = pool.end or date.today().isoformat()
        former = old.name if old else products[pool.plan_id].name if pool.plan_id else ''
        rows.append({tr('Strategy'): pool.name, tr('Previous name'): former, tr('Effective date'): when,
                     tr('Products'): ' · '.join(i.name for i in members),
                     tr('Status'): tr('Separate positions') if pool.end else tr('Strategy'),
                     tr('Allocated principal'): format_money(principal if pool.end else principal + pool.net_funding,
                                                            members[0].currency),
                     tr('Cash posting'): tr('None')})
    return rows


def action_panel(label, key):
    opened = st.session_state.get(key, False)
    st.button(tr('Cancel' if opened else label), key=key+'button',
              on_click=st.session_state.__setitem__, args=(key, not opened))
    return opened


def create_strategy(directory, journal, revision, investment, allocation, key):
    used = {i for pool in journal.active_strategies if len(pool.members) > 1 for i in pool.members}
    linked = {p.investment_id for p in journal.positions}
    options = {i.id: i.name for i in journal.investments
               if i.id in linked and i.id not in used and i.id != investment.id
               and (i.account_id, i.currency) == (investment.account_id, investment.currency)}
    if not options or investment.id not in linked:
        return
    key += 'combine_' + investment.id + '_'
    if not action_panel('Combine investments', key+'open'):
        return
    members = st.multiselect(tr('Combine with'), list(options), format_func=options.get, key=key+'members')
    name = st.text_input(tr('Strategy name'), key=key+'name')
    day = st.date_input(tr('Strategy start'), value=date.today(), max_value=date.today(), key=key+'start',
                        help=tr('Use the closing date when the selected allocations first shared capital.'))
    current = investment_strategy(journal, investment.id).bucket_id
    bucket = _category(allocation, current, key)
    if not members or not name.strip():
        return
    try:
        # Keep the draft identity stable between review and save.
        identity = st.session_state.setdefault(key+'id_'+str(revision), 'strategy:'+uuid4().hex)
        pool = FuturesStrategy(identity, name.strip(), (investment.id, *members), day.isoformat(), bucket)
        _review(directory, journal, revision, combine_independent(journal, pool), key)
    except DataError as exc:
        st.info(tr(str(exc)))


def edit_strategy(directory, journal, revision, pool, allocation, key):
    from portfolio_app.interface.views.derivatives.accounts_ui import _money_input
    investments = {i.id: i for i in journal.investments}
    currency = investments[pool.members[0]].currency
    principal = sum((investments[i].allocated_capital for i in pool.members), pool.net_funding)
    st.caption(format_message('Allocated principal · {amount}', amount=format_money(principal, currency)))
    first = investments[pool.members[0]]
    from portfolio_app.derivatives.strategy_cash import strategy_members
    others = (investment_strategy(journal, members[0]) for _, members in strategy_members(journal).values()
              if members[0] != pool.members[0])
    destinations = {s.id: s for s in others if s.id != pool.id
                    and investments[s.members[0]].account_id == first.account_id
                    and investments[s.members[0]].currency == currency}
    actions = ['Strategy & funding']
    if len(pool.members) > 1:
        actions.append('Separate positions')
    if destinations:
        actions.append('Move capital between strategies')
    if pool.funding:
        actions.append('Correct funding')
    action = st.selectbox(tr('Strategy action'), actions, format_func=tr, key=key+'action')
    try:
        from portfolio_app.ledger.futures_strategy import record_strategy
        effective = date.today().isoformat()
        original = journal
        if pool not in journal.active_strategies:
            start = pool.start or st.date_input(tr('Strategy start'), value=date.today(), max_value=date.today(),
                key=key+'opening', help=tr('Select the first confirmed closing balance for this strategy.')).isoformat()
            identity = st.session_state.setdefault(key+'pool_id', 'strategy:'+uuid4().hex)
            journal, pool = record_strategy(journal, pool, identity, start)
        if action == 'Move capital between strategies':
            from portfolio_app.ledger.futures_strategy import transfer_funding
            target = st.selectbox(tr('Destination'), list(destinations), key=key+'destination',
                                  format_func=lambda i: destinations[i].name)
            receiving = destinations[target]
            if receiving not in journal.active_strategies:
                opening = receiving.start or st.date_input(tr('Destination start'), value=date.today(),
                    max_value=date.today(), key=key+'destination_start').isoformat()
                identity = st.session_state.setdefault(key+'destination_id', 'strategy:'+uuid4().hex)
                journal, receiving = record_strategy(journal, receiving, identity, opening)
                target = receiving.id
            value = _money_input(tr('Amount')+f' ({currency})', key+'move')
            if value:
                candidate = transfer_funding(journal, pool.id, target, value, effective)
                _review(directory, original, revision, candidate, key)
            return
        if action == 'Separate positions':
            earliest = max([pool.start, *(c.date for c in pool.funding)])
            effective = st.date_input(tr('Effective date'), min_value=date.fromisoformat(earliest),
                                      max_value=date.today(), key=key+'split_day').isoformat()
            amounts = {i: _money_input(f'{investments[i].name} ({currency})', key+'split_'+i,
                                       str(investments[i].allocated_capital)) for i in pool.members}
            candidate = split_strategy(journal, pool.id, effective, amounts)
        else:
            name = st.text_input(tr('Strategy name'), value=pool.name, key=key+'name')
            bucket = _category(allocation, pool.bucket_id, key)
            corrected = {c.replaces for c in pool.funding}
            current = {i: c for i, c in enumerate(pool.funding, 1) if i not in corrected}
            correction = 0
            reference = ''
            if current and action == 'Correct funding':
                correction = st.selectbox(tr('Funding entry'), list(current), key=key+'entry',
                    format_func=lambda i: current[i].date+' · '+format_money(current[i].amount, currency, signed=True)+f' · #{i}')
                effective = current[correction].date
                reference = current[correction].reference
                amount = _money_input(tr('Corrected amount')+f' ({currency})', key+'fix'+str(correction), str(current[correction].amount))
                if amount == current[correction].amount:
                    correction = amount = 0
            else:
                amount = _money_input(format_message('Funding change ({currency})', currency=currency),
                                      key+'funding', help=tr('Use a positive amount to allocate existing cash or a negative amount to return it to the account.'))
                if amount:
                    earliest = max([pool.start, *(c.date for c in pool.funding)])
                    effective = st.date_input(tr('Effective date'), min_value=date.fromisoformat(earliest),
                                          max_value=date.today(), key=key+'effective').isoformat()
                    from portfolio_app.ledger.account_journal import effective_events
                    entries = {e.id: e for e in effective_events(journal) if e.date == effective and e.currency == currency
                               and first.account_id in (e.account_id, e.other_account_id) and e.amount}
                    if entries:
                        reference = st.selectbox(tr('Related cash entry'), ['', *entries], key=key+'reference',
                            format_func=lambda i: tr('None') if not i else tr(entries[i].kind.capitalize())+' · '+
                            format_money(entries[i].amount, currency))
            if name.strip() != pool.name and any(s.name.casefold() == name.strip().casefold()
                                                   for s in destinations.values()):
                raise DataError('Choose a distinct strategy name for this account.')
            candidate = update_strategy(journal, pool.id, name=name.strip(), bucket_id=bucket, amount=amount,
                                        day=effective, correction=correction, reference=reference)
        _review(directory, original, revision, candidate, key)
    except DataError as exc:
        st.info(tr(str(exc)))


def strategy_summary(display, pool, key, *, products_visible=True, product_key=None):
    currency = reporting_currency()
    matches = display.loc[display.position_id.eq(pool.id)]
    if matches.empty:
        st.info(tr('This futures position no longer exists.'))
        return
    row = matches.iloc[0]
    value, pnl, exposure = st.columns(3)
    value.metric(tr('Strategy value'), format_money(row.current_value_reporting, currency),
                 help=row.get('valuation_detail', ''))
    pnl.metric(tr('Recorded product P&L'), format_money(row.unrealized_gain_reporting, currency, signed=True),
               help=tr('Includes recorded product gains before grouping. Funding changes are excluded.'))
    exposure.metric(tr('Market exposure'), format_money(row.signed_notional_reporting, currency))
    if row.get('valuation_qualified', False):
        st.caption(row.valuation_label, help=row.valuation_detail)
    if not products_visible or pool.id not in display.attrs.get('strategy_products', {}):
        return
    st.markdown(tr('**Products · recorded history**'))
    products = display.attrs['strategy_products'][pool.id]
    columns = [ListColumn('name', tr('Investment'), secondary='valuation_label', secondary_help='valuation_detail'),
               ListColumn('contracts', tr('Contracts'), numeric=True, decimals=0),
               ListColumn('signed_notional_reporting', 'Exposure', numeric=True),
               ListColumn('unrealized_gain_reporting', tr('Net P&L') + f' ({currency})', numeric=True, signed=True)]
    rows = [{field: None if pd.isna(value) else value for field, value in item.items()} for item in products]
    for item in rows:
        item['id'] = item['position_id']
    render_list(rows, columns, key=key+'comparison', context=key, title=tr('Products'),
                on_open=lambda event: st.session_state.__setitem__(product_key or key+'product', event['id']))
    if not row.history_complete:
        st.caption(tr('History begins with a position snapshot. Earlier gains, losses and costs remain unknown.'))


def strategy_detail(directory, journal, revision, valued, pool, allocation, editing):
    from portfolio_app.derivatives.futures_investments import investment_positions
    from portfolio_app.interface.views.derivatives.accounts_ui import _key
    from portfolio_app.interface.views.derivatives.investment_detail_ui import render_investment_detail
    key = _key(directory) + 'strategy_detail_' + pool.id + '_'
    names = {i.id: i.name for i in journal.investments if i.id in pool.members}
    if st.session_state.get('position_edit_detail_requested'):
        st.session_state[key+'product'] = None
        st.session_state[key+'edit'] = editing
        st.session_state['position_edit_detail_requested'] = False
    selected = st.session_state.get(key+'product')
    if selected in names:
        st.button(format_message('Back to {name}', name=pool.name), key=key+'back',
                  on_click=st.session_state.__setitem__, args=(key+'product', None))
        render_investment_detail(directory, journal, revision, valued, selected, allocation=allocation)
        return
    from portfolio_app.interface.views.positions.position_detail import position_header
    with position_header(pool.name):
        editing_strategy = action_panel('Edit strategy', key+'edit')
    if editing_strategy:
        edit_strategy(directory, journal, revision, pool, allocation, key+str(revision))
        return
    views = ['History', 'Key metrics', 'Performance', 'Transactions', 'Details']
    view = st.segmented_control(tr('Position detail view'), views, format_func=option_labels(),
                                default='Key metrics', required=True, key=key+'view', label_visibility='collapsed')
    from portfolio_app.ledger.account_journal import replay
    state = replay(journal)
    if valued is not None:
        strategy_summary(investment_positions(valued, journal, state=state), pool, key,
                         products_visible=view == 'Key metrics')
    if view == 'Transactions':
        _transactions(journal, pool, names, key)
    elif view == 'Details':
        from portfolio_app.derivatives.strategy_policy import load_policy
        unit = next(i.currency for i in journal.investments if i.id == pool.members[0])
        st.caption(tr('Strategy start') + ' · ' + pool.start)
        for i in journal.investments:
            if i.id in names:
                st.write(i.name+' · '+tr('Initial capital')+' '+format_money(i.reference_capital, unit))
        try:
            reserve = load_policy(directory)[0].history(pool.planning_key)
            if reserve:
                for band in reserve.bands:
                    st.caption(band.effective+' · '+tr('Target (%)')+f' {band.target:.2%}')
        except DataError as error:
            st.caption(str(error))
    elif view == 'History':
        _history(directory, journal, revision, pool, key, state)
    elif view == 'Performance':
        compare_products(directory, journal, revision, pool, key, product_key=key+'product', state=state)


def compare_products(directory, journal, revision, pool, key, *, product_key=None, state=None, edit_request=None):
    from datetime import timedelta
    from portfolio_app.interface.shared.number_format import return_percent
    from portfolio_app.interface.shared.planning_ui import plan_preview
    from portfolio_app.performance.history_observations import load_observations
    from portfolio_app.performance.strategy_performance import latest_strategy_close, strategy_performance
    from portfolio_app.ledger.futures_strategy import starts_before_trading
    from portfolio_app.interface.shared.language import display_date
    if not pool.start:
        st.info(tr('Confirm the strategy start in Edit strategy to calculate returns.'))
        if edit_request:
            st.button(tr('Set strategy start'), key=key+'confirm_start',
                      on_click=st.session_state.__setitem__, args=edit_request)
        return
    opening = date.fromisoformat(pool.start)
    latest = date.fromisoformat(pool.end) if pool.end else date.today()
    from_trade = starts_before_trading(journal, pool)
    if opening > latest or opening == latest and not from_trade:
        st.caption(tr('Performance needs a closing date after the strategy start.'))
        return
    from portfolio_app.derivatives.strategy_policy import load_policy
    native = next(i.currency for i in journal.investments if i.id == pool.members[0])
    unit = reporting_currency()
    if unit != native and st.toggle(tr('Show settlement currency'), key=key+'native'):
        unit = native
    from portfolio_app.performance.history_view import PERIODS, period_start
    period = st.segmented_control(tr('Period'), [*PERIODS, 'Custom'], required=True, default='All',
                                  format_func=tr, key=key+'period', label_visibility='collapsed')
    custom = period == 'Custom'
    try:
        observations, prices = load_observations(directory)
        suggested = latest
        if state is not None and not pool.end:
            suggested = latest_strategy_close(journal, pool, state, observations, unit, latest) or latest
        if suggested == opening and not from_trade:
            suggested = latest
        if custom:
            left, right = st.columns(2)
            inception = from_trade and left.toggle(tr('Since first trade'), value=True, key=key+'inception',
                disabled=opening == latest, help=tr('Start with principal before the first trade, including opening-day profit, loss and fees.'))
            start = None if inception else left.date_input(tr('Opening close'), value=opening, min_value=opening,
                                max_value=latest-timedelta(days=1), key=key+'start_close')
            earliest = opening if inception else start + timedelta(days=1)
            end = right.date_input(tr('Closing date'), value=max(earliest, suggested), min_value=earliest,
                                   max_value=latest, key=key+'end')
        else:
            end = suggested
            start = period_start(period, end, opening)
            if from_trade and start == opening:
                start = None
        headline = st.container()
        policy, version = load_policy(directory)
        reserve = policy.history(pool.planning_key)
        recorded = reserve and st.radio(tr('Collateral basis'), ['Dated targets', 'Fixed rate'],
                                        format_func=tr, horizontal=True, key=key+'recorded') == 'Dated targets'
        rate = None if recorded else st.number_input(tr('Compare at (% of notional)'), value=25., min_value=.01, key=key+'rate',
                                      help=tr('A constant comparison rate for this period. It does not change funding.')) / 100
        signature = revision, prices, start, end, custom, rate, pool, version, unit
        saved = st.session_state.get(key+'result')
        result = plan_preview(key+'result', signature, saved is None or saved[0] != signature,
                              lambda: strategy_performance(journal, pool, observations, end.isoformat(), rate,
                                                           opening_date=start.isoformat() if start else None,
                                                           align_opening=not custom, reserve=reserve, reporting=unit))
    except DataError as exc:
        st.info(tr(str(exc)))
        return
    if not result:
        return
    with headline:
        dates = display_date(date.fromisoformat(result.history[0][0]))+' – '+display_date(end)
        if start is None:
            dates = tr('Since first trade')+' · '+dates
        if end == suggested and suggested < latest:
            dates += ' · '+tr('Latest available close')
        st.caption(dates)
        currency = result.currency
        gain, twr, irr = st.columns(3)
        gain.metric(tr('Period gain'), format_money(result.gain, currency, signed=True, missing=tr('Unavailable')))
        twr.metric(tr('Cumulative TWR'), return_percent(100*result.twr) if result.twr is not None else tr('Unavailable'))
        irr.metric(tr('Annualized XIRR'), return_percent(100*result.xirr) if result.xirr is not None else tr('Unavailable'),
                   help=tr('Uses the full strategy history through the selected close.'))
        for issue in dict.fromkeys((result.issue, result.xirr_issue)):
            if issue:
                stamp = result.issue_date if issue == result.issue else ''
                st.caption(' · '.join(filter(None, (stamp, tr(str(issue))))))
    contracts = {c.id: c for c in journal.contracts}
    members = {p.investment_id: contracts[p.contract_id] for p in journal.positions}
    names = {i.id: investment_label(members[i.id], i.name) for i in journal.investments if i.id in pool.members}
    rows = []
    products = result.products
    by_expiry = st.segmented_control(tr('Compare by'), ['Product', 'Expiry'], default='Product',
                                    required=True, format_func=tr, key=key+'expiries') == 'Expiry'
    if by_expiry:
        products = result.contracts
        names = {p.id: f'{names[p.investment_id]} · {contracts[p.contract_id].expiry}'
                 for p in journal.positions if p.investment_id in pool.members}
    for product in products:
        rows.append(dict(id=product.member, name=names[product.member], days=product.active_days,
                         **{key: float(value) if value is not None else None for key, value in (
                             ('gain', product.gain), ('target', product.average_target),
                             ('ratio', product.relative_pct), ('contribution', product.contribution_pp))}))
    if unit != native and result.fx_gain is not None:
        rows.append(dict(name=tr('FX on shared principal'), gain=float(result.fx_gain),
                         contribution=float(result.fx_pp) if result.fx_pp is not None else None))
    columns = [
        ListColumn('name', tr('Investment')),
        ListColumn('gain', tr('Net P&L') + f' ({currency})', numeric=True, signed=True),
        ListColumn('target', tr('Avg. target') + f' ({currency})', numeric=True,
                   help=tr('Mean daily peak target on active days, using opening marks and execution prices for added units.')),
        ListColumn('ratio', tr('P&L / target (%)'), numeric=True, signed=True,
                   help=tr('Period profit or loss divided by average target collateral. This is a funding scenario.')),
        ListColumn('contribution', tr('Contribution (pp)'), numeric=True, signed=True,
                   help=tr('Contribution to cumulative strategy return, in percentage points.')),
        ListColumn('days', tr('Active days'), numeric=True, decimals=0),
    ]
    def open_product(event):
        member = event['id']
        if by_expiry:
            member = next(p.investment_id for p in journal.positions if p.id == member)
        st.session_state[product_key] = member

    render_list(rows, columns, key=key+'performance', context=key, title=tr('Product comparison'),
                on_open=open_product if product_key else None)
    if any(p.active_days and p.average_target is None for p in result.products):
        st.caption(tr('Missing prices, FX or dated rates prevent a collateral comparison.'))


def _transactions(journal, pool, names, key):
    from portfolio_app.ledger.account_journal import effective_events
    owners = {p.id: p for p in journal.positions if p.investment_id in names}
    contracts = {c.id: c for c in journal.contracts}
    selected = st.multiselect(tr('Products'), list(names), format_func=names.get, key=key+'filter')
    unit = next(i.currency for i in journal.investments if i.id == pool.members[0])
    rows = []
    if not selected:
        from portfolio_app.ledger.futures_strategy import funding_history
        try:
            _, changes = funding_history(journal, pool)
        except DataError as error:
            st.info(tr(str(error)))
            changes = pool.effective_funding
        rows.extend(dict(day=f.date, name=pool.name, action=tr('Funding'), amount=float(f.amount)) for f in changes)
    for event in effective_events(journal):
        position = owners.get(event.position_id)
        if not position or selected and position.investment_id not in selected:
            continue
        contract = contracts[position.contract_id]
        rows.append(dict(day=event.date, name=names[position.investment_id], expiry=contract.expiry,
                         action=tr(event.kind.replace('_', ' ').capitalize()), quantity=event.quantity or None,
                         price=float(event.price) if event.price is not None else None,
                         amount=float(event.amount) if event.amount and event.currency in ('', unit) else None))
    columns = [ListColumn('day', tr('Date')), ListColumn('name', tr('Product'), secondary='expiry'),
               ListColumn('action', tr('Action')), ListColumn('quantity', tr('Contracts'), numeric=True, decimals=0),
               ListColumn('price', tr('Price'), numeric=True), ListColumn('amount', unit, numeric=True)]
    render_list(sorted(rows, key=lambda row: row['day'], reverse=True), columns, key=key+'transactions',
                context=key, title=tr('Transactions'))


def _history(directory, journal, revision, pool, key, state):
    import plotly.graph_objects as go
    from portfolio_app.interface.shared.charts import chart_config, style_figure
    from portfolio_app.interface.shared.planning_ui import plan_preview
    from portfolio_app.performance.history_observations import load_observations
    from portfolio_app.performance.history_view import PERIODS, period_start
    from portfolio_app.performance.strategy_performance import latest_strategy_close, strategy_performance
    unit = reporting_currency()
    period = st.segmented_control(tr('Period'), PERIODS, default='All', required=True,
                                  format_func=tr, key=key+'history_period', label_visibility='collapsed')
    try:
        observations, prices = load_observations(directory)
        today = date.today()
        last = latest_strategy_close(journal, pool, state, observations, unit, today) or today
        end = last.isoformat()
        signature = revision, prices, end, unit, pool
        previous = st.session_state.get(key+'history')
        result = plan_preview(key+'history', signature, previous is None or previous[0] != signature,
            lambda: strategy_performance(journal, pool, observations, end, reporting=unit))
    except DataError as error:
        st.info(tr(str(error)))
        return
    first = period_start(period, last, date.fromisoformat(pool.start)).isoformat()
    days, equity, principal = zip(*(point for point in result.history if point[0] >= first))
    fig = go.Figure()
    for name, values in ((tr('Strategy value'), equity), (tr('Allocated principal'), principal)):
        fig.add_scatter(x=days, y=[float(v) if v is not None else None for v in values], name=name,
                        mode='lines+markers', marker_size=3, connectgaps=False)
    fig.update_layout(height=310, hovermode='x unified', yaxis_title=unit, legend_orientation='h',
                      margin=dict(l=0, r=0, b=0, t=10))
    st.plotly_chart(style_figure(fig), config=chart_config(zoom=True), key=key+'chart')
    if None in equity:
        st.caption(tr('Gaps indicate missing closing values.'))
