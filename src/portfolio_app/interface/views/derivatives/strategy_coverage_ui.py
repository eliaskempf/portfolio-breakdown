"""Current holdings, saved targets and collateral for each managed strategy."""
from datetime import date

import streamlit as st

from portfolio_app.derivatives.planning_contracts import bind_recorded
from portfolio_app.derivatives.strategy_cash import coverage, planned_releases, releases, snapshot, strategy_members
from portfolio_app.interface.views.derivatives.planning_listing_ui import planning_data
from portfolio_app.interface.shared.language import localized_dialog, tr
from portfolio_app.interface.shared.list_ui import ListColumn, render_list
from portfolio_app.interface.shared.money import format_money
from portfolio_app.interface.views.derivatives.margin_ui import render_buffer
from portfolio_app.interface.views.derivatives.strategy_policy_ui import release_options
from portfolio_app.portfolio.holdings import DataError


@localized_dialog('Contract details', width='large')
def _details(directory, journal, revision, valued, allocation, leg, unit):
    if leg.position:
        from portfolio_app.interface.views.derivatives.investment_detail_ui import render_investment_detail
        render_investment_detail(directory, journal, revision, valued, leg.position, allocation=allocation)
        return
    st.subheader(leg.name)
    if leg.unavailable:
        st.info(tr(leg.unavailable))
        return
    st.caption(tr('Eurex settlement')+' · '+leg.settlement_day if leg.settlement_day else tr('Planning only'))
    price, point, margin = st.columns(3)
    price.metric(tr('Planning price'), leg.spec.mark)
    point.metric(tr('Currency per index point'), format_money(leg.spec.multiplier, unit))
    margin.metric(tr('Initial margin per contract'), format_money(leg.spec.margin, unit))


def _contracts(pool, key):
    unit = pool.account[1]
    rows = [dict(id=leg.spec.id, name=leg.name, status=tr('Unavailable') if leg.unavailable else tr('Planning only') if not leg.position else '',
                 quantity=leg.quantity, target=leg.saved, change=leg.saved-leg.quantity,
                 gross=abs(leg.quantity)*leg.unit/100, planned=abs(leg.saved)*leg.unit/100)
            for leg in pool.legs]
    columns = [ListColumn('name', tr('Contract'), secondary='status'),
               ListColumn('quantity', tr('Current quantity'), numeric=True, decimals=0),
               ListColumn('target', tr('Target quantity'), numeric=True, decimals=0),
               ListColumn('change', tr('Change'), numeric=True, decimals=0, signed=True, color_signed=False),
               ListColumn('gross', tr('Gross notional')+f' ({unit})', numeric=True)]
    if any(row['change'] for row in rows):
        columns.append(ListColumn('planned', tr('Target notional')+f' ({unit})', numeric=True))
    render_list(rows, columns, key=key+'legs', context=key, title=tr('Strategy contracts'),
                on_open=lambda event: st.session_state.__setitem__(key+'open', event['id']))
    selected = st.session_state.pop(key+'open', None)
    return next((leg for leg in pool.legs if leg.spec.id == selected), None)


def _collateral(pool, state, target, now, later, planned, status, key):
    unit = pool.account[1]
    capital, cash, buffer, release = st.columns(4)
    capital.metric(tr('Strategy value'), format_money(pool.equity/100, unit))
    cash.metric(tr('Cash collateral'), format_money(pool.cash/100, unit),
                help=tr('Allocated cash after pending debits and open losses. Excludes pending receipts and open gains.'))
    with buffer:
        render_buffer(pool, state)
    release.metric(tr('Planned release'), format_money(planned/100, unit),
                   help=tr('Uses saved contract targets and funding settings. A different futures allocation can change the release.'))
    band = pool.band
    high = '—' if band.upper is None else f'{band.upper:.2%}'
    st.caption(tr('Minimum / target / upper')+f' · {band.minimum:.2%} / {band.target:.2%} / {high}'
               +' · **'+tr('Excess cash')+'** · '+release_options()[pool.reserve.release]
               +(' · '+status if status else ''))
    scenarios = [(tr('Current holdings'), coverage(pool, {}), now)]
    if not target.matches:
        scenarios.append((tr('After trades'), target, later))
    rows = [dict(name=label, gross=level.gross/100, ratio=100*level.usable/level.gross if level.gross else None,
                 minimum=level.to_minimum/100, target=level.to_target/100, excess=level.excess/100,
                 release=release/100) for label, level, release in scenarios]

    def amount(field, title, help=''):
        return ListColumn(field, title+f' ({unit})', numeric=True, help=help)

    columns = [ListColumn('name', tr('Scenario')), amount('gross', tr('Gross notional')),
               ListColumn('ratio', tr('Cash (%)'), numeric=True), amount('minimum', tr('To minimum')),
               amount('target', tr('To target')), amount('excess', tr('Above upper')),
               amount('release', tr('Releasable'),
                      tr('Before applying release rules. After trades assumes the target is filled.'))]
    render_list(rows, columns, key=key+'cash', context=key, title=tr('Strategy collateral'))


def render_coverage(directory, journal, revision, state, valued, allocation, key, policy):
    try:
        if isinstance(policy, DataError):
            raise policy
        day = date.today().isoformat()
        policy = bind_recorded(policy, strategy_members(journal), state)
        listings = planning_data(policy, day)
        if listings is None:
            return
        pools, accounts = snapshot(journal, state, valued, policy, day, listings=listings)
        if not pools:
            st.caption(tr('No active strategy targets.'))
        targets = {p.reserve.id: coverage(p, {leg.spec.id: leg.saved for leg in p.legs}) for p in pools}
        # Allocate account-wide release capacity once, before rendering individual strategies.
        now = releases(pools, accounts, targets, automate=False)
        later = releases(pools, accounts, targets, conditional=True, automate=False)
        planned = planned_releases(pools, accounts, targets, policy.priority)
        awaiting = {p.account for p in pools if not targets[p.reserve.id].matches}
        names = {account.id: account.name for account in journal.accounts}
        for index, pool in enumerate(pools):
            if index:
                st.divider()
            i = pool.reserve.id
            group = key+i+'_'
            account = accounts[pool.account]
            with st.container():
                st.subheader(pool.name + ' · ' + names[pool.account[0]])
                status = ''
                if policy.priority == 'off':
                    status = tr('Funding off')
                elif pool.reserve.release != 'keep' and pool.account in awaiting:
                    status = tr('Waiting for target quantities in this account')
                _collateral(pool, state, targets[i], now[i], later[i], planned[i], status, group)
                if issue := targets[i].issue or account.issue:
                    st.caption(tr(issue))
                if account.pending:
                    st.caption(tr('Pending payments prevent releases.'))
                if leg := _contracts(pool, group):
                    _details(directory, journal, revision, valued, allocation, leg, pool.account[1])
    except DataError as error:
        st.info(tr(str(error)))
    with st.container(horizontal=True):
        for label, section, suffix in [(tr('Edit futures targets'), 'Futures targets', 'policy'),
                                       (tr('Funding settings'), 'Funding', 'funding')]:
            st.button(label, key=key+suffix, on_click=st.session_state.update,
                      kwargs={'main_tabs': 'Rebalance', 'rebalance_tabs': 'Targets', 'exposure_target_mode': section})
