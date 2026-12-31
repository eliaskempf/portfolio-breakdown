"""Reconcile a selected market listing with existing instrument IDs."""

import pandas as pd

from portfolio_app.market.acquisition import Failure, Unavailable
from portfolio_app.market.contracts import ListingDetails, verify_listing
from portfolio_app.market.instruments import Instrument, valid_isin


def saved_instrument(holdings: pd.DataFrame, listing: Instrument, *, requested_isin: str = '') -> str | None:
    """Return None for a new ticker. Require an explicit choice on uncertainty.

    An instrument may have several account rows. A query is a constraint, never
    evidence of an ISIN. A purchase currency says nothing about the quote unit.
    """
    ticker = listing.ticker.strip().upper()
    if not ticker:
        raise Unavailable(Failure.INCOMPLETE)
    rows = holdings.loc[holdings['ticker'].eq(ticker)]
    if rows.empty:
        return None
    isin = valid_isin(listing.isin)
    if listing.isin and not isin or requested_isin and requested_isin != isin:
        raise Unavailable(Failure.CONFLICT)
    if rows['id'].nunique() > 1:
        # A partial type match or a missing ISIN must not break a ticker tie.
        if not isin:
            raise Unavailable(Failure.INCOMPLETE)
        rows = rows.loc[rows['isin'].eq(isin)]
        if rows['id'].nunique() != 1:
            raise Unavailable(Failure.CONFLICT)
    # parse_holdings already verifies consistent tickers and ISINs per ID.
    # Product types, however, can differ between rows of an older file.
    kind = 'crypto' if listing.kind == 'CRYPTOCURRENCY' else listing.kind.lower()
    incoming = ListingDetails(isin=isin, kind=kind)
    for row in rows.itertuples():
        saved_kind = getattr(row, 'instrument_type', '').lower()
        saved = ListingDetails(isin=row.isin, kind='' if saved_kind == 'unknown' else saved_kind)
        verify_listing(saved, incoming)
    return rows['id'].iloc[0]
