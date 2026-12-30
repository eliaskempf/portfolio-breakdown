"""Published overnight rates and nominal Treasury par yields in percent.

Dates identify observations. The consumer controls accrual, permissible
lookback, publication lag and any interpolation between Treasury maturities.
"""
import csv
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import StringIO
import json
from urllib.parse import urlencode

from portfolio_app.market.acquisition import Capability, Coverage, Failure, Result, Unavailable
from portfolio_app.market.feeds import (BOE_CSV, BOE_XML, ECB_ESTR, NY_FED, OFR, TREASURY_CSV,
                                        TREASURY_XML, public_feeds)
from portfolio_app.market.official_feeds import (_MONTHS, _TENORS, _boe_date, _check_range, _daily,
                                                 _percent, check_nominal_curve, sonia_xml, treasury_xml)
from portfolio_app.market.ofr import historical_sofr
from portfolio_app.market.transport import get_bytes
from portfolio_app.portfolio.holdings import DataError


_PRIMARY = {'EUR': ECB_ESTR, 'USD': NY_FED, 'GBP': BOE_CSV}
_BOE = 'www.bankofengland.co.uk'
_TREASURY = 'home.treasury.gov'
_TTL = 15 * 60
_ESTR_FIELDS = {
    'FREQ': 'B', 'BENCHMARK_ITEM': 'EU000A2X2A25', 'DATA_TYPE_EST': 'WT',
    'CURRENCY': 'EUR', 'OBS_STATUS': 'A', 'CONF_STATUS': 'F', 'TIME_FORMAT': 'P1D',
    'UNIT_MEASURE': 'PC', 'UNIT': 'PC', 'UNIT_MULT': '0',
}


def _csv(content):
    rows = csv.DictReader(StringIO(content.lstrip('\ufeff')), strict=True)
    rows.fieldnames = [name.strip() for name in rows.fieldnames or ()]
    if not rows.fieldnames or len(set(rows.fieldnames)) != len(rows.fieldnames):
        raise DataError('Missing or duplicate rate columns.')
    for row in rows:
        if None in row or None in row.values():
            raise DataError('Incomplete rate observation.')
        yield row


def _sofr_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise DataError('Duplicate SOFR field.')
    return fields


def _points(currency, content):
    if currency == 'USD':
        rows = json.loads(content, parse_float=Decimal, object_pairs_hook=_sofr_fields)['refRates']
        for row in rows:
            if row['type'] != 'SOFR':
                raise DataError('Unexpected New York Fed series.')
            yield row['effectiveDate'], row['percentRate']
    elif currency == 'EUR':
        for row in _csv(content):
            if (row['KEY'] != 'EST.B.EU000A2X2A25.WT'
                    or any(row.get(field, expected) != expected for field, expected in _ESTR_FIELDS.items())):
                raise DataError('Unexpected ECB rate series or status.')
            yield row['TIME_PERIOD'], row['OBS_VALUE']
    elif currency == 'GBP':
        for row in _csv(content):
            fields = {k.upper(): v for k, v in row.items()}
            if (len(fields) != len(row) or 'PROV_VALUE' in fields or fields.get('OBS_CONF', 'N') != 'N'
                    or fields.get('CURRENCY', 'GBP') != 'GBP' or fields.get('SCODE', 'IUDSOIA') != 'IUDSOIA'):
                raise DataError('Unexpected or provisional Bank of England observation.')
            stamp = fields['DATE'].strip()
            if ' ' in stamp:
                day, month, year = stamp.split()
                stamp = date(int(year), _MONTHS.index(month.title()) + 1, int(day)).isoformat()
            yield stamp, fields['IUDSOIA']
    else:
        raise DataError('Unsupported benchmark currency.')


def parse_overnight(currency, content) -> dict[date, Decimal]:
    """Parse native responses before clipping. Reject duplicate effective dates."""
    try:
        if isinstance(content, bytes):
            content = content.decode('utf-8-sig')
        return _daily(_points(currency, content), date.min, date.max)
    except (AttributeError, ArithmeticError, csv.Error, KeyError, TypeError, ValueError) as exc:
        raise DataError('Could not verify overnight observations.') from exc


