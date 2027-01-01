"""Normalize and commit reviewed current-position snapshots, independent of UI."""
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from io import StringIO
from numbers import Real
from pathlib import Path
from uuid import uuid4

import pandas as pd

from portfolio_app.portfolio.holdings import DataError, parse_holdings
from portfolio_app.market.instruments import Instrument, valid_isin
from portfolio_app.market.listing_quality import quote_issue
from portfolio_app.portfolio.listing_identity import compatible_type
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.workspace.storage import save_document


@dataclass(frozen=True)
class ImportOptions:
    mapping: dict[str, str]
    decimal: str = ','
    defaults: dict[str, str] = field(default_factory=dict)
    use_prices: bool = False
    quantity_unit: str = ''


@dataclass
class ImportDraft:
    positions: pd.DataFrame
    issues: list[str]
    warnings: list[str]
    included: int
    excluded: int


def parse_number(value, decimal: str = ',', *, exact=False):
    if isinstance(value, Real):
        number = float(value)
    else:
        value = str(value).strip().replace('\u00a0', '').replace('\u202f', '').replace(' ', '')
        thousands = '.' if decimal == ',' else ','
        pattern = rf'[+]?((\d{{1,3}}({re.escape(thousands)}\d{{3}})+)|\d+)({re.escape(decimal)}\d+)?'
        if not re.fullmatch(pattern, value):
            raise DataError('Use a nonnegative number in the selected number format (without currency symbols).')
        number = Decimal(value.replace(thousands, '').replace(decimal, '.'))
    if not math.isfinite(number) or number < 0:
        raise DataError('Quantity and amounts must be finite and nonnegative.')
    return Decimal(str(number)) if exact else float(number)


def parse_date(value: str) -> str:
    try:
        if re.fullmatch(r'\d{2}\.\d{2}\.\d{4}', value):
            day, month, year = value.split('.')
            value = f'{year}-{month}-{day}'
        parsed = date.fromisoformat(value)
        if value != parsed.isoformat() or parsed > datetime.now().astimezone().date():
            raise ValueError
        return value
    except ValueError:
        raise DataError('Use a price date in YYYY-MM-DD or DD.MM.YYYY format, no later than today.') from None


def currency(value: str) -> str:
    value = value.strip().upper()
    if not re.fullmatch('[A-Z]{3}', value):
        raise DataError('Supply a three-letter currency, such as EUR.')
    return value


