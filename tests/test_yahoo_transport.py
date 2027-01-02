"""Exercise both SDK session backends with synthetic responses and no sockets."""
import gzip
from io import BytesIO
from types import SimpleNamespace

import pytest

from portfolio_app.market import yahoo
from portfolio_app.market.acquisition import (
    Capability, Coverage, Failure, Gateway, Request, Route, Source, Unavailable,
)

URL = 'https://query1.finance.yahoo.com/synthetic'
OTHER = 'https://query2.finance.yahoo.com/synthetic'


@pytest.fixture(params=['requests', 'curl_cffi'])
def wire(request, monkeypatch):
    state = SimpleNamespace(now=0., delay=0., calls=[], replies=[], authorized=[])
    monkeypatch.setattr(yahoo, 'monotonic', lambda: state.now)

    def reply(url, timeout):
        state.calls.append((url, timeout))
        state.now += state.delay
        response = state.replies.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    if request.param == 'requests':
        import requests
        from urllib3.response import HTTPResponse

        class FakeAdapter(requests.adapters.BaseAdapter):
            def send(self, request, **kwargs):
                assert kwargs['stream']
                state.authorized.append('Authorization' in request.headers)
                code, headers, body = reply(request.url, kwargs['timeout'])
                response = requests.Response()
                response.request = request
                response.status_code, response.url = code, request.url
                response.headers.update(headers)
                response.raw = HTTPResponse(body=BytesIO(body) if isinstance(body, bytes) else body,
                                            headers=headers, preload_content=False)
                return response

            def close(self):
                pass

        session = requests.Session()
        session.trust_env = False
        session.mount('https://', FakeAdapter())
        session.mount('http://', FakeAdapter())
    else:
        curl = pytest.importorskip('curl_cffi.requests')
        from curl_cffi.curl import CURL_WRITEFUNC_ERROR
        session = curl.Session()

        def send(**kwargs):
            assert not kwargs['allow_redirects']
            code, headers, body = reply(kwargs['url'], kwargs['timeout'])
            size = len(body)
            if headers.get('Content-Encoding') == 'gzip':
                body = gzip.decompress(body)
            response = curl.Response()
            response.status_code, response.url = code, kwargs['url']
            response.headers.update(headers)
            response.download_size = size
            for offset in range(0, len(body), 8):
                chunk = body[offset:offset + 8]
                count = kwargs['content_callback'](chunk)
                if count == CURL_WRITEFUNC_ERROR:
                    # Session._request_once parses status and headers on a
                    # libcurl write abort, including oversized error pages.
                    raise curl.exceptions.RequestException('aborted', 23, response)
                assert count == len(chunk)
            return response

        monkeypatch.setattr(session, '_request_once', send)

    try:
        state.session = yahoo._instrument_session(session)
        yield state
    finally:
        session.close()


def fetch(wire, *, limit=12):
    gateway = Gateway(clock=lambda: wire.now)
    route = Route(Source('mock', 'Mock'), lambda: wire.session.get(URL, timeout=60, allow_redirects=True))
    return gateway.acquire(Request(Capability.DAILY, 'SYN'), [route], ttl=0, validate=lambda r: Coverage(),
                           wire_limit=limit, timeout=3.)


def test_redirect_is_charged_and_shares_remaining_time(wire):
    wire.delay = .5
    wire.replies = [(302, {'Location': OTHER}, b'Moved'), (200, {'Content-Length': '11'}, b'{"ok":true}')]
    response = fetch(wire).require()
    assert response.json() == {'ok': True}
    assert wire.calls == [(URL, 3.), (OTHER, 2.5)]


@pytest.mark.parametrize('wire', ['requests'], indirect=True)
def test_requests_keeps_proxy_support_but_never_sends_machine_credentials(wire, monkeypatch):
    import requests

    wire.session.trust_env = True
    monkeypatch.setattr(requests.sessions, 'get_netrc_auth', lambda *args: ('made-up', 'invented'))
    monkeypatch.setattr(requests.sessions, 'resolve_proxies', lambda *args: {})
    monkeypatch.setattr(requests.sessions, 'get_environ_proxies', lambda *args, **kwargs: {})
    wire.replies = [(302, {'Location': OTHER}, b''), (200, {}, b'{}')]
    assert fetch(wire).require().content == b'{}'
    assert wire.authorized == [False, False]


