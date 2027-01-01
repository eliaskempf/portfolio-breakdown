"""One market reader across features, including source continuity and typed fallbacks."""
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.analytics.risk_data import AdjustedRiskReader
from portfolio_app.market.acquisition import Capability, Failure, Source, fresh_request
from portfolio_app.market.contracts import Basis, DailyBars, DailyRequest, FXPair
from portfolio_app.market.history import DailyHistory, HistoryService
from portfolio_app.market.prices import ListingPrices, PriceService
from portfolio_app.market.service import Market, current_market, market_for, market_scope
from portfolio_app.market.yahoo import YahooAdapter

A = Source('a', 'Synthetic A')
B = Source('b', 'Synthetic B')
START = '2025-01-02'
END = '2025-01-07'
ALL = DailyRequest('SYN', Basis.ACTIONS, START, END, required=('Stock Splits', 'Dividends'))


def bars(request, prices=(100., 110., 130.), **options):
    frame = pd.DataFrame({'Close': list(prices), 'Adj Close': list(prices), 'Stock Splits': [0., 0., 2.],
                          'Dividends': [0., 2., 0.]}, index=pd.bdate_range(START, periods=3, tz='Asia/Tokyo'))
    return replace(DailyBars(frame, 'JPY', 'JPX', 'Asia/Tokyo', instrument=request.instrument,
                             basis=request.basis), **options)


def readers(first, second=bars, priorities=None):
    if priorities is None:
        priorities = {c: (A, B) for c in Capability}
    return Market(adapters={'a': SimpleNamespace(daily=first), 'b': SimpleNamespace(daily=second)},
                  priorities=priorities)


def test_different_capabilities_have_independent_priorities_and_request_pins():
    calls = []
    market = readers(lambda r: calls.append('a') or bars(r), lambda r: calls.append('b') or bars(r),
                     {Capability.QUOTE: (A, B), Capability.ADJUSTED: (B, A)})
    assert ListingPrices(market=market).price('SYN').source.provider == 'a'
    assert AdjustedRiskReader(market).fetch('SYN', 3).source.provider == 'b'
    assert market.daily(DailyRequest('SYN', period='5d', pin='b')).source.provider == 'b'
    assert market.daily_result(ALL).value is None
    assert market.daily_result(DailyRequest('SYN', period='5d', pin='unknown')).value is None
    assert calls == ['a', 'b', 'b']


@pytest.mark.parametrize('bad', [
    lambda result: replace(result, currency='USD'),
    lambda result: replace(result, venue='NYQ'),
    lambda result: replace(result, basis=Basis.ADJUSTED),
    lambda result: replace(result, instrument='DIFFERENT'),
    lambda result: replace(result, frame=result.frame.iloc[::-1]),
    lambda result: replace(result, frame=result.frame.drop(columns='Stock Splits')),
    lambda result: replace(result, frame=result.frame.assign(Dividends=[0, float('nan'), 0])),
    lambda result: replace(result, frame=result.frame.assign(Close=[1, 0, 0])),
    lambda result: replace(result, frame=pd.concat([result.frame, result.frame.iloc[-1:]])),
])
def test_bad_delivery_is_never_combined_with_a_verified_fallback(bad):
    market = readers(lambda r: bad(bars(r, (40., 42., 33.))))
    request = replace(ALL, currency='JPY', venue='JPX')
    result = market.daily_result(request)
    assert result.source.provider == 'b' and result.source.fallback is not None
    assert result.source.origin == 'Synthetic B' and result.source.coverage.first == START
    assert result.source.coverage.last == '2025-01-06'
    assert result.require().frame.Close.tolist() == [100., 110., 130.]
    assert result.require().source == result.source
    assert result.failures[0].reason in (Failure.CONFLICT, Failure.INVALID, Failure.INCOMPLETE)


def test_shared_ranges_preserve_local_days_and_full_adjustment_anchor():
    requests = []
    market = readers(lambda r: requests.append(r) or bars(r))
    result = market.daily(ALL)
    # A caller cannot corrupt shared bars.
    result.frame.loc[:, 'Close'] = 1.
    subset = replace(ALL, start='2025-01-03', required=('Stock Splits',), timeout=15)
    projected = market.daily_result(subset)
    assert projected.cached and projected.source.coverage.first == '2025-01-03'
    assert projected.require().frame.Close.tolist() == [110., 130.]
    assert projected.require().frame.index.tz == result.frame.index.tz
    assert market.daily(ALL).frame.Close.iloc[0] == 100
    assert len(requests) == 1
    # A later anchor, another currency, and another basis must miss.
    market.daily(replace(ALL, end='2025-01-08'))
    market.daily(replace(ALL, currency='JPY'))
    market.daily(replace(ALL, basis=Basis.ADJUSTED, required=()))
    assert len(requests) == 4
    with fresh_request():
        market.daily(ALL)
    assert len(requests) == 5


