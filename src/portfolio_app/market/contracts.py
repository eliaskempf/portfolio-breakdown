"""Financial acquisition contracts. Dates refer to the instrument's local market."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
import re
from typing import TYPE_CHECKING, Protocol

from portfolio_app.market.acquisition import Failure, Provenance, Unavailable
from portfolio_app.market.currencies import SUBUNITS

if TYPE_CHECKING:
    import pandas as pd
    from portfolio_app.analytics.fundamentals import Fundamentals
    from portfolio_app.market.instruments import Instrument


class Basis(StrEnum):
    # A close normalized for subsequent splits is different from the cash
    # value of one share on the original trading day.
    CLOSE = 'split-normalized close'
    ADJUSTED = 'dividend-adjusted close'
    ACTIONS = 'split-normalized close and actions'
    FX = 'market FX'
    FX_ADJUSTED = 'adjusted market FX'
    PREMIUM = 'option premium'
    DIVIDENDS = 'distribution history'


@dataclass(frozen=True)
class FXPair:
    """One unit of base costs the quoted amount in target currency."""
    base: str
    target: str = 'EUR'

    def __post_init__(self):
        if not all(isinstance(c, str) and re.fullmatch('[A-Z]{3}', c) for c in (self.base, self.target)):
            raise ValueError('Expected ordered three-letter currency codes.')

    def check_units(self):
        if self.base in SUBUNITS or self.target in SUBUNITS:
            raise ValueError('Use major currency units for market FX.')

    @property
    def key(self) -> str:
        """Historical cache identifier. Each adapter maps the pair to its own symbol."""
        return f'{self.base}{self.target}=X'

    @classmethod
    def from_key(cls, value: str) -> FXPair | None:
        if isinstance(value, str) and re.fullmatch('[A-Z]{6}=X', value):
            return cls(value[:3], value[3:6])
        return None


@dataclass(frozen=True)
class DailyRequest:
    """Exactly one listing, contract or currency pair. The end day is exclusive."""
    instrument: str | FXPair
    basis: Basis = Basis.CLOSE
    start: str = ''
    end: str = ''
    period: str = ''
    include_session: bool = False
    currency: str = ''
    venue: str = ''
    timeout: int = field(default=10, compare=False)
    pin: str = ''
    # Additional required fields constrain projections, e.g. tax vs performance.
    required: tuple[str, ...] = ()

    def __post_init__(self):
        if not self.instrument or bool(self.period) == bool(self.start):
            raise ValueError('Specify an instrument and either a period or a start date.')
        if isinstance(self.instrument, FXPair) != (self.basis in (Basis.FX, Basis.FX_ADJUSTED)):
            raise ValueError('Specify both currencies for a market FX request.')
        if self.include_session and self.basis not in (Basis.CLOSE, Basis.ACTIONS):
            raise ValueError('Monitoring session quotes require native closes or action histories.')
        if isinstance(self.instrument, FXPair):
            self.instrument.check_units()
            if self.currency and self.currency != self.instrument.target:
                raise ValueError('The quote currency must match the target of the FX pair.')
        if self.start:
            date.fromisoformat(self.start)
        if self.end:
            date.fromisoformat(self.end)
        if self.end and (not self.start or self.start >= self.end):
            raise ValueError('Invalid daily data interval.')


@dataclass(frozen=True)
class DailyBars:
    """Read-only daily table in quoted units, with only the requested metadata.

    Close, Adj Close, Stock Splits (new/old) and Dividends share the exchange
    date index. The requested basis defines Close. Preserve missing fields,
    incomplete bars and the currency's case through validation.
    """
    frame: pd.DataFrame
    currency: str
    venue: str = ''
    zone: str = ''
    regular_end: object = None
    price: float | None = None
    price_time: object = None
    source: Provenance | None = None
    instrument: str | FXPair | None = None
    basis: Basis | None = None


@dataclass(frozen=True)
class ListingDetails:
    currency: str = ''
    isin: str = ''
    kind: str = field(default='', compare=False)
    profile_retrieved: str = field(default='', compare=False)


def verify_listing(previous: ListingDetails | None, incoming: ListingDetails | None, *, replacing=True):
    """Compare declared listing fields. Replacements must preserve known identity."""
    from portfolio_app.market.currencies import quote_unit

    if not previous:
        return
    incoming = incoming or ListingDetails()
    if (previous.currency and incoming.currency and quote_unit(previous.currency) != quote_unit(incoming.currency)
            or previous.isin and incoming.isin and previous.isin != incoming.isin
            or previous.kind and incoming.kind and previous.kind != incoming.kind):
        raise Unavailable(Failure.CONFLICT)
    if replacing and (previous.currency and not incoming.currency or previous.isin and not incoming.isin
                      or previous.kind and not incoming.kind):
        raise Unavailable(Failure.INCOMPLETE)


@dataclass(frozen=True)
class MinuteCloses:
    """Five days of regular-session, unadjusted closes indexed by minute start."""
    prices: pd.Series
    instrument: str
    currency: str
    source: Provenance | None = None


@dataclass(frozen=True)
class OptionChain:
    calls: pd.DataFrame | None
    puts: pd.DataFrame | None
    underlying: dict
    expiry: str = ''
    source: Provenance | None = None


class DailyProvider(Protocol):
    def daily(self, request: DailyRequest) -> DailyBars: ...


class RejectedListings(Unavailable):
    """No usable rows. Known exclusions are still relevant to a saved draft."""

    def __init__(self, conflicts: frozenset[str]):
        super().__init__(Failure.CONFLICT)
        self.conflicts = conflicts


class SearchResults(list['Instrument']):
    """Keep the list interface while retaining evidence excluded by an adapter.

    An omitted listing can be supplied by a local directory. A contradicted
    symbol cannot. Keep that distinction across gateway copies and cache hits.
    """
    def __init__(self, rows: Iterable[Instrument], *, conflicts: Iterable[str] = (), unscoped_conflict=False):
        super().__init__(rows)
        self.conflicts = frozenset(conflicts)
        self.unscoped_conflict = unscoped_conflict

    def copy(self):
        return SearchResults(self, conflicts=self.conflicts, unscoped_conflict=self.unscoped_conflict)

    def checked(self) -> SearchResults:
        # Empty and contradicted is not the same as a successful no-match.
        # Delay this check until after acquisition. A generic failed attempt
        # keeps a safe reason code and would discard the rejected symbols.
        if self.conflicts and not self:
            raise RejectedListings(self.conflicts)
        return self


class DirectoryProvider(Protocol):
    def search(self, query: str, limit: int) -> list[Instrument]: ...
    def details(self, ticker: str) -> ListingDetails: ...


class StatisticsProvider(Protocol):
    def fundamentals(self, ticker: str) -> Fundamentals: ...


class OptionsProvider(Protocol):
    def expiries(self, ticker: str) -> tuple[str, ...]: ...
    def chain(self, ticker: str, expiry: str) -> OptionChain: ...
