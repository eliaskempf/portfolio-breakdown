"""Resolve a listed or manually entered option underlying without buying shares."""

from portfolio_app.interface.shared.visible_choices import distinct_labels
from portfolio_app.market.acquisition import Unavailable
import re

import streamlit as st

from portfolio_app.interface.shared.instrument_ui import (
    cached_search, displayed_listings, held_listing, listing_details, option_symbol, selected_listing,
)
from portfolio_app.interface.shared.language import tr
from portfolio_app.interface.shared.search_widget import render_search_box
from portfolio_app.market.instruments import Instrument, merge_search_results, normalized_query, result_groups
from portfolio_app.portfolio.holdings import DataError


def _listed_underlying(eligible, key, directory):
    chosen_key = key + 'chosen'
    if (chosen := st.session_state.get(chosen_key)) and chosen.ticker.strip():

        def clear():
            st.session_state[chosen_key] = None

        selected_listing(chosen, tr('Change underlying'), clear)
        return chosen.ticker

    # Only the confirmed selection belongs in the position draft, never component triggers.
    search_key = key.replace('position_edit_fields_', 'position_edit_') + 'search'

    def current_query():
        return normalized_query(st.session_state.get(search_key, {}).get('query') or '')

    query = current_query()
    if not query:
        render_search_box('', [], '', key=search_key, underlying=True)
        return ''

    results, error = cached_search(query, directory / '.cache' / 'yahoo')
    quotes = {r.ticker: r for r in results if r.kind in ('EQUITY', 'ETF')}
    held = [
        held_listing(r.ticker, r.name, r.isin, r.instrument_type.upper(), quotes.get(r.ticker))
        for r in eligible.itertuples()
        if r.ticker and query in normalized_query(f'{r.ticker} {r.name} {r.isin}')
    ]
    listings = merge_search_results(query, held, list(quotes.values()))
    candidates = {r.ticker: r for r in listings}
    groups = result_groups(listings, query=query, currency='USD')
    # A missing search result need not prevent a direct request to the options feed.
    symbol = query.upper()
    if (not groups or error or len(query) == 1) and symbol not in candidates and re.fullmatch(r'[A-Z][A-Z0-9-]{0,9}', symbol):
        candidates[symbol] = Instrument(symbol, tr('Look up US contracts'))
        groups.append({'name': candidates[symbol].name, 'listings': [{'ticker': symbol}]})

    displayed = displayed_listings(groups, candidates.values(), search_key)

    def choose():
        choice = st.session_state.get(search_key, {}).get('selected') or {}
        # A click from a previous response can arrive with a newer query.
        if current_query() == query == choice.get('query') and choice.get('ticker') in candidates:
            selected = displayed.get(choice.get('receipt'))
            if selected is None or selected.ticker != choice['ticker']:
                st.session_state[search_key + '_conflict'] = True
                return
            if selected.ticker in quotes:
                try:
                    selected = listing_details(selected, directory / '.cache' / 'yahoo', query)
                except Unavailable:
                    st.session_state[search_key + '_conflict'] = True
                    return
            st.session_state[chosen_key] = selected

    if st.session_state.pop(search_key + '_conflict', False):
        st.warning(tr('The listing changed. Check the current results and choose again.'))
    message = error or (tr('No matching listings.') if not groups else '')
    if not groups and option_symbol(query):
        message = tr('Search by the underlying ticker, then select the expiry and strike.')
    render_search_box(
        query,
        groups,
        message,
        key=search_key,
        underlying=True,
        on_selected_change=choose,
    )
    if error and st.button(tr('Retry search'), key=search_key + '_retry'):
        st.session_state['position_edit_search_cache'].pop(((directory / '.cache' / 'yahoo').resolve(), False, query), None)
        st.rerun()
    return ''


def _pick_holding(rows, key):
    """Select the asset and its listing together, even across draft reruns."""
    labels = {(r.id, r.ticker): f'{r.name} · {r.ticker}' if r.ticker else r.name for r in rows.itertuples()}
    choices = distinct_labels(labels, show_key=True)
    if len(choices) > 6:
        query = normalized_query(st.text_input(tr('Search'), key=key + '_filter'))
        if query:
            choices = {pair: label for pair, label in choices.items() if query in normalized_query(label)}
        if not choices:
            st.caption(tr('No matching rows.'))
            return None

    def label_for(pair):
        return ''.join('\\' + ch if ch in '\\[]!<>' else ch for ch in choices[pair])

    panel = st.container(height=216) if len(choices) > 6 else st
    selection = panel.radio(
        tr('Select the exact holding.'), list(choices), index=None, format_func=label_for, key=key
    )
    return selection if selection in choices else None


def _manual_underlying(eligible, key, initial, compact):
    left, right = st.columns(2) if compact and not eligible.empty else (st, st)
    if not eligible.empty:
        modes = {'ticker': tr('Enter ticker'), 'held': tr('Held')}
        mode = left.radio(tr('Underlying'), list(modes), format_func=modes.get, horizontal=True, key=key + 'source')
        if mode == 'held':
            selection = _pick_holding(eligible, key + 'holding')
            if not selection:
                return '', ''
            aid, listing = selection
            if not listing:
                listing = right.text_input(tr('Listing ticker'), key=key + 'manual_' + aid).strip().upper()
                if listing and eligible.ticker.eq(listing).any():
                    raise DataError(tr('Check the underlying identity.'))
            return aid, listing
    st.session_state.setdefault(key + 'ticker', initial)
    return '', right.text_input(tr('Listing ticker'), key=key + 'ticker').strip().upper()


def choose_underlying(holdings, key, directory, *, listed_available, simulation, compact, mode_box):
    # Legacy holdings may omit the classification. Only match known stocks and ETFs.
    eligible = (holdings.loc[holdings.instrument_type.isin(['equity', 'etf'])]
                if 'instrument_type' in holdings else holdings.iloc[:0])
    listed = False
    if listed_available:
        modes = {'listed': tr('Listed US contracts'), 'manual': tr('Manual entry')}
        # An unset control during a rerun must never opt into manual entry.
        saved = key + 'contract_mode'
        if key + 'mode' in st.session_state and st.session_state[key + 'mode'] not in modes:
            st.session_state[key + 'mode'] = 'listed'
        mode = mode_box.segmented_control(
            tr('Contract entry'), list(modes), default=st.session_state.get(saved, 'listed'),
            format_func=modes.get, required=True, key=key + 'mode',
        )
        st.session_state[saved] = mode or 'listed'
        listed = mode != 'manual'

    aid = ''
    if listed:
        listing = _listed_underlying(eligible, key, directory)
    else:
        chosen = st.session_state.get(key + 'chosen')
        manual_key = key + ('manual_' + chosen.ticker + '_' if chosen else '')
        initial = chosen.ticker if chosen else 'SYN' if simulation else ''
        aid, listing = _manual_underlying(eligible, manual_key, initial, compact)

    if listing and not aid:
        match = eligible.loc[eligible.ticker.eq(listing)]
        if match.id.nunique() > 1:
            selected = _pick_holding(match, key + 'match_' + listing)
            aid = selected[0] if selected else ''
        elif not match.empty:
            aid = match.id.iloc[0]
        else:
            aid = re.sub('[^a-z0-9]+', '-', listing.lower()).strip('-')
            if not aid or holdings.id.eq(aid).any():
                raise DataError(tr('Check the underlying identity.'))
    return aid, listing, listed
