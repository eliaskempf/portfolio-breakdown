"""Operations on personal portfolio files under a launcher-owned write barrier."""
from contextlib import contextmanager
from pathlib import Path
import re
import shutil
from tempfile import mkdtemp

import yaml

from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.backup import _copy_file, validate_portable
from portfolio_app.workspace.workspace import inventory, workspace_files

# A launch path may be an existing user folder. Never recursively remove it.
_DOCUMENTS = frozenset("""
holdings.csv allocation.yaml classifications.yaml portfolio.yaml display-preferences.json
account-journal.json account-observations.json history-observations.json monitoring.json
company-identities.yaml company-merges.yaml company-names.yaml exposure-targets.json
fund-fees.json generalized-study-settings.json leverage-settings.json tax-inputs.json
settlement-archive.json settlement-collection.json futures-comparison.json futures-entry-quote.json
futures-financing-history.json futures-funding-study.json futures-historical-settings.json
futures-history.json futures-policy.json futures-quote.json futures-quotes.json futures-reference.json
futures-return-history.json futures-sandbox.json futures-settlement-history.json futures-volatility.json
monitoring-account-prices.json demo_prices.json
""".split())


def _portfolio_paths(directory, files):
    result = set(_DOCUMENTS.intersection(files))
    for name in files:
        path = Path(name)
        if path.parent == Path('.backups'):
            stem = re.sub(r'-(?:[0-9a-f]{32}|\d+T\d+Z-[0-9a-f]{8})$', '', path.stem)
            if stem != path.stem and stem + path.suffix in _DOCUMENTS:
                result.add(name)
        if name in {'.cache/prices.json', '.cache/history-views/summary.json', '.cache/history-views/chart.json',
                    '.cache/etf-refresh/status.json', '.cache/etf-refresh/preferences.json'} or re.fullmatch(
                r'\.cache/(?:tax/firds-\d{4}|[^/]+/[0-9a-f]{64})\.json', name):
            result.add(name)
        if path.parent == Path('etfs') and path.suffix == '.yaml':
            try:
                raw = yaml.safe_load((directory / name).read_bytes())
            except yaml.YAMLError:
                continue
            if isinstance(raw, dict) and 'isin' in raw:
                result.add(name)
                for key in ('holdings_file', 'basket_file'):
                    target = raw.get(key)
                    if isinstance(target, str) and target.endswith('.csv') and 'etfs/' + target in files:
                        result.add('etfs/' + target)
        if re.fullmatch(r'etfs/[^/]+-(holdings|basket)_file-[^/]+-[a-f0-9]{12}\.csv', name):
            result.add(name)
    return result


def duplicate(source: Path, destination: Path):
    """The caller reserved a fresh private destination and locked the source."""
    before = inventory(source)
    validate_portable(source)
    names = _portfolio_paths(source, before)
    for name in names:
        _copy_file(source / name, destination / name)
    if inventory(destination) != {name: before[name] for name in names} or inventory(source) != before:
        raise DataError('Portfolio changed during duplication. Try again.')
    validate_portable(destination)


@contextmanager
def stage_deletion(directory):
    """Roll back moves if the atomic catalog publication fails. Keep unknown files."""
    names = _portfolio_paths(directory, set(workspace_files(directory)))
    staging = Path(mkdtemp(prefix='.deleting-', dir=directory))
    moved = []
    try:
        for name in sorted(names):
            target = staging / name
            target.parent.mkdir(parents=True, exist_ok=True)
            (directory / name).rename(target)
            moved.append(name)
        yield
    except BaseException:
        for name in moved:
            (staging / name).rename(directory / name)
        shutil.rmtree(staging)
        raise
    else:
        shutil.rmtree(staging)
