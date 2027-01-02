"""Synthetic DataHub Core files and the one approved storage redirect."""
from datetime import date, datetime, timezone
from decimal import Decimal
from email.message import Message
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from portfolio_app.market import datahub, fixings, transport
from portfolio_app.market.acquisition import Capability, Failure, Gateway, Unavailable
from portfolio_app.market.feeds import DATAHUB_ECB, ECB_XML, POLICIES, Feeds, Policy
from portfolio_app.portfolio.holdings import DataError

SERIES = Capability.FIXING, 'EUR'
DAY = date(2025, 1, 2)
HEADER = ','.join(('date', *datahub._CODES))
FIRST = '1999-01-04,3.4567' + ',' * 40
SECOND = '2025-01-02,1.23450' + ',' * 6 + ',1.23459' + ',' * 33
SAMPLE = ('\n'.join((HEADER, FIRST, SECOND))+'\n').encode()


def test_exact_decimal_missing_and_renamed_currencies_keep_their_own_units():
    first = FIRST.split(',')
    for code, rate in [('ROL', '20000.0'), ('TRL', '10000'), ('ISK', '59.30')]:
        first[HEADER.split(',').index(code)] = rate
    sample = SAMPLE.replace(FIRST.encode(), ','.join(first).encode())
    fetch = Mock(return_value=sample)
    book = datahub.exchange_rates(fetch)
    fetch.assert_called_once_with('https://datahub.io/core/euro-exchange-rates/_r/-/data/daily.csv')
    assert str(book.rate(str(DAY), 'USD')) == '1.23450'
    assert str(book.rate(str(DAY), 'GBP')) == '1.23459'
    assert book.rate(str(DAY), 'JPY') is None
    assert book.rate('1999-01-04', 'RON') is book.rate('1999-01-04', 'TRY') is None
    assert str(book.rate('1999-01-04', 'ROL')) == '20000.0'
    assert str(book.rate('1999-01-04', 'TRL')) == '10000'


@pytest.mark.parametrize('bad', [
    '', HEADER, HEADER+'\n'+SECOND, HEADER+'\n'+FIRST+'\n'+FIRST,
    HEADER+'\n'+FIRST+'\n'+SECOND+'\n'+FIRST,
    HEADER+'\n'+FIRST+'\n'+SECOND[:-1], HEADER+'\n'+FIRST+'\n'+SECOND+',',
    *[SAMPLE.decode().replace(old, new) for old, new in [
        ('date', 'DATE'), ('USD,JPY', 'JPY,USD'), ('USD', 'EUR'), ('TRY', 'TRL'),
        ('2025-01-02', '9999-12-31'), ('2025-01-02', '20250102'), ('2025-01-02', '2025-02-29'),
        ('1999-01-04', '1999-01-05'), ('3.4567', ''), ('1.23459', '0'), ('1.23459', 'NaN'),
        ('1.23459', '1e50000'), ('1.23459', '-1'), ('1.23459', '1_2'), ('1.23459', ' 2'),
    ]],
])
def test_changed_schema_duplicates_dates_and_bad_cells_are_rejected(bad):
    with pytest.raises(DataError):
        datahub.exchange_rates(lambda url: bad.encode())


class Response(BytesIO):
    def __init__(self, url, fields):
        super().__init__(SAMPLE)
        self.url = url
        self.headers = fields

    def geturl(self):
        return self.url


def fixture(monkeypatch, *, target=datahub.STORAGE, status=302, header=None, again=False, direct=False):
    """Use the actual redirect handler, including its second wire reservation."""
    calls = []

    def builder(handler):
        def send(req, timeout):
            req.timeout = timeout
            calls.append((req.full_url, req.header_items(), timeout))
            if direct or len(calls) == 2 and not again:
                return Response(req.full_url, header or {})
            assert len(calls) <= 2
            fields = Message()
            for item in target if isinstance(target, tuple) else (target,):
                fields['Location'] = item
            return handler.http_error_302(req, BytesIO(), status, 'Moved', fields)
        handler.parent = SimpleNamespace(open=send)
        return handler.parent

    monkeypatch.setattr(transport, 'build_opener', builder)
    monkeypatch.setenv('PORTFOLIO_DATAHUB_PERSONAL', '1')
    now = datetime(2025, 1, 2, 20, tzinfo=timezone.utc)
    gateway = Gateway(now=lambda: now)
    reg = Feeds(gateway, {SERIES: Policy((DATAHUB_ECB,))})
    return reg, calls


