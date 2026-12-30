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
    app.text_input(key='etf_setup_url').set_value(PRODUCT).run()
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
        app.text_input(key='etf_setup_url').set_value(PRODUCT + '-alternate').run()
    by_label(app.button, 'Preview breakdown').click().run()
    assert not app.exception and app.warning
    assert 'etf_setup_preview' not in app.session_state
    assert not app.dataframe and 'Save breakdown' not in [button.label for button in app.button]
    app.text_input(key='etf_setup_url').set_value(PRODUCT).run()
    assert 'Save breakdown' not in [button.label for button in app.button]
    assert not load_funds(tmp_path/'etfs')
    issuer.holdings = original.replace(b'Invented issuer bond one', b'Updated example')
    by_label(app.button, 'Preview breakdown').click().run()
    assert not app.exception and 'Updated example' in app.dataframe[0].value.name.tolist()
    by_label(app.button, 'Save breakdown').click().run()
    assert not app.exception
    assert 'Updated example' in load_funds(tmp_path/'etfs')[0].constituents.name.tolist()
