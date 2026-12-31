"""Session-local search with grouped listings and explicit selection."""

from hashlib import sha256
from pathlib import Path
from time import monotonic
from uuid import uuid4

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.currency_display import reporting_currency
from portfolio_app.interface.shared.language import format_message, option_labels, tr
from portfolio_app.interface.shared.render_sections import render_sections

from portfolio_app.market.acquisition import Unavailable
from portfolio_app.market.currencies import quote_unit
from portfolio_app.market.instruments import Instrument, InstrumentSearch, catalog_search, listing_currency, normalized_query, result_groups, valid_isin
from portfolio_app.portfolio.listing_identity import saved_instrument
from portfolio_app.interface.shared.search_widget import SEARCH_KEY, render_search_box


def _displayed_listings(groups: list[dict], results: list[Instrument]) -> dict[str, Instrument]:
    """A click can trigger a refresh. Never reinterpret it using a ticker alone."""
    generation = st.session_state.setdefault(SEARCH_KEY + '_generation', uuid4().hex)
    by_ticker = {}
    for candidate in results:
        by_ticker.setdefault(candidate.ticker, candidate)
    displayed = {}
    for group in groups:
        for row in group['listings']:
            listing = by_ticker[row['ticker']]
            receipt = sha256(repr((generation, listing)).encode()).hexdigest()
            row['receipt'] = receipt
            row['action'] = format_message('Select {ticker} on {exchange} · {currency}',
                ticker=listing.ticker, exchange=listing.exchange or tr('Exchange unavailable'),
                currency=row['currency'] or tr('Currency unavailable'))
            displayed[receipt] = listing
    return displayed


def _apply_listing(prefix: str, listing: Instrument) -> None:
    """Keep pricing inputs separate by listing, including its quote scale."""
    # A ticker can be reassigned. Without an identifier, a changed issuer
    # name is enough to require an independent manual price and alias.
    scope = (listing.ticker, listing.kind, listing.isin, listing.exchange, quote_unit(listing_currency(listing)),
             '' if valid_isin(listing.isin) else listing.name.strip().casefold())
    price_key = sha256(repr(scope).encode()).hexdigest()
    fields = dict(name=listing.name, ticker=listing.ticker, isin=listing.isin, listing_key=price_key,
                  instrument_type=listing.instrument_type,
                  exposure_kind={'EQUITY': 'equity', 'ETC': 'non_equity',
                                 'CRYPTOCURRENCY': 'non_equity'}.get(listing.kind, 'unknown'))
    if price_key != st.session_state.get(prefix + 'listing_key'):
        fields['short_name'] = ''
    st.session_state["position_edit_search_applied"] = listing.ticker
    source = ' · '.join((listing.ticker, listing.exchange or tr('Exchange unavailable'),
                         listing_currency(listing) or tr('Currency unavailable')))
    st.session_state["position_edit_search_notice"] = format_message('Price source: {source}.', source=source)
    # Apply on remount so an earlier widget or detached draft cannot restore stale fields.
    st.session_state['position_edit_pending_fields'] = fields
    st.session_state[prefix + "search_open"] = False
    st.rerun()


def begin_manual_entry(prefix: str) -> None:
    st.session_state.pop('position_edit_disputed_listing', None)
    if st.session_state.get(prefix + 'listing_key'):
        st.session_state.pop('position_edit_search_applied', None)
        st.session_state.pop('position_edit_search_notice', None)
        st.session_state['position_edit_pending_fields'] = dict(
            name='', short_name='', ticker='', isin='', listing_key='',
            instrument_type='unknown', exposure_kind='unknown')
    st.session_state[prefix + 'manual_entry'] = True
    st.rerun()


def carry_position_fields(prefix: str) -> None:
    """Keep the unsaved amount and account when reusing an existing instrument."""
    fields = ('shares', 'buy_in', 'total_buy_in', 'cost_source', 'currency',
              'bucket', 'target', 'account', 'portfolio', 'snapshot_date',
              'trade_date', 'trade_currency', 'trade_quantity', 'trade_price', 'trade_fees')
    st.session_state['position_edit_pending_fields'] = {
        field: st.session_state[prefix + field] for field in fields if prefix + field in st.session_state}


def reuse_disputed_listing(holdings: pd.DataFrame, directory: Path) -> None:
    """Only transfer a draft when the user explicitly resolves that listing."""
    disputed = st.session_state.pop('position_edit_disputed_listing', None)
    if not disputed:
        return
    workspace, prefix, query, ticker = disputed
    current = st.session_state.get(SEARCH_KEY, {})
    if (workspace != directory.resolve() or normalized_query(str(current.get('query') or '')) != query
            or not st.session_state.get(prefix + 'search_open') or st.session_state.get(prefix + 'manual_entry')
            or st.session_state.get('position_edit_fields_entry_kind') != 'Listed investment'):
        return
    selected = st.session_state.get('position_edit_instrument')
    if selected and ticker and (holdings['id'].eq(selected) & holdings['ticker'].eq(ticker)).any():
        carry_position_fields(prefix)


