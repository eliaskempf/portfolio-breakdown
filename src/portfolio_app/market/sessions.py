"""Verified venues, session closes and conservative issuer-day bounds."""
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from portfolio_app.market.contracts import DailyBars


# Provider venue codes, not ticker suffixes or an instrument's domicile.
VENUES = {
    'NYQ': ('XNYS', 'America/New_York'),
    'NMS': ('XNAS', 'America/New_York'),
    'NGM': ('XNAS', 'America/New_York'),
    'NCM': ('XNAS', 'America/New_York'),
    'PCX': ('XNYS', 'America/New_York'),
    'ASE': ('XNYS', 'America/New_York'),
    'GER': ('XETR', 'Europe/Berlin'),
    'FRA': ('XFRA', 'Europe/Berlin'),
    'STU': ('XSTU', 'Europe/Berlin'),
    'LSE': ('XLON', 'Europe/London'),
    'PAR': ('XPAR', 'Europe/Paris'),
    'AMS': ('XAMS', 'Europe/Amsterdam'),
    'EBS': ('XSWX', 'Europe/Zurich'),
}


# Public historical FX session facts, not equity/bank holiday rules. Late
# reopenings at/after 17:00 New York begin the next daily closing session.
# Sources: OANDA holiday-trading-hours and QuantConnect/Lean
# Data/market-hours/market-hours-database.json, Forex-oanda-[*].
# Keep dates explicit: an undocumented future holiday must not mask a gap.
FX_DAILY_CLOSURES = frozenset({
    '2016-01-01', '2016-12-25', '2017-01-01', '2018-12-25',
    '2019-01-01', '2019-12-25', '2020-01-01', '2020-12-25',
    '2021-01-01', '2022-12-25', '2022-12-26', '2023-01-01',
    '2023-01-02', '2023-12-24', '2023-12-25', '2023-12-31',
    '2024-01-01', '2024-12-25', '2025-01-01', '2025-12-25', '2026-01-01',
})
FX_HOLIDAY_CURRENCIES = frozenset({'EUR', 'USD', 'GBP', 'CHF', 'JPY', 'CAD', 'AUD', 'NZD'})


def fx_closed_day(day, source, target):
    return day.weekday() >= 5 or (day.isoformat() in FX_DAILY_CLOSURES
        and {source, target} <= FX_HOLIDAY_CURRENCIES)


def listing_calendar(metadata):
    if isinstance(metadata, dict):
        venue, timezone = metadata.get('exchangeName'), metadata.get('exchangeTimezoneName')
    else:
        venue, timezone = getattr(metadata, 'venue', ''), getattr(metadata, 'zone', '')
    calendar, zone = VENUES.get(venue, ('', ''))
    return (calendar, zone) if zone and timezone == zone else ('', '')


def legacy_yahoo_calendar(source, *, zone=None):
    """Source-less Yahoo caches predate holiday filtering. Require a verified replacement."""
    if not source or (source.provider, source.origin) != ('yahoo', 'Yahoo Finance'):
        return ''
    calendar, verified_zone = listing_calendar(source.coverage)
    return calendar if zone is None or zone == verified_zone else ''


@lru_cache(maxsize=64)
def exchange_calendar(name, year):
    import exchange_calendars as calendars
    return calendars.get_calendar(name, start=f'{year-1}-01-01', end=f'{year+1}-12-31')


@lru_cache(maxsize=32)
def _session_index(name, start_year, end_year):
    """Fetch one schedule per span, including for multi-decade charts."""
    if end_year - start_year <= 2:
        return exchange_calendar(name, start_year + 1).sessions
    import exchange_calendars as calendars
    return calendars.get_calendar(name, start=f'{start_year}-01-01', end=f'{end_year}-12-31').sessions


def session_dates(name, first, last):
    """Local scheduled days, inclusive, using the shared calendar spans."""
    if first > last:
        return ()
    index = _session_index(name, first.year, last.year)
    return tuple(index[index.slice_indexer(str(first), str(last))].date)


def trading_days(index, calendar):
    """Return a mask in local trading dates. Require an exact venue and zone."""
    days = index.tz_localize(None).normalize()
    if days.empty or not calendar:
        return days.notna()
    return days.isin(_session_index(calendar, days.min().year, days.max().year))


def rolling_start(months, now, zone, latest):
    """Earliest protected date in a rolling month or year request."""
    import pandas as pd

    moment = pd.Timestamp(now)
    if zone and moment.tz is not None:
        moment = moment.tz_convert(zone)
    offset = pd.DateOffset(months=months)
    start = (pd.Timestamp(moment.date()) - offset).date()
    # An entirely old delivery cannot establish that the previously
    # observed history expired. Keep protecting its own interval too.
    return start if start <= latest else (pd.Timestamp(latest) - offset).date()


def through_last_session(last, through, calendar):
    """A missing scheduled close cannot be replaced by an earlier weekday."""
    if not calendar or last >= through:
        return through
    sessions = _session_index(calendar, last.year, through.year)
    position = sessions.searchsorted(str(last), side='right')
    if position < len(sessions):
        return min(through, sessions[position].date() - timedelta(days=1))
    return through


def confirmed_through(bars, now: datetime):
    """Latest elapsed session day, irrespective of holes in delivered prices."""
    calendar, zone = listing_calendar(bars)
    if not calendar:
        return first_open_day(bars, now) - timedelta(days=1)
    if bars.source:
        now = bars.source.as_of(now)
    day = now.astimezone(ZoneInfo(zone)).date()
    exchange = exchange_calendar(calendar, day.year)
    if exchange.is_session(str(day)) and exchange.session_close(str(day)).to_pydatetime() > now:
        return day - timedelta(days=1)
    # No scheduled trading today also settles the bound. A closed Friday
    # can complete a week with the previous session's observation.
    return day


def first_open_day(bars: DailyBars, now: datetime):
    """Wait for the day to end in UTC, the date index and the publisher zone.

    Used for market FX and listings without a verified closing bell. A date
    label in a naive index does not cancel an explicit exchange time zone.
    """
    if source := getattr(bars, 'source', None):
        now = source.as_of(now)
    zones = [timezone.utc]
    if bars.frame.index.tz:
        zones.append(bars.frame.index.tz)
    if name := getattr(bars, 'zone', ''):
        try:
            zones.append(ZoneInfo(name))
        except (ValueError, ZoneInfoNotFoundError):
            if not bars.frame.index.tz:
                # Without an offset an unrecognized zone could still be on
                # the previous calendar date.
                zones.append(timezone(-timedelta(hours=12)))
    return min(now.astimezone(zone).date() for zone in zones)
