"""Underlying market context in the ordinary position chart component."""
from portfolio_app.interface.shared.language import format_message, tr
import streamlit as st

from portfolio_app.derivatives.futures_chart_reference import REFERENCES, reference_for
from portfolio_app.interface.shared.quote_sources import describe_source
from portfolio_app.interface.shared.visible_choices import choose
from portfolio_app.interface.views.history.market_history_ui import render_market_history
from portfolio_app.market.conversion import ConvertedSource


def _price_notes(result, ticker):
    if not result.prices:
        return [ticker]
    source = result.source
    converted = isinstance(source, ConvertedSource)
    notes = [format_message('Source: {source} · {ticker} · {currency}',
             source=describe_source(source) if converted else source.origin,
             ticker=ticker, currency=result.currency) if source else ticker]
    stamp = source.retrieved if source else result.fetched_at
    if not converted and stamp:
        notes.append(format_message('History last retrieved: {fetched_at}', fetched_at=stamp))
        if source and source.fallback:
            notes.append(tr('Backup source'))
    if result.note and result.status in {'fresh', 'cached'}:
        notes.extend(tr(line) for line in result.note.splitlines())
    return notes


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
        markets = {item: f'{item[1]} · {item[2]} · {item[3]} return' for item in choices}
        selected = choose(tr('Contract market'), markets, key+'market', required=False, initial=selected)
        if selected is None:
            return
        st.session_state[key+'selected_market'] = selected

    reference = reference_for(unique[selected])
    verified = reference is not None
    if not verified:
        saved_key = key+'selected_reference_'+':'.join(selected)
        options = {'': tr('Choose a reference')}
        options.update({symbol: f'{item.name} · {symbol} · {item.currency} · {item.convention}'
                        for symbol, item in REFERENCES.items()})
        symbol = choose(tr('Chart reference'), options, key+'reference_'+':'.join(selected),
                        required=False, initial=st.session_state.get(saved_key) or '')
        if symbol is None:
            return
        st.session_state[saved_key] = symbol
        reference = REFERENCES.get(symbol)
        if not reference:
            return

    if not reference.index_points:
        ticker = reference.ticker
        def etf_details(result):
            units = result.currency if result.prices else reference.currency
            label = f'{reference.name} · {ticker} · {units}'
            label += ' · ' + (tr('ETF proxy') if verified else tr('Unverified comparison'))
            notes = _price_notes(result, ticker)
            notes.append(tr('Fund expenses, trading hours and tracking differences can cause returns to differ '
                            'from the index. This chart has no effect on settlements, strategy returns, risk or alerts.'))
            st.caption(label, help='\n\n'.join(notes))

        render_market_history(ticker, directory, key=key+ticker+'_', compact=True,
            expected_currency=reference.currency, render_details=etf_details)
        return

    subtitle = f'{reference.name} · {reference.convention} · {reference.currency}'
    if not verified:
        subtitle += ' · ' + tr('Unverified comparison')

    def chart_details(result):
        notes = _price_notes(result, reference.ticker)
        notes.append(tr('Native index points, not futures prices or personal returns. '
                    'Contract quantities, futures basis, rolls, fees and recorded taxes are excluded. '
                    'Changing portfolio currency does not convert index levels into cash prices.'))
        st.caption(subtitle, help='\n\n'.join(notes))

    render_market_history(reference.ticker, directory, key=key+reference.ticker+'_',
        index_points=True, expected_currency=reference.currency, compact=True,
        render_details=chart_details)
