"""One historical SOFR publication attempt per application state directory.

OFR's Short-term Funding Monitor updates at most daily and can miss later
New York Fed revisions. Keep this delivery out of current-rate decisions.
The durable receipt contains only the UTC attempt time, never observations.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from portfolio_app.market.acquisition import Failure, Unavailable
from portfolio_app.market.official_feeds import Fetch, SOFR_START, sofr_ofr
from portfolio_app.settings import state_path
from portfolio_app.workspace.atomic_file import staged_text
from portfolio_app.workspace.locking import write_lock


def _reserve(now: datetime) -> None:
    """Charge before I/O, including failures, restarts and simultaneous refreshes."""
    try:
        path = state_path() / 'market' / 'ofr-fnyr-sofr-a.attempt'
        with write_lock(path.with_suffix('.lock'), blocking=False):
            try:
                with path.open('rb') as stream:
                    stamp = stream.read(80).decode('ascii')
            except FileNotFoundError:
                pass
            else:
                previous = datetime.fromisoformat(stamp)
                if previous.tzinfo != timezone.utc or previous.isoformat() != stamp:
                    raise ValueError('Invalid OFR reservation')
                # A New York calendar day can last 25 hours.
                zone = ZoneInfo('America/New_York')
                if (now - previous < timedelta(days=1)
                        or now.astimezone(zone).date() <= previous.astimezone(zone).date()):
                    raise Unavailable(Failure.LIMITED)
            with staged_text(path, lambda handle: handle.write(now.isoformat()), sync=True) as staged:
                staged.replace(path)
    except Unavailable:
        raise
    except (OSError, ValueError, OverflowError):
        raise Unavailable(Failure.BUSY) from None


def historical_sofr(start: date, end: date, fetch: Fetch, *, now=None) -> dict[date, Decimal]:
    """Fetch once across all windows. Only prior observations may be projected."""
    now = datetime.now(timezone.utc) if now is None else now.astimezone(timezone.utc)
    yesterday = now.astimezone(ZoneInfo('America/New_York')).date() - timedelta(days=1)
    if start < SOFR_START or start > end or end >= yesterday:
        raise Unavailable(Failure.UNSUPPORTED)
    _reserve(now)
    rows = sofr_ofr(SOFR_START, yesterday, fetch)
    # A later effective observation demonstrates that the requested period
    # has closed even on a holiday. No guessed business-day calendar.
    if min(rows) != SOFR_START or max(rows) <= end:
        raise Unavailable(Failure.INCOMPLETE)
    del rows[max(rows)]
    if not any(start <= day <= end for day in rows):
        raise Unavailable(Failure.MISSING)
    return rows