def test_market_fx_is_distinct_from_a_fixing_and_uses_ordered_pairs():
    requests = []
    def fetch(request):
        requests.append(request)
        return bars(request, currency=request.instrument.target)

    market = readers(fetch)
    pair = FXPair('EUR', 'JPY')
    request = DailyRequest(pair, Basis.FX, START, END)
    assert market.daily(request).currency == 'JPY'
    rate = market.daily(replace(request, instrument=FXPair('JPY', 'EUR')))
    assert rate.currency == 'EUR' and len(requests) == 2
    assert rate.source.basis == 'market FX'
    with pytest.raises(ValueError):
        DailyRequest(pair, Basis.CLOSE, START, END)


def test_workspace_context_is_nested_and_detached_providers_are_isolated(tmp_path):
    ordinary = current_market()
    with market_scope(tmp_path / 'first'):
        shared = current_market()
        assert shared is market_for(tmp_path / 'first')
        with market_scope(tmp_path / 'second'):
            assert current_market() is not shared
            assert current_market().gateway.admission is shared.gateway.admission
        assert current_market() is shared
    assert current_market() is not shared and ordinary is not shared


def test_workspace_eviction_keeps_only_recent_or_still_referenced_readers(tmp_path):
    import gc
    import weakref
    from portfolio_app.market import market_data, service

    active = tmp_path / 'active'
    prices, history = market_data.services(active)
    held = weakref.ref(market_for(active))
    for i in range(10):
        market_data.services(tmp_path / str(i))
    assert len(service._markets) <= 8 and len(market_data._services) <= 8
    assert market_for(active) is held() is history.provider.market is prices.provider.market_provider.market
    assert market_data.services(active) == (prices, history)
    del prices, history
    for i in range(10, 21):
        market_data.services(tmp_path / str(i))
    gc.collect()
    assert held() is None


def test_retired_unreliable_and_ambiguous_identifiers_stop_before_sdk():
    def unexpected(*args):
        pytest.fail('A blocked identity reached the provider')
    for ticker in ('MSCI:990100:EUR', '0E2B.IL', 'ZZSYNTHETIC4'):
        with pytest.raises(ValueError):
            YahooAdapter(unexpected).daily(DailyRequest(ticker, period='1mo'))


def test_source_and_date_survive_price_and_chart_cache_reopens(tmp_path):
    now = datetime.now(timezone.utc)
    market = readers(lambda r: None)
    price_file = tmp_path / '.cache/prices.json'
    price = PriceService(ListingPrices(market=market), price_file, now=lambda: now).price('SYN')
    cache = tmp_path / '.cache/history'
    history = HistoryService(DailyHistory(market), cache, now=lambda: now).get('SYN')
    assert price.quote.source.provider == history.source.provider == 'b'
    assert price.quote.source.fallback == history.source.fallback == Failure.MISSING
    assert PriceService(None, price_file, now=lambda: now).price('SYN').quote == price.quote
    assert HistoryService(None, cache, now=lambda: now).get('SYN').source == history.source


def test_provider_failure_never_erases_published_price_or_currency(tmp_path):
    state = ['JPY']
    market = readers(lambda r: bars(r, currency=state[0]), priorities={Capability.QUOTE: (A,)})
    service = PriceService(ListingPrices(market=market), tmp_path / '.cache/prices.json')
    before = service.price('SYN')
    state[0] = 'EUR'
    after = service.price('SYN', refresh=True)
    assert after.status == 'cached fallback' and after.quote == before.quote
    assert service.price('SYN').quote.source == before.quote.source


def test_mutable_adapter_cannot_revise_an_accepted_value():
    table = bars(ALL)
    market = readers(lambda request: table)
    assert market.daily(ALL).frame.Close.iloc[0] == 100
    table.frame.loc[:, 'Close'] = -1.
    assert market.daily(ALL).frame.Close.iloc[0] == 100


