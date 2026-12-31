"""Comparison evidence for differently shaped deliveries of the same official series."""
from bisect import bisect_left
from collections.abc import Hashable, Mapping
from dataclasses import dataclass
from decimal import Decimal

from portfolio_app.market.acquisition import (
    Capability, Failure, Gateway, Provenance, Request, Source, Unavailable, preserves_order,
)

_Value = Decimal | tuple[tuple[str, Decimal], ...] | bytes


@dataclass(frozen=True, slots=True)
class _Point:
    value: _Value
    source: Provenance
    since: str  # Earliest covered date in a window containing this observation.
    sequence: int
    authorities: tuple[str, ...]

    @property
    def order(self):
        return self.source.request_time, self.sequence


def can_supersede(prior: Provenance | None, current: Provenance | None) -> bool:
    """Even matching values must not roll back the time used for later corrections."""
    return preserves_order(prior, current) and (prior is None or prior.origin == current.origin)


def can_correct(prior: Provenance, current: Provenance, authority: Source) -> bool:
    """A later authoritative delivery can correct a rate, a mirror cannot."""
    return current.origin == authority.origin and current.provider == authority.id and can_supersede(prior, current)


def check_rates(gateway: Gateway, series: Capability, key: Hashable, rates: Mapping[str, _Value],
                source: Provenance, authority: Source, *, first: str, last: str, same_delivery=False, sequence=0,
                confirms_gaps=True):
    """Check all overlapping effective dates, including cross-year lookbacks.

    Dates are ISO calendar days. Values within a series are always in the
    same unit. The returned financial data must still come from one delivery.
    A narrow revision can retire a cached answer without erasing other dates.
    Preserve interior gaps, but do not assume two disjoint requests covered
    the dates between them or that trailing days have already been published.
    A sparse mirror can establish individual values without establishing
    the absence of earlier values. It must still respect all known gaps.
    """
    order = source.request_time, sequence
    confirmed = (source.provider,) if source.provider == authority.id and source.origin == authority.origin else ()

    def require_correction(prior):
        if (same_delivery and prior.authorities and source.provider not in prior.authorities
                or not can_correct(prior.source, source, authority) or order < prior.order):
            raise Unavailable(Failure.CONFLICT)

    def reconcile(previous):
        known = previous or {}
        if any(first <= day <= last and day not in rates for day in known):
            raise Unavailable(Failure.INCOMPLETE)
        merged = known.copy()
        dates = None
        for day, rate in rates.items():
            since = first if confirms_gaps else day
            latest, index_at, authorities = source, sequence, confirmed
            if old := known.get(day):
                since = min(since, old.since)
                if old.value != rate:
                    require_correction(old)
                else:
                    # Remember which official deliveries confirmed the same
                    # value independently of the newest matching copy.
                    authorities = old.authorities
                    if confirmed and source.provider not in authorities:
                        authorities = (*authorities, source.provider)
                    if old.order >= order:
                        if since == old.since and authorities == old.authorities:
                            continue
                        latest, index_at = old.source, old.sequence
            elif known:
                # The next known date tells us whether an earlier delivery
                # covered this day without reporting an observation on it.
                if dates is None:
                    dates = sorted(known)
                index = bisect_left(dates, day)
                if index < len(dates):
                    successor = known[dates[index]]
                    if successor.since <= day:
                        require_correction(successor)
                        since = min(since, successor.since)
            merged[day] = _Point(rate, latest, since, index_at, authorities)
        per_date = 3584 if series == Capability.CURVE else 512
        return merged, 512 + per_date * len(merged)

    gateway.check_projection(Request(series, key), reconcile)
