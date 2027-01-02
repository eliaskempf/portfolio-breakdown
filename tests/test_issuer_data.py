"""Offline issuer transport, identity and lifecycle checks."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from threading import Event
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor

import pandas as pd
import pytest
import yaml

from portfolio_app.funds import issuer_data
from portfolio_app.funds.etf import load_funds
from portfolio_app.funds.etf_discovery import ISHARES_CATALOG, ISHARES_GERMAN_CATALOG
from portfolio_app.funds.etf_refresh import RefreshCoordinator
from portfolio_app.funds.etf_setup import prepare_draft, save_draft
from portfolio_app.funds.etf_sources import SOURCES, download, install_snapshot, refresh_snapshot, retrieve_snapshot
from portfolio_app.funds.issuer_data import Holdings, read_document
from portfolio_app.funds.providers import amundi, dws, ishares, vaneck, vanguard
from portfolio_app.market import transport
from portfolio_app.market.acquisition import Capability, Failure, Gateway, Unavailable
from portfolio_app.market.feeds import Feeds, ISSUERS, POLICIES
from portfolio_app.portfolio.holdings import DataError
from test_etf_discovery import invented_isin
from test_etf_providers import AM_URL, FUND, SS_URL, VG_URL, StateStreetProvider, VanguardProvider, amundi_document
from test_etf_refresh import join
from test_etf_release_fixes import amundi_payload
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


def test_each_declared_issuer_operation_has_a_dispatch_path(monkeypatch, gateway):
    from portfolio_app.funds.etf_discovery import DWS_SITEMAP
    from portfolio_app.funds.providers import spdr

    monkeypatch.setattr(transport, '_open', lambda *a, **k: BytesIO(b'invented'))
    amundi_input = dict(json_body=amundi.request_body(FUND))
    stock = ishares.holdings_url('1234')
    metadata = stock.replace('component=holdings', 'component=keyFundFacts,fundamentalsAndRisk,exposureBreakdowns,listings')
    directory = [(ISHARES_CATALOG, {}), (metadata, {}), (DWS_SITEMAP, {}),
                 (spdr.CATALOG, {}), (vanguard.SITEMAP, {}), (amundi.API_URL, amundi_input)]
    export = [('iShares', stock, {}), ('Xtrackers', dws.SOURCE, {}),
              ('State Street/SPDR', 'https://www.ssga.com' + StateStreetProvider().link, {}),
              ('Amundi', amundi.API_URL, amundi_input), ('VanEck', vaneck.SOURCE, {}),
              ('Vanguard', vanguard.API_URL, dict(json_body={'query': vanguard.HOLDINGS_QUERY,
                  'variables': {'ids': ['1234'], 'cursor': None}}, request_headers={'x-consumer-id': 'uk2'}))]
    reached = set()
    for url, options in directory:
        reached.add((Capability.FUND, read_document(url, **options).source.provider))
    for provider, url, options in export:
        isin = 'IE00BMC38736' if provider == 'VanEck' else FUND
        result = read_document(url, holdings=Holdings(isin, provider, url), **options)
        reached.add((Capability.HOLDINGS, result.source.provider))
    assert reached == {key for key in POLICIES if key[0] in (Capability.FUND, Capability.HOLDINGS)}
    for capability, host in [(Capability.FUND, 'www.vaneck.com'), (Capability.HOLDINGS, 'www.ishares.com')]:
        provider = ISSUERS[host]
        result = Feeds(gateway).read(capability, provider.id, 'unused', 'unused', {provider: pytest.fail},
                                     validate=pytest.fail, ttl=0)
        assert result.failures[0].reason == Failure.UNSUPPORTED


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
        original, follower = first.result(), second.result()
        assert not original.cached and follower.cached
        assert follower == original.reused()
        assert follower.require() == original.require() == b'invented'
    assert len(calls) == 3
    result = read_document(url, holdings=expected)
    assert len(calls) == 4 and result.require() == b'invented' and not result.cached
    assert result.source.provider == 'blackrock' and result.source.origin == 'BlackRock'
    assert result.source.retrieved and result.source.basis == 'holdings'
    assert not result.source.coverage.observed


def test_reviewed_amundi_composition_uses_original_delivery_and_preserves_unchanged_files(
        tmp_path, monkeypatch, gateway):
    doc = amundi_document()
    now = datetime(2026, 1, 4, tzinfo=timezone.utc)
    calls = []

    def open_request(request, **kwargs):
        assert request.full_url == amundi.API_URL and json.loads(request.data) == amundi.request_body(FUND)
        calls.append(now)
        return BytesIO(json.dumps(doc).encode())

    gateway.now = lambda: now
    monkeypatch.setattr(transport, '_open', open_request)
    draft = prepare_draft(tmp_path, {'isin': FUND}, product_url=AM_URL)
    assert calls == [now] and draft.retrieved_at == calls[0].isoformat()
    assert not gateway._cache
    now += timedelta(hours=1)
    saved = save_draft(tmp_path, draft)
    manifest = saved.manifest_path
    loaded, = load_funds(manifest.parent)
    assert loaded.retrieved_at == saved.retrieved_at == calls[0].isoformat()
    assert loaded.as_of.isoformat() == '2026-01-02'
    assert 'compositionData' not in manifest.read_text()
    before = manifest.read_bytes(), manifest.stat().st_mtime_ns
    same = refresh_snapshot(loaded)
    assert len(calls) == 2 and same.retrieved_at == loaded.retrieved_at
    assert (manifest.read_bytes(), manifest.stat().st_mtime_ns) == before
    doc['products'][0]['composition']['totalNumberOfInstruments'] += 1
    with pytest.raises(DataError, match='Incomplete'):
        refresh_snapshot(same)
    assert len(calls) == 3 and manifest.read_bytes() == before[0]
    # A reviewed manual partial import keeps the supplied fractions and clears issuer provenance.
    csv = loaded.constituents.head(1).to_csv(index=False).encode()
    manual = prepare_draft(tmp_path, {'isin': FUND, 'name': 'Invented'}, content=csv, as_of=loaded.as_of)
    assert not manual.retrieved_at
    saved = save_draft(tmp_path, manual)
    assert saved.provider == 'manual' and saved.constituents.weight.item() == .05
    assert 'retrieved_at' not in yaml.safe_load(manifest.read_text())
    assert not load_funds(manifest.parent)[0].retrieved_at


def test_background_economic_fund_rechecks_each_operation_and_dates_each_publication(tmp_path, monkeypatch, gateway):
    doc = amundi_payload()
    now = datetime(2026, 1, 4, tzinfo=timezone.utc)
    gateway.now = lambda: now
    calls = []

    def open_request(request, **kwargs):
        assert request.full_url == amundi.API_URL and json.loads(request.data) == amundi.request_body()
        calls.append(now)
        return BytesIO(json.dumps(doc).encode())

    monkeypatch.setattr(transport, '_open', open_request)
    coordinator = RefreshCoordinator(now=lambda: now)
    holdings = pd.DataFrame([dict(isin=amundi.ISIN, shares=1.)])

    def run():
        funds = load_funds(tmp_path/'etfs')
        assert coordinator.schedule(tmp_path, holdings, funds, force=True)
        join(coordinator, tmp_path)
        return load_funds(tmp_path/'etfs')[0]

    first = run()
    assert calls == [now] and first.retrieved_at == now.isoformat()
    now += timedelta(minutes=5)
    product = doc['products'][0]
    product['breakDowns'][0]['breakDownData'][0]['adjustedWeight'] = .20
    changed = run()
    assert len(calls) == 2 and changed.retrieved_at == now.isoformat()
    assert changed.basket.weight.item() == .20 and changed.constituents.weight.item() == 1.
    now += timedelta(minutes=5)
    product['characteristics']['POSITION_AS_OF_DATE'] = '2026-01-03'
    latest = run()
    assert len(calls) == 3 and latest.retrieved_at == now.isoformat()
    archive = yaml.safe_load(latest.manifest_path.read_text())['holdings_history']['2026-01-02']
    assert archive['retrieved_at'] == changed.retrieved_at and archive['provider'] == 'Amundi'
    assert gateway.counts()[Capability.HOLDINGS, 'amundi', 'success'] == 3


def test_state_street_discovery_uses_the_strict_workbook_route_once_and_validates_body(
        tmp_path, monkeypatch, gateway):
    provider = StateStreetProvider()
    workbook = 'https://www.ssga.com' + provider.link

    def open_request(request, *, hosts, **kwargs):
        assert hosts == ({'www.ssga.com'} if request.full_url == SS_URL else ())
        return BytesIO(provider(request.full_url))

    monkeypatch.setattr(transport, '_open', open_request)
    fund = install_snapshot(tmp_path, FUND, product_url=SS_URL)
    assert fund.retrieved_at and provider.calls == [SS_URL, workbook]
    before = fund.manifest_path.read_bytes()
    provider.rows[5][3] = 'Unrelated metric'
    with pytest.raises(DataError, match='spreadsheet'):
        refresh_snapshot(fund)
    assert provider.calls == [SS_URL, workbook] * 2 and fund.manifest_path.read_bytes() == before
    provider.rows[1][1] = invented_isin(555)
    with pytest.raises(DataError, match='identity'):
        refresh_snapshot(fund)
    assert provider.calls == [SS_URL, workbook] * 3 and fund.manifest_path.read_bytes() == before
    assert gateway.counts()[Capability.HOLDINGS, 'ssga', 'success'] == 3


def test_candidate_reuse_checks_the_entire_request_and_selected_identity(monkeypatch):
    calls = []

    def open_request(request, **kwargs):
        calls.append(request.full_url)
        return BytesIO(json.dumps(amundi_document()).encode())

    monkeypatch.setattr(transport, '_open', open_request)
    selected = Holdings(FUND, 'Amundi', amundi.API_URL)
    body = amundi.request_body(FUND)
    documents = issuer_data.IssuerDocuments()
    for selection, options in [
        (Holdings(amundi.ISIN, 'Amundi', amundi.API_URL), body),
        (Holdings(FUND, 'iShares', amundi.API_URL), body),
        (selected, dict(body, extra='unknown')),
    ]:
        documents.candidate(selected, json_body=body)
        with pytest.raises(DataError):
            documents.holdings(selection, selection.url, json_body=options)
    assert calls == [amundi.API_URL] * 3


def test_amundi_catalogue_lookup_reuses_the_product_before_the_page_url_lookup(tmp_path):
    calls = []

    def fetch(url, **options):
        if url == amundi.API_URL:
            calls.append(url)
            return json.dumps(amundi_document()).encode()
        if url == issuer_data._AMUNDI_PAGE:
            calls.append(url)
            return AM_URL.encode()
        raise OSError

    fund = install_snapshot(tmp_path, FUND, fetch=fetch)
    assert calls == [amundi.API_URL, issuer_data._AMUNDI_PAGE]
    assert fund.provider == 'Amundi' and not fund.retrieved_at


@pytest.mark.parametrize('selection', [None, Holdings(FUND, 'Amundi', amundi.API_URL)])
def test_post_cooldown_does_not_affect_another_product_or_discovery_method(monkeypatch, selection, gateway):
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
            download(amundi.API_URL, json_body=first, holdings=selection)
    assert FUND not in repr(gateway._stops)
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


def test_vanguard_profile_and_paginated_holdings_are_distinct_public_queries(monkeypatch, gateway, tmp_path):
    provider = VanguardProvider()
    now = datetime(2026, 1, 4, tzinfo=timezone.utc)
    gateway.now = lambda: now

    def open_request(request, *, hosts, cookies, timeout):
        nonlocal now
        now += timedelta(seconds=1)
        assert hosts == {'www.vanguard.co.uk'} and not cookies
        assert request.get_method() == 'POST' and request.get_header('Content-type') == 'application/json'
        return BytesIO(provider(request.full_url, json_body=json.loads(request.data),
                                request_headers={'x-consumer-id': request.get_header('X-consumer-id')}))

    monkeypatch.setattr(transport, '_open', open_request)
    fund = install_snapshot(tmp_path, FUND, product_url=VG_URL)
    assert fund.isin == FUND and len(fund.constituents) == 3
    assert fund.retrieved_at == now.isoformat()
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
