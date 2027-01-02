"""Synthetic exchange and rate deliveries through the production routing layer."""
from dataclasses import replace
from datetime import date
from io import BytesIO
import json
from unittest.mock import MagicMock

import pytest

from portfolio_app.derivatives import derivative_market as exchange, eurex_quotes as delayed
from portfolio_app.derivatives.planning_contracts import planning_listing
from portfolio_app.market import feeds, transport
from portfolio_app.market.acquisition import Capability, Coverage, Failure, Gateway
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.studies import futures_market, futures_reference as references
from test_derivative_market import synthetic_statistics
from test_eurex_quotes import NOW, invented_response
from test_futures_comparison import synthetic_reference_html


@pytest.fixture
def deliveries(monkeypatch):
    registry = feeds.Feeds(Gateway(pause=lambda _: None))
    files, requests = {}, []
    for adapter in (exchange, delayed, references):
        monkeypatch.setattr(adapter, 'public_feeds', lambda: registry)

    def serve(request, **options):
        requests.append(request.full_url)
        assert 0 < options['timeout'] <= 30
        return BytesIO(files[request.full_url].encode())

    monkeypatch.setattr(transport, '_open', serve)
    return files, requests, registry


def test_one_product_publication_shared_across_three_features_and_two_maturities(deliveries):
    files, requests, registry = deliveries
    product = exchange.CATALOG['FMWN']
    day = date(2001, 1, 2)
    url = exchange._url(product, day)
    raw = synthetic_statistics()
    raw['header']['internal'] = raw['dataRows'][1]['other'] = 'invented-transient-field'
    files[url] = json.dumps(raw)
    files[product.source] = '<script data-product="33934">{"busDate":"20010102","productId":"33934"}</script>'
    front = exchange.fetch_settlement(exchange.make_contract('FMWN', '2001-03-16'), day)
    study = futures_market.fetch_contract_settlement(day, date(2001, 6, 15))
    planned = planning_listing('FMWN')
    assert (front.price, study['price']) == (410, 430)
    assert planned.prices == {'2001-03-16': 410, '2001-06-15': 430}
    assert front.observed_at == study['requested_at'] <= study['fetched_at']
    assert front.source == study['source'] == url
    assert requests == [url, product.source]
    report = exchange.statistics(product, day)
    assert report.source.provider == feeds.EUREX.id
    assert report.source.retrieved == study['fetched_at']
    assert 'invented-transient-field' not in repr(registry.gateway._cache)
    report.value['dataRows'].clear()
    assert len(exchange.statistics(product, day).value['dataRows']) == 2
    assert requests == [url, product.source]


@pytest.mark.parametrize(('day', 'error'), [
    (date(2001, 1, 4), exchange.SettlementNotPublished),
    (date(2001, 1, 1), exchange.SettlementUnavailable),
])
def test_unpublished_and_out_of_window_status_survive_suppression(deliveries, day, error):
    files, requests, _ = deliveries
    product = exchange.CATALOG['FMWN']
    url = exchange._url(product, day)
    files[url] = json.dumps(synthetic_statistics())
    contract = exchange.make_contract('FMWN', '2001-03-16')
    for _ in range(2):
        with pytest.raises(error):
            exchange.fetch_settlement(contract, day)
    assert requests == [url]


def test_wrong_product_attribute_or_convention_cannot_qualify(deliveries):
    product = exchange.CATALOG['FMWN']
    with pytest.raises(DataError):
        exchange.statistics_request(
            '<script data-product="321">{"busDate":"20010102","productId":"33934"}</script>', product)
    with pytest.raises(DataError):
        exchange.fetch_settlement(replace(exchange.make_contract('FMWN', '2001-03-16'),
                                          return_convention='price'), date(2001, 1, 2))
    assert deliveries[1] == []


