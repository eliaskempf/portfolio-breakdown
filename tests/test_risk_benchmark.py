"""Synthetic benchmark selection, retirement and FX coverage."""
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.analytics.analytics_service import load_risk
from portfolio_app.analytics.risk import DEFAULT_BENCHMARK
from portfolio_app.analytics.risk_data import AdjustedHistory, RiskHistoryService
from portfolio_app.market.history import HistoryService
from portfolio_app.monitoring.monitoring import SeriesSpec
from portfolio_app.monitoring.monitoring_market import MonitoringMarket


def test_retired_references_skip_all_caches_and_network(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail('A retired index must not be fetched or retrieved from cache.')
    provider = SimpleNamespace(history=unexpected, fetch=unexpected)
    ticker = 'MSCI:892400:NETR:EUR'
    chart = HistoryService(provider,tmp_path/'history')
    monkeypatch.setattr(chart,'_read_history',unexpected)
    assert 'retired' in chart.get(ticker,refresh=True).note
    monitoring = MonitoringMarket(tmp_path,provider=provider)
    monkeypatch.setattr(monitoring.cache,'get',unexpected)
    assert 'retired' in monitoring.get(SeriesSpec(ticker),refresh=True).note
    service = RiskHistoryService(provider,tmp_path/'risk')
    monkeypatch.setattr(service.cache,'get',unexpected)
    assert 'retired' in service.in_currency(ticker,'EUR',3,refresh=True).note


def test_default_etf_uses_historical_currency_conversion():
    assert DEFAULT_BENCHMARK == 'IUSQ.DE'
    dates = pd.date_range('2026-01-05',periods=2)
    calls = []
    def fetch(ticker,years):
        calls.append(ticker)
        prices = {'IUSQ.DE':[50.,60.], 'USDEUR=X':[.8,.75]}[ticker]
        return AdjustedHistory(pd.Series(prices,index=dates),'EUR')
    result = RiskHistoryService(SimpleNamespace(fetch=fetch)).in_currency(DEFAULT_BENCHMARK,'USD')
    assert result.prices.tolist() == [62.5,80.]
    assert calls == ['IUSQ.DE','USDEUR=X']


@pytest.mark.parametrize('ticker',['IUSQ.DE','SYNTH-CUSTOM'])
def test_unavailable_benchmark_keeps_the_selected_symbol(tmp_path,ticker):
    held = pd.DataFrame(dict(id=['a'], name=['Invented equity'], ticker=['SYNTH-A'], shares=[1.],
        instrument_type=['equity'], current_value_reporting=[100.], quote_currency=['EUR']))
    calls = []
    def fail(symbol, years):
        calls.append(symbol)
        raise ConnectionError('Synthetic outage')
    service = RiskHistoryService(SimpleNamespace(fetch=fail))
    risk, sources = load_risk(held,tmp_path,False,ticker,3,service=service)
    assert risk.status == 'unavailable'
    assert sources.attrs['benchmark_symbol'] == ticker
    assert set(calls) == {ticker, 'SYNTH-A'}
