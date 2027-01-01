"""Operations on personal portfolio files under a launcher-owned write barrier."""
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import json
import re
import shutil
from uuid import uuid4

import yaml

from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.atomic_file import staged_text
from portfolio_app.workspace.funding_paths import CSV_REFERENCE, HISTORY_CSV, SETTINGS_FILE, history_reference
from portfolio_app.workspace.workspace_selection import selection, selection_file
from portfolio_app.workspace.backup import _copy_file, validate_portable
from portfolio_app.workspace.workspace import inventory, workspace_files

# A launch path may be an existing user folder. Never recursively remove it.
_DOCUMENTS = frozenset("""
holdings.csv allocation.yaml classifications.yaml portfolio.yaml display-preferences.json
account-journal.json option-marks.json account-observations.json history-observations.json monitoring.json
company-identities.yaml company-merges.yaml company-names.yaml exposure-targets.json
fund-fees.json generalized-study-settings.json leverage-settings.json tax-inputs.json
settlement-archive.json settlement-collection.json futures-comparison.json futures-entry-quote.json
futures-financing-history.json futures-funding-study.json futures-historical-settings.json
futures-history.json futures-policy.json futures-quote.json futures-quotes.json futures-reference.json
futures-return-history.json futures-sandbox.json futures-settlement-history.json futures-volatility.json
monitoring-account-prices.json demo_prices.json
""".split())

_HASH_CACHES = frozenset({
    'fundamentals', 'futures-risk', 'generalized-study-history', 'history',
    'monitoring', 'purchase-fx', 'risk-history', 'stock-contribution', 'tax',
})


def _cache_file(path: Path) -> bool:
    """Match only layouts written by the app, including private save_document copies."""
    parts = path.parts
    if len(parts) < 3 or parts[0] != '.cache':
        return False
    if len(parts) == 3 and parts[1] in _HASH_CACHES:
        return bool(re.fullmatch(r'[0-9a-f]{64}\.json', path.name)
                    or parts[1] == 'tax' and re.fullmatch(r'firds-\d{4}\.json', path.name))
    if parts[1:-1] == ('tax', '.backups'):
        return bool(re.fullmatch(r'[0-9a-f]{64}-[0-9a-f]{32}\.json', path.name))
    if (parts[1] != 'derivative-settlements' or not re.fullmatch(r'[0-9a-f]{64}', parts[2])
            or parts[3:-1] not in ((), ('.backups',))):
        return False
    suffix = r'-[0-9a-f]{32}' if path.parent.name == '.backups' else ''
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}' + suffix + r'\.json', path.name):
        return False
    try:
        date.fromisoformat(path.name[:10])
    except ValueError:
        return False
    return True


def _portfolio_paths(directory):
    roots = _DOCUMENTS | {'.backups', '.cache', 'etfs'}
    files = set(workspace_files(directory, roots=roots))
    result = set(_DOCUMENTS.intersection(files))
    for name in files:
        path = Path(name)
        if path.parent == Path('.backups'):
            stem = re.sub(r'-(?:[0-9a-f]{32}|\d+T\d+Z-[0-9a-f]{8})$', '', path.stem)
            if stem != path.stem and stem + path.suffix in _DOCUMENTS:
                result.add(name)
        if name in {'.cache/prices.json', '.cache/monitoring-account-prices.json',
                    '.cache/history-market-confirmations.json',
                    '.cache/history-views/summary.json', '.cache/history-views/chart.json',
                    '.cache/etf-refresh/status.json', '.cache/etf-refresh/preferences.json'} or _cache_file(path):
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


def _duplicate_paths(source):
    names = _portfolio_paths(source)
    # A user import is eligible for copying only when selected by the
    # study or used as its implicit default. Never include it in deletion.
    reference = ''
    if SETTINGS_FILE in names:
        try:
            settings = json.loads((source / SETTINGS_FILE).read_bytes())
            reference = history_reference(source, settings['history_path'])
        except (ValueError, KeyError, TypeError) as exc:
            raise DataError('Invalid funding-study settings.') from exc
    csv = source / HISTORY_CSV
    if reference == CSV_REFERENCE or not reference and 'futures-sandbox.json' in names:
        if csv.is_symlink():
            raise DataError('Workspace copies do not follow symbolic links. Use ordinary files.')
        if csv.is_file():
            names.add(HISTORY_CSV)
    return names


