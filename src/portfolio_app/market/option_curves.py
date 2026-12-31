"""Dated US Treasury evidence retained with automatic option estimates."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from portfolio_app.derivatives.derivative_types import decimal, iso_date
from portfolio_app.market.acquisition import Provenance, read_source
from portfolio_app.market.feeds import TREASURY_CSV
from portfolio_app.market.official_feeds import check_nominal_terms, treasury_terms
from portfolio_app.market.rate_evidence import can_correct, can_supersede
from portfolio_app.market.us_publications import before_first_curve, curve_latest, publication_dates
from portfolio_app.portfolio.holdings import DataError


@dataclass(frozen=True)
class CurveInput:
    day: str
    terms: tuple[tuple[str, Decimal], ...]
    source: Provenance
    # A December curve used in January also relies on the absence of an
    # eligible row in the successfully checked January publication.
    mark_year: Provenance | None = None
    # Alternatively, the calendar could preclude any January publication.
    # This never certifies a gap in a document we have not read.
    before_first_release: str | None = None

    @classmethod
    def read(cls, record):
        if (not isinstance(record, dict)
                or set(record) - {'mark_year', 'before_first_release'} != {'day', 'terms', 'source'}):
            raise DataError('Missing Treasury evidence.')
        source = read_source(record['source'])
        terms = record['terms']
        if (not source or not terms or not isinstance(terms, list)
                or not all(isinstance(pair, list) and len(pair) == 2 for pair in terms)):
            raise DataError('Missing Treasury evidence.')
        canonical = treasury_terms(dict(terms))
        if len(terms) != len(canonical):
            raise DataError('Invalid Treasury terms.')
        return cls(record['day'], canonical, source, read_source(record.get('mark_year')),
                   record.get('before_first_release'))

    def verify(self, mark_day):
        when = date.fromisoformat(self.day)
        coverage = self.source.coverage
        if (when.isoformat() != self.day or not 0 <= (date.fromisoformat(mark_day) - when).days <= 7
                or self.source.basis != 'nominal par percent' or self.source.origin != TREASURY_CSV.origin
                or coverage.currency not in ('', 'USD') or coverage.first and self.day < coverage.first
                or coverage.last and self.day > coverage.last):
            raise DataError('Invalid Treasury observation for this mark.')
        if self.before_first_release is not None:
            try:
                checked = datetime.fromisoformat(self.before_first_release)
            except (TypeError, ValueError) as exc:
                raise DataError('Invalid Treasury publication time for this mark.') from exc
            day = date.fromisoformat(mark_day)
            if (self.mark_year or when.year != day.year - 1 or not before_first_curve(day, checked)
                    or not self.source.request_time <= datetime.fromisoformat(self.source.retrieved) <= checked
                    or curve_latest(self.source.request_time) < when or coverage.last != self.day
                    or coverage.first != min(publication_dates(when.year)).isoformat()
                    or when != max(publication_dates(when.year))):
                raise DataError('Invalid Treasury publication time for this mark.')
            check_nominal_terms(when, dict(self.terms))
        if self.mark_year:
            scope = self.mark_year.coverage
            first, last = date.fromisoformat(scope.first), date.fromisoformat(scope.last)
            day = date.fromisoformat(mark_day)
            if (when.year == day.year or not day < first <= last or last.year != day.year
                    or scope.currency not in ('', 'USD') or self.mark_year.basis != self.source.basis
                    or self.mark_year.origin != self.source.origin):
                raise DataError('Invalid Treasury coverage for this mark.')

    def subsequent_dates(self, mark_day):
        """Only dates between the selected curve and the mark can change this estimate."""
        selected, end = date.fromisoformat(self.day), date.fromisoformat(mark_day)
        for offset in range(1, (end - selected).days + 1):
            yield (selected + timedelta(days=offset)).isoformat()

    def checked_gaps(self, mark_day):
        for point in self.subsequent_dates(mark_day):
            if point[:4] != self.day[:4]:
                if self.before_first_release:
                    continue
                # Older combined readers checked January first but only kept
                # the December provenance. Do not authorize a mirror revision.
                yield point, self.mark_year or self.source
            elif point <= self.source.coverage.last:
                yield point, self.source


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


class CurveEvidence:
    """Compare each mark with all series, including retained premium-only evidence."""

    def __init__(self):
        self.observed: dict[str, set[CurveInput]] = {}
        self.gaps: dict[str, set[Provenance]] = {}
        self.latest_year = ''

    def remember(self, mark):
        last = RateCheck.last(mark)
        if last and last.curve:
            # A January check can establish a new publication year even
            # when the rate itself was selected from December.
            checked = last.curve.day if last.curve.before_first_release else last.date
            self.latest_year = max(self.latest_year, checked[:4])
            self.observed.setdefault(last.curve.day, set()).add(last.curve)
            for point, source in last.curve.checked_gaps(last.date):
                self.gaps.setdefault(point, set()).add(source)

    def check(self, candidate):
        curve = candidate.curve
        if curve.before_first_release and self.latest_year >= candidate.date[:4]:
            raise DataError('Conflicting Treasury publication time for this mark.')
        # A known early close counts before it becomes calendar-mandatory.
        # The model's seven-day horizon bounds these lookups per contract.
        if any(day in self.observed for day in curve.subsequent_dates(candidate.date)):
            raise DataError('The Treasury observation date moved backwards.')
        if any(not can_correct(source, curve.source, TREASURY_CSV) for source in self.gaps.get(curve.day, ())):
            raise DataError('Conflicting Treasury observation for this mark.')
        for saved in self.observed.get(curve.day, ()):
            if (not can_supersede(saved.source, curve.source)
                    or saved.terms != curve.terms and not can_correct(saved.source, curve.source, TREASURY_CSV)):
                raise DataError('Conflicting Treasury observation for this mark.')
        for point, source in curve.checked_gaps(candidate.date):
            if any(not can_supersede(older, source) for older in self.gaps.get(point, ())):
                raise DataError('Conflicting Treasury observation for this mark.')


def check_curve_input(previous, candidate, retained=None):
    """Apply the publication rules again at the saved evidence boundary."""
    new = candidate.curve
    if retained and new:
        retained.check(candidate)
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
    if new.day == old.day and not can_supersede(old.source, new.source):
        raise DataError('Conflicting Treasury observation for this mark.')
    gaps = dict(new.checked_gaps(candidate.date))
    for day, source in old.checked_gaps(previous.date):
        if new.day < day <= candidate.date and not can_supersede(source, gaps.get(day)):
            raise DataError('Conflicting Treasury observation for this mark.')
    # A newly released curve can advance an old estimate. Adding an
    # interior point to a previously covered interval is a revision.
    prior = (old.source if new.day == old.day and old.terms != new.terms
             else dict(old.checked_gaps(previous.date)).get(new.day))
    if prior and not can_correct(prior, new.source, TREASURY_CSV):
        raise DataError('Conflicting Treasury observation for this mark.')
