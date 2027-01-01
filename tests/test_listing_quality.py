"""Public listing identifiers and invented prices; no live requests or user data."""
from dataclasses import asdict, replace
from datetime import date
from types import SimpleNamespace
import json

import pandas as pd
import pytest

from portfolio_app.market.history import HistoryResult, HistoryService, YahooHistoryProvider
from portfolio_app.market.instruments import InstrumentSearch
from portfolio_app.market.prices import PriceService, Quote, YahooProvider
from portfolio_app.portfolio.valuation import value_holdings


@pytest.mark.parametrize('offline', [False, True])
def test_overnight_isin_offers_verified_eur_listings_not_bad_feed(tmp_path, monkeypatch, offline):
    def search(*args, **kwargs):
        if offline:
            raise OSError('Invented outage')
        return SimpleNamespace(quotes=[dict(symbol='0E2B.IL', quoteType='ETF', shortname='Invented stale listing')])
    monkeypatch.setattr('yfinance.Search', search)
    found = InstrumentSearch(tmp_path).search('LU1190417599')
    assert [x.ticker for x in found] == ['CSH2.PA', 'SMART.MI']
    assert all(x.isin == 'LU1190417599' and x.currency == 'EUR' for x in found)


@pytest.mark.parametrize('refresh', [False, True])
@pytest.mark.parametrize('prior_error', ['', 'Invented outage'])
def test_bad_spot_cache_is_never_valued_but_manual_price_remains_valid(tmp_path, now, refresh, prior_error):
    path = tmp_path / 'prices.json'
    path.write_text(json.dumps({'price:0E2B.IL': {'quote': {
        'price': 987.65, 'currency': 'EUR', 'observed_at': now.isoformat()},
        'attempted_at': now.isoformat(), 'error': prior_error}}))
    before = path.read_bytes()
    class Provider:
        def price(self, ticker):
            pytest.fail('Blocked listing must not fetch or silently switch venue')
    prices = PriceService(Provider(), path, now=lambda: now)
    cached, due = prices.cached('price:0E2B.IL')
    assert cached.quote is None and not due and 'Connect live prices' in cached.error
    row = dict(id='invented', ticker='0E2B.IL', shares=2., isin='LU1190417599')
    result = value_holdings(pd.DataFrame([row]), prices, refresh=refresh)
    assert result.current_value_reporting.isna().all()
    assert 'CSH2.PA' in result.valuation_note.iloc[0]
    row.update(manual_price=123., manual_price_currency='EUR', manual_price_date='2026-01-01')
    manual = value_holdings(pd.DataFrame([row]), prices, refresh=refresh)
    assert manual.current_value_reporting.item() == 246.
    assert path.read_bytes() == before


def test_bad_history_cache_and_forced_refresh_never_return_obsolete_values(tmp_path, now):
    class Provider:
        def history(self, *args):
            pytest.fail('Excluded history must not be requested')
    history = HistoryService(Provider(), tmp_path, now=lambda: now)
    old = HistoryResult(('2026-01-01',), (987.65,), 'EUR', 'fresh', now.isoformat())
    path = history._path('0E2B.IL', '1Y')
    path.write_text(json.dumps(asdict(old)))
    before = path.read_bytes()
    for refresh in (False, True):
        result = history.get('0E2B.IL', refresh=refresh)
        assert not result.prices and result.status == 'unavailable'
        assert 'CSH2.PA' in result.note
    assert path.read_bytes() == before


def test_direct_yahoo_adapters_reject_known_bad_feed_without_network():
    with pytest.raises(ValueError, match='unreliable'):
        YahooProvider().price('0E2B.IL')
    with pytest.raises(ValueError, match='unreliable'):
        YahooHistoryProvider().history('0E2B.IL', '1y')


def test_verified_alternative_uses_provider_price_without_fixed_scaling(now):
    class Provider:
        def price(self, ticker):
            assert ticker == 'CSH2.PA'
            return Quote(123.45, 'EUR', now)
    result = PriceService(Provider(), now=lambda: now).price('CSH2.PA')
    assert result.quote.price == 123.45 and result.status == 'fresh'