@pytest.mark.parametrize('wire', ['requests'], indirect=True)
@pytest.mark.parametrize('compressed', [False, True])
def test_requests_checks_deadline_without_waiting_for_a_full_chunk(wire, compressed):
    class Trickle(BytesIO):
        def read1(self, size):
            wire.now += 1.
            return super().read1(1)

    headers = {'Content-Encoding': 'gzip'} if compressed else {}
    body = gzip.compress(b'123456') if compressed else b'123456'
    wire.replies = [(200, headers, Trickle(body))]
    assert fetch(wire).failures[-1].reason == Failure.BUDGET
    assert wire.now == 3.


@pytest.mark.parametrize('wire', ['curl_cffi'], indirect=True)
def test_curl_rejects_sub_millisecond_timeout_before_it_can_round_to_zero(wire):
    with pytest.raises(Unavailable) as error:
        wire.session.get(URL, timeout=.0009)
    assert error.value.reason == Failure.BUDGET
    assert not wire.calls


def test_duplicate_redirect_location_is_rejected_by_both_backends(wire):
    from urllib3._collections import HTTPHeaderDict

    headers = HTTPHeaderDict([('Location', OTHER), ('Location', OTHER + '/different')])
    wire.replies = [(302, headers, b''), (200, {}, b'ok')]
    with pytest.raises(Unavailable) as error:
        wire.session.get(URL, timeout=3.)
    assert error.value.reason == Failure.INVALID
    assert wire.calls == [(URL, 3.)]


def test_delayed_redirect_observes_provider_backoff_before_following(wire):
    wire.replies = [(302, {'Location': OTHER, 'Retry-After': '120'}, b''), (200, {}, b'ok')]
    with pytest.raises(Unavailable) as error:
        wire.session.get(URL, timeout=3.)
    assert error.value.retry_after == 120
    assert wire.calls == [(URL, 3.)]


def test_redirect_cannot_exceed_wire_limit(wire):
    wire.replies = [(302, {'Location': '/next'}, b'')] * 6
    result = fetch(wire, limit=1)
    assert result.failures[-1].reason == Failure.BUDGET
    assert wire.calls == [(URL, 3.)]


def test_slow_empty_response_still_expires(wire):
    wire.delay = 3.1
    wire.replies = [(200, {}, b'')]
    assert fetch(wire).value is None
    assert len(wire.calls) == 1


def test_redirect_chain_also_has_its_own_bound(wire):
    wire.replies = [(302, {'Location': '/next'}, b'')] * 6
    assert fetch(wire).failures[-1].reason == Failure.BUDGET
    assert len(wire.calls) == 5


@pytest.mark.parametrize('target', ['https://consent.yahoo.com/', 'https://example.invalid/', 'http://fc.yahoo.com/'])
def test_no_automatic_consent_or_cross_site_redirect(wire, target):
    wire.replies = [(302, {'Location': target}, b'Moved')]
    assert fetch(wire).failures[-1].reason == Failure.DENIED
    with pytest.raises(Unavailable):
        wire.session.post(URL, data={'agree': '1'})
    assert len(wire.calls) == 1


@pytest.mark.parametrize('status,headers,body', [
    (200, {'Content-Length': '30'}, b'{}'),
    (200, {}, b'12345678901234567'),
    (302, {'Location': OTHER}, b'12345678901234567'),
])
def test_both_final_and_redirect_bodies_are_bounded(wire, monkeypatch, status, headers, body):
    monkeypatch.setattr(yahoo, '_MAX_BODY', 16)
    wire.replies = [(status, headers, body)]
    assert fetch(wire).failures[-1].reason == Failure.INVALID
    assert len(wire.calls) == 1


def test_rate_limit_on_redirect_prevents_retries(wire):
    wire.replies = [(302, {'Location': OTHER}, b''), (429, {'Retry-After': '60'}, b'limited')]
    assert fetch(wire).failures[-1].reason == Failure.LIMITED
    assert len(wire.calls) == 2


