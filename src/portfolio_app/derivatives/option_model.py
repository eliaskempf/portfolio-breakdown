"""Standard vanilla options. Prices per unit, volatility and rates in fractions."""

from dataclasses import dataclass, replace
from datetime import date
from functools import lru_cache
import math

import numpy as np
from scipy.optimize import brentq
from scipy.special import ndtr

from portfolio_app.portfolio.holdings import DataError


@dataclass(frozen=True)
class Greeks:
    value: float
    delta: float
    gamma: float
    theta: float  # one calendar day
    vega: float  # one volatility point
    rho: float  # one interest rate point
    volatility: float


def intrinsic(c, spot):
    return max(0.0, (spot - float(c.strike)) * (1 if c.right == 'call' else -1))


def _tree(c, spot, t, rate, dividend, vol, steps):
    """Cox-Ross-Rubinstein with continuous yield and early exercise at every node."""
    dt = t / steps
    log_up = vol * math.sqrt(dt)
    up = math.exp(log_up)
    discount = math.exp(-rate * dt)
    p = (math.exp((rate - dividend) * dt) - 1 / up) / (up - 1 / up)
    if not 0 <= p <= 1:
        raise DataError('No valid risk-neutral probability at this volatility.')
    prices = spot * np.exp(log_up * np.arange(-steps, steps + 1, 2))
    strike = float(c.strike)
    sign = 1 if c.right == 'call' else -1
    values = np.maximum(0.0, sign * (prices - strike))
    for n in range(steps, 0, -1):
        if n == 2:
            left, right = np.diff(values) / np.diff(prices)
            gamma = 2 * (right - left) / (prices[2] - prices[0])
        if n == 1:
            delta = (values[1] - values[0]) / (prices[1] - prices[0])
        prices = prices[:-1] * up
        hold = discount * ((1 - p) * values[:-1] + p * values[1:])
        values = np.maximum(hold, sign * (prices - strike))
    return float(values[0]), float(delta), float(gamma)


def _price(c, spot, days, rate, dividend, vol):
    if days <= 0:
        return intrinsic(c, spot), None, None
    t = days / 365.0
    if c.exercise == 'american' and (c.right == 'put' or dividend or rate < 0):
        # Average adjacent tree depths to reduce odd/even strike oscillation.
        a = _tree(c, spot, t, rate, dividend, vol, 160)
        b = _tree(c, spot, t, rate, dividend, vol, 161)
        return tuple((x + y) / 2 for x, y in zip(a, b))
    k = float(c.strike)
    v = vol * math.sqrt(t)
    d1 = (math.log(spot / k) + (rate - dividend) * t + 0.5 * v * v) / v
    d2 = d1 - v
    sign = 1 if c.right == 'call' else -1
    delta = sign * math.exp(-dividend * t) * ndtr(sign * d1)
    value = spot * delta - sign * k * math.exp(-rate * t) * ndtr(sign * d2)
    gamma = math.exp(-dividend * t - d1 * d1 / 2) / (math.sqrt(2 * math.pi) * spot * v)
    return float(value), float(delta), gamma


