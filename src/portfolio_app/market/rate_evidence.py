"""Comparison evidence for differently shaped deliveries of the same official series."""
from bisect import bisect_left
from collections.abc import Hashable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from portfolio_app.market.acquisition import Capability, Failure, Gateway, Provenance, Request, Source, Unavailable

_Value = Decimal | tuple[tuple[str, Decimal], ...]


@dataclass(frozen=True, slots=True)
class _Point:
    value: _Value
    source: Provenance
    since: str  # Earliest covered date in a window containing this observation.


def _started(source):
    return datetime.fromisoformat(source.started or source.retrieved)


def can_correct(prior: Provenance, current: Provenance, authority: Source) -> bool:
    """A later authoritative delivery can correct a rate, a mirror cannot."""
    return (prior.origin == current.origin == authority.origin and current.provider == authority.id
            and _started(current) >= _started(prior))


def check_rates(gateway: Gateway, series: Capability, key: Hashable, rates: Mapping[str, _Value],
                source: Provenance, authority: Source, *, first: str, last: str, same_delivery=False):
    """Check all overlapping effective dates, including cross-year lookbacks.

    Dates are ISO calendar days. Values within a series are always in the
    same unit. The returned financial data must still come from one delivery.
    A narrow revision can retire a cached answer without erasing other dates.
    Preserve interior gaps, but do not assume two disjoint requests covered
    the dates between them or that trailing days have already been published.
    """
    def require_correction(prior):
        if (same_delivery and prior.provider != source.provider
                or not can_correct(prior, source, authority)):
            raise Unavailable(Failure.CONFLICT)

    def reconcile(previous):
        known = previous or {}
        if any(first <= day <= last and day not in rates for day in known):
            raise Unavailable(Failure.INCOMPLETE)
        merged = known.copy()
        started = _started(source)
        dates = None
        for day, rate in rates.items():
            since, latest = first, source
            if old := known.get(day):
                since = min(first, old.since)
                if old.value != rate:
                    require_correction(old.source)
                elif old.source is source or _started(old.source) >= started:
                    if since == old.since:
                        continue
                    latest = old.source
            elif known:
                # The next known date tells us whether an earlier delivery
                # covered this day without reporting an observation on it.
                if dates is None:
                    dates = sorted(known)
                index = bisect_left(dates, day)
                if index < len(dates):
                    successor = known[dates[index]]
                    if successor.since <= day:
                        require_correction(successor.source)
                        since = min(first, successor.since)
            merged[day] = _Point(rate, latest, since)
        per_date = 3584 if series == Capability.CURVE else 512
        return merged, 512 + per_date * len(merged)

    gateway.check_projection(Request(series, key), reconcile)
