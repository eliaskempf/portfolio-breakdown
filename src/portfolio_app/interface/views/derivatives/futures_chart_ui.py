"""Underlying market context in the ordinary position chart component."""
from portfolio_app.interface.shared.language import format_message, tr
import streamlit as st

from portfolio_app.derivatives.futures_chart_reference import REFERENCES, WORLD_ETF_LISTINGS, reference_for
from portfolio_app.interface.views.history.market_history_ui import render_market_history


def render_futures_chart(directory, contracts, *, key):
    @st.fragment(key=key+'reference_chart')
    def chart():
        _render_futures_chart(directory, contracts, key)
    chart()


def _render_futures_chart(directory, contracts, key):
    unique = {(c.exchange, c.product, c.currency, c.return_convention): c for c in contracts}
    choices = list(unique)
    selected = st.session_state.get(key+'selected_market', choices[0])
    if selected not in unique:
        selected = choices[0]
    if len(choices) > 1:
        selected = st.selectbox(tr('Contract market'), choices, index=choices.index(selected),
            format_func=lambda item: f'{item[1]} · {item[2]} · {item[3]} return', key=key+'market')
        st.session_state[key+'selected_market'] = selected

    reference = reference_for(unique[selected])
    verified = reference is not None
    if not verified:
        saved_key = key+'selected_reference_'+':'.join(selected)
        chosen = st.session_state.get(saved_key)
        options = [None, *REFERENCES]
        symbol = st.selectbox(tr('Chart reference'), options,
            index=options.index(chosen) if chosen in options else 0,
            format_func=lambda symbol: (tr('Choose a reference') if symbol is None else
                f'{REFERENCES[symbol].name} · {REFERENCES[symbol].currency} · {REFERENCES[symbol].convention}'),
            key=key+'reference_'+':'.join(selected))
        st.session_state[saved_key] = symbol
        reference = REFERENCES.get(symbol)
        if not reference:
            return

    if verified and reference.ticker.startswith('MSCI:990100:NETR:'):
        selection = st.segmented_control(tr('Chart series'), ['Index', 'ETF comparison'],
            format_func=tr, default='Index', required=True, label_visibility='collapsed',
            key=key+reference.ticker+'_series')
        if selection == 'ETF comparison':
            ticker = WORLD_ETF_LISTINGS[reference.currency]

            def etf_details(result):
                label = f'iShares Core MSCI World UCITS ETF · {ticker} · {result.currency or reference.currency}'
                st.caption(label,
                    help=tr('Closing prices from Yahoo Finance. Fund expenses, trading hours and tracking '
                            'differences can cause returns to differ from the index. This chart has no effect '
                            'on settlements, strategy returns, risk or alerts.'))

            render_market_history(ticker, directory, key=key+ticker+'_', compact=True,
                expected_currency=reference.currency, render_details=etf_details)
            return

    subtitle = f'{reference.name} · {reference.convention} · {reference.currency}'
    if not verified:
        subtitle += ' · ' + tr('Unverified comparison')

    def chart_details(result):
        notes = [format_message('Source: {source} · {ticker} · {currency}',
                    source=reference.source, ticker=reference.ticker, currency=reference.currency),
                 tr('Native index points, not futures prices or personal returns. '
                    'Contract quantities, futures basis, rolls, fees and recorded taxes are excluded. '
                    'Changing portfolio currency does not convert index levels into cash prices.')]
        if result.fetched_at:
            notes.append(format_message('History last retrieved: {fetched_at}', fetched_at=result.fetched_at))
        if result.note and result.status in {'fresh', 'cached'}:
            notes.append(result.note)
        st.caption(subtitle, help='\n\n'.join(notes))

    render_market_history(reference.ticker, directory, key=key+reference.ticker+'_',
        index_points=True, expected_currency=reference.currency, compact=True,
        reference_source=reference.source, render_details=chart_details)