@pytest.mark.parametrize('value', [True, '10', complex(1)])
def test_wrong_numeric_types_fail_before_cache_or_calculations(value):
    market = readers(lambda r: replace(bars(r), frame=bars(r).frame.assign(Close=value)))
    assert market.daily(ALL).source.provider == 'b'


def test_complete_fallback_must_agree_with_the_previous_publisher():
    live = [True]
    market = readers(lambda request: bars(request) if live[0] else None,
                     lambda request: bars(request, prices=(110., 110., 130.)))
    assert market.daily(ALL).source.provider == 'a'
    live[0] = False
    with fresh_request():
        result = market.daily_result(ALL)
        assert result.value is None and result.failures[-1].reason == Failure.CONFLICT
    compatible = readers(lambda request: bars(request) if live[0] else None)
    live[0] = True
    assert compatible.daily(ALL).source.provider == 'a'
    live[0] = False
    with fresh_request():
        assert compatible.daily(ALL).source.provider == 'b'


def test_reject_incomplete_or_impossible_trading_dates():
    market = readers(bars)
    assert market.daily_result(replace(ALL, start='2025-01-03')).value is None
    market.gateway.now = lambda: datetime(2025, 1, 4, tzinfo=timezone.utc)
    assert market.daily_result(DailyRequest('SYN', period='5d')).value is None


def test_foreign_provenance_cannot_be_relabelled_as_the_pinned_route():
    foreign = readers(bars).daily(replace(ALL, pin='b'))
    result = readers(lambda r: foreign).daily_result(replace(ALL, pin='a'))
    assert result.value is None and result.failures[-1].reason == Failure.CONFLICT


def test_cache_sizing_keeps_deep_frame_charges_without_building_column_totals(monkeypatch):
    from portfolio_app.market.service import _frame_bytes

    daily = bars(ALL).frame
    contracts = pd.DataFrame({
        'name': pd.array(['Invented', 'Test', None], dtype='string'),
        'venue': pd.Categorical(['One', 'Two', 'One']),
        'volume': pd.array([None, 42, 0], dtype='Int64'),
        'price': [1., 2., 3.],
    }, index=pd.Index(['first', 'second', 'third'], dtype=object))
    frames = (daily, contracts, contracts.iloc[:0], pd.DataFrame(), pd.concat([daily, daily], axis=1))
    expected = [int(frame.memory_usage(index=True, deep=True).sum()) for frame in frames]

    def reject_summary(*args, **kwargs):
        pytest.fail('A single total should not allocate a Series of column totals')

    monkeypatch.setattr(pd.DataFrame, 'memory_usage', reject_summary)
    assert _frame_bytes(None) == 0
    assert [_frame_bytes(frame) for frame in frames] == expected


def test_unrelated_listings_do_not_rebuild_requests_when_checking_reuse(monkeypatch):
    from portfolio_app.market import daily_validation

    rebuilt = []
    sent = []

    def observe(value, **changes):
        if isinstance(value, DailyRequest):
            rebuilt.append(value.instrument)
        return replace(value, **changes)

    def fetch(request):
        sent.append(request.instrument)
        return bars(request)

    monkeypatch.setattr(daily_validation, 'replace', observe)
    market = readers(fetch)
    symbols = [f'SYN{i}' for i in range(24)]
    for symbol in symbols:
        reading = market.daily_result(DailyRequest(symbol, Basis.ACTIONS, period='max', include_session=True))
        assert reading.require().instrument == symbol and not reading.cached
    assert sent == symbols and not rebuilt
    # A compatible profile for the first symbol can still use the same
    # observations, even after many unrelated entries were cached.
    narrower = DailyRequest(symbols[0], Basis.ACTIONS, period='max', include_session=True, required=('Adj Close',))
    result = market.daily_result(narrower)
    assert result.cached and result.require().frame['Adj Close'].tolist() == [100., 110., 130.]
    assert sent == symbols and set(rebuilt) <= {symbols[0]}


