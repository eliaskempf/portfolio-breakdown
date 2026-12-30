"""Feed invented Yahoo chart responses through the installed SDK, without a network."""
from types import SimpleNamespace

import pandas as pd
import pytest
import yfinance as yf
from yfinance.scrapers.history import PriceHistory

from portfolio_app.market.acquisition import Failure
from portfolio_app.market.contracts import Basis, DailyRequest
from portfolio_app.market.service import Market
from portfolio_app.market.yahoo import YahooAdapter


@pytest.fixture(autouse=True)
def surface_sdk_errors(monkeypatch):
    monkeypatch.setitem(yf.config.debug.data, 'hide_exceptions', False)


@pytest.fixture
def chart():
    times = [int(pd.Timestamp(d, tz='UTC').timestamp()) for d in ('2025-01-02', '2025-01-03')]
    quotes = {field: [100., 90.] for field in ('open', 'low', 'high', 'close')}
    return {
        'meta': dict(symbol='SYN', currency='USD', exchangeTimezoneName='UTC',
                     instrumentType='EQUITY', validRanges=['5d']),
        'timestamp': times,
        'indicators': {'quote': [dict(volume=[5, 6], **quotes)], 'adjclose': [{'adjclose': [90., 90.]}]},
        'events': {'dividends': {'a': dict(amount=10., date=times[1], currency='USD')}},
    }


def reader(chart):
    def reply(**kwargs):
        return SimpleNamespace(text='{}', json=lambda: {'chart': {'result': [chart], 'error': None}})

    class Ticker:
        def __init__(self, symbol):
            self._data = SimpleNamespace(cache_get=reply, get=reply)
            self.history_metadata = chart['meta']

        def history(self, **kwargs):
            return PriceHistory(self._data, 'SYN', 'UTC', session=object()).history(**kwargs)

    return Market(adapters={'yahoo': YahooAdapter(Ticker)})


def request(basis, *required):
    return DailyRequest('SYN', basis, '2025-01-02', '2025-01-04', required=required)


def test_same_price_and_total_return_columns_are_valid_when_both_received(chart):
    market = reader(chart)
    assert market.daily(request(Basis.ADJUSTED)).frame.Close.tolist() == [90., 90.]
    assert market.daily(request(Basis.CLOSE)).frame.Close.tolist() == [100., 90.]
    chart['indicators']['adjclose'][0]['adjclose'] = [100., 90.]
    assert reader(chart).daily(request(Basis.ADJUSTED)).frame.Close.tolist() == [100., 90.]


def test_missing_adjustment_cannot_be_filled_from_close_or_a_cached_projection(chart):
    del chart['indicators']['adjclose']
    market = reader(chart)
    bars = market.daily(request(Basis.ACTIONS, 'Stock Splits'))
    assert bars.frame.Close.tolist() == [100., 90.]
    assert 'Adj Close' not in bars.frame
    for query in (request(Basis.ADJUSTED), request(Basis.ACTIONS, 'Adj Close')):
        result = market.daily_result(query)
        assert not result.value and result.failures[-1].reason == Failure.INCOMPLETE


@pytest.mark.parametrize('currency, payout, amount, reason', [
    ('USD', 'EUR', 10., Failure.CONFLICT), ('GBp', 'GBP', 10., Failure.CONFLICT),
    ('USD', 'USD', None, Failure.INVALID), ('USD', 'USD', True, Failure.INVALID),
    ('USD', 'USD', '10', Failure.INVALID),
])
def test_bad_dividend_must_not_be_reused_in_tax_or_option_inputs(chart, currency, payout, amount, reason):
    chart['meta']['currency'] = currency
    chart['events']['dividends']['a'].update(currency=payout, amount=amount)
    market = reader(chart)
    bars = market.daily(request(Basis.ACTIONS, 'Stock Splits'))
    assert 'Dividends' not in bars.frame
    for query in (request(Basis.DIVIDENDS), request(Basis.ACTIONS, 'Dividends', 'Stock Splits')):
        result = market.daily_result(query)
        assert result.value is None and result.failures[-1].reason == reason
    assert market.daily(request(Basis.CLOSE)).frame.Close.tolist() == [100., 90.]


@pytest.mark.parametrize('payout', ['GBX', 'GBp', '', None])
def test_compatible_quote_units_and_legacy_implicit_dividends(chart, payout):
    chart['meta']['currency'] = 'GBp'
    chart['events']['dividends']['a']['currency'] = payout
    bars = reader(chart).daily(request(Basis.DIVIDENDS))
    assert bars.frame.Dividends.tolist() == [0., 10.]


@pytest.mark.parametrize('bad', [True, '100', float('inf'), -1])
def test_raw_quote_may_not_be_coerced_to_a_valid_price(chart, bad):
    chart['indicators']['quote'][0]['close'][0] = bad
    result = reader(chart).daily_result(request(Basis.CLOSE))
    assert result.value is None and result.failures[-1].reason == Failure.INVALID


def test_duplicate_time_cannot_be_silently_removed(chart):
    chart['timestamp'][1] = chart['timestamp'][0]
    result = reader(chart).daily_result(request(Basis.CLOSE))
    assert result.value is None and result.failures[-1].reason == Failure.CONFLICT


def test_boolean_split_ratio_is_not_a_corporate_action(chart):
    chart['events']['splits'] = {'s': dict(date=chart['timestamp'][1], numerator=True, denominator=2)}
    result = reader(chart).daily_result(request(Basis.ACTIONS, 'Stock Splits'))
    assert result.value is None and result.failures[-1].reason == Failure.INVALID


def test_price_series_must_identify_its_listing(chart):
    del chart['meta']['symbol']
    result = reader(chart).daily_result(request(Basis.CLOSE))
    assert result.value is None and result.failures[-1].reason == Failure.INCOMPLETE
