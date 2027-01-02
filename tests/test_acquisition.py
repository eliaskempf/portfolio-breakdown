"""Cross-provider faults, retention, privacy and budgets. No network."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
from urllib.error import HTTPError

import pytest

from portfolio_app.market.acquisition import (
    Admission, Capability, Coverage, Failure, Gateway, Request, Route, Source, Unavailable,
    fresh_request, reject_response, retry_after, wire_timeout,
)

START = datetime(2026, 2, 1, tzinfo=timezone.utc)
ONE = Source('public-one', 'primary')
TWO = Source('public-two', 'secondary')
OTHER = Source('other-route', 'primary', 'public-one')
QUERY = Request(Capability.FIXING, ('EUR', 'GBP'), 'published reference')


class Clock:
    elapsed = 0

    def now(self):
        return START + timedelta(seconds=self.elapsed)

    def advance(self, seconds):
        self.elapsed += seconds

    def gateway(self, **kw):
        return Gateway(clock=lambda: self.elapsed, now=self.now, pause=self.advance, **kw)


def validate(value):
    if value <= 0:
        raise Unavailable(Failure.CONFLICT)
    return Coverage('2026-01-30', 'GBP', complete=True)


def get(gateway, *routes, request=QUERY, ttl=600, **options):
    return gateway.acquire(request, routes, validate=validate, ttl=ttl, size=lambda _: 8, **options)


@pytest.mark.parametrize('before_send,reason', [
    ('busy', Failure.BUSY), ('exhausted', Failure.BUDGET), ('queued', Failure.BUDGET),
])
def test_interval_starts_only_after_admission(monkeypatch, before_send, reason):
    clock = Clock()
    pool = Admission(capacity=0 if before_send == 'busy' else 1)
    pool.limit(ONE.scope, 1, 86400)
    gateway = clock.gateway(admission=pool)
    calls = []
    route = Route(ONE, lambda: calls.append(1) or 3, minimum_interval=86400)
    enter = pool.enter

    def queued(*args):
        admitted = enter(*args)
        clock.advance(1)
        return admitted

    if before_send == 'queued':
        monkeypatch.setattr(pool, 'enter', queued)
    blocked = get(gateway, route, timeout=.1, wire_limit=0 if before_send == 'exhausted' else 1)
    assert blocked.value is None and blocked.failures[-1].reason == reason
    assert blocked.failures[-1].suppressed and not calls
    pool.capacity = 1
    monkeypatch.setattr(pool, 'enter', enter)
    assert get(gateway, route).require() == 3
    assert get(gateway, route, refresh=True).cached
    assert calls == [1]


def test_validate_before_cache_fallback_is_whole_and_pinned_means_pinned():
    calls = []
    clock = Clock()
    gateway = clock.gateway()
    routes = Route(ONE, lambda: calls.append(1) or -1), Route(TWO, lambda: calls.append(2) or 3)
    result = get(gateway, *routes)
    assert result.require() == 3
    assert result.source.provider == TWO.id and result.source.origin == 'secondary'
    assert result.source.coverage.observed == '2026-01-30'
    assert result.source.coverage.complete and result.source.retrieved == START.isoformat()
    assert result.source.basis == QUERY.basis and result.source.fallback == Failure.CONFLICT
    assert get(gateway, *routes).cached
    assert calls == [1, 2]
    pinned = Request(QUERY.capability, QUERY.key, QUERY.basis, pin=ONE.id)
    assert get(gateway, *routes, request=pinned).value is None
    assert calls == [1, 2]  # A pin cannot bypass the failed route's cooldown.
    assert get(gateway, *routes, request=Request(QUERY.capability, QUERY.key, pin='none')).value is None
    clock.advance(61)
    assert get(gateway, Route(ONE, lambda: 4), routes[1]).require() == 4


def test_only_transient_errors_retry_and_total_attempts_are_bounded():
    clock = Clock()
    gateway = clock.gateway()
    calls = []

    def fail():
        calls.append(1)
        raise TimeoutError('secret token and an entire response body')

    result = get(gateway, Route(ONE, fail), Route(TWO, fail), Route(Source('third', 'third'), fail))
    assert len(calls) == 3 and clock.elapsed == 0
    assert [attempt.provider for attempt in result.failures] == [ONE.id, TWO.id, 'third']
    with pytest.raises(Unavailable) as error:
        result.require()
    assert 'secret' not in str(error.value) + repr(result) + repr(gateway.counts())
    assert 'GBP' not in repr(QUERY) + repr(gateway.counts())
    assert get(gateway, Route(ONE, fail), refresh=True).failures[0].suppressed
    assert len(calls) == 3


def test_retry_once_when_it_still_leaves_room_for_the_backup():
    clock = Clock()
    gateway = clock.gateway()

    def fail():
        raise TimeoutError

    result = get(gateway, Route(ONE, fail), Route(TWO, lambda: 4))
    assert result.require() == 4 and .05 < clock.elapsed < .17
    assert [attempt.provider for attempt in result.failures] == [ONE.id, ONE.id]


def test_authoritative_correction_can_retire_a_conflicting_cached_mirror():
    gateway = Clock().gateway()
    assert get(gateway, Route(TWO, lambda: 3)).require() == 3
    correct = get(gateway, Route(ONE, lambda: 4),
                  compare=lambda source, value, key, saved: source == ONE and saved.value != value)
    assert correct.require() == 4
    assert get(gateway, Route(TWO, lambda: None)).value is None


@pytest.mark.parametrize('status,reason', [
    (404, Failure.MISSING), (403, Failure.DENIED), (401, Failure.DENIED),
    (429, Failure.LIMITED), (503, Failure.TEMPORARY), (400, Failure.INVALID),
])
def test_untrusted_http_error_messages_do_not_escape_or_retry_on_server_delays(status, reason):
    calls = []
    gateway = Clock().gateway()

    def fail():
        calls.append(1)
        raise HTTPError('https://example.invalid/?password=secret', status, 'secret', {'Retry-After': '1500'}, None)

    result = get(gateway, Route(ONE, fail))
    assert len(calls) == 1 and result.failures[0].reason == reason
    assert 'secret' not in repr(result)
    with pytest.raises(Unavailable) as error:
        result.require()
    assert 'secret' not in str(error.value)


def test_hard_stops_are_global_within_a_quota_realm_and_expiry_uses_server_clock():
    clock = Clock()
    quota = Admission()
    first, second = [clock.gateway(admission=quota) for _ in range(2)]
    delayed = 'Sun, 01 Feb 2026 02:00:00 GMT'
    assert retry_after(delayed, clock.now()) == 7200
    assert retry_after('invalid', clock.now()) == 0

    def fail():
        raise HTTPError('https://example.invalid', 429, '', {'Retry-After': delayed}, None)

    assert get(first, Route(ONE, fail)).value is None
    clock.advance(7199)
    with fresh_request():
        assert get(second, Route(OTHER, lambda: 5), request=Request(Capability.METAL, 'XAU')).value is None
        assert get(second, Route(TWO, lambda: 7)).require() == 7
    clock.advance(1)
    assert get(second, Route(OTHER, lambda: 5)).require() == 5
    assert get(first, Route(ONE, lambda: reject_response(401))).value is None
    clock.advance(86400)
    assert get(second, Route(OTHER, lambda: 9), refresh=True).value is None
    assert get(clock.gateway(), Route(ONE, lambda: 8)).require() == 8


def test_hidden_sdk_retry_after_is_sticky_even_if_swallowed_and_fallback_has_its_own_host():
    gateway = Clock().gateway()

    def hidden():
        try:
            reject_response(429, {'Retry-After': '1000'})
        except Unavailable:
            pass
        with pytest.raises(Unavailable):
            wire_timeout(2)
        return 2

    assert get(gateway, Route(ONE, hidden), Route(TWO, lambda: 9)).require() == 9
    assert get(gateway, Route(ONE, lambda: 2), refresh=True).value is None


def test_attempt_deadline_includes_preflights_and_redirects():
    clock = Clock()
    gateway = clock.gateway()
    seen = []

    def slow():
        seen.append(wire_timeout(30))
        clock.advance(1)
        seen.append(wire_timeout(30))
        wire_timeout(30)
        return 1

    result = get(gateway, Route(ONE, slow), timeout=5, wire_limit=2)
    assert result.value is None and result.failures[-1].reason == Failure.BUDGET
    assert seen == [5, 4]
    assert wire_timeout(60) == 60


def test_failed_refresh_never_confirms_or_extends_stale_evidence():
    clock = Clock()
    gateway = clock.gateway()
    initial = get(gateway, Route(ONE, lambda: 3), ttl=10, stale=30)
    clock.advance(11)
    result = get(gateway, Route(ONE, lambda: None), ttl=10, stale=30)
    assert result.value == 3 and result.cached and result.stale and result.source == initial.source
    with pytest.raises(Unavailable):
        result.require()
    clock.advance(30)
    assert get(gateway, Route(ONE, lambda: 9), ttl=10, stale=30).value is None


def test_cache_is_bounded_and_isolated():
    gateway = Clock().gateway(entries=5, max_bytes=16)
    calls = []
    route = Route(ONE, lambda: calls.append(1) or 2)
    for symbol in 'AABBCCBA':
        get(gateway, route, request=Request(Capability.STATISTICS, symbol))
    assert len(calls) == 4
    get(Clock().gateway(), route, request=Request(Capability.STATISTICS, 'A'))
    assert len(calls) == 5
    with pytest.raises(ValueError):
        get(gateway, route, request=Request(Capability.ACCOUNT, ''))
    assert len(calls) == 5


def test_pressure_is_bounded_and_local_rate_caps_apply_to_different_requests():
    clock = Clock()
    quota = Admission()
    quota.limit(ONE.id, 2, 10)
    gateway = clock.gateway(admission=quota)
    route = Route(ONE, lambda: 1)
    for _ in range(2):
        assert get(gateway, route, refresh=True).require() == 1
    result = get(gateway, route, request=Request(Capability.DETAILS, 'another'))
    assert result.value is None and result.failures[0].reason == Failure.LIMITED
    clock.advance(10)
    assert get(gateway, route, refresh=True).require() == 1


def test_concurrent_misses_join_in_place_without_other_workers_or_shared_mutation():
    gateway = Gateway()
    started = Event()
    release = Event()
    calls = []

    def load():
        calls.append(1)
        started.set()
        assert release.wait(5)
        return [1]

    def read():
        return gateway.acquire(QUERY, (Route(ONE, load),), ttl=20, validate=lambda _: Coverage(),
                               size=lambda _: 4, copy=list).require()

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(read) for _ in range(8)]
        assert started.wait(5)
        release.set()
        results = [f.result(timeout=5) for f in futures]
    results[0].append(99)
    assert all(value == [1] for value in results[1:])
    assert read() == [1] and calls == [1]


def test_long_and_short_rate_windows_are_cumulative():
    clock = Clock()
    gateway = clock.gateway()
    gateway.admission.limit(ONE.id, 1, 10)
    gateway.admission.limit(ONE.id, 2, 60)
    route = Route(ONE, lambda: 1)
    for _ in range(2):
        assert get(gateway, route, refresh=True).require() == 1
        assert get(gateway, route, refresh=True).value is None
        clock.advance(10)
    assert get(gateway, route, refresh=True).value is None
    clock.advance(40)
    assert get(gateway, route, refresh=True).require() == 1


def test_nested_required_failure_charges_the_denied_host_only():
    clock = Clock()
    gateway = clock.gateway()

    def composite():
        return get(gateway, Route(TWO, lambda: reject_response(403))).require()

    assert get(gateway, Route(ONE, composite)).value is None
    assert gateway.admission.blocked(ONE.scope, clock.elapsed) is None
    assert gateway.admission.blocked(TWO.scope, clock.elapsed) == Failure.DENIED


def test_force_does_not_join_an_ordinary_request_that_can_still_use_cached_fallback():
    gateway = Gateway()
    started, release = Event(), Event()

    def delayed():
        started.set()
        assert release.wait(5)
        return -1

    def secondary():
        return 2

    assert get(gateway, Route(TWO, secondary)).require() == 2
    with ThreadPoolExecutor(max_workers=1) as pool:
        normal = pool.submit(get, gateway, Route(ONE, delayed), Route(TWO, secondary))
        try:
            assert started.wait(5)
            forced = get(gateway, Route(ONE, lambda: -1), Route(TWO, lambda: 3), refresh=True, timeout=.5)
        finally:
            release.set()
        assert forced.require() == 3 and not forced.cached
        assert normal.result(timeout=5).require() == 3


@pytest.mark.parametrize('outcome', [1, -1])
def test_slow_load_using_nested_cache_cannot_replace_or_cool_down_newer_success(outcome):
    gateway = Gateway()
    started, release = Event(), Event()

    def load():
        started.set()
        assert release.wait(5)
        return outcome

    old, new = Route(ONE, load, reuses_inputs=True), Route(ONE, lambda: 2, reuses_inputs=True)
    with ThreadPoolExecutor(max_workers=1) as pool:
        ordinary = pool.submit(get, gateway, old)
        try:
            assert started.wait(5)
            forced = get(gateway, new, refresh=True, timeout=.5)
        finally:
            release.set()
        assert forced.require() == 2 and not forced.cached
        assert ordinary.result(timeout=5).value is None
    retained = get(gateway, old)
    assert retained.cached and retained.require() == 2


@pytest.mark.parametrize('count', [2, 3])
def test_slow_primary_leaves_an_attempt_and_deadline_for_each_alternate(count):
    clock = Clock()
    gateway = clock.gateway()
    calls = []

    def delayed():
        available = wire_timeout(60)
        calls.append(available)
        clock.advance(available)
        raise TimeoutError

    def available():
        calls.append(wire_timeout(60))
        clock.advance(1.)
        return 2

    options = [Route(ONE, delayed)]
    if count == 3:
        options.append(Route(Source('third', 'third'), delayed))
    result = get(gateway, *options, Route(TWO, available), timeout=24)
    assert result.require() == 2 and result.source.fallback == Failure.TEMPORARY
    assert calls == [24/count] * count
    assert clock.elapsed < 24


def test_nested_metadata_cannot_exhaust_alternate_send_reservation():
    clock = Clock()
    gateway = clock.gateway()
    calls = []
    def lookup():
        calls.append(wire_timeout(30))
        wire_timeout(30)
        pytest.fail('A nested request used the reserved wire operation')

    def main():
        return get(gateway, Route(OTHER, lookup), request=Request(Capability.DETAILS, 'KEY')).require()

    def alternate():
        calls.append(wire_timeout(30))
        return 2

    result = get(gateway, Route(ONE, main), Route(TWO, alternate), timeout=24, wire_limit=2)
    assert result.require() == 2 and calls == [12, 24]


def test_slow_bulk_fixing_cannot_take_the_mirror_deadline():
    from portfolio_app.market.feeds import Feeds, Policy
    clock = Clock()
    calls = []

    def delayed():
        allowed = wire_timeout(50)
        calls.append(allowed)
        clock.advance(allowed)
        raise TimeoutError

    def available():
        calls.append(wire_timeout(50))
        return 2

    feeds = Feeds(clock.gateway(), {(Capability.FIXING, 'EUR'): Policy((ONE, TWO))})
    result = feeds.select(Capability.FIXING, 'EUR', 'invented', {ONE: ('bulk', delayed), TWO: ('USD', available)},
                          validate=validate, ttl=10, timeout=50, size=lambda _: 8,
                          select=lambda _, doc: (doc.value, doc.source.coverage))
    assert result.require() == 2 and result.source.provider == TWO.id
    assert calls == [25, 25] and clock.elapsed == 25


@pytest.mark.parametrize('seconds', [-10, 601])
def test_a_wall_clock_jump_also_invalidates_wide_projections(seconds):
    clock = Clock()
    gateway = Gateway(now=clock.now, clock=lambda: 1.)
    assert get(gateway, Route(ONE, lambda: 1)).require() == 1
    clock.advance(seconds)
    narrow = Request(Capability.FIXING, ('EUR', 'GBP', 'year'), QUERY.basis)
    current = get(gateway, Route(ONE, lambda: 2), request=narrow, project=lambda _, value: value)
    assert current.require() == 2 and not current.cached


@pytest.mark.parametrize('seconds', [-10, 601])
def test_wall_clock_can_invalidate_an_in_progress_projection(seconds):
    clock = Clock()
    gateway = Gateway(now=clock.now, clock=lambda: 1.)
    get(gateway, Route(ONE, lambda: 1))
    narrow = Request(Capability.FIXING, ('EUR', 'GBP', 'year'), QUERY.basis)
    current = get(gateway, Route(ONE, lambda: 2), request=narrow,
                  project=lambda _, value: clock.advance(seconds) or value)
    assert current.require() == 2 and not current.cached


def test_clock_rewound_during_delivery_cannot_issue_inverted_provenance():
    clock = Clock()
    gateway = Gateway(now=clock.now, clock=lambda: 1.)
    result = get(gateway, Route(ONE, lambda: clock.advance(-10) or 1))
    assert result.value is None and result.failures[-1].reason == Failure.CONFLICT
    assert get(gateway, Route(ONE, pytest.fail)).failures[-1].suppressed


def test_forced_reads_share_only_the_same_verified_unexpired_entry():
    clock = Clock()
    gateway = clock.gateway(entries=1)
    calls = []

    def read(request=QUERY):
        return get(gateway, Route(ONE, lambda: calls.append(request) or len(calls)), request=request)

    other = Request(Capability.FIXING, ('EUR', 'JPY'), QUERY.basis)
    assert read().require() == 1
    with fresh_request():
        assert read().require() == 2
        assert read().cached and read().require() == 2
        clock.advance(601)
        assert read().require() == 3
        assert read(other).require() == 4
        assert read().require() == 5
    with fresh_request():
        assert read().require() == 6
        assert read().cached
    assert len(calls) == 6


def test_separate_forced_passes_can_reuse_the_same_coalesced_delivery(monkeypatch):
    gateway = Gateway()
    started, joined = Event(), Event()
    calls = []
    record = gateway._record

    def track(capability, provider, event):
        if event == 'coalesced':
            joined.set()
        record(capability, provider, event)

    def load():
        calls.append(1)
        started.set()
        assert joined.wait(4)
        return len(calls)

    def refresh():
        with fresh_request():
            first = get(gateway, Route(ONE, load))
            again = get(gateway, Route(ONE, load))
            return first.require(), again.require(), again.cached

    monkeypatch.setattr(gateway, '_record', track)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(refresh)
        assert started.wait(4)
        other = pool.submit(refresh)
        assert first.result() == other.result() == (1, 1, True)
    assert calls == [1]

@pytest.mark.parametrize('success', [False, True])
def test_coalesced_publication_does_not_repeat_the_owners_attempts(monkeypatch, success):
    gateway = Gateway(pause=lambda _: None)
    started, joined = Event(), Event()
    record = gateway._record
    calls = []

    def track(capability, provider, event):
        if event == 'coalesced':
            joined.set()
        record(capability, provider, event)

    def load():
        calls.append(1)
        if len(calls) == 1:
            started.set()
            assert joined.wait(4)
            raise Unavailable(Failure.TEMPORARY)
        if not success:
            raise Unavailable(Failure.MISSING)
        return 2

    monkeypatch.setattr(gateway, '_record', track)
    with ThreadPoolExecutor(max_workers=2) as pool:
        owner = pool.submit(get, gateway, Route(ONE, load))
        assert started.wait(4)
        follower = get(gateway, Route(ONE, load))
        first = owner.result(timeout=5)
    assert len(calls) == 2
    assert follower.value == first.value
    assert follower.source == first.source and follower.receipt == first.receipt
    assert follower.failures and all(f.suppressed for f in follower.failures)
    assert not any(f.suppressed for f in first.failures)
    assert [(f.provider, f.reason) for f in follower.failures] == [(f.provider, f.reason) for f in first.failures]
    assert not success or follower.cached


@pytest.mark.parametrize('wall,ticks,ttl,stale,failed,expected', [
    (600, 0, 600, 0, False, Failure.BUDGET),  # Suspend with a paused monotonic timer.
    (0, 600, 600, 0, False, Failure.BUDGET),
    (-1, 0, 600, 0, False, Failure.CONFLICT),
    (0, -1, 600, 0, False, Failure.CONFLICT),
    (600, 0, 600, 60, False, Failure.BUDGET),  # No stale result without a refresh failure.
    (659, 659, 600, 60, True, None),
    (660, 0, 600, 60, True, Failure.BUDGET),
    (599, 599, 600, 0, False, None),
    (1, 1, 0, 0, False, None),  # Live-only coalescing has no cache lifetime.
    (61, 0, 0, 0, False, Failure.BUDGET),
])
def test_joined_delivery_expires_while_its_reader_is_suspended(monkeypatch, wall, ticks, ttl, stale, failed, expected):
    from portfolio_app.market import acquisition

    started, joined = Event(), Event()
    clock = Clock()
    elapsed = 0

    class DelayedReader(acquisition.Future):
        def result(self, timeout=None):
            nonlocal elapsed
            joined.set()
            result = super().result(timeout)
            clock.advance(wall)
            elapsed += ticks
            return result

    def load():
        started.set()
        assert joined.wait(4)
        if failed:
            raise Unavailable(Failure.MISSING)
        return 2

    monkeypatch.setattr(acquisition, 'Future', DelayedReader)
    gateway = Gateway(clock=lambda: elapsed, now=clock.now)
    if failed:
        assert get(gateway, Route(ONE, lambda: 2), ttl=ttl, stale=stale).require() == 2
    with ThreadPoolExecutor(max_workers=1) as pool:
        owner = pool.submit(get, gateway, Route(ONE, load), ttl=ttl, stale=stale, refresh=failed)
        assert started.wait(4)
        follower = get(gateway, Route(ONE, load), ttl=ttl, stale=stale, refresh=failed)
        answer = owner.result(timeout=5)
        assert answer.value == 2 and answer.stale is failed
    if expected:
        assert follower.value is None and follower.failures[-1].reason == expected
        assert follower.failures[-1].suppressed
    else:
        assert follower.value == 2 and follower.cached and follower.stale is failed
