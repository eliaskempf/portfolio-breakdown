"""Session-local search with grouped listings and explicit selection."""

from portfolio_app.interface.shared.language import format_message, option_labels, tr
from dataclasses import replace
from html import escape
from pathlib import Path
import re
from time import monotonic

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.currency_display import reporting_currency
from portfolio_app.interface.shared.render_sections import render_sections

from portfolio_app.portfolio.physical_assets import is_unit_based_physical
from portfolio_app.market.currencies import quote_unit
from portfolio_app.market.instruments import Instrument, InstrumentSearch, catalog_search, listing_currency, normalized_query, result_groups, valid_isin
from portfolio_app.interface.shared.search_widget import SEARCH_KEY, render_search_box


def held_listing(ticker, name, isin, kind, quote):
    """Keep the saved identity and add available metadata from the same listing."""
    if quote and quote.ticker == ticker and not (isin and quote.isin and isin != quote.isin):
        return Instrument(ticker, name, quote.exchange or tr('Held'), kind, isin or quote.isin, quote.currency)
    return Instrument(ticker, name, tr('Held'), kind, isin)


def selected_listing(listing, change_label, change, *, rename=None):
    """Show the exact selected quote listing and a consistent action to replace it."""
    meta = ' · '.join(v for v in (listing.exchange if listing.ticker else '', listing_currency(listing), listing.isin) if v)
    with st.container(horizontal=True, horizontal_alignment='distribute', vertical_alignment='center',
                      border=True, key='selected_listing'):
        st.html(
            '<div class="listing-summary"><strong>' + escape(listing.ticker or tr('Held')) + '</strong>'
            + '<div>' + escape(listing.name) + ('<small>' + escape(meta) + '</small>' if meta else '')
            + '</div></div>', width='content',
        )
        with st.container(horizontal=True, width='content', vertical_alignment='center'):
            if rename:
                st.button(tr('Edit details'), on_click=rename, type='tertiary')
            st.button(change_label, on_click=change)


def option_symbol(query):
    """Recognize the shape of a US contract code only to guide the user to the right picker."""
    return re.fullmatch(r'[a-z0-9.-]{1,6} *[0-9]{6}[cp][0-9]{8}', query) is not None


def cached_search(query: str, cache_dir: Path, *, disabled: bool = False):
    """Share the position editor’s bounded listing cache across instrument types."""
    cache = st.session_state.setdefault("position_edit_search_cache", {})
    cache_key = (query, disabled)
    results, error = [], ""
    if len(query) >= 2 or (query.isascii() and query.isalpha()):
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
    return results, error


def listing_details(listing: Instrument, cache_dir: Path) -> Instrument:
    """Reuse the last confirmed ticker’s optional metadata between the two pickers."""
    key = 'position_edit_listing_details'
    previous = st.session_state.get(key)
    if previous:
        directory, quote = previous
        if directory == cache_dir and quote.ticker == listing.ticker and (
            not listing.isin or not quote.isin or listing.isin == quote.isin
        ):
            return replace(listing, currency=listing.currency or quote.currency, isin=listing.isin or quote.isin)
    try:
        quote = InstrumentSearch(cache_dir).details(listing)
    except Exception:
        return listing
    st.session_state[key] = (cache_dir, quote)
    return quote


def _draft_destination(matches, draft):
    """Use a saved destination only when the draft identifies it uniquely."""
    if draft.get('target') is not None:
        return ''  # A purchase must never update a saved target.
    if not any(draft.get(field) for field in ('account', 'portfolio', 'bucket')):
        return None
    candidates = matches
    for field, column in (('account', 'account'), ('portfolio', 'portfolio'), ('bucket', 'bucket_id')):
        if draft.get(field):
            if column not in candidates:
                return ''
            candidates = candidates.loc[candidates[column].eq(draft[field])]
    if len(candidates) > 1:
        return None
    return '' if candidates.empty else candidates.iloc[0].position_id


def _include_saved(groups, query, holdings, kind):
    """Offer saved assets through the same lookup, including names with no price ticker."""
    if not query:
        return {}
    quoted = {row['ticker']: (row, group.get('isin')) for group in groups for row in group['listings']}
    # A ticker can refer to multiple separately saved instruments. In that case
    # retain each explicit local choice alongside the market result.
    kinds = {'Equities': 'equity', 'ETFs': 'etf', 'ETCs': 'etc', 'Crypto': 'crypto'}
    instruments = {}
    accounts = {}
    tickers = {}
    for row in holdings.itertuples():
        if is_unit_based_physical(row._asdict()):
            continue
        accounts.setdefault(row.id, set()).add(row.account)
        if row.id not in instruments:
            instruments[row.id] = row
            tickers[row.ticker] = tickers.get(row.ticker, 0) + 1
    saved = {}
    for row in instruments.values():
        if row.ticker in quoted:
            result, isin = quoted[row.ticker]
            if not (row.isin and isin and row.isin != isin):
                result['held'] = tr('Held')
                if tickers[row.ticker] == 1:
                    continue
        if kind != 'All' and row.instrument_type != kinds.get(kind):
            continue
        if query in normalized_query(f'{row.name} {row.short_name} {row.ticker} {row.isin}'):
            saved[row.id] = row

    local = []
    for row in saved.values():
        context = ', '.join(sorted(accounts[row.id])) if tickers[row.ticker] > 1 else ''
        local.append(dict(name=row.name, kind=tr('Held'), isin=row.isin, suggested_ticker=row.ticker,
            listings=[dict(ticker=row.ticker, exchange=context, savedId=row.id)]))
    groups[:0] = local
    return saved


