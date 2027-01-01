"""Small bounded transports for approved read-only provider requests.

Issuer POSTs carry public discovery parameters only. Authentication to the
user's local broker has a dedicated entry point outside this transport.
"""
from __future__ import annotations

from http.cookiejar import CookieJar
from io import BytesIO
import json
import re
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import build_opener, HTTPCookieProcessor, HTTPRedirectHandler, Request

from portfolio_app.market.acquisition import (
    Failure, Unavailable, header_items, reject_response, remaining_timeout, wire_timeout,
)


def check_tunnel_refusal(exc):
    """CONNECT failures can lose the status before a response object exists."""
    if isinstance(exc, URLError):
        error = exc.reason
    elif type(exc).__name__ == 'ProxyError' and exc.args:
        if getattr(exc, 'code', None) == 56:
            # curl_cffi translates this libcurl receive error to ProxyError.
            match = re.match(r'Failed to perform, curl: \(56\) CONNECT tunnel failed, response (\d{3})(?:\.|$)',
                             str(exc))
            if match and int(match[1]) in {401, 403, 407, 429, 451}:
                reject_response(int(match[1]))
            return
        # requests wraps urllib3's proxy error in a MaxRetryError.
        proxy = getattr(exc.args[0], 'reason', exc.args[0])
        error = getattr(proxy, 'original_error', None)
    else:
        return
    if isinstance(error, OSError):
        match = re.match(r'Tunnel connection failed: (401|403|407|429|451)(?: |$)', str(error))
        if match:
            reject_response(int(match[1]))


def _check_url(url, hosts):
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or parsed.hostname not in hosts or parsed.username is not None
            or parsed.password is not None or parsed.port not in (443, None) or parsed.fragment):
        raise Unavailable(Failure.UNSUPPORTED)


def redirect_location(code, headers):
    """Check individual fields before a client can join duplicate locations."""
    targets = []
    for key, value in header_items(headers):
        if key.lower() == 'retry-after':
            reject_response(code, headers)
        if key.lower() == 'location':
            targets.append(value)
    if (len(targets) != 1 or not targets[0]
            or any(ord(char) <= 32 or ord(char) == 127 for char in targets[0])):
        raise Unavailable(Failure.INVALID)
    return targets[0]


class _Redirects(HTTPRedirectHandler):
    max_redirections = 4
    max_repeats = 2

    def __init__(self, hosts, deadline=None, redirect_to=None):
        self.hosts = hosts
        self.visited = {}
        self.deadline = deadline
        self.redirect_to = redirect_to

    def http_error_302(self, req, fp, code, msg, headers):
        # urllib otherwise drains an unbounded redirect response. Close our
        # one-shot connection before following an explicitly approved URL.
        fp.close()
        location = redirect_location(code, headers)
        if self.redirect_to is not None and (code != 302 or self.visited or location != self.redirect_to):
            raise Unavailable(Failure.UNSUPPORTED)
        url = urljoin(req.full_url, location)
        count = self.visited.get(url, 0)
        if count >= self.max_repeats or sum(self.visited.values()) >= self.max_redirections:
            raise Unavailable(Failure.INVALID)
        self.visited[url] = count + 1
        follow = self.redirect_request(req, fp, code, msg, headers, url)
        return self.parent.open(follow, timeout=req.timeout)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(newurl, self.hosts)
        if req.get_method() != 'GET':
            # A redirect must never transform an approved POST into a GET,
            # or relay its body or authentication header to another URL.
            raise Unavailable(Failure.UNSUPPORTED)
        # urllib may have added tunnel authentication for this hop. Leave
        # the next connection to its proxy handler, even on the same host.
        req.remove_header('Proxy-authorization')
        # A different path on the same host can be a different service.
        if any(k.lower() not in {'user-agent', 'accept', 'content-type', 'accept-encoding'}
               for k in req.headers):
            raise Unavailable(Failure.UNSUPPORTED)
        next_request = super().redirect_request(req, fp, code, msg, headers, newurl)
        if next_request is not None:
            left = req.timeout if self.deadline is None else remaining_timeout(self.deadline - monotonic())
            req.timeout = wire_timeout(min(req.timeout, left))
        return next_request


def _open(request, *, timeout, hosts, cookies, redirect_to=None):
    handlers = [_Redirects(hosts, monotonic() + timeout, redirect_to)]
    if cookies:
        handlers.append(HTTPCookieProcessor(CookieJar()))
    return build_opener(*handlers).open(request, timeout=timeout)


