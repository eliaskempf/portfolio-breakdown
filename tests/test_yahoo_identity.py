"""Use the installed SDK parsers with synthetic, in-memory replies only."""
import os
from types import SimpleNamespace

import pandas as pd
import pytest
from yfinance import Ticker
from yfinance.data import YfData
from yfinance.scrapers.quote import Quote

from portfolio_app.market import yahoo
from portfolio_app.market.acquisition import Failure, Unavailable
from portfolio_app.market.contracts import Basis, DailyRequest
from portfolio_app.market.service import Market
from portfolio_app.market.yahoo import YahooAdapter


def replies():
    return {
        'quoteSummary': [{'quoteType': {'symbol': 'SYN', 'quoteType': 'EQUITY'},
                          'summaryDetail': {'trailingPE': 11}}],
        'quoteResponse': [{'symbol': 'syn', 'currency': 'USD', 'regularMarketPrice': 74,
                           'regularMarketTime': 1000}],
    }


def ticker(data):
    obj = Ticker.__new__(Ticker)
    obj.ticker, obj._expirations, obj._data = 'SYN', {}, data
    obj._quote = Quote(data, 'SYN')
    obj._quote._already_fetched_complementary = True
    return obj


@pytest.mark.parametrize('bad', [
    {'quoteSummary': [{'quoteType': {'symbol': 'OTHER', 'quoteType': 'EQUITY'}}]},
    {'quoteSummary': [{'symbol': 'OTHER', 'quoteType': {'symbol': 'SYN'}}]},
    {'quoteResponse': [{'symbol': 'OTHER', 'currency': 'EUR'}]},
    {'quoteResponse': [{'symbol': 'SYN'}, {'symbol': 'OTHER'}]},
    {'quoteResponse': [{'currency': 'EUR'}]},
])
def test_original_contributors_checked_before_sdk_rewrites_symbol(bad):
    responses, calls = replies() | bad, []

    def read(url, **kwargs):
        key = 'quoteSummary' if 'quoteSummary' in url else 'quoteResponse'
        calls.append(key)
        return {key: {'result': responses[key]}}

    reader = YahooAdapter(lambda _: ticker(SimpleNamespace(get_raw_json=read)))
    with pytest.raises(Unavailable) as rejected:
        reader.details('SYN')
    assert rejected.value.reason in {Failure.INCOMPLETE, Failure.IDENTITY}
    assert not reader._info_cache
    calls.clear()
    responses.update(replies())
    assert reader.fundamentals('SYN').metrics['trailing_pe'].value == 11
    assert reader.details('SYN').currency == 'USD'
    assert calls == ['quoteSummary', 'quoteResponse']


def test_ordinary_sdk_uses_listing_specific_guard_without_changing_shared_data(monkeypatch):
    shared = []

    def read(self, url, **kwargs):
        shared.append(self)
        key = 'quoteSummary' if 'quoteSummary' in url else 'quoteResponse'
        return {key: {'result': replies()[key]}}

    monkeypatch.setattr(yahoo, '_configured', os.getpid())
    monkeypatch.setattr(yahoo, '_session', None)
    monkeypatch.setattr(YfData, '_instances', {})
    monkeypatch.setattr(YfData, 'get_raw_json', read)
    monkeypatch.setattr(YfData, 'get', lambda *a, **k: pytest.fail('unexpected request'))
    monkeypatch.setattr(Quote, '_fetch_complementary', lambda self: None)
    reader = YahooAdapter()
    try:
        with pytest.raises(Unavailable) as rejected:
            reader.fundamentals('OTHER')
        assert rejected.value.reason == Failure.IDENTITY
        assert reader.details('SYN').currency == 'USD'
        assert len(set(shared)) == 1
    finally:
        if yahoo._session is not None:
            yahoo._session.close()


def test_real_sdk_crumb_throttle_reaches_every_capability_without_seeding_info(monkeypatch):
    from yfinance import _http

    calls = []

    def send(method, url, **kwargs):
        calls.append(url)
        return SimpleNamespace(status_code=429, headers={'Retry-After': '500'})

    session = _http.new_session()
    monkeypatch.setattr(session, 'request', send)
    monkeypatch.setattr(_http, 'new_session', lambda: session)
    monkeypatch.setattr(yahoo, '_configured', os.getpid())
    monkeypatch.setattr(yahoo, '_session', None)
    monkeypatch.setattr(YfData, '_instances', {})
    monkeypatch.setattr(YfData, '_get_cookie_basic', lambda *a, **k: True)
    reader = YahooAdapter()
    market = Market(adapters={'yahoo': reader})
    try:
        for load in (market.details, market.fundamentals):
            with pytest.raises(Unavailable) as rejected:
                load('SYN')
            assert rejected.value.reason == Failure.LIMITED
        assert calls == ['https://query1.finance.yahoo.com/v1/test/getcrumb']
        assert not reader._info_cache
    finally:
        session.close()