def normalize_table(table: pd.DataFrame, options: ImportOptions, *, source: str = 'Table',
                    first_row: int = 2, included: list[bool] | None = None) -> ImportDraft:
    issues, warnings, positions = [], [], []
    included = [True] * len(table) if included is None else included
    if len(included) != len(table):
        raise DataError('The row selection no longer matches the table.')
    if any(not options.mapping.get(key) for key in ('name', 'shares')):
        return ImportDraft(pd.DataFrame(), ['Map instrument name and quantity before importing.'], [], sum(included), len(table) - sum(included))
    if options.mapping.get('acquisition_price') and options.mapping.get('total_cost'):
        return ImportDraft(pd.DataFrame(), ['Map either average buy-in or total buy-in, not both.'], [], sum(included), len(table) - sum(included))
    for offset, (_, row) in enumerate(table.iterrows()):
        if not included[offset]:
            continue
        location = f'{source}, row {first_row + offset}'
        def get(key, row=row):
            column = options.mapping.get(key)
            raw = row[column] if column else ''
            value = '' if raw is None or pd.isna(raw) else str(raw).strip()
            return value or options.defaults.get(key, '').strip()
        try:
            name = get('name')
            if not name:
                raise DataError('Instrument name is missing. Exclude blank or non-position rows.')
            if re.match(r'^(gesamt|summe|subtotal|total)(\b|:)', name, re.IGNORECASE):
                raise DataError('Possible subtotal: explicitly exclude it or correct the instrument name.')
            quantity = parse_number(get('shares'), options.decimal, exact=True)
            stamp = get('holdings_confirmed_on')
            isin, wkn, ticker = get('isin').upper(), get('wkn').upper(), get('ticker').upper()
            if isin and not valid_isin(isin):
                raise DataError('ISIN has an invalid format or check digit. Correct it or leave it blank.')
            if wkn and not re.fullmatch('[A-Z0-9]{6}', wkn):
                raise DataError('WKN must contain six letters/digits. Preserve leading zeroes.')
            values = {'name': name, 'shares': quantity, 'isin': isin, 'wkn': wkn, 'ticker': ticker,
                      'account': get('account'), 'portfolio': '', 'bucket_id': '', 'within_bucket_target': '',
                      'acquisition_price': '', 'acquisition_currency': '', 'quantity_unit': options.quantity_unit,
                      'manual_price': '', 'manual_price_currency': '', 'manual_price_date': '',
                      'import_source': 'snapshot', 'import_row': location,
                      'holdings_confirmed_on': parse_date(stamp) if stamp else '', 'cost_basis_details': ''}
            cost, total = get('acquisition_price'), get('total_cost')
            if cost or total:
                amount = parse_number(cost or total, options.decimal, exact=True)
                if total and quantity == 0:
                    raise DataError('Total buy-in cannot be converted for zero quantity.')
                values.update(acquisition_price=amount if cost else amount / quantity,
                              acquisition_currency=currency(get('acquisition_currency')))
                if total:
                    from portfolio_app.performance.cost_basis import component, encode_components
                    parts = [component(quantity, amount, values['acquisition_currency'])]
                    values['cost_basis_details'] = encode_components(parts, values, csv_values=True)
            price = get('price')
            if options.use_prices and price:
                if options.quantity_unit not in {'shares', 'units'}:
                    raise DataError('Confirm a per-unit quantity convention before using exported prices; nominal/percent quotes need conversion.')
                unit_price = parse_number(price, options.decimal)
                if unit_price <= 0:
                    raise DataError('Snapshot unit price must be positive; clear it to import without valuation.')
                values.update(manual_price=unit_price, manual_price_currency=currency(get('price_currency')),
                              manual_price_date=parse_date(get('price_date')))
            if not isin and not wkn and not ticker:
                warnings.append(f'{location}: no instrument identifier; link a listing later.')
            if not values['manual_price'] and not ticker:
                warnings.append(f'{location}: no valuation yet; the position will remain visible.')
            positions.append(values)
        except DataError as exc:
            issues.append(f'{location}: {exc}')
    return ImportDraft(pd.DataFrame(positions), issues, warnings, sum(included), len(table) - sum(included))


def combine_drafts(drafts: list[ImportDraft]) -> ImportDraft:
    frames = [draft.positions for draft in drafts if not draft.positions.empty]
    frame = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    issues = [issue for draft in drafts for issue in draft.issues]
    warnings = [warning for draft in drafts for warning in draft.warnings]
    if not frame.empty:
        frame['id'] = frame['position_key'] = ''
    identities, seen, names, tickers = {}, {}, {}, {}
    for index, row in frame.iterrows():
        # A listing distinguishes exchange/currency variants of the same ISIN.
        identity = (row['isin'] or row.wkn or row.ticker, row.ticker)
        if not identity[0]:
            identity = ('unidentified', str(index))
        if row.ticker:
            previous = tickers.setdefault(row.ticker, identity)
            if previous != identity:
                issues.append(f'{row.import_row}: the same ticker has conflicting identifiers. Correct the mapping before importing.')
        signature = (row['isin'] or row.wkn or row.ticker or row['name'].casefold(), row.ticker, row.account)
        if signature in seen:
            issues.append(f'{row.import_row}: duplicate position; also present at {seen[signature]}. Exclude or correct one row.')
        seen[signature] = row.import_row
        asset_id = identities.setdefault(identity, uuid4().hex)
        name = names.setdefault(asset_id, row['name'])
        if name != row['name']:
            warnings.append(f'{row.import_row}: shared instrument name standardized to the first matching identifier.')
        frame.at[index, 'id'] = asset_id
        frame.at[index, 'name'] = name
        frame.at[index, 'position_key'] = uuid4().hex
    return ImportDraft(frame, issues, warnings, sum(d.included for d in drafts), sum(d.excluded for d in drafts))


