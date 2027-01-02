"""Only the two conventional local funding inputs travel with their portfolio."""
from pathlib import Path

from portfolio_app.portfolio.holdings import DataError

SETTINGS_FILE = 'futures-funding-study.json'
HISTORY_CSV = 'funding-history.csv'
HISTORY_FILES = (HISTORY_CSV, 'futures-return-history.json')
_PREFIX = 'workspace://'
CSV_REFERENCE = _PREFIX + HISTORY_CSV


def _local_file(directory, value: str) -> Path | None:
    if value.startswith(_PREFIX):
        name = value[len(_PREFIX):]
        if name not in HISTORY_FILES:
            raise DataError('Invalid funding-study history reference.')
        candidate = Path(directory).resolve() / name
    else:
        candidate = Path(value)
        # Match the literal parent. Never resolve an arbitrary external path.
        if candidate.name not in HISTORY_FILES or candidate.parent != Path(directory).resolve():
            return None
    if candidate.is_symlink() or (hasattr(candidate, 'is_junction') and candidate.is_junction()):
        raise DataError('A funding-study workspace reference cannot use a link.')
    return candidate


def resolved_history(directory, reference: str) -> str:
    """A portable reference never selects a path outside the current workspace."""
    return str(_local_file(directory, reference) or reference)


def history_reference(directory, value) -> str:
    """Preserve deliberate external paths, even when the file name is familiar."""
    path = _local_file(directory, str(value))
    return _PREFIX + path.name if path else str(value)
