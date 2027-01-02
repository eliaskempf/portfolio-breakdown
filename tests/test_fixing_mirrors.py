"""Invented observations and local transport doubles only."""
from datetime import date
from decimal import Decimal
import json
from unittest.mock import Mock
from urllib.parse import parse_qs, urlparse

import pytest

from portfolio_app.market.fixing_mirrors import bundesbank, frankfurter
from portfolio_app.portfolio.holdings import DataError


START, END = date(2024, 3, 1), date(2024, 3, 4)
SERIES = 'BBEX3.D.USD.EUR.BB.AC.000'
HEADER = f'"";{SERIES};{SERIES}_FLAGS\n'
PREAMBLE = ('"";"Example series; foreign units per euro";\nDezimalstellen;4;\n'
            'Dimension;Eins;\nEinheit;USD;\nFormat der Zeitangabe;P1D;\n'
            'Quelle;Europäische Zentralbank (EZB).;\n')
OBS = '2024-03-01;0,8123;'
POINT = dict(date='2024-03-01', base='EUR', quote='USD', rate=0.8123)


@pytest.mark.parametrize('currency', ['USD', 'CHF', 'JPY', 'GBP'])
def test_same_daily_observations_and_omitted_missing_dates(currency):
    digits = {'GBP': 5, 'JPY': 2}.get(currency, 4)
    rate = Decimal('0.81')
    bank = (HEADER + PREAMBLE + f'2024-03-01;{rate:.{digits}f};'.replace('.', ',')
            + '\n2024-03-02;.;Missing\n2024-03-03;...;\n2024-03-04;2,' + '0' * digits + ';')
    bank = bank.replace('USD', currency).replace('Dezimalstellen;4', f'Dezimalstellen;{digits}')
    fetch_bank = Mock(return_value=bank.encode('utf-8-sig'))
    mirror = [dict(POINT, quote=currency, rate=float(rate)), dict(POINT, quote=currency, date=str(END), rate=2)]
    fetch_mirror = Mock(return_value=json.dumps(mirror).encode())
    expected = {str(START): {currency: rate}, str(END): {currency: Decimal(2)}}
    assert bundesbank(currency, START, END, fetch_bank) == expected
    assert frankfurter(currency, START, END, fetch_mirror) == expected
    fetch_bank.assert_called_once()
    fetch_mirror.assert_called_once()
    url = urlparse(fetch_bank.call_args.args[0])
    assert url.scheme == 'https' and url.netloc == 'api.statistiken.bundesbank.de'
    assert url.path == f'/rest/data/BBEX3/D.{currency}.EUR.BB.AC.000'
    assert parse_qs(url.query) == {'startPeriod': [str(START)], 'endPeriod': [str(END)],
                                    'format': ['bbk_csv'], 'lang': ['de']}
    url = urlparse(fetch_mirror.call_args.args[0])
    assert url.scheme == 'https' and url.netloc == 'api.frankfurter.dev' and url.path == '/v2/rates'
    assert parse_qs(url.query) == {'providers': ['ecb'], 'base': ['eur'], 'quotes': [currency.lower()],
                                   'from': [str(START)], 'to': [str(END)]}


@pytest.mark.parametrize('adapter', [bundesbank, frankfurter])
@pytest.mark.parametrize('currency,start,end', [
    ('EUR', START, END), ('USD+GBP', START, END), ('usd', START, END), ('CAD', START, END),
    ('USD', END, START), ('JPY', '2024-03-01', END), ('CHF', START, date.max),
    ('GBP', date(1999, 1, 3), END)])
def test_unverified_scope_is_rejected_before_fetch(adapter, currency, start, end):
    with pytest.raises(DataError):
        adapter(currency, start, end, lambda _: pytest.fail('Unexpected transport'))


@pytest.mark.parametrize('adapter', [bundesbank, frankfurter])
def test_gateway_owns_transport_failures(adapter):
    fetch = Mock(side_effect=TimeoutError)
    with pytest.raises(TimeoutError):
        adapter('USD', START, END, fetch)
    fetch.assert_called_once()


