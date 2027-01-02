"""Synthetic FX conversions, historical cache records and account evidence."""
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.market.acquisition import Provenance
from portfolio_app.market.contracts import Basis, DailyBars
from portfolio_app.market.fx import HistoricalFX, PurchaseRates, current_rate, rate_with_sources
from portfolio_app.market.prices import PriceResult, PriceService, Quote, QuoteSnapshot
from portfolio_app.monitoring.monitoring_service import MonitoringService
from portfolio_app.monitoring.monitoring_store import load_monitoring, save_rule
from portfolio_app.performance.cost_basis import component, estimate_missing, freeze_historical
from portfolio_app.portfolio.portfolio_settings import save_settings
from test_monitoring import NOW
from test_monitoring_service import account_workspace


USD = Provenance('first', 'Invented bank', Basis.FX, '2026-10-12T13:59:00+02:00')
GBP = Provenance('second', 'Synthetic rates', Basis.FX, NOW.isoformat())
LABEL = 'USD/EUR (first · Invented bank) ÷ GBP/EUR (second · Synthetic rates)'
DAY = '2026-09-04'


def test_ordered_fx_legs_preserve_precision_time_and_snapshot():
    calls = []
    older = NOW - timedelta(hours=2)
    quotes = {'USD': Quote(.826819481, 'EUR', NOW, USD), 'GBP': Quote(1.2334545, 'EUR', older, GBP)}

    def fetch(currency):
        calls.append(currency)
        return quotes[currency]

    prices = QuoteSnapshot(PriceService(SimpleNamespace(fx=fetch), now=lambda: NOW))
    result, legs = rate_with_sources(prices, 'USD', 'GBP', refresh=True)
    assert result.quote.price == .826819481 / 1.2334545
    assert result.quote.observed_at == older
    assert result.quote.source.provider == 'calculated'
    assert result.quote.source.origin == LABEL
    assert result.quote.source.retrieved == GBP.retrieved
    assert [leg['pair'] for leg in legs] == ['USD/EUR', 'GBP/EUR']
    reverse = current_rate(prices, 'GBP', 'USD', refresh=True)
    assert reverse.quote.source.origin == ' ÷ '.join(reversed(LABEL.split(' ÷ ')))
    assert current_rate(prices, 'USD', 'EUR', refresh=True).quote.source == USD
    inverse = current_rate(prices, 'EUR', 'GBP', refresh=True)
    assert inverse.quote.source.origin == 'EUR/EUR (local · Same currency) ÷ GBP/EUR (second · Synthetic rates)'
    identity = current_rate(prices, 'GBP', 'GBP', refresh=True)
    assert identity.status == 'identity' and identity.quote.source.provider == 'local'
    assert calls == ['USD', 'GBP']


def test_partial_or_absent_fx_evidence_keeps_stale_and_unknown():
    entries = {'USD': PriceResult(Quote(.9, 'EUR', NOW), 'cached fallback', 'offline'),
               'GBP': PriceResult(Quote(1.2, 'EUR', NOW, GBP), 'fresh')}
    prices = SimpleNamespace(fx=lambda currency, **kwargs: entries[currency])
    result, legs = rate_with_sources(prices, 'USD', 'GBP')
    assert result.status == 'stale' and result.error == 'offline'
    assert legs[0] == {'pair': 'USD/EUR'}
    assert result.quote.source.origin == 'USD/EUR (source not recorded) ÷ GBP/EUR (second · Synthetic rates)'
    entries['GBP'] = PriceResult(Quote(1.2, 'EUR', NOW), 'cached')
    assert current_rate(prices, 'USD', 'GBP').quote.source is None


def test_source_description_pairs_each_input_once_with_its_own_receipt():
    from portfolio_app.interface.shared.quote_sources import describe_source

    entries = {'USD': PriceResult(Quote(.9, 'EUR', NOW, USD), 'fresh'),
               'GBP': PriceResult(Quote(1.2, 'EUR', NOW, GBP), 'stale'),
               'EUR': PriceResult(Quote(1., 'EUR', NOW), 'identity')}
    prices = SimpleNamespace(now=lambda: NOW, fx=lambda currency, **kwargs: entries[currency])
    direct = current_rate(prices, 'USD', 'GBP')
    detail = describe_source(direct.quote.source, display=False, status=direct.status)
    assert detail == (f'USD/EUR (first · Invented bank) · Retrieved {USD.retrieved} ÷ '
                      f'GBP/EUR (second · Synthetic rates) · Retrieved {GBP.retrieved} · Stale observation')
    assert direct.quote.source.origin == LABEL
    inverse = current_rate(prices, 'EUR', 'GBP')
    assert describe_source(inverse.quote.source, display=False, status=inverse.status) == (
        f'1 ÷ GBP/EUR (second · Synthetic rates) · Retrieved {GBP.retrieved} · Stale observation')