def test_optional_empty_summary_does_not_hide_an_identified_quote():
    def read(url, **kwargs):
        if 'quoteSummary' in url:
            return None
        return {'quoteResponse': {'result': replies()['quoteResponse']}}

    reader = YahooAdapter(lambda _: ticker(SimpleNamespace(get_raw_json=read)))
    assert reader.details('SYN').currency == 'USD'


@pytest.mark.parametrize('first, second', [
    ({'currency': 'EUR'}, {'currency': 'USD'}),
    ({'currency': 'GBp'}, {'currency': 'GBP'}),
    ({'currency': 'GBX'}, {'currency': 'GBP'}),
    ({'exchange': 'NYQ'}, {'exchange': 'NMS'}),
    ({'quoteType': 'ETF'}, {'quoteType': 'EQUITY'}),
    ({'isin': 'US67066G1040'}, {'isin': 'US0378331005'}),
])
def test_same_symbol_cannot_relabel_listing_terms_across_replies(first, second):
    def read(url, **kwargs):
        if 'quoteSummary' in url:
            row = {'quoteType': {'symbol': 'SYN', 'quoteType': 'EQUITY', **first},
                   'summaryDetail': {'marketCap': 22}}
            return {'quoteSummary': {'result': [row]}}
        return {'quoteResponse': {'result': [{'symbol': 'SYN', 'currency': 'USD', **second}]}}

    reader = YahooAdapter(lambda _: ticker(SimpleNamespace(get_raw_json=read)))
    with pytest.raises(Unavailable) as rejected:
        reader.fundamentals('SYN')
    assert rejected.value.reason == Failure.CONFLICT
    assert not reader._info_cache


def test_summary_detail_currency_must_match_quote_even_when_kind_is_absent():
    def read(url, **kwargs):
        if 'quoteSummary' in url:
            row = {'symbol': 'SYN', 'summaryDetail': {'currency': 'EUR', 'marketCap': 22}}
            return {'quoteSummary': {'result': [row]}}
        return {'quoteResponse': {'result': replies()['quoteResponse']}}

    reader = YahooAdapter(lambda _: ticker(SimpleNamespace(get_raw_json=read)))
    with pytest.raises(Unavailable) as rejected:
        reader.details('SYN')
    assert rejected.value.reason == Failure.CONFLICT


def test_equivalent_subunits_and_different_reporting_currencies_remain_valid():
    def read(url, **kwargs):
        if 'quoteSummary' in url:
            row = {
                'quoteType': {'symbol': 'SYN', 'exchange': 'LSE', 'quoteType': 'ETF'},
                'summaryDetail': {'currency': 'GBp', 'totalAssets': 99},
                'financialData': {'financialCurrency': 'EUR', 'fundCurrency': 'USD',
                                  'underlyingCurrency': 'JPY'},
            }
            return {'quoteSummary': {'result': [row]}}
        return {'quoteResponse': {'result': [{'symbol': 'SYN', 'currency': 'GBX', 'exchange': 'London'}]}}

    reader = YahooAdapter(lambda _: ticker(SimpleNamespace(get_raw_json=read)))
    assert reader.details('SYN').currency == 'GBX'
    assets = reader.fundamentals('SYN').metrics['fund_assets']
    assert (assets.value, assets.unit) == (99, 'USD')


def test_wrong_optional_spot_preserves_history():
    def read(url, **kwargs):
        if 'quoteSummary' in url:
            return {'quoteSummary': {'result': replies()['quoteSummary']}}
        return {'quoteResponse': {'result': [{**replies()['quoteResponse'][0], 'symbol': 'OTHER'}]}}

    obj = ticker(SimpleNamespace(get_raw_json=read))
    frame = pd.DataFrame({'Close': [20.]})
    obj.history = lambda **kwargs: frame
    obj.get_history_metadata = lambda: {'symbol': 'SYN', 'currency': 'USD'}
    bars = YahooAdapter(lambda _: obj).daily(DailyRequest('SYN', Basis.ACTIONS, period='max', include_session=True))
    assert bars.frame is frame and bars.price is None and bars.price_time is None


