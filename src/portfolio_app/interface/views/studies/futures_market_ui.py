"""Price provenance and explicit market-data actions for the futures sandbox."""
from portfolio_app.interface.shared.language import format_message, tr
from datetime import date

import streamlit as st

from portfolio_app.studies.futures_market import EUREX_URL, QUOTE_FILE, apply_quote, load_observation, refresh_quote
from portfolio_app.portfolio.holdings import DataError


def render_market_reference(directory, position, revision):
    if position.instrument != 'FMWN':
        return
    with st.expander(tr('Dated FMWN market price')):
        st.markdown(format_message('[Eurex FMWN settlements]({eurex_url})', eurex_url=EUREX_URL))
        try:
            quote = load_observation(directory, QUOTE_FILE)
        except DataError as exc:
            st.warning(str(exc))
            quote = None
        if st.button(tr('Refresh Eurex settlement')):
            try:
                with st.spinner(tr('Reading the latest completed Eurex trading day…')):
                    refresh_quote(directory)
            except (OSError, ValueError) as exc:
                st.error(format_message('Quote refresh failed; saved position unchanged. {exc}', exc=exc))
            else:
                st.rerun()
        if quote:
            st.write(format_message('{price:,.2f} points · FMWN last trading day {contract_expiry} · Daily settlement for '
                '{quote_date}',
                price=quote['price'], contract_expiry=quote['contract_expiry'], quote_date=quote['quote_date']))
            st.caption(format_message('Retrieved {fetched_at}. This is a daily reference price, not a live bid/ask or execution '
                'price. The source supplies a business date, not a trade timestamp.',
                fetched_at=quote['fetched_at']))
            age = (date.today() - date.fromisoformat(quote['quote_date'])).days
            if age > 4:
                st.warning(format_message('The saved settlement is {age} calendar days old. Refresh before interpreting current risk.',
                    age=age))
            st.caption(tr('Starting at this settlement replaces both entry and mark, resets mock P&L, and backs up the prior position. '
                       'For a funded strategy, close the existing contract first to retain its P&L; previous contracts’ gains and cash are preserved. '
                       'Downloading a new quote alone never changes an existing trade.'))
            if st.button(tr('Start mock at saved settlement')):
                try:
                    apply_quote(directory, revision)
                except (OSError, ValueError) as exc:
                    st.error(str(exc))
                else:
                    st.rerun()
        else:
            st.warning(tr('No dated market price is loaded. The default 500 points are invented and cannot represent current exposure.'))


def render_price_provenance(position, entry, mark):
    if position.quote_date:
        st.caption(format_message('Price reference: {reference_price:,.2f} points, Eurex daily settlement {quote_date}; contract '
            'last trading day {contract_expiry}. No intraday timestamp or executable bid/ask is available.',
            reference_price=position.reference_price, quote_date=position.quote_date, contract_expiry=position.contract_expiry))
        if position.entry_date:
            st.caption(format_message('Simulated entry: {entry_date} at {entry_reference_price:,.2f} points. {value}. This is not an '
                'executed trade.',
                entry_date=position.entry_date, entry_reference_price=position.entry_reference_price, value=position.entry_convention or 'Assumed execution at the dated daily settlement'))
            st.markdown(format_message('[Entry settlement source]({entry_price_source}) · [Mark settlement source]({price_source})',
                entry_price_source=position.entry_price_source, price_source=position.price_source))
            if entry != position.entry_reference_price:
                st.warning(tr('Entry price override: the simulated entry differs from its dated settlement.'))
            if mark != position.reference_price:
                st.warning(tr('Mark price override: the simulated mark differs from its dated settlement.'))
        elif entry != position.reference_price or mark != position.reference_price:
            st.warning(tr('Price override: the entry or mark differs from the saved settlement. These edited prices are hypothetical.'))
        if (date.today() - date.fromisoformat(position.quote_date)).days > 4:
            st.warning(tr('This price reference is more than four calendar days old. Refresh the settlement for a current experiment.'))
    else:
        st.caption(tr('The initial 500-point prices are invented, not a live quote. Changing entry price redefines '
                   'the simulated investment; changing the current price changes its cumulative gain or loss.'))
