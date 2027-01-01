"""Only invented transport responses. Candidate routes are explicitly enrolled per test."""
from datetime import datetime, timedelta, timezone
from email.message import Message
from http.client import HTTPResponse
from io import BufferedReader, BytesIO, RawIOBase
import json
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from portfolio_app.market import transport
from portfolio_app.market.acquisition import Capability, Failure, Gateway, Unavailable, fresh_request
from portfolio_app.market.feeds import GOLD_API, METALCHARTS, POLICIES, Feeds, Policy, public_feeds
from portfolio_app.market.metal_prices import fetch_spot_quote

NOW = datetime(2026, 3, 5, 14, tzinfo=timezone.utc)
HOST = 'invented.invalid'
URL = 'https://' + HOST + '/resource'


@pytest.mark.parametrize('url', ['http://invented.invalid', 'https://other.invalid', 'https://user@invented.invalid',
                                 'https://invented.invalid:8000', URL + '#local', '//invented.invalid/f'])
def test_public_feed_checks_scheme_userinfo_host_port_and_fragment(monkeypatch, url):
    monkeypatch.setattr(transport, '_open', lambda *a, **k: pytest.fail('not a registered host'))
    with pytest.raises(Unavailable, match='unsupported'):
        transport.get_bytes(url, hosts={HOST}, limit=128, timeout=1)


def test_redirect_requires_approved_get_and_never_relays_secrets():
    redirect = transport._Redirects({HOST, 'other.invalid'}).redirect_request
    for request, target in [
        (Request(URL), 'https://unrelated.invalid'),
        (Request(URL, headers={'X-Invented-Key': 'fake'}), 'https://other.invalid'),
        (Request(URL, headers={'X-Invented-Key': 'fake'}), URL + '/another'),
        (Request(URL, data=b'{}'), URL + '/another'),
    ]:
        with pytest.raises(Unavailable):
            redirect(request, None, 302, 'temporary', {}, target)
    allowed = Request(URL)
    allowed.timeout = 2
    assert redirect(allowed, None, 301, 'new name', {}, URL + '/v2').full_url == URL + '/v2'


@pytest.mark.parametrize('host', [HOST, 'other.invalid'])
def test_urllib_proxy_tunnel_credentials_are_local_to_each_connection(host):
    request = Request(URL, headers={'Accept': 'application/json'})
    request.set_proxy('proxy.invalid:443', 'https')
    request.add_header('Proxy-authorization', 'invented tunnel')
    request.add_unredirected_header('Cookie', 'invented')
    request.timeout = 3
    result = transport._Redirects({HOST, host}).redirect_request(
        request, None, 302, 'temporary', {}, f'https://{host}/updated')
    assert result.host == host and result.get_method() == 'GET'
    assert result.header_items() == [('Accept', 'application/json')]


def test_local_redirect_veto_is_not_a_provider_denial(monkeypatch):
    def redirecting(req, **options):
        req.timeout = options['timeout']
        if req.get_method() == 'POST' or req.get_header('X-secret'):
            return transport._Redirects({HOST}).redirect_request(req, None, 302, 'moved', {}, URL+'/new')
        return BytesIO(b'ok')

    monkeypatch.setattr(transport, '_open', redirecting)
    for rejected in (dict(json_body={'query': 'example'}), dict(headers={'X-Secret': 'invented'}),
                     dict(headers={'proxy-Authorization': 'invented'})):
        with pytest.raises(Unavailable) as error:
            transport.get_bytes(URL, hosts={HOST}, limit=128, timeout=1, **rejected)
        assert error.value.reason == Failure.UNSUPPORTED
        assert transport.get_bytes(URL, hosts={HOST}, limit=128, timeout=1) == b'ok'


def test_public_download_uses_byte_limit_even_without_headers(monkeypatch):
    sizes = []

    class Reader(BytesIO):
        def read(self, n):
            sizes.append(n)
            return super().read(n)

    monkeypatch.setattr(transport, '_open', lambda *a, **k: Reader(b'too many'))
    with pytest.raises(Unavailable, match='invalid response'):
        transport.get_bytes(URL, hosts={HOST}, limit=3, timeout=1)
    assert sizes == [4]


