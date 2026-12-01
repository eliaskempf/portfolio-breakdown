"""Company exposure with source-based exclusions and explicit coverage."""
from dataclasses import dataclass, replace
from pathlib import Path

import pandas as pd
import yaml

from portfolio_app.funds.etf import constituent_records, fund_breakdown, matching_fund
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.funds.constituents import NON_EQUITY_KINDS, fund_kind, interpret_constituent, text


@dataclass
class StockExposure:
    companies: pd.DataFrame
    sources: pd.DataFrame
    unresolved: pd.DataFrame
    stock_value: float | None
    whole_value: float | None


def load_company_identities(path: Path) -> dict[str, str]:
    """Optional explicit security:<ISIN>/instrument:<ID> to company mapping."""
    if not path.exists():
        return {}
    try:
        raw = yaml.safe_load(path.read_text())
        if not isinstance(raw, dict) or any(not isinstance(k, str) or not k.startswith(('security:', 'instrument:'))
                                           or not isinstance(v, str) or not v.strip() for k, v in raw.items()):
            raise ValueError('Expected security:<ISIN> or instrument:<ID> keys and nonempty company IDs.')
        return raw
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise DataError(f'Invalid company identity mappings: {exc}') from exc


def link_fund_companies(funds, holdings: pd.DataFrame, identities: dict[str, str]):
    """Apply reviewed company equivalences without changing security identities.

    The analytical asset ID may refer to a directly held depositary receipt;
    the constituent's original ID, ISIN and ticker remain its own. Keeping the
    mapping outside snapshots makes it survive provider refreshes.
    """
    held = {}
    for row in holdings.to_dict('records'):
        if row.get('instrument_type') != 'equity':
            continue
        key = f"security:{row['isin']}" if row.get('isin') else f"instrument:{row['id']}"
        company = identities.get(key)
        if company:
            held.setdefault(company, []).append(row['id'])
    result = []
    for fund in funds:
        frame = fund.constituents.copy()
        links = []
        for row in frame.to_dict('records'):
            key = f"security:{row['isin']}" if row.get('isin') else f"instrument:{row['constituent_id']}"
            candidates = held.get(identities.get(key), [])
            kind = row.get('instrument_type')
            if not isinstance(kind, str) or not kind:
                kind = 'equity' if fund.equity_fund else 'unknown'
            links.append(sorted(candidates)[0] if candidates and kind == 'equity' else '')
        frame['company_asset_id'] = links
        result.append(replace(fund, constituents=frame))
    return result


def _company_constituents(fund, equity_universe, identity):
    """Interpret one snapshot for positions with the same equity-coverage evidence."""
    rows = []
    for constituent in constituent_records(fund_breakdown(fund)):
        weight = constituent['weight']
        if weight == 0:
            continue
        linked = bool(text(constituent.get('analysis_asset_id')))
        residual = constituent['constituent_id'].startswith('etf-other:')
        # A reviewed link can establish equity membership for a named row.
        # Only source evidence can establish equity coverage for the residual.
        interpreted = interpret_constituent(constituent,
            fallback_kind=fund_kind(fund, equity_declared=equity_universe or (linked and not residual)))
        if interpreted.kind in NON_EQUITY_KINDS:
            continue
        equity = interpreted.kind == 'equity' or interpreted.nested_equity
        company = ''
        name = constituent['name']
        if interpreted.nested_equity:
            status = 'Unresolved equity fund'
        elif residual or not equity:
            status = 'Unresolved equity' if equity else 'Unknown composition'
        else:
            status = ''
            company = constituent.get('analysis_asset_id') or identity(constituent['constituent_id'], constituent['isin'])
            name = constituent.get('analysis_asset_name') or name
        rows.append((weight, equity, status, company, name, constituent.get('ticker', ''), constituent.get('isin', '')))
    return rows