@pytest.mark.parametrize('status', (200, 429))
def test_public_delayed_session_closes_once_and_never_retains_token(monkeypatch, deliveries, status):
    files, requests, registry = deliveries
    contract, meta, quote = invented_response()
    product = exchange.CATALOG[contract.product]
    day = date(2001, 1, 2)
    url = exchange._url(product, day)
    token = 'invented-transient-token'
    settings = dict(isin=product.product_isin, factsetHostUrl=delayed.HOST, connectionToken=token)
    files[product.source] = (
        '<script data-product="33934">' + json.dumps(settings) + '</script>'
        '<script data-product="33934">{"busDate":"20010102","productId":"33934"}</script>')
    files[url] = json.dumps(dict(synthetic_statistics(), dataRows=[dict(contractType='M', date='20261218')]))
    events = []
    replies = iter([dict(contracts=[dict(idNotation='invented-notation', idMaturityInterval=1,
                                       dateMaturity='2026-12-21')]), meta, quote])

    class Socket:
        def __init__(self, address, **options):
            assert address == 'wss://' + delayed.HOST + '/ws'
            assert 0 < options['open_timeout'] <= 10
            assert options['max_size'] == 2**20

        def __enter__(self):
            events.append('open')
            return self

        def __exit__(self, *exc):
            events.append('close')

        def send(self, raw):
            message = json.loads(raw)
            self.job = message.get('header', {}).get('id_job')
            if not self.job:
                assert message['token']['value']['b64'] == token
            events.append(self.job)

        def recv(self, timeout):
            assert 0 < timeout <= 10
            if not self.job:
                return json.dumps(dict(Message='Foundation::AuthenticationByTokenResponse'))
            return json.dumps(dict(header=dict(id_job=self.job), status_code=dict(value=status),
                                   body=dict(value=json.dumps(dict(data=next(replies))))))

    monkeypatch.setattr(delayed, '_SingleOrigin', Socket)
    for _ in range(2):
        if status == 429:
            with pytest.raises(DataError) as error:
                delayed.fetch_quote(contract, now=NOW)
            assert token not in str(error.value)
        else:
            assert delayed.fetch_quote(contract, now=NOW).price == 1000
    assert requests == [product.source, url]
    assert events == ['open', None, 1, *([2, 3] if status == 200 else []), 'close']
    assert token not in repr(registry.gateway._cache)
    assert token not in repr(registry.gateway._stops)


@pytest.mark.parametrize('status, expected', [(429, Failure.LIMITED), (403, Failure.DENIED)])
@pytest.mark.parametrize('stage', ['start', 'start error', 'session error', 'request error', 'data', 'other job'])
def test_public_quote_backoff_applies_to_the_next_contract(monkeypatch, deliveries, stage, status, expected):
    registry = deliveries[2]
    reply = {'status_code': {'value': status}}
    if 'error' in stage:
        reply['Message'] = 'Foundation::ErrorResponse'
    if stage in ('request error', 'data'):
        reply['header'] = {'id_job': 1}
    elif stage == 'other job':
        reply['header'] = {'id_job': 2}
        reply['status_code']['value'] = str(status)
    auth = {'Message': 'Foundation::AuthenticationByTokenResponse'}
    if stage == 'start':
        reply.update(auth)
    responses = [reply] if stage.startswith('start') else [auth, reply]
    socket = MagicMock()
    connection = socket.return_value.__enter__.return_value
    connection.recv.side_effect = [json.dumps(row) for row in responses]
    monkeypatch.setattr(delayed, '_SingleOrigin', socket)

    def read():
        with delayed.WebsiteSession('synthetic') as client:
            return client.get('customer/prices/get')

    for index, key in enumerate(('first', 'second')):
        result = registry.read(Capability.DELAYED, 'EUREX', (key,), 'delayed monthly contract',
                               {feeds.EUREX_WIDGET: read}, validate=lambda _: Coverage(),
                               ttl=30, retry=False)
        failure, = result.failures
        assert result.value is None and failure.reason == expected and failure.suppressed == bool(index)
    socket.assert_called_once()
    socket.return_value.__exit__.assert_called_once()
    assert connection.send.call_count == len(responses)


def test_quote_session_uses_only_the_matching_reply(monkeypatch):
    socket = MagicMock()
    connection = socket.return_value.__enter__.return_value
    connection.recv.side_effect = [
        json.dumps(dict(Message='Foundation::AuthenticationByTokenResponse', status_code={'value': 200})),
        json.dumps(dict(Message='Foundation::ErrorResponse', header={'id_job': 2}, status_code={'value': 404})),
        json.dumps(dict(header={'id_job': True}, status_code={'value': 200})),
        json.dumps(dict(header={'id_job': 0}, status_code={'value': 200})),
        json.dumps(dict(header={'id_job': 1}, status_code={'value': 200},
                        body={'value': json.dumps({'data': 'synthetic result'})})),
    ]
    monkeypatch.setattr(delayed, '_SingleOrigin', socket)
    with delayed.WebsiteSession('synthetic') as client:
        assert client.get('customer/prices/get') == 'synthetic result'


