"""Indicative premiums of today's open option legs, independent of the trade ledger."""

from dataclasses import dataclass
from math import fsum, gcd

from portfolio_app.ledger.options import OptionSeries
from portfolio_app.market.history import HistoryResult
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
    currency = legs[0][0].currency
    units = gcd(*(quantity for _, quantity in legs))
    series = []
    for (contract, quantity), history in zip(legs, histories):
        if not history.prices or history.currency != currency:
            return HistoryResult(note="Contract price history is unavailable in the required currency.")
        # Provider timestamps are exchange-local. A UTC conversion can change the trading day.
        series.append(
            {
                stamp[:10]: price * (quantity // units)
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
