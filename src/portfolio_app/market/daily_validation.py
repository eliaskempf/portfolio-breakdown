"""Identity, units and comparable daily coverage across market providers."""
from __future__ import annotations

from dataclasses import replace
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from portfolio_app.market.acquisition import Coverage, Failure, Unavailable
from portfolio_app.market.contracts import Basis, DailyBars, DailyRequest, FXPair
from portfolio_app.market.currencies import quote_unit
from portfolio_app.market.sessions import confirmed_through, rolling_start


def _named_zone(bars):
    if bars.zone:
        try:
            return ZoneInfo(bars.zone)
        except (ValueError, ZoneInfoNotFoundError):
            pass  # Unknown exchange zones still allow dated historical closes.


def _zone(bars):
    return _named_zone(bars) or bars.frame.index.tz or 'UTC'


def check_daily(request: DailyRequest, bars: DailyBars, now) -> Coverage:
    """Check identity and units before the cache. Features decide session completion."""
    import numpy as np
    import pandas as pd

    if bars.instrument != request.instrument or bars.basis != request.basis:
        raise Unavailable(Failure.CONFLICT)
    frame = bars.frame
    if frame.empty:
        raise Unavailable(Failure.MISSING)
    if (not isinstance(frame.index, pd.DatetimeIndex) or frame.index.hasnans
            or not frame.columns.is_unique or not frame.index.is_monotonic_increasing):
        raise Unavailable(Failure.INVALID)
    if bars.venue and request.venue and bars.venue != request.venue:
        raise Unavailable(Failure.CONFLICT)
    if request.venue and not bars.venue:
        raise Unavailable(Failure.INCOMPLETE)
    # Listed prices keep their native subunit for the valuation layer.
    # Ordered FX closes are already rates per whole unit on both sides.
    if isinstance(request.instrument, FXPair):
        currency, expected = bars.currency, request.instrument.target
    else:
        currency, _ = quote_unit(bars.currency)
        expected = request.currency
    if expected and currency != expected:
        raise Unavailable(Failure.CONFLICT)
    if not re.fullmatch('[A-Z]{3}', currency):
        raise Unavailable(Failure.INCOMPLETE)
    fields = {'Close', *request.required}
    if request.basis == Basis.DIVIDENDS:
        fields = {'Dividends'}
    if not fields <= set(frame) or request.include_session and not bars.zone:
        raise Unavailable(Failure.INCOMPLETE)
    local = frame.index.tz_localize(None).normalize()
    if local.has_duplicates:
        raise Unavailable(Failure.CONFLICT)
    first, last = local[0].date().isoformat(), local[-1].date().isoformat()
    today = pd.Timestamp(now).tz_convert(_zone(bars)).date().isoformat()
    if last > today or request.start and first < request.start or request.end and last >= request.end:
        raise Unavailable(Failure.CONFLICT)
    partial = False
    for field in fields:
        if (not pd.api.types.is_numeric_dtype(frame[field]) or pd.api.types.is_bool_dtype(frame[field])
                or pd.api.types.is_complex_dtype(frame[field])):
            raise Unavailable(Failure.INVALID)
        values = frame[field].to_numpy(dtype=float, na_value=np.nan)
        missing = np.isnan(values)
        if missing.all() or np.isinf(values).any():
            raise Unavailable(Failure.INVALID)
        if field in ('Close', 'Adj Close') and np.any(values <= 0):
            raise Unavailable(Failure.INVALID)
        if field in ('Stock Splits', 'Dividends') and (np.any(values < 0) or missing.any()):
            raise Unavailable(Failure.INCOMPLETE)
        partial |= bool(missing.any())
    # A trailing blank day is not an observation. Preserve internal gaps
    # and keep the calendar-aware completion decision with each consumer.
    present = frame['Dividends' if request.basis == Basis.DIVIDENDS else 'Close'].notna()
    if partial:
        observed = local[present.to_numpy()]
        first, last = observed[0].date().isoformat(), observed[-1].date().isoformat()
    zone = getattr(_named_zone(bars), 'key', '') or getattr(frame.index.tz, 'key', '') or getattr(frame.index.tz, 'zone', '') or ''
    return Coverage(last, bars.currency, first, last, False if partial else None,
                    venue=bars.venue, zone=zone)