@pytest.mark.parametrize('reuse', [False, True])
@pytest.mark.parametrize('changes', [{'symbol': 'OTHER'}, {'currency': 'EUR'}, {}])
def test_fund_data_checks_the_fund_and_ignores_holdings_symbols(changes, reuse):
    def read(url, params):
        if 'topHoldings' in params.get('modules', ''):
            row = {
                'quoteType': {'symbol': 'SYN', 'quoteType': 'ETF', **changes},
                'summaryProfile': {}, 'fundProfile': {},
                'topHoldings': {'holdings': [{'symbol': 'HOLDING', 'holdingName': 'One', 'holdingPercent': 1.}],
                                'equityHoldings': {'priceToEarnings': 22}},
            }
            return {'quoteSummary': {'result': [row]}}
        if 'quoteSummary' in url:
            return {'quoteSummary': {'result': [{'quoteType': {'symbol': 'SYN', 'quoteType': 'ETF'}}]}}
        return {'quoteResponse': {'result': replies()['quoteResponse']}}

    def factory(_):
        obj = ticker(SimpleNamespace(get_raw_json=read))
        obj._funds_data = None
        return obj

    reader = YahooAdapter(factory)
    if reuse:
        assert reader.details('SYN').currency == 'USD'
    result = reader.fundamentals('SYN')
    assert result.metrics['fund_pe'].value == (None if changes else 22)
    assert bool(result.note) == bool(changes)


def test_wrong_timezone_preflight_rejected_before_it_can_be_saved(monkeypatch):
    import yfinance as yf

    monkeypatch.setitem(yf.config.debug.data, 'hide_exceptions', False)
    meta = {'symbol': 'OTHER', 'exchangeTimezoneName': 'UTC'}
    response = SimpleNamespace(json=lambda: {'chart': {'result': [{'meta': meta}]}})
    reader = YahooAdapter(lambda _: ticker(SimpleNamespace(cache_get=lambda **_: response)))
    with pytest.raises(Unavailable) as rejected:
        reader._ticker('SYN')._fetch_ticker_tz(timeout=10)
    assert rejected.value.reason == Failure.IDENTITY


@pytest.mark.parametrize('bad', [{'underlyingSymbol': 'OTHER'}, {'quote': {'symbol': 'OTHER'}}])
def test_wrong_expiry_discovery_cannot_be_hidden_by_later_chain(bad):
    epoch = int(pd.Timestamp('2027-01-15', tz='UTC').timestamp())
    calls = []

    def get(url):
        calls.append(url)
        row = dict(underlyingSymbol='SYN', expirationDates=[epoch], quote={'symbol': 'SYN'})
        if '?date=' not in url:
            row.update(bad)
        return SimpleNamespace(json=lambda: {'optionChain': {'result': [row]}})

    reader = YahooAdapter(lambda _: ticker(SimpleNamespace(get=get)))
    with pytest.raises(Unavailable) as rejected:
        reader.chain('SYN', '2027-01-15')
    assert rejected.value.reason == Failure.IDENTITY
    assert not reader._option_roots and len(calls) == 1


@pytest.mark.parametrize('bad', ['underlying', 'chain', 'calls', 'puts', None])
def test_dated_chain_must_match_root_and_requested_expiry(bad):
    epoch = int(pd.Timestamp('2027-01-15', tz='UTC').timestamp())

    def get(url):
        row = dict(underlyingSymbol='SYN', expirationDates=[epoch])
        if '?date=' in url:
            if bad == 'underlying':
                row['underlyingSymbol'] = 'OTHER'
            chain = {'expirationDate': epoch + (bad == 'chain')}
            for right in ('calls', 'puts'):
                chain[right] = [{'expiration': epoch + (bad == right), 'lastTradeDate': epoch - 1}]
            row['options'] = [chain]
        return SimpleNamespace(json=lambda: {'optionChain': {'result': [row]}})

    reader = YahooAdapter(lambda _: ticker(SimpleNamespace(get=get)))
    assert reader.expiries('SYN') == ('2027-01-15',)
    if bad:
        with pytest.raises(Unavailable) as rejected:
            reader.chain('SYN', '2027-01-15')
        assert rejected.value.reason == (Failure.IDENTITY if bad == 'underlying' else Failure.CONFLICT)
        assert not reader._option_roots
    else:
        assert reader.chain('SYN', '2027-01-15').expiry == '2027-01-15'


