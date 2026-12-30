"""Lossless, explicit workspace copies; never migrate or delete user data on launch."""
from hashlib import sha256
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

import yaml

from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.locking import write_lock


def validate_workspace(directory: Path, *, allow_empty: bool = False) -> None:
    from portfolio_app.portfolio.positions import read_snapshot
    from portfolio_app.portfolio.allocation import load_allocation
    from portfolio_app.exposure.taxonomy import load_classifications
    from portfolio_app.funds.etf import load_funds
    if not allow_empty and not (directory / 'holdings.csv').is_file():
        raise DataError('Workspace must contain holdings.csv.')
    from portfolio_app.portfolio.portfolio_settings import load_settings
    load_settings(directory)
    from portfolio_app.monitoring.monitoring_store import load_monitoring
    load_monitoring(directory)
    snapshot = read_snapshot(directory / 'holdings.csv')
    allocation = load_allocation(directory / 'allocation.yaml', snapshot.holdings)
    if (directory / 'classifications.yaml').exists():
        load_classifications(directory / 'classifications.yaml')
    # External ETF files would leave the copy dependent on the original location.
    for path in (directory / 'etfs').glob('*.yaml'):
        try:
            raw = yaml.safe_load(path.read_text(encoding='utf-8'))
        except (yaml.YAMLError, UnicodeError) as exc:
            raise DataError('Cannot copy a workspace with an invalid ETF manifest.') from exc
        if isinstance(raw, dict):
            for field in ('holdings_file', 'basket_file'):
                if isinstance(raw.get(field), str):
                    target = (path.parent / raw[field]).resolve()
                    if not target.is_relative_to(directory.resolve()):
                        raise DataError('ETF holdings and basket files must be inside the workspace before copying.')
    load_funds(directory / 'etfs')
    from portfolio_app.exposure.company_merges import load_settings as load_merges, load_company_names
    from portfolio_app.exposure.stock_exposure import load_company_identities
    from portfolio_app.analytics.fundamentals import load_fee_overrides
    load_merges(directory / 'company-merges.yaml')
    load_company_names(directory / 'company-names.yaml')
    load_company_identities(directory / 'company-identities.yaml')
    load_fee_overrides(directory / 'fund-fees.json')
    from portfolio_app.studies.futures_workspace import load_sandbox, load_comparison, load_historical
    from portfolio_app.funds.leverage_settings import load_leverage_settings
    from portfolio_app.exposure.exposure_targets import load_exposure_targets
    sandbox = load_sandbox(directory)
    load_leverage_settings(directory, future=sandbox[0] if sandbox else None)
    load_exposure_targets(directory, allocation)
    from portfolio_app.derivatives.strategy_policy import load_policy
    load_policy(directory)
    if sandbox:
        load_comparison(directory)
        load_historical(directory)
    from portfolio_app.studies.futures_funding_data import load_funding_settings
    load_funding_settings(directory)
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.portfolio.actual_portfolio import validate_links
    from portfolio_app.ledger.account_observations import load_observations
    validate_links(load_journal(directory)[0], snapshot.holdings)
    load_observations(directory)
    from portfolio_app.performance.history_observations import load_observations as load_history_observations
    from portfolio_app.ledger.security_history import effective_holdings
    effective_holdings(snapshot.holdings, load_journal(directory)[0].securities)
    load_history_observations(directory)
    from portfolio_app.market.option_market import read_quotes as read_option_quotes
    read_option_quotes(directory)
    from portfolio_app.derivatives.futures_quotes import read_quotes
    read_quotes(directory)
    from portfolio_app.interface.views.studies.generalized_studies_ui import load_study_settings
    load_study_settings(directory)



def workspace_files(directory: Path, *, roots=None):
    """Enumerate regular persistent files without reading their contents."""
    def paths():
        for child in sorted(directory.iterdir()):
            if roots is None or child.name in roots:
                yield child
                # Check links in the caller before entering a subtree.
                if child.is_dir():
                    yield from sorted(child.rglob('*'))

    for path in paths():
        if path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction()):
            raise DataError('Workspace copies do not follow symbolic links. Use ordinary files.')
        if not path.is_file() and not path.is_dir():
            raise DataError('Workspace contains a special file.')
        if path.is_file() and not path.name.endswith(('.lock', '.tmp')):
            yield path.relative_to(directory).as_posix()


def inventory(directory: Path, *, names=None) -> dict[str, str]:
    result = {}
    for name in workspace_files(directory) if names is None else names:
        digest = sha256()
        with (directory / name).open('rb') as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
        result[name] = digest.hexdigest()
    return result


def copy_workspace(source: Path, destination: Path) -> Path:
    """Copy into a NEW directory, verify bytes and schemas, and leave source intact.

    Used for migration, full backups and restoration. Stop all apps/editors first;
    a running managed app holds the source lease and prevents this operation.
    """
    from portfolio_app.runtime.launcher import session_files
    source, destination = source.expanduser().resolve(), destination.expanduser().resolve()
    if not source.is_dir():
        raise DataError('Source workspace does not exist.')
    if destination.exists() or destination.is_relative_to(source) or source.is_relative_to(destination):
        raise DataError('Destination must be a new directory outside the source workspace.')
    lease, _ = session_files(source)
    try:
        with write_lock(lease, blocking=False):
            before = inventory(source)
            validate_workspace(source)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix='.portfolio-copy-', dir=destination.parent) as temporary:
                staged = Path(temporary) / 'workspace'
                shutil.copytree(source, staged, symlinks=True, ignore=shutil.ignore_patterns('*.lock', '*.tmp'))
                if inventory(staged) != before or inventory(source) != before:
                    raise DataError('Workspace changed during copy. Stop all writers and retry.')
                validate_workspace(staged)
                # mkdir is exclusive: never replace an existing destination.
                destination.mkdir()
                try:
                    for child in staged.iterdir():
                        child.rename(destination / child.name)
                except BaseException:
                    # This destination was created by this operation, not user data.
                    shutil.rmtree(destination)
                    raise
    except (BlockingIOError, PermissionError) as exc:
        raise DataError('Stop this workspace before copying it.') from exc
    return destination