@pytest.mark.parametrize('refresh', [False, True])
@pytest.mark.parametrize('deferred', [False, True])
def test_risk_filters_bad_history_before_loading_or_refreshing_the_batch(tmp_path, refresh, deferred):
    from portfolio_app.analytics.risk_data import RiskHistoryService
    from test_monitoring import NOW, history

    calls = []

    def fetch(ticker, years):
        calls.append(ticker)
        raise OSError('Synthetic outage')

    def cached(cache, key):
        calls.append(key)
        return cache.cached(key)

    service = RiskHistoryService(SimpleNamespace(fetch=fetch), tmp_path, now=lambda: NOW,
                                 cached_read=cached if deferred else None, track_inputs=True)
    blocked, good = '0e2b.il', 'CSH2.PA'
    for ticker in (blocked, good):
        service.cache.get(f'adjusted-daily-v1:{ticker}:3', lambda: dict(
            currency='EUR', dates=list(history().dates), prices=list(history().closes)))
    path = service.cache._path(f'adjusted-daily-v1:{blocked}:3')
    before = path.read_bytes()
    result = service.get_many([blocked, good], refresh=refresh)
    assert result[blocked].prices.empty and result[blocked].status == 'unavailable'
    assert 'CSH2.PA' in result[blocked].note
    assert result[good].prices.tolist() == list(history().closes)
    assert all(good in key for key in (*calls, *service.pending_inputs()))
    assert path.read_bytes() == before


@pytest.mark.parametrize('refresh', [False, True])
def test_saved_excluded_listing_cannot_trigger_an_sma_alert(tmp_path, refresh):
    from portfolio_app.monitoring.monitoring import evaluate_series
    from portfolio_app.monitoring.monitoring_market import MonitoringMarket, series_cache_key
    from test_monitoring import NOW, history, rule

    saved = rule()
    spec = replace(saved.series, symbol='0E2B.IL')
    key = series_cache_key(spec)
    legacy = asdict(history())
    del legacy['source'], legacy['proxy_ticker']
    reader = MonitoringMarket(tmp_path, now=lambda: NOW,
                              provider=SimpleNamespace(fetch=lambda *_a, **_kw: pytest.fail('Unexpected send')))
    reader.cache.get(key, lambda: legacy)
    path = reader.cache._path(key)
    before = path.read_bytes()
    series = reader.get(spec, refresh=refresh)
    evaluation = evaluate_series(replace(saved, series=spec), series, now=NOW)
    assert not series.closes and 'CSH2.PA' in series.note
    assert evaluation.value is None and evaluation.quality == 'unavailable'
    assert path.read_bytes() == before


@pytest.mark.parametrize('lookup', ['0E2B.IL', 'isin:LU1190417599', 'MSCI:990100:NETR:EUR'])
def test_contribution_excludes_old_series_after_listing_resolution(tmp_path, lookup):
    from portfolio_app.exposure.contribution_market import ContributionMarket
    from portfolio_app.market.listing_quality import quote_issue

    reader = ContributionMarket(tmp_path, 'EUR')
    symbol = '0E2B.IL' if lookup.startswith('isin:') else lookup
    if lookup.startswith('isin:'):
        reader.cache.get('verified-listing:' + lookup[5:], lambda: dict(ticker=symbol, isin=lookup[5:]))
    for ticker in (symbol, 'CSH2.PA'):
        reader.cache.get('prices-units-v5:' + ticker, lambda: dict(
            currency='EUR', calendar='', prices={'2026-10-08': [110., 110.], '2026-10-09': [120., 120.]}, splits={}))
    paths = {path: path.read_bytes() for path in tmp_path.rglob('*.json')}
    reader._fetch = lambda *a, **kw: pytest.fail('Unexpected send')
    end = date(2026, 10, 9)
    assert reader.price(lookup, end) is None
    assert reader.change(lookup, date(2026, 10, 8), end) is None
    assert reader.unit_splits(lookup, date(2026, 10, 8), end) is None
    assert quote_issue(symbol) in reader.notes
    assert reader.price('CSH2.PA', end) == 120.
    assert paths and paths == {path: path.read_bytes() for path in tmp_path.rglob('*.json')}


@pytest.mark.parametrize('bad_mapping', [{'ticker': ['0E2B.IL']}, {'ticker': 17}, {'ticker': ' '}])
def test_saved_constituent_mapping_requires_a_usable_ticker(tmp_path, bad_mapping):
    from portfolio_app.exposure.contribution_market import ContributionMarket

    reader = ContributionMarket(tmp_path, 'EUR')
    reader.cache.get('verified-listing:LU1190417599', lambda: bad_mapping)
    reader._fetch = lambda *a, **kw: pytest.fail('A malformed mapping must not start a price request')
    assert reader.price('isin:LU1190417599', date(2026, 10, 9)) is None
    assert any('could not be verified' in note for note in reader.notes)