def test_current_estimate_preserves_explicit_approval_and_ordered_sources():
    quotes = {'USD': Quote(.8, 'EUR', NOW, USD), 'GBP': Quote(1.25, 'EUR', NOW, GBP)}
    prices = PriceService(SimpleNamespace(fx=quotes.__getitem__), now=lambda: NOW)
    original = [component(1, 100, 'USD')]
    record = estimate_missing(original, 'GBP', prices)[0]['conversions']['GBP']
    assert record['source'] == LABEL and record['method'] == 'estimate'
    assert float(record['amount']) == 64
    assert original[0]['conversions'] == {}


def test_purchase_fx_cache_and_frozen_cost_use_original_sources(tmp_path):
    calls = []

    def daily(request):
        currency = request.instrument.base
        calls.append(currency)
        frame = pd.DataFrame({'Close': [.82, .9] if currency == 'USD' else [1.12, None]},
                             index=pd.to_datetime(['2026-09-03', DAY]))
        return DailyBars(frame, 'EUR', source=USD if currency == 'USD' else GBP)

    provider = PurchaseRates(SimpleNamespace(daily=daily))
    result = HistoricalFX(provider, tmp_path).get('USD', 'GBP', DAY)
    assert result.rate == .82 / 1.12 and result.observed_on == '2026-09-03'
    assert result.source == LABEL
    history = HistoricalFX(provider, tmp_path)
    assert history.cached('USD', 'GBP', DAY) == (result, False)
    assert history.get('USD', 'GBP', DAY) == result
    parts = freeze_historical([component(1, 100, 'USD', DAY)], 'GBP', history)
    assert parts[0]['conversions']['GBP']['source'] == LABEL
    assert calls == ['USD', 'GBP']

    def offline(request):
        raise ValueError('Synthetic outage')

    provider.market.daily = offline
    stale = history.get('USD', 'GBP', DAY, refresh=True)
    assert stale.rate == result.rate and stale.source == LABEL and stale.note


def test_legacy_purchase_fx_cache_never_infers_a_provider(tmp_path):
    history = HistoricalFX(SimpleNamespace(), tmp_path)
    history.cache.get(f'purchase-fx-v1:USD:EUR:{DAY}', lambda: dict(rate=.9, observed_on=DAY))
    restarted = HistoricalFX(SimpleNamespace(), tmp_path)
    cached, due = restarted.cached('USD', 'EUR', DAY)
    assert not due and cached.rate == .9 and 'source not recorded' in cached.source
    assert restarted.get('USD', 'EUR', DAY) == cached


def test_account_evidence_includes_manual_backing_fx_on_refresh_and_cache_hits(tmp_path, monkeypatch):
    rule = account_workspace(tmp_path)
    save_rule(tmp_path, replace(rule, id='second'))
    path = tmp_path / 'holdings.csv'
    path.write_text(path.read_text().replace('100,EUR,2026-10-12', '100,USD,2026-10-12'))
    save_settings(tmp_path, 'GBP', None)
    calls = []

    def daily(request):
        currency = request.instrument.base
        calls.append(currency)
        frame = pd.DataFrame({'Close': [{'USD': .8, 'GBP': 1.2}[currency]]}, index=[NOW])
        return DailyBars(frame, 'EUR', source=USD if currency == 'USD' else GBP)

    monkeypatch.setattr('portfolio_app.market.service.market_for', lambda directory: SimpleNamespace(daily=daily))
    for refresh in (True, False):
        MonitoringService(tmp_path, now=lambda: NOW).evaluate(refresh=refresh)
        document, _ = load_monitoring(tmp_path)
        for key in (rule.id, 'second'):
            latest = document['states'][key]['latest']
            assert latest['quality'] == 'valid' and latest['value'] == pytest.approx(75)
            pound = dict(pair='GBP/EUR', provider='second', origin='Synthetic rates')
            assert latest['inputs']['fx_sources'] == {
                'USD/GBP': [dict(pair='USD/EUR', provider='first', origin='Invented bank'), pound],
                'EUR/GBP': [dict(pair='EUR/EUR', provider='local', origin='Same currency'), pound],
                'GBP/GBP': [dict(pair='GBP/GBP', provider='local', origin='Same currency')],
            }
        assert sorted(calls) == ['GBP', 'USD']
        assert len(document['events']) == 2