def render_instrument_search(prefix: str, holdings: pd.DataFrame, cache_dir: Path, *, disabled: bool = False) -> None:
    scope = (str(cache_dir.resolve()), disabled)
    if st.session_state.get('position_edit_search_scope', scope) != scope:
        # A query typed in a different workspace or a local-only catalog
        # must not become a live request just because the form remounted.
        for key in (SEARCH_KEY, SEARCH_KEY + '_generation', 'position_edit_search_cache',
                    'position_edit_search_applied', 'position_edit_search_notice', 'position_edit_disputed_listing'):
            st.session_state.pop(key, None)
    st.session_state['position_edit_search_scope'] = scope
    state = st.session_state.get(SEARCH_KEY, {})
    query = normalized_query(str(state.get("query") or ""))
    disputed = st.session_state.get('position_edit_disputed_listing')
    if disputed and disputed[1:3] != (prefix, query):
        st.session_state.pop('position_edit_disputed_listing')
    kind = st.radio(tr("Search for"), ["All", "Equities", "ETFs", "ETCs", "Crypto"], format_func=option_labels(), help=tr('Limit investment search results by product type.'), horizontal=True, key="position_edit_search_kind", label_visibility="collapsed")
    cache = st.session_state.setdefault("position_edit_search_cache", {})
    results, error = [], ""
    if len(query) >= 2:
        entry = cache.get(query)
        if entry is None or monotonic() - entry[0] >= (15 if entry[2] else 120):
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
            if entry is None and len(cache) >= 40:
                del cache[next(iter(cache))]
            cache[query] = (monotonic(), results, error)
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
    displayed = _displayed_listings(groups, results)
    if len(query) < 2:
        message = tr("Search by name, theme, ticker or ISIN.")
    elif error:
        message = tr(error)
    elif not groups:
        message = tr("No matching investments. Try another name, ticker or ISIN.")
    else:
        message = (tr('1 matching investment') if len(groups) == 1
                   else format_message('{count} matching investments', count=len(groups)))
    sections = render_sections(prefix, 'search_results', 'search_retry', 'search_status', 'search_selection')
    with sections['search_results']:
        selected = render_search_box(query, groups, message, applied)
    with sections['search_retry']:
        if error and st.button(tr("Retry search"), help=tr('Try the current query again after a provider failure.')):
            cache.pop(query, None)
            st.rerun()
    if disabled:
        sections['search_status'].caption(tr("Searching the offline demo catalog."))
    with sections['search_selection']:
        if selected and isinstance(selected, dict) and normalized_query(str(selected.get("query", ""))) == query:
            listing = displayed.get(str(selected.get('receipt', '')))
            if listing is None or listing.ticker != selected.get('ticker'):
                st.session_state.pop('position_edit_disputed_listing', None)
                st.warning(tr('The listing changed. Check the current results and choose again.'))
                return
            if not disabled:
                try:
                    with st.spinner(tr("Getting listing details…")):
                        listing = InstrumentSearch(cache_dir).details(listing)
                except Unavailable:
                    st.warning(tr('The listing details conflict. Check the identifier, currency and instrument type.'))
                    return
                except Exception:
                    pass
            requested_isin = valid_isin(query)
            if requested_isin and listing.isin and listing.isin.upper() != requested_isin:
                st.warning(format_message('{ticker} has ISIN {isin}, which differs from {requested_isin}. Choose another result.',
                    ticker=listing.ticker, isin=listing.isin, requested_isin=requested_isin))
                return
            try:
                identity = saved_instrument(holdings, listing, requested_isin=requested_isin)
            except Unavailable:
                st.session_state['position_edit_disputed_listing'] = (
                    cache_dir.parent.parent.resolve(), prefix, query, listing.ticker.upper())
                st.warning(format_message(
                    'Cannot confirm a unique saved match for {ticker}. Check the ISIN and instrument type. '
                    'Choose the correct entry under Existing instrument or search for another listing.',
                    ticker=listing.ticker))
                return
            st.session_state.pop('position_edit_disputed_listing', None)
            if identity is not None:
                carry_position_fields(prefix)
                st.session_state["position_edit_pending_instrument"] = identity
                st.rerun()
            _apply_listing(prefix, listing)
        if notice := st.session_state.get("position_edit_search_notice"):
            st.success(notice)
