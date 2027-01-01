"""Cold reads must verify the same listing terms as search, without another request."""
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from portfolio_app.market._yahoo_response import _check_listing
from portfolio_app.market.acquisition import Failure, Unavailable
from portfolio_app.market.contracts import Basis, DailyRequest
from portfolio_app.market.yahoo import YahooAdapter


QUOTE = dict(symbol='NVDA', exchange='NMS', quoteType='EQUITY', currency='USD',
             isin='US67066G1040', financialCurrency='GBP', trailingPE=42.)
CHART = dict(symbol='NVDA', exchangeName='NMS', instrumentType='EQUITY', currency='USD')


@pytest.mark.parametrize('bad', [
    dict(exchange='GER'), dict(quoteType='ETF'), dict(currency='GBP'), dict(isin='US0378331005'),
])
@pytest.mark.parametrize('method', ['details', 'fundamentals', 'expiries'])
def test_first_contradiction_cannot_seed_reusable_listing_fields(method, bad):
    first = dict(QUOTE, **bad)
    read = Mock(side_effect=[first, QUOTE])
    adapter = YahooAdapter(lambda _: SimpleNamespace(get_info=read, options=(), _underlying=first))
    with pytest.raises(Unavailable) as rejected:
        getattr(adapter, method)('nvda')
    assert rejected.value.reason == Failure.CONFLICT
    if method != 'expiries':
        assert adapter.details('NVDA').isin == QUOTE['isin']
        assert read.call_count == 2


@pytest.mark.parametrize('bad', [
    dict(exchangeName='GER'), dict(instrumentType='ETF'), dict(currency='GBP'), dict(isin='US0378331005'),
])
def test_first_chart_cannot_relabel_catalogue_listing(bad):
    obj = SimpleNamespace(history=lambda **_: pd.DataFrame({'Close': [20.]}),
                          history_metadata=dict(CHART, **bad))
    with pytest.raises(Unavailable) as rejected:
        YahooAdapter(lambda _: obj).daily(DailyRequest('NVDA', Basis.ACTIONS, period='max'))
    assert rejected.value.reason == Failure.CONFLICT


def test_preflight_and_nested_sources_are_checked_before_lossy_sdk_parsing():
    for key, row in [('chart', {'meta': dict(CHART, exchangeName='NYQ')}),
                     ('quoteSummary', {'quoteType': QUOTE, 'price': dict(isin='US0378331005')}),
                     ('optionChain', {'quote': dict(QUOTE, quoteType='ETF')})]:
        with pytest.raises(Unavailable) as rejected:
            _check_listing({key: {'result': [row]}}, 'NVDA', terms={})
        assert rejected.value.reason == Failure.CONFLICT


def test_optional_spot_conflict_preserves_supported_history():
    frame = pd.DataFrame({'Close': [20.]})
    info = dict(QUOTE, quoteType='ETF', regularMarketPrice=99., regularMarketTime=1000)
    obj = SimpleNamespace(history=lambda **_: frame, history_metadata=CHART, get_info=lambda: info)
    bars = YahooAdapter(lambda _: obj).daily(DailyRequest('NVDA', Basis.ACTIONS, period='max', include_session=True))
    assert bars.frame is frame and bars.price is None and bars.price_time is None


@pytest.mark.parametrize('symbol, fields', [
    ('EWG2.SG', dict(instrumentType='MUTUALFUND', exchangeName='STU', currency='EUR')),
    ('NVDA', dict(exchangeName='NGM', currency='USD')),
    ('NVDA', dict(currency='USD', financialCurrency='CAD', fundCurrency='EUR')),
    ('SYN', dict(exchangeName='GER', instrumentType='ETF', currency='GBp')),
])
def test_accept_known_codes_and_do_not_force_unsupplied_terms(symbol, fields):
    frame = pd.DataFrame({'Close': [20.]})
    obj = SimpleNamespace(history=lambda **_: frame, history_metadata=dict(symbol=symbol, **fields))
    bars = YahooAdapter(lambda _: obj).daily(DailyRequest(symbol, Basis.ACTIONS, period='max'))
    assert bars.frame is frame and bars.currency == fields['currency']
