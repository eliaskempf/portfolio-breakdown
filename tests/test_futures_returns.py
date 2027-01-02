"""Invented EUR prices; no downloads or personal files."""
import json

import numpy as np
import pandas as pd
import pytest

from portfolio_app.studies.futures_returns import RETURN_FILE, estimate_index_return, load_return_estimate, refresh_return_history
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.analytics.risk_data import AdjustedHistory


def invented_returns(as_of='2025-01-02'):
    end = pd.Timestamp(as_of)
    dates = pd.bdate_range(end-pd.DateOffset(years=10), end)
    increments = np.random.default_rng(31).normal(.00025, .008, len(dates))
    return pd.Series(100*np.exp(np.cumsum(increments)), index=dates)


def write_synthetic_return_history(directory, as_of='2025-01-02'):
    class Service:
        def get(self, ticker, years, refresh):
            assert ticker == 'EUNL.DE' and years == 10 and refresh
            return AdjustedHistory(invented_returns(as_of), 'EUR')
    return refresh_return_history(directory, as_of, Service())


def test_historical_drift_matches_gbm_parameter_and_cagr_not_futures_returns():
    prices = invented_returns()
    result = estimate_index_return(prices, prices.index[-1])
    years = (prices.index[-1]-prices.index[0]).days/365.25
    log_returns = np.log(prices).diff().dropna()
    annual_log = np.log(prices.iloc[-1]/prices.iloc[0])/years
    variance = log_returns.var(ddof=1)*len(log_returns)/years
    assert result['index_return'] == pytest.approx(annual_log+variance/2)
    assert result['cagr'] == pytest.approx((prices.iloc[-1]/prices.iloc[0])**(1/years)-1)
    assert result['index_return'] > 0
    assert result['observations'] == len(prices)-1
    assert result['ticker'] == 'EUNL.DE'


def test_historical_growth_uses_only_ten_year_window_and_no_future_prices():
    prices = invented_returns()
    cutoff = prices.index[-50]
    result = estimate_index_return(prices, cutoff)
    changed = prices.copy()
    changed.loc[changed.index > cutoff] *= 100
    assert estimate_index_return(changed, cutoff) == result
    extended = pd.concat([pd.Series([1e10], index=[prices.index[0]-pd.DateOffset(years=1)]), prices])
    assert estimate_index_return(extended, prices.index[-1]) == estimate_index_return(prices, prices.index[-1])


def test_missing_stale_gapped_duplicate_or_short_history_is_not_zero_growth(tmp_path):
    prices = invented_returns()
    assert load_return_estimate(tmp_path, prices.index[-1]) is None
    for invalid in [prices.iloc[-300:], prices.iloc[:-20], prices.drop(prices.index[600:630]),
                    pd.concat([prices, prices.iloc[-1:]])]:
        with pytest.raises(DataError):
            estimate_index_return(invalid, prices.index[-1])


def test_refresh_validates_currency_and_preserves_good_snapshot_on_failure(tmp_path):
    result = write_synthetic_return_history(tmp_path)
    before = (tmp_path/RETURN_FILE).read_bytes()
    assert load_return_estimate(tmp_path, '2025-01-02') == result
    class WrongCurrency:
        def get(self, *args, **kwargs):
            return AdjustedHistory(invented_returns(), 'USD')
    with pytest.raises(DataError):
        refresh_return_history(tmp_path, '2025-01-02', WrongCurrency())
    assert (tmp_path/RETURN_FILE).read_bytes() == before
    raw = json.loads(before)
    raw['currency'] = 'USD'
    (tmp_path/RETURN_FILE).write_text(json.dumps(raw))
    with pytest.raises(DataError):
        load_return_estimate(tmp_path, '2025-01-02')


@pytest.mark.parametrize('which', ['volatility', 'returns', 'paired'])
@pytest.mark.parametrize('variant', ['conflict', 'missing', 'wrong currency', 'wrong basis', 'wrong venue', 'lost feed',
                                    'same publisher correction', 'compatible'])