def stock_exposure(valued: pd.DataFrame, funds, *, excluded_buckets=(), identities=None) -> StockExposure:
    identities = identities or {}
    whole = float(valued.current_value_reporting.sum()) if valued.current_value_reporting.notna().all() else None
    selected = valued.loc[~valued.get('bucket_id', pd.Series('', index=valued.index)).isin(excluded_buckets)]
    known, unknown = [], []
    components = {}
    stock_total = 0.
    complete = True
    def identity(asset_id, isin):
        key = f'security:{isin}' if isin else f'instrument:{asset_id}'
        return identities.get(key, key)
    for position in selected.to_dict('records'):
        value = position['current_value_reporting']
        if pd.notna(value) and value == 0:
            continue
        fund = matching_fund(position, funds)
        kind = position.get('instrument_type', 'unknown')
        declared = position.get('exposure_kind', 'unknown')
        if declared == 'non_equity' or (kind in {'crypto', 'physical', 'cash'} and fund is None):
            continue
        common = position['position_id'], position['name'], position.get('bucket_id', ''), position.get('account', '')
        if pd.isna(value):
            unknown.append((*common, position['name'], float('nan'), 'Missing valuation'))
            complete = False
            continue
        if fund is None:
            if kind == 'equity':
                stock_total += value
                company = position.get('analysis_asset_id') or identity(position['id'], position.get('isin', ''))
                known.append((*common, company, position.get('analysis_asset_name') or position['name'], value, 'Direct',
                              position.get('ticker', ''), position.get('isin', '')))
            else:
                if declared == 'equity':
                    stock_total += value
                status = 'Unresolved equity' if declared == 'equity' else 'Unknown composition / unsupported instrument'
                unknown.append((*common, position['name'], value, status))
                if declared != 'equity':
                    complete = False
            continue
        equity_universe = fund.equity_fund or declared == 'equity'
        # Provider frames can change between calls, so reuse is local to this calculation.
        key = id(fund), equity_universe
        if key not in components:
            components[key] = _company_constituents(fund, equity_universe, identity)
        for weight, equity, status, company, name, ticker, isin in components[key]:
            amount = value * weight
            if amount == 0:
                continue
            if equity:
                stock_total += amount
            else:
                complete = False
            if status:
                unknown.append((*common, name, amount, status))
            else:
                known.append((*common, company, name, amount, 'ETF-derived', ticker, isin))
    common_columns = ['Source position', 'Source instrument', 'Bucket', 'Account']
    sources = pd.DataFrame(known, columns=[*common_columns, 'Company ID', 'Company', 'Value', 'Origin', 'Ticker', 'ISIN'])
    unresolved = pd.DataFrame(unknown, columns=[*common_columns, 'Exposure', 'Value', 'Status'] if unknown else None)
    companies = _company_totals(sources, stock_total if complete else None, whole)
    return StockExposure(companies, sources, unresolved, stock_total if complete else None, whole)


def _company_totals(sources, stock_total, whole):
    columns = ['Company ID', 'Company', 'Direct', 'ETF-derived', 'Total', 'Selected stock-universe %', 'Whole-portfolio %']
    if sources.empty:
        return pd.DataFrame(columns=columns)
    value = sources['Value']
    amounts = pd.DataFrame({'Direct': value.where(sources.Origin.eq('Direct'), 0),
                            'ETF-derived': value.where(sources.Origin.eq('ETF-derived'), 0),
                            'Total': value})
    totals = amounts.groupby(sources['Company ID'], sort=False).sum()
    # The first contributing source supplies the display name, including a missing label.
    names = sources.drop_duplicates('Company ID').set_index('Company ID')['Company']
    totals.insert(0, 'Company', names)
    totals['Total'] = totals.Total.astype(float)
    totals['Selected stock-universe %'] = 100 * totals.Total / stock_total if stock_total else float('nan')
    totals['Whole-portfolio %'] = 100 * totals.Total / whole if whole else float('nan')
    return totals.reset_index().sort_values('Total', ascending=False)
