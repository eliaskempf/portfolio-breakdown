"""Manage shared capital separately from trades, settlement and margin."""
from datetime import date
from uuid import uuid4

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.currency_display import reporting_currency
from portfolio_app.interface.shared.language import format_message, tr
from portfolio_app.interface.shared.list_ui import ListColumn, render_list
from portfolio_app.interface.shared.money import format_money
from portfolio_app.ledger.futures_strategy import (
    FuturesStrategy, combine_investments, split_strategy, update_strategy,
)
from portfolio_app.portfolio.holdings import DataError


def _category(allocation, current, key):
    names = {b.id: b.name for b in allocation.buckets} if allocation else {}
    if not names:
        return current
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
        if old:
            when = pool.end or (pool.funding[-1].date if pool.funding != old.funding else date.today().isoformat())
        rows.append({tr('Strategy'): pool.name, tr('Effective date'): when,
                     tr('Products'): ' · '.join(i.name for i in members),
                     tr('Status'): tr('Separate positions') if pool.end else tr('Shared capital'),
                     tr('Allocated principal'): format_money(principal if pool.end else principal + pool.net_funding,
                                                            members[0].currency),
                     tr('Cash posting'): tr('None')})
    return rows


def create_strategy(directory, journal, revision, investment, allocation, key):
    used = {i for pool in journal.active_strategies for i in pool.members}
    linked = {p.investment_id for p in journal.positions}
    options = {i.id: i.name for i in journal.investments
               if i.id in linked and i.id not in used and i.id != investment.id
               and (i.account_id, i.currency) == (investment.account_id, investment.currency)}
    if not options or investment.id not in linked:
        return
    key += 'combine_' + investment.id + '_'
    if not st.toggle(tr('Combine investments'), key=key+'open',
                     help=tr('Share capital with other investments in this account and currency.')):
        return
    members = st.multiselect(tr('Combine with'), list(options), format_func=options.get, key=key+'members')
    name = st.text_input(tr('Strategy name'), key=key+'name')
    day = st.date_input(tr('Strategy start'), value=date.today(), max_value=date.today(), key=key+'start',
                        help=tr('Use the closing date when the selected allocations first shared capital.'))
    current = next(p.bucket_id for p in journal.positions if p.investment_id == investment.id)
    bucket = _category(allocation, current, key)
    if not members or not name.strip():
        return
    try:
        # Keep the draft identity stable between review and save.
        identity = st.session_state.setdefault(key+'id_'+str(revision), 'strategy:'+uuid4().hex)
        pool = FuturesStrategy(identity, name.strip(), (investment.id, *members), day.isoformat(), bucket)
        _review(directory, journal, revision, combine_investments(journal, pool), key)
    except DataError as exc:
        st.info(str(exc))


def edit_strategy(directory, journal, revision, pool, allocation, key):
    from portfolio_app.interface.views.derivatives.accounts_ui import _money_input
    investments = {i.id: i for i in journal.investments}
    currency = investments[pool.members[0]].currency
    principal = sum((investments[i].allocated_capital for i in pool.members), pool.net_funding)
    st.caption(format_message('Allocated principal · {amount}', amount=format_money(principal, currency)))
    split = st.toggle(tr('Separate positions'), key=key+'split',
                      help=tr('Allocate principal back to the products. Trades and broker cash stay unchanged.'))
    try:
        effective = date.today().isoformat()
        if split:
            amounts = {i: _money_input(f'{investments[i].name} ({currency})', key+'split_'+i,
                                       str(investments[i].allocated_capital)) for i in pool.members}
            candidate = split_strategy(journal, pool.id, effective, amounts)
        else:
            name = st.text_input(tr('Strategy name'), value=pool.name, key=key+'name')
            bucket = _category(allocation, pool.bucket_id, key)
            amount = _money_input(format_message('Funding change ({currency})', currency=currency),
                                  key+'funding', help=tr('Use a positive amount to allocate existing cash or a negative amount to return it to the account.'))
            if amount:
                earliest = pool.funding[-1].date if pool.funding else pool.start
                effective = st.date_input(tr('Effective date'), min_value=date.fromisoformat(earliest),
                                      max_value=date.today(), key=key+'effective').isoformat()
            candidate = update_strategy(journal, pool.id, name=name.strip(), bucket_id=bucket, amount=amount, day=effective)
        _review(directory, journal, revision, candidate, key)
    except DataError as exc:
        st.info(str(exc))


