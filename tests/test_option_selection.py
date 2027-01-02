"""Option entry uses one underlying identity for both discovery and manual legs."""
import pandas as pd
from streamlit.testing.v1 import AppTest

from portfolio_app.interface.views.derivatives import option_trade_ui
from portfolio_app.market.contracts import OptionChain


def render():
    import streamlit as st
    from portfolio_app.interface.views.derivatives.option_trade_ui import leg_editor
    from portfolio_app.portfolio.holdings import DataError

    st.session_state.contracts = []
    try:
        rows = leg_editor(st.session_state.holdings, 'USD', 'draft', offline=False, simulation=True)
    except DataError as exc:
        st.error(str(exc))
    else:
        st.session_state.contracts = [(c.underlying_id, c.listing, c.provider_symbol) for c, *_ in rows if c]


def editor(*rows):
    app = AppTest.from_function(render, default_timeout=10)
    app.session_state['holdings'] = pd.DataFrame(
        [dict(id=identity, name=name, ticker=ticker, instrument_type='equity', isin='') for identity, name, ticker in rows]
    )
    app.run()
    widget(app.get('button_group'), 'Contract entry').set_value('manual').run()
    assert not app.exception
    return app


def widget(collection, label):
    return next(w for w in collection if w.label == label)


def change(control, value):
    app = control.set_value(value).run()
    assert not app.exception


def test_a_chosen_holding_and_its_ticker_change_together():
    app = editor(('one', 'Invented', 'SYN'), ('two', 'Other', 'ABC'))
    assert app.session_state.contracts == [('one', 'SYN', '')]
    change(widget(app.radio, 'Underlying'), 'held')
    assert not app.session_state.contracts
    change(widget(app.radio, 'Select the exact holding.'), ('one', 'SYN'))
    assert not app.text_input and app.session_state.contracts == [('one', 'SYN', '')]
    change(widget(app.radio, 'Select the exact holding.'), ('two', 'ABC'))
    assert app.session_state.contracts == [('two', 'ABC', '')]
    change(widget(app.radio, 'Underlying'), 'ticker')
    change(widget(app.text_input, 'Listing ticker'), 'Other-Symbol')
    assert app.session_state.contracts == [('other-symbol', 'OTHER-SYMBOL', '')]
    change(widget(app.text_input, 'Listing ticker'), 'ONE')
    assert app.error and not app.session_state.contracts


def test_same_ticker_requires_a_distinguishable_choice_and_a_new_query_clears_the_id():
    app = editor(('one', 'Invented', 'SYN'), ('two', 'Invented', 'SYN'))
    assert not app.session_state.contracts
    choose = widget(app.radio, 'Select the exact holding.')
    assert len(set(choose.options)) == 2
    change(choose, ('two', 'SYN'))
    assert app.session_state.contracts == [('two', 'SYN', '')]
    change(widget(app.text_input, 'Listing ticker'), ' abc ')
    assert app.session_state.contracts == [('abc', 'ABC', '')]


def test_an_unlisted_holding_can_take_manual_terms_but_cannot_qualify_an_automatic_chain():
    app = editor(('manual', 'Invented', ''), ('other', 'Other', 'ABC'))
    change(widget(app.radio, 'Underlying'), 'held')
    change(widget(app.radio, 'Select the exact holding.'), ('manual', ''))
    change(widget(app.text_input, 'Listing ticker'), 'SYN')
    assert not app.toggle and app.session_state.contracts == [('manual', 'SYN', '')]
    change(widget(app.text_input, 'Listing ticker'), 'ABC')
    assert app.error and not app.session_state.contracts


def test_search_filters_holdings_locally_and_listed_contracts_follow_the_selected_asset(monkeypatch):
    calls = []

    class Reader:
        def expiries(self, ticker):
            calls.append(('expiry', ticker))
            return ['2028-01-21']

        def chain(self, ticker, expiry):
            calls.append(('chain', ticker, expiry))
            rows = pd.DataFrame([dict(contractSymbol='ABC280121C00100000', strike=100., currency='USD',
                                     contractSize='REGULAR')])
            return OptionChain(rows, None, dict(symbol=ticker, currency='USD'), expiry)

    monkeypatch.setattr(option_trade_ui, 'YahooOptions', Reader)
    items = [(f'key{i}', f'Example {i}', f'UNIT{i}') for i in range(10)]
    app = editor(*items, ('abc-id', 'Distinct holding', 'ABC'))
    change(widget(app.radio, 'Underlying'), 'held')
    change(app.text_input[0], 'distinct')
    result = widget(app.radio, 'Select the exact holding.')
    assert len(result.options) == 1 and not calls
    change(result, ('abc-id', 'ABC'))
    from portfolio_app.market.instruments import Instrument
    app.session_state.draftchosen = Instrument('ABC', 'Distinct holding')
    change(widget(app.get('button_group'), 'Contract entry'), 'listed')
    assert not app.session_state.contracts
    change(widget(app.get('button_group'), 'Expiry'), '2028-01-21')
    widget(app.selectbox, 'Strike 1').select_index(0).run()
    assert not app.exception
    assert app.session_state.contracts == [('abc-id', 'ABC', 'ABC280121C00100000')]
    widget(app.button, 'Change underlying').click().run()
    assert not app.session_state.contracts
    assert calls == [('expiry', 'ABC'), ('chain', 'ABC', '2028-01-21')]


def test_delivery_selects_exact_holding_and_same_day_trade(monkeypatch):
    from portfolio_app.ledger import security_history
    from portfolio_app.interface.views.derivatives import option_trade_ui

    def delivery():
        from types import SimpleNamespace as Record
        import pandas as pd
        import streamlit as st
        from portfolio_app.interface.views.derivatives.option_trade_ui import _resolve
        from test_options import LOW, SPREAD, DAY

        rows = pd.DataFrame([dict(name='Same', account='Same', shares=10, id=LOW.underlying_id,
                                  position_id=p) for p in ('first', 'second')])
        books = [Record(position_id=p, active=True) for p in rows.position_id]
        leg = Record(balance=Record(contract=LOW, quantity=1, id='leg'))
        st.session_state.review = _resolve(Record(securities=books), rows, [leg], SPREAD, DAY, {}, 'trial')

    from types import SimpleNamespace
    from test_options import DAY
    monkeypatch.setattr(security_history, 'selected_events', lambda book: [
        SimpleNamespace(id=book.position_id + suffix, kind='buy', quantity=1, gross=10, date=DAY)
        for suffix in ('-a', '-b')])
    monkeypatch.setattr(option_trade_ui, 'deliver', lambda *args, **kw: (kw['position_id'], kw['security_id']))
    app = AppTest.from_function(delivery).run()
    change(widget(app.radio, 'Confirmed outcome'), 'deliver')
    assert len(set(widget(app.radio, 'Delivery holding').options)) == 2
    for identity, suffix in [('first', '-a'), ('second', '-b')]:
        change(widget(app.radio, 'Delivery holding'), identity)
        matches = widget(app.radio, 'Link existing trade')
        assert len(set(matches.options)) == 3
        change(matches, identity + suffix)
        widget(app.button, 'Review transaction').click().run()
        assert app.session_state.review == (identity, identity + suffix)
