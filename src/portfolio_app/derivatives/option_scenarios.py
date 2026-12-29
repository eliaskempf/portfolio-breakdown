"""Incremental, cash-funded what-if results. No journal or market access."""

from dataclasses import dataclass

from portfolio_app.derivatives.option_model import intrinsic, sensitivities
from portfolio_app.portfolio.holdings import DataError


@dataclass(frozen=True)
class Scenario:
    gain: float
    shares: float | None
    gamma: float | None
    theta: float | None
    vega: float | None
    rho: float | None
    equity: float | None
    weight: float | None
    gross_multiple: float | None


def scenario(
    legs, debit, stamp, spot, rate, dividend, volatility, *, shares=0, equity=None, gross=None, underlying=None
):
    """Hold all existing assets fixed. Compare an additional investment funded from cash."""
    if len({(c.underlying_id, c.currency) for c, n in legs}) > 1:
        raise DataError('Use one underlying and currency for a scenario.')
    value = spot * shares
    delta = float(shares)
    incremental = abs(value)
    expired = False
    gamma = theta = vega = rho = 0.0
    for c, n in legs:
        units = n * c.multiplier
        if stamp > c.expiry:
            raise DataError('Select a date no later than first expiry.')
        if stamp == c.expiry:
            expired = True
            value += intrinsic(c, spot) * units
            continue
        model = sensitivities(c, stamp, spot, rate, dividend, volatility)
        value += model.value * units
        delta += model.delta * units
        incremental += abs(model.delta * units * spot)
        gamma += model.gamma * units
        theta += model.theta * units
        vega += model.vega * units
        rho += model.rho * units
    gain = value - float(debit)
    after = None if equity is None else equity + gain
    valid = not expired and after is not None and after > 0
    return Scenario(
        gain,
        None if expired else delta,
        None if expired else gamma,
        None if expired else theta,
        None if expired else vega,
        None if expired else rho,
        after,
        (underlying + delta * spot) / after if valid and underlying is not None else None,
        (gross + incremental) / after if valid and gross is not None else None,
    )
