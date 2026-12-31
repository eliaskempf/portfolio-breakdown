"""One delivery shared by several consumers retains one acquisition clock."""
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.analytics.analytics_cache import AnalyticsCache
from portfolio_app.analytics.fundamentals import Fundamentals, FundamentalsService, Metric
from portfolio_app.analytics.risk_data import AdjustedHistory, RiskHistoryService
from portfolio_app.market.acquisition import Capability, Gateway, Provenance, Source
from portfolio_app.market.contracts import Basis, DailyBars, ListingDetails
from portfolio_app.market.history import DailyHistory, HistoryService
from portfolio_app.market.prices import PriceService, Quote
from portfolio_app.market.service import Market


NOW = datetime(2026, 9, 9, 15, tzinfo=timezone.utc)
ORIGINAL = NOW - timedelta(seconds=150)
SOURCE = Provenance('alternate', 'Synthetic exchange', Basis.CLOSE, ORIGINAL.isoformat())


def test_second_chart_does_not_restart_the_age_of_a_shared_delivery(tmp_path):
    clock = [ORIGINAL]
    calls = []

    def daily(request):
        calls.append(request)
        return DailyBars(pd.DataFrame({'Close': [80., 97.]}, index=pd.to_datetime(['2026-09-07', '2026-09-08'])),
                         'USD', zone='UTC', instrument=request.instrument, basis=request.basis)

    def now():
        return clock[0]

    gateway = Gateway(now=now, clock=lambda: (now() - ORIGINAL).total_seconds())
    reader = DailyHistory(Market(gateway=gateway, adapters={'alternate': SimpleNamespace(daily=daily)},
                                priorities={Capability.DAILY: (Source('alternate', 'Synthetic exchange'),)}))
    first = HistoryService(reader, now=now).get('SYN')
    clock[0] = NOW
    charts = HistoryService(reader, tmp_path, now=now)
    second = charts.get('SYN')
    assert first.prices == second.prices == (80., 97.) and len(calls) == 1
    assert first.fetched_at == second.fetched_at == second.source.retrieved == ORIGINAL.isoformat()
    assert second.attempted_at == NOW.isoformat()
    # A previous build may have recorded the local chart time instead.
    path = charts._path('SYN', '1Y')
    legacy = dict(asdict(second), fetched_at=NOW.isoformat())
    path.write_text(json.dumps(legacy))
    clock[0] = ORIGINAL + timedelta(hours=1)
    restarted = HistoryService(None, tmp_path, now=now)
    stale, due = restarted.cached('SYN')
    assert due and stale.status == 'stale' and stale.fetched_at == first.fetched_at
    assert json.loads(path.read_text()) == json.loads(json.dumps(legacy))
    assert restarted.get('SYN').status == 'stale'
    assert not restarted.cached('SYN')[1]


def test_prices_expire_from_delivery_and_failed_attempts_keep_their_own_cooldown(tmp_path):
    clock = [NOW]
    source = replace(SOURCE, retrieved=(NOW - timedelta(seconds=50)).isoformat())
    quote = Quote(5., 'EUR', NOW - timedelta(hours=1), source)
    prices = PriceService(SimpleNamespace(price=lambda _: quote), tmp_path / 'prices.json', now=lambda: clock[0])
    assert prices.price('SYN').status == 'fresh'
    clock[0] = datetime.fromisoformat(source.retrieved) + prices.ttl
    assert prices.cached('price:SYN')[1]
    prices.provider.price = None
    assert prices.price('SYN').status == 'cached fallback'
    assert not prices.cached('price:SYN')[1]


@pytest.mark.parametrize('which', ['risk', 'fundamentals', 'profile'])
def test_analysis_cache_does_not_renew_a_reused_read_or_extend_cooldown(tmp_path, which):
    clock = [NOW]
    calls = []

    def fetch(*args):
        calls.append(1)
        if len(calls) > 1:
            raise TimeoutError
        if which == 'risk':
            prices = pd.Series([7., 8.], index=pd.to_datetime(['2026-09-07', '2026-09-08']))
            return AdjustedHistory(prices, 'USD', 'fresh', source=replace(SOURCE, basis=Basis.ADJUSTED))
        info = SOURCE
        listing = None
        if which == 'profile':
            listing = ListingDetails(kind='equity', profile_retrieved=ORIGINAL.isoformat())
            info = replace(SOURCE, retrieved=NOW.isoformat())
        return Fundamentals('SYN', 'equity', {'pe': Metric(12., delivery='profile')}, source=info, listing=listing)

    service = RiskHistoryService if which == 'risk' else FundamentalsService
    provider = SimpleNamespace(fetch=fetch)
    reader = service(provider, tmp_path, now=lambda: clock[0])
    result = reader.get('SYN')
    assert result.status == 'fresh'
    assert result.fetched_at == ORIGINAL.isoformat()
    reader = service(provider, tmp_path, now=lambda: clock[0])
    assert reader.get('SYN').status == 'cached'
    clock[0] = ORIGINAL + timedelta(days=1)
    assert reader.get('SYN').status == 'stale'
    clock[0] += timedelta(minutes=14)
    assert reader.get('SYN').status == 'stale'
    assert calls == [1, 1]


