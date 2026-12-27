"""One atomic portfolio list and selection per launch path, outside portable files."""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
import re
from pathlib import Path
import unicodedata

from portfolio_app.workspace.atomic_file import staged_text
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.settings import state_path


@dataclass(frozen=True)
class Portfolio:
    key: str
    directory: Path
    name: str = ''
    archived: bool = False


@dataclass(frozen=True)
class Selection:
    directory: Path
    generation: int = 0
    portfolios: tuple[Portfolio, ...] | None = None

    @property
    def entries(self):
        # Version 1 remembered just the last restored folder. Preserve that
        # exact selection, without scanning or importing adjacent directories.
        if self.portfolios is None:
            return (Portfolio('My portfolio', self.directory),)
        return self.portfolios

    @property
    def active(self):
        return next((p for p in self.entries if not p.archived and p.directory == self.directory), None)


def name_key(value):
    return unicodedata.normalize('NFKC', value.strip()).casefold()


def selection_file(launch: Path) -> Path:
    key = sha256(os.path.normcase(str(launch.resolve())).encode()).hexdigest()[:24]
    return state_path() / 'workspaces' / (key + '.json')


def selection(launch: Path) -> Selection:
    path = selection_file(launch)
    try:
        raw = json.loads(path.read_bytes())
        if (type(raw['generation']) is not int or raw['generation'] < 1
                or not isinstance(raw['directory'], str) or not Path(raw['directory']).is_absolute()):
            raise ValueError
        directory = Path(raw['directory'])
        if raw['version'] == 1 and directory.is_dir():
            return Selection(directory.resolve(), raw['generation'])
        if raw['version'] != 2:
            raise ValueError
        entries = tuple(Portfolio(p['key'], Path(p['directory']), p['name'], p['archived'])
                        for p in raw['portfolios'])
        if (any(not isinstance(p.key, str) or not re.fullmatch(r'My portfolio|[0-9a-f]{32}', p.key)
                or not p.directory.is_absolute() or '..' in p.directory.parts or not p.directory.name
                or not isinstance(p.name, str) or type(p.archived) is not bool for p in entries)
                or len({name_key(p.name) for p in entries}) != len(entries)
                or len({p.key for p in entries}) != len(entries)
                or len({p.directory for p in entries}) != len(entries)):
            raise ValueError
        chosen = Selection(directory, raw['generation'], entries)
        if not chosen.active and (any(not p.archived for p in entries) or directory != launch.resolve()):
            raise ValueError
        return chosen
    except FileNotFoundError:
        return Selection(launch.resolve())
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise DataError('The remembered workspace is unavailable or invalid. Use --ignore-workspace-selection to open the original folder.') from exc


def save_selection(launch: Path, chosen: Selection) -> None:
    path = selection_file(launch)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = dict(version=1, directory=str(chosen.directory), generation=chosen.generation)
    if chosen.portfolios is not None:
        raw.update(version=2, portfolios=[
            dict(key=p.key, directory=str(p.directory), name=p.name, archived=p.archived)
            for p in chosen.portfolios])
    published = False
    try:
        with staged_text(path, lambda handle: json.dump(raw, handle), sync=True) as temporary:
            temporary.replace(path)
            published = True
    except OSError:
        # Cleanup of the old temporary name cannot undo a successful replace.
        if not published:
            raise
