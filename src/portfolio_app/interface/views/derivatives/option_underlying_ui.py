"""Resolve a listed or manually entered option underlying without buying shares."""

import re

import streamlit as st

from portfolio_app.interface.shared.instrument_ui import cached_search
from portfolio_app.interface.shared.language import tr
from portfolio_app.interface.shared.search_widget import render_search_box
from portfolio_app.market.instruments import Instrument, merge_search_results, normalized_query, result_groups
from portfolio_app.portfolio.holdings import DataError


def _listed_underlying(eligible, key, directory):
    chosen_key = key + 'chosen'
    if chosen := st.session_state.get(chosen_key):

        def clear():
            st.session_state[chosen_key] = None

        with st.container(horizontal=True, vertical_alignment='center', border=True):
            st.text(f'{chosen.ticker} · {chosen.name}')
            st.button(tr('Change underlying'), on_click=clear, type='tertiary')
        return chosen.ticker

    # Only the confirmed selection belongs in the position draft, never component triggers.
    search_key = key.replace('position_edit_fields_', 'position_edit_') + 'search'
    query = normalized_query(st.session_state.get(search_key, {}).get('query', ''))
    held = [
        Instrument(r.ticker, r.name, tr('Held'), r.instrument_type.upper(), r.isin)
        for r in eligible.itertuples()
        if r.ticker and query in normalized_query(f'{r.ticker} {r.name} {r.isin}')
    ]
    results, error = cached_search(query, directory / '.cache' / 'yahoo')
    listings = merge_search_results(query, held, [r for r in results if r.kind in ('EQUITY', 'ETF')])
    candidates = {r.ticker: r for r in listings}
    groups = result_groups(listings, query=query, currency='USD')
    # A missing search result need not prevent a direct request to the options feed.
    symbol = query.upper()
    if symbol not in candidates and re.fullmatch(r'[A-Z][A-Z0-9-]{0,9}', symbol):
        candidates[symbol] = Instrument(symbol, tr('Look up US contracts'))
        groups.append({'name': candidates[symbol].name, 'listings': [{'ticker': symbol}]})

    def choose():
        choice = st.session_state.get(search_key, {}).get('selected') or {}
        if choice.get('query') == query and choice.get('ticker') in candidates:
            st.session_state[chosen_key] = candidates[choice['ticker']]

    message = error or (tr('No matching listings.') if query and not groups else '')
    render_search_box(
        query,
        groups,
        message,
        key=search_key,
        compact=True,
        label=tr('Underlying'),
        results_label=tr('Search results') if query else tr('In your portfolio'),
        on_selected_change=choose,
    )
    if error and st.button(tr('Retry search'), key=search_key + '_retry'):
        st.session_state['position_edit_search_cache'].pop((query, False), None)
        st.rerun()
    return ''


def choose_underlying(holdings, key, directory, *, listed_available, simulation, compact, mode_box):
    eligible = holdings.loc[holdings.instrument_type.isin(['equity', 'etf'])]
    existing = {r.id: f'{r.name} · {r.ticker}' for r in eligible.itertuples()}
    listed = False
    if listed_available:
        modes = {'listed': tr('Listed US contracts'), 'manual': tr('Manual entry')}
        st.session_state.setdefault(key + 'mode', 'listed')
        listed = (
            mode_box.segmented_control(
                tr('Contract entry'), list(modes), format_func=modes.get, required=True, key=key + 'mode'
            )
            == 'listed'
        )

    aid = ''
    if listed:
        listing = _listed_underlying(eligible, key, directory)
    else:
        left, right = st.columns([2, 1]) if existing and compact else (st, st)
        chosen = st.session_state.get(key + 'chosen')
        manual_key = key + ('manual_' + chosen.ticker + '_' if chosen else '')
        if existing:
            options = {'': tr('Enter ticker'), **existing}
            aid = left.selectbox(
                tr('Held underlying'), list(options), format_func=options.get, key=manual_key + 'underlying'
            )
        initial = chosen.ticker if chosen else 'SYN' if simulation else ''
        if aid:
            initial = eligible.loc[eligible.id.eq(aid)].iloc[0].ticker
        ticker_key = manual_key + 'ticker' + aid
        st.session_state.setdefault(ticker_key, initial)
        listing = right.text_input(tr('Listing ticker'), key=ticker_key).strip().upper()

    if listing and not aid:
        match = eligible.loc[eligible.ticker.eq(listing)]
        if match.id.nunique() > 1:
            ids = list(match.id.unique())
            aid = st.selectbox(
                tr('Select the exact holding.'),
                ids,
                index=None,
                format_func=lambda i: f'{existing[i]} · {i}',
                key=key + 'match' + listing,
            )
        elif not match.empty:
            aid = match.id.iloc[0]
        else:
            aid = re.sub('[^a-z0-9]+', '-', listing.lower()).strip('-')
            if aid in existing:
                raise DataError(tr('Check the underlying identity.'))
    return aid, listing, listed