@pytest.mark.parametrize('stale_reader', [True, False])
@pytest.mark.parametrize('repair', [False, True])
def test_rewound_clock_hides_a_quote_without_erasing_it_during_an_outage(tmp_path, stale_reader, repair):
    wall = NOW
    path = tmp_path / 'prices.json'

    def outage(_):
        raise OSError

    def reader(fetch=outage):
        return PriceService(SimpleNamespace(price=fetch), path, now=lambda: wall)

    other = reader()
    original = Quote(47., 'EUR', NOW)
    assert reader(lambda _: original).price('SYN').quote == original
    saved = path.read_bytes()
    wall -= timedelta(minutes=10)
    service = other if stale_reader else reader()
    assert service.cached('price:SYN')[0].quote is None
    assert service.price('SYN').quote is None
    assert path.read_bytes() == saved
    if repair:
        expected = Quote(46., 'EUR', wall)
        assert reader(lambda _: expected).price('SYN', refresh=True).quote == expected
    else:
        expected = original
    wall = NOW
    assert reader().price('SYN', refresh=True).quote == expected


@pytest.mark.parametrize('on_disk', [True, False])
@pytest.mark.parametrize('repair', [False, True])
def test_rewound_clock_hides_analytics_without_losing_a_saved_revision(tmp_path, on_disk, repair):
    wall = NOW
    cache = AnalyticsCache(tmp_path if on_disk else None, now=lambda: wall)

    def outage():
        raise OSError

    original = dict(quality='synthetic', value=42)
    cache.get('example', lambda: original, preserve_updates=True)
    if on_disk:
        path, = tmp_path.glob('*.json')
        saved = path.read_bytes()
    wall -= timedelta(minutes=10)
    assert cache.cached('example')[0].data is None
    assert cache.get('example', outage, preserve_updates=True).data is None
    if on_disk:
        assert path.read_bytes() == saved
        cache = AnalyticsCache(tmp_path, now=lambda: wall)
    if repair:
        expected = dict(quality='synthetic', value=41)
        assert cache.get('example', lambda: expected, refresh=True, preserve_updates=True).data == expected
    else:
        expected = original
    wall = NOW
    assert cache.get('example', outage, refresh=True, preserve_updates=True).data == expected


@pytest.mark.parametrize('wall_shift', [7200, -600])
def test_suspended_or_rewound_wall_clock_cannot_renew_or_overwrite_a_quote(tmp_path, wall_shift):
    from portfolio_app.market.prices import ListingPrices

    wall = NOW
    ticking = 0.
    calls = []

    def daily(request):
        calls.append(request)
        return DailyBars(pd.DataFrame({'Close': [90. + len(calls)]}, index=pd.to_datetime(['2026-09-08'])),
                         'USD', zone='UTC', instrument=request.instrument, basis=request.basis)

    gateway = Gateway(now=lambda: wall, clock=lambda: ticking)
    reader = Market(gateway=gateway, adapters={'alternate': SimpleNamespace(daily=daily)},
                    priorities={Capability.QUOTE: (Source('alternate', 'Synthetic exchange'),)})
    prices = PriceService(ListingPrices(market=reader), tmp_path / 'prices.json', now=lambda: wall)
    assert prices.price('SYN').quote.price == 91.
    ticking += 1
    wall += timedelta(seconds=wall_shift)
    assert prices.cached('price:SYN')[1]
    result = prices.price('SYN')
    if wall_shift > 0:
        assert result.status == 'fresh' and result.quote.price == 92.
        assert not prices.cached('price:SYN')[1]
    else:
        assert result.status == 'cached fallback' and result.quote.price == 91.
        assert not prices.cached('price:SYN')[1]
        for _ in range(3):
            assert prices.price('SYN', refresh=True).status == 'cached fallback'
        assert len(calls) == 1
        wall = NOW + timedelta(seconds=1)
        ticking += 601
        assert prices.price('SYN', refresh=True).quote.price == 92.
    assert len(calls) == 2
    assert prices.cached('price:SYN')[0].quote.source.retrieved == wall.isoformat()
