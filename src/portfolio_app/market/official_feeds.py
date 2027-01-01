"""Alternate deliveries of published fixings. Callers own transport and source policy.

Ranges are inclusive effective dates. Missing days stay absent. The consuming
feature checks the dates it needs and applies any permitted lookback.
"""
from collections.abc import Callable, Iterable
import csv
from datetime import date
from decimal import Decimal, InvalidOperation
from io import BytesIO, TextIOWrapper
import json
import re
from urllib.parse import urlencode
from xml.etree import ElementTree as ET

from portfolio_app.portfolio.holdings import DataError

Fetch = Callable[[str], bytes]

_EXR = 'https://data-api.ecb.europa.eu/service/data/EXR/D..EUR.SP00.A'
_TREASURY = 'https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml'
_BOE = 'https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp'
_OFR = 'https://data.financialresearch.gov/v1/series/full'
_SOFR = 'FNYR-SOFR-A'
SOFR_START = date(2018, 4, 2)
_MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()


def _decimal(value) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise DataError('Missing official observation.')
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise DataError('Invalid official observation.') from None
    if not number.is_finite():
        raise DataError('Non-finite official observation.')
    return number


def fixing_units(value) -> Decimal:
    """Keep the original ECB divisor without expanding or rounding it.

    The other bulk readers allow up to nine integral and nine fractional
    places. Use the same order of magnitude while retaining extra digits
    for comparison. Finite exponents alone do not ensure usable division.
    """
    if len(str(value)) > 64:
        raise DataError('Invalid ECB reference rate.')
    rate = _decimal(value)
    if rate <= 0 or not -9 <= rate.adjusted() < 9:
        raise DataError('Invalid ECB reference rate.')
    return rate


def _percent(value) -> Decimal:
    number = _decimal(value)
    # Same range as study_market.RateHistory, before conversion to fractions.
    if not -100 < number <= 1000:
        raise DataError('Rate is outside the supported percent range.')
    return number


def _day(value: str) -> date:
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise DataError('Invalid reference date.') from None
    if day.isoformat() != value:
        raise DataError('Expected an ISO calendar date.')
    return day


def ecb_exr(fetch: Fetch) -> dict[str, dict[str, Decimal]]:
    """ECB daily spot reference rates in foreign units per EUR, since inception.

    Request only observations and dimensions. Bulk CSV includes missing holiday
    cells. A missing cell has no rate and still counts for duplicate detection.
    """
    payload = fetch(_EXR + '?startPeriod=1999-01-01&format=csvdata&detail=dataonly')
    today = date.today()
    rates = {}
    missing = set()
    required = {'KEY', 'FREQ', 'CURRENCY', 'CURRENCY_DENOM', 'EXR_TYPE', 'EXR_SUFFIX',
                'TIME_PERIOD', 'OBS_VALUE'}
    try:
        with TextIOWrapper(BytesIO(payload), encoding='utf-8-sig', newline='') as stream:
            rows = csv.DictReader(stream, strict=True)
            fields = rows.fieldnames or []
            if not required.issubset(fields) or len(set(fields)) != len(fields):
                raise DataError('Invalid ECB exchange rate columns.')
            for row in rows:
                if None in row or None in row.values():
                    raise DataError('Incomplete ECB exchange rate row.')
                currency = row['CURRENCY']
                stamp = row['TIME_PERIOD']
                if (not re.fullmatch('[A-Z]{3}', currency) or currency == 'EUR'
                        or row['KEY'] != f'EXR.D.{currency}.EUR.SP00.A'
                        or (row['FREQ'], row['CURRENCY_DENOM'], row['EXR_TYPE'], row['EXR_SUFFIX'])
                        != ('D', 'EUR', 'SP00', 'A')
                        or row.get('UNIT_MULT', '0') != '0'):
                    raise DataError('Unexpected ECB exchange rate series.')
                # The full series has hundreds of thousands of cells. Reuse
                # the output for duplicate checks, tracking only nulls apart.
                if (not date(1999, 1, 1) <= _day(stamp) <= today
                        or currency in rates.get(stamp, ()) or (stamp, currency) in missing):
                    raise DataError('Duplicate or invalid ECB exchange rate date.')
                if not row['OBS_VALUE'] and row.get('OBS_STATUS', '') in ('', 'H', 'M'):
                    missing.add((stamp, currency))
                    continue
                value = fixing_units(row['OBS_VALUE'])
                if row.get('OBS_STATUS', 'A') != 'A':
                    raise DataError('Invalid ECB exchange rate or observation status.')
                rates.setdefault(stamp, {})[currency] = value
    except (UnicodeError, csv.Error):
        raise DataError('Unreadable ECB exchange rate CSV.') from None
    if not rates:
        raise DataError('No published ECB exchange rates.')
    return rates