def test_slow_download_checks_clock_between_socket_reads(monkeypatch):
    now, timeouts = [0.], []
    chunks = [b'HTTP/1.1 200 OK\r\nContent-Length: 6\r\n\r\n'] + [b'x'] * 6

    class SocketInput(RawIOBase):
        _sock = SimpleNamespace(settimeout=timeouts.append)

        def makefile(self, *args):
            return BufferedReader(self)

        def readable(self):
            return True

        def readinto(self, buffer):
            data = chunks.pop(0)
            if len(data) == 1:
                now[0] += .9
            buffer[:len(data)] = data
            return len(data)

    response = HTTPResponse(SocketInput())
    response.begin()
    monkeypatch.setattr(transport, 'monotonic', lambda: now[0])
    monkeypatch.setattr(transport, '_open', lambda *args, **kwargs: response)
    with pytest.raises(Unavailable) as error:
        transport.get_bytes(URL, hosts={HOST}, limit=128, timeout=1)
    assert error.value.reason == Failure.BUDGET
    assert timeouts == pytest.approx([1., .1])
    assert len(chunks) == 4 and response.closed


def test_redirect_does_not_restart_the_operation_clock(monkeypatch):
    now = [2.]
    monkeypatch.setattr(transport, 'monotonic', lambda: now[0])
    redirect = transport._Redirects({HOST}, deadline=3.).redirect_request
    request = Request(URL)
    request.timeout = 3.
    redirect(request, None, 301, 'new name', {}, URL + '/v2')
    assert request.timeout == 1.
    now[0] = 3.
    with pytest.raises(Unavailable) as error:
        redirect(request, None, 301, 'new name', {}, URL + '/v2')
    assert error.value.reason == Failure.BUDGET


def test_all_public_routes_require_opt_in_and_keep_candidate_lists_separate():
    assert public_feeds() is public_feeds()
    for (cap, variant), policy in POLICIES.items():
        assert cap != Capability.ACCOUNT
        assert len(set(policy.active + policy.candidates)) == len(policy.active + policy.candidates)
        for candidate in policy.candidates:
            result = public_feeds().read(cap, variant, 'test', 'test', {candidate: pytest.fail},
                                         pin=candidate.id, validate=pytest.fail, ttl=0)
            assert result.failures[0].reason == Failure.UNSUPPORTED


def test_spot_uses_only_eligible_instant_usd_per_troy_ounce(monkeypatch):
    calls = []

    def request(req, **kwargs):
        calls.append(req.host)
        if req.host == 'api.gold-api.com':
            raise HTTPError('https://invented.invalid', 429, 'slow down', {'Retry-After': '60'}, None)
        return BytesIO(json.dumps(dict(symbol='XAU', currency='USD', price=1200, unit='toz', stale=False,
                                       timestamp=NOW.isoformat())).encode())

    monkeypatch.setattr(transport, '_open', request)
    with pytest.raises(Unavailable, match='rate limited'):
        fetch_spot_quote('XAU')
    assert calls == ['api.gold-api.com']
    testing = Feeds(Gateway(), {(Capability.METAL, symbol): Policy((GOLD_API, METALCHARTS))
                                for symbol in ('XAU', 'XAG')})
    quote = fetch_spot_quote('XAU', feeds=testing, now=lambda: NOW)
    assert quote.source.origin == 'MetalCharts'
    assert quote.source.fallback == Failure.LIMITED
    assert quote.observed_at == NOW and quote.price == 1200
    assert fetch_spot_quote('XAU', feeds=testing, now=lambda: NOW) == quote
    with fresh_request(), pytest.raises(Unavailable, match='rate limited'):
        fetch_spot_quote('XAG', feeds=testing, now=lambda: NOW)
    assert calls == ['api.gold-api.com', 'api.gold-api.com', 'api.metalcharts.org']


