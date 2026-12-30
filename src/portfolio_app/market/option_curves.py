"""Dated US Treasury evidence retained with automatic option estimates."""
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal

from portfolio_app.derivatives.derivative_types import decimal, iso_date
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
    # A December curve used in January also relies on the absence of an
    # eligible row in the successfully checked January publication.
    mark_year: Provenance | None = None

    @classmethod
    def read(cls, record):
        if not isinstance(record, dict) or set(record) - {'mark_year'} != {'day', 'terms', 'source'}:
            raise DataError('Missing Treasury evidence.')
        source = read_source(record['source'])
        terms = record['terms']
        if (not source or not terms or not isinstance(terms, list)
                or not all(isinstance(pair, list) and len(pair) == 2 for pair in terms)):
            raise DataError('Missing Treasury evidence.')
        canonical = treasury_terms(dict(terms))
        if len(terms) != len(canonical):
            raise DataError('Invalid Treasury terms.')
        return cls(record['day'], canonical, source, read_source(record.get('mark_year')))

    def verify(self, mark_day):
        when = date.fromisoformat(self.day)
        coverage = self.source.coverage
        if (when.isoformat() != self.day or not 0 <= (date.fromisoformat(mark_day) - when).days <= 7
                or self.source.basis != 'nominal par percent' or self.source.origin != TREASURY_CSV.origin
                or coverage.currency not in ('', 'USD') or coverage.first and self.day < coverage.first
                or coverage.last and self.day > coverage.last):
            raise DataError('Invalid Treasury observation for this mark.')
        if self.mark_year:
            scope = self.mark_year.coverage
            first, last = date.fromisoformat(scope.first), date.fromisoformat(scope.last)
            day = date.fromisoformat(mark_day)
            if (when.year == day.year or not day < first <= last or last.year != day.year
                    or scope.currency not in ('', 'USD') or self.mark_year.basis != self.source.basis
                    or self.mark_year.origin != self.source.origin):
                raise DataError('Invalid Treasury coverage for this mark.')

    def checked_gaps(self, mark_day):
        """Only dates between the selected curve and the mark can change this estimate."""
        selected, end = date.fromisoformat(self.day), date.fromisoformat(mark_day)
        for offset in range(1, (end - selected).days + 1):
            point = (selected + timedelta(days=offset)).isoformat()
            if point[:4] != self.day[:4]:
                # Older combined readers checked January first but only kept
                # the December provenance. Do not authorize a mirror revision.
                yield point, self.mark_year or self.source
            elif point <= self.source.coverage.last:
                yield point, self.source

    def same_as(self, prior):
        # Refresh timestamps alone do not turn an unchanged mark into a new one.
        def same(current, old):
            if current is None or old is None:
                return current is old
            return replace(current, started=old.started, retrieved=old.retrieved) == old

        return (prior is not None and self.day == prior.day and self.terms == prior.terms
                and same(self.source, prior.source) and same(self.mark_year, prior.mark_year))


@dataclass(frozen=True)
class RateCheck:
    """Last accepted rate for comparison only while a newer trade lacks a model."""

    date: str
    rate: Decimal
    curve: CurveInput | None

    @classmethod
    def read(cls, record):
        if not isinstance(record, dict) or set(record) != {'date', 'rate', 'curve'}:
            raise DataError('Invalid saved Treasury comparison.')
        curve = CurveInput.read(record['curve']) if record['curve'] is not None else None
        day = iso_date(record['date'])
        if curve:
            curve.verify(day)
        return cls(day, decimal(record['rate'], 'rate'), curve)

    @classmethod
    def last(cls, quote):
        if quote is None or quote.source == 'Manual':
            return None
        if quote.rate is None:
            return quote.prior_rate
        return cls(quote.date, quote.rate, quote.curve)


def check_curve_input(previous, candidate, retained=(), gaps=()):
    """Apply the publication rules again at the saved evidence boundary."""
    new = candidate.curve
    if any(not can_correct(source, new.source, TREASURY_CSV) for source in gaps):
        raise DataError('Conflicting Treasury observation for this mark.')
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
    # A newly released curve can advance an old estimate. Adding an
    # interior point to a previously covered interval is a revision.
    prior = (old.source if new.day == old.day and old.terms != new.terms
             else dict(old.checked_gaps(previous.date)).get(new.day))
    if prior and not can_correct(prior, new.source, TREASURY_CSV):
        raise DataError('Conflicting Treasury observation for this mark.')
