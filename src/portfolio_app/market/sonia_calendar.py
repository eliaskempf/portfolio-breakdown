"""Availability of final daily SONIA in the Bank of England database."""
from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from portfolio_app.market.acquisition import Failure, Unavailable
from portfolio_app.market.sessions import session_dates

_LONDON = ZoneInfo('Europe/London')
SONIA_START = date(1997, 1, 2)


@lru_cache(maxsize=32)
def _working_days(day):
    # The London trading calendar matches the database's business dates.
    # Shortened sessions still count. Never synthesize a missing observation.
    return session_dates('XLON', day - timedelta(days=14), day)


def sonia_opening(day: date) -> date:
    """Most recent London observation date within the allowed lookback."""
    if day < SONIA_START:
        return day
    first = max(SONIA_START, day - timedelta(days=7))
    return max((d for d in _working_days(day) if d >= first), default=day)


def sonia_bounds(now: datetime) -> tuple[date, date]:
    """Last observation due in the free database and last possibly published."""
    local = now.astimezone(_LONDON)
    sessions = _working_days(local.date())
    if len(sessions) < 4:
        raise Unavailable(Failure.UNSUPPORTED)
    today = sessions[-1] == local.date()
    # Published at 09:00 on T+1. The free database can update early but
    # must contain the release by 10:00 on the next London business day.
    due = sessions[-4 if today and local.hour < 10 else -3]
    latest = sessions[-3 if today and local.hour < 9 else -2]
    return due, latest


def check_sonia(rows, start: date, end: date, now: datetime) -> None:
    """No holiday values or missing London dates through the attainable end."""
    due, latest = sonia_bounds(now)
    last = max(rows)
    if min(rows) < max(start, SONIA_START) or last > min(end, latest):
        raise Unavailable(Failure.CONFLICT)
    expected = frozenset(session_dates('XLON', max(start, SONIA_START), max(last, min(end, due))))
    if rows.keys() - expected:
        raise Unavailable(Failure.CONFLICT)
    if len(rows) != len(expected):
        raise Unavailable(Failure.INCOMPLETE)