@pytest.mark.parametrize('reply', [
    dict(Message='Foundation::ErrorResponse', header={'id_job': 0}),
    dict(Message='Foundation::ErrorResponse', header={'id_job': 1}, status_code={'value': 200}),
    dict(header={'id_job': 1}),
    dict(header={'id_job': 1}, status_code=None),
    dict(header={'id_job': 1}, status_code={'value': []}),
])
def test_ambiguous_quote_response_does_not_authorize_another_read(monkeypatch, reply):
    socket = MagicMock()
    connection = socket.return_value.__enter__.return_value
    connection.recv.side_effect = [
        json.dumps(dict(Message='Foundation::AuthenticationByTokenResponse')), json.dumps(reply)]
    monkeypatch.setattr(delayed, '_SingleOrigin', socket)
    with pytest.raises(DataError), delayed.WebsiteSession('synthetic') as client:
        client.get('customer/prices/get')
    socket.return_value.__exit__.assert_called_once()


def test_current_estr_requires_prior_recent_date_and_preserves_delivery(deliveries, monkeypatch):
    files, requests, registry = deliveries
    # First exercise the page by itself. A speculative SDMX failure on
    # these dates would put the second half of the example in cooldown.
    registry.policies[Capability.BENCHMARK, 'snapshot'] = feeds.Policy((feeds.ECB_SNAPSHOT,))
    files[references.ECB_URL], files[references.IBKR_URL] = synthetic_reference_html()
    current = references._snapshot(date(2025, 1, 3))
    assert current.value == ('2025-01-02', .0125)
    assert current.source.provider == feeds.ECB_SNAPSHOT.id
    assert references._snapshot(date(2025, 1, 2)).value is None
    assert references._snapshot(date(2025, 1, 10)).value is None
    registry.policies[Capability.BENCHMARK, 'snapshot'] = feeds.Policy((feeds.ECB_SNAPSHOT, feeds.ECB_ESTR))
    monkeypatch.setattr('portfolio_app.market.rate_feeds.get_bytes',
                        lambda *a, **k: b'KEY,TIME_PERIOD,OBS_VALUE\nEST.B.EU000A2X2A25.WT,2025-01-09,1.24\n')
    alternative = references._snapshot(date(2025, 1, 10))
    assert alternative.value == ('2025-01-09', .0124)
    assert alternative.source.provider == feeds.ECB_ESTR.id
    assert alternative.source.fallback and len(requests) == 3


@pytest.mark.parametrize('where', ['meta', 'header', 'row', 'root'])
def test_eurex_never_accepts_a_conflicting_selected_day(deliveries, where):
    files, requests, _ = deliveries
    product = exchange.CATALOG['FMWN']
    day = date(2001, 1, 2)
    raw = synthetic_statistics()
    section = dict(meta=raw['meta'], header=raw['header'], row=raw['dataRows'][0], root=raw)[where]
    section['busDate'] = '20010103'
    url = exchange._url(product, day)
    files[url] = json.dumps(raw)
    for _ in range(2):
        with pytest.raises(DataError):
            exchange.fetch_settlement(exchange.make_contract('FMWN', '2001-03-16'), day)
    assert requests == [url]


def test_eurex_cannot_redirect_statistics_to_another_advertised_day(monkeypatch):
    from types import SimpleNamespace
    calls = []
    product = exchange.CATALOG['FMWN']
    day = date(2001, 1, 2)
    url = exchange._url(product, day)

    def opener(redirect):
        def send(request, timeout):
            request.timeout = timeout
            calls.append(request.full_url)
            next_url = exchange._url(product, date(2001, 1, 3))
            redirect.redirect_request(request, None, 302, 'other day', {}, next_url)
            pytest.fail('A dated request followed a redirect')
        return SimpleNamespace(open=send)

    monkeypatch.setattr(transport, 'build_opener', opener)
    with pytest.raises(DataError):
        exchange.fetch_settlement(exchange.make_contract('FMWN', '2001-03-16'), day)
    assert calls == [url]
