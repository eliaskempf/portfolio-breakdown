"""Local broker and public table boundaries with synthetic transports only."""
from decimal import Decimal
import json
from types import SimpleNamespace

import pytest

from portfolio_app.derivatives import contract_margin as tables
from portfolio_app.derivatives import margin_sources as broker
from portfolio_app.market import service
from portfolio_app.market.acquisition import Capability, Gateway
from portfolio_app.market.feeds import Feeds, IBKR_TABLE
from portfolio_app.portfolio.holdings import DataError
from test_futures_comparison import synthetic_reference_html
from test_margin_sources import STAMP, summary


@pytest.fixture
def portal(monkeypatch):
    """Pretend TLS and HTTP peer, recording only invented request parameters."""
    fake = SimpleNamespace(now=0., calls=[], closed=0, ip='::1', status=200, headers={}, length=0,
                           body=None, admission=service._new_admission(), handshake=0., timeouts=[], chunks=None)
    context = object()

    def create_context(*, cafile):
        assert cafile == 'invented.pem'
        return context

    class Connection:
        def __init__(self, host, port, **kwargs):
            assert (host, port) == ('localhost', 5000)
            assert kwargs == dict(timeout=5, context=context)

        def connect(self):
            fake.now += fake.handshake
            self.sock = SimpleNamespace(getpeername=lambda: (fake.ip, 5000), settimeout=fake.timeouts.append)

        def request(self, method, path):
            assert method == 'GET'
            fake.calls.append(path)

        def getresponse(self):
            if fake.chunks is not None:
                def read1(limit):
                    fake.now += 2.
                    return fake.chunks.pop(0)
                return SimpleNamespace(status=200, read1=read1, length=0)

            def read(limit):
                assert limit == 2_000_001
                if isinstance(fake.body, Exception):
                    raise fake.body
                if fake.body is not None:
                    return fake.body[:limit]
                if fake.calls[-1].endswith('/accounts'):
                    return b'[{"accountId":"SYNTHETIC"}]'
                return json.dumps(summary()).replace('300', '300.0000000000000001', 1).encode()
            return SimpleNamespace(status=fake.status, headers=fake.headers, read=read, length=fake.length)

        def close(self):
            fake.closed += 1

    monkeypatch.setattr(service, '_ADMISSION', fake.admission)
    monkeypatch.setenv('IBKR_GATEWAY_CA', 'invented.pem')
    monkeypatch.setattr(broker.ssl, 'create_default_context', create_context)
    monkeypatch.setattr(broker, 'HTTPSConnection', Connection)
    monkeypatch.setattr(broker, 'monotonic', lambda: fake.now)
    return fake


def test_local_reads_use_only_two_paths_and_never_replay_a_previous_result(portal):
    for bad in ('../accounts', 'id/summary', 'id?s', None):
        with pytest.raises(DataError):
            broker.broker_snapshot(bad, now=STAMP)
    assert broker.gateway_accounts() == ('SYNTHETIC',)
    assert broker.broker_snapshot('SYNTHETIC', now=STAMP).initial == Decimal('300.0000000000000001')
    portal.body = json.dumps(summary()).encode()
    assert broker.broker_snapshot('SYNTHETIC', now=STAMP).initial == 300
    assert portal.calls == ['/v1/api/portfolio/accounts', '/v1/api/portfolio/SYNTHETIC/summary',
                            '/v1/api/portfolio/SYNTHETIC/summary']
    assert portal.closed == 3
    assert 'SYNTHETIC' not in repr(vars(portal.admission))


