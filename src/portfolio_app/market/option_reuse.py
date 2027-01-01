"""Automatic prices carried into a manual option mark, separate from model inputs."""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from portfolio_app.derivatives.derivative_types import decimal, identifier, iso_date
from portfolio_app.portfolio.holdings import DataError

_NY = ZoneInfo('America/New_York')


def _stamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo:
            return stamp
    except (TypeError, ValueError):
        pass
    raise DataError('Invalid time for a reused option price.')


def _line(quote, label):
    prefix = label + ' · '
    lines = [text[len(prefix):] for text in str(quote.assumptions).splitlines()[1:] if text.startswith(prefix)]
    if not lines:
        return None  # Older quotes recorded only the trading date.
    if len(lines) != 1 or not lines[0]:
        raise DataError('Ambiguous evidence for a reused option price.')
    return lines[0]


def check_price_times(quote):
    """A later cache hit cannot validate a post-delivery observation."""
    retrieved = _stamp(quote.retrieved)
    if quote.premium_time and quote.premium_time > retrieved:
        raise DataError('Option premium after delivery.')
    spot = _line(quote, 'Spot')
    if spot and _stamp(spot) > retrieved:
        raise DataError('Option spot after delivery.')


def usable_observations(quote):
    """Project old receipts conservatively, without changing the saved record."""
    if not quote or quote.source == 'Manual' or quote.symbol:
        return quote  # New automatic receipts are checked when read and written.
    try:
        received = _stamp(quote.retrieved)
        if quote.premium_time and quote.premium_time > received:
            return None
        spot = _line(quote, 'Spot')
        if spot and _stamp(spot) > received:
            # Only the trade or midpoint can stand on its own. Strip the
            # model and its inputs from the view used for analysis and edits.
            if quote.premium is None:
                return None
            evidence = [line for line in str(quote.assumptions).splitlines()[1:]
                        if line.startswith(('Option chain · ', 'Premium · '))]
            return replace(quote, assumptions='\n'.join(['', *evidence]), spot=None, delta=None, iv=None,
                           rate=None, curve=None, dividend=None, gamma=None, theta=None, vega=None, rho=None)
    except DataError:
        return None
    return quote


@dataclass(frozen=True)
class ReusedPrices:
    contract_id: str
    checked_symbol: str
    symbol: str | None
    date: str
    source: str
    retrieved: str
    chain: str | None
    premium: Decimal | None
    premium_at: str | None
    spot: Decimal | None
    spot_at: str | None
    derived_delta: Decimal | None = None
    derived_iv: Decimal | None = None

    def __post_init__(self):
        iso_date(self.date)
        if self.symbol is not None and self.symbol != self.checked_symbol:
            raise DataError('Mismatched option symbol.')
        for text in (self.contract_id, self.checked_symbol, self.source, self.chain if self.chain is not None else 'unknown'):
            if len(identifier(text).splitlines()) != 1:
                raise DataError('Invalid reused option price source.')
        retrieved = _stamp(self.retrieved)
        if self.source == 'Manual' or self.premium is self.spot is None:
            raise DataError('Missing automatic price evidence.')
        for name in ('derived_delta', 'derived_iv'):
            if (value := getattr(self, name)) is not None:
                object.__setattr__(self, name, decimal(value, name))
        for name in ('premium', 'spot'):
            value = getattr(self, name)
            if value is not None:
                value = decimal(value, name)
                if value <= 0:
                    raise DataError('Invalid reused option price.')
                object.__setattr__(self, name, value)
            when = getattr(self, name + '_at')
            if when is not None:
                stamp = _stamp(when)
                start = datetime.fromisoformat(self.date).replace(tzinfo=_NY)
                tolerance = timedelta(minutes=30) if name == 'spot' else timedelta()
                if (value is None or stamp > retrieved or stamp < start - tolerance
                        or stamp >= start + timedelta(days=1) + tolerance):
                    raise DataError('Mismatched option price time.')
        if (self.premium_at and self.spot_at
                and abs((_stamp(self.premium_at) - _stamp(self.spot_at)).total_seconds()) > 1800):
            raise DataError('Misaligned option prices.')

    def fields(self):
        """Only these fields would lose their meaning without the price evidence."""
        values = dict(premium=self.premium, spot=self.spot, delta=self.derived_delta, iv=self.derived_iv)
        return {name: value for name, value in values.items() if value is not None}

    def verify(self, quote):
        if (quote.source != 'Manual' or quote.contract_id != self.contract_id or quote.date != self.date
                or any(getattr(quote, key) != value for key, value in self.fields().items())):
            raise DataError('Mismatched reused option prices.')

    def without_prices(self, quote):
        """Keep independent manual fields when the checked symbol becomes ambiguous."""
        return replace(quote, reused=None, **dict.fromkeys(self.fields()))

    def description(self):
        parts = []
        if self.premium is not None:
            parts.extend(('Premium', self.source, self.premium_at))
        if self.spot is not None:
            parts.extend(('Spot', self.spot_at))
        parts.extend(('Option chain', self.chain or 'Source not recorded', 'Retrieved ' + self.retrieved))
        return ' · '.join(filter(None, parts))


def carry_prices(contract, previous, entered):
    """Only omitted same-day prices can inherit evidence. Explicit equal values are manual."""
    if not previous or entered.date != previous.date:
        return entered
    if (previous.contract_id != contract.id or entered.contract_id != contract.id or entered.source != 'Manual'
            or previous.symbol not in (None, contract.provider_symbol)
            or previous.reused and previous.reused.checked_symbol != contract.provider_symbol):
        raise DataError('Mismatched option series.')
    premium = previous.premium if entered.premium is None else None
    spot = previous.spot if entered.spot is None else None
    if premium is spot is None:
        return entered
    evidence = None
    if previous.source != 'Manual':
        chain = _line(previous, 'Option chain')
        if chain and ' · Retrieved ' in chain:
            chain, stamp = chain.rsplit(' · Retrieved ', 1)
            if _stamp(stamp) != _stamp(previous.retrieved):
                raise DataError('Mismatched option delivery time.')
        evidence = ReusedPrices(contract.id, contract.provider_symbol, previous.symbol, previous.date, previous.source,
                                previous.retrieved, chain, premium, _line(previous, 'Premium') if premium else None,
                                spot, _line(previous, 'Spot') if spot else None)
    elif old := previous.reused:
        keep_premium = premium is not None and old.premium is not None
        keep_spot = spot is not None and old.spot is not None
        if keep_premium or keep_spot:
            evidence = replace(old, premium=premium if keep_premium else None,
                               premium_at=old.premium_at if keep_premium else None,
                               spot=spot if keep_spot else None, spot_at=old.spot_at if keep_spot else None,
                               derived_delta=None, derived_iv=None)
    return replace(entered, premium=premium if entered.premium is None else entered.premium,
                   spot=spot if entered.spot is None else entered.spot, reused=evidence)


def estimate_manual(contract, quote):
    """Keep broker values separate from estimates that rely on a carried price."""
    from portfolio_app.derivatives.option_model import with_greeks

    model = with_greeks(contract, quote)
    prices = quote.reused
    # With explicit spot and IV, an old premium is not a model input.
    if prices and (prices.spot is not None or quote.iv is None):
        prices = replace(prices, derived_delta=model.delta if quote.delta is None else None,
                         derived_iv=model.iv if quote.iv is None else None)
    return replace(model, delta=quote.delta if quote.delta is not None else model.delta, reused=prices)