@pytest.mark.parametrize('difference', [
    {'quoteType': 'ETF'}, {'currency': 'EUR'}, {'currency': 'GBP'},
    {'isin': 'DE000ENER6Y0'}, {'exchange': 'XXX'},
])
@pytest.mark.parametrize('reverse', [False, True])
def test_conflicting_search_identities_do_not_depend_on_response_order(difference, reverse):
    row = dict(symbol='SYN', quoteType='EQUITY', currency='GBp', isin='US67066G1040', exchange='LSE')
    other = dict(row, **difference)
    items = [row, {'symbol': 'SYN', 'quoteType': 'EQUITY'}, other, row]
    if reverse:
        items.reverse()
    with pytest.raises(Unavailable) as rejected:
        yahoo.normalize_results(items)
    assert rejected.value.reason == Failure.CONFLICT
    assert [r.ticker for r in yahoo.normalize_results([*items, dict(row, symbol='ALT')])] == ['ALT']


def test_deduplicate_equivalent_units_but_omit_conflicting_live_catalogue_evidence():
    from portfolio_app.market.instruments import catalog_search

    rows = [dict(symbol='SYN', quoteType='EQUITY', currency=unit) for unit in ('GBp', 'GBX')]
    rows += [dict(symbol='EXS1.DE', quoteType='ETF', currency=unit) for unit in ('USD', 'EUR')]
    assert [(i.ticker, i.currency) for i in yahoo.normalize_results(rows)] == [('SYN', 'GBp')]
    assert catalog_search('EXS1.DE')[0].currency == 'EUR'


@pytest.mark.parametrize('bad', [
    dict(isin='US0378331005'), dict(currency='EUR'), dict(exchange='GER'), dict(quoteType='ETF'),
])
@pytest.mark.parametrize('duplicate', [False, True])
def test_catalogue_cannot_make_a_contradictory_live_identity_verified(bad, duplicate):
    correct = dict(symbol='NVDA', quoteType='EQUITY', exchange='NMS', isin='US67066G1040', currency='USD')
    conflict = dict(correct, **bad)
    quotes = [correct, conflict, correct] if duplicate else [conflict]
    with pytest.raises(Unavailable) as rejected:
        yahoo.normalize_results(quotes)
    assert rejected.value.reason == Failure.CONFLICT
    assert yahoo.normalize_results([correct])[0].isin == correct['isin']


def test_a_catalogued_pound_listing_does_not_authorize_a_pence_quote():
    with pytest.raises(Unavailable) as rejected:
        yahoo.normalize_results([dict(symbol='SMGB.L', quoteType='ETF', currency='GBp')])
    assert rejected.value.reason == Failure.CONFLICT


def test_contribution_analysis_cannot_confirm_a_known_symbol_from_contradictory_evidence(tmp_path, monkeypatch):
    from portfolio_app.exposure.contribution_market import ContributionMarket
    from portfolio_app.market.instruments import InstrumentSearch

    rows = [dict(symbol='NVDA', quoteType='EQUITY', currency='USD', isin='US0378331005')]
    monkeypatch.setattr('yfinance.Search', lambda *a, **k: SimpleNamespace(quotes=rows))
    reader = ContributionMarket(tmp_path, 'EUR')
    with pytest.raises(Unavailable) as rejected:
        reader._listing('US67066G1040')
    assert rejected.value.reason == Failure.CONFLICT
    search = InstrumentSearch(tmp_path, market=reader.market)
    assert search.search('NVDA') == []
    assert 'conflict' in search.last_error


def test_option_discovery_reuses_only_expiry_map_and_verified_terms():
    import gc
    from weakref import ref

    day = '2027-01-15'
    epoch = int(pd.Timestamp(day, tz='UTC').timestamp())
    quote = dict(symbol='SYN', currency='USD', quoteType='EQUITY', exchange='NMS',
                 regularMarketPrice=92., regularMarketTime=epoch - 1, unused=['X' * 1024])
    roots, tickets = [], []

    def get(url):
        row = dict(underlyingSymbol='SYN', expirationDates=[epoch], quote=quote)
        if '?date=' in url:
            row['options'] = [dict(calls=[{'lastTradeDate': epoch-1}], puts=[])]
        else:
            roots.append(url)
        return SimpleNamespace(json=lambda: {'optionChain': {'result': [row]}})

    def factory(_):
        instance = ticker(SimpleNamespace(get=get))
        tickets.append(ref(instance))
        return instance

    adapter = YahooAdapter(factory)
    assert adapter.expiries('syn') == (day,)
    chain = adapter.chain('SYN', day)
    gc.collect()
    assert len(roots) == 1
    assert all(item() is None for item in tickets)
    assert chain.underlying == {'symbol': 'SYN', 'currency': 'USD', 'regularMarketPrice': 92.,
                                'regularMarketTime': epoch - 1}
    chain.underlying['currency'] = 'BAD'
    assert quote['currency'] == 'USD' and quote['unused']


