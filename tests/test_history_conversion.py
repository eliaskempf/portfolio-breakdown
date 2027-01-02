"""Synthetic, independently dated raw and converted market histories."""
from dataclasses import asdict, replace
from datetime import datetime
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.analytics.risk_data import AdjustedHistory, AdjustedRiskReader, RiskHistoryService
from portfolio_app.market.acquisition import Coverage, Failure, Provenance
from portfolio_app.market.contracts import Basis, DailyBars, FXPair
from portfolio_app.market.history import DailyHistory, HistoryResult, HistoryService, convert_price_history


DAYS = ('2026-01-05', '2026-01-06', '2026-01-07', '2026-01-08')
FIRST = '2026-01-09T12:30:00+02:00'
LAST = '2026-01-09T11:00:00+00:00'
PRICE = Provenance('stock', 'Invented exchange', Basis.CLOSE, LAST, Coverage(DAYS[3], 'USD', DAYS[0], DAYS[3]))
USD = Provenance('dollar', 'Synthetic rates', Basis.FX, FIRST,
                 Coverage(DAYS[2], 'EUR', DAYS[0], DAYS[2]), Failure.TEMPORARY)
GBP = Provenance('pound', 'Other rates', Basis.FX, LAST, Coverage(DAYS[3], 'EUR', DAYS[1], DAYS[3]))


def chart_inputs():
    return {
        'TEST': HistoryResult(DAYS, (10., 20., 30., 40.), 'USD', 'fresh', LAST, source=PRICE),
        'USD': HistoryResult(DAYS[:3], (.9, .8, .7), 'EUR', 'stale', FIRST, attempted_at=LAST, source=USD),
        'GBP': HistoryResult(DAYS[1:], (1., 1.2, 1.3), 'EUR', 'cached', LAST, source=GBP),
    }


def adjusted_inputs():
    return {
        FXPair(key).key if key != 'TEST' else key: AdjustedHistory(
            pd.Series(item.prices, index=pd.to_datetime(item.dates)), item.currency, item.status, item.fetched_at,
            source=replace(item.source, basis=Basis.ADJUSTED if key == 'TEST' else Basis.FX_ADJUSTED))
        for key, item in chart_inputs().items()
    }


def test_legacy_fx_cache_keys_route_to_distinct_basis_and_ordered_pairs():
    requests = []

    def daily(request):
        requests.append((request.instrument, request.basis))
        return DailyBars(pd.DataFrame({'Close': [1.]}, index=pd.to_datetime(DAYS[:1])), 'EUR')

    market = SimpleNamespace(daily=daily)
    for symbol in ['USDEUR=X', 'EURGBP=X', 'TEST']:
        DailyHistory(market).history(symbol, '1y')
        AdjustedRiskReader(market).fetch(symbol, 3)
    assert requests == [(FXPair('USD'), Basis.FX), (FXPair('USD'), Basis.FX_ADJUSTED),
                        (FXPair('EUR', 'GBP'), Basis.FX), (FXPair('EUR', 'GBP'), Basis.FX_ADJUSTED),
                        ('TEST', Basis.CLOSE), ('TEST', Basis.ADJUSTED)]


@pytest.mark.parametrize('adjusted', [False, True])
def test_cross_currency_preserves_exact_overlap_all_legs_and_oldest_cache_time(adjusted):
    if adjusted:
        memo = adjusted_inputs()
        result = RiskHistoryService(None).in_currency('TEST', 'GBP', memo=memo)
        assert result.prices.index.tolist() == pd.to_datetime(DAYS[1:3]).tolist()
    else:
        raw = chart_inputs()
        result = convert_price_history(raw['TEST'], 'GBP', raw)
        assert result.dates == tuple(day+'T00:00:00' for day in DAYS[1:3])
        assert result.attempted_at == LAST
        assert raw['TEST'].source == PRICE
    assert tuple(result.prices) == pytest.approx((16., 21/1.2))
    assert result.currency == 'GBP' and result.status == 'stale'
    assert result.fetched_at == FIRST
    source = result.source
    assert source.provider == 'calculated' and source.retrieved == LAST
    assert source.coverage == Coverage(DAYS[2], 'GBP', DAYS[1], DAYS[2], False)
    assert source.basis == (Basis.ADJUSTED if adjusted else Basis.CLOSE)
    assert [leg.source.provider for leg in source.legs] == ['stock', 'dollar', 'pound']
    assert [leg.pair for leg in source.legs] == [None, FXPair('USD'), FXPair('GBP')]
    assert [leg.inverse for leg in source.legs] == [False, False, True]
    assert source.legs[1].source.fallback == Failure.TEMPORARY
    assert source.legs[1].source.coverage.currency == 'EUR'
    assert 'USD/EUR' in source.origin and '÷ GBP/EUR' in source.origin


