"""Contract estimates and broker account snapshots have separate scopes and actions."""
from datetime import datetime, timedelta, timezone
import os

import pandas as pd
import streamlit as st

from portfolio_app.derivatives.contract_margin import IBKR_URL, public_margins
from portfolio_app.derivatives.derivative_market import _known_product
from portfolio_app.derivatives.margin_sources import broker_snapshot, gateway_accounts, prisma_initial
from portfolio_app.interface.shared.background_ui import status_fragment
from portfolio_app.interface.shared.language import tr
from portfolio_app.interface.shared.money import format_money
from portfolio_app.portfolio.holdings import DataError


def _verified(contract):
    try:
        _known_product(contract)
        return True
    except DataError:
        return False


def _overnight(poll, refresh=False):
    if st.session_state.get('live_margin_data', False):
        book, pending, failed = public_margins.read(refresh=refresh)
    else:
        book, pending, failed = st.session_state.get('offline_margin_table'), False, False
    if pending:
        poll(.6)
    stale = failed or bool(book and datetime.now(timezone.utc)-book.observed > timedelta(hours=24))
    return book, pending, stale


def render_buffer(pool, state):
    from portfolio_app.derivatives.strategy_cash import maintenance_buffer

    @status_fragment()
    def metric(poll):
        held = [leg for leg in pool.legs if leg.quantity]
        book, pending, stale = None, False, False
        reason = None
        if pool.account in state.unknown_cash:
            reason = tr('Verify posted cash and strategy allocations.')
        elif any(leg.expired for leg in held):
            reason = tr('Review the expiry and settlement status.')
        elif held and all(_verified(state.positions[leg.position].contract) for leg in held):
            book, pending, stale = _overnight(poll)
        amount = maintenance_buffer(pool, state, book)
        help_text = tr('Cash collateral minus estimated overnight maintenance on current holdings. Excludes account offsets.')
        if book:
            help_text += ' IBKR · '+tr('Retrieved')+' '+book.observed.strftime('%d %b %Y %H:%M UTC')
        if amount is None:
            text = '…' if pending else tr('Unavailable')
            if not pending:
                help_text += ' '+(reason or tr('Maintenance estimate needs rates for every open contract.'))
        else:
            text = ('≈ ' if held else '') + format_money(amount, pool.account[1])
        st.metric(tr('Maintenance buffer'), text, help=help_text)
        if stale and amount is not None:
            st.caption(tr('Stale estimates'))
    metric()


def overnight_view(key, render):
    """Poll only the mounted public table. No account data enters the price worker."""
    live = st.session_state.get('live_margin_data', False)

    @status_fragment()
    def panel(poll):
        with st.container(horizontal=True, vertical_alignment='center'):
            st.markdown('**'+tr('Overnight estimates')+'**', help=tr(
                'IBKR publishes rates per contract and direction. Position estimates exclude account offsets and broker adjustments.'))
            refresh = live and st.button(tr('Refresh margins'), icon=':material/refresh:', key=key+'refresh')
            book, pending, stale = _overnight(poll, refresh)
            if pending:
                st.caption(tr('Updating margins…'))
            if book:
                stamp = book.observed.strftime('%d %b %Y %H:%M UTC')
                st.caption(f'[IBKR]({IBKR_URL}) · '+tr('Retrieved')+' '+stamp)
        if stale:
            st.caption(tr('Stale estimates') if book else tr('Margin estimates unavailable'))
        elif not book and not pending:
            st.caption(tr('No offline margin estimates.'))
        render(book, stale or pending)
    panel()


def contract_estimates(balances, key, *, owners=None):
    active = [b for b in balances if b.quantity]
    if not active:
        st.caption(tr('No open contracts.'))
        return

    def render(book, stale):
        rows = []
        for b in active:
            c = b.contract
            pair = book.lookup(c, b.quantity) if book else None
            initial = pair.initial if pair else None
            maintenance = pair.maintenance if pair else None
            row = {tr('Account'): owners[b.spec.account_id]} if owners else {}
            row.update({tr('Contract'): c.product+' · '+c.expiry, tr('Contracts'): b.quantity,
                        tr('Initial / contract'): format_money(initial, c.currency),
                        tr('Maintenance / contract'): format_money(maintenance, c.currency),
                        tr('Initial total'): format_money(initial*abs(b.quantity) if pair else None, c.currency),
                        tr('Maintenance total'): format_money(maintenance*abs(b.quantity) if pair else None, c.currency)})
            rows.append(row)
        st.dataframe(pd.DataFrame(rows), hide_index=True, width='stretch')
        if book and any(book.lookup(b.contract, b.quantity) is None for b in active):
            st.caption(tr('— No matching overnight rate for the open contract.'))
    if any(_verified(b.contract) for b in active):
        overnight_view(key, render)
    else:
        st.caption(tr('No matching Eurex specifications.'))
        return
    if owners and st.session_state.get('live_margin_data'):
        _prisma_panel([b for b in active if _verified(b.contract)], key)


