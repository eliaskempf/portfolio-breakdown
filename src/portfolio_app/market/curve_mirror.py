"""YieldWatch static US Treasury nominal par yield snapshots, in percent."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from portfolio_app.market.official_feeds import _day, _percent, _published_terms, _TENORS
from portfolio_app.market.provider_json import decode_json
from portfolio_app.market.us_publications import NEW_YORK, THROUGH, publication_dates
from portfolio_app.portfolio.holdings import DataError

_TERMS = {name.replace(' Mo', 'MO').replace(' Yr', 'YR'): name for name in _TENORS.values()
          if name not in {'1 Mo', '1.5 Month'}}
# These labels designate the Treasury's one-month and 1.5-month series.
# Do not change the model's maturity conventions to four or six weeks.
_TERMS.update({'4WK': '1 Mo', '6WK': '1.5 Month'})
_WEEKDAYS = ('MONDAY', 'TUESDAY', 'WEDNESDAY', 'THURSDAY', 'FRIDAY')


def _points(day, values):
    points = {}
    if not isinstance(values, list):
        raise DataError('Missing Treasury maturities.')
    for item in values:
        term = _TERMS[item['maturity']]
        value = item['rate']
        if (set(item) != {'maturity', 'rate'} or term in points
                or type(value) not in (int, Decimal) or len(str(value)) > 32):
            raise DataError('Invalid Treasury maturity.')
        points[term] = str(_percent(value))
    if not points or set(points) != _published_terms(day):
        raise DataError('Unexpected maturities for this Treasury publication date.')
    return {'Date': day.strftime('%m/%d/%Y'), **points}


def snapshot_window(year: int, now: datetime) -> bool:
    """Consider the rolling file only between settled publication windows.

    The mirror can lag the Treasury close. Its separate long archive also
    lacks the all-blank October 2010 publication. Never route to that file.
    """
    local = now.astimezone(NEW_YORK)
    if year == 2010 or year < 1990 or not local.year - 1 <= year <= local.year <= THROUGH:
        return False
    if year < local.year:
        return True  # A complete prior year is unaffected by today's release.
    if local.date() in publication_dates(year) and local.time() >= time(12):
        return False
    yesterday = local.date() - timedelta(days=1)
    return (local.time() >= time(6, 30) or yesterday.year != year
            or yesterday not in publication_dates(year))


def yieldwatch(content: bytes, today: date) -> dict[date, dict[str, str]]:
    """Validate the entire snapshot before any year is selected."""
    try:
        doc = decode_json(content, parse_float=Decimal)
        rows, meta = doc['data'], doc['meta']
        if (set(doc) != {'success', 'data', 'meta'} or doc['success'] is not True
                or not isinstance(rows, list) or not rows
                or set(meta) - {'from', 'to', 'maturity', 'count', 'limit', 'offset', 'hasMore'}
                or meta['hasMore'] is not False or type(meta['count']) is not int
                or meta['count'] != len(rows) or type(meta.get('offset', 0)) is not int or meta.get('offset', 0) != 0
                or type(meta.get('limit', 0)) is not int or meta.get('limit', len(rows)) < len(rows)
                or meta.get('maturity', 'all') != 'all'
                or meta['from'] != rows[0]['date'] or meta['to'] != rows[-1]['date']):
            raise DataError('Incomplete Treasury snapshot.')
        curve = {}
        previous = date(1989, 12, 31)
        for row in rows:
            day = _day(row['date'])
            if (not previous < day <= today or day.weekday() >= 5
                    or set(row) - {'date', 'dayOfWeek', 'rates'}
                    or row.get('dayOfWeek', _WEEKDAYS[day.weekday()]) != _WEEKDAYS[day.weekday()]):
                raise DataError('Unexpected Treasury date.')
            curve[day] = _points(day, row['rates'])
            previous = day
        return curve
    except (AttributeError, ArithmeticError, IndexError, KeyError, TypeError, ValueError) as exc:
        raise DataError('Could not verify the Treasury snapshot.') from exc
