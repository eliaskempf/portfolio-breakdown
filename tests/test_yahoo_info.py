"""Synthetic Yahoo listing and fundamentals reads. No SDK network transport."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.market import yahoo
from portfolio_app.market.acquisition import Failure, Unavailable, fresh_request, reject_response
from portfolio_app.market.contracts import Basis, DailyRequest, ListingDetails
from portfolio_app.market.service import Market
from portfolio_app.market.yahoo import YahooAdapter


def equity(symbol='SYN', **changes):
    return {'symbol': symbol, 'currency': 'USD', 'quoteType': 'EQUITY', 'trailingPE': 11., **changes}


def adapter(load):
    return YahooAdapter(lambda symbol: SimpleNamespace(get_info=lambda: load(symbol)))


@pytest.mark.parametrize('first', ['details', 'fundamentals'])
def test_one_info_fetch_per_listing_workspace_and_refresh_group(first):
    calls = []

    def load(symbol):
        calls.append(symbol)
        return equity(symbol, trailingPE=len(calls))

    market = Market(adapters={'yahoo': adapter(load)})
    getattr(market, first)('SYN')
    assert market.details('SYN') == ListingDetails('USD')
    assert market.fundamentals('SYN').metrics['trailing_pe'].value == 1
    with fresh_request():
        assert market.details('SYN') == ListingDetails('USD')
        with fresh_request():
            assert market.fundamentals('SYN').metrics['trailing_pe'].value == 2
    with fresh_request():
        assert market.fundamentals('SYN').metrics['trailing_pe'].value == 3
        market.details('SYN')
    other = Market(adapters={'yahoo': adapter(load)})
    assert other.fundamentals('SYN').metrics['trailing_pe'].value == 4
    assert market.fundamentals('OTHER').metrics['trailing_pe'].value == 5
    assert calls == ['SYN'] * 4 + ['OTHER']


def test_concurrent_reads_share_one_request_and_do_not_block_other_symbols():
    started, release = Event(), Event()
    calls = []

    def load(symbol):
        calls.append(symbol)
        if symbol == 'SYN':
            started.set()
            assert release.wait(5)
        return equity(symbol)

    reader = adapter(load)
    with ThreadPoolExecutor(max_workers=3) as pool:
        details = pool.submit(reader.details, 'SYN')
        assert started.wait(5)
        stats = pool.submit(reader.fundamentals, 'SYN')
        try:
            assert pool.submit(reader.details, 'OTHER').result(timeout=3).currency == 'USD'
        finally:
            release.set()
        assert details.result().currency == 'USD'
        assert stats.result().metrics['trailing_pe'].value == 11.
    assert calls == ['SYN', 'OTHER']


def test_metadata_cache_expires_and_evicts_least_recently_used_listing(monkeypatch):
    now, calls = [0.], []
    monkeypatch.setattr(yahoo, 'monotonic', lambda: now[0])
    monkeypatch.setattr(yahoo, '_INFO_LIMIT', 2)

    def load(symbol):
        calls.append(symbol)
        return equity(symbol)

    reader = adapter(load)
    for symbol in ('SYN', 'ALT', 'SYN', 'THIRD', 'SYN', 'ALT'):
        reader.details(symbol)
    assert calls == ['SYN', 'ALT', 'THIRD', 'ALT']
    now[0] += 60
    reader.fundamentals('ALT')
    assert calls[-2:] == ['ALT', 'ALT']


@pytest.mark.parametrize('bad', [
    {}, {'currency': 'EUR'}, equity('OTHER'), equity(symbol=None),
    equity(quoteType=None), equity(currency='Invalid'), equity(trailingPE=float('nan')),
    TimeoutError(), ['invalid'],
])
def test_missing_or_unproven_evidence_does_not_replace_a_fresh_lookup(bad):
    replies = iter((equity(currency='EUR'), bad, equity(trailingPE=22.)))

    def load(symbol):
        item = next(replies)
        if isinstance(item, Exception):
            raise item
        return item

    reader = adapter(load)
    assert reader.details('SYN').currency == 'EUR'
    with fresh_request():
        try:
            reader.details('SYN')
        except (Unavailable, TimeoutError):
            pass
    assert reader.fundamentals('SYN').metrics['trailing_pe'].value == 22.


def test_swallowed_throttle_never_publishes_partial_metadata():
    def load(symbol):
        try:
            reject_response(429)
        except Unavailable:
            return equity(symbol)

    reader = adapter(load)
    market = Market(adapters={'yahoo': reader})
    with pytest.raises(Unavailable) as error:
        market.details('SYN')
    assert error.value.reason == Failure.LIMITED and not reader._info_cache


def test_shared_fields_exclude_unrelated_payloads_and_invalid_metrics():
    raw = equity(currency='GBp', trailingPE=-2, forwardPE=True, trailingAnnualDividendYield=-1.,
                 priceToBook=float('inf'), marketCap=1000, regularMarketPrice=123., regularMarketTime=42,
                 isin='invalid', profile={'private': 'synthetic'}, cookie='synthetic')
    reader = adapter(lambda _: raw)
    assert reader.details('SYN') == ListingDetails('GBp')
    raw.clear()
    metrics = reader.fundamentals('SYN').metrics
    assert metrics['trailing_pe'].value == -2
    assert all(metrics[key].value is None for key in ('price_book', 'forward_pe', 'distribution_yield', 'market_cap'))
    assert reader._info_cache['SYN'][2] == {'quoteType': 'EQUITY', 'currency': 'GBp', 'trailingPE': -2.}
    metrics.clear()
    assert reader.fundamentals('SYN').metrics['trailing_pe'].value == -2


def test_fund_reporting_currency_and_separate_fund_ratios_survive_reuse():
    calls = []

    class Fund:
        def get_info(self):
            calls.append('info')
            return equity(quoteType='ETF', fundCurrency='EUR', totalAssets=300., annualReportExpenseRatio=.003)

        def get_funds_data(self):
            calls.append('ratios')
            return SimpleNamespace(fund_operations=pd.DataFrame(),
                                   equity_holdings=pd.DataFrame({'SYN': [12.]}, index=['Price/Earnings']))

    reader = YahooAdapter(lambda _: Fund())
    assert reader.details('SYN').currency == 'USD'
    assert calls == ['info']
    metrics = reader.fundamentals('SYN').metrics
    assert metrics['fund_assets'].unit == 'EUR' and metrics['fund_assets'].value == 300.
    assert metrics['fee'].value == .003 and metrics['fund_pe'].value == 12.
    assert calls == ['info', 'ratios']


def test_monitoring_price_and_timestamp_bypass_cached_accounting_fields():
    calls = []

    def load():
        calls.append('info')
        return equity(regularMarketPrice=100 + len(calls), regularMarketTime=1000 + len(calls))

    reader = YahooAdapter(lambda _: SimpleNamespace(get_info=load, history=lambda **_: pd.DataFrame(),
                                                   history_metadata={'symbol': 'SYN', 'currency': 'USD'}))
    request = DailyRequest('SYN', Basis.ACTIONS, period='max', include_session=True)
    reader.details('SYN')
    bars = reader.daily(request)
    assert (bars.price, bars.price_time) == (102, 1002)
    with fresh_request():
        reader.fundamentals('SYN')
        bars = reader.daily(request)
        assert (bars.price, bars.price_time) == (104, 1004)
    assert len(calls) == 4
