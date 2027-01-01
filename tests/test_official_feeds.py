"""Synthetic public-feed shapes. No saved responses or network access."""
from datetime import date
from decimal import Decimal
import json
from urllib.parse import parse_qs, urlparse
from unittest.mock import Mock

import pytest

from portfolio_app.market.official_feeds import ecb_exr, sonia_xml, sofr_ofr, treasury_xml
from portfolio_app.market.option_market import model_rate
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.taxes.tax_evidence import to_eur

FIRST, LAST = date(2024, 3, 1), date(2024, 3, 4)
HEADER = 'KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE'
ROW = 'EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2024-03-01,2.50'


def test_exr_preserves_direction_and_missing_values_without_filling():
    payload = '\n'.join([HEADER, ROW, ROW.replace('USD', 'GBP').replace('2.50', '0.50'),
                         ROW.replace('03-01', '03-04').replace('2.50', '')])
    fetch = Mock(return_value=payload.encode('utf-8-sig'))
    rates = ecb_exr(fetch)
    assert rates == {'2024-03-01': {'USD': Decimal('2.50'), 'GBP': Decimal('0.50')}}
    assert to_eur(Decimal('25'), 'USD', '2024-03-04', rates) == Decimal(10)
    fetch.assert_called_once()
    assert '/EXR/D..EUR.SP00.A?' in fetch.call_args.args[0]


@pytest.mark.parametrize('bad', [
    ROW.replace('D.USD', 'D.GBP'), ROW.replace(',EUR,', ',GBP,'), ROW.replace('SP00', 'SP01'),
    ROW.replace('USD', 'EUR'), ROW.replace('USD', 'GBp'), ROW.replace(',D,', ',M,'),
    ROW.replace('2024', '2999'), ROW.replace('03-01', '02-30'), ROW.replace('2.50', '0'),
    ROW.replace('2.50', '-1'), ROW.replace('2.50', 'NaN'), ROW.replace('2.50', 'Infinity'),
    ROW.replace('2.50', ''), ROW[:-5], ROW + ',extra', ROW + '\n' + ROW,
])
def test_exr_rejects_bad_identity_duplicate_malformed_or_empty_history(bad):
    with pytest.raises(DataError):
        ecb_exr(lambda _: f'{HEADER}\n{bad}'.encode())


def test_exr_null_holidays_and_status_checks():
    holiday = ROW.replace('03-01', '03-04').replace('2.50', '')
    payload = f'{HEADER},OBS_STATUS,UNIT_MULT\n{ROW},A,0\n{holiday},H,0'
    assert list(ecb_exr(lambda _: payload.encode())) == ['2024-03-01']
    for bad in (payload.replace(',A,0', ',H,0'), payload.replace(',A,0', ',A,2'),
                payload.replace('OBS_STATUS', 'OBS_VALUE'), payload + f'\n{holiday},H,0'):
        with pytest.raises(DataError):
            ecb_exr(lambda _: bad.encode())


TREASURY_ENTRY = """
<entry><content><m:properties>
<d:NEW_DATE>2024-03-01T00:00:00</d:NEW_DATE>
<d:BC_1MONTH>0</d:BC_1MONTH><d:BC_1_5MONTH m:null="true"/>
<d:BC_2MONTH>2.55</d:BC_2MONTH><d:BC_3MONTH>2.8</d:BC_3MONTH>
<d:BC_4MONTH>3</d:BC_4MONTH><d:BC_10YEAR>3.25</d:BC_10YEAR>
<d:BC_6MONTH>3.1</d:BC_6MONTH><d:BC_1YEAR>3.2</d:BC_1YEAR>
<d:BC_2YEAR>3.3</d:BC_2YEAR><d:BC_3YEAR>3.4</d:BC_3YEAR>
<d:BC_5YEAR>3.5</d:BC_5YEAR><d:BC_7YEAR>3.4</d:BC_7YEAR>
<d:BC_20YEAR>3.6</d:BC_20YEAR><d:BC_30YEAR>3.7</d:BC_30YEAR>
<d:BC_30YEARDISPLAY>4</d:BC_30YEARDISPLAY>
</m:properties></content></entry>"""


def treasury_feed(entries):
    return f'<feed xmlns="urn:atom" xmlns:m="urn:meta" xmlns:d="urn:data">{entries}</feed>'.encode()


