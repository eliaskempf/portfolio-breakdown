"""Session-local search with grouped listings and explicit selection."""

from dataclasses import replace
from hashlib import sha256
from html import escape
from pathlib import Path
import re
from time import monotonic
from uuid import uuid4

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.currency_display import reporting_currency
from portfolio_app.interface.shared.language import format_message, option_labels, tr
from portfolio_app.interface.shared.render_sections import render_sections

from portfolio_app.portfolio.physical_assets import is_unit_based_physical
from portfolio_app.market.currencies import quote_unit
from portfolio_app.market.instruments import Instrument, InstrumentSearch, catalog_search, listing_currency, normalized_query, result_groups, valid_isin
from portfolio_app.market.acquisition import Failure, Unavailable
from portfolio_app.market.contracts import ListingDetails, verify_listing
from portfolio_app.portfolio.listing_identity import saved_instrument
from portfolio_app.interface.shared.search_widget import SEARCH_KEY, listing_receipt, render_search_box


def displayed_listings(groups, results, key=SEARCH_KEY) -> dict[str, Instrument]:
    """A click can trigger a refresh. Never reinterpret it using a ticker alone."""
    generation = st.session_state.setdefault(key + '_generation', uuid4().hex)
    by_ticker = {}
    for candidate in results:
        by_ticker.setdefault(candidate.ticker, candidate)
    displayed = {}
    for group in groups:
        for row in group['listings']:
            listing = by_ticker[row['ticker']]
            receipt = listing_receipt(generation, listing)
            row['receipt'] = receipt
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
    st.session_state[prefix + 'rename'] = False
    st.session_state[prefix + 'listing'] = listing
    # Apply on remount so an earlier widget or detached draft cannot restore stale fields.
    st.session_state['position_edit_pending_fields'] = fields
    st.session_state[prefix + "search_open"] = False
    st.rerun()


def begin_manual_entry(prefix: str) -> None:
    st.session_state.pop(prefix + 'listing', None)
    if st.session_state.get(prefix + 'listing_key'):
        st.session_state.pop('position_edit_search_applied', None)
        st.session_state.pop('position_edit_search_notice', None)
        st.session_state['position_edit_pending_fields'] = dict(
            name='', short_name='', ticker='', isin='', listing_key='',
            instrument_type='unknown', exposure_kind='unknown')
    st.session_state[prefix + 'manual_entry'] = True
    st.rerun()


def held_listing(ticker, name, isin, kind, quote):
    """Keep the saved identity and add available metadata from the same listing."""
    if (quote and quote.ticker == ticker and kind in ('', 'UNKNOWN', quote.kind)
            and not (isin and quote.isin and isin != quote.isin)):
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
    cache_key = (cache_dir.resolve(), disabled, query)
    cache = st.session_state.setdefault("position_edit_search_cache", {})
    results, error = [], ""
    if len(query) >= 2 or (query.isascii() and query.isalpha()):
        entry = cache.get(cache_key)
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
            cache[cache_key] = (monotonic(), results, error)
        else:
            _, results, error = entry
    return results, error


def listing_details(listing: Instrument, cache_dir: Path, query='') -> Instrument:
    """Share optional metadata only within one compatible workspace listing."""
    key = 'position_edit_listing_details'
    previous = st.session_state.get(key)
    identity = ListingDetails(listing.currency, listing.isin, listing.instrument_type)
    quote = None
    if previous and previous[0] == cache_dir.resolve() and previous[1].ticker == listing.ticker:
        saved = previous[1]
        try:
            verify_listing(identity, ListingDetails(saved.currency, saved.isin, saved.instrument_type), replacing=False)
        except Unavailable:
            pass
        else:
            quote = replace(listing, currency=listing.currency or saved.currency, isin=listing.isin or saved.isin)
    if quote is None:
        try:
            quote = InstrumentSearch(cache_dir).details(listing)
        except Unavailable:
            raise
        except Exception:
            quote = listing
        if quote.ticker != listing.ticker:
            raise Unavailable(Failure.CONFLICT)
        verify_listing(identity, ListingDetails(quote.currency, quote.isin, quote.instrument_type), replacing=False)
        quote = replace(listing, currency=listing.currency or quote.currency, isin=listing.isin or quote.isin)
    requested = valid_isin(query)
    if requested and quote.isin and requested != quote.isin.upper():
        raise Unavailable(Failure.CONFLICT)
    st.session_state[key] = (cache_dir.resolve(), quote)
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


def _saved_receipt(row):
    return listing_receipt(st.session_state[SEARCH_KEY + '_generation'], (row.id, row.name, row.ticker, row.isin))


