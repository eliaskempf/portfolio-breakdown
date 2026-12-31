"""Production-sized *invented* calendars exercise the document cache and its clock."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import Mock

import pytest

from portfolio_app.market import fixings
from portfolio_app.market.acquisition import Capability, Failure, Gateway, fresh_request
from portfolio_app.market.feeds import ECB_EXR, ECB_XML, Feeds, Policy

TODAY = date(2026, 1, 2)
NOW = datetime(2026, 1, 2, 18, tzinfo=timezone.utc)
DAY = TODAY.isoformat()
BEFORE = '2025-12-30'
RATE = Decimal('1.2345678901234567890123456789000')


def broad():
    first = date(1999, 1, 4)
    row = {code: Decimal(index + 1) for index, code in enumerate(sorted(fixings._EXR_CODES))}
    observations = {(first + timedelta(days=i)).isoformat(): row for i in range(6800)}
    observations[BEFORE] = {'USD': Decimal('2.300'), 'GBP': Decimal('1.00E-10')}
    observations[DAY] = {'USD': RATE, 'JPY': Decimal('1E+3')}
    return observations


def request(reader, year=2026, currency='USD'):
    return fixings.dated_fixings(currency, year, TODAY, [DAY if year == 2026 else BEFORE], feeds=reader)


@pytest.mark.parametrize('years', [(2025, 2026), (2026, 2025)])
@pytest.mark.parametrize('forced', [False, True])
def test_one_post_release_delivery_serves_both_years(monkeypatch, years, forced):
    xml = Mock(return_value=broad())
    monkeypatch.setattr(fixings, '_bulk_xml', xml)
    gateway = Gateway(now=lambda: NOW, entries=64, max_bytes=64 * 1024**2)
    reader = Feeds(gateway, {(Capability.FIXING, 'EUR'): Policy((ECB_XML,))})
    with fresh_request(forced):
        first, second, earlier, later = (request(reader, year) for year in (*years, 2025, 2026))
    assert xml.call_count == 1 and not first.cached and second.cached and earlier.cached and later.cached
    assert first.sequence == second.sequence == earlier.sequence == later.sequence
    assert later.require()[DAY]['USD'].as_tuple() == RATE.as_tuple()
    assert earlier.require()[BEFORE]['USD'].as_tuple() == Decimal('2.300').as_tuple()
    assert 0 < gateway._size < 6 * 1024**2


@pytest.mark.parametrize('forced', [False, True])
def test_simultaneous_years_after_cutoff_only_load_one_archive(monkeypatch, forced):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    start = Barrier(2, timeout=5)
    gateway = Gateway(now=lambda: NOW)
    registry = Feeds(gateway, {(Capability.FIXING, 'EUR'): Policy((ECB_XML,))})
    monkeypatch.setattr(fixings, 'public_feeds', lambda: registry)
    reader = fixings.FixingBatch() if forced else registry
    xml = Mock(return_value=broad())
    monkeypatch.setattr(fixings, '_bulk_xml', xml)

    def lookup(year):
        with fresh_request(forced):
            start.wait()
            return request(reader, year)

    with ThreadPoolExecutor(max_workers=2) as pool:
        old, new = pool.map(lookup, [2025, 2026])
    assert xml.call_count == 1 and old.sequence == new.sequence
    assert old.require()[BEFORE]['USD'] == Decimal('2.3') and new.require()[DAY]['USD'] == RATE


def test_post_release_archive_replaces_earlier_edition_for_subsequent_history(monkeypatch):
    clock = [fixings.fixing_release(TODAY) - timedelta(minutes=1)]
    xml = Mock(side_effect=[
        {BEFORE: {'USD': Decimal(2)}},
        {BEFORE: {'USD': Decimal(3)}, DAY: {'USD': RATE}},
    ])
    monkeypatch.setattr(fixings, '_bulk_xml', xml)
    gateway = Gateway(now=lambda: clock[0])
    reader = Feeds(gateway, {(Capability.FIXING, 'EUR'): Policy((ECB_XML,))})
    assert request(reader, 2025).require()[BEFORE]['USD'] == 2
    clock[0] += timedelta(minutes=10)
    assert request(reader, 2025).cached and xml.call_count == 1
    assert request(reader).require()[DAY]['USD'] == RATE
    revised = request(reader, 2025)
    assert revised.cached and revised.require()[BEFORE]['USD'] == 3
    assert xml.call_count == 2


@pytest.mark.parametrize('other', [{}, {BEFORE: {'GBP': Decimal(3)}}])
def test_unrelated_new_window_keeps_still_warm_prior_year_usable(monkeypatch, other):
    stamp = '2025-01-03'
    clock = [fixings.fixing_release(TODAY) - timedelta(minutes=1)]
    xml = Mock(side_effect=[
        {stamp: {'USD': Decimal(2)}},
        {DAY: {'USD': RATE}, **other},
    ])
    monkeypatch.setattr(fixings, '_bulk_xml', xml)
    gateway = Gateway(now=lambda: clock[0])
    reader = Feeds(gateway, {(Capability.FIXING, 'EUR'): Policy((ECB_XML,))})
    first = fixings.dated_fixings('USD', 2025, TODAY, [stamp], feeds=reader)
    clock[0] += timedelta(minutes=10)
    assert request(reader).require()[DAY]['USD'] == RATE
    old = fixings.dated_fixings('USD', 2025, TODAY, [stamp], feeds=reader)
    assert old.cached and old.require()[stamp]['USD'] == 2
    assert old.source.retrieved == first.source.retrieved and xml.call_count == 2


def test_partial_bulk_and_complete_mirror_reuse_separate_evidence(monkeypatch):
    complete = broad()
    incomplete = {stamp: row for stamp, row in complete.items() if stamp != DAY}
    xml, exr = Mock(return_value=incomplete), Mock(return_value=complete)
    monkeypatch.setattr(fixings, '_bulk_xml', xml)
    monkeypatch.setattr(fixings, 'ecb_exr', exr)
    gateway = Gateway(now=lambda: NOW, entries=64, max_bytes=64 * 1024**2)
    reader = Feeds(gateway, {(Capability.FIXING, 'EUR'): Policy((ECB_XML, ECB_EXR))})
    for code in ('USD', 'JPY', 'USD'):
        reply = request(reader, currency=code)
        assert reply.source.provider == ECB_EXR.id and reply.source.fallback == Failure.INCOMPLETE
        assert reply.require()[DAY][code].as_tuple() == complete[DAY][code].as_tuple()
        reply.require().clear()
    assert (xml.call_count, exr.call_count) == (1, 1)
    assert 0 < gateway._size < 12 * 1024**2


@pytest.mark.parametrize('wall,tick', [(3600, 0), (0, 3600), (-1, 0), (0, -1)])
def test_running_refresh_batch_expires_on_suspend_time_or_clock_reversal(monkeypatch, wall, tick):
    ticks = [123.]
    current = [NOW]
    xml = Mock(return_value={DAY: {'USD': RATE}})
    monkeypatch.setattr(fixings, '_bulk_xml', xml)
    gateway = Gateway(now=lambda: current[0], clock=lambda: ticks[0])
    registry = Feeds(gateway, {(Capability.FIXING, 'EUR'): Policy((ECB_XML,))})
    monkeypatch.setattr(fixings, 'public_feeds', lambda: registry)
    batch = fixings.FixingBatch()
    with fresh_request():
        assert request(batch).require()[DAY]['USD'] == RATE
        assert request(batch).cached and xml.call_count == 1
        ticks[0] += tick
        current[0] += timedelta(seconds=wall)
        later = request(batch)
    if wall < 0:
        assert xml.call_count == 1 and later.failures[-1].suppressed
        assert later.value is None and later.failures[-1].reason == Failure.CONFLICT
    else:
        assert xml.call_count == 2
        assert not later.cached and later.require()[DAY]['USD'] == RATE

def test_batch_joining_a_warm_document_cannot_restart_its_lifetime(monkeypatch):
    ticks = [123.]
    current = [NOW]
    xml = Mock(return_value={DAY: {'USD': RATE}})
    monkeypatch.setattr(fixings, '_bulk_xml', xml)
    gateway = Gateway(now=lambda: current[0], clock=lambda: ticks[0])
    registry = Feeds(gateway, {(Capability.FIXING, 'EUR'): Policy((ECB_XML,))})
    monkeypatch.setattr(fixings, 'public_feeds', lambda: registry)
    first = request(registry)
    ticks[0] += 3599
    current[0] += timedelta(seconds=3599)
    batch = fixings.FixingBatch()
    warm = request(batch)
    assert warm.sequence == first.sequence and warm.cached
    # The wall clock now lags. The original monotonic lifetime still expires.
    ticks[0] += 1
    later = request(batch)
    assert not later.cached and later.sequence > warm.sequence and xml.call_count == 2

@pytest.mark.parametrize('forced', [False, True])
def test_shared_outage_keeps_the_fourth_route_conditional_on_suppression(monkeypatch, forced):
    from portfolio_app.market.acquisition import Unavailable
    from portfolio_app.market.feeds import BUNDESBANK, FRANKFURTER
    calls = []

    def fail(route, currency=''):
        calls.append((route.id, currency))
        raise Unavailable(Failure.MISSING)

    def alternative(currency, *_):
        calls.append((FRANKFURTER.id, currency))
        return {DAY: {currency: RATE}}

    monkeypatch.setattr(fixings, '_bulk_xml', lambda: fail(ECB_XML))
    monkeypatch.setattr(fixings, 'ecb_exr', lambda *_: fail(ECB_EXR))
    monkeypatch.setattr(fixings, 'bundesbank', lambda currency, *_: fail(BUNDESBANK, currency))
    monkeypatch.setattr(fixings, 'frankfurter', alternative)
    gateway = Gateway(now=lambda: NOW)
    registry = Feeds(gateway, {(Capability.FIXING, 'EUR'): Policy((ECB_XML, ECB_EXR, BUNDESBANK, FRANKFURTER))})
    monkeypatch.setattr(fixings, 'public_feeds', lambda: registry)
    reader = fixings.FixingBatch() if forced else registry
    with fresh_request(forced):
        first = request(reader)
        assert first.value is None
        assert first.failures[-1].reason == Failure.BUDGET
        assert [f.suppressed for f in first.failures] == [False, False, False, True]
        assert calls == [(ECB_XML.id, ''), (ECB_EXR.id, ''), (BUNDESBANK.id, 'USD')]
        second = request(reader, currency='GBP')
        assert second.value == {DAY: {'GBP': RATE}}
        assert second.source.provider == FRANKFURTER.id and second.source.fallback == Failure.MISSING
        assert [f.suppressed for f in second.failures] == [True, True, False]
        assert [f.suppressed for f in first.failures] == [False, False, False, True]
        assert calls[3:] == [(BUNDESBANK.id, 'GBP'), (FRANKFURTER.id, 'GBP')]
        third = request(reader, currency='GBP')
        assert third.cached and third.require() == second.require()
        assert len(calls) == 5


def test_reused_primary_after_retry_does_not_spend_the_listing_budget(monkeypatch):
    from portfolio_app.market.acquisition import Unavailable
    from portfolio_app.market.feeds import BUNDESBANK, FRANKFURTER
    xml = Mock(side_effect=[Unavailable(Failure.TEMPORARY), {DAY: {'USD': RATE}}])
    monkeypatch.setattr(fixings, '_bulk_xml', xml)
    unavailable = Mock(side_effect=Unavailable(Failure.MISSING))
    monkeypatch.setattr(fixings, 'ecb_exr', unavailable)
    monkeypatch.setattr(fixings, 'bundesbank', unavailable)
    mirror = Mock(return_value={DAY: {'GBP': RATE}})
    monkeypatch.setattr(fixings, 'frankfurter', mirror)
    gateway = Gateway(now=lambda: NOW, pause=lambda _: None)
    policy = Policy((ECB_XML, ECB_EXR, BUNDESBANK, FRANKFURTER))
    registry = Feeds(gateway, {(Capability.FIXING, 'EUR'): policy})
    monkeypatch.setattr(fixings, 'public_feeds', lambda: registry)
    reader = fixings.FixingBatch()
    with fresh_request():
        first = fixings.dated_fixings('USD', 2026, TODAY, [DAY], feeds=reader, pin=ECB_XML.id)
        assert first.require()[DAY]['USD'] == RATE and xml.call_count == 2
        second = request(reader, currency='GBP')
    assert second.value == {DAY: {'GBP': RATE}}
    assert [f.suppressed for f in second.failures] == [True, True, False, False]
    assert unavailable.call_count == 2 and mirror.call_count == 1
    assert not first.failures[0].suppressed

def test_upgraded_queued_job_refreshes_an_inherited_batch_hit_once(monkeypatch, tmp_path):
    from threading import Event

    from portfolio_app.market.market_data import Refreshable, RequestCoordinator
    from portfolio_app.taxes.tax_evidence import market_download_batch

    clock = [NOW]
    xml = Mock(side_effect=[
        {DAY: {'USD': Decimal(2), 'GBP': Decimal(2)}},
        {DAY: {'USD': Decimal(3), 'GBP': Decimal(3)}},
    ])
    monkeypatch.setattr(fixings, '_bulk_xml', xml)
    gateway = Gateway(now=lambda: clock[0])
    registry = Feeds(gateway, {(Capability.FIXING, 'EUR'): Policy((ECB_XML,))})
    monkeypatch.setattr(fixings, 'public_feeds', lambda: registry)
    first = request(registry)
    clock[0] += timedelta(minutes=25)
    reader = market_download_batch(refresh=False).feeds
    jobs = RequestCoordinator(workers=1)
    warm, release = Event(), Event()
    reads = []

    def original(forced):
        reads.append((forced, request(reader)))
        warm.set()
        assert release.wait(5)

    def follow(forced):
        reads.append((forced, request(reader, currency='GBP')))

    try:
        assert jobs.request(tmp_path, 'first', Refreshable(original))
        assert warm.wait(5)
        for key in ('second', 'third'):
            assert jobs.request(tmp_path, key, Refreshable(follow))
            assert not jobs.request(tmp_path, key, Refreshable(follow, True))
    finally:
        release.set()
        jobs.close()
    assert [flag for flag, _ in reads] == [False, True, True]
    ordinary, refreshed, shared = (delivery for _, delivery in reads)
    assert ordinary.cached and ordinary.sequence == first.sequence
    assert refreshed.require()[DAY]['GBP'] == shared.require()[DAY]['GBP'] == 3
    assert not refreshed.cached and shared.cached
    assert refreshed.sequence == shared.sequence > first.sequence
    assert xml.call_count == 2
    assert request(reader).require()[DAY]['USD'] == 3

@pytest.mark.parametrize('expires_after', [4, 6])
def test_second_provider_rechecks_release_edition_after_waiting(monkeypatch, expires_after):
    from portfolio_app.market.acquisition import Unavailable

    clock = [fixings.fixing_release(TODAY) - timedelta(seconds=3590)]
    tick = [0.]
    stamp = '2025-01-03'
    rows = {stamp: {'USD': Decimal(2)}, DAY: {'USD': RATE}}
    exr = Mock(side_effect=[{stamp: rows[stamp]}, rows, rows])
    monkeypatch.setattr(fixings, 'ecb_exr', exr)

    def advance(seconds):
        tick[0] += seconds
        clock[0] += timedelta(seconds=seconds)

    def slow_primary():
        advance(expires_after)
        raise Unavailable(Failure.MISSING)

    monkeypatch.setattr(fixings, '_bulk_xml', slow_primary)
    gateway = Gateway(now=lambda: clock[0], clock=lambda: tick[0])
    reader = Feeds(gateway, {(Capability.FIXING, 'EUR'): Policy((ECB_XML, ECB_EXR))})
    # Seed five seconds of remaining lifetime just after the cutoff.
    first = fixings.dated_fixings('USD', 2025, TODAY, [stamp], feeds=reader, pin=ECB_EXR.id)
    assert first.require()[stamp]['USD'] == 2
    advance(3595)
    later = fixings.dated_fixings('USD', 2025, TODAY, [stamp], feeds=reader)
    assert later.require()[stamp]['USD'] == 2
    assert later.cached == (expires_after < 5)
    assert request(reader).require()[DAY]['USD'] == RATE
    assert exr.call_count == 2


@pytest.mark.parametrize('forced', [False, True])
def test_one_slow_publication_for_staggered_listings_until_an_explicit_upgrade(monkeypatch, forced):
    from portfolio_app.market.acquisition import wire_timeout
    from portfolio_app.market.feeds import BUNDESBANK

    clock = [0.]
    data = {DAY: {'USD': RATE, 'CAD': RATE}}
    sends = []

    def xml():
        limit = wire_timeout(20.)
        sends.append(limit)
        if len(sends) == 1:
            # Even a complete response that finishes beyond its deadline
            # is unavailable to this action.
            clock[0] += limit + .01
        return data

    monkeypatch.setattr(fixings, '_bulk_xml', xml)
    mirror = Mock(return_value=data)
    monkeypatch.setattr(fixings, 'ecb_exr', mirror)
    registry = Feeds(Gateway(now=lambda: NOW, clock=lambda: clock[0]),
                     {(Capability.FIXING, 'EUR'): Policy((ECB_XML, ECB_EXR, BUNDESBANK))})
    monkeypatch.setattr(fixings, 'public_feeds', lambda: registry)
    batch = fixings.FixingBatch()
    with fresh_request(forced):
        first = request(batch, currency='USD')
        second = request(batch, currency='CAD')
    assert first.source.provider == second.source.provider == ECB_EXR.id
    assert len(sends) == 1 and mirror.call_count == 1
    assert first.failures[0].reason == Failure.BUDGET and not first.failures[0].suppressed
    assert second.cached and second.failures[0].reason == Failure.BUDGET and second.failures[0].suppressed
    assert second.require()[DAY]['CAD'] == RATE
    # A user upgrade may challenge an ordinary overrun once. A separately
    # submitted tax action may also try even after a forced overrun.
    target = fixings.FixingBatch() if forced else batch
    with fresh_request():
        assert request(target).source.provider == ECB_XML.id
        assert request(target, currency='CAD').source.provider == ECB_XML.id
    assert request(target).source.provider == ECB_XML.id and len(sends) == 2


@pytest.mark.parametrize('forced', [False, True])
def test_wait_only_timeout_does_not_consume_a_fixing_batch_attempt(monkeypatch, forced):
    from portfolio_app.market.acquisition import Attempt, Result

    original = Feeds.read
    attempted = []

    def waiting(instance, *args, **kwargs):
        attempted.append(kwargs['pin'])
        if len(attempted) == 1:
            return Result(failures=(Attempt(ECB_XML.id, Failure.BUDGET, True),))
        return original(instance, *args, **kwargs)

    monkeypatch.setattr(Feeds, 'read', waiting)
    xml = Mock(return_value={DAY: {'USD': RATE}})
    monkeypatch.setattr(fixings, '_bulk_xml', xml)
    registry = Feeds(Gateway(now=lambda: NOW), {(Capability.FIXING, 'EUR'): Policy((ECB_XML,))})
    monkeypatch.setattr(fixings, 'public_feeds', lambda: registry)
    batch = fixings.FixingBatch()
    with fresh_request(forced):
        assert request(batch).failures == (Attempt(ECB_XML.id, Failure.BUDGET, True),)
        assert request(batch).require()[DAY]['USD'] == RATE
    assert xml.call_count == 1

def test_ordinary_sibling_can_join_an_upgrade_after_a_delivery_overrun(monkeypatch):
    from concurrent.futures import Future, ThreadPoolExecutor
    from threading import Event
    from portfolio_app.market.acquisition import Unavailable

    started, joined = Event(), Event()

    class ObservedFuture(Future):
        def result(self, timeout=None):
            if not self.done():
                joined.set()
            return super().result(timeout)

    def upgraded():
        started.set()
        assert joined.wait(4)
        return {DAY: {'USD': RATE, 'CAD': RATE}}

    sends = []
    def xml():
        sends.append('XML')
        if len(sends) == 1:
            raise Unavailable(Failure.BUDGET)
        return upgraded()

    monkeypatch.setattr(fixings, 'Future', ObservedFuture)
    monkeypatch.setattr(fixings, '_bulk_xml', xml)
    registry = Feeds(Gateway(now=lambda: NOW), {(Capability.FIXING, 'EUR'): Policy((ECB_XML,))})
    monkeypatch.setattr(fixings, 'public_feeds', lambda: registry)
    batch = fixings.FixingBatch()
    assert request(batch).failures[0].reason == Failure.BUDGET

    def force():
        with fresh_request():
            return request(batch)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(force)
        assert started.wait(4)
        cad = request(batch, currency='CAD')
        usd = future.result(5)
    assert cad.cached and not usd.cached and cad.sequence == usd.sequence
    assert cad.require()[DAY]['CAD'] == RATE and usd.require()[DAY]['USD'] == RATE
    assert len(sends) == 2
