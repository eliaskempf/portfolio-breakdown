"""Trade evidence for missing option values at daily TWR flow boundaries only."""
from dataclasses import dataclass
from decimal import Decimal

from portfolio_app.ledger.options import OptionBalance
from portfolio_app.performance.history_observations import rate

LegKey = tuple[str, str]


@dataclass(frozen=True, slots=True)
class OptionGap:
    """A close supported everywhere except for the listed option marks."""

    subtotal: Decimal
    missing: dict[LegKey, OptionBalance]
    priced: dict[LegKey, tuple[int, Decimal]]

    def at_execution(self, calculation, target: str, entries, *, before: bool) -> Decimal | None:
        """Use the gross premium for matching contracts, with charges in the flow.

        A sale removes proceeds at day end. A buyback brings in money at day
        start, so its fill approximates the liability immediately before payment.
        This estimate never becomes a dated valuation.
        """
        direction = -1 if before else 1
        effect = 'close' if before else 'open'
        remaining = set(self.missing)
        total = self.subtotal
        replaced = set()
        for flow in entries:
            event = calculation.option_trades.get(flow.id)
            if not event or event.date != flow.date or direction * flow.amount >= 0:
                continue
            fills = {(event.strategy_id, f.contract_id): f for f in event.fills}
            matched = remaining.intersection(fills)
            if not matched or any(
                fills[key].effect != effect or self.missing[key].quantity != direction * fills[key].quantity
                for key in matched
            ):
                continue
            fx = rate(calculation.observations, event.currency, target, event.date)
            if fx is None:
                return None
            if event.net_premium is None:
                gross = sum(self.missing[key].market_value(fills[key].price) for key in sorted(matched))
            else:
                # A net fill prices one whole basket. Replace any priced legs
                # only if the other quantities also match the same execution.
                others = fills.keys() - matched
                if others & replaced or any(
                    key not in self.priced or fills[key].effect != effect
                    or self.priced[key][0] != direction * fills[key].quantity for key in others
                ):
                    continue
                total -= sum(self.priced[key][1] for key in sorted(others))
                replaced.update(others)
                gross = -direction * event.net_premium
            total += gross * fx
            remaining.difference_update(matched)
        return None if remaining else total
