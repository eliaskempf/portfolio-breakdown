"""Loopback-only Python children of synthetic browser tests, including their workers."""
from importlib.machinery import PathFinder
from importlib.util import find_spec, module_from_spec
import os
from pathlib import Path
import sys


def _install(marker):
    from synthetic_network import guard_native, guard_release_checks, guard_sockets
    # Signal the parent without collecting any URL, headers or instrument.
    guard_sockets(marker.touch)
    # Preserve the normal Python startup configuration, including a caller's
    # own isolation checks, when adding this tests-only directory to PYTHONPATH.
    here = Path(__file__).resolve().parent
    search = [path for path in sys.path if Path(path).resolve() != here]
    original = PathFinder.find_spec('sitecustomize', search)
    if original is not None and original.loader is not None:
        original.loader.exec_module(module_from_spec(original))
    guard_native(marker.touch)
    if find_spec('portfolio_app') is not None:
        guard_release_checks()


if path := os.environ.get('PORTFOLIO_TEST_NETWORK_MARKER'):
    try:
        _install(Path(path))
    except Exception as exc:
        # site normally prints an error and continues without the checks.
        raise SystemExit('Cannot isolate the synthetic browser server.') from exc