def test_inverse_and_cross_cash_keep_pair_identity_and_raw_sources():
    service = RiskHistoryService(None)
    memo = adjusted_inputs()
    direct = service.cash('USD', 'EUR', memo=memo)
    assert direct.source == memo['USDEUR=X'].source
    inverse = service.cash('EUR', 'USD', memo=memo)
    assert inverse.prices.tolist() == pytest.approx([1/.9, 1/.8, 1/.7])
    assert inverse.status == 'stale' and inverse.fetched_at == FIRST
    assert inverse.source.coverage.currency == 'USD'
    leg, = inverse.source.legs
    assert leg.inverse and leg.pair == FXPair('USD') and leg.source == direct.source
    from portfolio_app.interface.shared.quote_sources import describe_source
    assert describe_source(inverse.source, display=False).startswith('1 ÷ USD/EUR (dollar · Synthetic rates)')
    cross = service.cash('USD', 'GBP', memo=memo)
    assert cross.prices.tolist() == pytest.approx([.8, .7/1.2])
    assert [leg.pair for leg in cross.source.legs] == [FXPair('USD'), FXPair('GBP')]
    assert asdict(cross.source)['legs'][1]['source']['origin'] == GBP.origin
    assert service.in_currency('TEST', 'USD', memo=memo).source == memo['TEST'].source


def test_adjusted_pence_normalize_once_and_keep_original_quote_unit():
    service = RiskHistoryService(None)
    native = adjusted_inputs()['TEST']
    source = replace(native.source, coverage=replace(native.source.coverage, currency='GBp'))
    memo = {'PENCE': replace(native, currency='GBp', source=source)}
    pounds = service.in_currency('PENCE', 'GBP', memo=memo)
    assert pounds.prices.tolist() == pytest.approx([.1, .2, .3, .4])
    assert pounds.source.coverage.currency == 'GBP'
    assert pounds.source.legs[0].source.coverage.currency == 'GBp'
    assert pounds.source.legs[0].factor == .01


def test_legacy_data_does_not_inherit_the_other_legs_provider_or_basis():
    raw = chart_inputs()
    legacy = replace(raw['TEST'], source=None)
    result = convert_price_history(legacy, 'EUR', raw)
    assert result.source.legs[0].source is None and not result.source.basis
    assert result.source.legs[1].source == USD
    raw['USD'] = replace(raw['USD'], source=None)
    assert convert_price_history(legacy, 'EUR', raw).source is None


def test_no_overlapping_day_or_wrong_units_cannot_be_a_successful_conversion():
    raw = chart_inputs()
    memo = adjusted_inputs()
    memo['TEST'] = replace(memo['TEST'], prices=memo['TEST'].prices.tail(1))
    last = replace(raw['TEST'], dates=DAYS[-1:], prices=(40.,))
    service = RiskHistoryService(None)
    for result in [convert_price_history(last, 'EUR', raw), service.eur('TEST', memo=memo)]:
        assert result.status == 'unavailable' and not len(result.prices) and result.source is None
    memo['USDEUR=X'] = replace(memo['USDEUR=X'], currency='GBP')
    assert service.cash('USD', 'GBP', memo=memo).status == 'unavailable'
    assert service.cash('EUR', 'USD', memo=memo).status == 'unavailable'


def test_mismatched_refresh_preserves_both_raw_cache_sources(tmp_path):
    good = True

    def fetch(ticker, period):
        result = chart_inputs()['USD'] if period == '1y' else adjusted_inputs()['USDEUR=X']
        return replace(result, currency='EUR' if good else 'USD', status='fresh')

    provider = SimpleNamespace(fetch=fetch, history=fetch)
    for service in [RiskHistoryService(provider, tmp_path/'risk'), HistoryService(provider, tmp_path/'chart')]:
        good = True
        first = service.get('USDEUR=X')
        good = False
        stale = service.get('USDEUR=X', refresh=True)
        assert stale.status == 'stale' and stale.currency == 'EUR'
        assert stale.source == first.source and stale.fetched_at == first.fetched_at


def test_native_source_conflict_rejected_but_normalized_chart_cache_can_reopen(tmp_path):
    pence = replace(PRICE, coverage=replace(PRICE.coverage, currency='GBp'))
    provider = SimpleNamespace(
        fetch=lambda *_: replace(adjusted_inputs()['TEST'], source=pence),
        history=lambda *_: replace(chart_inputs()['TEST'], source=pence))
    assert RiskHistoryService(provider).get('TEST').status == 'unavailable'
    assert HistoryService(provider).get('TEST').status == 'unavailable'
    provider.history = lambda *_: replace(chart_inputs()['TEST'], currency='GBP', source=pence)
    def during_cache_lifetime():
        return datetime.fromisoformat(pence.retrieved)

    assert HistoryService(provider, tmp_path, now=during_cache_lifetime).get('TEST').status == 'fresh'
    cached = HistoryService(None, tmp_path, now=during_cache_lifetime).get('TEST')
    assert cached.status == 'cached' and cached.source == pence and cached.currency == 'GBP'


