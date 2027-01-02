"""Exact-symbol market history for premiums and pre-entry comparisons."""

from dataclasses import dataclass, replace
from math import fsum, gcd

from portfolio_app.ledger.options import OptionSeries
from portfolio_app.market.contracts import FXPair
from portfolio_app.market.history import HistoryResult, convert_price_history
from portfolio_app.market.market_data import BackgroundHistory


@dataclass(frozen=True)
class OptionPriceHistory:
    """Combine the regular price-history service's exact-symbol snapshots on local dates."""

    service: BackgroundHistory
    legs: tuple[tuple[OptionSeries, int], ...]

    def pending(self, ticker, period):
        return any(self.service.pending(c.provider_symbol, period) for c, _ in self.legs)

    def get(self, ticker, period, *, refresh=False):
        result, _ = self.snapshot(ticker, period, refresh=refresh)
        return result

    def snapshot(self, ticker, period, **options):
        # Schedule every leg on the first visit, even when the first is still loading.
        readings = [self.service.snapshot(c.provider_symbol, period, **options) for c, _ in self.legs]
        pending = any(in_flight for _, in_flight in readings)
        if pending and any(not item.prices for item, _ in readings):
            return HistoryResult(note="Loading market prices…"), True
        return premium_history(self.legs, [item for item, _ in readings]), pending


def premium_history(legs, histories):
    """Price a single ratio in quote units, never substituting another day's missing close."""
    if not legs or len(legs) != len(histories) or len({(c.currency, c.multiplier) for c, _ in legs}) != 1:
        raise ValueError("A combined premium requires matching currency and multiplier.")
    units = gcd(*(quantity for _, quantity in legs))
    return _matched_closes([(c, n // units) for c, n in legs], histories)


def _matched_closes(legs, histories):
    currency = legs[0][0].currency
    series = []
    for (contract, quantity), history in zip(legs, histories):
        if not history.prices or history.currency != currency:
            return HistoryResult(note="Contract price history is unavailable in the required currency.")
        # Provider timestamps are exchange-local. A UTC conversion can change the trading day.
        series.append(
            {
                stamp[:10]: price * quantity
                for stamp, price in zip(history.dates, history.prices)
                if stamp[:10] <= contract.expiry
            }
        )
    dates = sorted(set.intersection(*(set(values) for values in series)))
    if not dates:
        return HistoryResult(note="No matching closing dates for the selected contracts.")
    stale = any(item.status == "stale" for item in histories)
    return HistoryResult(
        dates=tuple(dates),
        prices=tuple(fsum(values[day] for values in series) for day in dates),
        currency=currency,
        status="stale" if stale else "fresh",
        fetched_at=min(item.fetched_at for item in histories),
        note="Showing saved contract prices." if stale else "",
    )


def market_window(period: str) -> str:
    """Smallest available market history window covering a portfolio chart period."""
    return {"3M": "6M", "YTD": "1Y", "3Y": "5Y", "All": "Max"}.get(period, period)


def before_entry(service, legs, target, period, start, entry):
    """Value the opening quantities at same-day closes, outside the return calculation."""
    source = legs[0][0].currency
    fx = [FXPair(unit) for unit in sorted({source, target} - {"EUR"})] if source != target else []
    symbols = [c.provider_symbol for c, _ in legs] + [pair.key for pair in fx]
    window = market_window(period)
    readings = {symbol: service.snapshot(symbol, window) for symbol in dict.fromkeys(symbols)}
    pending = any(checking for _, checking in readings.values())
    native = _matched_closes(
        [(c, n * c.multiplier) for c, n in legs],
        [readings[c.provider_symbol][0] for c, _ in legs],
    )
    if not native.prices:
        return native, pending
    pairs = [(d, v) for d, v in zip(native.dates, native.prices) if start <= d < entry]
    if not pairs:
        return HistoryResult(), pending
    native = replace(native, dates=tuple(d for d, _ in pairs), prices=tuple(v for _, v in pairs))
    rates = {pair.base: readings[pair.key][0] for pair in fx}
    converted = convert_price_history(native, target, rates, signed_values=True)
    return replace(converted, dates=tuple(d[:10] for d in converted.dates)), pending