def consistent(request, provider, bars, previous_key, previous, requested):
    """Compare only like-for-like history, including overlapping windows.

    Issuers can correct their own history. Retire affected earlier responses
    together so that an old projection cannot undo the correction. A provider
    change must agree on every already known completed observation.
    """
    import pandas as pd

    old, _ = previous_key
    if (request.instrument != old.instrument or request.basis != old.basis
            or request.venue != old.venue or request.currency != old.currency
            or request.end != old.end and request.basis != Basis.FX):
        return False
    cross_window = request.period != old.period or request.include_session != old.include_session
    same = provider.id == previous.source.provider
    if same and cross_window:
        # A provider's own period-specific queries keep their cache and
        # refresh semantics. A switch must preserve completed common days.
        return False
    prior = previous.value
    if (request.start and old.end and request.start >= old.end
            or request.end and old.start and request.end <= old.start):
        return False
    # Listings can report the same pence as GBp or GBX. An ordered FX leg
    # must always report its exact target currency, with no scaling.
    changed = (bars.currency != prior.currency if isinstance(request.instrument, FXPair)
               else quote_unit(bars.currency) != quote_unit(prior.currency))
    if (changed or prior.venue and prior.venue != bars.venue
            or _named_zone(prior) and prior.zone != bars.zone
            or request.end == old.end and bars.frame.index[-1].date() < prior.frame.index[-1].date()):
        raise Unavailable(Failure.CONFLICT)
    if not same and (_zone(prior) != _zone(bars) or (not isinstance(request.instrument, FXPair)
                     and (not bars.venue or not bars.zone or prior.venue != bars.venue))):
        raise Unavailable(Failure.INCOMPLETE)
    before, after = prior.frame.copy(deep=False), bars.frame.copy(deep=False)
    before.index = before.index.tz_localize(None).normalize()
    after.index = after.index.tz_localize(None).normalize()
    if not same:
        acquired = pd.Timestamp(previous.source.started or previous.source.retrieved)
        through = pd.Timestamp(confirmed_through(prior, acquired))
    if request.start:
        before = before.loc[request.start:]
    if request.end:
        before = before.loc[before.index < request.end]
    rolling = re.fullmatch(r'([1-9][0-9]*)(d|mo|y)', request.period)
    if rolling and not before.empty:
        # The response's first date does not define the requested window.
        # A five-session quote may roll one session for each new bar. Month
        # and year queries roll by calendar date, including leap years.
        count, unit = int(rolling[1]), rolling[2]
        if unit == 'd' and (cross_window or after.index[-1] > before.index[-1]):
            arrived = int((after.index > before.index[-1]).sum())
            before = before.tail(max(0, count - arrived))
        elif unit != 'd':
            months = count if unit == 'mo' else count * 12
            start = rolling_start(months, requested, _zone(bars), after.index[-1].date())
            before = before.loc[pd.Timestamp(start):]
    columns = {'Close', 'Adj Close', 'Dividends', 'Stock Splits'} & set(before) & set(after)
    # A corrected delivery may add a previously absent date or fill a blank.
    # Compare additions inside the old request only. An earlier start or
    # later end outside that range does not change the old observations.
    overlapping = after
    if old.start:
        overlapping = overlapping.loc[old.start:]
    elif cross_window:
        # Widening a five-session quote adds older prices without
        # superseding a still valid quote from the other provider.
        overlapping = overlapping.loc[prior.frame.index[0].tz_localize(None).normalize():]
    if old.end:
        overlapping = overlapping.loc[overlapping.index < old.end]
    changed = False
    for column in columns:
        known = before[column].dropna()
        if not changed and not overlapping[column].dropna().index.isin(known.index).all():
            changed = True
        if known.empty:
            continue
        replacement = after[column].reindex(known.index)
        if replacement.isna().any():
            raise Unavailable(Failure.INCOMPLETE)
        different = ~replacement.eq(known).fillna(False)
        if not same and different.loc[different.index <= through].any():
            raise Unavailable(Failure.CONFLICT)
        changed |= same and bool(different.any())
    return changed


def project(request: DailyRequest, previous: DailyRequest, bars: DailyBars):
    """Reuse only an entire same-basis interval. Never splice histories.

    Keep the end anchor for actions and adjusted closes. A later split can
    affect every older value. Periods and session snapshots depend on wall time.
    """
    if previous.instrument != request.instrument or previous.basis != request.basis:
        return None
    if request.period and replace(request, required=previous.required) == previous:
        return bars  # Identical wire request. Revalidate every required field.
    if (not request.start or not previous.start or previous.start > request.start
            or previous.currency != request.currency or previous.venue != request.venue
            or previous.include_session or request.include_session or request.pin != previous.pin):
        return None
    if request.end != previous.end and (request.basis != Basis.FX or not request.end or not previous.end
                                        or previous.end < request.end):
        return None
    local = bars.frame.index.tz_localize(None)
    keep = local >= request.start
    if request.end:
        keep &= local < request.end
    if not keep.any():
        return None
    return replace(bars, frame=bars.frame[keep])