def _load_overnight(currency, start, end, fetch=None):
    if currency == 'EUR':
        host, path = 'data-api.ecb.europa.eu', '/service/data/EST/B.EU000A2X2A25.WT'
        params = {'startPeriod': start, 'endPeriod': end, 'format': 'csvdata'}
    elif currency == 'USD':
        host, path = 'markets.newyorkfed.org', '/api/rates/secured/sofr/search.json'
        params = {'startDate': start, 'endDate': end}
    else:
        host, path = _BOE, '/boeapps/database/_iadb-fromshowcolumns.asp'
        params = {'csv.x': 'yes', 'Datefrom': _boe_date(start), 'Dateto': _boe_date(end),
                  'SeriesCodes': 'IUDSOIA', 'CSVF': 'TN', 'UsingCodes': 'Y', 'VPD': 'N', 'VFD': 'N'}
    url = f'https://{host}{path}?{urlencode(params)}'
    content = fetch(url) if fetch is not None else get_bytes(
        url, hosts={host}, limit=8 * 1024**2, timeout=20, redirects=False)
    rows = parse_overnight(currency, content)
    clipped = {day: rate for day, rate in rows.items() if start <= day <= end}
    if not clipped:
        raise DataError('No published rates in the requested period.')
    return clipped


def _coverage(currency, rows):
    first, last = min(rows).isoformat(), max(rows).isoformat()
    return Coverage(currency=currency, observed=last, first=first, last=last)


def _revision(source, primary, started, prior):
    """Only the authoritative feed can correct an earlier overlapping value."""
    if source != primary or prior.source.origin != primary.origin:
        raise Unavailable(Failure.CONFLICT)
    if (source.id == prior.source.provider
            and started < datetime.fromisoformat(prior.source.started or prior.source.retrieved)):
        # A slower response to an earlier request cannot undo a later revision.
        raise Unavailable(Failure.CONFLICT)
    return True


def overnight(currency: str, start: date, end: date, *, fetch=None) -> Result[dict[date, Decimal]]:
    """One public cache for identical and covered subranges across studies."""
    _check_range(start, end)
    if currency not in _PRIMARY:
        raise DataError('Unsupported benchmark currency.')
    if fetch is not None:
        # Caller-supplied observations never enter the public cache.
        return Result(_load_overnight(currency, start, end, fetch))

    feeds = public_feeds()
    started = feeds.gateway.now()

    def project(key, rows):
        # Primary deliveries are already clipped. OFR supplies the whole closed history.
        if key[0] == currency and min(rows) <= start and max(rows) >= end:
            return {day: value for day, value in rows.items() if start <= day <= end} or None

    def compare(source, rows, key, prior):
        variant, (first, last) = key
        if variant != currency:
            return False
        old = prior.value
        # Include the requested boundaries for delayed publications as well as
        # every day in a wider delivery eligible for subsequent projection.
        left = max(min(start, min(rows)), min(first, min(old)))
        right = min(max(end, max(rows)), max(last, max(old)))
        if left > right:
            return False
        if any(left <= day <= right and day not in rows for day in old):
            raise Unavailable(Failure.INCOMPLETE)
        previous_end = max(old)
        if any(left <= day <= min(previous_end, right) and value != old.get(day) for day, value in rows.items()):
            return _revision(source, _PRIMARY[currency], started, prior)
        # A later publication is not a revision. A qualified mirror can
        # advance the range after agreeing on all known rates.
        return any(left <= day <= right and day > previous_end for day in rows)

    loaders = {_PRIMARY[currency]: lambda: _load_overnight(currency, start, end)}
    if currency == 'GBP':
        loaders[BOE_XML] = lambda: sonia_xml(start, end, lambda url: get_bytes(
            url, hosts={_BOE}, limit=8 * 1024**2, timeout=20, redirects=False))
    if currency == 'USD':
        loaders[OFR] = lambda: historical_sofr(start, end, lambda url: get_bytes(
            url, hosts={'data.financialresearch.gov'}, limit=1024**2, timeout=15, redirects=False))
    result = feeds.read(Capability.BENCHMARK, currency, (start, end), 'overnight percent', loaders,
                        validate=lambda rows: _coverage(currency, rows), ttl=_TTL,
                        size=lambda rows: 256 * len(rows), copy=dict, project=project, compare=compare)
    if result.value is None or result.source.provider != OFR.id:
        return result
    selected = {day: rate for day, rate in result.value.items() if start <= day <= end}
    return replace(result, value=selected, source=replace(result.source, coverage=_coverage(currency, selected)))