@pytest.mark.parametrize('body', [
    HEADER + OBS, HEADER + PREAMBLE.replace('Dezimalstellen;4;', 'Dezimalstellen;5;') + OBS,
    HEADER + PREAMBLE.replace('Europäische Zentralbank (EZB).', 'Other') + OBS,
    HEADER + PREAMBLE.replace('Einheit;USD;', 'Einheit;USD;Provisional') + OBS,
    *[HEADER + PREAMBLE.replace(line, '') + OBS for line in PREAMBLE.splitlines(keepends=True)[1:]],
    *[HEADER + PREAMBLE + line + OBS for line in PREAMBLE.splitlines(keepends=True)[1:]],
    HEADER.replace('USD', 'GBP') + OBS, HEADER.replace('D.USD.EUR', 'D.EUR.USD') + OBS,
    HEADER.replace('BB.AC', 'BB.ZZ') + OBS, HEADER.replace('_FLAGS', '') + OBS,
    HEADER + HEADER + OBS, HEADER + PREAMBLE.replace('Eins', 'Tausend') + OBS,
    HEADER + PREAMBLE.replace('P1D', 'P1M') + OBS, HEADER + PREAMBLE.replace('USD', 'CHF') + OBS,
])
def test_bundesbank_rejects_malformed_or_ambiguous_series(body):
    with pytest.raises(DataError):
        bundesbank('USD', START, END, lambda _: body.encode())


@pytest.mark.parametrize('body', [
    OBS + '\n' + OBS, '2024-03-01;.;Missing\n' + OBS, '2024-03-02;.;', OBS + 'Provisional',
    OBS[:-1], OBS + ';', OBS.replace(',', '.'), OBS.replace('0,8123', '1.000,23'),
    OBS.replace('0,8123', '-1,0000'), OBS.replace('0,8123', 'NaN'), OBS.replace('0,8123', '0,0000'),
    OBS.replace('0,8123', '0,812'), OBS.replace('0,8123', '0,81230'),
    OBS.replace('03-01', '02-30'), OBS.replace('03-01', '03-05'),
    OBS.replace('2024-03-01', '') + '\n' + OBS, 'bad date;2;\n' + OBS, OBS + '\n2024-03-04;"oops',
])
def test_bundesbank_rejects_invalid_values_with_valid_metadata(body):
    with pytest.raises(DataError):
        bundesbank('USD', START, END, lambda _: (HEADER + PREAMBLE + body).encode())


@pytest.mark.parametrize('bad', [
    dict(quote='GBP'), dict(base='USD', quote='EUR'), dict(provider='other'), dict(providers=['ecb', 'other']),
    dict(date='2024-03-05'), dict(date='2024-02-29'), dict(date='2024-02-30'), dict(date='20240304'),
    dict(rate=None), dict(rate='1.1'), dict(rate=0), dict(rate=-1), dict(rate=True),
    dict(rate=float('nan')), dict(rate=float('inf'))])
def test_frankfurter_rejects_mismatches_and_bad_numbers(bad):
    payload = json.dumps([dict(POINT, **bad)]).encode()
    with pytest.raises(DataError):
        frankfurter('USD', START, END, lambda _: payload)


def test_frankfurter_rejects_duplicate_days_fields_and_wrong_schema():
    duplicate = json.dumps([POINT]).replace('"EUR"', '"USD","base":"EUR"')
    for payload in [json.dumps([POINT, POINT]), duplicate, '[]', '{}', '[1]', '[{}]', '[']:
        with pytest.raises(DataError):
            frankfurter('USD', START, END, lambda _: payload.encode())


def test_frankfurter_clips_exactly_one_previous_publication_at_a_closed_start():
    rows = [dict(POINT, date=stamp) for stamp in ('2025-12-24', '2025-12-29', '2025-12-30')]
    result = frankfurter('USD', date(2025, 12, 25), date(2025, 12, 30), lambda _: json.dumps(rows).encode())
    assert list(result) == ['2025-12-29', '2025-12-30']


@pytest.mark.parametrize('days', [
    ('2025-12-24',), ('2025-12-24', '2025-12-25'), ('2025-12-24', '2025-12-24', '2025-12-29'),
    ('2025-12-17', '2025-12-29'), ('2025-12-29', '2025-12-24'), ('2025-12-24', '2025-12-31'),
])
def test_earlier_observation_does_not_authorize_unbounded_or_empty_mirror_data(days):
    rows = [dict(POINT, date=stamp) for stamp in days]
    with pytest.raises(DataError):
        frankfurter('USD', date(2025, 12, 25), date(2025, 12, 30), lambda _: json.dumps(rows).encode())
