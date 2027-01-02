"""Synthetic histories only; chart references never alter account records."""
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from portfolio_app.derivatives.derivative_market import CATALOG, make_contract
from portfolio_app.derivatives.futures_chart_reference import reference_for
from portfolio_app.market.history import HistoryResult
from test_ui import by_label


@pytest.mark.parametrize('product', ['FMWN', 'FMWO', 'FMWB', 'FDAX', 'FDXM', 'FDXS', 'FESX', 'FTUK', 'FSXE', 'FXXP'])
def test_catalog_references_match_contract_currency(product):
    contract = make_contract(product, '2027-03-19')
    reference = reference_for(contract)
    assert reference.currency == contract.currency
    assert reference.index_points == (product not in {'FMWN','FMWO','FMWB'})
    assert reference_for(replace(contract, exchange='CUSTOM')) is None
    assert reference_for(replace(contract, return_convention='unknown')) is None
    assert reference_for(replace(contract, currency='USD' if contract.currency != 'USD' else 'GBP')) is None


def start_chart(tmp_path, monkeypatch, *, product='FMWN', currency='EUR', status='fresh', supplied_currency=None,
                source=None):
    calls=[]
    def get(ticker, period, **kwargs):
        calls.append((ticker, period, kwargs))
        denomination = ('EUR' if ticker.endswith('EUR=X') else
                        supplied_currency or {'^FTSE':'GBP', 'IWDA.L':'USD', 'SWDA.L':'GBP'}.get(ticker,'EUR'))
        values = (.9, .91) if ticker == 'USDEUR=X' else (1.2, 1.21) if ticker == 'GBPEUR=X' else (100., 110.)
        if status == 'pending':
            return HistoryResult(source=source, fetched_at='2026-01-04')
        return HistoryResult(('2026-01-02','2026-01-03'), values, denomination, status,
                             '2026-01-04', 'Synthetic saved history' if status=='stale' else '',
                             source=source(ticker) if callable(source) else source)
    monkeypatch.setattr('portfolio_app.interface.views.history.market_history_ui.history_for',
                        lambda _: SimpleNamespace(get=get, pending=lambda *args: False))
    app=AppTest.from_string(f'''
from pathlib import Path
from dataclasses import replace
import streamlit as st
from portfolio_app.derivatives.derivative_market import make_contract
from portfolio_app.interface.views.derivatives.futures_chart_ui import render_futures_chart
st.session_state['reporting_currency']={currency!r}
st.session_state['position_edit_dialog']=True
contract=make_contract({product!r},'2027-03-19')
render_futures_chart(Path({str(tmp_path)!r}), [contract, replace(contract,expiry='2027-06-18')], key='chart_')
''').run()
    assert not app.exception
    return app,calls


def figure(app):
    return json.loads(app.get('plotly_chart')[0].proto.spec)


def test_index_keeps_points_and_return_convention_without_fx_conversion(tmp_path, monkeypatch):
    app,calls=start_chart(tmp_path,monkeypatch,product='FDAX',currency='USD')
    assert figure(app)['layout']['yaxis']['title']['text']=='Index points'
    assert {c[0] for c in calls}=={'^GDAXI'}
    assert not any(control.label=='History currency' for control in app.get('button_group'))
    assert any('Gross total return' in item.value for item in app.caption)
    assert not app.selectbox # Rolled expiries use the same reference.


def test_stale_chart_and_retry_are_visible(tmp_path, monkeypatch):
    app,calls=start_chart(tmp_path,monkeypatch,status='stale')
    assert len(app.get('plotly_chart'))==1
    assert any('Synthetic saved history' in item.value for item in app.warning)
    by_label(app.button,'Retry history').click().run()
    assert any(kwargs.get('refresh') for _,_,kwargs in calls)


def test_wrong_source_currency_is_not_silently_relabelled(tmp_path, monkeypatch):
    app,_=start_chart(tmp_path,monkeypatch,supplied_currency='USD')
    assert not app.get('plotly_chart')
    assert any('unexpected currency' in item.value for item in app.warning)


@pytest.mark.parametrize('product', ['FMWN', 'FDAX'])
@pytest.mark.parametrize('status', ['pending', 'wrong', 'stale', 'legacy'])
def test_reference_labels_use_only_displayed_evidence(tmp_path, monkeypatch, product, status):
    from portfolio_app.market.acquisition import Provenance
    from portfolio_app.market.contracts import Basis

    source = Provenance('alternate', 'Independent feed', Basis.CLOSE, '2026-01-03T18:00:00+00:00')
    app, _ = start_chart(tmp_path, monkeypatch, product=product,
                         supplied_currency='USD' if status == 'wrong' else 'EUR',
                         source=None if status == 'legacy' else source,
                         status='stale' if status == 'legacy' else status)
    help_text = ' '.join(item.proto.help for item in app.caption)
    assert 'Yahoo' not in help_text
    assert ('Independent feed' in help_text) == (status == 'stale')
    assert (source.retrieved in help_text) == (status == 'stale')
    if status in {'pending', 'wrong'}:
        assert not app.get('plotly_chart')
        assert not app.selectbox
        assert '2026-01-04' not in help_text
        assert all('USD' not in item.value for item in app.caption)
    elif product == 'FDAX':
        warning = ' '.join(item.value for item in app.warning)
        assert ('Independent feed' in warning) == (status == 'stale')
        assert 'index through' in warning and 'Yahoo' not in warning


