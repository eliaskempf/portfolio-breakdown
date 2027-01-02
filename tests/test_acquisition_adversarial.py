"""Synthetic adversarial cases for shared acquisition across features."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from portfolio_app.market.acquisition import (
    Admission, Capability, Coverage, Failure, Gateway, Request, Route, Source,
    LocalLimit, Unavailable, reject_response, wire_timeout,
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


@pytest.mark.parametrize('status, reason', [(429, Failure.LIMITED), (302, Failure.INVALID)])
def test_lowercase_retry_after_blocks_other_workspaces_using_the_same_host(gateway, status, reason):
    from portfolio_app.market.transport import redirect_location

    def limited():
        if status == 302:
            redirect_location(status, {'Location': '/next', 'retry-after': '300'})
        reject_response(status, {'retry-after': '300'})

    assert bars(gateway, BRIEF, limited).failures[0].reason == reason
    gateway.clock.advance(299)
    other = Gateway(admission=gateway.admission, clock=gateway.clock)
    result = other.acquire(BROAD, [Route(Source('other', 'issuer', 'feed'), unexpected),
                                   Route(ALTERNATE, lambda: (5, 6))],
                           validate=lambda _: Coverage(), ttl=0)
    assert result.require() == (5, 6)
    assert result.failures[0].suppressed and result.source.fallback == reason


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


@pytest.mark.parametrize('reason', [Failure.DENIED, Failure.LIMITED, Failure.TEMPORARY])
@pytest.mark.parametrize('sent', [False, True])
def test_older_peer_can_stop_a_recovery_before_its_next_send(reason, sent):
    admission = Admission()
    admission.enter('feed', 0.)
    admission.enter('feed', 1.)
    admission.leave('feed', 2., Unavailable(Failure.LIMITED))
    started, finish = Event(), Event()

    def recover():
        token = admission.enter('feed', 63.)
        if sent:
            admission.charge('feed', 63., token)
        started.set()
        assert finish.wait(5)
        with pytest.raises(LocalLimit) as error:
            admission.charge('feed', 65., None if sent else token)
        assert error.value.reason == reason
        if sent:
            admission.leave('feed', 65., error.value)
        else:
            admission.cancel('feed', token)

    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(recover)
        try:
            assert started.wait(5)
            admission.leave('feed', 64., Unavailable(reason, 400.))
        finally:
            finish.set()
        worker.result()
    assert admission.blocked('feed', 463.) == reason
    if reason == Failure.DENIED:
        assert admission.blocked('feed', 100_000.) == reason
    else:
        token = admission.enter('feed', 465.)
        admission.charge('feed', 465., token)
        admission.leave('feed', 466., None)
        assert admission.blocked('feed', 467.) is None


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


@pytest.mark.parametrize('outcome', ['failed', 'replaced', 'evicted'])
def test_projection_rechecks_the_parent_after_a_concurrent_refresh(outcome):
    clock = Clock()
    gateway = Gateway(clock=clock, entries=1)
    bars(gateway, BROAD, lambda: (1, 2))
    projecting, finish = Event(), Event()

    def project(_, values):
        projecting.set()
        assert finish.wait(5)
        return values[-1:]

    with ThreadPoolExecutor(max_workers=1) as pool:
        reader = pool.submit(bars, gateway, BRIEF, lambda: (4,), project=project)
        try:
            assert projecting.wait(5)
            if outcome == 'failed':
                result = bars(gateway, BROAD, lambda: reject_response(400), refresh=True)
                assert result.value is None
            elif outcome == 'replaced':
                assert bars(gateway, BROAD, lambda: (3, 4), refresh=True).require() == (3, 4)
            else:
                bars(gateway, Request(Capability.DAILY, ('SECOND', '1Y')), lambda: (9,))
        finally:
            finish.set()
        result = reader.result()
    assert result.require() == (4,)


@pytest.mark.parametrize('stage', ['project', 'validate', 'compare'])
def test_projection_expires_during_callbacks(gateway, stage):
    bars(gateway, BROAD, lambda: (1, 2))
    gateway.clock.advance(4.99)

    def pause(current):
        if current == stage:
            gateway.clock.advance(.02)

    result = bars(gateway, BRIEF, lambda: (4,),
                  project=lambda _, values: pause('project') or values[-1:],
                  validate=lambda _: pause('validate') or Coverage(),
                  compare=lambda *_: pause('compare') or False)
    assert not result.cached and result.require() == (4,)


def test_projection_cannot_extend_the_last_stale_fallback(gateway):
    bars(gateway, BRIEF, lambda: (1,))
    gateway.clock.advance(6)
    bars(gateway, BROAD, lambda: (2, 3))

    def insufficient(*_):
        gateway.clock.advance(1.1)
        return None

    result = bars(gateway, BRIEF, lambda: reject_response(400), stale=3, project=insufficient)
    assert result.value is None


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
        projected = ordinary.result()
    assert forced.require() == (3,) and not forced.cached
    assert projected.require() == (3,) and projected.cached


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


@pytest.mark.parametrize('status', [403, 429, 503])
@pytest.mark.parametrize('projection', [False, True])
def test_suppressed_first_forced_attempt_withholds_only_the_requested_range(gateway, status, projection):
    wider = bars(gateway, BROAD, lambda: (1, 2), ttl=600)
    if not projection:
        bars(gateway, BRIEF, lambda: (2,), ttl=600)
    limit = Request(Capability.DAILY, ('SECOND', '1Y'))
    bars(gateway, limit, lambda: reject_response(status, {'Retry-After': '60'}))
    gateway.clock.advance(59)
    kwargs = dict(project=lambda _, series: series[-1:], ttl=600)
    assert bars(gateway, BRIEF, unexpected, **kwargs).require() == (2,)
    forced = bars(gateway, BRIEF, unexpected, refresh=True, **kwargs)
    assert forced.value is None and forced.failures[0].suppressed
    assert bars(gateway, BRIEF, unexpected, **kwargs).value is None
    saved = bars(gateway, BRIEF, unexpected, stale=15, **kwargs)
    assert saved.value == (2,) and saved.stale
    assert bars(gateway, BROAD, unexpected, ttl=600).source == wider.source
    if status != 403:
        gateway.clock.advance(2)
        assert bars(gateway, BRIEF, lambda: (3,), **kwargs).require() == (3,)


@pytest.mark.parametrize('reason', ['quota', 'budget', 'local'])
def test_suppressed_refresh_without_a_wire_operation_does_not_restart_the_cooldown(gateway, reason):
    if reason == 'quota':
        gateway.admission.limit('feed', 1, 1)
    original = bars(gateway, BRIEF, lambda: (1,))

    def limited():
        if reason == 'local':
            raise LocalLimit(Failure.LIMITED)
        unexpected()

    result = bars(gateway, BRIEF, limited, refresh=True, wire_limit=0 if reason == 'budget' else 1)
    assert result.value is None and result.failures[-1].suppressed
    gateway.clock.advance(1.1)
    answer = bars(gateway, BRIEF, lambda: (2,))
    assert answer.require() == (2,) and not answer.cached
    assert answer.sequence > original.sequence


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


@pytest.mark.parametrize('status', [403, 429])
def test_suppressed_retry_does_not_make_an_older_entry_fresh(gateway, status):
    initial = bars(gateway, BRIEF, lambda: (1,), stale=15)

    def pause(_):
        assert bars(gateway, BROAD, lambda: reject_response(status)).value is None

    def timeout():
        raise TimeoutError

    gateway.pause = pause
    failed = bars(gateway, BRIEF, timeout, refresh=True, stale=15)
    assert failed.stale and failed.source == initial.source
    assert failed.failures[0].reason == Failure.TEMPORARY and failed.failures[-1].suppressed
    again = bars(gateway, BRIEF, unexpected, stale=15)
    assert again.stale and again.source == initial.source
    assert bars(gateway, BRIEF, unexpected).value is None


@pytest.mark.parametrize('outcome', [Failure.DENIED, Failure.INVALID])
@pytest.mark.parametrize('older', ['success', 'timeout'])
def test_slow_older_decision_cannot_retire_a_newer_stop(gateway, outcome, older):
    started, release = Event(), Event()
    calls = []

    def delayed():
        calls.append(True)
        started.set()
        assert release.wait(5)
        if older == 'timeout':
            raise TimeoutError
        return (3,)

    def fail():
        raise Unavailable(outcome)

    def load(fn, refresh):
        return gateway.acquire(BRIEF, [Route(PRIMARY, fn, reuses_inputs=True)],
                               ttl=5, validate=lambda _: Coverage(), size=len, refresh=refresh)

    with ThreadPoolExecutor(max_workers=1) as pool:
        ordinary = pool.submit(load, delayed, False)
        try:
            assert started.wait(5)
            assert load(fail, True).failures[0].reason == outcome
        finally:
            release.set()
        assert ordinary.result(timeout=5).value is None
    blocked = load(unexpected, False)
    assert not blocked.cached and blocked.value is None and len(calls) == 1
    assert blocked.failures[0].suppressed and blocked.failures[0].reason == outcome


@pytest.mark.parametrize('succeed', [False, True])
@pytest.mark.parametrize('stage', ['pause', 'admission'])
def test_pause_and_admission_recheck_the_key_after_a_newer_decision(gateway, succeed, stage):
    paused, release = Event(), Event()
    calls = []

    def old():
        calls.append(True)
        raise TimeoutError

    def update():
        if succeed:
            return (8,)
        raise Unavailable(Failure.INVALID)

    def wait():
        paused.set()
        assert release.wait(5)

    original = gateway.admission.enter
    if stage == 'pause':
        gateway.pause = lambda _: wait()
    else:
        def enter(*args):
            reservation = original(*args)
            if calls and not paused.is_set():
                wait()
            return reservation
        gateway.admission.enter = enter
    gateway.admission.limit(PRIMARY.scope, 3, 60.)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(gateway.acquire, BRIEF, [Route(PRIMARY, old, reuses_inputs=True)],
                             ttl=5, validate=lambda _: Coverage(), size=len)
        try:
            assert paused.wait(5)
            assert bars(gateway, BRIEF, update, refresh=True).value == ((8,) if succeed else None)
        finally:
            release.set()
        assert future.result(timeout=5).value is None
    assert len(calls) == 1
    reread = bars(gateway, BRIEF, unexpected)
    if succeed:
        assert reread.cached and reread.require() == (8,)
    else:
        assert reread.failures[0].suppressed and reread.failures[0].reason == Failure.INVALID
    # A cancelled admission consumes neither a quota slot nor a worker.
    assert bars(gateway, BROAD, lambda: (2, 4)).require() == (2, 4)
    assert gateway.admission._active.total() == 0


def test_same_delivery_recovery_never_claims_an_alternate_source(gateway):
    attempts = []

    def load():
        attempts.append(True)
        if len(attempts) == 1:
            raise TimeoutError
        return (2,)

    answer = bars(gateway, BRIEF, load)
    assert answer.require() == (2,) and answer.source.fallback is None
    assert len(answer.failures) == 1 and answer.failures[0].reason == Failure.TEMPORARY
    cached = bars(gateway, BRIEF, unexpected)
    assert cached.source == answer.source and cached.cached


def test_eviction_of_a_cooldown_does_not_restore_a_failed_cache_entry(gateway):
    bars(gateway, BROAD, lambda: (1, 2))

    def invalid():
        raise Unavailable(Failure.INVALID)

    bars(gateway, BROAD, invalid, refresh=True)
    for i in range(1024):
        bars(gateway, Request(Capability.DAILY, ('X', i)), invalid)
    assert len(gateway._stops) == 1024
    projected = bars(gateway, BRIEF, lambda: (3,), project=lambda _, series: series[-1:])
    assert not projected.cached and projected.require() == (3,)
    renewed = bars(gateway, BROAD, lambda: (3, 5))
    assert not renewed.cached and renewed.require() == (3, 5)

@pytest.mark.parametrize('representation', ['email', 'urllib3', 'curl', 'joined'])
@pytest.mark.parametrize('values', [('1', '900'), ('900', '1')])
def test_longest_repeated_retry_delay_applies_across_workspaces(gateway, representation, values):
    from email.message import Message
    from urllib3._collections import HTTPHeaderDict

    from portfolio_app.market.transport import redirect_location

    pairs = [('Location', '/next'), ('Retry-After', values[0]), ('retry-after', values[1])]
    if representation == 'email':
        headers = Message()
        for name, value in pairs:
            headers[name] = value
    elif representation == 'urllib3':
        headers = HTTPHeaderDict(pairs)
    elif representation == 'curl':
        headers = pytest.importorskip('curl_cffi.requests.headers').Headers(pairs)
    else:
        headers = {'Location': '/next', 'Retry-After': ', '.join(values)}

    def delayed():
        redirect_location(302, headers)

    assert bars(gateway, BRIEF, delayed).failures[0].reason == Failure.INVALID
    gateway.clock.advance(61)
    other = Gateway(admission=gateway.admission, clock=gateway.clock)
    assert bars(other, BROAD, unexpected, refresh=True).failures[0].suppressed
    gateway.clock.advance(840)
    assert bars(other, BROAD, lambda: (5,), refresh=True).require() == (5,)

def test_delay_comparison_preserves_http_dates_with_commas_and_ignores_invalid_fields():
    from datetime import datetime, timezone
    from email.message import Message

    from portfolio_app.market.acquisition import status_failure

    headers = Message()
    headers['Retry-After'] = '15'
    headers['rETRY-aFTER'] = 'Thu, 01 Jan 2026 10:25:00 GMT'
    headers['Retry-After'] = 'invalid'
    now = datetime(2026, 1, 1, 10, tzinfo=timezone.utc)
    assert status_failure(503, headers, now).retry_after == 1500


@pytest.mark.parametrize('combined,expected', [
    ('10, Thu, 01 Jan 2026 10:25:00 GMT', 1500),
    ('Thu, 01 Jan 2026 10:25:00 GMT, 10', 1500),
    ('Thu, 01 Jan 2026 10:25:00 GMT, 2000', 2000),
    ('Thu, 01 Jan 2026 10:02:00 GMT, Thu, 01 Jan 2026 10:25:00 GMT', 1500),
    ('Thu Jan  1 10:25:00 2026', 1500),
    ('10, Thu Jan  1 10:25:00 2026', 1500),
    ('Thu Jan 15 10:25:00 2026, 10', 14 * 86400 + 1500),
    ('Thursday, 01-Jan-26 10:25:00 GMT, 10', 1500),
    ('10, 01 Jan 2026 10:25:00', 10),
    ('Thu Jan  1 10:25:00 2026, Thu, 01 Jan 2026 10:45:00 GMT', 2700),
    ('broken, 90, invalid', 90),
])
def test_joined_retry_dates_and_seconds_keep_the_longest_wait(combined, expected):
    from datetime import datetime, timezone
    from portfolio_app.market.acquisition import status_failure

    now = datetime(2026, 1, 1, 10, tzinfo=timezone.utc)
    assert status_failure(429, {'Retry-After': combined}, now).retry_after == expected


def test_legacy_http_date_blocks_transient_retry_and_other_features(gateway):
    from datetime import datetime, timezone

    from portfolio_app.market.acquisition import status_failure

    now = datetime(2026, 1, 1, 10, tzinfo=timezone.utc)

    def deferred():
        raise status_failure(503, {'Retry-After': 'Thu Jan  1 10:25:00 2026'}, now)

    response = bars(gateway, BRIEF, deferred)
    assert len(response.failures) == 1 and response.failures[0].reason == Failure.TEMPORARY
    gateway.clock.advance(1499)
    assert bars(gateway, BROAD, unexpected).failures[0].suppressed
    gateway.clock.advance(2)
    assert bars(gateway, BROAD, lambda: (7,)).require() == (7,)