def test_physical_backing_never_sends_internal_spot_key_to_listing_service(tmp_path, monkeypatch):
    rule = account_workspace(tmp_path, manual=False)
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,ticker,shares,instrument_type,position_key,quantity_unit,price_source\n'
                    'synthetic,Invented metal,,2,physical,security,troy oz,gold_spot\n')
    source = Provenance('spot', 'Synthetic metal', 'USD per troy ounce', NOW.isoformat())
    calls = []

    def spot(symbol):
        calls.append(symbol)
        return Quote(1000, 'USD', NOW, source)

    monkeypatch.setattr('portfolio_app.market.metal_prices.fetch_spot_quote', spot)
    monkeypatch.setattr('portfolio_app.market.prices.ListingPrices.fx',
                        lambda self, currency: Quote(.8, 'EUR', NOW, USD))
    service = MonitoringService(tmp_path, now=lambda: NOW)
    service.market.get = lambda *a, **k: pytest.fail('A metal is not an exchange ticker')
    for refresh in (True, False):
        service.evaluate(refresh=refresh)
        latest = load_monitoring(tmp_path)[0]['states'][rule.id]['latest']
        assert latest['quality'] == 'valid' and latest['value'] == pytest.approx(37.5)
        assert latest['inputs']['price_sources']['security']['origin'] == 'Synthetic metal'
    assert calls == ['XAU']


def test_valuation_retains_price_and_ordered_fx_without_exposing_other_rows(tmp_path):
    import json
    from pickle import dumps, loads
    from portfolio_app.portfolio.valuation import value_holdings, valuation_sources

    source = Provenance('alternate', 'Synthetic exchange', Basis.CLOSE, NOW.isoformat())
    holdings = pd.DataFrame([dict(position_id='first', shares=1., ticker='SYN'),
                             dict(position_id='second', shares=1., ticker='SYN', manual_price='10',
                                  manual_price_date=DAY, manual_price_currency='USD'),
                             dict(position_id='absent', shares=0., ticker='SYN')])
    calls = []

    def price(ticker):
        calls.append(ticker)
        return Quote(100., 'USD', NOW, source)

    def fx(unit):
        calls.append(unit)
        return Quote(1., 'EUR', NOW, USD if unit == 'USD' else GBP)

    path = tmp_path / 'prices.json'
    valued = value_holdings(holdings, PriceService(SimpleNamespace(price=price, fx=fx), path, now=lambda: NOW),
                            reporting_currency='GBP')
    assert calls == ['SYN', 'USD', 'GBP']
    for frame in (valued, valued.copy(), loads(dumps(valued)), valued.iloc[0]):
        first = valuation_sources(frame, 'first')
        assert first.price == source and first.fx.origin == LABEL
        assert valuation_sources(frame, 'second').price is None
        assert valuation_sources(frame, 'second').fx.origin == LABEL
        assert valuation_sources(frame, 'absent').price is None
        assert 'Synthetic exchange' not in json.dumps(frame.attrs)
        assert 'Synthetic rates' not in json.dumps(frame.attrs)
    assert 'Synthetic exchange' not in valued.to_csv()
    updated = value_holdings(valued, PriceService(SimpleNamespace(), now=lambda: NOW))
    assert valuation_sources(updated, 'first').price is None


def test_position_details_expose_provenance_without_another_request(tmp_path):
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_string("""
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import pandas as pd
import streamlit as st
from portfolio_app.interface.views.positions.position_detail import _render_position_view
from portfolio_app.market.acquisition import Provenance, Failure
from portfolio_app.market.contracts import Basis
from portfolio_app.market.prices import PriceService, Quote
from portfolio_app.portfolio.portfolio import prepare_portfolio

now = datetime(2026, 9, 4, tzinfo=timezone.utc)
def price(symbol):
    st.session_state.requests.append(symbol)
    q = Provenance('alternate', 'Synthetic exchange', Basis.CLOSE, now.isoformat(), fallback=Failure.MISSING)
    return Quote(100., 'USD', now, q)
def fx(unit):
    st.session_state.requests.append(unit)
    return Quote(.80, 'EUR', now, Provenance('rates', 'Invented bank', Basis.FX, now.isoformat()))
service = PriceService(SimpleNamespace(price=price, fx=fx), now=lambda: now)
held = pd.DataFrame([dict(position_id='example', id='example', name='Example', shares=1., ticker='SYN',
                          acquisition_price=10., acquisition_currency='EUR', instrument_type='equity')])
valued = prepare_portfolio(held, service)
_render_position_view('Details', valued.iloc[0], Path(st.session_state.root), None,
                      False, demo=False, allocation=None, input_revisions=None, view_guard=None)
""", default_timeout=10)
    app.session_state.root = str(tmp_path)
    app.session_state.requests = []
    app.run()
    assert not app.exception
    values = app.dataframe[0].value.set_index('Position')['Details'].to_dict()
    assert 'Synthetic exchange' in values['Price source'] and 'Backup source' in values['Price source']
    assert 'Invented bank' in values['Exchange rate source']
    assert app.session_state.requests == ['SYN', 'USD']