def test_local_quota_is_shared_across_calls_without_caching_accounts(portal):
    assert broker.gateway_accounts() == ('SYNTHETIC',)
    portal.now = 4.99
    with pytest.raises(DataError):
        broker.gateway_accounts()
    portal.now = 5
    portal.body = b'[{"accountId":"OTHER"}]'
    assert broker.gateway_accounts() == ('OTHER',)
    assert len(portal.calls) == 2
    portal.now = 6
    portal.body = None
    for _ in range(10):
        broker.broker_snapshot('SYNTHETIC', now=STAMP)
    with pytest.raises(DataError):
        broker.broker_snapshot('SYNTHETIC', now=STAMP)
    assert len(portal.calls) == 12
    portal.now = 7
    assert broker.broker_snapshot('SYNTHETIC', now=STAMP).maintenance == 205


def test_local_account_window_begins_at_send_after_tls(portal):
    portal.handshake = 3.
    assert broker.gateway_accounts() == ('SYNTHETIC',)
    assert portal.timeouts == [2., 2.]
    portal.handshake = 0.
    portal.now = 5.
    with pytest.raises(DataError):
        broker.gateway_accounts()
    assert len(portal.calls) == 1
    portal.now = 8.
    assert broker.gateway_accounts() == ('SYNTHETIC',)


def test_local_deadline_limits_tls_and_slow_body(portal):
    portal.handshake = 5.
    with pytest.raises(DataError):
        broker.gateway_accounts()
    assert not portal.calls
    portal.handshake = 0.
    portal.chunks = [b'[', b' ', b' ', b'{"accountId":"SYNTHETIC"}]', b'']
    with pytest.raises(DataError):
        broker.gateway_accounts()
    assert len(portal.chunks) == 2
    assert len(portal.calls) == 1 and portal.closed == 2


@pytest.mark.parametrize(('status', 'delay', 'hint'), [
    (401, 60, 1), (429, 600, 5), (429, 900, 900), (503, 90, 90), (503, 60, 0),
])
def test_local_access_failures_suppress_both_endpoints_without_a_retry(portal, status, delay, hint):
    portal.status = status
    portal.headers = {'Retry-After': str(hint)}
    with pytest.raises(DataError):
        broker.broker_snapshot('SYNTHETIC', now=STAMP)
    portal.status = 200
    portal.now = delay - .1
    with pytest.raises(DataError):
        broker.gateway_accounts()
    assert len(portal.calls) == portal.closed == 1
    portal.now = delay
    assert broker.gateway_accounts() == ('SYNTHETIC',)
    assert len(portal.calls) == 2


@pytest.mark.parametrize('bad', [
    dict(ip='192.0.2.1'), dict(length=1),
    dict(body=TimeoutError('SYNTHETIC')), dict(body=b'{SYNTHETIC'),
    dict(status=302, headers={'Location': 'https://example.invalid/SYNTHETIC'}), dict(status=403),
])
def test_local_transport_rejects_unsafe_responses_and_discards_details(portal, bad, caplog):
    vars(portal).update(bad)
    with pytest.raises(DataError) as error:
        broker.broker_snapshot('SYNTHETIC', now=STAMP)
    assert 'SYNTHETIC' not in str(error.value) + caplog.text + repr(vars(portal.admission))
    assert len(portal.calls) == (0 if 'ip' in bad else 1)
    assert portal.closed == 1


def test_oversized_valid_json_is_never_accepted_as_a_truncated_snapshot(portal):
    portal.body = json.dumps(summary()).encode().ljust(2_000_001)
    with pytest.raises(DataError):
        broker.broker_snapshot('SYNTHETIC', now=STAMP)
    assert portal.closed == 1


@pytest.mark.parametrize(('field', 'extra'), [
    ('"accountcode":', '"accountcode": {"value":"OTHER"},'),
    ('"value":', '"value":"OTHER",'),
    ('"initmarginreq":', '"initmarginreq": null,'),
    ('"currency":', '"currency":"USD",'),
    ('"timestamp":', '"timestamp":1,'),
    ('"amount":', '"amount":9999,'),
    ('"amount":', r'"\u0061mount":9999,'),
    ('"amount":', '"ignored":NaN,'),
])
def test_ambiguous_summary_never_reaches_review_or_leaks_details(portal, caplog, field, extra):
    portal.body = json.dumps(summary()).replace(field, extra + field, 1).encode()
    with pytest.raises(DataError) as error:
        broker.broker_snapshot('SYNTHETIC', now=STAMP)
    with pytest.raises(DataError):
        broker.gateway_accounts()
    assert 'SYNTHETIC' not in str(error.value) + caplog.text + repr(vars(portal.admission))
    assert len(portal.calls) == portal.closed == 1


