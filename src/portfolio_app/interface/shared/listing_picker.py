"""One inline listing control with a lazy, searchable popup."""
from portfolio_app.interface.shared.language import tr
from portfolio_app.interface.shared.source_text import literal_label
from dataclasses import replace
from uuid import uuid4

import streamlit as st

from portfolio_app.market.acquisition import Failure, Unavailable
from portfolio_app.market.instruments import InstrumentSearch, normalized_query, result_groups, valid_isin
from portfolio_app.interface.shared.search_widget import listing_receipt, render_search_box
from portfolio_app.ingestion.transaction_matching import exact_listings, instrument_fields, listing_currency, listing_label


def render_listing_picker(asset, listings, default, *, key, directory, currency, demo, searches,
                          allow_clear, automatic_query):
    controls = st.session_state.setdefault('import_controls', {})
    if key not in controls and default:
        controls[key + '_suggested'] = default
    ticker = st.session_state.setdefault(key, controls.get(key, default))
    controls[key] = ticker
    popup_key, search_key = key+'_picker', key+'_search'
    dispute_key = key + '_dispute'

    def toggle():
        if st.session_state[popup_key]:
            st.session_state.pop(search_key, None)
            st.session_state.pop(search_key + '_conflict', None)
            st.session_state[search_key+'_generation'] = uuid4().hex

    chosen = listings.get(ticker)
    popup = st.popover(literal_label(listing_label(chosen)) if chosen else tr('No price listing'),
                       help='Price listing · '+literal_label(asset), width='stretch', wrap=False,
                       key=popup_key, on_change=toggle)
    # Reserve the popup's size before lazy content arrives so placement can flip
    # above a field near the bottom of the viewport.
    with popup:
        panel = st.container(height=280, border=False)
    if not popup.open:
        return None if ticker and controls.get(dispute_key) == ticker else ticker
    with panel:
        state = st.session_state.get(search_key, {})
        query = normalized_query(state.get('query', ''))
        # Opening the picker grants no permission to send a private CSV label.
        lookup = query or automatic_query
        results, error = searches([lookup], directory, demo)[lookup] if len(lookup) >= 2 else ([], '')
        candidates = {**(listings if not query else {}), **{x.ticker:x for x in results}}
        if disputed := controls.get(dispute_key):
            # A rejected draft is not evidence for a new selection.
            if not any(item.ticker == disputed for item in results):
                candidates.pop(disputed, None)
        # Exact crypto identities can have a reporting-currency pair omitted by broad search.
        preferred = sorted({x.ticker.rsplit('-', 1)[0]+'-'+currency
                            for x in exact_listings(lookup, list(candidates.values()), kind='CRYPTOCURRENCY')}
                           - candidates.keys()) if lookup else []
        for extra, issue in searches(preferred, directory, demo).values():
            candidates.update({x.ticker:x for x in extra})
            error = error or issue
        ordered = sorted(candidates.values(), key=lambda x: (listing_currency(x) != currency, x.ticker))
        groups = result_groups([replace(x, currency=listing_currency(x), name=instrument_fields(x, asset)['name']) for x in ordered])

        generation = st.session_state.setdefault(search_key + '_generation', uuid4().hex)
        for group in groups:
            for row in group['listings']:
                row['receipt'] = listing_receipt(generation, candidates[row['ticker']])
        custom = st.session_state['import_tx_chosen_listings']

        def choose():
            choice = st.session_state.get(search_key, {}).get('selected') or {}
            if (not st.session_state.get(popup_key)
                    or st.session_state.get(search_key + '_generation') != generation
                    or normalized_query(choice.get('query', '')) != query):
                return
            selected = choice.get('ticker')
            listing = candidates.get(selected)
            if listing is None and not (selected == '' and allow_clear):
                return
            # A delayed click may belong to a prior opening or to a different
            # security that previously shared the same ticker and query.
            if choice.get('receipt') != (listing_receipt(generation, listing) if listing else generation):
                return
            if listing:
                if not demo:
                    try:
                        listing = InstrumentSearch(directory/'.cache'/'yahoo').details(listing)
                        if (isin := valid_isin(lookup)) and listing.isin and listing.isin != isin:
                            raise Unavailable(Failure.CONFLICT)
                    except Unavailable:
                        st.session_state[search_key + '_conflict'] = query
                        if selected == ticker:
                            controls[dispute_key] = ticker
                        return
                custom.setdefault(key, {})[selected] = listing
            controls.pop(dispute_key, None)
            controls.pop(key + '_suggested', None)
            st.session_state.pop(search_key + '_conflict', None)
            st.session_state[key] = controls[key] = selected
            st.session_state[popup_key] = False

        message = tr('No matching listings.') if len(lookup) >= 2 and not candidates else ''
        if st.session_state.get(search_key + '_conflict') == query:
            message = tr('The listing details conflict. Check the identifier, currency and instrument type.')
        elif error:
            message = tr(error)
        render_search_box(query, groups, message, ticker, key=search_key, compact=True,
                          allow_clear=allow_clear, on_selected_change=choose)
        if error and st.button(tr('Retry search'), key=search_key+'_retry'):
            for term in (lookup, *preferred):
                st.session_state['import_tx_listing_cache'].pop((term, demo), None)
            st.rerun()
    return None if ticker and controls.get(dispute_key) == ticker else ticker
