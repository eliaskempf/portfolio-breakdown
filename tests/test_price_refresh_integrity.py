"""Overlapping synthetic price requests and supported legacy cache records."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
from threading import Event
from types import SimpleNamespace

import pytest

from portfolio_app.market.acquisition import Provenance
from portfolio_app.market.contracts import Basis
from portfolio_app.market.prices import PriceService, Quote


@pytest.mark.parametrize('kind, symbol', [('price', 'SYNTH'), ('fx', 'USD')])
def test_observation_can_age_while_receipt_stays_warm(tmp_path, now, kind, symbol):
    observed = now - timedelta(days=7)
    clock = [now]
    calls = []

    def fetch(key):
        calls.append(key)
        return Quote(1., 'EUR', observed)

    path = tmp_path / 'prices.json'
    service = PriceService(SimpleNamespace(**{kind: fetch}), path, now=lambda: clock[0])
    assert getattr(service, kind)(symbol).status == 'fresh'
    key = f'{kind}:{symbol}'
    reader = service.cached_reader()
    clock[0] += timedelta(seconds=1)
    for read in (reader, service.cached, PriceService(None, path, now=lambda: clock[0]).cached):
        result, due = read(key)
        assert not due and result.status == 'stale'
        assert not result.error and result.quote.observed_at == observed
    assert getattr(service, kind)(symbol).status == 'stale'
    assert calls == [symbol]
    observed = clock[0]
    assert getattr(service, kind)(symbol, refresh=True).status == 'fresh'
    assert calls == [symbol, symbol]


def test_old_final_nonblank_closes_are_visible_even_after_a_successful_download(tmp_path, now):
    import pandas as pd
    from portfolio_app.application import prepare_application
    from portfolio_app.market.acquisition import Coverage
    from portfolio_app.market.contracts import DailyBars
    from portfolio_app.market.prices import ListingPrices
    from portfolio_app.portfolio.holdings import parse_holdings

    calls = []
    old = now - timedelta(days=31)

    def daily(request):
        calls.append(request.basis)
        assert request.period == '5d'
        price, currency = (100., 'USD') if request.basis == Basis.CLOSE else (.8, 'EUR')
        source = Provenance('feed', 'Publisher', request.basis, now.isoformat(),
                            Coverage(old.date().isoformat(), currency))
        frame = pd.DataFrame({'Close': [price, float('nan')]}, index=[old, now])
        return DailyBars(frame, currency, source=source)

    holdings = parse_holdings(
        'id,name,ticker,shares,manual_price,manual_price_currency,manual_price_date,quantity_unit\n'
        'one,Invented share,SYNTH,1,,,,shares\n'
        'two,Invented manual,,1,100,USD,2026-01-02,shares\n')
    inputs = SimpleNamespace(snapshot=SimpleNamespace(holdings=holdings), allocation=None)
    path = tmp_path / 'prices.json'
    provider = ListingPrices(market=SimpleNamespace(daily=daily))
    for prices in (provider, None):
        result = prepare_application(inputs, PriceService(prices, path, now=lambda: now))
        assert result.valued.current_value_reporting.tolist() == [80., 80.]
        assert result.valued.price_status.tolist() == ['stale', 'manual']
        assert result.valued.fx_status.tolist() == ['stale', 'stale']
        assert result.status.stale_quotes == 2
        notes = result.status.problems.valuation_note
        assert notes.str.contains('stale price').tolist() == [True, False]
        assert notes.str.contains('stale exchange rate').all()
        assert not notes.str.contains('failed').any()
    assert calls == [Basis.CLOSE, Basis.FX]


def test_cross_rate_names_the_old_leg_without_changing_the_amount(now):
    from portfolio_app.market.fx import current_rate
    from portfolio_app.market.acquisition import Coverage

    def fx(code):
        observed = now - timedelta(days=30 if code == 'GBP' else 1)
        source = Provenance('feed', 'Publisher', Basis.FX, now.isoformat(),
                            Coverage(observed.date().isoformat(), 'EUR'))
        return Quote({'USD': .8, 'GBP': 1.25}[code], 'EUR', observed, source)

    prices = PriceService(SimpleNamespace(fx=fx), now=lambda: now)
    result = current_rate(prices, 'USD', 'GBP')
    assert result.quote.price == pytest.approx(.64)
    assert result.status == 'stale' and not result.error
    assert [leg.status for leg in result.quote.source.legs] == ['fresh', 'stale']


@pytest.mark.parametrize('bad', ['wrong currency', 'wrong source', 'future', 'invalid date', 'bool', 'empty', 'nonfinite'])
def test_invalid_legacy_fx_does_not_block_earlier_valid_observation(tmp_path, now, bad):
    path = tmp_path / 'prices.json'
    row = dict(price=1.1, currency='EUR', observed_at=now.isoformat())
    if bad == 'wrong currency':
        row['currency'] = 'USD'
    elif bad == 'wrong source':
        row['source'] = dict(provider='test', origin='Synthetic', basis=Basis.FX,
                             retrieved=now.isoformat(), coverage=dict(currency='USD'))
    elif bad == 'future':
        row['observed_at'] = (now + timedelta(days=1)).isoformat()
    elif bad == 'invalid date':
        row['observed_at'] = 'invalid'
    elif bad == 'empty':
        row.clear()
    else:
        row['price'] = True if bad == 'bool' else 'NaN'
    path.write_text(json.dumps({'fx:USD': dict(quote=row, attempted_at=now.isoformat())}))
    valid = Quote(.9, 'EUR', now - timedelta(days=3))
    service = PriceService(SimpleNamespace(fx=lambda _: valid), path, now=lambda: now)
    cached, due = service.cached('fx:USD')
    assert cached.quote is None and due
    assert service.fx('USD').quote == valid
    assert PriceService(None, path, now=lambda: now).fx('USD').quote == valid


def test_wrong_currency_refresh_never_publishes_invalid_fx(tmp_path, now):
    path = tmp_path / 'prices.json'
    provider = SimpleNamespace(fx=lambda _: Quote(.8, 'USD', now))
    service = PriceService(provider, path, now=lambda: now)
    assert service.fx('USD').quote is None
    assert PriceService(None, path, now=lambda: now).fx('USD').quote is None
    # A legitimate prior market close remains usable after a failed request.
    previous = Quote(.9, 'EUR', now - timedelta(days=4))
    provider.fx = lambda _: previous
    assert service.fx('USD', refresh=True).quote == previous
    provider.fx = lambda _: Quote(1.2, 'USD', now)
    assert service.fx('USD', refresh=True).status == 'cached fallback'
    assert PriceService(None, path, now=lambda: now).fx('USD').quote == previous


@pytest.mark.parametrize('independent', [False, True], ids=['shared-reader', 'independent-disk-writers'])
@pytest.mark.parametrize('delayed', ['older', 'failure', 'same session', 'wrong currency'])
def test_late_response_cannot_displace_newer_success(tmp_path, now, independent, delayed):
    path = tmp_path / 'prices.json'
    started, release = Event(), Event()
    day = now - timedelta(days=1)
    source = Provenance('test', 'Synthetic', Basis.CLOSE, now.isoformat())
    winner = Quote(120., 'USD', day, source)

    def price(_):
        if started.is_set():
            return winner
        started.set()
        assert release.wait(5)
        if delayed == 'failure':
            raise OSError('Synthetic outage')
        if delayed == 'same session':
            earlier = Provenance('test', 'Synthetic', Basis.CLOSE, now.isoformat(),
                                 started=(now - timedelta(minutes=5)).isoformat())
            return Quote(100., 'USD', day, earlier)
        if delayed == 'wrong currency':
            return Quote(100., 'GBP', now)
        return Quote(100., 'USD', day - timedelta(days=1))

    def reader():
        return PriceService(SimpleNamespace(price=price), path, now=lambda: now)

    first = reader()
    second = reader() if independent else first
    with ThreadPoolExecutor(max_workers=1) as pool:
        slow = pool.submit(first.price, 'TEST')
        try:
            assert started.wait(5)
            assert second.price('TEST', refresh=True).quote == winner
        finally:
            release.set()
        assert slow.result().quote == winner
    for service in (first, second, reader()):
        saved, due = service.cached('price:TEST')
        assert saved.quote == winner and not due
        assert saved.status == 'cached' and not saved.error


def test_detached_batch_keeps_external_fx_update_and_publishes_other_keys(tmp_path, now):
    path = tmp_path / 'prices.json'
    old_rate = Quote(.7, 'EUR', now - timedelta(days=2))
    new_rate = Quote(.8, 'EUR', now)
    position = Quote(30., 'EUR', now)
    pending = PriceService(SimpleNamespace(fx=lambda _: old_rate, price=lambda _: position), path, now=lambda: now)
    other = PriceService(SimpleNamespace(fx=lambda _: new_rate), path, now=lambda: now)
    pending.fx('USD', defer_save=True)
    pending.price('TEST', defer_save=True)
    publish = pending.take_cache_write()
    pinned = pending.cached_reader()
    other.fx('USD')
    publish()
    assert pinned('fx:USD')[0].quote == old_rate
    for service in (pending, PriceService(None, path, now=lambda: now)):
        assert service.cached_reader()('fx:USD')[0].quote == new_rate
        assert service.cached('price:TEST')[0].quote == position


def test_uncontested_same_date_correction_after_unpublished_update(tmp_path, now):
    path = tmp_path / 'prices.json'
    provider = SimpleNamespace(price=lambda _: Quote(10., 'USD', now))
    service = PriceService(provider, path, now=lambda: now)
    service.price('TEST')
    provider.price = lambda _: Quote(11., 'USD', now)
    service.price('TEST', refresh=True, defer_save=True)
    publish = service.take_cache_write()
    provider.price = lambda _: Quote(12., 'USD', now)
    service.price('TEST', refresh=True)
    publish()
    assert PriceService(None, path, now=lambda: now).price('TEST').quote.price == 12.


def test_fresher_observation_can_win_even_when_its_request_started_earlier(tmp_path, now):
    path = tmp_path / 'prices.json'
    old_rate = Quote(.7, 'EUR', now - timedelta(days=2))
    new_rate = Quote(.8, 'EUR', now)
    delayed = PriceService(SimpleNamespace(fx=lambda _: new_rate), path, now=lambda: now)
    delayed.fx('USD', defer_save=True)
    publish = delayed.take_cache_write()
    PriceService(SimpleNamespace(fx=lambda _: old_rate), path, now=lambda: now).fx('USD')
    publish()
    assert PriceService(None, path, now=lambda: now).fx('USD').quote == new_rate


@pytest.mark.parametrize('kind', ['price', 'fx'])
@pytest.mark.parametrize('variant', [
    'publisher', 'delivery', 'earlier', 'venue', 'zone', 'basis', 'unit', 'lost-source',
    'eligible-newer-day', 'eligible-revision', 'eligible-agreement',
])
def test_refresh_checks_prior_quote_after_restart(tmp_path, now, kind, variant):
    from dataclasses import replace
    from portfolio_app.market.acquisition import Coverage

    path = tmp_path / 'prices.json'
    symbol = 'SYN' if kind == 'price' else 'USD'
    source = Provenance('feed', 'Publisher', Basis.CLOSE if kind == 'price' else Basis.FX, now.isoformat(),
                        Coverage(currency='EUR', venue='EXM', zone='UTC'),
                        started=(now - timedelta(minutes=5)).isoformat())
    prior = Quote(100., 'EUR', now - timedelta(days=1), source)

    def publish(quote):
        reader = PriceService(SimpleNamespace(**{kind: lambda _: quote}), path, now=lambda: now)
        return getattr(reader, kind)(symbol, refresh=True)

    assert publish(prior).quote == prior
    candidate = replace(source, started=now.isoformat())
    if variant in {'publisher', 'eligible-newer-day', 'eligible-agreement'}:
        candidate = replace(candidate, origin='Independent')
    elif variant == 'delivery':
        candidate = replace(candidate, provider='mirror')
    elif variant == 'earlier':
        candidate = replace(candidate, started=(now - timedelta(minutes=6)).isoformat())
    elif variant == 'basis':
        candidate = replace(candidate, basis='a different observation')
    elif variant in {'venue', 'zone', 'unit'}:
        field = 'currency' if variant == 'unit' else variant
        candidate = replace(candidate, coverage=replace(candidate.coverage, **{field: 'USD'}))
    elif variant == 'lost-source':
        candidate = None
    incoming = Quote(100. if variant == 'eligible-agreement' else 65., 'EUR',
                     now if variant == 'eligible-newer-day' else prior.observed_at, candidate)
    result = publish(incoming)
    accept = variant.startswith('eligible')
    assert result.quote == (incoming if accept else prior)
    assert result.status == ('fresh' if accept else 'cached fallback')
    assert getattr(PriceService(None, path, now=lambda: now), kind)(symbol).quote == result.quote


def test_independent_detached_writer_cannot_undo_a_same_day_quote(tmp_path, now):
    from dataclasses import replace

    path = tmp_path / 'prices.json'
    source = Provenance('first', 'Publisher', Basis.CLOSE, now.isoformat(),
                        started=(now - timedelta(minutes=1)).isoformat())
    prior = Quote(100., 'EUR', now, source)
    other = Quote(80., 'EUR', now, replace(source, provider='second', started=now.isoformat()))
    pending = PriceService(SimpleNamespace(price=lambda _: other), path, now=lambda: now)
    pending.price('SYN', defer_save=True)
    save = pending.take_cache_write()
    PriceService(SimpleNamespace(price=lambda _: prior), path, now=lambda: now).price('SYN')
    save()
    assert pending.price('SYN').quote == prior
    assert PriceService(None, path, now=lambda: now).price('SYN').quote == prior


@pytest.mark.parametrize('kind', ['fx', 'price'])
@pytest.mark.parametrize('mirror', [False, True])
@pytest.mark.parametrize('legacy', [False, True])
def test_late_agreement_cannot_authorize_an_intervening_correction(tmp_path, now, kind, mirror, legacy):
    path = tmp_path / 'prices.json'
    symbol = 'USD' if kind == 'fx' else 'SYN'
    basis = Basis.FX if kind == 'fx' else Basis.CLOSE
    observed = now - timedelta(days=1)

    def publish(price, age, *, provider='first', legacy=False, on=observed):
        started = (now - timedelta(minutes=age)).isoformat()
        source = Provenance(provider, 'Synthetic feed', basis, started if legacy else now.isoformat(),
                            started='' if legacy else started)
        quote = Quote(price, 'EUR', on, source)
        reader = PriceService(SimpleNamespace(**{kind: lambda _: quote}), path, now=lambda: now)
        return getattr(reader, kind)(symbol, refresh=True)

    original = publish(2., 10, legacy=legacy)
    late = publish(2., 30, provider='mirror' if mirror else 'first')
    assert late.status == 'cached fallback' and late.quote == original.quote
    assert publish(1., 20).quote == original.quote
    revised = publish(1., 5)
    assert revised.status == 'fresh' and revised.quote.price == 1.
    # A genuinely later session is a new observation, even if it was requested first.
    later = publish(3., 25, on=now)
    assert later.status == 'fresh' and later.quote.price == 3.


@pytest.mark.parametrize('kind', ['fx', 'price'])
def test_newer_identical_confirmation_advances_the_daily_correction_cutoff(tmp_path, now, kind):
    path = tmp_path / 'prices.json'
    symbol = 'USD' if kind == 'fx' else 'SYN'

    def publish(price, age):
        source = Provenance('feed', 'Synthetic feed', Basis.FX if kind == 'fx' else Basis.CLOSE, now.isoformat(),
                            started=(now - timedelta(minutes=age)).isoformat())
        quote = Quote(price, 'EUR', now - timedelta(days=1), source)
        reader = PriceService(SimpleNamespace(**{kind: lambda _: quote}), path, now=lambda: now)
        return getattr(reader, kind)(symbol, refresh=True)

    first = publish(2., 30)
    second = publish(2., 10)
    assert second.status == 'fresh' and second.quote.source != first.quote.source
    assert publish(1., 20).quote == second.quote