def test_transport_rejects_truncation_even_if_payload_looks_complete(monkeypatch):
    reply = BytesIO(b'{}')
    reply.headers = {'Content-Length': '8'}
    monkeypatch.setattr(transport, '_open', lambda *a, **k: reply)
    with pytest.raises(Unavailable, match='incomplete'):
        transport.get_bytes(URL, hosts={HOST}, limit=128, timeout=1)


def test_redirect_does_not_drain_an_unbounded_response():
    class Body(BytesIO):
        def read(self, *args):
            pytest.fail('A redirect body must never be read')

    req = Request(URL)
    req.timeout = 3
    redirects = transport._Redirects({HOST})
    redirects.parent = type('Opener', (), {'open': staticmethod(lambda r, timeout: (r.full_url, timeout))})
    response = Body()
    assert redirects.http_error_302(req, response, 302, 'moved', {'Location': '/current'}) == (
        'https://invented.invalid/current', 3)
    assert response.closed


@pytest.mark.parametrize('name, value, delay', [
    ('location', '/other', 0), ('Location', '/current', 0), ('Retry-After', '90', 90),
])
def test_ambiguous_or_delayed_redirect_stops_before_next_send(name, value, delay):
    headers = Message()
    headers['Location'] = '/current'
    headers[name] = value
    response = BytesIO()
    request = Request(URL)
    request.timeout = 3
    redirects = transport._Redirects({HOST})
    redirects.parent = SimpleNamespace(open=lambda *a, **k: pytest.fail('Unexpected redirect'))
    with pytest.raises(Unavailable) as error:
        redirects.http_error_302(request, response, 302, 'moved', headers)
    assert response.closed and not redirects.visited
    assert error.value.reason == Failure.INVALID and error.value.retry_after == delay


def test_quota_disallows_redirect_even_to_same_host(monkeypatch):
    def open_redirect(redirect):
        def redirecting(req, timeout):
            req.timeout = timeout
            return redirect.redirect_request(req, None, 301, 'new name', {}, URL+'/v3')
        return SimpleNamespace(open=redirecting)

    monkeypatch.setattr(transport, 'build_opener', open_redirect)
    with pytest.raises(Unavailable, match='unsupported'):
        transport.get_bytes(URL, hosts={HOST}, limit=128, timeout=1, redirects=False)


def test_metals_interval_applies_across_manual_refreshes_and_eviction(monkeypatch):
    calls = []
    clock = [0.]

    def fetch(request, **options):
        symbol = request.full_url.rsplit('/', 1)[-1]
        calls.append(symbol)
        assert not options['hosts']   # one request, no redirect
        return BytesIO(json.dumps(dict(symbol=symbol, currency='USD', price=1200+len(calls),
                                       updatedAt=NOW.isoformat())).encode())

    monkeypatch.setattr(transport, '_open', fetch)
    feeds = Feeds(Gateway(entries=1, clock=lambda: clock[0], now=lambda: NOW))
    with fresh_request():
        assert fetch_spot_quote('XAU', feeds=feeds).price == 1201
        clock[0] = 29.99
        assert fetch_spot_quote('XAU', feeds=feeds).price == 1201
        assert fetch_spot_quote('XAG', feeds=feeds).price == 1202
        with pytest.raises(Unavailable, match='rate limited'):
            fetch_spot_quote('XAU', feeds=feeds)
        clock[0] = 30.
        assert fetch_spot_quote('XAU', feeds=feeds).price == 1203
    assert calls == ['XAU', 'XAG', 'XAU']


def test_metals_host_quota_and_no_immediate_repeat_after_timeout(monkeypatch):
    from portfolio_app.market.service import _new_admission
    admission = _new_admission()
    for _ in range(6):
        admission.charge(GOLD_API.scope, 0)
    with pytest.raises(Unavailable, match='rate limited'):
        admission.charge(GOLD_API.scope, .99)
    admission.charge(GOLD_API.scope, 1)
    calls = []

    def interrupted(*args, **kwargs):
        calls.append(1)
        raise TimeoutError

    monkeypatch.setattr(transport, '_open', interrupted)
    for _ in range(2):
        with fresh_request(), pytest.raises(Unavailable):
            fetch_spot_quote('XPT')
    assert calls == [1]