def test_pre_close_request_is_never_certified_by_later_reuse(tmp_path, monkeypatch):
    from datetime import date
    from portfolio_app.exposure import contribution_market
    from portfolio_app.monitoring.monitoring_market import monitoring_series
    clock = [datetime(2025, 1, 6, 20, 59, tzinfo=timezone.utc)]
    monkeypatch.setattr(contribution_market, 'utc_now', lambda: clock[0])
    calls = []

    def data(request):
        calls.append(request)
        result = bars(request, venue='NYQ', zone='America/New_York')
        result.frame.index = result.frame.index.tz_localize(None).tz_localize('America/New_York')
        clock[0] = max(clock[0], datetime(2025, 1, 6, 21, 1, tzinfo=timezone.utc))
        return replace(result, regular_end=datetime(2025, 1, 6, 21, tzinfo=timezone.utc))

    market = readers(data)
    market.gateway.now = lambda: clock[0]
    contribution = contribution_market.ContributionMarket(tmp_path, 'JPY')
    contribution.market = market
    for start in [date(2025, 1, 1), date(2025, 1, 2)]:
        row = contribution._fetch('SYN', start=start)
        assert row['through'] < '2025-01-06' and '2025-01-06' not in row['prices']
    assert len(calls) == 1
    request = DailyRequest('SYN', Basis.ACTIONS, period='max', include_session=True)
    clock[0] = datetime(2025, 1, 6, 21, 14, 45, tzinfo=timezone.utc)
    market.daily(request)
    # Still in the 60-second lifetime, but across the 15-minute grace period.
    clock[0] = datetime(2025, 1, 6, 21, 15, 5, tzinfo=timezone.utc)
    shared = market.daily(replace(request, required=('Adj Close',)))
    assert not monitoring_series(shared, 'adjusted', clock[0]).complete[-1]
    assert len(calls) == 2
    clock[0] = datetime(2025, 1, 6, 21, 17, tzinfo=timezone.utc)
    latest = market.daily(replace(request, required=('Adj Close',)))
    assert monitoring_series(latest, 'adjusted', clock[0]).complete[-1]
    assert len(calls) == 3


def test_future_price_cannot_block_a_valid_correction_on_restart(tmp_path):
    import json
    from portfolio_app.market.prices import Quote

    now = datetime(2026, 1, 5, tzinfo=timezone.utc)
    future = datetime(2099, 1, 2, tzinfo=timezone.utc)
    cache = tmp_path / '.cache/prices.json'
    cache.parent.mkdir()
    cache.write_text(json.dumps({'price:SYN': {'attempted_at': now.isoformat(),
                   'quote': {'price': 23, 'currency': 'EUR', 'observed_at': future.isoformat()}}}))
    provider = SimpleNamespace(price=lambda _: Quote(12, 'EUR', now))
    reader = PriceService(provider, cache, now=lambda: now)
    assert reader.price('SYN').quote.price == 12
    provider.price = lambda _: Quote(80, 'EUR', future)
    assert reader.price('SYN', refresh=True).status == 'cached fallback'
    assert PriceService(provider, cache, now=lambda: now).price('SYN').quote.price == 12


@pytest.mark.parametrize('bad', ['value', 'short', 'blank'])
def test_fallback_cannot_disagree_via_a_wider_cached_projection(bad):
    live = [True]
    time = [0.]
    wider = replace(ALL, start='2025-01-01')

    def second(request):
        result = bars(request)
        if bad == 'value':
            result.frame.iloc[1, 0] = 550.
        elif bad == 'short':
            result = replace(result, frame=result.frame.iloc[1:])
        else:
            result.frame.iloc[1, 0] = float('nan')
        return result

    market = readers(lambda request: bars(request) if live[0] else None, second)
    market.gateway.clock = lambda: time[0]
    assert market.daily(ALL).source.provider == 'a'
    live[0] = False
    time[0] = 40.
    assert market.daily_result(wider).value is None
    time[0] = 310.
    response = market.daily_result(ALL)
    assert response.value is None and response.failures[-1].reason in (Failure.CONFLICT, Failure.INCOMPLETE)


@pytest.mark.parametrize('before,after,ok', [
    ('GBp', 'GBX', True), ('GBX', 'GBp', True), ('GBp', 'GBP', False), ('GBP', 'GBX', False),
])
def test_listing_pence_refresh_checks_scale_and_keeps_the_delivered_label(before, after, ok):
    unit = before
    reader = readers(lambda request: bars(request, currency=unit))
    pinned = replace(ALL, pin=A.id)
    assert reader.daily(pinned).currency == before
    unit = after
    with fresh_request():
        result = reader.daily_result(pinned)
    if ok:
        assert result.require().currency == after and result.source.coverage.currency == after
    else:
        assert result.value is None and result.failures[-1].reason == Failure.CONFLICT