@pytest.mark.parametrize('bad', [
    {'quote': {'currency': 'GBP'}}, {'quote': {'quoteType': 'ETF'}}, {'quote': {'exchange': 'XXX'}},
    {'expirationDates': 'ambiguous'}, {'expirationDates': 'changed'},
])
@pytest.mark.parametrize('preload', [False, True])
def test_option_root_and_dated_response_must_agree(bad, preload):
    day = '2027-01-15'
    epoch = int(pd.Timestamp(day, tz='UTC').timestamp())

    def get(url):
        quote = dict(symbol='SYN', currency='USD', quoteType='EQUITY', exchange='NMS')
        row = dict(underlyingSymbol='SYN', expirationDates=[epoch], quote=quote)
        if '?date=' in url:
            quote.update(bad.get('quote', {}))
            if 'expirationDates' in bad:
                row['expirationDates'] = ([epoch] if bad['expirationDates'] == 'ambiguous' else []) + [epoch + 1]
            row['options'] = [dict(calls=[{'lastTradeDate': epoch-1}], puts=[])]
        return SimpleNamespace(json=lambda: {'optionChain': {'result': [row]}})

    adapter = YahooAdapter(lambda _: ticker(SimpleNamespace(get=get)))
    if preload:
        assert adapter.expiries('SYN') == (day,)
    with pytest.raises(Unavailable) as rejected:
        adapter.chain('SYN', day)
    assert rejected.value.reason == Failure.CONFLICT
    assert not adapter._option_roots


@pytest.mark.parametrize('wall_shift,expected_calls', [(1, 1), (301, 2), (-10, 2)])
def test_resume_cannot_renew_sdk_fields_or_expiry_discovery(monkeypatch, wall_shift, expected_calls):
    from datetime import UTC, datetime, timedelta

    now = datetime(2026, 12, 1, tzinfo=UTC)
    monkeypatch.setattr(yahoo, '_utc_now', lambda: now)
    monkeypatch.setattr(yahoo, 'monotonic', lambda: 5.)
    roots, metadata = [], []
    day = '2027-01-15'
    epoch = int(pd.Timestamp(day, tz='UTC').timestamp())

    def info():
        metadata.append(1)
        return {'symbol': 'SYN', 'currency': 'USD', 'quoteType': 'EQUITY', 'trailingPE': 11.}

    def get(url):
        row = dict(underlyingSymbol='SYN', expirationDates=[epoch], quote=dict(
            symbol='SYN', currency='USD', quoteType='EQUITY', exchange='NMS'))
        if '?date=' in url:
            row['options'] = [dict(calls=[{'lastTradeDate': epoch-1}], puts=[])]
        else:
            roots.append(url)
        return SimpleNamespace(json=lambda: {'optionChain': {'result': [row]}})

    contracts = YahooAdapter(lambda _: ticker(SimpleNamespace(get=get)))
    profile = YahooAdapter(lambda _: SimpleNamespace(get_info=info))
    assert contracts.expiries('SYN') == (day,)
    assert profile.details('SYN').currency == 'USD'
    now += timedelta(seconds=wall_shift)
    contracts.chain('SYN', day)
    profile.fundamentals('SYN')
    assert len(roots) == len(metadata) == expected_calls

@pytest.mark.parametrize('bad', [
    {'isin': 'US0378331005'}, {'currency': 'EUR'}, {'exchange': 'GER'},
    {'quoteType': 'MUTUALFUND'}, {'quoteType': 'OPTION', 'currency': 'USD'},
])
@pytest.mark.parametrize('reverse', [False, True])
def test_unselectable_search_rows_cannot_hide_a_contradictory_identifier(bad, reverse):
    rows = [dict(symbol='SYN', quoteType='EQUITY', currency='USD', isin='US67066G1040', exchange='NMS'),
            dict(symbol='SYN', **bad)]
    if reverse:
        rows.reverse()
    with pytest.raises(Unavailable) as rejected:
        yahoo.normalize_results(rows)
    assert rejected.value.reason == Failure.CONFLICT
    assert yahoo.normalize_results([dict(symbol='SYN', **bad)]) == []


@pytest.mark.parametrize('reverse', [False, True])
def test_missing_product_type_can_contribute_fields_only_to_a_known_type(reverse):
    rows = [dict(symbol='SYN', quoteType='ETF', shortname='Synthetic'),
            dict(symbol='SYN', currency='EUR', isin='DE0005933931', exchange='GER', exchDisp='Xetra')]
    if reverse:
        rows.reverse()
    result, = yahoo.normalize_results(rows)
    assert (result.kind, result.currency, result.isin, result.exchange) == ('ETF', 'EUR', 'DE0005933931', 'Xetra')