@pytest.mark.parametrize('age,valid', [(-61, False), (-60, True), (120, True), (121, False), (86400, False)])
def test_receipt_checks_the_primary_metal_update_in_both_directions(monkeypatch, age, valid):
    feed = Feeds(Gateway(now=lambda: NOW))
    payload = dict(symbol='XAU', currency='USD', price=1201, updatedAt=(NOW - timedelta(seconds=age)).isoformat())
    monkeypatch.setattr(transport, '_open', lambda *a, **k: BytesIO(json.dumps(payload).encode()))
    if valid:
        assert fetch_spot_quote('XAU', feeds=feed).observed_at == NOW - timedelta(seconds=age)
    else:
        with pytest.raises(Unavailable, match='invalid response'):
            fetch_spot_quote('XAU', feeds=feed)
        assert not feed.gateway._cache


@pytest.mark.parametrize('lag', [-1, 0, 1])
def test_alternate_spot_cannot_revise_an_equal_time_or_go_backwards(monkeypatch, lag):
    current = NOW - timedelta(seconds=15)
    payload = dict(symbol='XAU', currency='USD', price=1201, updatedAt=current.isoformat())
    newer = dict(symbol='XAU', currency='USD', unit='toz', stale=False, price=1202,
                 timestamp=(current - timedelta(seconds=lag)).isoformat())
    deliveries = iter([payload, newer])
    monkeypatch.setattr(transport, '_open', lambda *a, **k: BytesIO(json.dumps(next(deliveries)).encode()))
    registry = Feeds(Gateway(now=lambda: NOW))
    assert fetch_spot_quote('XAU', feeds=registry).price == 1201
    registry.policies[Capability.METAL, 'XAU'] = Policy((METALCHARTS,))
    if lag < 0:
        assert fetch_spot_quote('XAU', feeds=registry).price == 1202
    else:
        with pytest.raises(Unavailable, match='inconsistent observations'):
            fetch_spot_quote('XAU', feeds=registry)
        registry.policies[Capability.METAL, 'XAU'] = Policy((GOLD_API,))
        assert fetch_spot_quote('XAU', feeds=registry).price == 1201


@pytest.mark.parametrize('status', [401, 403, 407, 429, 451])
def test_https_tunnel_refusal_stops_other_formats_and_repeated_reads(monkeypatch, status):
    from datetime import date
    from urllib.error import URLError
    from portfolio_app.market import rate_feeds

    sent = []

    def proxy(request, **kwargs):
        sent.append(request.full_url)
        raise URLError(OSError(f'Tunnel connection failed: {status} synthetic reason'))

    routes = Feeds(Gateway(now=lambda: NOW, pause=lambda _delay: None))
    monkeypatch.setattr(transport, '_open', proxy)
    monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: routes)
    for day in (4, 5):
        d = date(2024, 3, day)
        with fresh_request():
            result = rate_feeds.overnight('GBP', d, d)
        assert result.value is None and len(sent) == 1
        assert result.failures[0].reason == (Failure.LIMITED if status == 429 else Failure.DENIED)
        assert result.failures[-1].suppressed


@pytest.mark.parametrize('reason', [
    OSError('Temporary DNS problem 403'),
    OSError('Tunnel connection failed: 502 Upstream error 407'),
    OSError('Tunnel connection failed: 4071 Unknown'),
    'Tunnel connection failed: 429',
])
def test_generic_url_failures_do_not_become_tunnel_refusals(monkeypatch, reason):
    from urllib.error import URLError

    def unavailable(*a, **k):
        raise URLError(reason)

    monkeypatch.setattr(transport, '_open', unavailable)
    with pytest.raises(URLError):
        transport.get_bytes(URL, hosts={HOST}, limit=128, timeout=1)
