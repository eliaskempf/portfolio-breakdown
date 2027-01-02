"""Synthetic blocks of independent currencies delivered in one public request."""
from datetime import date, datetime, timezone
from decimal import Decimal
import json
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from portfolio_app.market import feeds, fixing_mirrors as mirrors, fixings
from portfolio_app.market.acquisition import Capability, Failure, Gateway, Unavailable, fresh_request
from portfolio_app.portfolio.holdings import DataError


CODES = tuple('AUD BRL CAD CNY CZK DKK HKD HUF IDR ILS INR ISK KRW MXN MYR NOK NZD '
              'PHP PLN RON SEK SGD THB TRY ZAR'.split())
START = date(2025, 12, 25)
TODAY = date(2026, 1, 2)
NOW = datetime(2026, 1, 2, 18, tzinfo=timezone.utc)
DAY = TODAY.isoformat()
BEFORE = '2025-12-31'
EARLIER = '2025-12-24'
FX = Capability.FIXING, 'EUR'


def precision(code):
    if code in {'HUF', 'IDR', 'ISK', 'KRW'}:
        return 2
    return 3 if code in {'CZK', 'PHP', 'THB'} else 4


def bulletin(*, missing=()):
    def field(name, values):
        return name + ';' + ';'.join(value + ';' for value in values)

    def series(code):
        return f'BBEX3.D.{code}.EUR.BB.AC.000'

    lines = [
        ';' + ';'.join(series(c) + ';' + series(c) + '_FLAGS' for c in CODES),
        field('Einheit', CODES), field('Dezimalstellen', (str(precision(c)) for c in CODES)),
        field('Format der Zeitangabe', ['P1D'] * len(CODES)), field('Dimension', ['Eins'] * len(CODES)),
        field('Quelle', ['Europäische Zentralbank (EZB).'] * len(CODES)),
        field('2025-12-25', ['.'] * len(CODES)),
    ]
    for day, offset in ((BEFORE, 0), (DAY, 1)):
        numbers = ['.' if day == DAY and c in missing else f'{i + offset},' + '1' * precision(c)
                   for i, c in enumerate(CODES, 1)]
        lines.append(field(day, numbers))
    return '\n'.join(lines)


def points(*, missing=()):
    return [dict(date=d, base='EUR', quote=c, rate=i + offset)
            for d, offset in [(EARLIER, 100), (BEFORE, 0), (DAY, 1)]
            for i, c in enumerate(CODES, 1) if d != DAY or c not in missing]


def document(bank, missing=()):
    return (bulletin(missing=missing) if bank else json.dumps(points(missing=missing))).encode()


def delivery(bank):
    return feeds.BUNDESBANK_BASKET if bank else feeds.FRANKFURTER_BASKET


def registry(*active):
    return feeds.Feeds(Gateway(now=lambda: NOW, pause=lambda _: None), {FX: feeds.Policy(active)})


@pytest.mark.parametrize('adapter', [mirrors.bundesbank_basket, mirrors.frankfurter_basket])
@pytest.mark.parametrize('start,end', [
    (START, date(2025, 12, 31)), (date(2025, 12, 24), TODAY), (date(2016, 12, 25), date(2017, 1, 1)),
    (START, date.max), ('2025-12-25', TODAY), (START, START), (TODAY, START),
])
def test_outside_the_annual_window_does_not_send(adapter, start, end):
    fetch = Mock()
    with pytest.raises(DataError):
        adapter(start, end, fetch)
    fetch.assert_not_called()


@pytest.mark.parametrize('bank', [True, False])
def test_reviewed_request_and_no_invented_start_day(bank):
    fetch = Mock(return_value=document(bank))
    adapter = mirrors.bundesbank_basket if bank else mirrors.frankfurter_basket
    table = adapter(START, TODAY, fetch)
    assert set(table) == {BEFORE, DAY}
    assert set(table[DAY]) == set(CODES) == fixings._EXR_CODES - {'USD', 'GBP', 'JPY', 'CHF'}
    assert table[DAY]['AUD'] == Decimal('2.1111' if bank else '2')
    assert table[BEFORE]['HUF'] == Decimal('8.11' if bank else '8')
    assert table[DAY]['THB'] == Decimal('24.111' if bank else '24')
    fetch.assert_called_once()
    url = urlsplit(fetch.call_args.args[0])
    assert url.scheme == 'https' and not url.fragment
    if bank:
        assert url.netloc == 'api.statistiken.bundesbank.de'
        assert url.path == '/rest/data/BBEX3/D.' + '+'.join(CODES) + '.EUR.BB.AC.000'
        assert parse_qs(url.query) == dict(startPeriod=[str(START)], endPeriod=[DAY], format=['bbk_csv'], lang=['de'])
    else:
        assert url.netloc == 'api.frankfurter.dev' and url.path == '/v2/rates'
        assert parse_qs(url.query) == {'providers': ['ecb'], 'base': ['eur'], 'quotes': [','.join(CODES).lower()],
                                       'from': [str(START)], 'to': [DAY]}


