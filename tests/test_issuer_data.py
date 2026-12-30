"""Offline issuer transport, identity and lifecycle checks."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from threading import Event
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor

import pytest

from portfolio_app.funds import issuer_data
from portfolio_app.funds.etf_discovery import ISHARES_CATALOG, ISHARES_GERMAN_CATALOG
from portfolio_app.funds.etf_sources import SOURCES, download, retrieve_snapshot
from portfolio_app.funds.issuer_data import Holdings, read_document
from portfolio_app.funds.providers import amundi, dws, ishares, vaneck, vanguard
from portfolio_app.market import transport
from portfolio_app.market.acquisition import Capability, Failure, Gateway, Unavailable
from portfolio_app.market.feeds import Feeds
from portfolio_app.portfolio.holdings import DataError
from test_etf_discovery import invented_isin
from test_etf_providers import FUND, VG_URL, VanguardProvider
from test_etf_sources import xml_export


@pytest.fixture(autouse=True)
def gateway(monkeypatch):
    feeds = Feeds(Gateway(pause=lambda _: None))
    monkeypatch.setattr(issuer_data, 'public_feeds', lambda: feeds)
    monkeypatch.setattr(transport, 'build_opener', lambda *_args: pytest.fail('unexpected request'))
    return feeds.gateway


@pytest.mark.parametrize('url,options', [
    ('http://www.ishares.com/', {}), ('https://www.ishares.com.invalid/', {}),
    ('https://www.ishares.com@www.ssga.com/', {}), ('https://www.ssga.com:8080/', {}),
    (ISHARES_CATALOG, {'request_headers': {'Authorization': 'invented'}}),
    (ISHARES_CATALOG, {'json_body': {}}),
    (amundi.API_URL, {}), (amundi.API_URL, {'json_body': dict(amundi.request_body(), extra='unexpected')}),
    (amundi.API_URL, {'json_body': amundi.request_body(), 'holdings': Holdings(FUND, 'Amundi', amundi.API_URL)}),
    (vanguard.API_URL, {'json_body': {'query': vanguard.PROFILE_QUERY, 'variables': {'ids': ['1234']}}}),
    (vanguard.API_URL, {'json_body': {'query': 'mutation { change }', 'variables': {'ids': ['1234']}},
                        'request_headers': {'x-consumer-id': 'uk2'}}),
    (vanguard.API_URL, {'json_body': {'query': vanguard.PROFILE_QUERY, 'variables': {'ids': ['1234'], 'extra': 1}},
                        'request_headers': {'x-consumer-id': 'uk2'}}),
    (dws.SOURCE, {'holdings': Holdings(FUND, 'iShares', dws.SOURCE)}),
    (ishares.holdings_url('12'), {'holdings': Holdings(FUND, 'iShares', ishares.holdings_url('34'))}),
    (vaneck.SOURCE, {'holdings': Holdings(FUND, 'VanEck', vaneck.SOURCE)}),
])
def test_unapproved_issuer_requests_stop_before_admission(url, options, gateway):
    with pytest.raises(DataError):
        download(url, **options)
    assert gateway.counts() == {}


def test_one_in_flight_export_per_fund_and_no_raw_cache(monkeypatch, gateway):
    url = ishares.holdings_url('1234')
    expected = Holdings(FUND, 'iShares', url)
    started, joined, release = Event(), Event(), Event()
    calls = []

    def open_request(request, **kwargs):
        calls.append(request)
        if len(calls) == 1:
            started.set()
            assert release.wait(5)
        return BytesIO(b'invented')

    record = gateway._record

    def observe(capability, provider, event):
        record(capability, provider, event)
        if event == 'coalesced':
            joined.set()

    monkeypatch.setattr(gateway, '_record', observe)
    monkeypatch.setattr(transport, '_open', open_request)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(read_document, url, holdings=expected)
        try:
            assert started.wait(5)
            second = pool.submit(read_document, url, holdings=expected)
            assert joined.wait(5)
            download(url, holdings=Holdings(invented_isin(902), 'iShares', url))
            download(url, holdings=Holdings(FUND, 'iShares', url, 'proxy'))
        finally:
            release.set()
        assert first.result() == second.result()
    assert len(calls) == 3
    result = read_document(url, holdings=expected)
    assert len(calls) == 4 and result.require() == b'invented' and not result.cached
    assert result.source.provider == 'blackrock' and result.source.origin == 'BlackRock'
    assert result.source.retrieved and result.source.basis == 'holdings'
    assert not result.source.coverage.observed


def test_post_cooldown_does_not_affect_another_product_or_discovery_method(monkeypatch):
    bodies = []

    def open_request(request, **kwargs):
        bodies.append(json.loads(request.data))
        if len(bodies) == 1:
            raise TimeoutError
        return BytesIO(b'invented')

    monkeypatch.setattr(transport, '_open', open_request)
    first = amundi.request_body(FUND)
    for _ in range(2):
        with pytest.raises(Unavailable):
            download(amundi.API_URL, json_body=first)
    second = amundi.request_body(invented_isin(902))
    download(amundi.API_URL, json_body=second)
    page = {'productPageId': FUND, 'context': first['context']}
    download(issuer_data._AMUNDI_PAGE, json_body=page)
    assert bodies == [first, second, page]


def test_catalogues_keep_locale_and_honor_shared_host_throttling(monkeypatch):
    calls = []

    def open_request(request, **kwargs):
        calls.append(request.full_url)
        if len(calls) == 1:
            raise HTTPError(request.full_url, 404, '', {}, None)
        raise HTTPError(request.full_url, 429, '', {'Retry-After': '250'}, None)

    monkeypatch.setattr(transport, '_open', open_request)
    first = read_document(ISHARES_CATALOG)
    assert first.failures[0].reason == Failure.MISSING
    second = read_document(ISHARES_GERMAN_CATALOG)
    assert second.failures[0].reason == Failure.LIMITED
    url = ishares.holdings_url('9999')
    other = read_document(url, holdings=Holdings(FUND, 'iShares', url))
    assert other.failures[0].suppressed and other.failures[0].reason == Failure.LIMITED
    assert calls == [ISHARES_CATALOG, ISHARES_GERMAN_CATALOG]


def test_vanguard_profile_and_paginated_holdings_are_distinct_public_queries(monkeypatch, gateway):
    provider = VanguardProvider()

    def open_request(request, *, hosts, cookies, timeout):
        assert hosts == {'www.vanguard.co.uk'} and not cookies
        assert request.get_method() == 'POST' and request.get_header('Content-type') == 'application/json'
        return BytesIO(provider(request.full_url, json_body=json.loads(request.data),
                                request_headers={'x-consumer-id': request.get_header('X-consumer-id')}))

    monkeypatch.setattr(transport, '_open', open_request)
    isin, source = vanguard.source(VG_URL, download)
    _, frame, _, _ = retrieve_snapshot(isin, source)
    assert isin == FUND and len(frame) == 3
    assert [body['variables']['cursor'] for _, body in provider.calls[1:]] == [None, 'next']
    assert gateway.counts()[Capability.FUND, 'vanguard', 'success'] == 1
    assert gateway.counts()[Capability.HOLDINGS, 'vanguard', 'success'] == 2


def test_legacy_proxy_uses_only_the_configured_export(monkeypatch):
    isin = 'LU1681041460'
    proxy = SOURCES[isin]
    calls = []

    def open_request(request, *, hosts, cookies, timeout):
        calls.append((request.full_url, hosts, request.get_method()))
        return BytesIO(xml_export())

    monkeypatch.setattr(transport, '_open', open_request)
    _, frame, _, _ = retrieve_snapshot(isin, proxy)
    assert proxy.proxy_source and not frame.empty
    # No redirect host is allowed for a product-specific GET.
    assert calls == [(proxy.url, (), 'GET')]


@pytest.mark.parametrize('vaneck_export,limit', [(False, 15), (True, 5)])
def test_existing_issuer_size_limits_are_checked_before_parsing(monkeypatch, vaneck_export, limit):
    reads = []

    class Oversized(BytesIO):
        def read(self, size):
            reads.append(size)
            return bytes(size)

    monkeypatch.setattr(transport, '_open', lambda *args, **kw: Oversized())
    with pytest.raises(Unavailable) as error:
        if vaneck_export:
            vaneck.download_holdings()
        else:
            download(ISHARES_CATALOG)
    assert error.value.reason == Failure.INVALID and reads == [limit * 1024**2 + 1]


def test_vaneck_uses_a_new_cookie_jar_for_each_download(monkeypatch):
    jars = []

    class Opener:
        def open(self, request, timeout):
            assert 0 < timeout <= 20 and request.full_url == vaneck.SOURCE
            assert request.get_method() == 'GET' and request.get_header('Cookie') is None
            return BytesIO(b'invented')

    def build(*handlers):
        jars.extend(handler.cookiejar for handler in handlers if isinstance(handler, HTTPCookieProcessor))
        return Opener()

    monkeypatch.setattr(transport, 'build_opener', build)
    assert vaneck.download_holdings() == vaneck.download_holdings() == b'invented'
    assert len(jars) == 2 and jars[0] is not jars[1]


def test_vaneck_member_size_and_duplicate_names_are_rejected(monkeypatch):
    from zipfile import ZipFile

    def worksheet(*bodies):
        output = BytesIO()
        with ZipFile(output, 'w') as archive:
            for body in bodies:
                archive.writestr('xl/sharedStrings.xml', body)
        return output

    monkeypatch.setattr(vaneck, '_MAX_MEMBER', 32)
    with pytest.raises(DataError, match='oversized'):
        vaneck.parse_holdings(worksheet(b'x'*33))
    with pytest.warns(UserWarning, match='Duplicate name'):
        duplicate = worksheet(b'<root/>', b'<root/>')
    with pytest.raises(DataError, match='duplicate'):
        vaneck.parse_holdings(duplicate)
    with pytest.raises(DataError, match='Unsupported'):
        vaneck.parse_holdings(worksheet(b'<!DOCTYPE test><test/>'))
