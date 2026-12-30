"""TARGET settlement days and scheduled €STR observations in Frankfurt time."""
from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from portfolio_app.portfolio.holdings import DataError

FRANKFURT = ZoneInfo('Europe/Berlin')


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