def save_import(path: Path, draft: ImportDraft, *, expected_revision: str | None, validate=None, expected_journal_revision=...) -> None:
    if draft.issues or draft.positions.empty:
        raise DataError('Resolve all included-row errors before importing at least one position.')
    snapshot = read_snapshot(path)
    if snapshot.revision != expected_revision:
        raise DataError('Holdings changed. Review the import again.')
    if not snapshot.holdings.empty:
        raise DataError('Holdings snapshot import requires an empty portfolio. Existing positions were not changed.')
    frame = draft.positions.drop(columns=['import_row'], errors='ignore')
    content = frame.to_csv(index=False)
    candidate = parse_holdings(content)
    if validate:
        validate(candidate)
    if 'holdings_confirmed_on' in candidate and candidate.holdings_confirmed_on.ne('').any():
        from portfolio_app.ledger.holding_commands import publish_confirmations
        selected = candidate.loc[candidate.holdings_confirmed_on.ne(''), 'position_id']
        publish_confirmations(path, content, selected, source='holdings_import', expected_revision=expected_revision,
                              expected_journal_revision=expected_journal_revision)
    else:
        save_document(path, content, expected_revision)


def link_listing(path: Path, asset_id: str, listing: Instrument, *, expected_revision: str | None,
                 use_live_prices: bool = False, validate=None) -> None:
    snapshot = read_snapshot(path)
    if snapshot.revision != expected_revision:
        raise DataError('Holdings changed. Reload before linking a listing.')
    content = listing_content(path.read_text(encoding='utf-8-sig'), asset_id, listing, use_live_prices=use_live_prices)
    candidate = parse_holdings(content)
    if validate:
        validate(candidate)
    save_document(path, content, expected_revision)


def listing_content(content: str, asset_id: str, listing: Instrument, *, use_live_prices=False) -> str:
    """Validate and stage a listing without writing portfolio documents."""
    current = parse_holdings(content)
    # Use the same normalized user ID for validation and update. The raw
    # table preserves whitespace and custom columns in the saved document.
    mask = current.id.eq(asset_id)
    selected = current.loc[mask]
    ticker = listing.ticker.strip().upper()
    if selected.empty or not ticker:
        raise DataError('Select an existing instrument and a price listing.')
    if issue := quote_issue(ticker):
        raise DataError(issue)
    known_isin = selected.iloc[0]['isin']
    isin = valid_isin(listing.isin)
    if known_isin and isin != known_isin:
        raise DataError('The listing must have the same verified ISIN as the imported instrument.')
    if listing.isin and not isin:
        raise DataError('The listing ISIN is invalid.')
    if not compatible_type(selected, listing):
        raise DataError('The listing conflicts with the saved instrument type. Check the type in Edit position.')
    if current.loc[~mask, 'ticker'].eq(ticker).any():
        raise DataError('This listing belongs to another instrument already. Resolve the duplicate before linking.')
    raw = pd.read_csv(StringIO(content), dtype=str, keep_default_na=False)
    for column, value in {'ticker': ticker, 'isin': isin, 'instrument_type': listing.instrument_type}.items():
        if column not in raw:
            raw[column] = ''
        raw.loc[mask, column] = value
    if use_live_prices:
        for column in ('manual_price', 'manual_price_currency', 'manual_price_date'):
            if column in raw:
                raw.loc[mask, column] = ''
    result = raw.to_csv(index=False)
    parse_holdings(result)
    return result
