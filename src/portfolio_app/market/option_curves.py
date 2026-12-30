"""Dated US Treasury evidence retained with automatic option estimates."""
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from portfolio_app.market.acquisition import Provenance, read_source
from portfolio_app.market.feeds import TREASURY_CSV
from portfolio_app.market.official_feeds import treasury_terms
from portfolio_app.market.rate_evidence import can_correct
from portfolio_app.portfolio.holdings import DataError


@dataclass(frozen=True)
class CurveInput:
    day: str
    terms: tuple[tuple[str, Decimal], ...]
    source: Provenance

    @classmethod
    def read(cls, record):
        if not isinstance(record, dict) or set(record) != {'day', 'terms', 'source'}:
            raise DataError('Missing Treasury evidence.')
        source = read_source(record['source'])
        terms = record['terms']
        if (not source or not terms or not isinstance(terms, list)
                or not all(isinstance(pair, list) and len(pair) == 2 for pair in terms)):
            raise DataError('Missing Treasury evidence.')
        canonical = treasury_terms(dict(terms))
        if len(terms) != len(canonical):
            raise DataError('Invalid Treasury terms.')
        return cls(record['day'], canonical, source)

    def verify(self, mark_day):
        when = date.fromisoformat(self.day)
        coverage = self.source.coverage
        if (when.isoformat() != self.day or not 0 <= (date.fromisoformat(mark_day) - when).days <= 7
                or self.source.basis != 'nominal par percent' or self.source.origin != TREASURY_CSV.origin
                or coverage.currency not in ('', 'USD') or coverage.first and self.day < coverage.first
                or coverage.last and self.day > coverage.last):
            raise DataError('Invalid Treasury observation for this mark.')

    def same_as(self, prior):
        # Refresh timestamps alone do not turn an unchanged mark into a new one.
        return prior is not None and self.day == prior.day and self.terms == prior.terms and replace(
            self.source, started=prior.source.started, retrieved=prior.source.retrieved) == prior.source


def check_curve_input(previous, candidate, retained=()):
    """Apply the publication rules again at the saved evidence boundary."""
    new = candidate.curve
    for saved in retained:
        if saved.terms != new.terms and not can_correct(saved.source, new.source, TREASURY_CSV):
            raise DataError('Conflicting Treasury observation for this mark.')
    if not previous or previous.rate is None or candidate.rate is None:
        return
    old = previous.curve
    if not new:
        if old and previous.date == candidate.date:
            raise DataError('Missing Treasury evidence for this mark.')
        return
    if not old:
        # Legacy marks record a calculated rate, but no verifiable raw curve.
        if (new.source.provider != TREASURY_CSV.id and previous.date == candidate.date
                and previous.rate != candidate.rate):
            raise DataError('Conflicting Treasury estimate for this mark.')
        return
    if new.day < old.day:
        raise DataError('The Treasury observation date moved backwards.')
    if new.day == old.day:
        revision = old.terms != new.terms
    else:
        # A newly released curve can advance an old estimate. Adding an
        # interior point to a previously covered interval is a revision.
        revision = new.day <= min(previous.date, old.source.coverage.last)
    if revision and not can_correct(old.source, new.source, TREASURY_CSV):
        raise DataError('Conflicting Treasury observation for this mark.')
