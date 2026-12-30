"""Nonblocking refresh of tracked series only."""

from datetime import date, datetime, timezone
from time import monotonic

import streamlit as st

from portfolio_app.market.acquisition import fresh_request
from portfolio_app.market.market_data import coordinator
from portfolio_app.market.option_market import current_marks, update_market


def portfolio_marks(directory, journal, state, *, online=False, force=False):
    if not journal.option_series:
        return {}
    now = datetime.now(timezone.utc)
    if online and any(c.provider_symbol for c in journal.option_series):
        workspace = str(directory.resolve())
        key = ('option_refresh', workspace)
        previous, stamp, last = st.session_state.get(str(key), (None, '', 0.0))
        series = tuple(c.provider_symbol for c in journal.option_series)
        history = force or stamp != now.date() or previous != series
        if history or monotonic() - last >= 900:

            def work():
                with fresh_request(force):
                    changed, _ = update_market(directory, journal, state, history=history)
                return changed

            if coordinator.request(workspace, 'option marks', work, channel='valuation'):
                st.session_state[str(key)] = series, now.date(), monotonic()
    return current_marks(directory, journal, date.today())