def test_same_publisher_correction_invalidates_older_overlapping_views():
    price = [110.]
    requests = []

    def data(request):
        requests.append(request)
        response = bars(request, prices=(100., price[0], 130.))
        return replace(response, frame=response.frame.loc[request.start:])

    market = readers(data)
    assert market.daily(ALL).frame.Close.iloc[1] == 110.
    price[0] = 120.
    with fresh_request():
        assert market.daily(replace(ALL, start='2025-01-03')).frame.Close.iloc[0] == 120.
    assert market.daily(ALL).frame.Close.iloc[1] == 120.
    assert len(requests) == 3


@pytest.mark.parametrize('period', ['max', '1mo', '1y', '5d'])
def test_latest_bar_alone_cannot_displace_a_known_history(period):
    short = [False]
    def data(request):
        result = bars(request)
        if short[0]:
            frame = result.frame.iloc[-1:].copy()
            frame.index = frame.index + pd.Timedelta(days=1)
            result = replace(result, frame=frame)
        return result

    market = readers(data, priorities={cap: (A,) for cap in Capability})
    request = DailyRequest('SYN', period=period)
    assert market.daily(request).frame.shape[0] == 3
    short[0] = True
    with fresh_request():
        result = market.daily_result(request)
    assert result.value is None and result.failures[-1].reason == Failure.INCOMPLETE


def test_trailing_blank_is_not_the_observation_time():
    result = readers(lambda r: bars(r, (100., 110., float('nan')))).daily(ALL)
    assert result.source.coverage.observed == '2025-01-03'
    assert result.source.coverage.last == '2025-01-03'
    assert result.source.coverage.complete is False


@pytest.mark.parametrize('gap', ['blank', 'absent', 'outside'])
def test_newly_published_fx_session_retires_only_inconsistent_overlaps(gap):
    calls = []

    def data(request):
        calls.append(request)
        dates = pd.date_range(request.start, request.end, inclusive='left')
        frame = pd.DataFrame({'Close': .91}, index=dates)
        if len(calls) == 1:
            if gap == 'blank':
                frame.loc['2025-03-04', 'Close'] = float('nan')
            elif gap == 'absent':
                frame = frame.drop('2025-03-04')
        return DailyBars(frame, 'EUR', zone='UTC', instrument=request.instrument, basis=request.basis)

    market = readers(data, priorities={cap: (A,) for cap in Capability})
    original = DailyRequest(FXPair('USD'), Basis.FX, '2025-03-03', '2025-03-06')
    correction = replace(original, start='2025-03-02' if gap == 'outside' else '2025-03-04', end='2025-03-05')
    market.daily(original)
    with fresh_request():
        assert market.daily(correction).frame.loc['2025-03-04', 'Close'] == .91
    result = market.daily_result(original)
    assert result.require().frame.loc['2025-03-04', 'Close'] == .91
    assert result.cached == (gap == 'outside')
    assert len(calls) == (2 if gap == 'outside' else 3)
    assert market.daily_result(correction).cached


def test_pinning_the_same_source_cannot_bypass_a_daily_cooldown_or_lose_successful_reuse():
    calls = []

    def data(request):
        calls.append(request)
        return bars(request)

    market = readers(lambda r: calls.append(r) or None, data)
    assert market.daily(ALL).source.provider == 'b'
    failed = market.daily_result(replace(ALL, pin='a'))
    assert failed.value is None and failed.failures[0].suppressed
    cached = market.daily_result(replace(ALL, pin='b'))
    assert cached.cached and cached.source.provider == 'b' and cached.source.fallback is None
    assert len(calls) == 2


@pytest.mark.parametrize('tied', [True, False])
def test_late_wider_refresh_cannot_undo_a_correction_or_replace_a_pinned_view(tied):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    started, release = Event(), Event()
    current = replace(ALL, start='2025-01-03', pin=A.id)

    def data(request):
        if request.start == START:
            started.set()
            assert release.wait(5)
            return bars(request)
        response = bars(request, prices=(100., 120., 130.))
        return replace(response, frame=response.frame.loc[request.start:])

    market = readers(data, priorities={Capability.ACTIONS: (A,)})
    if tied:
        market.gateway.now = lambda: datetime(2025, 1, 8, 21, tzinfo=timezone.utc)
    with ThreadPoolExecutor(max_workers=1) as pool:
        initial = pool.submit(market.daily_result, ALL)
        try:
            assert started.wait(5)
            assert market.daily(current).frame.Close.iloc[0] == 120.
        finally:
            release.set()
        late = initial.result(timeout=5)
        assert not late.value and late.failures[0].reason == Failure.CONFLICT
    result = market.daily_result(replace(current, pin=''))
    assert result.cached and result.require().frame.Close.iloc[0] == 120.


