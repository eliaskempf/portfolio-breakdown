"""Prevent outbound provider requests in synthetic tests, including their workers."""
from ipaddress import ip_address
import sys


def guard_sockets(attempt):
    """Emit a failure even if a background service handles the exception."""
    def guard(event, args):
        if event == 'socket.connect' and isinstance(args[1], tuple):
            host = args[1][0]
        elif event in ('socket.getaddrinfo', 'socket.gethostbyname'):
            host = args[0]
        else:
            return
        if attempt is None or host in (None, '', 'localhost', 'localhost.localdomain'):
            return
        try:
            if ip_address(host).is_loopback:
                return
        except ValueError:
            pass
        attempt()
        raise OSError('Synthetic test requires a local fixture.')

    def disable():
        # Python does not remove audit hooks. Release all per-session state
        # and permit normal network access when an embedded pytest exits.
        nonlocal attempt
        attempt = None

    sys.addaudithook(guard)
    return disable


def guard_native(attempt):
    """Native curl does not necessarily trigger Python's socket audits."""
    try:
        from curl_cffi.curl import Curl
    except ImportError:
        return lambda: None
    original = Curl.perform

    def deny(*args, **kwargs):
        attempt()
        raise OSError('Synthetic test requires a local fixture.')

    def restore():
        Curl.perform = original

    Curl.perform = deny
    return restore
