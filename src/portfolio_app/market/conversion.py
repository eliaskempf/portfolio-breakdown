"""Lineage for conversions of historical prices and cash on matching dates."""
from dataclasses import dataclass
from datetime import datetime, timezone

from portfolio_app.market.acquisition import Coverage, Provenance
from portfolio_app.market.contracts import Basis, FXPair
from portfolio_app.market.currencies import quote_unit


def check_history_unit(ticker, currency, source, *, listing_basis: Basis, normalized=False):
    """Raw risk prices retain quote subunits. Chart caches already use major units."""
    pair = FXPair.from_key(ticker)
    expected = listing_basis
    if pair:
        pair.check_units()
        if currency != pair.target:
            raise ValueError('Historical FX currency mismatch')
        expected = Basis.FX_ADJUSTED if listing_basis == Basis.ADJUSTED else Basis.FX
    if source and source.basis != expected:
        raise ValueError('History and source price bases disagree')
    if source and (unit := source.coverage.currency):
        if normalized and not pair:
            unit, _ = quote_unit(unit)
        if currency != unit:
            raise ValueError('History and source currencies disagree')


@dataclass(frozen=True)
class ConversionLeg:
    """A native series, or an FX observation multiplied or divided into the level."""
    currency: str
    source: Provenance | None
    fetched_at: str
    status: str
    pair: FXPair | None = None
    inverse: bool = False
    factor: float = 1.
    attempted_at: str = ''
    confirmed_through: str = ''

    @classmethod
    def from_history(cls, history, pair=None, *, inverse=False, factor=1.):
        return cls(history.currency, history.source, history.fetched_at, history.status, pair, inverse, factor,
                   getattr(history, 'attempted_at', ''),
                   getattr(history.prices, 'attrs', {}).get('confirmed_through', ''))

    def label(self):
        unit = f'{self.pair.base}/{self.pair.target}' if self.pair else self.currency
        if self.source is None:
            return unit
        return f'{unit} ({self.source.provider} · {self.source.origin})'


@dataclass(frozen=True)
class ConvertedSource(Provenance):
    """Computed on demand. Only the original histories enter the raw caches."""
    legs: tuple[ConversionLeg, ...] = ()


def timestamp(stamps, *, latest=False):
    """Keep the original timestamp, comparing instants across UTC offsets."""
    def instant(value):
        stamp = datetime.fromisoformat(value)
        return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)

    return (max if latest else min)((s for s in stamps if s), key=instant, default='')


def converted_source(legs, index, target, *, omitted=False):
    inputs = [leg.source for leg in legs if leg.source is not None]
    if index.empty or not inputs:
        return None
    # An unlabelled legacy input must never inherit another leg's publisher or basis.
    origin = '1' if legs[0].inverse else ''
    for leg in legs:
        if origin:
            origin += ' ÷ ' if leg.inverse else ' × '
        origin += leg.label()
    first, last = index.min().date().isoformat(), index.max().date().isoformat()
    partial = omitted or any(item.coverage.complete is False for item in inputs)
    bounds = [item.coverage.confirmed_through for item in inputs] + [leg.confirmed_through for leg in legs]
    through = min(filter(None, bounds), default='')
    return ConvertedSource(
        provider='calculated', origin=origin, basis=legs[0].source.basis if legs[0].source else '',
        retrieved=timestamp((item.retrieved for item in inputs), latest=True),
        started=timestamp(item.started or item.retrieved for item in inputs),
        coverage=Coverage(last, target, first, last, False if partial else None, confirmed_through=through),
        legs=tuple(legs),
    )