@pytest.mark.parametrize('period,first,observation,cutoff', [
    ('1M', '2026-01-27', '2026-02-27', '2026-02-28T11:00:00Z'),
    ('1M', '2026-01-27', '2026-02-27', '2026-02-27T16:00:00Z'),  # Saturday in Tokyo
    ('6M', '2025-08-27', '2026-02-27', '2026-02-28T11:00:00Z'),
    ('1Y', '2024-02-29', '2025-02-28', '2025-03-01T04:00:00Z'),
    ('5Y', '2021-06-11', '2026-06-11', '2026-06-12T01:00:00Z'),
])
@pytest.mark.parametrize('missing', [False, True])
def test_rolling_chart_uses_market_local_request_date_even_without_a_new_close(
        tmp_path, period, first, observation, cutoff, missing):
    from datetime import timedelta

    after = datetime.fromisoformat(cutoff)
    now = after - timedelta(days=1)
    index = pd.bdate_range(first, observation, tz='Asia/Tokyo')
    frame = pd.DataFrame({'Close': range(1, len(index) + 1)}, index=index)

    def data(request):
        return replace(bars(request), frame=frame)

    market = readers(data, priorities={Capability.DAILY: (A,)})
    market.gateway.now = lambda: now
    clock = lambda: now
    history = HistoryService(DailyHistory(market), tmp_path, now=clock)
    prior = history.get('SYN', period)
    assert prior.status == 'fresh'
    now = after
    frame = frame.iloc[1:]
    if missing:
        frame = frame.drop(frame.index[2])
    current = HistoryService(DailyHistory(market), tmp_path, now=clock).get('SYN', period, refresh=True)
    if missing:
        assert current.prices == prior.prices and current.status == 'stale'
    else:
        assert current.prices == prior.prices[1:] and current.status == 'fresh'


def test_market_cannot_drop_the_first_day_before_its_own_midnight():
    now = datetime.fromisoformat('2026-02-27T22:00:00Z')
    frame = pd.DataFrame({'Close': [1., 2., 3.]},
                         index=pd.to_datetime(['2026-01-27', '2026-01-28', '2026-02-27']).tz_localize('America/New_York'))

    def data(request):
        return replace(bars(request), frame=frame, venue='NYQ', zone='America/New_York')

    market = readers(data, priorities={Capability.DAILY: (A,)})
    market.gateway.now = lambda: now
    query = DailyRequest('SYN', period='1mo')
    assert len(market.daily(query).frame) == 3
    frame = frame.iloc[1:]
    now = datetime.fromisoformat('2026-02-28T02:00:00Z')
    assert market.daily_result(query).failures[-1].reason == Failure.INCOMPLETE


@pytest.mark.parametrize('before,after', [
    ('1y', '5d'), ('1y', '5y'), ('5d', '1y'), ('5y', '1y'), ('5d', 'max'),
])
@pytest.mark.parametrize('changed', [True, False])
def test_completed_days_are_consistent_across_quote_and_history_periods(before, after, changed):
    def series(request):
        result = bars(request)
        start = '2024-12-23' if request.period != '5d' else '2024-12-31'
        result = replace(result, frame=pd.DataFrame({'Close': 11.},
            index=pd.bdate_range(start, '2025-01-06', tz='Asia/Tokyo')))
        if changed and request.pin == 'b':
            result.frame.iloc[-2, 0] = 90.
        return result

    market = readers(series, series)
    market.gateway.now = lambda: datetime(2025, 1, 8, 21, tzinfo=timezone.utc)
    first = market.daily(DailyRequest('SYN', period=before, pin='a'))
    assert first.frame.Close.iloc[-2] == 11.
    second = market.daily_result(DailyRequest('SYN', period=after, pin='b'))
    if changed:
        assert second.value is None and second.failures[-1].reason == Failure.CONFLICT
    else:
        assert second.require().frame.Close.iloc[-2] == 11.
        assert market.daily_result(DailyRequest('SYN', period=before, pin='a')).cached