@pytest.mark.parametrize('before,after', [
    ('BBEX3.D.BRL.', 'BBEX3.D.AUD.'), ('ZAR.EUR.', 'JPY.EUR.'), ('THB.EUR.', 'THB.USD.'),
    (';BRL;', ';CAD;'), (';Eins;', ';Tausend;'), (';P1D;', ';P1M;'), ('(EZB).', '(Other).'),
    ('Dezimalstellen;4;', 'Dezimalstellen;3;'), (';1,1111;', ';1,111;'),
    (';8,11;;', ';8,11;Bemerkung;'), (';1,1111;', ';0,0000;'), (DAY, BEFORE),
    ('2025-12-25', '2025-12-24'), (';25,1111;', ';25,1111'),
])
def test_bank_rejects_misbound_incomplete_or_flagged_cells(before, after):
    raw = bulletin()
    assert before in raw
    with pytest.raises(DataError):
        mirrors.bundesbank_basket(START, TODAY, lambda _: raw.replace(before, after, 1).encode())


@pytest.mark.parametrize('change', [
    {'quote': 'USD'}, {'base': 'JPY'}, {'provider': 'blend'}, {'quote': 'BRL'},
    {'date': '2025-12-23'}, {'rate': False}, {'rate': 0}, {'rate': None}, {'rate': '1'},
])
def test_earlier_population_is_validated_even_if_whole_row_is_clipped(change):
    rows = points()
    rows[0].update(change)
    with pytest.raises(DataError):
        mirrors.frankfurter_basket(START, TODAY, lambda _: json.dumps(rows).encode())


@pytest.mark.parametrize('bank', [True, False])
@pytest.mark.parametrize('force', [True, False])
def test_all_eligible_currencies_share_one_publication_and_project_independently(bank, force, monkeypatch):
    src = delivery(bank)
    control = registry(src)
    monkeypatch.setattr(fixings, 'public_feeds', lambda: control)
    fetch = Mock(return_value=document(bank, {'CAD'}))
    monkeypatch.setattr(fixings, 'get_bytes', fetch)
    batch = fixings.FixingBatch() if force else control
    with fresh_request(force):
        for i, c in enumerate(('CAD', *CODES)):
            report = fixings.dated_fixings(c, 2026, TODAY, [DAY], feeds=batch)
            if c == 'CAD':
                assert report.value is None and report.failures[-1].reason == Failure.INCOMPLETE
                continue
            assert report.cached and report.source.provider == src.id
            assert report.source.origin == 'ECB' and report.source.coverage.currency == c
            assert set(report.value) == {BEFORE, DAY}
            assert all(set(r) == {c} for r in report.value.values())
            assert report.value[DAY][c] == Decimal(f'{i + 1}.' + '1' * precision(c) if bank else i + 1)
    fetch.assert_called_once()
    assert fetch.call_args.kwargs['redirects'] is False
    assert fetch.call_args.kwargs['hosts'] == {urlsplit(fetch.call_args.args[0]).hostname}
    assert fetch.call_args.kwargs['limit'] == 1024**2


@pytest.mark.parametrize('bank', [True, False])
def test_distinct_qualification_and_pin_with_shared_host_on_denial(bank, monkeypatch):
    src = delivery(bank)
    single = feeds.BUNDESBANK if bank else feeds.FRANKFURTER
    assert src != single and src.scope == single.scope
    fetch = Mock(side_effect=Unavailable(Failure.DENIED))
    monkeypatch.setattr(fixings, 'get_bytes', fetch)
    for route, c, year in [(single, 'AUD', 2026), (src, 'JPY', 2026), (src, 'BGN', 2025),
                           (src, 'AUD', 2017), (src, 'ISK', 2018), (src, 'RUB', 2021)]:
        answer = fixings.dated_fixings(c, year, TODAY, [f'{year}-01-01'], feeds=registry(route), pin=route.id)
        assert answer.value is None and answer.failures[-1].reason == Failure.UNSUPPORTED
    if bank:
        assert fixings.dated_fixings('CAD', 2018, TODAY, ['2018-01-02'], feeds=registry(src)).value is None
    fetch.assert_not_called()
    joint = registry(src, single)
    first = fixings.dated_fixings('CAD', 2026, TODAY, [DAY], feeds=joint)
    second = fixings.dated_fixings('JPY', 2026, TODAY, [DAY], feeds=joint)
    assert first.failures[0].reason == second.failures[0].reason == Failure.DENIED
    assert second.failures[0].suppressed
    fetch.assert_called_once()


@pytest.mark.parametrize('bank', [True, False])
def test_a_mirror_cannot_overrule_known_official_history_or_claim_a_missing_day(bank, monkeypatch):
    src = delivery(bank)
    monkeypatch.setattr(fixings, '_bulk_xml', lambda: {BEFORE: {'AUD': Decimal('3')}})
    monkeypatch.setattr(fixings, 'get_bytes', lambda *a, **k: document(bank))
    control = registry(feeds.ECB_XML, src)
    report = fixings.dated_fixings('AUD', 2026, TODAY, ['2026-01-01', DAY], feeds=control)
    assert report.value is None
    assert [f.reason for f in report.failures] == [Failure.INCOMPLETE, Failure.CONFLICT]
    assert [f.provider for f in report.failures] == [feeds.ECB_XML.id, src.id]
