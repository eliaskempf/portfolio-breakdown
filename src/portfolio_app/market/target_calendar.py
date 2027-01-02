"""TARGET settlement days and ECB publication schedules in Frankfurt time."""
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from portfolio_app.market.acquisition import Failure, Unavailable
from portfolio_app.portfolio.holdings import DataError

FRANKFURT = ZoneInfo('Europe/Berlin')
ESTR_START = date(2019, 10, 1)


@lru_cache(maxsize=16)
def _closures(year: int) -> frozenset[date]:
    from pandas.tseries.holiday import EasterMonday, GoodFriday

    # TARGET follows the western Easter calendar. Local office closures
    # such as Christmas Eve and New Year's Eve are not TARGET holidays.
    fixed = {date(year, m, d) for m, d in ((1, 1), (5, 1), (12, 25), (12, 26))}
    movable = {holiday.dates(f'{year}-01-01', f'{year}-12-31')[0].date()
               for holiday in (GoodFriday, EasterMonday)}
    return frozenset(fixed | movable)


def target_day(day: date) -> bool:
    return day.weekday() < 5 and day not in _closures(day.year)


def _on_or_before(day):
    while not target_day(day):
        day -= timedelta(days=1)
    return day


def fixing_release(day: date) -> datetime:
    # The ECB normally publishes around 16:00 local time. The extra 15
    # minutes are our grace period, not a publisher guarantee.
    return datetime.combine(day, time(16, 15), FRANKFURT)


def fixing_latest(now: datetime) -> date:
    """Conservative lower time bound from the ECB's usual 14:10 concertation."""
    local = now.astimezone(FRANKFURT)
    return local.date() - timedelta(days=int(local.time() < time(14, 10)))


def fixing_expected(day: date, now: datetime) -> date:
    """Most recent scheduled fixing available for this event by the cutoff."""
    local = now.astimezone(FRANKFURT)
    latest = local.date() - timedelta(days=int(local < fixing_release(local.date())))
    return _on_or_before(min(day, latest))


def estr_expected(today: date, now: datetime) -> date:
    """Effective day for the latest scheduled release as of a fresh retrieval.

    When replaying an older date the cut-off is the end of that day.
    A delayed or missed release cannot authorize a synthetic replacement.
    """
    local = now.astimezone(FRANKFURT)
    cutoff = today - timedelta(days=int(today == local.date() and local.hour < 8))
    if cutoff < date(2019, 10, 2) or today > local.date():
        raise DataError('Invalid overnight benchmark date range.')
    publication = _on_or_before(cutoff)
    return _on_or_before(publication - timedelta(days=1))


def estr_edition(now: datetime) -> tuple[date, bool]:
    """Effective day and whether the ECB's possible 09:00 revision is due."""
    local = now.astimezone(FRANKFURT)
    day = local.date()
    return estr_expected(day, now), not target_day(day) or local.hour != 8


@lru_cache(maxsize=32)
def _published(first: date, last: date) -> frozenset[date]:
    days = (first + timedelta(days=i) for i in range((last - first).days + 1))
    return frozenset(d for d in days if target_day(d))


def check_estr(rows, start: date, end: date, now: datetime):
    """Require the actual effective dates, including all intervening TARGET days."""
    expected = _published(max(ESTR_START, start), min(end, estr_edition(now)[0]))
    if rows.keys() - expected:
        raise Unavailable(Failure.CONFLICT)
    if rows.keys() != expected:
        raise Unavailable(Failure.INCOMPLETE)