def _localize_funding(source, destination):
    """Rebase an old local reference in the verified copy. Keep the original unchanged."""
    path = destination / SETTINGS_FILE
    if not path.is_file():
        return
    settings = json.loads(path.read_bytes())
    old = settings['history_path']
    if (reference := history_reference(source, old)) == old:
        return
    settings['history_path'] = reference
    with staged_text(path, lambda handle: json.dump(settings, handle, indent=2), sync=True) as staged:
        if json.loads(staged.read_bytes()) != settings:
            raise DataError('Funding-study copy verification failed.')
        staged.replace(path)


def duplicate(source: Path, destination: Path):
    """The caller reserved a fresh private destination and locked the source."""
    before = inventory(source, names=_duplicate_paths(source))
    validate_portable(source)
    for name in before:
        _copy_file(source / name, destination / name)
    if inventory(destination) != before or inventory(source, names=_duplicate_paths(source)) != before:
        raise DataError('Portfolio changed during duplication. Try again.')
    _localize_funding(source, destination)
    validate_portable(destination)


def deletion_record(launch):
    return selection_file(launch).with_suffix('.deletion.json')


def _finish_deletion(launch, staging, generation):
    current = selection(launch)
    registered = any(p.directory == staging.parent for p in current.entries)
    expected = generation if registered else generation + 1
    if current.generation != expected:
        raise DataError('Cannot match the interrupted deletion to this portfolio list.')
    if staging.exists():
        if staging.is_symlink() or staging.resolve() != staging:
            raise DataError('Cannot recover a linked portfolio folder.')
        if registered:
            for name in workspace_files(staging):
                target = staging.parent / name
                if target.exists() or target.is_symlink() or target.resolve() != target:
                    raise DataError('Recovery stopped to avoid overwriting a file. Check the portfolio folder.')
                target.parent.mkdir(parents=True, exist_ok=True)
                (staging / name).rename(target)
        shutil.rmtree(staging)
    deletion_record(launch).unlink()


def recover_deletion(launch):
    """The launcher lease serializes recovery before any app session opens."""
    from portfolio_app.runtime.launcher import workspace_lease
    from portfolio_app.workspace.workspace_lock import workspace_lock
    try:
        raw = json.loads(deletion_record(launch).read_bytes())
        staging = Path(raw['stage'])
        generation = raw['generation']
        if (type(generation) is not int or generation < 0 or not staging.is_absolute()
                or not re.fullmatch(r'\.deleting-[0-9a-f]{32}', staging.name)
                or not staging.parent.is_dir() or staging.parent.resolve() != staging.parent):
            raise ValueError
    except FileNotFoundError:
        return
    except (ValueError, KeyError, TypeError) as exc:
        raise DataError('Invalid interrupted portfolio deletion. Check the portfolio folder.') from exc
    lease = nullcontext() if staging.parent == launch else workspace_lease(staging.parent)
    with lease, workspace_lock(staging.parent, check_context=False):
        _finish_deletion(launch, staging, generation)


@dataclass
class DeletionResult:
    cleanup_pending: bool = False


@contextmanager
def stage_deletion(launch, directory, generation):
    """Keep the original recoverable until the portfolio list commits."""
    result = DeletionResult()
    record = deletion_record(launch)
    names = _portfolio_paths(directory)
    staging = directory / ('.deleting-' + uuid4().hex)
    staging.mkdir(mode=0o700)
    record.parent.mkdir(parents=True, exist_ok=True)
    intent = dict(stage=str(staging), generation=generation)
    with staged_text(record, lambda handle: json.dump(intent, handle), sync=True) as temporary:
        temporary.replace(record)
    try:
        for name in sorted(names):
            target = staging / name
            target.parent.mkdir(parents=True, exist_ok=True)
            (directory / name).rename(target)
        yield result
    except BaseException:
        _finish_deletion(launch, staging, generation)
        raise
    else:
        try:
            _finish_deletion(launch, staging, generation)
        except (OSError, DataError):
            # Publication succeeded. Report deferred cleanup, retain the
            # record for startup, and never roll back a committed deletion.
            result.cleanup_pending = True
