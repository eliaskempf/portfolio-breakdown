"""A quick, read-only cash stress test before the advanced scenario builder."""
from datetime import date

import pandas as pd
import streamlit as st

from portfolio_app.derivatives.futures_valuation import summarize_freshness
from portfolio_app.derivatives.strategy_cash import strategy_members
from portfolio_app.derivatives.strategy_policy import load_policy
from portfolio_app.interface.shared.language import tr
from portfolio_app.interface.shared.money import format_money
from portfolio_app.interface.views.derivatives.margin_ui import overnight_view
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.studies.collateral_stress import stress


def render_stress(directory, journal, state, valued, key):
    groups = strategy_members(journal)
    open_ids = {b.spec.investment_id for b in state.positions.values() if b.quantity}
    choices = {i: name for i, (name, members) in groups.items() if open_ids.intersection(members)}
    if not choices:
        return False
    mode = st.segmented_control(tr('Study type'), ['Collateral stress test', 'Advanced studies'],
                                default='Collateral stress test', format_func=tr, required=True, key=key+'study_type')
    if mode == 'Advanced studies':
        return False
    left, right = st.columns([2, 1])
    identity = left.selectbox(tr('Strategy or investment'), list(choices), format_func=choices.get, key=key+'pool')
    members = groups[identity][1]
    unit = next(i.currency for i in journal.investments if i.id in members)
    added = right.number_input(tr('Extra cash')+f' ({unit})', min_value=0., step=100., key=key+identity+'extra')
    move = st.slider(tr('Market move'), -50, 50, -10, format='%d%%', key=key+identity+'shock',
                     help=tr('Apply the same price change to each open maturity. Short positions move in the opposite direction.'))
    ids = {i for i, b in state.positions.items() if b.spec.investment_id in members and b.quantity}
    rows = valued.loc[valued.position_id.isin(ids)]
    label, detail, qualified = summarize_freshness(rows)
    if qualified:
        st.caption(label, help=detail)
    if any((state.positions[i].contract.last_trade_date or state.positions[i].contract.expiry)
           < date.today().isoformat() for i in ids):
        st.warning(tr('Review the expiry and settlement status.'))
        return True
    marks = {r.position_id: r.mark_price for r in rows.itertuples() if pd.notna(getattr(r, 'mark_price', None))}
    try:
        reserve = load_policy(directory)[0].reserve(identity)
        band = reserve.band(date.today().isoformat()) if reserve else None
        result = stress(journal, state, identity, marks, move/100, added=added, band=band)
    except DataError as error:
        st.info(tr(str(error)))
        return True

    def money(value):
        return format_money(value, unit)
    a, b, c = st.columns(3)
    a.metric(tr('Cash at current marks'), money(result.baseline),
             help=tr('Allocated cash after settling open P&L at current marks and allowing for pending debits.'))
    b.metric(tr('P&L from move'), format_money(result.change, unit, signed=True))
    c.metric(tr('Cash after move'), money(result.projected),
             help=tr('Includes extra cash. No orders, transfers or forced closures are simulated.'))
    if band:
        a, b, c = st.columns(3)
        a.metric(tr('Gross notional'), money(result.gross))
        b.metric(tr('To minimum')+f' · {band.minimum:.1%}', money(result.minimum_gap))
        c.metric(tr('To target')+f' · {band.target:.1%}', money(result.target_gap))
    st.dataframe(pd.DataFrame([{tr('Contract'): b.contract.product+' · '+b.contract.expiry,
                                tr('Contracts'): b.quantity, tr('Mark'): float(mark),
                                tr('P&L from move'): format_money(change, unit, signed=True)}
                               for b, mark, change in result.legs]), hide_index=True, width='stretch')

    def margin(book, stale):
        required = result.maintenance(book)
        if required is None:
            st.caption(tr('Maintenance estimate needs rates for every open contract.'))
            return
        a, b = st.columns(2)
        a.metric(tr('Estimated maintenance'), money(required))
        b.metric(tr('Cash above maintenance'), money(result.projected-required))
        st.caption(tr('Fixed overnight rates · No account offsets or liquidation model'))
    overnight_view(key+'study_', margin)
    return True
