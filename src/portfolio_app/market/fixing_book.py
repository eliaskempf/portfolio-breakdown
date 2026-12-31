"""Compact, immutable cache entries for validated daily ECB publications."""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType

from portfolio_app.market.acquisition import Coverage, Failure, Unavailable


@dataclass(frozen=True, slots=True)
class FixingBook:
    """Keep only published cells. Each lookup decodes one requested decimal.

    The feed parsers validate the three-letter currencies, canonical dates and
    positive finite Decimals. Their ASCII forms cannot contain field delimiters.
    Decimal's string form round-trips the exponent, including trailing zeros.
    """
    rows: Mapping[str, str]
    size: int

    @classmethod
    def from_days(cls, days: Iterable[tuple[str, Mapping[str, Decimal]]]):
        rows = {}
        weight = 512
        for day, values in days:
            line = ' '.join(f'{currency}={rate}' for currency, rate in values.items())
            rows[day] = line
            # ASCII data plus the date key, both string headers and dict entry.
            weight += 320 + len(line)
        return cls(MappingProxyType(rows), weight)

    def coverage(self):
        if not self.rows:
            raise Unavailable(Failure.MISSING)
        return Coverage(first=min(self.rows), last=max(self.rows))

    def rate(self, day: str, currency: str) -> Decimal | None:
        if row := self.rows.get(day):
            # All keys are exactly three uppercase letters. A number cannot
            # contain such a key followed by an equals sign.
            index = row.find(currency + '=')
            if index >= 0:
                start = index + 4
                end = row.find(' ', start)
                return Decimal(row[start:] if end == -1 else row[start:end])
        return None


def compact(load):
    """Row-oriented readers can pack while parsing. Other readers finish validation first."""
    data = load()
    return data if isinstance(data, FixingBook) else FixingBook.from_days(data.items())