def _include_saved(groups, query, holdings, kind, displayed):
    """Offer saved assets through the same lookup, including names with no price ticker."""
    if not query:
        return {}
    quoted = {row['ticker']: (row, group.get('isin')) for group in groups for row in group['listings']}
    # A ticker can refer to multiple separately saved instruments. In that case
    # retain each explicit local choice alongside the market result.
    kinds = {'Equities': 'equity', 'ETFs': 'etf', 'ETCs': 'etc', 'Crypto': 'crypto'}
    types = {listing.ticker: listing.instrument_type for listing in displayed.values()}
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
                if (tickers[row.ticker] == 1 and (not row.isin or row.isin == isin)
                        and getattr(row, 'instrument_type', '') in ('', 'unknown', types.get(row.ticker))):
                    continue
        if kind != 'All' and getattr(row, 'instrument_type', '') != kinds.get(kind):
            continue
        if query in normalized_query(f'{row.name} {row.short_name} {row.ticker} {row.isin}'):
            saved[row.id] = row

    local = []
    for row in saved.values():
        context = ', '.join(sorted(accounts[row.id])) if tickers[row.ticker] > 1 else ''
        if tickers[row.ticker] > 1:
            context = ' · '.join(filter(None, (context, row.id)))
        receipt = _saved_receipt(row)
        local.append(dict(name=row.name, kind=tr('Held'), isin=row.isin, suggested_ticker=row.ticker,
            listings=[dict(ticker=row.ticker, exchange=context, savedId=row.id, receipt=receipt)]))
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


def render_instrument_search(prefix: str, holdings: pd.DataFrame, cache_dir: Path, *, filters=st, disabled: bool = False) -> None:
    scope = (cache_dir.resolve(), disabled)
    if st.session_state.get('position_edit_search_scope', scope) != scope:
        for key in (SEARCH_KEY, SEARCH_KEY + '_generation', 'position_edit_search_cache',
                    'position_edit_search_applied', 'position_edit_listing_details'):
            st.session_state.pop(key, None)
    st.session_state['position_edit_search_scope'] = scope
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
    displayed = displayed_listings(groups, results)
    saved = _include_saved(groups, query, holdings, kind, displayed)
    message = error
    if not groups and query and not error:
        message = (tr('For a contract symbol, choose Option above and search for the underlying ticker.')
                   if option_symbol(query) else tr('No matching investments. Try another name, ticker or ISIN.'))
    sections = render_sections(prefix, 'search_results', 'search_retry', 'search_status', 'search_selection')
    with sections['search_results']:
        selected = render_search_box(query, groups, message, applied)
    with sections['search_retry']:
        if error and st.button(tr("Retry search"), help=tr('Try the current query again after a provider failure.')):
            st.session_state["position_edit_search_cache"].pop((cache_dir.resolve(), disabled, query), None)
            st.rerun()
    if disabled:
        sections['search_status'].caption(tr("Searching the offline demo catalog."))
    with sections['search_selection']:
        if selected and isinstance(selected, dict) and normalized_query(str(selected.get("query", ""))) == query:
            if selected.get('savedId') is not None:
                row = saved.get(selected['savedId'])
                if (row and row.ticker == selected.get('ticker') and selected.get('receipt') == _saved_receipt(row)):
                    listing = Instrument(row.ticker, row.name, tr('Held'), isin=row.isin)
                    _use_saved(prefix, holdings.loc[holdings.id.eq(row.id)], listing)
                return
            listing = displayed.get(str(selected.get('receipt', '')))
            if listing is None or listing.ticker != selected.get('ticker'):
                st.warning(tr('The listing changed. Check the current results and choose again.'))
                return
            if not disabled:
                try:
                    with st.spinner(tr("Getting listing details…")):
                        listing = listing_details(listing, cache_dir)
                except Unavailable:
                    st.warning(tr('The listing details conflict. Check the identifier, currency and instrument type.'))
                    return
            requested_isin = valid_isin(query)
            if requested_isin and listing.isin and listing.isin.upper() != requested_isin:
                st.warning(format_message('{ticker} has ISIN {isin}, which differs from {requested_isin}. Choose another result.',
                    ticker=listing.ticker, isin=listing.isin, requested_isin=requested_isin))
                return
            try:
                identity = saved_instrument(holdings, listing, requested_isin=requested_isin)
            except Unavailable:
                st.warning(tr('Check the saved instrument for this ticker. Search by its saved name or ISIN.'))
                return
            if identity is not None:
                _use_saved(prefix, holdings.loc[holdings.id.eq(identity)], listing)
            _apply_listing(prefix, listing)
