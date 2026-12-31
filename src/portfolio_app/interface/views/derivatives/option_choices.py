"""Option entry choices. Keep a selected holding and its listing together."""
import re

import streamlit as st

from portfolio_app.interface.shared.language import tr
from portfolio_app.interface.shared.listing_picker import literal_label
from portfolio_app.interface.shared.visible_choices import choose
from portfolio_app.portfolio.holdings import DataError


def underlying(holdings, key, *, simulation=False) -> tuple[str, str, bool]:
    """Return asset ID, listing and whether listed-contract discovery is available."""
    eligible = holdings.loc[holdings.instrument_type.isin(['equity', 'etf'])]
    held = {(r.id, r.ticker.strip().upper()): f'{r.name} · {r.ticker}' if r.ticker else r.name
            for r in eligible.itertuples() if isinstance(r.ticker, str)}
    if held:
        modes = {'ticker': tr('Enter ticker'), 'held': tr('Held')}
        mode = st.radio(tr('Underlying'), list(modes), format_func=modes.get, horizontal=True,
                        key=key + 'underlying')
        if mode == 'held':
            selection = choose(tr('Select the exact holding.'), held, key + 'holding', required=False)
            if not selection:
                return '', '', False
            aid, listing = selection
            if listing:
                return aid, listing, True
            # A deliberately unlisted holding can still be used for manual
            # terms. Its entered label cannot qualify an automatic chain.
            listing = st.text_input(tr('Listing ticker'), key=key + 'manual_' + aid).strip().upper()
            if listing and any(listing == ticker for _, ticker in held):
                raise DataError(tr('Check the underlying identity.'))
            return aid, listing, False

    listing = st.text_input(tr('Listing ticker'), 'SYN' if simulation else '', key=key + 'ticker').strip().upper()
    if not listing:
        return '', '', False
    matches = {identity: label for identity, label in held.items() if identity[1] == listing}
    if len(matches) > 1:
        selected = choose(tr('Select the exact holding.'), matches, key + 'match_' + listing, required=False)
        return (*selected, True) if selected else ('', '', False)
    if matches:
        identity, label = next(iter(matches.items()))
        st.caption(literal_label(label))
        return (*identity, True)
    aid = re.sub('[^a-z0-9]+', '-', listing.lower()).strip('-')
    if not aid or holdings.id.eq(aid).any():
        raise DataError(tr('Check the underlying identity.'))
    return aid, listing, True
