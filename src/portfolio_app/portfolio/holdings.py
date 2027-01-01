"""Load editable position data without depending on market data or the UI."""

from pathlib import Path
import math
import re
from datetime import date
from io import StringIO

import pandas as pd


# Names introduced by calculation stages cannot also be custom CSV metadata.
DERIVED_COLUMNS = frozenset({
    'point_multiplier', 'return_convention', 'product', 'current_fx_rate', 'contract_currency',
    'journal_managed', 'signed_notional_reporting', 'current_value_native', 'contracts', 'contract_id',
    'exposure_reporting', 'market_exposure_reporting', 'unit_exposure_reporting',
    'position_id', 'asset_id', 'asset_name', 'value', 'source_position_id',
    'source_type', 'source_instrument', 'direct_or_indirect', 'portfolio_weight',
    'current_price', 'quote_currency', 'fx_to_reporting', 'current_value_reporting',
    'price_age_hours', 'fx_age_hours', 'price_status', 'fx_status',
    'valuation_status', 'valuation_label', 'valuation_detail', 'valuation_qualified', 'quote_at', 'quote_date',
    'price_observed_at', 'fx_observed_at', 'valuation_note', 'reporting_currency',
    'cost_basis', 'cost_basis_reporting', 'unrealized_gain', 'unrealized_gain_reporting',
    'return_pct', 'native_return_pct', 'cost_estimated', 'performance_note', 'analysis_asset_id', 'analysis_asset_name',
})


class DataError(ValueError):
    """An editable input file is invalid."""


def fixed_cash(positions):
    """Named account balances stay fixed in capital plans, including cash in transit."""
    if 'fixed_cash' in positions:
        return positions.fixed_cash.eq(True)
    return pd.Series(False, index=positions.index)


def empty_investments(positions):
    """Zero-unit investments with no capital, excluding named cash balances."""
    empty = positions.shares.eq(0) & ~fixed_cash(positions)
    if 'current_value_reporting' in positions:
        empty &= positions.current_value_reporting.eq(0)
    return empty.fillna(False)


def load_holdings(path: Path) -> pd.DataFrame:
    """Load current security balances. Document writers use read_snapshot for source cells."""
    if path.name == 'holdings.csv' and ((path.parent/'account-journal.json').exists()
                                       or (path.parent/'.history-publication.json').exists()):
        from portfolio_app.ledger.account_journal import load_journal
        from portfolio_app.ledger.security_history import effective_holdings
        from portfolio_app.portfolio.positions import read_snapshot
        snapshot = read_snapshot(path)
        journal, _ = load_journal(path.parent)
        return effective_holdings(snapshot.holdings, journal.securities) if journal.securities else snapshot.holdings
    try:
        return parse_holdings(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError) as exc:
        raise DataError(f"Cannot read holdings CSV {path}: {exc}") from exc


def _csv_numbers(tokens):
    values = pd.to_numeric(tokens, errors='coerce')
    if values.hasnans:
        failed = tokens[values.isna() & tokens.ne('')]
        if not failed.empty:
            from portfolio_app.portfolio.legacy_numeric import spaced_exponent
            for index, token in failed.items():
                recovered = spaced_exponent(token)
                if recovered is not None:
                    values.at[index] = recovered[1]
    return values