def _xml(payload: bytes) -> ET.Element:
    try:
        return ET.fromstring(payload)
    except (ET.ParseError, LookupError, UnicodeError):
        raise DataError('Unreadable official XML feed.') from None


_TENORS = {
    **{f'BC_{n}MONTH': f'{n} Mo' for n in (1, 2, 3, 4, 6)},
    'BC_1_5MONTH': '1.5 Month',
    **{f'BC_{n}YEAR': f'{n} Yr' for n in (1, 2, 3, 5, 7, 10, 20, 30)},
}
_ADDITIONS = {
    '20 Yr': date(1993, 10, 1),
    '1 Mo': date(2001, 7, 31),
    '2 Mo': date(2018, 10, 16),
    '4 Mo': date(2022, 10, 19),
    '1.5 Month': date(2025, 2, 18),
}
_BLANK_DATE = date(2010, 10, 11)


def _published_terms(day):
    """Nominal Treasury series start dates and publication gaps since 1990.

    https://home.treasury.gov/interest-rates-data-csv-archive/
    https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve
    """
    if day == _BLANK_DATE:
        return set()
    terms = {term for term in _TENORS.values() if day >= _ADDITIONS.get(term, date.min)}
    if date(2002, 2, 18) <= day < date(2006, 2, 9):
        terms.remove('30 Yr')
    if day.year == 2008 and day.month == 12 and day.day in {10, 18, 24}:
        terms.remove('3 Mo')
    return terms


def treasury_terms(row):
    """Canonical percent values for every reported term, including unused terms."""
    return tuple((term, _percent(row[term])) for term in _TENORS.values()
                 if row.get(term) not in (None, '', 'N/A'))


def check_nominal_terms(day, point, *, allow_missing=False):
    """Validate one published observation, including historical changes in tenors."""
    present = {term for term in _TENORS.values() if point.get(term) not in (None, '', 'N/A')}
    expected = _published_terms(day)
    if present - expected or (present != expected and not allow_missing):
        raise DataError('Unexpected maturities for this Treasury publication date.')


def check_nominal_curve(curve, *, allow_missing=False):
    """Keep actual gaps in the Treasury's historical CSV and XML publications.

    On three dates there is no 3-month yield. The existing model interpolates
    available terms. The all-blank dated row must stay blank so the model
    cannot silently step back to a different publication on that day.
    Missing terms are allowed only in raw documents for comparison with
    another source. Unexpected maturities invalidate the whole document.
    """
    if not curve or curve.keys() == {_BLANK_DATE}:
        raise DataError('No published Treasury observations.')
    if not allow_missing and next(iter(curve)).year == _BLANK_DATE.year and _BLANK_DATE not in curve:
        raise DataError('Missing Treasury publication date.')
    for day, point in curve.items():
        check_nominal_terms(day, point, allow_missing=allow_missing)


def treasury_xml(year: int, fetch: Fetch, *, allow_missing=False) -> dict[date, dict[str, str]]:
    """US nominal par yields with the same tenor names and percent units as CSV."""
    today = date.today()
    if type(year) is not int or not 1990 <= year <= today.year:
        raise DataError('Invalid Treasury curve year.')
    root = _xml(fetch(f'{_TREASURY}?data=daily_treasury_yield_curve&field_tdr_date_value={year}'))
    curve = {}
    for entry in root.findall('{*}entry'):
        props = entry.findall('{*}content/{*}properties')
        if len(props) != 1:
            raise DataError('Incomplete Treasury entry.')
        fields = {}
        for child in props[0]:
            field = child.tag.split('}')[-1]
            if field in _TENORS or field in {'NEW_DATE', 'CURRENCY'}:
                flags = [value for key, value in child.attrib.items() if key.split('}')[-1] == 'null']
                if len(child) or flags and flags != (['true'] if child.text is None else ['false']):
                    raise DataError('Contradictory Treasury XML value.')
            fields[field] = child.text
        if len(fields) != len(props[0]) or not fields.get('NEW_DATE'):
            raise DataError('Missing or duplicate Treasury fields.')
        if fields.get('CURRENCY', 'USD') != 'USD':
            raise DataError('Unexpected Treasury yield currency.')
        stamp = fields['NEW_DATE'].removesuffix('T00:00:00')
        day = _day(stamp)
        if day.year != year or day > today or day in curve:
            raise DataError('Duplicate or invalid Treasury date.')
        row = {'Date': day.strftime('%m/%d/%Y')}
        for field, term in _TENORS.items():
            value = fields.get(field)
            if value is not None:
                row[term] = str(_percent(value))
        curve[day] = row
    check_nominal_curve(curve, allow_missing=allow_missing)
    return curve


