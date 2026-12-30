"""Comparison evidence for differently shaped deliveries of the same official series."""
from datetime import datetime
from decimal import Decimal

from portfolio_app.market.acquisition import Capability, Failure, Gateway, Provenance, Request, Source, Unavailable


def _started(source):
    return datetime.fromisoformat(source.started or source.retrieved)


def can_correct(prior: Provenance, current: Provenance, authority: Source) -> bool:
    """A later authoritative delivery can correct a rate, a mirror cannot."""
    return (prior.origin == current.origin == authority.origin and current.provider == authority.id
            and _started(current) >= _started(prior))


def check_rates(gateway: Gateway, series: Capability, currency: str, rates: dict[str, Decimal],
                source: Provenance, authority: Source, *, first: str, last: str, same_delivery=False):
    """Check all overlapping effective dates, including cross-year lookbacks.

    Dates are ISO calendar days. Values within a series are always in the
    same unit. The returned financial data must still come from one delivery.
    A narrow revision can retire a cached answer without erasing other dates.
    """
    def reconcile(previous):
        known = previous or {}
        if any(first <= day <= last and day not in rates for day in known):
            raise Unavailable(Failure.INCOMPLETE)
        merged = known.copy()
        started = _started(source)
        for day, rate in rates.items():
            if day in known:
                old, prior = known[day]
                if old != rate:
                    if (same_delivery and prior.provider != source.provider
                            or not can_correct(prior, source, authority)):
                        raise Unavailable(Failure.CONFLICT)
                elif prior is source or _started(prior) >= started:
                    continue
            merged[day] = rate, source
        return merged, 512 + 512 * len(merged)

    gateway.check_projection(Request(series, currency), reconcile)