def parse_holdings(content: str) -> pd.DataFrame:
    """Validate CSV content for both file loading and writes before persistence."""
    try:
        frame = pd.read_csv(StringIO(content), dtype=str, keep_default_na=False)
    except (pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
        raise DataError(f"Cannot read holdings CSV: {exc}") from exc
    required = {"id", "name", "shares"}
    if missing := required - set(frame.columns):
        raise DataError(f"Holdings CSV is missing columns: {', '.join(sorted(missing))}")
    if reserved := DERIVED_COLUMNS.intersection(frame.columns):
        raise DataError(f"Columns reserved for calculations: {', '.join(sorted(reserved))}. "
                        "Rename these custom metadata columns before loading; the file has not been changed.")
    for column in frame.columns:
        frame[column] = frame[column].str.strip()
    for column in ("ticker", "isin", "portfolio", "account", "acquisition_price", "short_name"):
        if column not in frame:
            frame[column] = ""
    frame["ticker"] = frame["ticker"].str.upper()
    frame["isin"] = frame["isin"].str.upper()
    if "acquisition_currency" in frame:
        frame["acquisition_currency"] = frame["acquisition_currency"].str.upper()
        invalid_currency = frame["acquisition_currency"].ne("") & ~frame["acquisition_currency"].str.fullmatch(r"[A-Z]{3}")
        if invalid_currency.any():
            raise DataError("acquisition_currency must be blank or a three-letter currency such as EUR.")
    for target_column in ("target_allocation", "within_bucket_target"):
        if target_column not in frame:
            continue
        raw_targets = frame[target_column]
        targets = _csv_numbers(raw_targets.str.removesuffix("%"))
        targets = targets.where(~raw_targets.str.endswith("%"), targets / 100)
        invalid = raw_targets.ne("") & (~targets.map(math.isfinite) | (targets < 0) | (targets > 1))
        if invalid.any():
            raise DataError(f"{target_column} must be blank, a fraction from 0 to 1, or a percentage such as 15%.")
        frame[target_column] = targets.astype(float)
    for column in ("holdings_confirmed_on", "manual_price_date"):
        if column in frame:
            for value in frame[column]:
                if value:
                    try:
                        day = date.fromisoformat(value)
                        if day.isoformat() != value or day > date.today():
                            raise ValueError
                    except ValueError:
                        raise DataError(f"{column} must be YYYY-MM-DD, no later than today.") from None
    if "manual_price" in frame:
        raw = frame.manual_price
        number = _csv_numbers(raw)
        if (raw.ne("") & (~number.map(math.isfinite) | (number <= 0))).any():
            raise DataError("Manual unit prices must be finite and positive.")
        frame["manual_price"] = number
        for _, row in frame.loc[number.notna()].iterrows():
            if not row.get("quantity_unit") or not row.get("manual_price_date") or not re.fullmatch(r"[A-Z]{3}", row.get("manual_price_currency", "")):
                raise DataError("Manual prices require a quantity unit, date, and three-letter currency.")
    if 'price_source' in frame:
        from portfolio_app.portfolio.physical_assets import METALS, WEIGHT_UNITS
        if not frame.price_source.isin(['', *METALS]).all():
            raise DataError(f'price_source must be blank or one of {", ".join(METALS)}.')
        for _, row in frame.loc[frame.price_source.isin(METALS)].iterrows():
            if (row.get('instrument_type') != 'physical' or row.get('quantity_unit') not in WEIGHT_UNITS
                    or row.ticker or row['isin']):
                raise DataError('Metal spot pricing requires physical fine-metal weight in troy oz, grams or kg, with no ticker or ISIN.')
            if pd.notna(row.get('manual_price', float('nan'))):
                raise DataError('Choose one valuation method for this holding.')
    for column in ("id", "name"):
        if frame[column].eq("").any():
            raise DataError(f"Every holding needs a nonempty {column}.")
    from portfolio_app.portfolio.csv_summary import ATTRIBUTE, CsvSummaries, CsvSummary
    tokens, integers = {}, {}
    for column in ("shares", "acquisition_price"):
        original = frame[column]
        numeric = _csv_numbers(original)
        invalid = (~numeric.map(math.isfinite) | (numeric < 0)) & original.ne("")
        if column == "shares":
            invalid |= original.eq("")
        if invalid.any():
            rows = ", ".join(str(i + 2) for i in frame.index[invalid])
            raise DataError(f"{column} must be a finite nonnegative number (CSV rows {rows}).")
        tokens[column] = original.tolist()
        integers[column] = pd.api.types.is_integer_dtype(numeric.dtype)
        frame[column] = numeric.astype(float)
    if 'cost_basis_details' in frame:
        from portfolio_app.performance.cost_basis import read_details
        for value in frame.cost_basis_details:
            if value:
                read_details(value)
    for _, positions in frame.groupby("id", sort=False):
        for column in ("name", "ticker", "isin", "short_name"):
            if positions[column].nunique() > 1:
                raise DataError(f"Holdings for {positions.iloc[0]['name']!r} have inconsistent {column}; use separate instruments for different investments.")
    if "position_key" in frame:
        if frame.position_key.eq("").any() or frame.position_key.duplicated().any():
            raise DataError("Persistent position keys must be nonempty and unique.")
        keys = frame.position_key.tolist()
    else:
        keys = [f"position-{i}" for i in range(len(frame))]
    frame.insert(0, "position_id", keys)
    currencies = frame['acquisition_currency'] if 'acquisition_currency' in frame else [''] * len(frame)
    frame.attrs[ATTRIBUTE] = CsvSummaries(
        (key, CsvSummary(instrument, (shares, price, currency), (quantity, average if price else None, currency),
                         integers['shares'], integers['acquisition_price']))
        for key, instrument, shares, price, currency, quantity, average in zip(
            keys, frame.id, tokens['shares'], tokens['acquisition_price'], currencies, frame.shares, frame.acquisition_price)
    )
    return frame


def metadata_dimensions(holdings: pd.DataFrame) -> list[str]:
    excluded = {"position_id", "position_key", "id", "name", "short_name", "ticker", "isin", "shares", "acquisition_price", "acquisition_currency", "target_allocation", "within_bucket_target", "purchase_history", "cost_basis_details", "holdings_confirmed_on", "balance_replaced_at", "manual_price", "manual_price_currency", "manual_price_date", "quantity_unit", "wkn", "import_source", "price_source"}
    return [column for column in holdings.columns if column not in excluded | DERIVED_COLUMNS]