def read(reg, code='USD', day=DAY, **kwargs):
    return fixings.dated_fixings(code, day.year, day, [str(day)], feeds=reg, **kwargs)


def test_one_redirect_one_full_file_and_new_projections(monkeypatch):
    reg, calls = fixture(monkeypatch)
    first, second = read(reg), read(reg, 'GBP')
    assert first.require() == {str(DAY): {'USD': Decimal('1.23450')}}
    assert second.require() == {str(DAY): {'GBP': Decimal('1.23459')}}
    assert second.cached and first.source.retrieved == second.source.retrieved
    assert first.source.origin == 'ECB' and first.source.provider == 'datahub-ecb'
    assert second.source.coverage.currency == 'GBP'
    assert [url for url, *_ in calls] == [datahub.URL, datahub.STORAGE]
    assert all(headers == [('User-agent', 'Portfolio local research')] for _, headers, _ in calls)
    assert 0 < calls[1][2] <= calls[0][2] <= 16


@pytest.mark.parametrize('options, sends', [
    ({'target': target}, 1) for target in (
        datahub.STORAGE+'?v=1', datahub.STORAGE+'#fragment', datahub.STORAGE+'?',
        datahub.STORAGE.replace('https://', 'http://'), datahub.STORAGE.replace('https://', 'https://x@'),
        datahub.STORAGE.replace('r2.', 'other.'), datahub.STORAGE.replace('/main/', '/other/'),
        datahub.STORAGE.replace('/main/', '/x/../main/'), datahub.STORAGE.replace('daily', 'monthly'),
        datahub.STORAGE.replace('cmy4', 'fake'), '/data/daily.csv', (datahub.STORAGE, datahub.STORAGE),
    )
] + [
    ({'status': 307}, 1), ({'direct': True}, 1), ({'again': True}, 2),
    ({'header': {'cache-control': 'private; no-store'}}, 2),
])
def test_changed_route_or_rights_fail_closed(monkeypatch, options, sends):
    reg, calls = fixture(monkeypatch, **options)
    result = read(reg)
    assert result.value is None and not reg.gateway._cache
    assert result.failures[-1].reason in (Failure.UNSUPPORTED, Failure.INVALID)
    assert len(calls) == sends


@pytest.mark.parametrize('options', [
    dict(cookies=True), dict(headers={'X-Anything': 'invented'}), dict(json_body={}),
    dict(redirects=False), dict(redirect_to=datahub.STORAGE+'?not-a-raw-file'),
    dict(redirect_to=datahub.URL),
])
def test_storage_route_is_anonymous_and_requires_two_distinct_urls(monkeypatch, options):
    monkeypatch.setattr(transport, '_open', pytest.fail)
    request = dict(hosts={'datahub.io', 'r2.datahub.io'}, limit=256, timeout=1, redirect_to=datahub.STORAGE)
    with pytest.raises(Unavailable, match='unsupported'):
        transport.get_bytes(datahub.URL, **{**request, **options})


def test_each_send_is_budgeted(monkeypatch):
    reg, calls = fixture(monkeypatch)
    def load():
        return transport.get_bytes(datahub.URL, hosts={'datahub.io', 'r2.datahub.io'}, limit=1024, timeout=3,
                                   redirect_to=datahub.STORAGE)
    answer = reg.read(*SERIES, 'test', 'ECB', {DATAHUB_ECB: load}, validate=pytest.fail, ttl=0, wire_limit=1)
    assert answer.value is None and answer.failures[-1].reason == Failure.BUDGET
    assert len(calls) == 1


def test_preconditions_and_access_do_not_override_enrollment_or_pins(monkeypatch):
    reg, calls = fixture(monkeypatch)
    assert DATAHUB_ECB in POLICIES[SERIES].candidates and DATAHUB_ECB not in POLICIES[SERIES].active
    for code, day in [('BGN', DAY), ('ISK', date(2018, 8, 10)), ('USD', date(2017, 8, 10)), ('TWD', DAY)]:
        assert read(reg, code, day).failures[-1].reason == Failure.UNSUPPORTED
    assert read(reg, pin=ECB_XML.id).failures[-1].reason == Failure.UNSUPPORTED
    monkeypatch.delenv('PORTFOLIO_DATAHUB_PERSONAL')
    assert read(reg, pin=DATAHUB_ECB.id).failures[-1].reason == Failure.UNSUPPORTED
    assert not calls