def test_duplicate_account_identity_rejects_the_whole_account_list(portal):
    portal.body = b'[{"accountId":"ONE"}, {"accountId":"OTHER","accountId":"SYNTHETIC"}]'
    with pytest.raises(DataError):
        broker.gateway_accounts()
    assert len(portal.calls) == portal.closed == 1


@pytest.fixture
def public(monkeypatch):
    fake = SimpleNamespace(now=0., calls=[], body=synthetic_reference_html()[1].encode())
    feed = Feeds(Gateway(clock=lambda: fake.now, pause=lambda seconds: None))
    cache = tables.PublicMargins(clock=lambda: fake.now)

    def fetch(url, *, hosts, timeout, limit, headers, redirects):
        assert not redirects
        assert hosts == {'www.interactivebrokers.ie'}
        assert (timeout, limit) == (8, 5_000_000)
        fake.calls.append(url)
        return fake.body

    monkeypatch.setattr(tables, 'public_feeds', lambda: feed)
    monkeypatch.setattr(tables, 'get_bytes', fetch)
    monkeypatch.setattr(tables, 'public_margins', cache)
    fake.feed = feed
    fake.cache = cache
    yield fake
    cache._pool.shutdown()


def test_one_table_for_background_views_and_reference_downloads(public):
    assert public.cache.read() == (None, True, False)
    public.cache._task.result(timeout=3)
    book, pending, failed = public.cache.read()
    assert not pending and not failed
    first = tables.download_overnight()
    assert book == first and public.calls == [tables.IBKR_URL]
    assert public.feed.gateway.counts()[Capability.MARGIN, IBKR_TABLE.id, 'hit'] == 1
    first.rates.clear()
    book.rates.clear()
    assert tables.download_overnight().rates['FMWN', 1].initial == 2000
    assert public.cache.read()[0].rates['FMWN', -1].initial == 1800
    public.body = public.body.replace(b'2000', b'2200')
    refreshed = tables.download_overnight(refresh=True)
    assert refreshed.rates['FMWN', 1].initial == 2200
    assert public.cache.read() == (refreshed, False, False)
    assert len(public.calls) == 2
    public.now += 3600
    assert public.cache.read() == (refreshed, True, False)
    public.cache._task.result(timeout=3)
    assert len(public.calls) == 3


def test_unrelated_intraday_table_cannot_replace_the_displayed_estimate(public):
    current = tables.download_overnight()
    overnight = public.body.replace(b'FMWN', b'FXXP')
    intraday = public.body.replace(b'Exchange', b'Market').replace(b'Overnight', b'Intraday')
    public.body = overnight + intraday.replace(b'2000', b'200').replace(b'1500', b'150')
    assert public.cache.read(refresh=True) == (current, True, False)
    partial = public.cache._task.result(timeout=3)
    assert set(partial.rates) == {('FXXP', 1), ('FXXP', -1)}
    assert public.cache.read() == (current, False, True)
    assert tables.download_overnight() == partial
    assert len(public.calls) == 2


def test_invalid_public_refresh_keeps_only_the_displayed_estimate(public):
    current = tables.download_overnight()
    public.body = b'<html>unavailable</html>'
    assert public.cache.read(refresh=True) == (current, True, False)
    with pytest.raises(DataError):
        public.cache._task.result(timeout=3)
    assert public.cache.read() == (current, False, True)
    with pytest.raises(DataError):
        tables.download_overnight(refresh=True)
    assert len(public.calls) == 2