def strategy_summary(display, pool, key):
    currency = reporting_currency()
    row = display.loc[display.position_id.eq(pool.id)].iloc[0]
    value, pnl, exposure = st.columns(3)
    value.metric(tr('Strategy value'), format_money(row.current_value_reporting, currency),
                 help=row.get('valuation_detail', ''))
    pnl.metric(tr('Recorded product P&L'), format_money(row.unrealized_gain_reporting, currency, signed=True),
               help=tr('Includes recorded product gains before grouping. Funding changes are excluded.'))
    exposure.metric(tr('Market exposure'), format_money(row.signed_notional_reporting, currency))
    if row.get('valuation_qualified', False):
        st.caption(row.valuation_label, help=row.valuation_detail)
    st.markdown(tr('**Products · recorded history**'))
    products = display.attrs['strategy_products'][pool.id]
    columns = [ListColumn('name', tr('Investment'), secondary='valuation_label', secondary_help='valuation_detail'),
               ListColumn('contracts', tr('Contracts'), numeric=True, decimals=0),
               ListColumn('signed_notional_reporting', 'Exposure', numeric=True),
               ListColumn('unrealized_gain_reporting', tr('Net P&L') + f' ({currency})', numeric=True, signed=True)]
    rows = [{field: None if pd.isna(value) else value for field, value in item.items()} for item in products]
    render_list(rows, columns, key=key+'comparison', context=key, title=tr('Products'))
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
    st.subheader(pool.name)
    if st.toggle(tr('Edit strategy'), key=key+'edit'):
        edit_strategy(directory, journal, revision, pool, allocation, key+str(revision))
        return
    if valued is not None:
        strategy_summary(investment_positions(valued, journal), pool, key)
        compare_products(directory, journal, revision, pool, key)
    for identity, name in names.items():
        st.button(name, key=key+identity, icon=':material/arrow_forward:',
                  on_click=st.session_state.__setitem__, args=(key+'product', identity))


def compare_products(directory, journal, revision, pool, key):
    """Historical metrics are requested explicitly, not on every account rerun."""
    if not st.toggle(tr('Compare performance'), key=key+'compare'):
        return
    from datetime import timedelta
    from portfolio_app.interface.shared.number_format import return_percent
    from portfolio_app.interface.shared.planning_ui import plan_preview
    from portfolio_app.performance.history_observations import load_observations
    from portfolio_app.performance.strategy_performance import strategy_performance
    opening = date.fromisoformat(pool.start)
    latest = date.fromisoformat(pool.end) if pool.end else date.today()
    if opening >= latest:
        st.caption(tr('Performance needs a closing date after the strategy start.'))
        return
    left, right = st.columns(2)
    end = left.date_input(tr('Closing date'), value=latest, min_value=opening+timedelta(days=1),
                          max_value=latest, key=key+'end')
    rate = right.number_input(tr('Compare at (% of notional)'), value=25., min_value=.01, key=key+'rate',
                              help=tr('A constant comparison rate for this period. It does not change funding.'))
    st.caption(format_message('From close {start} · settlement currency', start=pool.start))
    try:
        observations, prices = load_observations(directory)
        result = plan_preview(key+'result', (revision, prices, end, rate, pool),
                              st.button(tr('Calculate performance'), key=key+'calculate'),
                              lambda: strategy_performance(journal, pool, observations, end.isoformat(), rate/100))
    except DataError as exc:
        st.info(str(exc))
        return
    if not result:
        return
    currency = result.currency
    gain, twr, irr = st.columns(3)
    gain.metric(tr('Period gain'), format_money(result.gain, currency, signed=True, missing=tr('Unavailable')))
    twr.metric(tr('Cumulative TWR'), return_percent(100*result.twr) if result.twr is not None else tr('Unavailable'))
    irr.metric(tr('Annualized XIRR'), return_percent(100*result.xirr) if result.xirr is not None else tr('Unavailable'))
    for issue in dict.fromkeys((result.issue, result.xirr_issue)):
        if issue:
            st.caption(tr(str(issue)))
    names = {i.id: i.name for i in journal.investments}
    rows = []
    for product in result.products:
        rows.append(dict(id=product.member, name=names[product.member], days=product.active_days,
                         **{key: float(value) if value is not None else None for key, value in (
                             ('gain', product.gain), ('target', product.average_target),
                             ('ratio', product.relative_pct), ('contribution', product.contribution_pp))}))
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
    render_list(rows, columns, key=key+'performance', context=key, title=tr('Product comparison'))
    if any(p.active_days and p.average_target is None for p in result.products):
        st.caption(tr('Missing daily marks · average collateral unavailable'))
