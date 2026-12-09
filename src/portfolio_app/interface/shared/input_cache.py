"""Session-local parsed files, invalidated by file identity and modification.

    Cached values are copied so downstream analysis cannot change saved inputs.
"""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import re

import streamlit as st
import yaml

from portfolio_app.application import PortfolioInputs
from portfolio_app.portfolio.allocation import load_allocation
from portfolio_app.funds.etf import FundCatalog
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.exposure.taxonomy import copy_classifications, load_classifications


def file_stamp(path):
    # stat follows symlinks and identifies their target without resolving each
    # parent directory again. Fall back to the resolved name on filesystems
    # that cannot supply a file ID.
    name = str(path.absolute())
    try:
        stat = path.stat()
    except FileNotFoundError:
        return (name, None)
    if not stat.st_ino:
        name = str(path.resolve())
    return (name, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def cached_input(key, signature, loader, *, immutable=False):
    cache = st.session_state.setdefault('parsed_inputs', {})
    previous = cache.get(key)
    if previous is None or previous[0] != signature:
        previous = (signature, loader())
        cache[key] = previous
    return previous[1] if immutable else deepcopy(previous[1])


def cached_classifications(key, signature, loader):
    return copy_classifications(cached_input(key, signature, loader, immutable=True))


def current_account_state(directory, journal, journal_revision):
    """Reuse the complete validated replay across views of one saved journal."""
    from portfolio_app.ledger.account_journal import replay
    if journal_revision is None:
        return replay(journal)
    return cached_input('account_state', (str(directory.resolve()), journal_revision), lambda: replay(journal))


def monitoring_snapshot(directory):
    """The validated document and content revision read from the same bytes."""
    from portfolio_app.monitoring.monitoring_store import FILE, load_monitoring
    return cached_input('monitoring_snapshot', file_stamp(directory / FILE),
                        lambda: load_monitoring(directory), immutable=True)


def monitoring_document(directory):
    return monitoring_snapshot(directory)[0]


def observation_snapshot(directory):
    from portfolio_app.performance.history_observations import FILE, load_observations
    return cached_input('history_observations', file_stamp(directory / FILE),
                        lambda: load_observations(directory), immutable=True)


def load_effective_snapshot(holdings_path):
    """Read current holdings with applied security history, shared across session views."""
    directory = holdings_path.parent
    if any((directory / name).exists() for name in ('.allocation-publication.json', '.history-publication.json')):
        from portfolio_app.workspace.workspace_lock import workspace_lock
        with workspace_lock(directory):
            pass
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.ledger.security_history import effective_holdings
    from portfolio_app.portfolio.positions import HoldingsSnapshot
    def effective_snapshot():
        snapshot = read_snapshot(holdings_path)
        journal, revision = load_journal(directory)
        if journal.securities:
            snapshot = HoldingsSnapshot(effective_holdings(snapshot.holdings, journal.securities), snapshot.revision)
        snapshot.holdings.attrs['history_journal_revision'] = revision
        return snapshot
    journal_stamp = file_stamp(directory / 'account-journal.json')
    return cached_input('holdings', (file_stamp(holdings_path), journal_stamp), effective_snapshot)


def load_inputs(directory):
    directory = Path(directory)
    snapshot = load_effective_snapshot(directory / 'holdings.csv')
    journal_revision = snapshot.holdings.attrs['history_journal_revision']
    path = directory / 'allocation.yaml'
    allocation = cached_input('allocation', (file_stamp(path), snapshot.revision, journal_revision), lambda: load_allocation(path, snapshot.holdings))
    path = directory / 'classifications.yaml'
    classifications = cached_classifications('classifications', file_stamp(path), lambda: load_classifications(path) if path.exists() else {})
    signature = fund_sources(directory)
    catalog = st.session_state.setdefault('fund_catalog', FundCatalog())
    funds = cached_input('funds', signature, lambda: catalog.load(directory / 'etfs'))
    return PortfolioInputs(snapshot, allocation, classifications, funds)


def loaded_fund_sources():
    """File revisions used by the session's last successful fund load."""
    saved = st.session_state.get('parsed_inputs', {}).get('funds')
    return saved[0] if saved is not None else None


# Published CSV names include their content digest. Manual CSVs and manifests
# can change in place without a distinguishable filesystem timestamp.
_PUBLISHED_FUND_CSV = re.compile(r'-(?:holdings_file|basket_file)-\d{4}-\d{2}-\d{2}-[0-9a-f]{12}\.csv$')


def _fund_stamp(path):
    stamp = file_stamp(path)
    if _PUBLISHED_FUND_CSV.search(path.name):
        return stamp
    try:
        return (*stamp, sha256(path.read_bytes()).digest())
    except FileNotFoundError:
        return str(path.absolute()), None


def fund_sources(directory):
    manifests = sorted((directory / 'etfs').glob('*.yaml'))
    manifest_stamp = tuple(_fund_stamp(p) for p in manifests)
    def holdings_files():
        files = []
        for manifest in manifests:
            raw = yaml.safe_load(manifest.read_text())
            if isinstance(raw, dict) and isinstance(raw.get('holdings_file'), str):
                files.append(manifest.parent / raw['holdings_file'])
                if raw.get('basket_file'):
                    files.append(manifest.parent / raw['basket_file'])
        return files
    try:
        files = cached_input('fund_paths', manifest_stamp, holdings_files)
    except (OSError, ValueError, yaml.YAMLError):
        # Use the canonical loader's validation/error reporting.
        files = []
    return str(directory.resolve()), manifest_stamp, tuple(_fund_stamp(p) for p in files)
