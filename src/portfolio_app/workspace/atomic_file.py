"""Stage one text file beside its destination; callers own publication policy."""
from collections.abc import Callable, Iterator
from contextlib import contextmanager
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import sleep
from typing import TextIO


@contextmanager
def staged_text(path: Path, write: Callable[[TextIO], object], *, sync: bool = False) -> Iterator[Path]:
    """Yield a closed staged file and remove it on every exit.

Text is written as UTF-8 without newline translation. The parent must exist.
Serialization, locks, backups and revision checks belong
to the caller, which explicitly publishes the staged file. Sync
flushes file content before yielding; it does not fsync the containing directory.
"""
    temporary = None
    try:
        with NamedTemporaryFile(mode='w', encoding='utf-8', newline='', dir=path.parent, suffix='.tmp', delete=False) as handle:
            temporary = Path(handle.name)
            write(handle)
            if sync:
                handle.flush()
                os.fsync(handle.fileno())
        yield temporary
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def replace_when_readers_close(temporary: Path, path: Path, *, validate: Callable[[], None] | None = None) -> None:
    """Publish a staged file despite a short-lived Windows sharing violation."""
    delays = iter((0.01, 0.02, 0.04, 0.08, 0.16))
    while True:
        if validate is not None:
            validate()
        try:
            temporary.replace(path)
            return
        except PermissionError as exc:
            delay = next(delays, None)
            if getattr(exc, 'winerror', None) not in (5, 32) or delay is None:
                raise
            sleep(delay)