class _TimedReader:
    """Apply the remaining budget to each encoded read within a decoder."""
    def __init__(self, stream, deadline, clock):
        self.stream, self.deadline, self.clock = stream, deadline, clock

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def read1(self, size):
        left = remaining_timeout(self.deadline - self.clock())
        # http.client may detach the connection with the body socket still open.
        fp = getattr(self.stream, 'fp', None)
        sock = getattr(getattr(fp, 'raw', None), '_sock', None)
        if sock is not None:
            sock.settimeout(left)
        return self.stream.read1(size)


def read_bounded(response, *, limit, deadline, clock):
    """Check elapsed time between socket reads, including for chunked bodies.

    HTTPResponse.read(n) can wait for n bytes while each small arrival resets
    the socket timeout. Both http.client and urllib3 provide read1 instead.
    """
    read = getattr(response, 'read1', None)
    if read is None or isinstance(response, BytesIO):
        # Already-buffered data and one-shot readers provided by offline adapters.
        remaining_timeout(deadline - clock())
        content = response.read(limit + 1)
        remaining_timeout(deadline - clock())
        if len(content) > limit:
            raise Unavailable(Failure.INVALID)
        return content
    # One urllib3 read1 can perform several encoded reads before it has
    # decoded data to return. Monitor its underlying http.client reader too.
    inner = getattr(response, '_fp', None)
    if inner is not None:
        response._fp = _TimedReader(inner, deadline, clock)
    else:
        read = _TimedReader(response, deadline, clock).read1
    try:
        content = bytearray()
        while True:
            chunk = read(min(64 * 1024, limit + 1 - len(content)))
            remaining_timeout(deadline - clock())
            if not chunk:
                return bytes(content)
            if len(content) + len(chunk) > limit:
                raise Unavailable(Failure.INVALID)
            content.extend(chunk)
    finally:
        if inner is not None:
            response._fp = inner


def get_bytes(url: str, *, hosts, limit, timeout, headers=None, json_body=None, cookies=False,
              redirects=True, inspect_headers=None, redirect_to=None) -> bytes:
    """Bound downloads. A pinned redirect requires one exact, credentialless 302."""
    _check_url(url, hosts)
    target = {}
    if redirect_to is not None:
        _check_url(redirect_to, hosts)
        if (not redirects or cookies or json_body is not None or headers
                or redirect_to == url or urlsplit(redirect_to).query):
            raise Unavailable(Failure.UNSUPPORTED)
        target = {'redirect_to': redirect_to}
    options = {'User-Agent': 'Portfolio local research', **(headers or {})}
    if any(field.lower() == 'proxy-authorization' for field in options):
        raise Unavailable(Failure.UNSUPPORTED)
    body = None
    if json_body is not None:
        options['Content-Type'] = 'application/json'
        body = json.dumps(json_body, allow_nan=False).encode('utf-8')
    request = Request(url, data=body, headers=options)
    timeout = wire_timeout(timeout)
    deadline = monotonic() + timeout
    # The initial URL was checked above. A single-request quota permits no
    # second delivery, even from the same host.
    def rejected(status, fields):
        try:
            if inspect_headers is not None:
                inspect_headers(fields or {})
        finally:
            # A local quota-receipt error cannot undo a provider denial.
            reject_response(status, fields)

    try:
        opened = _open(request, timeout=timeout, hosts=hosts if redirects else (), cookies=cookies, **target)
    except HTTPError as exc:
        exc.close()
        rejected(exc.code, exc.headers)
    except URLError as exc:
        check_tunnel_refusal(exc)
        raise
    with opened as response:
        status = getattr(response, 'status', 200)
        if status != 200:
            rejected(status, getattr(response, 'headers', None))
        if redirect_to is not None and response.geturl() != redirect_to:
            raise Unavailable(Failure.UNSUPPORTED)
        if inspect_headers is not None:
            inspect_headers(getattr(response, 'headers', {}))
        length = getattr(response, 'headers', {}).get('Content-Length')
        if length is not None and (not str(length).isdecimal() or int(length) > limit):
            raise Unavailable(Failure.INVALID)
        content = read_bounded(response, limit=limit, deadline=deadline, clock=monotonic)
        if length is not None and len(content) != int(length):
            raise Unavailable(Failure.INCOMPLETE)
    if not content:
        raise Unavailable(Failure.MISSING)
    return content
