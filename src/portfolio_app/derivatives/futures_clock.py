"""Exchange business dates and settlement reference times, never retrieval times."""
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

EXCHANGE_ZONE = ZoneInfo('Europe/Berlin')


def utc_now():
    return datetime.now(timezone.utc)


def instant(value):
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        raise ValueError('Timestamp requires a timezone')
    return stamp


def business_date(now):
    return now.astimezone(EXCHANGE_ZONE).date()


def available_by(quote, stamp, cutoff):
    """A past market timestamp alone cannot establish when a price was known."""
    if cutoff is None:
        return True
    try:
        return stamp <= cutoff and (not quote.observed_at or instant(quote.observed_at) <= cutoff)
    except ValueError:
        # A local timestamp without a time zone cannot establish receipt order.
        return False


def settlement_reference(day):
    # The curated Eurex equity-index products specify 17:30 local reference.
    # This is a comparison/polling boundary, NOT the source publication time.
    return datetime.combine(day, time(17, 30), EXCHANGE_ZONE)
