"""Feed invented Yahoo chart responses through the installed SDK, without a network."""
from types import SimpleNamespace

import pandas as pd
import pytest
import yfinance as yf
from yfinance.scrapers.history import PriceHistory

from portfolio_app.market.acquisition import Failure
from portfolio_app.market.contracts import Basis, DailyRequest
from portfolio_app.market.prices import ListingPrices, PriceService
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
            zone = self.history_metadata.get('exchangeTimezoneName', 'UTC')
            return PriceHistory(self._data, 'SYN', zone, session=object()).history(**kwargs)

    return Market(adapters={'yahoo': YahooAdapter(Ticker)})


@pytest.mark.parametrize('restart', [False, True])
@pytest.mark.parametrize('label,accepted', [('GBX', True), ('GBP', False)])
def test_pence_alias_has_the_same_result_warm_and_after_restart(chart, tmp_path, restart, label, accepted):
    now = pd.Timestamp('2026-09-08T18:00:00Z').to_pydatetime()
    chart['meta'].update(exchangeTimezoneName='Europe/London', currency='GBp', exchangeName='LSE')
    chart['timestamp'] = [int(pd.Timestamp(day + 'T08:00:00', tz='Europe/London').timestamp())
                          for day in ('2026-09-07', '2026-09-08')]
    chart['events'] = {}

    def service():
        market = reader(chart)
        market.gateway.now = lambda: now
        return PriceService(ListingPrices(market=market), tmp_path/'prices.json', now=lambda: now)

    prices = service()
    chart['indicators']['quote'][0]['close'] = [230., 240.]
    previous = prices.price('SYN')
    assert previous.quote.price == pytest.approx(2.40) and previous.quote.currency == 'GBP'
    now += pd.Timedelta(minutes=16)
    chart['meta']['currency'] = label
    chart['indicators']['quote'][0]['close'] = [230., 246.]
    current = (service() if restart else prices).price('SYN')
    if accepted:
        assert current.status == 'fresh'
        assert current.quote.price == pytest.approx(2.46) and current.quote.currency == 'GBP'
        assert current.quote.source.coverage.currency == label
    else:
        assert current.status == 'cached fallback' and current.quote == previous.quote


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


@pytest.mark.parametrize('column', ['Dividends', 'Stock Splits'])
def test_sdk_cannot_shift_an_action_across_missing_quote_days(chart, column):
    # The SDK normally assigns events inside a quote gap to the prior price.
    chart['events']['splits'] = {'s': dict(date=chart['timestamp'][1], numerator=2, denominator=1)}
    chart['timestamp'][1] = int(pd.Timestamp('2025-01-06', tz='UTC').timestamp())
    def action(*fields):
        return DailyRequest('SYN', Basis.ACTIONS, '2025-01-02', '2025-01-07', required=fields)

    market = reader(chart)
    bars = market.daily(action())
    assert bars.frame.Close.tolist() == [100., 90.]
    assert not {'Dividends', 'Stock Splits'} & set(bars.frame)
    result = market.daily_result(action(column))
    assert result.value is None and result.failures[-1].reason == Failure.CONFLICT
    assert market.daily(DailyRequest('SYN', Basis.CLOSE, '2025-01-02', '2025-01-07')).frame.Close.tolist() == [100., 90.]


def test_two_split_rows_for_one_ex_date_cannot_be_multiplied(chart):
    chart['events']['splits'] = {key: dict(date=chart['timestamp'][1], numerator=2, denominator=1)
                                 for key in ('one', 'two')}
    market = reader(chart)
    assert 'Stock Splits' not in market.daily(request(Basis.ACTIONS, 'Dividends')).frame
    assert market.daily_result(request(Basis.ACTIONS, 'Stock Splits')).failures[-1].reason == Failure.CONFLICT


def test_same_day_distributions_survive_and_exchange_calendar_date_wins(chart):
    # January 2 UTC is already the January 3 session in Tokyo.
    chart['meta']['exchangeTimezoneName'] = 'Asia/Tokyo'
    stamp = int(pd.Timestamp('2025-01-02T23:10:00Z').timestamp())
    chart['events']['dividends']['b'] = dict(date=stamp, amount=2.5, currency='USD')
    chart['events']['splits'] = {'s': dict(date=stamp, numerator=3, denominator=2)}
    bars = reader(chart).daily(request(Basis.ACTIONS, 'Dividends', 'Stock Splits'))
    assert bars.frame.Dividends.tolist() == [0., 12.5]
    assert bars.frame['Stock Splits'].tolist() == [0., 1.5]


def test_lost_event_inside_requested_window_is_incomplete_but_exclusive_end_is_respected(chart):
    chart['events']['dividends']['a']['date'] = int(pd.Timestamp('2025-01-01T10:00:00Z').timestamp())
    query = DailyRequest('SYN', Basis.DIVIDENDS, '2025-01-01', '2025-01-04')
    assert reader(chart).daily_result(query).failures[-1].reason == Failure.INCOMPLETE
    chart['events']['dividends']['a']['date'] = int(pd.Timestamp('2025-01-04T10:00:00Z').timestamp())
    assert reader(chart).daily(request(Basis.DIVIDENDS)).frame.Dividends.tolist() == [0., 0.]


def test_duplicate_distribution_without_distinguishing_evidence_is_ambiguous(chart):
    chart['events']['dividends']['b'] = chart['events']['dividends']['a'].copy()
    assert reader(chart).daily_result(request(Basis.DIVIDENDS)).failures[-1].reason == Failure.CONFLICT


def test_declared_split_ratio_must_agree_with_the_numeric_fields(chart):
    event = dict(date=chart['timestamp'][1], numerator=2, denominator=1, splitRatio='1:2')
    chart['events']['splits'] = {'s': event}
    assert reader(chart).daily_result(request(Basis.ACTIONS, 'Stock Splits')).failures[-1].reason == Failure.CONFLICT
    event['splitRatio'] = '2:1'
    assert reader(chart).daily(request(Basis.ACTIONS, 'Stock Splits')).frame['Stock Splits'].tolist() == [0., 2.]
