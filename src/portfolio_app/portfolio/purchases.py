"""Read earlier purchase batches and verify their saved cost basis."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, localcontext
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re

import pandas as pd

from portfolio_app.portfolio.holdings import DataError, parse_holdings
from portfolio_app.portfolio.positions import EMPTY_CSV

COLUMNS = ("date", "shares", "price", "fees", "fx_rate")
LEGACY_COLUMNS = COLUMNS[:4]
HISTORY_COLUMN = "purchase_history"


@dataclass(frozen=True)
class Purchase:
    date: str
    shares: Decimal
    price: Decimal | None
    fees: Decimal


def read_opening(path: Path, revision: str | None, position_id: str | None) -> dict[str, str]:
    """Read exact CSV decimals against the same revision used by the save guard."""
    content = path.read_bytes() if path.exists() else None
    if (sha256(content).hexdigest() if content is not None else None) != revision:
        raise DataError("Holdings changed while this position was open. Reload the position form.")
    text = content.decode("utf-8-sig") if content is not None else EMPTY_CSV
    frame = parse_holdings(text)
    if position_id is None:
        return {}
    matches = frame.index[frame["position_id"] == position_id]
    if len(matches) != 1:
        raise DataError("The selected position no longer exists. Reload the position form.")
    raw = pd.read_csv(StringIO(text), dtype=str, keep_default_na=False)
    from portfolio_app.portfolio.csv_summary import CostRow, source_for
    row = {key: value.strip() for key, value in raw.iloc[int(matches[0])].items()}
    if "acquisition_currency" in row:
        row["acquisition_currency"] = row["acquisition_currency"].upper()
    from portfolio_app.performance.cost_basis import opening_cost_row
    return opening_cost_row(CostRow(row, source_for(frame.loc[matches[0]])))


def read_purchase_history(value: str) -> list[dict]:
    if not value:
        return []
    try:
        batches = json.loads(value)
        if not isinstance(batches, list) or any(
            not isinstance(batch, dict) or batch.get("version") not in (1, 2)
            or batch.get("mode") not in {"add", "reconcile"}
            or not isinstance(batch.get("purchases"), list)
            or not isinstance(batch.get("currency"), str)
            or not isinstance(batch.get("saved_at"), str)
            or any(not isinstance(row, dict) or not set(LEGACY_COLUMNS) <= set(row) or set(row) - set(COLUMNS)
                   or any(not isinstance(cell, str) for cell in row.values()) for row in batch["purchases"])
            for batch in batches
        ):
            raise ValueError
        return batches
    except (ValueError, TypeError):
        raise DataError("Stored purchase history is invalid. Restore it from a backup.") from None


@dataclass(frozen=True)
class PurchaseSummary:
    previous_shares: Decimal
    batch_shares: Decimal
    total_shares: Decimal
    batch_cost: Decimal | None
    fees: Decimal
    average: Decimal | None
    currency: str


def summarize_purchases(purchases: Sequence[Purchase], currency: str, opening: Mapping[str, str], *, mode: str = "add") -> PurchaseSummary:
    if mode not in {"add", "reconcile"}:
        raise DataError("Unknown purchase operation.")
    currency = currency.strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise DataError("Enter a three-letter purchase currency, such as EUR.")
    if not purchases:
        raise DataError("Enter at least one purchase.")
    with localcontext() as context:
        context.prec = 50
        previous = Decimal(opening.get("shares") or "0")
        batch_shares = sum((purchase.shares for purchase in purchases), Decimal(0))
        fees = sum((purchase.fees for purchase in purchases), Decimal(0))
        cost = None if any(p.price is None for p in purchases) else sum((p.shares * p.price + p.fees for p in purchases), Decimal(0))
        if mode == "reconcile":
            tolerance = min(Decimal("0.000000001"), abs(previous) * Decimal("0.000000001"))
            if not opening or previous <= 0 or abs(batch_shares - previous) > tolerance:
                raise DataError("Historical purchases must total the shares already held. Include only shares still held, with no intervening sales or splits.")
            total = previous
            average = cost / total if cost is not None else None
        else:
            total = previous + batch_shares
            old_price = opening.get("acquisition_price", "")
            old_currency = opening.get("acquisition_currency", "").upper()
            if previous and old_price and not old_currency:
                raise DataError("The existing buy-in has no currency. Set its currency in Edit position before combining purchases.")
            known = cost is not None and (not previous or (bool(old_price) and old_currency == currency))
            average = (cost + previous * Decimal(old_price or "0")) / total if known else None
        return PurchaseSummary(previous, batch_shares, total, cost, fees, average, currency)