def test_a_partial_alternate_cannot_drop_a_completed_quote_when_widening_a_chart():
    market = readers(bars, lambda request: replace(bars(request), frame=bars(request).frame.iloc[[0, 2]]))
    market.gateway.now = lambda: datetime(2025, 1, 8, 21, tzinfo=timezone.utc)
    market.daily(DailyRequest('SYN', period='5d', pin='a'))
    second = market.daily_result(DailyRequest('SYN', period='1mo', pin='b'))
    assert second.value is None and second.failures[-1].reason == Failure.INCOMPLETE


def test_a_session_snapshot_cannot_disagree_on_previously_completed_closes():
    market = readers(bars, lambda request: bars(request, prices=(90., 110., 130.)))
    market.gateway.now = lambda: datetime(2025, 1, 8, 21, tzinfo=timezone.utc)
    market.daily(DailyRequest('SYN', period='1y', pin='a'))
    result = market.daily_result(DailyRequest('SYN', period='5d', include_session=True, pin='b'))
    assert result.value is None and result.failures[-1].reason == Failure.CONFLICT

@pytest.mark.parametrize('currency,subunit', [('GBP', 'GBp'), ('GBP', 'GBX'), ('ZAR', 'ZAc'), ('ILS', 'ILA')])
@pytest.mark.parametrize('basis', [Basis.FX, Basis.FX_ADJUSTED])
def test_ordered_fx_rejects_subunits_before_cache_or_fallback(currency, subunit, basis):
    sends = []
    def fetch(request, code, close):
        sends.append(code)
        return bars(request, prices=(close,) * 3, currency=code)

    market = readers(lambda r: fetch(r, subunit, 80.), lambda r: fetch(r, currency, .8))
    request = DailyRequest(FXPair('USD', currency), basis, START, END)
    result = market.daily_result(request)
    assert result.source.provider == B.id and result.source.fallback == Failure.CONFLICT
    assert result.require().frame.Close.tolist() == [.8] * 3
    assert market.daily_result(request).cached
    assert market.daily_result(replace(request, pin=A.id)).value is None
    assert sends == [subunit, currency]


def test_personal_fx_never_records_pence_as_pounds(monkeypatch):
    from decimal import Decimal
    from portfolio_app.performance import personal_market
    market = readers(lambda r: bars(r, prices=(80.,) * 3, currency='GBp'),
                     lambda r: bars(r, prices=(.8,) * 3, currency='GBP'))
    monkeypatch.setattr(personal_market, 'current_market', lambda _: market)
    ready = personal_market.fetch_fx('USD', 'GBP', START, '2025-01-06')
    assert len(ready) == 3
    assert all(r.amount == Decimal('.8') and r.target == 'GBP' for r in ready)


def test_native_equity_in_pence_remains_a_valid_listing():
    market = readers(lambda r: bars(r, currency='GBp'))
    got = market.daily(DailyRequest('SYN', Basis.CLOSE, START, END, currency='GBP'))
    assert got.currency == 'GBp' and got.source.provider == A.id
    assert got.frame.Close.iloc[0] == 100.

@pytest.mark.parametrize('pair,currency', [
    (FXPair('GBP', 'USD'), 'EUR'), (FXPair('GBX', 'USD'), ''), (FXPair('EUR', 'ILA'), ''),
])
def test_contradictory_fx_dimensions_are_rejected_before_fetch(pair, currency):
    with pytest.raises(ValueError, match='FX'):
        DailyRequest(pair, Basis.FX, START, END, currency=currency)

@pytest.mark.parametrize('basis', [Basis.FX, Basis.FX_ADJUSTED, Basis.ADJUSTED, Basis.PREMIUM, Basis.DIVIDENDS])
def test_session_metadata_cannot_bypass_financial_capability(basis):
    instrument = FXPair('USD') if basis in {Basis.FX, Basis.FX_ADJUSTED} else 'SYN'
    with pytest.raises(ValueError, match='session'):
        DailyRequest(instrument, basis, period='5d', include_session=True)


@pytest.mark.parametrize('basis', [Basis.CLOSE, Basis.ACTIONS])
def test_supported_monitoring_quotes_require_the_monitoring_route(basis):
    market = readers(bars, priorities={Capability.QUOTE: (A,), Capability.ACTIONS: (A,), Capability.MONITOR: (B,)})
    result = market.daily_result(DailyRequest('SYN', basis, period='5d', include_session=True))
    assert result.require().source.provider == B.id