def _use_saved(prefix, matches, listing):
    fields = ('shares', 'buy_in', 'total_buy_in', 'cost_source', 'currency',
              'bucket', 'target', 'account', 'portfolio', 'snapshot_date')
    draft = {field: st.session_state[prefix + field] for field in fields if prefix + field in st.session_state}
    identity, = matches.id.unique()
    st.session_state['position_edit_pending_fields'] = draft
    st.session_state['position_edit_fields_listed_id'] = identity
    st.session_state['position_edit_fields_held_listing'] = listing
    st.session_state['position_edit_search_applied'] = listing.ticker
    destination = _draft_destination(matches, draft)
    if destination is not None:
        st.session_state['position_edit_fields_destination_' + identity] = destination
    st.rerun()


def render_instrument_search(prefix: str, holdings: pd.DataFrame, cache_dir: Path, *, filters, disabled: bool = False) -> None:
    state = st.session_state.get(SEARCH_KEY, {})
    query = normalized_query(str(state.get("query") or ""))
    kind = filters.segmented_control(tr("Search for"), ["All", "Equities", "ETFs", "ETCs", "Crypto"],
                                format_func=option_labels(), default="All", required=True, wrap=True,
                                key="position_edit_search_kind",
                                help=tr('Limit investment search results by product type.'))
    results, error = cached_search(query, cache_dir, disabled=disabled)
    results = [item for item in results if kind == "All" or item.kind == {"Equities": "EQUITY", "ETFs": "ETF", "ETCs": "ETC", "Crypto": "CRYPTOCURRENCY"}.get(kind)]
    currency = reporting_currency()
    if kind == "Crypto":
        results.sort(key=lambda item: (normalized_query(item.ticker) != query,
                                      quote_unit(listing_currency(item))[0].upper() != currency, item.ticker))
    applied = st.session_state.get("position_edit_search_applied", "")
    groups = result_groups(results, query=query, selected_ticker=applied,
                           held_tickers=holdings['ticker'], currency=currency) if results else []
    saved = _include_saved(groups, query, holdings, kind)
    message = error
    if not groups and query and not error:
        message = (tr('For a contract symbol, choose Option above and search for the underlying ticker.')
                   if option_symbol(query) else tr('No matching investments. Try another name, ticker or ISIN.'))
    sections = render_sections(prefix, 'search_results', 'search_retry', 'search_status', 'search_selection')
    with sections['search_results']:
        selected = render_search_box(query, groups, message, applied)
    with sections['search_retry']:
        if error and st.button(tr("Retry search"), help=tr('Try the current query again after a provider failure.')):
            st.session_state["position_edit_search_cache"].pop((query, disabled), None)
            st.rerun()
    if disabled:
        sections['search_status'].caption(tr("Searching the offline demo catalog."))
    with sections['search_selection']:
        if selected and isinstance(selected, dict) and normalized_query(str(selected.get("query", ""))) == query:
            if selected.get('savedId') is not None:
                row = saved.get(selected['savedId'])
                if row and row.ticker == selected.get('ticker'):
                    listing = Instrument(row.ticker, row.name, tr('Held'), isin=row.isin)
                    _use_saved(prefix, holdings.loc[holdings.id.eq(row.id)], listing)
                return
            listing = next((item for item in results if item.ticker == selected.get("ticker")), None)
            if listing is not None:
                if not disabled:
                    with st.spinner(tr("Getting listing details…")):
                        listing = listing_details(listing, cache_dir)
                requested_isin = valid_isin(query)
                if requested_isin and listing.isin and listing.isin.upper() != requested_isin:
                    st.warning(format_message('{ticker} has ISIN {isin}, which differs from {requested_isin}. Choose another result.',
                        ticker=listing.ticker, isin=listing.isin, requested_isin=requested_isin))
                    return
                matches = holdings.loc[holdings["ticker"] == listing.ticker]
                if not matches.empty:
                    if matches.id.nunique() != 1 or (listing.isin and any(
                        isin and isin != listing.isin for isin in matches['isin']
                    )):
                        st.warning(tr('Check the saved instrument for this ticker. Search by its saved name or ISIN.'))
                        return
                    _use_saved(prefix, matches, listing)
                st.session_state[prefix + 'rename'] = False
                for field in ("name", "ticker", "isin"):
                    st.session_state[prefix + field] = getattr(listing, field)
                st.session_state[prefix + 'instrument_type'] = {'EQUITY': 'equity', 'ETF': 'etf', 'ETC': 'etc', 'CRYPTOCURRENCY': 'crypto'}.get(listing.kind, 'unknown')
                st.session_state[prefix + 'exposure_kind'] = {'EQUITY': 'equity', 'ETC': 'non_equity', 'CRYPTOCURRENCY': 'non_equity'}.get(listing.kind, 'unknown')
                st.session_state["position_edit_search_applied"] = listing.ticker
                st.session_state[prefix + "listing"] = listing
                # Apply again when widgets mount after the full rerun. Their old
                # browser values and detached draft may otherwise restore blanks.
                st.session_state['position_edit_pending_fields'] = {
                    field: st.session_state[prefix + field]
                    for field in ('name', 'ticker', 'isin', 'instrument_type', 'exposure_kind')}
                st.session_state[prefix + "search_open"] = False
                st.rerun()
