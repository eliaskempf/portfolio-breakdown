"""Compact confirmations of unchanged automatic closes, scoped to one saved history."""
from datetime import datetime
from hashlib import sha256
from itertools import repeat
import json
from pathlib import Path

from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.atomic_file import staged_text
from portfolio_app.workspace.storage import revision

FILE = '.cache/history-market-confirmations.json'


def runs(rows):
    """Group adjacent positions in the immutable observation sequence, never a date interval."""
    result = []
    previous = None
    for i, row in enumerate(rows):
        stamp = getattr(row, 'confirmed', None)
        # A manual correction may have been created by editing a copy
        # of a downloaded row. Its market timestamp no longer applies.
        if stamp is not None and row.manual:
            stamp = None
        if stamp is not None:
            if stamp == previous:
                result[-1][1] = i + 1
            else:
                result.append([i, i + 1, stamp.isoformat()])
        previous = stamp
    return result


def times(ranges, count):
    if not isinstance(ranges, (tuple, list)):
        raise DataError('Invalid historical market confirmations.')
    cursor = 0
    for run in ranges:
        if not isinstance(run, (tuple, list)) or len(run) != 3:
            raise DataError('Invalid historical market confirmation.')
        start, stop, stamp = run
        if type(start) is not int or type(stop) is not int or not cursor <= start < stop <= count:
            raise DataError('Invalid historical market confirmation range.')
        confirmed = datetime.fromisoformat(stamp)
        if confirmed.tzinfo is None:
            raise DataError('Missing historical market confirmation time zone.')
        yield from repeat(None, start - cursor)
        yield from repeat(confirmed, stop - start)
        cursor = stop
    yield from repeat(None, count - cursor)


def read(directory, document):
    """The financial revision is unchanged. Decoded objects depend on both byte strings."""
    path = Path(directory) / FILE
    if path.is_symlink() or path.parent.is_symlink():
        raise DataError('Invalid market confirmation cache path.')
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return document, ()
    try:
        data = json.loads(content)
        if data['document'] != document:
            return document, ()
        updates = data['market_confirmations']
        if (type(data['version']) is not int or data['version'] != 1
                or not isinstance(updates, list) or not updates):
            raise ValueError
        return (document, sha256(content).hexdigest()), updates
    except (ValueError, KeyError, TypeError):
        raise DataError('Invalid market confirmation cache.') from None


def publish(path, document, rows):
    """Replace only the small private comparison cache under the caller's workspace lock."""
    target = path.parent / FILE
    if target.is_symlink() or target.parent.is_symlink():
        raise DataError('Invalid market confirmation cache path.')
    target.parent.mkdir(parents=True, exist_ok=True)
    data = dict(version=1, document=document, market_confirmations=runs(rows))
    content = json.dumps(data, separators=(',', ':')) + '\n'
    with staged_text(target, lambda stream: stream.write(content), sync=True) as staged:
        if revision(path) != document:
            raise DataError('Data changed since this editor was opened. Reload before saving.')
        staged.replace(target)
    return document, sha256(content.encode('utf-8')).hexdigest()