def test_nominal_curve_preserves_tenors_zero_and_missing_points_for_model():
    fetch = Mock(return_value=treasury_feed(TREASURY_ENTRY))
    curve = treasury_xml(2024, fetch)
    expected = {FIRST: {'Date': '03/01/2024', '1 Mo': '0', '2 Mo': '2.55', '3 Mo': '2.8', '4 Mo': '3',
                        '6 Mo': '3.1', '1 Yr': '3.2', '2 Yr': '3.3', '3 Yr': '3.4', '5 Yr': '3.5',
                        '7 Yr': '3.4', '10 Yr': '3.25', '20 Yr': '3.6', '30 Yr': '3.7'}}
    assert curve == expected
    assert model_rate(curve, LAST, date(2024, 7, 4)) == model_rate(expected, LAST, date(2024, 7, 4))
    with pytest.raises(DataError):
        model_rate(curve, date(2024, 3, 11), date(2024, 7, 4))
    assert parse_qs(urlparse(fetch.call_args.args[0]).query) == {
        'data': ['daily_treasury_yield_curve'], 'field_tdr_date_value': ['2024']}


@pytest.mark.parametrize('entries', [
    '', '<entry/>', TREASURY_ENTRY * 2, TREASURY_ENTRY.replace('2024-', '2023-'),
    TREASURY_ENTRY.replace('<m:properties>', '<m:properties><d:CURRENCY>EUR</d:CURRENCY>'),
    TREASURY_ENTRY.replace('BC_', 'TC_'), TREASURY_ENTRY.replace('BC_4MONTH', 'BC_1MONTH'),
    TREASURY_ENTRY.replace('3.25', 'NaN'), TREASURY_ENTRY.replace('3.25', ''),
    TREASURY_ENTRY.replace('<d:NEW_DATE>', '<d:NEW_DATE m:null="true">'),
    TREASURY_ENTRY.replace('<d:BC_1MONTH>', '<d:BC_1MONTH m:null="true">'),
    TREASURY_ENTRY.replace('<d:BC_1MONTH>', '<d:BC_1MONTH m:null="maybe">'),
    TREASURY_ENTRY.replace('m:null="true"', 'm:null="false"'),
    TREASURY_ENTRY.replace('m:null="true"', 'm:null="true" null="false"'),
    TREASURY_ENTRY.replace('3.25', '3.25<d:other>9</d:other>'),
    TREASURY_ENTRY.replace('T00:', 'T15:'), TREASURY_ENTRY[:-9],
])
def test_treasury_rejects_wrong_year_non_nominal_duplicates_and_partial_rows(entries):
    with pytest.raises(DataError):
        treasury_xml(2024, lambda _: treasury_feed(entries))


def boe(points, code='IUDSOIA'):
    items = ''.join(f'<Cube TIME="{d}" OBS_VALUE="{value}"/>' for d, value in points)
    return f'<Envelope><Cube SCODE="{code}"><Cube FREQ_CODE="D">{items}</Cube></Cube></Envelope>'.encode()


def ofr(points, code='FNYR-SOFR-A'):
    metadata = dict(mnemonic=code, release=dict(long_name='Federal Reserve Bank of New York Reference Rates'),
                    description=dict(name='Secured Overnight Financing Rate',
                                     vintage_approach='Current vintage, as of last update'),
                    schedule=dict(observation_frequency='Daily', observation_period='Single Day', start_date='2018-04-02'),
                    unit=dict(name='Percent', magnitude=0))
    return json.dumps({code: {'metadata': metadata, 'timeseries': {
        'aggregation': points, 'disclosure_edits': []}}}).encode()


@pytest.mark.parametrize(('adapter', 'feed'), [(sonia_xml, boe), (sofr_ofr, ofr)])
def test_published_percent_by_effective_date_only(adapter, feed):
    fetch = Mock(return_value=feed([(str(LAST), 0), (str(FIRST), -0.125)]))
    result = adapter(FIRST, LAST, fetch)
    assert list(result.items()) == [(FIRST, Decimal('-0.125')), (LAST, Decimal(0))]
    fetch.assert_called_once()
    query = parse_qs(urlparse(fetch.call_args.args[0]).query)
    if adapter is sonia_xml:
        assert query['SeriesCodes'] == ['IUDSOIA']
        assert query['Datefrom'] == ['01/Mar/2024'] and query['Dateto'] == ['04/Mar/2024']
        assert query['VPD'] == ['N']
    else:
        assert query == {'start_date': [str(FIRST)], 'end_date': [str(LAST)], 'mnemonic': ['FNYR-SOFR-A']}