@pytest.mark.parametrize(('status', 'reason'), [(429, Failure.LIMITED), (403, Failure.DENIED)])
def test_oversized_error_body_preserves_status_and_provider_stop(wire, monkeypatch, status, reason):
    monkeypatch.setattr(yahoo, '_MAX_BODY', 1)
    wire.replies = [(status, {'Retry-After': '600'}, b'{}')]
    gateway = Gateway(clock=lambda: wire.now)
    for symbol in ('SYN', 'OTHER'):
        route = Route(Source('mock', 'Mock'), lambda: wire.session.get(URL))
        result = gateway.acquire(Request(Capability.DAILY, symbol), [route], ttl=0, validate=lambda r: Coverage())
        assert result.failures[-1].reason == reason
    assert gateway.admission.blocked('mock', 599.) == reason
    assert len(wire.calls) == 1


@pytest.mark.parametrize('status', [206, 304])
def test_reject_partial_or_not_modified_without_complete_evidence(wire, status):
    wire.replies = [(status, {}, b'{}')]
    assert fetch(wire).failures[-1].reason == Failure.INVALID


def test_crumb_notice_is_never_accepted_as_an_authentication_token(wire):
    wire.replies = [(200, {}, b'Edge: Too Many Requests')]
    with pytest.raises(Unavailable) as error:
        wire.session.get('https://query1.finance.yahoo.com/v1/test/getcrumb')
    assert error.value.reason == Failure.LIMITED


def test_length_check_uses_encoded_size_but_cap_applies_to_decoded_content(wire, monkeypatch):
    body = gzip.compress(b'X' * 1024)
    headers = {'Content-Encoding': 'gzip', 'Content-Length': str(len(body))}
    wire.replies = [(200, headers, body)] * 2
    assert fetch(wire).require().content == b'X' * 1024
    monkeypatch.setattr(yahoo, '_MAX_BODY', 64)
    assert fetch(wire).failures[-1].reason == Failure.INVALID


def test_raw_listing_data_must_not_silently_discard_duplicate_symbols(wire):
    from portfolio_app.market.provider_json import DuplicateField

    wire.replies = [(200, {}, b'{"meta":{"symbol":"OTHER","symbol":"SYN"}}')]
    response = fetch(wire).require()
    with pytest.raises(DuplicateField):
        response.json()

@pytest.mark.parametrize('status', [302, 429, 503])
@pytest.mark.parametrize('delays', [('1', '900'), ('900', '1')])
def test_longest_provider_delay_survives_sdk_header_merging(wire, status, delays):
    from urllib3._collections import HTTPHeaderDict

    headers = HTTPHeaderDict([('Retry-After', delays[0]), ('retry-after', delays[1]), ('Location', OTHER)])
    wire.replies = [(status, headers, b'')]
    with pytest.raises(Unavailable) as error:
        wire.session.get(URL, timeout=3.)
    assert error.value.retry_after == 900 and len(wire.calls) == 1


@pytest.mark.parametrize('status', [403, 407, 429])
def test_sdk_cannot_swallow_a_tunnel_refusal_and_resend(wire, status):
    if type(wire.session).__module__.startswith('curl_cffi'):
        from curl_cffi.requests.exceptions import ProxyError
        error = ProxyError(f'Failed to perform, curl: (56) CONNECT tunnel failed, response {status}. See docs.', 56)
    else:
        from requests.exceptions import ProxyError
        from urllib3.exceptions import MaxRetryError, ProxyError as Tunnel

        cause = OSError(f'Tunnel connection failed: {status} synthetic reason')
        error = ProxyError(MaxRetryError(None, URL, Tunnel('Unable to connect to proxy', cause)))
    wire.replies = [error, (200, {}, b'ok')]

    def retrying():
        try:
            wire.session.get(URL, timeout=1)
        except Exception:
            return wire.session.get(URL, timeout=1)
        pytest.fail('Expected a proxy refusal')

    request = Request(Capability.DAILY, 'SYN')
    gateway = Gateway(clock=lambda: wire.now)
    route = Route(Source('mock', 'Mock'), retrying)
    result = gateway.acquire(request, [route], ttl=0, validate=lambda r: Coverage())
    assert result.value is None and len(wire.calls) == 1
    assert result.failures[0].reason == (Failure.LIMITED if status == 429 else Failure.DENIED)