@lru_cache(maxsize=512)
def sensitivities(c, stamp, spot, rate, dividend, volatility=None, premium=None):
    """Use a supplied IV or infer it from a supported mark. Never infer a missing yield."""
    days = (date.fromisoformat(c.expiry) - date.fromisoformat(stamp)).days
    if days <= 0 or None in (spot, rate, dividend):
        raise DataError('Greeks need time to expiry, spot, a rate and a dividend assumption.')
    spot, r, q = map(float, (spot, rate, dividend))
    if not (math.isfinite(spot) and spot > 0 and -1 < r < 1 and 0 <= q < 1):
        raise DataError('Check spot, annual rates and yields.')
    if premium is not None:
        t = days / 365
        k = float(c.strike)
        a, b = spot * math.exp(-q * t), k * math.exp(-r * t)
        floor = max(0.0, a - b if c.right == 'call' else b - a)
        if c.exercise == 'american':
            floor = max(floor, intrinsic(c, spot))
        cap = (
            (spot if c.exercise == 'american' else a)
            if c.right == 'call'
            else (max(k, b) if c.exercise == 'american' else b)
        )
        if not floor - 1e-8 <= float(premium) <= cap + 1e-8:
            raise DataError('Premium outside model bounds.')
    if volatility is None:
        if premium is None:
            raise DataError('Provide an implied volatility or a premium.')

        def residual(v):
            return _price(c, spot, days, r, q, v)[0] - float(premium)

        low = max(0.0001, abs(r - q) * math.sqrt(days / 365 / 160) + 0.00001)
        if residual(low) >= -1e-8 or residual(5.0) <= 0:
            raise DataError('No reliable implied volatility at this price.')
        volatility = brentq(residual, low, 5.0, xtol=1e-7)
    v = float(volatility)
    if not 0 < v <= 5:
        raise DataError('Invalid implied volatility.')
    value, delta, gamma = _price(c, spot, days, r, q, v)
    theta = _price(c, spot, days - 1, r, q, v)[0] - value
    dv = min(0.001, v / 2)
    vega = (_price(c, spot, days, r, q, v + dv)[0] - _price(c, spot, days, r, q, v - dv)[0]) * 0.005 / dv
    # Avoid crossing the analytic/tree switch in the rate bump.
    if c.exercise == 'american' and c.right == 'call' and not q and abs(r) <= 0.0001:
        bump = 0.0001 if r >= 0 else -0.0001
        rho = (_price(c, spot, days, r + bump, q, v)[0] - value) * 0.01 / bump
    else:
        rho = (_price(c, spot, days, r + 0.0001, q, v)[0] - _price(c, spot, days, r - 0.0001, q, v)[0]) * 50
    if not all(map(math.isfinite, (value, delta, gamma, theta, vega, rho))):
        raise DataError('Unstable model inputs.')
    return Greeks(value, max(-1.0, min(1.0, delta)), gamma, theta, vega, rho, v)


def position_greeks(legs, quotes):
    """Signed sensitivities per open leg and, for one underlying, complete net values."""
    rows = []
    for leg in legs:
        balance = leg.balance
        c = balance.contract
        scale = c.multiplier * balance.quantity
        q = quotes.get(c.id) if leg.mark else None
        row = {'Delta': float(leg.effective_shares) if leg.effective_shares is not None else None}
        if q:
            fields = ('gamma', 'theta', 'vega', 'rho')
            model = None
            if any(getattr(q, field) is None for field in fields):
                try:
                    model = sensitivities(c, q.date, q.spot, q.rate, q.dividend, q.iv, q.premium)
                except DataError:
                    pass
            for field in fields:
                value = getattr(q, field)
                if value is None and model:
                    value = getattr(model, field)
                if value is not None:
                    row[field.title()] = float(value) * scale
        rows.append(row)
    totals = {}
    if len({leg.balance.contract.underlying_id for leg in legs}) == 1:
        for name in ('Delta', 'Gamma', 'Theta', 'Vega', 'Rho'):
            if all(row.get(name) is not None for row in rows):
                totals[name] = math.fsum(row[name] for row in rows)
    return rows, totals


def with_greeks(c, quote):
    result = sensitivities(c, quote.date, quote.spot, quote.rate, quote.dividend, quote.iv, quote.premium)
    return replace(quote, delta=result.delta, iv=result.volatility)


@dataclass(frozen=True)
class Payoff:
    points: tuple[tuple[float, float], ...]
    breakevens: tuple[float, ...]
    max_profit: float
    max_loss: float


def payoff(legs, net_cash):
    """Exact piecewise-linear expiry result including recorded net premium and fees."""
    if not legs or len({(c.underlying_id, c.currency, c.expiry) for c, qty in legs}) != 1:
        raise DataError('A terminal payoff requires one underlying, currency and expiry.')
    strikes = sorted({0.0, *(float(c.strike) for c, qty in legs)})

    def gain(x):
        return float(net_cash) + sum(qty * c.multiplier * intrinsic(c, x) for c, qty in legs)

    slope = sum(qty * c.multiplier for c, qty in legs if c.right == 'call')
    knots = [(s, gain(s)) for s in strikes]
    roots = {x for x, y in knots if y == 0}
    for (a, x), (b, y) in zip(knots, knots[1:]):
        if x * y < 0:
            roots.add(a - x * (b - a) / (y - x))
    last, final = knots[-1]
    if slope and final * slope < 0:
        roots.add(last - final / slope)
    upper = max(last * 1.3, max(roots, default=last) * 1.1)
    knots.append((upper, gain(upper)))
    return Payoff(
        tuple(knots),
        tuple(sorted(roots)),
        math.inf if slope > 0 else max(0.0, max(y for _, y in knots)),
        math.inf if slope < 0 else max(0.0, -min(y for _, y in knots)),
    )
