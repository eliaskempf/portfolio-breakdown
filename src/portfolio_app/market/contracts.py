"""Financial acquisition contracts. Dates refer to the instrument's local market."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

from portfolio_app.market.acquisition import Provenance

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
    PREMIUM = 'option premium'
    DIVIDENDS = 'distribution history'


@dataclass(frozen=True)
class FXPair:
    """One unit of base costs the quoted amount in target currency."""
    base: str
    target: str = 'EUR'

    def __post_init__(self):
        if not all(len(c) == 3 and c.isalpha() and c.isupper() for c in (self.base, self.target)):
            raise ValueError('Expected ordered three-letter currency codes.')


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
        if isinstance(self.instrument, FXPair) != (self.basis == Basis.FX):
            raise ValueError('Specify both currencies for a market FX request.')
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


@dataclass(frozen=True)
class OptionChain:
    calls: pd.DataFrame | None
    puts: pd.DataFrame | None
    underlying: dict
    expiry: str = ''
    source: Provenance | None = None


class DailyProvider(Protocol):
    def daily(self, request: DailyRequest) -> DailyBars: ...


class DirectoryProvider(Protocol):
    def search(self, query: str, limit: int) -> list[Instrument]: ...
    def details(self, ticker: str) -> ListingDetails: ...


class StatisticsProvider(Protocol):
    def fundamentals(self, ticker: str) -> Fundamentals: ...


class OptionsProvider(Protocol):
    def expiries(self, ticker: str) -> tuple[str, ...]: ...
    def chain(self, ticker: str, expiry: str) -> OptionChain: ...