def test_chart_breakdown_exposes_each_delivery_clock_and_backup():
    from portfolio_app.interface.shared.quote_sources import describe_source

    raw = chart_inputs()
    displayed = convert_price_history(raw['TEST'], 'GBP', raw)
    evidence = describe_source(displayed.source, display=False)
    assert FIRST in evidence and LAST in evidence
    assert 'USD/EUR (dollar · Synthetic rates) · Backup source' in evidence
    assert 'GBP/EUR (pound · Other rates) · Retrieved' in evidence
    assert displayed.fetched_at == FIRST


def test_futures_history_notes_present_each_quote_with_its_own_status_once():
    from portfolio_app.interface.views.derivatives.futures_chart_ui import _price_notes

    raw = chart_inputs()
    displayed = convert_price_history(raw['TEST'], 'GBP', raw)
    text = ' '.join(_price_notes(displayed, 'TEST'))
    assert text.count('USD/EUR') == text.count('GBP/EUR') == text.count('Invented exchange') == 1
    stock, rates = text.split(' × ')
    base, target = rates.split(' ÷ ')
    assert 'Invented exchange' in stock and LAST in stock
    assert 'USD/EUR' in base and FIRST in base and 'Stale observation' in base
    assert 'GBP/EUR' in target and LAST in target and 'Cached observation' in target


@pytest.mark.parametrize('omitted', [False, True])
def test_fx_cache_freshness_is_independent_of_missing_conversion_dates(omitted):
    from portfolio_app.interface.shared.quote_sources import describe_source

    raw = chart_inputs()
    native = raw['TEST'] if omitted else replace(raw['TEST'], dates=DAYS[:3], prices=raw['TEST'].prices[:3])
    fx = replace(raw['USD'], note='Refresh failed; showing cached market prices.')
    converted = convert_price_history(native, 'EUR', {'USD': fx})
    assert converted.status == 'stale'
    assert 'FX refresh failed' in converted.note
    assert ('omitted' in converted.note) == omitted
    assert 'cached market prices' not in converted.note
    assert 'Stale observation' in describe_source(converted.source, display=False)
    stale = replace(native, status='stale', note='Refresh failed; showing cached market prices.')
    both = convert_price_history(stale, 'EUR', {'USD': fx})
    assert 'cached market prices' in both.note and 'FX refresh failed' in both.note
    assert ('omitted' in both.note) == omitted
    assert both.prices == converted.prices


@pytest.mark.parametrize('prior,failed', [(False, True), (True, True), (False, False)])
def test_history_write_failure_never_erases_the_fetch_outcome(tmp_path, monkeypatch, prior, failed):
    from portfolio_app.market import history

    def fetch(*args):
        if failed:
            raise OSError('synthetic offline')
        return chart_inputs()['TEST']

    service = HistoryService(SimpleNamespace(history=lambda *_: chart_inputs()['TEST']), tmp_path,
                             now=lambda: datetime.fromisoformat(LAST))
    if prior:
        assert service.get('SYNTH').prices

    def no_write(*args, **kwargs):
        raise OSError('synthetic read-only')

    monkeypatch.setattr(history, 'staged_text', no_write)
    service.provider.history = fetch
    result = service.get('SYNTH', refresh=True)
    assert 'could not be saved' in result.note
    if failed:
        assert 'History loaded' not in result.note
        assert ('cached market prices' if prior else 'could not be loaded') in result.note
        assert result.status == ('stale' if prior else 'unavailable')
        assert bool(result.prices) == prior
    else:
        assert result.prices and result.status == 'fresh'


def test_fx_still_refreshing_is_not_a_reported_failure():
    from portfolio_app.market.history import REFRESH_PENDING

    raw = chart_inputs()
    waiting = replace(raw['USD'], note=REFRESH_PENDING)
    converted = convert_price_history(raw['TEST'], 'EUR', {'USD': waiting})
    assert converted.status == 'stale' and 'saved FX rates while refreshing' in converted.note
    assert 'failed' not in converted.note and 'omitted' in converted.note


def test_saved_rates_without_retrieval_times_keep_their_own_status():
    from portfolio_app.interface.shared.quote_sources import describe_source

    raw = chart_inputs()
    old = replace(raw['USD'], source=None, fetched_at='')
    converted = convert_price_history(raw['TEST'], 'EUR', {'USD': old})
    assert 'Using saved historical FX rates.' in converted.note
    assert 'USD/EUR · Source not recorded · Stale observation' in describe_source(converted.source, display=False)


def test_market_closes_still_require_positive_values_when_converted():
    raw = chart_inputs()
    prices = replace(raw['TEST'], prices=(-10., 0., 30., 40.))
    result = convert_price_history(prices, 'EUR', raw)
    assert result.prices == (21.,)
    assert result.dates == (DAYS[2] + 'T00:00:00',)