def test_etf_conversion_details_list_both_sources_and_their_own_dates(tmp_path, monkeypatch):
    from portfolio_app.market.acquisition import Provenance
    from portfolio_app.market.contracts import Basis

    def evidence(symbol):
        if symbol == 'USDEUR=X':
            return Provenance('rate', 'FX feed', Basis.FX, '2026-01-03T22:00:00+00:00')
        return Provenance('proxy', 'Proxy feed', Basis.CLOSE, '2026-01-03T18:00:00+00:00')

    app, _ = start_chart(tmp_path, monkeypatch, product='FMWO', source=evidence)
    help_text = ' '.join(item.proto.help for item in app.caption)
    for symbol in ('USDEUR=X', 'IWDA.L'):
        assert evidence(symbol).origin in help_text
        assert evidence(symbol).retrieved in help_text
    assert 'USD/EUR' in help_text


def test_unknown_contract_requires_explicit_reference_and_preserves_journal(tmp_path, monkeypatch):
    from portfolio_app.ledger.account_journal import load_journal
    from test_investment_dialog import start
    calls=[]
    monkeypatch.setattr('portfolio_app.interface.views.history.market_history_ui.history_for', lambda _: SimpleNamespace(
        get=lambda ticker,period,**kwargs: (calls.append(ticker) or HistoryResult(
            ('2026-01-02','2026-01-03'),(100.,101.),'EUR','fresh','2026-01-04')),
        pending=lambda *args:False))
    app,journal=start(tmp_path)
    assert not calls
    assert by_label(app.radio,'Chart reference').value == ''
    by_label(app.text_input, 'Search · Chart reference').set_value('EUNL').run()
    assert by_label(app.radio, 'Chart reference').value is None and not calls
    by_label(app.radio,'Chart reference').set_value('EUNL.DE').run()
    assert calls==['EUNL.DE']
    assert len(app.get('plotly_chart')) >= 1
    assert any('Unverified comparison' in caption.value for caption in app.caption)
    by_label(app.get('button_group'),'Futures position view').set_value('Settlements').run()
    by_label(app.get('button_group'),'Futures position view').set_value('Chart').run()
    assert by_label(app.radio,'Chart reference').value=='EUNL.DE'
    by_label(app.text_input, 'Search · Chart reference').set_value('').run()
    by_label(app.radio, 'Chart reference').set_value('').run()
    assert not app.get('plotly_chart')
    assert load_journal(tmp_path)[0]==journal
    assert not app.exception


def test_different_contract_markets_are_not_spliced(tmp_path, monkeypatch):
    monkeypatch.setattr('portfolio_app.interface.views.history.market_history_ui.history_for',lambda _:SimpleNamespace(
        get=lambda *a,**kw:HistoryResult(note='Synthetic unavailable history'),pending=lambda *a:False))
    app=AppTest.from_string(f'''
from pathlib import Path
from portfolio_app.derivatives.derivative_market import make_contract
from portfolio_app.interface.views.derivatives.futures_chart_ui import render_futures_chart
render_futures_chart(Path({str(tmp_path)!r}), [make_contract(code,'2027-03-19') for code in ['FDAX','FTUK']], key='mixed_')
''').run()
    assert not app.exception
    assert len(by_label(app.radio,'Contract market').options)==2
    assert not app.get('plotly_chart')
    assert any('unavailable' in item.value for item in app.warning)
    assert by_label(app.button,'Retry history')


def test_unmapped_index_futures_do_not_inherit_chart_proxies():
    from portfolio_app.derivatives.futures_chart_reference import PRODUCT_REFERENCES
    for code in CATALOG.keys() - PRODUCT_REFERENCES.keys():
        assert reference_for(make_contract(code, '2027-03-19')) is None


@pytest.mark.parametrize('product,currency,ticker', [
    ('FMWN', 'EUR', 'EUNL.DE'), ('FMWO', 'USD', 'IWDA.L'), ('FMWB', 'GBP', 'SWDA.L')])
def test_world_etf_is_the_only_price_chart(tmp_path, monkeypatch, product, currency, ticker):
    app, calls = start_chart(tmp_path, monkeypatch, product=product, currency=currency,
                             supplied_currency=currency, status='stale')
    assert {symbol for symbol, *_ in calls} == {ticker}
    assert not any(w.label == 'Chart series' for w in app.get('button_group'))
    assert any('ETF proxy' in item.value for item in app.caption)
    assert not app.exception
    assert calls[-1][:2] == (ticker, '1Y')
    assert any(ticker in item.value and currency in item.value for item in app.caption)
    from portfolio_app.interface.shared.money import currency_symbol
    assert figure(app)['layout']['yaxis']['tickprefix'] == currency_symbol(currency)
    by_label(app.get('button_group'), 'Period').set_value('6M').run()
    assert calls[-1][:2] == (ticker, '6M')