@pytest.mark.parametrize(('adapter', 'feed'), [(sonia_xml, boe), (sofr_ofr, ofr)])
@pytest.mark.parametrize('points', [
    [], [('2024-02-29', 1)], [('2024-03-05', 1)], [('2024-02-31', 1)],
    [('2024-03-01', 1), ('2024-03-01', 2)], [('2024-03-01', 1), ('2024-03-04', None)],
    [('2024-03-01', 'NaN')], [('2024-03-01', True)], [('2024-03-01', -100)],
])
def test_bad_benchmark_points_reject_whole_response(adapter, feed, points):
    with pytest.raises(DataError):
        adapter(FIRST, LAST, lambda _: feed(points))


@pytest.mark.parametrize(('adapter', 'feed'), [(sonia_xml, boe), (sofr_ofr, ofr)])
def test_bad_identity_and_out_of_range_request(adapter, feed):
    with pytest.raises(DataError):
        adapter(FIRST, LAST, lambda _: feed([(str(FIRST), 1)], 'OTHER'))
    with pytest.raises(DataError):
        adapter(LAST, FIRST, lambda _: pytest.fail('Invalid bounds must fail before transport'))
    with pytest.raises(DataError):
        adapter(FIRST, date.max, lambda _: pytest.fail('No future requests'))


@pytest.mark.parametrize('level', ['envelope', 'dataset', 'series', 'frequency', 'entry'])
@pytest.mark.parametrize('field', ['CURRENCY="USD"', 'FREQ_CODE="M"', 'FREQ_NAME="Weekly"',
                                   'OBS_CONF="U"', 'UNIT_MULT="2"', 'UNIT="Index"'])
def test_sonia_checks_all_levels_of_the_published_dataset(level, field):
    attrs = {key: field if key == level else '' for key in ('envelope', 'dataset', 'series', 'frequency', 'entry')}
    payload = (f'<Envelope {attrs["envelope"]}><Cube {attrs["dataset"]}>'
               f'<Cube SCODE="IUDSOIA" {attrs["series"]}><Cube {attrs["frequency"]}>'
               f'<Cube TIME="{FIRST}" OBS_VALUE="1" {attrs["entry"]}/></Cube></Cube></Cube></Envelope>')
    with pytest.raises(DataError):
        sonia_xml(FIRST, LAST, lambda _: payload.encode())


def test_sonia_suppressed_or_provisional_cells_are_unavailable():
    for item in (b'PROV_VALUE=', b'OBS_CONF="Y" OBS_VALUE=', b'UNKNOWN='):
        payload = boe([(str(FIRST), 1)]).replace(b'OBS_VALUE=', item)
        with pytest.raises(DataError):
            sonia_xml(FIRST, LAST, lambda _: payload)


def test_ofr_rejects_unidentified_pairs_mismatched_metadata_or_malformed_series():
    good = ofr([(str(FIRST), 2)])
    for payload in (b'[["2024-03-01",2]]', good.replace(b'"mnemonic": "FNYR-SOFR-A"', b'"mnemonic": "OTHER"'),
                    good.replace(b'"aggregation":', b'"aggregation":[],"aggregation":'), ofr(None), ofr([['2024-03-01']])):
        with pytest.raises(DataError):
            sofr_ofr(FIRST, LAST, lambda _: payload)


def test_transport_errors_reach_the_router_without_adapter_retries():
    fetch = Mock(side_effect=TimeoutError)
    with pytest.raises(TimeoutError):
        treasury_xml(2024, fetch)
    fetch.assert_called_once()


@pytest.mark.parametrize('day,term,published', [
    ('1993-09-30', '20 Yr', False), ('1993-10-01', '20 Yr', True),
    ('2001-07-30', '1 Mo', False), ('2001-07-31', '1 Mo', True),
    ('2002-02-15', '30 Yr', True), ('2002-02-19', '30 Yr', False),
    ('2006-02-08', '30 Yr', False), ('2006-02-09', '30 Yr', True),
    ('2018-10-15', '2 Mo', False), ('2018-10-16', '2 Mo', True),
    ('2022-10-18', '4 Mo', False), ('2022-10-19', '4 Mo', True),
    ('2025-02-14', '1.5 Month', False), ('2025-02-18', '1.5 Month', True),
])
def test_nominal_curve_maturities_follow_publication_schedule(day, term, published):
    from portfolio_app.market.official_feeds import _published_terms
    assert (term in _published_terms(date.fromisoformat(day))) == published
