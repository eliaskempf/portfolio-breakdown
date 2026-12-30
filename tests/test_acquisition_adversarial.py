"""Synthetic adversarial cases for shared acquisition across features."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from portfolio_app.market.acquisition import (
    Admission, Capability, Coverage, Failure, Gateway, Request, Route, Source,
    Unavailable, reject_response, wire_timeout,
)


PRIMARY = Source('primary', 'issuer', 'feed')
ALTERNATE = Source('alternate', 'exchange', 'backup')
BRIEF = Request(Capability.DAILY, ('INVENTED', '1M'))
BROAD = Request(Capability.DAILY, ('INVENTED', '1Y'))


class Clock:
    now = 0.

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


@pytest.fixture
def gateway():
    clock = Clock()
    return Gateway(clock=clock, pause=clock.advance)


def bars(gateway, request, load, *, validate=lambda _: Coverage(), ttl=5, **kwargs):
    return gateway.acquire(request, [Route(PRIMARY, load)], ttl=ttl,
                           validate=validate, size=len, **kwargs)


def unexpected():
    pytest.fail('Unexpected provider request')


def test_last_wire_timeout_leaves_cooldown_without_a_futile_retry(gateway):
    def timeout():
        wire_timeout(1.)
        raise TimeoutError

    first = bars(gateway, BRIEF, timeout, wire_limit=1)
    assert first.failures[0].reason == Failure.TEMPORARY
    result = bars(gateway, BRIEF, unexpected, refresh=True)
    assert result.failures[0].suppressed and result.failures[0].reason == Failure.TEMPORARY
    assert gateway.clock() == 0


def test_lowercase_retry_after_blocks_other_workspaces_using_the_same_host(gateway):
    def limited():
        reject_response(429, {'retry-after': '300'})

    assert bars(gateway, BRIEF, limited).failures[0].reason == Failure.LIMITED
    gateway.clock.advance(299)
    other = Gateway(admission=gateway.admission, clock=gateway.clock)
    result = other.acquire(BROAD, [Route(Source('other', 'issuer', 'feed'), unexpected),
                                   Route(ALTERNATE, lambda: (5, 6))],
                           validate=lambda _: Coverage(), ttl=0)
    assert result.require() == (5, 6)
    assert result.failures[0].suppressed and result.source.fallback == Failure.LIMITED


@pytest.mark.parametrize('wire_limit', [3, 5])
def test_redirects_and_preflights_count_against_the_rolling_host_limit(gateway, wire_limit):
    gateway.admission.limit('feed', 2, 10)
    calls = []

    def multi_request():
        for _ in range(3):
            wire_timeout(1.)
            calls.append('primary')
        return (3,)

    def fallback():
        wire_timeout(1.)
        calls.append('alternate')
        return (4,)

    result = gateway.acquire(BRIEF, [Route(PRIMARY, multi_request), Route(ALTERNATE, fallback)],
                             ttl=0, validate=lambda _: Coverage(), wire_limit=wire_limit)
    assert calls == ['primary', 'primary', 'alternate']
    # With three sends the backup owns the final operation. With five,
    # the rolling host quota is the first limit to reject the third send.
    expected = Failure.BUDGET if wire_limit == 3 else Failure.LIMITED
    assert result.require() == (4,) and result.source.fallback == expected
    gateway.clock.advance(10)
    assert bars(gateway, BROAD, lambda: (1, 2, 3)).require() == (1, 2, 3)


@pytest.mark.parametrize('preflight', [False, True])
@pytest.mark.parametrize('status, reason', [(403, Failure.DENIED), (429, Failure.LIMITED)])
def test_already_running_peer_respects_host_stop(gateway, preflight, status, reason):
    started, finish = Event(), Event()

    def slow():
        if preflight:
            wire_timeout(1.)
        started.set()
        assert finish.wait(5)
        wire_timeout(1.)
        unexpected()

    with ThreadPoolExecutor(max_workers=1) as pool:
        peer = pool.submit(bars, gateway, BRIEF, slow)
        try:
            assert started.wait(5)
            assert bars(gateway, BROAD, lambda: reject_response(status)).failures[0].reason == reason
        finally:
            finish.set()
        result = peer.result()
    assert result.value is None and result.failures[0].reason == reason
    if status == 429:
        # A suppressed operation did not get another 429 from the publisher.
        gateway.clock.advance(61)
        assert bars(gateway, BRIEF, lambda: (5,)).require() == (5,)


def test_recovery_probe_is_not_cleared_by_an_older_request():
    admission = Admission()
    admission.enter('feed', 0.)  # A slow request is still in flight.
    admission.enter('feed', 1.)
    admission.leave('feed', 2., Unavailable(Failure.LIMITED))

    def probe():
        admission.enter('feed', 63.)
        started.set()
        assert finish.wait(5)
        admission.leave('feed', 65., None)

    started, finish = Event(), Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(probe)
        try:
            assert started.wait(5)
            admission.leave('feed', 64., Unavailable(Failure.BUDGET))
            assert admission.blocked('feed', 64.) == Failure.LIMITED
        finally:
            finish.set()
        worker.result()
    assert admission.blocked('feed', 66.) is None


def test_stale_allowance_can_expire_during_a_slow_failed_refresh(gateway):
    bars(gateway, BRIEF, lambda: (1,))
    gateway.clock.advance(6)

    def slow_failure():
        gateway.clock.advance(5)
        raise Unavailable(Failure.MISSING)

    result = bars(gateway, BRIEF, slow_failure, stale=5)
    assert result.value is None
    assert result.failures[0].reason == Failure.MISSING


def test_fresh_projection_takes_precedence_over_a_stale_exact_entry(gateway):
    bars(gateway, BRIEF, lambda: (1,))
    gateway.clock.advance(6)
    bars(gateway, BROAD, lambda: (2, 3))
    result = bars(gateway, BRIEF, unexpected, stale=5, project=lambda _, series: series[-1:])
    assert result.cached and result.require() == (3,)


def test_force_refresh_cannot_join_a_cache_only_projection(gateway):
    bars(gateway, BROAD, lambda: (1, 2))
    projecting, finish = Event(), Event()

    def project(_, series):
        if not projecting.is_set():
            projecting.set()
            assert finish.wait(5)
        return series[-1:]

    with ThreadPoolExecutor(max_workers=1) as pool:
        ordinary = pool.submit(bars, gateway, BRIEF, unexpected, project=project)
        try:
            assert projecting.wait(5)
            forced = bars(gateway, BRIEF, lambda: (3,), project=project, refresh=True, timeout=.2)
        finally:
            finish.set()
        ordinary.result()
    assert forced.require() == (3,) and not forced.cached


def test_incomplete_projected_range_does_not_prevent_an_exact_load(gateway):
    # A missing session may be acceptable across a year and material in the last month.
    bars(gateway, BROAD, lambda: (1, 2, None))

    def complete(series):
        if None in series:
            raise Unavailable(Failure.INCOMPLETE)
        return Coverage(complete=True)

    result = bars(gateway, BRIEF, lambda: (3,), validate=complete,
                  project=lambda _, series: series[-1:])
    assert result.require() == (3,)
    assert not result.cached and result.source.coverage.complete


def details(gateway, load):
    return gateway.acquire(Request(Capability.DETAILS, 'INVENTED'), [Route(ALTERNATE, load)],
                           validate=lambda _: Coverage(), ttl=0)


def test_optional_metadata_denial_cannot_disable_the_price_provider(gateway):
    def price():
        extra = details(gateway, lambda: reject_response(403))
        assert extra.failures[0].reason == Failure.DENIED
        wire_timeout(1.)
        return (3,)

    assert bars(gateway, BRIEF, price).require() == (3,)
    assert bars(gateway, BROAD, lambda: (1, 2, 3)).require() == (1, 2, 3)
    held = details(gateway, unexpected)
    assert held.failures[0].suppressed and held.failures[0].reason == Failure.DENIED


def test_nested_metadata_success_cannot_clear_a_denial_the_sdk_swallowed(gateway):
    def price():
        wire_timeout(1.)
        try:
            reject_response(403)
        except Unavailable:
            details(gateway, lambda: 'EUR')
        wire_timeout(1.)
        unexpected()

    result = bars(gateway, BRIEF, price)
    assert result.value is None and result.failures[0].reason == Failure.DENIED
    assert bars(gateway, BROAD, unexpected).failures[0].suppressed
    assert details(gateway, lambda: 'EUR').require() == 'EUR'


def test_nested_metadata_and_price_share_the_deadline_and_wire_limit(gateway):
    timeouts = []

    def metadata():
        timeouts.append(wire_timeout(20.))
        return 'EUR'

    def price():
        timeouts.append(wire_timeout(10.))
        gateway.clock.advance(1.)
        details(gateway, metadata).require()
        wire_timeout(2.)
        unexpected()

    result = bars(gateway, BRIEF, price, timeout=3., wire_limit=2)
    assert timeouts == [3., 2.]
    assert result.value is None and result.failures[0].reason == Failure.BUDGET


@pytest.mark.parametrize('status', [403, 429])
def test_refresh_hard_failure_does_not_make_saved_result_fresh_again(gateway, status):
    initial = bars(gateway, BRIEF, lambda: (1,), stale=15)
    unrelated = bars(gateway, BROAD, lambda: (1, 2, 3))
    failed = bars(gateway, BRIEF, lambda: reject_response(status), refresh=True, stale=15)
    assert failed.stale and failed.source == initial.source
    again = bars(gateway, BRIEF, unexpected, stale=15)
    assert again.stale and again.source == initial.source
    assert bars(gateway, BRIEF, unexpected).value is None
    assert bars(gateway, BROAD, unexpected).require() == unrelated.value


def test_nested_attempt_uses_stricter_child_budget_and_charges_parent(gateway):
    def one_per_item():
        assert wire_timeout(8) == 1.
        wire_timeout(8)
        unexpected()

    def outer():
        child = gateway.acquire(Request(Capability.DETAILS, 'INVENTED'), [Route(ALTERNATE, one_per_item)],
                                validate=lambda _: Coverage(), ttl=0, wire_limit=1, timeout=1)
        assert child.failures[-1].reason == Failure.BUDGET
        assert wire_timeout(15) == 10.
        wire_timeout(10.)
        unexpected()

    assert bars(gateway, BROAD, outer, wire_limit=2, timeout=10).failures[-1].reason == Failure.BUDGET


def test_force_groups_are_scoped_and_propagate_during_load(gateway):
    from portfolio_app.market.acquisition import fresh_request, refresh_group, refresh_requested
    assert not refresh_requested() and refresh_group() is None
    with fresh_request():
        group = refresh_group()
        assert refresh_requested()
        with fresh_request(False):
            assert refresh_group() is group
        result = bars(gateway, BRIEF, lambda: (refresh_group(),), refresh=True)
        assert result.require()[0] is group
    assert not refresh_requested()
    with fresh_request():
        assert refresh_group() is not group


def test_quota_follows_actual_send_after_slow_setup(gateway):
    from portfolio_app.market.acquisition import remaining_timeout

    gateway.admission.limit('feed', 1, 5)
    gateway.admission.limit('feed', 2, 60)
    def slow():
        gateway.clock.advance(6)
        assert wire_timeout(10) == 4
        assert remaining_timeout(8) == 4
        return (3,)

    assert bars(gateway, BRIEF, slow, wire_limit=1, timeout=10).require() == (3,)
    assert bars(gateway, BROAD, unexpected).failures[0].reason == Failure.LIMITED
    gateway.clock.advance(5)
    assert bars(gateway, BROAD, lambda: (wire_timeout(2),)).require() == (2,)
    gateway.clock.advance(6)
    assert bars(gateway, BRIEF, unexpected).failures[0].reason == Failure.LIMITED


def test_slow_first_send_cannot_displace_a_newer_reservation():
    admission = Admission()
    admission.limit('feed', 1, 5)
    first = admission.enter('feed', 0.)
    second = admission.enter('feed', 6.)
    with pytest.raises(Unavailable) as error:
        admission.charge('feed', 7., first)
    assert error.value.reason == Failure.LIMITED
    admission.charge('feed', 8., second)
    admission.leave('feed', 8., None)
    admission.leave('feed', 8., None)
    with pytest.raises(Unavailable):
        admission.enter('feed', 12.)
