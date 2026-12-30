"""Calendar-independent bounds for the end of an observation's labelled day."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def first_open_day(bars, now: datetime):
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
            pass
    return min(now.astimezone(zone).date() for zone in zones)
