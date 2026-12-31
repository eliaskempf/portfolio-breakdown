"""Review and save only synthetic fund data through the real setup controls."""
from functools import partial

import pytest
from streamlit.testing.v1 import AppTest

from portfolio_app.funds.etf import load_funds
from portfolio_app.funds.etf_setup import prepare_draft
from portfolio_app.interface.views.funds import etf_setup_ui
from test_etf_discovery import FUND, PRODUCT, Provider
from test_ui import by_label


@pytest.fixture
def preview(tmp_path, monkeypatch):
    issuer = Provider()
    monkeypatch.setattr(etf_setup_ui, 'prepare_draft', partial(prepare_draft, fetch=issuer))
    app = AppTest.from_string(f"""
from pathlib import Path
import pandas as pd
from portfolio_app.interface.views.funds.etf_setup_ui import render_setup

holding = dict(id='sample', position_id='sample', isin={FUND!r}, instrument_type='etf',
               name='Invented fund', shares=1.)
render_setup(Path({str(tmp_path)!r}), pd.DataFrame([holding]), [])
""").run()
    by_label(app.text_input, 'Official iShares, Xtrackers, Amundi, Vanguard or State Street/SPDR product URL').set_value(PRODUCT).run()
    by_label(app.button, 'Preview breakdown').click().run()
    assert not app.exception and len(app.dataframe) == 1
    assert 'etf_setup_preview' in app.session_state
    assert not load_funds(tmp_path/'etfs')
    return app, issuer


def test_unchanged_review_survives_rerun_without_a_second_fetch(preview, tmp_path):
    app, issuer = preview
    calls = issuer.calls.copy()
    app.run()
    assert not app.exception and len(app.dataframe) == 1
    by_label(app.button, 'Save breakdown').click().run()
    assert not app.exception and 'etf_setup_preview' not in app.session_state
    assert load_funds(tmp_path/'etfs')[0].isin == FUND
    assert issuer.calls == calls


@pytest.mark.parametrize('different_url', [False, True])
def test_failed_preview_clears_earlier_confirmation_until_fresh_success(preview, tmp_path, different_url):
    app, issuer = preview
    original = issuer.holdings
    issuer.holdings = b'{"currencyCode":"USD",' + original[1:]
    if different_url:
        by_label(app.text_input, 'Official iShares, Xtrackers, Amundi, Vanguard or State Street/SPDR product URL').set_value(PRODUCT + '-alternate').run()
    by_label(app.button, 'Preview breakdown').click().run()
    assert not app.exception and app.warning
    assert 'etf_setup_preview' not in app.session_state
    assert not app.dataframe and 'Save breakdown' not in [button.label for button in app.button]
    by_label(app.text_input, 'Official iShares, Xtrackers, Amundi, Vanguard or State Street/SPDR product URL').set_value(PRODUCT).run()
    assert 'Save breakdown' not in [button.label for button in app.button]
    assert not load_funds(tmp_path/'etfs')
    issuer.holdings = original.replace(b'Invented issuer bond one', b'Updated example')
    by_label(app.button, 'Preview breakdown').click().run()
    assert not app.exception and 'Updated example' in app.dataframe[0].value.name.tolist()
    by_label(app.button, 'Save breakdown').click().run()
    assert not app.exception
    assert 'Updated example' in load_funds(tmp_path/'etfs')[0].constituents.name.tolist()

def test_only_eligible_positions_can_start_a_source(tmp_path):
    app = AppTest.from_string(f"""
from pathlib import Path
import pandas as pd
from portfolio_app.interface.views.funds.etf_setup_ui import render_setup

rows = [dict(position_id=kind, id=kind, shares=1., name=kind, instrument_type=kind)
        for kind in ('option', 'future', 'liability', 'cash', 'equity', 'bond', 'physical', 'crypto', 'etc')]
rows.append(dict(position_id='sold', id='sold', shares=0., name='Sold ETF', instrument_type='etf'))
render_setup(Path({str(tmp_path)!r}), pd.DataFrame(rows), [])
""").run()
    assert not app.exception and not app.radio and not app.button
    assert [c.value for c in app.caption] == ['No eligible fund positions.']


def test_source_url_stays_inside_one_link_and_hides_credentials():
    from portfolio_app.interface.views.funds.etf_ui import _source_url

    url = 'https://example.invalid/evidence?id=1&locale=en%2Fde'
    assert _source_url(url) == url
    assert _source_url('https://example.invalid/x) ![unexpected](https://other.invalid/x') == (
        'https://example.invalid/x%29%20%21%5Bunexpected%5D%28https://other.invalid/x')
    for invalid in ('file:///file.csv', 'https://user@example.invalid/x', 'http://[', 'Manual CSV', None):
        assert not _source_url(invalid)


def test_fund_editor_keeps_only_the_matching_preview(tmp_path, monkeypatch):
    issuer = Provider()
    monkeypatch.setattr(etf_setup_ui, 'prepare_draft', partial(prepare_draft, fetch=issuer))
    app = AppTest.from_string(f"""
from pathlib import Path
import pandas as pd
import streamlit as st
from portfolio_app.interface.views.funds.etf_setup_ui import render_setup

rows = [dict(id=str(n), position_id=str(n), isin={FUND!r} if not n else '',
             shares=1., name=f'Invented fund {{n}}', instrument_type='etf',
             current_value_reporting=st.session_state.get('price', 5.)) for n in range(8)]
rows[0]['ticker'] = st.session_state.get('listing', '')
render_setup(Path({str(tmp_path)!r}) / st.session_state.get('area', 'one'), pd.DataFrame(rows), [])
""").run()

    label = 'Official iShares, Xtrackers, Amundi, Vanguard or State Street/SPDR product URL'

    def review():
        by_label(app.text_input, label).set_value(PRODUCT).run()
        by_label(app.button, 'Preview breakdown').click().run()
        assert not app.exception and 'etf_setup_preview' in app.session_state
        assert by_label(app.button, 'Save breakdown')

    def check_reset():
        assert not app.exception and 'etf_setup_preview' not in app.session_state
        assert by_label(app.text_input, label).value == ''
        assert by_label(app.button, 'Preview breakdown').disabled
        assert not any(b.label == 'Save breakdown' for b in app.button)

    review()
    app.session_state['price'] = 7.
    app.run()
    assert by_label(app.button, 'Save breakdown')
    app.session_state['area'] = 'two'
    app.run()
    check_reset()
    review()
    app.session_state['listing'] = 'TEST'
    app.run()
    check_reset()
    by_label(app.text_input, 'Search · Fund position').set_value('fund 7').run()
    assert by_label(app.radio, 'Fund position').value == '7'
    check_reset()
    by_label(app.text_input, 'Search · Fund position').set_value('no such label').run()
    assert not app.exception and not app.button and app.caption[0].value == 'No matching rows.'
    assert not list(tmp_path.rglob('*.yaml'))