def _prisma_panel(active, key):
    with st.popover(tr('Eurex initial margin'), icon=':material/calculate:'):
        if not os.environ.get('EUREX_CPME_API_KEY'):
            st.caption(tr('Set EUREX_CPME_API_KEY to use the Eurex simulation.'))
            st.link_button(tr('Get an API key'), 'https://console.developer.deutsche-boerse.com/apis')
            return
        choices = {(b.contract.id, 1 if b.quantity > 0 else -1): b.contract for b in active}
        def label(i):
            c = choices[i]
            return f'{c.product} · {c.expiry} · '+tr('Long' if i[1] > 0 else 'Short')
        item = st.selectbox(tr('Contract and side'), list(choices), format_func=label, key=key+'contract')
        st.caption(tr('Send the product, expiry, currency and one signed contract to Eurex.'))
        if st.button(tr('Simulate one contract'), key=key+'prisma'):
            try:
                day, amount = prisma_initial(choices[item], item[1])
                st.metric(tr('Eurex initial margin'), format_money(amount, choices[item].currency))
                st.caption('Eurex Prisma · '+day.isoformat())
            except DataError as error:
                st.warning(tr(str(error)))


def planning_estimate(contract, sides, key):
    """Copy only on request, conservatively covering all allowed directions."""
    if not _verified(contract):
        return

    def render(book, stale):
        if not book:
            return
        pairs = [book.lookup(contract, sign) for sign in sides]
        for sign, pair in zip(sides, pairs):
            side = tr('Long' if sign > 0 else 'Short')
            if not pair:
                st.caption(side+' · '+tr('Unavailable'))
                continue
            st.caption(side+' · '+tr('Initial')+' '+format_money(pair.initial, contract.currency)
                       +' · '+tr('Maintenance')+' '+format_money(pair.maintenance, contract.currency))
        if all(pairs) and not stale:
            value = float(max(pair.initial for pair in pairs))
            if st.button(tr('Use higher initial margin' if len(pairs) > 1 else 'Use initial margin'),
                         key=key+'copy', on_click=st.session_state.__setitem__, args=(key+'margin', value)):
                st.rerun()
    overnight_view(key+'rates_', render)


def import_account(journal, account, key):
    """Return a review candidate only. No account credentials or authentication flows."""
    st.caption(tr('Sign in to the local IBKR Client Portal Gateway.'))
    if st.button(tr('Load IBKR accounts'), key=key+'load'):
        st.session_state.pop(key+'snapshot', None)
        st.session_state.pop(key+'accounts', None)
        st.session_state[key+'accounts'] = gateway_accounts()
    if not (accounts := st.session_state.get(key+'accounts')):
        return
    choice = st.selectbox(tr('IBKR account'), accounts, index=None, key=key+'broker')
    if not choice:
        st.session_state.pop(key+'snapshot', None)
        return
    if st.button(tr('Fetch account margin'), key=key+'fetch'):
        st.session_state.pop(key+'snapshot', None)
        st.session_state[key+'snapshot'] = choice, broker_snapshot(choice)
    result = st.session_state.get(key+'snapshot')
    if not result or result[0] != choice:
        st.session_state.pop(key+'snapshot', None)
        return
    value = result[1]
    left, right = st.columns(2)
    left.metric(tr('Initial requirement'), format_money(value.initial, value.unit))
    right.metric(tr('Maintenance requirement'), format_money(value.maintenance, value.unit))
    st.caption(value.observed.strftime('IBKR · %d %b %Y %H:%M UTC'))
    if datetime.now(timezone.utc)-value.observed > timedelta(hours=24):
        st.warning(tr('Broker snapshot older than 24 hours.'))
    return value.apply(journal, account)
