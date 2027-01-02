"""The option editor must bind each leg to the holding displayed to the user."""

import pandas as pd
from streamlit.testing.v1 import AppTest

from test_ui import by_label


def _render():
    import streamlit as st
    from portfolio_app.interface.views.derivatives.option_trade_ui import leg_editor
    from portfolio_app.portfolio.holdings import DataError

    st.session_state.contracts = []
    try:
        rows = leg_editor(st.session_state.holdings, 'USD', 'draft_', offline=False, simulation=True)
    except DataError as error:
        st.error(str(error))
    else:
        st.session_state.contracts = [(c.underlying_id, c.listing) for c, *_ in rows if c]


def _editor(*holdings):
    app = AppTest.from_function(_render, default_timeout=10)
    app.session_state.holdings = pd.DataFrame([
        dict(id=asset, name=name, ticker=ticker, instrument_type='equity', isin='')
        for asset, name, ticker in holdings
    ])
    app.run()
    by_label(app.get('button_group'), 'Contract entry').set_value('manual').run()
    assert not app.exception
    return app


def test_unclassified_holdings_do_not_prevent_manual_option_entry():
    app = AppTest.from_function(_render, default_timeout=10)
    app.session_state.holdings = pd.DataFrame([dict(id='other', name='Untyped', ticker='SYN')])
    app.run()
    assert not app.exception
    by_label(app.get('button_group'), 'Contract entry').set_value('manual').run()
    assert not app.exception
    assert app.session_state.contracts == [('syn', 'SYN')]


def test_manual_holding_owns_its_ticker_and_switching_back_resolves_the_typed_symbol():
    app = _editor(('one', 'First', 'SYN'), ('two', 'Second', 'ABC'))
    assert app.session_state.contracts == [('one', 'SYN')]
    by_label(app.radio, 'Underlying').set_value('held').run()
    assert not app.session_state.contracts
    for asset, ticker in [('one', 'SYN'), ('two', 'ABC')]:
        by_label(app.radio, 'Select the exact holding.').set_value((asset, ticker)).run()
        assert not app.text_input
        assert app.session_state.contracts == [(asset, ticker)]
    by_label(app.radio, 'Underlying').set_value('ticker').run()
    by_label(app.text_input, 'Listing ticker').set_value(' other-ticker ').run()
    assert app.session_state.contracts == [('other-ticker', 'OTHER-TICKER')]
    by_label(app.text_input, 'Listing ticker').set_value('ONE').run()
    assert app.error and not app.session_state.contracts


def test_duplicate_ticker_requires_explicit_holding_and_does_not_follow_another_ticker():
    app = _editor(('one', 'Same', 'SYN'), ('two', 'Same', 'SYN'))
    assert not app.session_state.contracts
    choices = by_label(app.radio, 'Select the exact holding.')
    assert len(set(choices.options)) == 2
    choices.set_value(('two', 'SYN')).run()
    assert app.session_state.contracts == [('two', 'SYN')]
    by_label(app.text_input, 'Listing ticker').set_value('ABC').run()
    assert app.session_state.contracts == [('abc', 'ABC')]


def test_unlisted_manual_holding_cannot_borrow_a_second_holdings_ticker():
    app = _editor(('manual', 'Unlisted', ''), ('two', 'Second', 'ABC'))
    by_label(app.radio, 'Underlying').set_value('held').run()
    by_label(app.radio, 'Select the exact holding.').set_value(('manual', '')).run()
    by_label(app.text_input, 'Listing ticker').set_value('FREE').run()
    assert app.session_state.contracts == [('manual', 'FREE')]
    by_label(app.text_input, 'Listing ticker').set_value(' abc ').run()
    assert app.error and not app.session_state.contracts


def test_filtering_out_a_selected_holding_clears_the_underlying():
    app = _editor(*[(f'id{i}', f'Example {i}', f'UNIT{i}') for i in range(10)])
    by_label(app.radio, 'Underlying').set_value('held').run()
    by_label(app.text_input, 'Search').set_value('UNIT7').run()
    choice = by_label(app.radio, 'Select the exact holding.')
    assert len(choice.options) == 1
    choice.set_value(('id7', 'UNIT7')).run()
    assert app.session_state.contracts == [('id7', 'UNIT7')]
    by_label(app.text_input, 'Search').set_value('unknown').run()
    assert not app.exception and not app.session_state.contracts


def test_listed_strike_cannot_retain_another_holdings_identity(monkeypatch):
    from portfolio_app.market.instruments import Instrument
    from portfolio_app.market.option_market import YahooOptions
    from test_option_entry_ui import listed_chain

    expiry = '2033-12-16'
    requests = []
    monkeypatch.setattr(YahooOptions, 'expiries', lambda self, ticker: [expiry])

    def chain(self, ticker, day):
        requests.append((ticker, day))
        return listed_chain(ticker, day)

    monkeypatch.setattr(YahooOptions, 'chain', chain)
    app = _editor(('one', 'Same', 'SYN'), ('two', 'Same', 'SYN'))
    app.session_state.draft_chosen = Instrument('SYN', 'Same')
    by_label(app.get('button_group'), 'Contract entry').set_value('listed').run()
    assert not app.session_state.contracts and not requests
    by_label(app.radio, 'Select the exact holding.').set_value(('one', 'SYN')).run()
    by_label(app.get('button_group'), 'Expiry').set_value(expiry).run()
    by_label(app.selectbox, 'Strike 1').select_index(0).run()
    assert app.session_state.contracts == [('one', 'SYN')]
    by_label(app.radio, 'Select the exact holding.').set_value(('two', 'SYN')).run()
    assert not app.exception
    assert not app.session_state.contracts
    by_label(app.selectbox, 'Strike 1').select_index(0).run()
    assert app.session_state.contracts == [('two', 'SYN')]
    assert requests == [('SYN', expiry)]


def test_generated_label_cannot_shadow_literal_holding():
    app = _editor(('one', 'Name', ''), ('two', 'Name', ''), ('manual', 'Name · one', ''))
    by_label(app.radio, 'Underlying').set_value('held').run()
    selection = by_label(app.radio, 'Select the exact holding.')
    assert len(set(selection.options)) == 3
    selection.set_value(('one', '')).run()
    by_label(app.text_input, 'Listing ticker').set_value('NEW').run()
    assert app.session_state.contracts == [('one', 'NEW')]


def test_two_verified_symbols_at_same_strike_remain_selectable(monkeypatch):
    from portfolio_app.market.instruments import Instrument
    from portfolio_app.market.option_market import OptionReader
    from test_option_entry_ui import listed_chain

    expiry = '2033-12-16'
    chain = listed_chain('SYN', expiry)
    chain.calls = pd.concat([chain.calls, chain.calls.assign(contractSymbol='Other-series')], ignore_index=True)
    monkeypatch.setattr(OptionReader, 'expiries', lambda *_: [expiry])
    monkeypatch.setattr(OptionReader, 'chain', lambda *_: chain)
    app = _editor(('one', 'Name', 'SYN'))
    app.session_state.draft_chosen = Instrument('SYN', 'Name')
    by_label(app.get('button_group'), 'Contract entry').set_value('listed').run()
    by_label(app.get('button_group'), 'Expiry').set_value(expiry).run()
    for i, symbol in enumerate(chain.calls.contractSymbol):
        strike = by_label(app.selectbox, 'Strike 1')
        assert len(set(strike.options)) == 2 and symbol in strike.options[i]
        strike.select_index(i).run()
        assert by_label(app.selectbox, 'Strike 1').value.provider_symbol == symbol
