"""Session-local search with grouped listings and explicit selection."""

from portfolio_app.interface.shared.language import format_message, option_labels, tr
from pathlib import Path
from time import monotonic

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.currency_display import reporting_currency
from portfolio_app.interface.shared.render_sections import render_sections

from portfolio_app.market.currencies import quote_unit
from portfolio_app.market.instruments import InstrumentSearch, catalog_search, listing_currency, normalized_query, result_groups, valid_isin
from portfolio_app.interface.shared.search_widget import SEARCH_KEY, render_search_box


def render_instrument_search(prefix: str, holdings: pd.DataFrame, cache_dir: Path, *, disabled: bool = False, compact: bool = False) -> None:
    state = st.session_state.get(SEARCH_KEY, {})
    query = normalized_query(str(state.get("query") or ""))
    kind = st.radio(tr("Search for"), ["All", "Equities", "ETFs", "ETCs", "Crypto"], format_func=option_labels(), help=tr('Limit investment search results by product type.'), horizontal=True, key="position_edit_search_kind", label_visibility="collapsed")
    cache = st.session_state.setdefault("position_edit_search_cache", {})
    cache_key = (query, disabled)
    results, error = [], ""
    if len(query) >= 2:
        entry = cache.get(cache_key)
        if entry is None or monotonic() - entry[0] > 300:
            try:
                if disabled:
                    results = catalog_search(query)
                else:
                    provider = InstrumentSearch(cache_dir)
                    results = provider.search(query)
                    error = getattr(provider, "last_error", "")
            except Exception:
                results = catalog_search(query)
                error = "Live search is unavailable. Showing matches from the local catalog."
            if len(cache) >= 40:
                del cache[next(iter(cache))]
            cache[cache_key] = (monotonic(), results, error)
        else:
            _, results, error = entry
    results = [item for item in results if kind == "All" or item.kind == {"Equities": "EQUITY", "ETFs": "ETF", "ETCs": "ETC", "Crypto": "CRYPTOCURRENCY"}.get(kind)]
    currency = reporting_currency()
    if kind == "Crypto":
        results.sort(key=lambda item: (normalized_query(item.ticker) != query,
                                      quote_unit(listing_currency(item))[0].upper() != currency, item.ticker))
    applied = st.session_state.get("position_edit_search_applied", "")
    groups = result_groups(results, query=query, selected_ticker=applied,
                           held_tickers=holdings['ticker'], currency=currency) if results else []
    if len(query) < 2:
        message = "Search by name, theme, ticker or ISIN."
    elif error:
        message = error
    elif not groups:
        message = "No matching investments. Try another name, ticker or ISIN."
    else:
        message = f"{len(groups)} matching investment" + ("s" if len(groups) != 1 else "")
    sections = render_sections(prefix, 'search_results', 'search_retry', 'search_status', 'search_selection')
    with sections['search_results']:
        selected = render_search_box(query, groups, message, applied)
    with sections['search_retry']:
        if error and st.button(tr("Retry search"), help=tr('Try the current query again after a provider failure.')):
            cache.pop(cache_key, None)
            st.rerun()
    if disabled:
        sections['search_status'].caption(tr("Searching the offline demo catalog."))
    with sections['search_selection']:
        if selected and isinstance(selected, dict) and normalized_query(str(selected.get("query", ""))) == query:
            listing = next((item for item in results if item.ticker == selected.get("ticker")), None)
            if listing is not None:
                if not disabled:
                    try:
                        with st.spinner(tr("Getting listing details…")):
                            listing = InstrumentSearch(cache_dir).details(listing)
                    except Exception:
                        pass
                requested_isin = valid_isin(query)
                if requested_isin and listing.isin and listing.isin.upper() != requested_isin:
                    st.warning(format_message('{ticker} has ISIN {isin}, which differs from {requested_isin}. Choose another result.',
                        ticker=listing.ticker, isin=listing.isin, requested_isin=requested_isin))
                    return
                matches = holdings.loc[holdings["ticker"] == listing.ticker]
                if not matches.empty:
                    if compact:
                        # Reusing an existing identity must not discard this new
                        # position's amount/account draft. Saved holdings stay untouched.
                        fields = ('shares', 'buy_in', 'total_buy_in', 'cost_source', 'currency',
                                  'bucket', 'target', 'account', 'portfolio', 'from_purchases',
                                  'trade_date', 'trade_currency', 'trade_quantity', 'trade_price', 'trade_fees')
                        st.session_state['position_edit_pending_fields'] = {
                            field: st.session_state[prefix + field]
                            for field in fields if prefix + field in st.session_state}
                        rows = st.session_state.get('view_editor_drafts', {}).get(prefix + 'purchase_editor')
                        if rows is not None:
                            st.session_state['position_edit_pending_purchases'] = rows.copy(deep=True)
                    st.session_state["position_edit_pending_instrument"] = matches.iloc[0]["id"]
                    st.rerun()
                for field in ("name", "ticker", "isin"):
                    st.session_state[prefix + field] = getattr(listing, field)
                st.session_state[prefix + 'instrument_type'] = {'EQUITY': 'equity', 'ETF': 'etf', 'ETC': 'etc', 'CRYPTOCURRENCY': 'crypto'}.get(listing.kind, 'unknown')
                st.session_state[prefix + 'exposure_kind'] = {'EQUITY': 'equity', 'ETC': 'non_equity', 'CRYPTOCURRENCY': 'non_equity'}.get(listing.kind, 'unknown')
                st.session_state["position_edit_search_applied"] = listing.ticker
                source = ' · '.join((listing.ticker, listing.exchange or 'Exchange unavailable', listing_currency(listing) or 'Currency unavailable'))
                notice = f"Price source: {source}."
                if not listing.isin and not compact:
                    notice += " ISIN unavailable; you can enter it manually."
                st.session_state["position_edit_search_notice"] = notice
                if compact:
                    # Apply again when widgets mount after the full rerun. Their old
                    # browser values and detached draft may otherwise restore blanks.
                    st.session_state['position_edit_pending_fields'] = {
                        field: st.session_state[prefix + field]
                        for field in ('name', 'ticker', 'isin', 'instrument_type', 'exposure_kind')}
                    st.session_state[prefix + "search_open"] = False
                    st.rerun()
        if notice := st.session_state.get("position_edit_search_notice"):
            st.success(notice)