def _check_range(start: date, end: date, *, through: date | None = None) -> None:
    if type(start) is not date or type(end) is not date or not start <= end <= (through or date.today()):
        raise DataError('Invalid overnight benchmark date range.')


def _daily(points: Iterable, start: date, end: date) -> dict[date, Decimal]:
    rates = {}
    for point in points:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise DataError('Invalid overnight benchmark observation.')
        day = _day(point[0])
        if not start <= day <= end or day in rates:
            raise DataError('Duplicate or out-of-range benchmark date.')
        rates[day] = _percent(point[1])
    if not rates:
        raise DataError('No published overnight rates in the requested period.')
    return dict(sorted(rates.items()))


def _boe_date(day: date) -> str:
    # Datefrom and Dateto require English months regardless of the user locale.
    return f'{day.day:02}/{_MONTHS[day.month - 1]}/{day.year:04}'


_SONIA_FIELDS = {
    'SCODE': 'IUDSOIA', 'CURRENCY': 'GBP', 'FREQ_CODE': 'D', 'FREQ_NAME': 'Daily', 'FREQ': 'D',
    'OBS_CONF': 'N', 'UNIT': 'PC', 'UNIT_MEASURE': 'PC', 'UNIT_MULT': '0', 'TIME_FORMAT': 'P1D',
}


def check_sonia_metadata(raw):
    """Validate metadata wherever it appears in the XML hierarchy or CSV row."""
    fields = {name.split('}')[-1].upper(): value for name, value in raw.items()}
    if (len(fields) != len(raw) or 'PROV_VALUE' in fields
            or any(fields.get(name, expected) != expected for name, expected in _SONIA_FIELDS.items())):
        raise DataError('Unexpected or provisional Bank of England observation.')


def sonia_xml(start: date, end: date, fetch: Fetch) -> dict[date, Decimal]:
    """Delayed Bank of England database SONIA, in percent by effective date."""
    _check_range(start, end)
    query = urlencode({'CodeVer': 'new', 'xml.x': 'yes', 'Datefrom': _boe_date(start),
                       'Dateto': _boe_date(end), 'SeriesCodes': 'IUDSOIA', 'VPD': 'N', 'VFD': 'N'})
    root = _xml(fetch(f'{_BOE}?{query}'))
    series = []
    for node in root.iter():
        # This single-series response may put common fields on a parent
        # cube. Restrict observations themselves to the selected series.
        check_sonia_metadata(node.attrib)
        if 'SCODE' in node.attrib:
            series.append(node)
    if len(series) != 1 or series[0].get('SCODE') != 'IUDSOIA':
        raise DataError('Unexpected Bank of England series.')

    def observations():
        for node in series[0].iter():
            if 'TIME' in node.attrib or 'OBS_VALUE' in node.attrib:
                yield node.get('TIME'), node.get('OBS_VALUE')

    return _daily(observations(), start, end)


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise DataError('Duplicate OFR response field.')
    return result


def sofr_ofr(start: date, end: date, fetch: Fetch) -> dict[date, Decimal]:
    """New York Fed SOFR via OFR, in percent. Use the identified full series."""
    _check_range(start, end)
    query = urlencode({'mnemonic': _SOFR, 'start_date': start, 'end_date': end})
    payload = fetch(f'{_OFR}?{query}')
    try:
        doc = json.loads(payload, parse_float=Decimal, object_pairs_hook=_unique_fields)
        if not isinstance(doc, dict) or set(doc) != {_SOFR}:
            raise DataError('Unexpected OFR series.')
        series = doc[_SOFR]
        metadata = series['metadata']
        schedule, description = metadata['schedule'], metadata['description']
        unit = metadata['unit']
        if (metadata['mnemonic'].strip() != _SOFR
                or metadata['release']['long_name'].strip() != 'Federal Reserve Bank of New York Reference Rates'
                or description['name'].strip() != 'Secured Overnight Financing Rate'
                or description['vintage_approach'].strip() != 'Current vintage, as of last update'
                or schedule['observation_frequency'].strip() != 'Daily'
                or schedule['observation_period'].strip() != 'Single Day'
                or _day(schedule['start_date']) != SOFR_START
                or unit['name'].strip() != 'Percent' or type(unit['magnitude']) is not int or unit['magnitude'] != 0):
            raise DataError('Inconsistent OFR metadata.')
        observations = series['timeseries']
        if observations.get('disclosure_edits', []) != []:
            raise DataError('Unverified OFR disclosure edits.')
        points = observations['aggregation']
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError, UnicodeError):
        raise DataError('Invalid OFR series response.') from None
    if not isinstance(points, list):
        raise DataError('Missing OFR observations.')
    return _daily(points, max(start, SOFR_START), end)