def estr_snapshot(as_of: date) -> tuple[str, float]:
    """Raw loader for the latest €STR snapshot, under the snapshot route's budget."""
    _check_range(as_of, as_of)
    # A reference day's rate is first published on a later business day.
    rows = _load_overnight('EUR', as_of - timedelta(days=7), as_of - timedelta(days=1))
    day = max(rows)
    return day.isoformat(), float(rows[day]) / 100


def _treasury_csv(year):
    url = (f'https://{_TREASURY}/resource-center/data-chart-center/interest-rates/'
           f'daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve'
           f'&field_tdr_date_value={year}&page&_format=csv')
    content = get_bytes(url, hosts={_TREASURY}, limit=1024**2, timeout=8)
    curve = {}
    today = date.today()
    for row in _csv(content.decode('utf-8-sig')):
        day = datetime.strptime(row['Date'], '%m/%d/%Y').date()
        if day in curve or day.year != year or day > today:
            raise DataError('Duplicate or invalid Treasury date.')
        if row.get('CURRENCY', 'USD') != 'USD':
            raise DataError('Unexpected Treasury yield currency.')
        # Keep only recognized nominal terms and bound retained text even
        # when the response contains additional publication metadata.
        points = {'Date': row['Date']}
        for term in _TENORS.values():
            if term in row:
                if len(row[term]) > 32:
                    raise DataError('Invalid Treasury yield.')
                if row[term] not in ('', 'N/A'):
                    _percent(row[term])
                points[term] = row[term]
        curve[day] = points
    check_nominal_curve(curve)
    return curve


def treasury(year: int) -> Result[dict[date, dict[str, str]]]:
    if type(year) is not int or not 1990 <= year <= date.today().year:
        raise DataError('Invalid Treasury curve year.')
    loaders = {
        TREASURY_CSV: lambda: _treasury_csv(year),
        TREASURY_XML: lambda: treasury_xml(year, lambda url: get_bytes(
            url, hosts={_TREASURY}, limit=2 * 1024**2, timeout=8)),
    }
    feeds = public_feeds()
    started = feeds.gateway.now()

    def points(rows):
        return {(day, term): Decimal(row[term]) for day, row in rows.items()
                for term in _TENORS.values() if row.get(term) not in (None, '', 'N/A')}

    def compare(source, rows, key, prior):
        if key != ('USD', year):
            return False
        current, previous = points(rows), points(prior.value)
        if not rows.keys() >= prior.value.keys() or not current.keys() >= previous.keys():
            raise Unavailable(Failure.INCOMPLETE)
        previous_end = max(prior.value)
        if (any(day <= previous_end and day not in prior.value for day in rows)
                or any(current[point] != value for point, value in previous.items())
                or any(day <= previous_end and (day, term) not in previous for day, term in current)):
            return _revision(source, TREASURY_CSV, started, prior)
        return max(rows) > previous_end

    def coverage(rows):
        incomplete = any(row.get(key) in (None, '', 'N/A') for row in rows.values() for key in ('3 Mo', '10 Yr'))
        observed = max(day for day, point in rows.items() if point.get('10 Yr') not in (None, '', 'N/A'))
        return replace(_coverage('USD', rows), observed=observed.isoformat(), complete=False if incomplete else None)

    return feeds.read(Capability.CURVE, 'USD', year, 'nominal par percent', loaders,
                      validate=coverage, ttl=_TTL,
                      size=lambda rows: 2048 * len(rows), compare=compare,
                      copy=lambda rows: {day: row.copy() for day, row in rows.items()})
