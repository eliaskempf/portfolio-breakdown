"""Observed US Treasury trading dates and overnight repo reference dates.

Coverage is bounded by the checked annual schedules. A calendar can reject
an incomplete mirror. It cannot provide a missing rate or replace a notice.
"""
from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from portfolio_app.market.acquisition import Failure, Unavailable
from portfolio_app.market.official_feeds import _BLANK_DATE, SOFR_START

NEW_YORK = ZoneInfo('America/New_York')
THROUGH = 2027
# Official archive and SIFMA US holiday schedule. Some Good Fridays had
# a Treasury curve but no repo publication. See the New York Fed notices
# for April 2021, April 2023 and April 2026.
_GOOD_FRIDAY_CURVES = {1996, 1999, 2007, 2010, 2012, 2015, 2021, 2023, 2026}
_EXTRA_CLOSURES = {
    date(1994, 4, 27), date(2001, 9, 11), date(2001, 9, 12),
    date(2004, 6, 11), date(2012, 10, 30), date(2018, 12, 5),
}


def _fixed(year, month, day, *, friday=True):
    holiday = date(year, month, day)
    if holiday.weekday() == 6:
        return holiday + timedelta(days=1)
    if friday and holiday.weekday() == 5:
        return holiday - timedelta(days=1)
    return holiday


def _nth(year, month, weekday, number):
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7, weeks=number - 1)


@lru_cache(maxsize=64)
def publication_dates(year: int, *, repo=False) -> frozenset[date]:
    """Dates with actual rates, excluding the empty 2010 Treasury marker."""
    from pandas.tseries.holiday import GoodFriday

    if not (SOFR_START.year if repo else 1990) <= year <= THROUGH:
        raise Unavailable(Failure.UNSUPPORTED)
    closed = {
        _fixed(year, 1, 1, friday=False), _nth(year, 1, 0, 3), _nth(year, 2, 0, 3),
        _nth(year, 6, 0, 1) - timedelta(weeks=1), _fixed(year, 7, 4),
        _nth(year, 9, 0, 1), _nth(year, 10, 0, 2), _fixed(year, 11, 11, friday=False),
        _nth(year, 11, 3, 4), _fixed(year, 12, 25), *_EXTRA_CLOSURES,
    }
    if year >= 2022:
        closed.add(_fixed(year, 6, 19))
    if repo or year not in _GOOD_FRIDAY_CURVES:
        closed.add(GoodFriday.dates(f'{year}-01-01', f'{year}-12-31')[0].date())
    first = SOFR_START if repo and year == SOFR_START.year else date(year, 1, 1)
    days = (first + timedelta(days=n) for n in range((date(year + 1, 1, 1) - first).days))
    return frozenset(d for d in days if d.weekday() < 5 and d not in closed)


def curve_cutoff(now: datetime) -> date:
    """Treasury normally posts by 18:00 ET. A published early close can arrive sooner."""
    local = now.astimezone(NEW_YORK)
    return local.date() - timedelta(days=int(local.hour < 18))


@lru_cache(maxsize=256)
def last_due_curve(year: int, through: date) -> date | None:
    """Last due row in one file, including the published all-empty marker."""
    days = publication_dates(year)
    if year == _BLANK_DATE.year:
        days = days | {_BLANK_DATE}
    return max((day for day in days if day <= through), default=None)


def curve_latest(now: datetime) -> date:
    """Even on a short trading day, do not accept a pre-noon closing curve."""
    local = now.astimezone(NEW_YORK)
    return local.date() - timedelta(days=int(local.hour < 12))


def before_first_curve(mark: date, checked: datetime) -> bool:
    """A January file cannot yet contain an admissible observation."""
    if not checked.tzinfo or not 1991 <= mark.year <= THROUGH or mark.month != 1 or mark.day > 7:
        return False
    local = checked.astimezone(NEW_YORK).date()
    return mark == local == min(publication_dates(mark.year)) and curve_latest(checked) < mark


def check_curve_dates(days, year: int, now: datetime):
    expected = publication_dates(year)
    if year == _BLANK_DATE.year:
        expected = expected | {_BLANK_DATE}
    due = curve_cutoff(now)
    if not days or days - expected or max(days) > curve_latest(now):
        raise Unavailable(Failure.CONFLICT)
    if any(day <= due and day not in days for day in expected):
        raise Unavailable(Failure.INCOMPLETE)


def sofr_due(now: datetime) -> tuple[date, bool]:
    """Effective day of the 08:00 New York publication and its 14:30 revision window."""
    local = now.astimezone(NEW_YORK)
    cursor = local.date() - timedelta(days=int(local.hour < 8))
    while cursor not in publication_dates(cursor.year, repo=True):
        cursor -= timedelta(days=1)
    revised = cursor < local.date() or (local.hour, local.minute) >= (14, 30)
    cursor -= timedelta(days=1)
    while cursor not in publication_dates(cursor.year, repo=True):
        cursor -= timedelta(days=1)
    return cursor, revised


def check_sofr(days, start: date, end: date, now: datetime):
    """Require every published repo day within the requested interval."""
    due, _ = sofr_due(now)
    first, last = max(start, SOFR_START), min(end, due)
    expected = {day for year in range(first.year, last.year + 1)
                for day in publication_dates(year, repo=True) if first <= day <= last}
    if set(days) - expected:
        raise Unavailable(Failure.CONFLICT)
    if set(days) != expected:
        raise Unavailable(Failure.INCOMPLETE)