def test_saved_proxy_acquisition_and_refresh_are_consistent(tmp_path, which, variant):
    from dataclasses import replace
    from types import SimpleNamespace
    from portfolio_app.market.acquisition import Coverage, Provenance
    from portfolio_app.market.contracts import Basis
    from portfolio_app.studies.futures_history_data import HISTORY_FILE, refresh_history
    from portfolio_app.studies.futures_market import VOL_FILE, load_observation, refresh_volatility
    from portfolio_app.studies.futures_returns import load_return_history
    from portfolio_app.interface.views.studies.benchmark_notices import source_detail

    day = '2025-01-02'
    prices = invented_returns(day)
    if which == 'paired':
        # The paired reader requests five years of prices and €STR.
        prices = prices.loc['2020-01-02':]
    stamp = '2025-01-03T02:00:00+00:00'
    source = Provenance('alternate', 'Synthetic publisher', Basis.ADJUSTED, stamp,
                        Coverage(currency='EUR', venue='TEST', zone='UTC'))
    service = SimpleNamespace(get=lambda *a, **k: AdjustedHistory(
        prices, 'EUR', 'cached', '2025-02-01T10:00:00+00:00', source=source))
    if which == 'returns':
        path = tmp_path / RETURN_FILE
        refresh = refresh_return_history
    elif which == 'volatility':
        path = tmp_path / VOL_FILE
        refresh = refresh_volatility
    else:
        path = tmp_path / HISTORY_FILE
        rates = 'KEY,TIME_PERIOD,OBS_VALUE\n' + ''.join(
            f'EST.B.EU000A2X2A25.WT,{date:%Y-%m-%d},1.0\n' for date in prices.index)
        def refresh(directory, day, service):
            return refresh_history(directory, day, service=service, fetch=lambda _: rates)

    initial = refresh(tmp_path, day, service)
    saved = path.read_bytes()
    assert initial['price_provenance']['retrieved'] == stamp
    if which != 'paired':
        assert initial['source'] == source.origin
        assert initial['fetched_at'] == stamp
        assert json.loads(saved)['recorded_at'] != stamp
    if which == 'returns':
        stored, fetched = load_return_history(tmp_path)
        assert fetched == stamp and stored.attrs['price_provenance']['origin'] == source.origin
        assert initial == load_return_estimate(tmp_path, day)
    elif which == 'volatility':
        assert initial == load_observation(tmp_path, VOL_FILE)
    detail = source_detail(initial['price_provenance'])
    assert source.origin in detail and stamp in detail
    if variant != 'same publisher correction':
        source = replace(source, provider='replacement', origin='Different publisher')
    if variant in {'conflict', 'same publisher correction'}:
        prices.iloc[-60] *= 1.02
    elif variant == 'missing':
        prices = prices.drop(prices.index[-60])
    elif variant == 'wrong currency':
        source = replace(source, coverage=replace(source.coverage, currency='USD'))
    elif variant == 'wrong basis':
        source = replace(source, basis=Basis.CLOSE)
    elif variant == 'wrong venue':
        source = replace(source, coverage=replace(source.coverage, venue='OTHER'))
    elif variant == 'lost feed':
        source = None
    if variant in {'compatible', 'same publisher correction'}:
        assert refresh(tmp_path, day, service)['price_provenance']['origin'] == source.origin
    else:
        with pytest.raises(DataError):
            refresh(tmp_path, day, service)
        assert path.read_bytes() == saved


def test_legacy_proxy_snapshot_does_not_infer_a_feed_from_the_fund_page(tmp_path):
    from portfolio_app.studies.futures_market import PROXY_URL
    write_synthetic_return_history(tmp_path)
    path = tmp_path / RETURN_FILE
    raw = json.loads(path.read_bytes())
    raw['source'] = PROXY_URL
    raw.pop('price_provenance', None)
    path.write_text(json.dumps(raw))
    result = load_return_estimate(tmp_path, '2025-01-02')
    assert result['proxy_url'] == PROXY_URL
    assert not result.get('price_provenance') and not result['source']
    path.write_text(json.dumps(dict(raw, price_provenance={'origin': 'Invented'})))
    with pytest.raises(DataError):
        load_return_estimate(tmp_path, '2025-01-02')
