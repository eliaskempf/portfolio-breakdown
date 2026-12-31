"""Reviewable snapshot setup, sharing validation and publication with refresh."""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import date
from io import StringIO
from pathlib import Path
import re

import pandas as pd

from portfolio_app.funds.etf import FundSnapshot, load_funds, matching_fund, validate_constituents
from portfolio_app.funds.etf_discovery import Discovery
from portfolio_app.funds.etf_sources import ECONOMIC_FUNDS, Source, download, publish_snapshot, retrieve_snapshot
from portfolio_app.funds.issuer_data import documents_for
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.market.instruments import valid_isin
from portfolio_app.workspace.locking import write_lock


@contextmanager
def snapshot_writer(directory):
    cache = Path(directory) / '.cache' / 'etf-refresh'
    cache.mkdir(parents=True, exist_ok=True)
    with ExitStack() as locks:
        try:
            locks.enter_context(write_lock(cache / 'writer.lock', blocking=False))
        except BlockingIOError:
            raise DataError('An ETF update is running. Retry after it completes.') from None
        yield


@dataclass
class SnapshotDraft:
    fund: FundSnapshot
    frame: pd.DataFrame
    stamp: date
    notes: str
    prior: bytes | None
    source: Source | None = None
    basket: pd.DataFrame | None = None
    retrieved_at: str = ''


def physical_upload_allowed(isin, existing):
    """A substitute basket cannot stand in for the economic allocation."""
    return isin not in ECONOMIC_FUNDS and (existing is None or (
        existing.breakdown_basis != 'economic' and existing.replication in ('', 'physical')))


def prepare_draft(directory, identifier, *, product_url='', content=None, manual_isin=None, as_of=None,
                  asset_class='equity', fetch=download):
    directory = Path(directory)
    source = None
    retrieved_at = ''
    if content is None:
        from portfolio_app.market.service import market_scope
        fetch = documents_for(fetch)
        with market_scope(directory):
            isin, source = Discovery(fetch).resolve(identifier, product_url=product_url)
        stamp, frame, notes, basket = retrieve_snapshot(isin, source, fetch)
        retrieved_at = fetch.retrieved_at
        name, wkn = source.name, source.wkn
    else:
        isin = valid_isin(identifier.get('isin') if manual_isin is None else manual_isin)
        if not isin:
            raise DataError('Supply the exact fund ISIN for this manual snapshot.')
        try:
            frame = validate_constituents(pd.read_csv(StringIO(content.decode('utf-8-sig')), dtype=str, keep_default_na=False))
        except (UnicodeError, ValueError) as exc:
            raise DataError(f'Invalid normalized holdings CSV: {exc}') from exc
        if asset_class not in {'equity', 'fixed_income', 'money_market'}:
            raise DataError('Choose the physical fund asset class.')
        # Non-equity constituents must be typed; never infer a company from an issuer name.
        if asset_class != 'equity' and ('instrument_type' not in frame or frame.instrument_type.eq('').any()):
            raise DataError('Bond and money-market CSVs require instrument_type for every row (bond, money_market, cash or unknown).')
        stamp, notes, basket = as_of, 'Manually supplied physical holdings; weights are fractions of the entire fund.', None
        name = identifier['name']
        wkn = str(identifier.get('wkn') or '').strip().upper()
        if not re.fullmatch('[A-Z0-9]{6}', wkn):
            wkn = ''
    funds = load_funds(directory / 'etfs')
    existing = next((f for f in funds if f.isin == isin), None)
    resolved = matching_fund(identifier, funds)
    declared = str(identifier.get('isin') or '').strip().upper()
    if (declared and declared != isin) or (resolved and resolved.isin != isin):
        raise DataError('The snapshot ISIN must match this position.')
    if wkn and any(f.wkn.strip().upper() == wkn and f.isin != isin for f in funds):
        raise DataError('The WKN belongs to another fund. Review the position identifiers.')
    if wkn and existing and existing.wkn and existing.wkn.strip().upper() != wkn:
        raise DataError('The WKN conflicts with the saved fund. Review the position identifiers.')
    if content is not None and not physical_upload_allowed(isin, existing):
        raise DataError('A physical holdings CSV cannot represent this fund. Use its official product page.')
    path = existing.manifest_path if existing else directory / 'etfs' / f'isin_{isin.lower()}.yaml'
    if not isinstance(stamp, date) or stamp > date.today() or (existing and stamp < existing.as_of):
        raise DataError('Snapshot dates must not be future-dated or older than the saved snapshot.')
    fund = existing or FundSnapshot('isin_' + isin.lower(), name, isin, source.tickers if source else (), date.min,
                                    source.product_url if source else '',
                                    pd.DataFrame(columns=['isin', 'constituent_id']), path,
                                    equity_fund=asset_class == 'equity', asset_class=asset_class,
                                    replication='physical', wkn=wkn)
    if content is not None:
        from dataclasses import replace
        fund = replace(fund, provider='manual', product_url='', source='Manual normalized CSV', asset_class=asset_class,
                       equity_fund=asset_class == 'equity', replication='physical', breakdown_basis='holdings',
                       proxy_source='', summaries={}, retrieved_at='')
    # A new target appearing during preview must never become an implicit
    # replacement. The publication lock checks identity across all manifests.
    return SnapshotDraft(fund, frame, stamp, notes, path.read_bytes() if existing else None,
                         source, basket, retrieved_at)


def save_draft(directory, draft):
    path = draft.fund.manifest_path
    if path is None or path.resolve().parent != (Path(directory) / 'etfs').resolve():
        raise DataError('ETF workspace changed. Please preview the breakdown again.')
    with snapshot_writer(directory):
        return publish_snapshot(draft.fund, draft.frame, draft.stamp, source=draft.source,
                                notes=draft.notes, basket=draft.basket, prior=draft.prior, retrieved_at=draft.retrieved_at)
