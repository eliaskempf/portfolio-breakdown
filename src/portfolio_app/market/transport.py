"""Small bounded transports for approved read-only provider requests.

Issuer POSTs carry public discovery parameters only. Authentication to the
user's local broker has a dedicated entry point outside this transport.
"""
from __future__ import annotations

from http.cookiejar import CookieJar
import json
from urllib.parse import urljoin, urlsplit
from urllib.request import build_opener, HTTPCookieProcessor, HTTPRedirectHandler, Request

from portfolio_app.market.acquisition import Failure, Unavailable, reject_response, wire_timeout


def _check_url(url, hosts):
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or parsed.hostname not in hosts or parsed.username is not None
            or parsed.password is not None or parsed.port not in (443, None) or parsed.fragment):
        raise Unavailable(Failure.UNSUPPORTED)


class _Redirects(HTTPRedirectHandler):
    max_redirections = 4
    max_repeats = 2

    def __init__(self, hosts):
        self.hosts = hosts
        self.visited = {}

    def http_error_302(self, req, fp, code, msg, headers):
        # urllib otherwise drains an unbounded redirect response. Close our
        # one-shot connection before following an explicitly approved URL.
        fp.close()
        location = headers.get('Location')
        if not location or any(ord(char) < 32 for char in location):
            raise Unavailable(Failure.INVALID)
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
            raise Unavailable(Failure.DENIED)
        # Secret and session headers are never forwarded to another authority.
        if (urlsplit(newurl).hostname != urlsplit(req.full_url).hostname
                and any(k.lower() not in {'user-agent', 'accept', 'content-type', 'accept-encoding'}
                        for k in req.headers)):
            raise Unavailable(Failure.DENIED)
        next_request = super().redirect_request(req, fp, code, msg, headers, newurl)
        if next_request is not None:
            req.timeout = wire_timeout(req.timeout)
        return next_request


def _open(request, *, timeout, hosts, cookies):
    handlers = [_Redirects(hosts)]
    if cookies:
        handlers.append(HTTPCookieProcessor(CookieJar()))
    return build_opener(*handlers).open(request, timeout=timeout)


def get_bytes(url: str, *, hosts, limit, timeout, headers=None, json_body=None, cookies=False) -> bytes:
    """Bound downloads even without Content-Length. Never retain response objects."""
    _check_url(url, hosts)
    options = {'User-Agent': 'Portfolio local research', **(headers or {})}
    body = None
    if json_body is not None:
        options['Content-Type'] = 'application/json'
        body = json.dumps(json_body, allow_nan=False).encode('utf-8')
    request = Request(url, data=body, headers=options)
    with _open(request, timeout=wire_timeout(timeout), hosts=hosts, cookies=cookies) as response:
        status = getattr(response, 'status', 200)
        if status != 200:
            reject_response(status, getattr(response, 'headers', None))
        length = getattr(response, 'headers', {}).get('Content-Length')
        if length is not None and (not str(length).isdecimal() or int(length) > limit):
            raise Unavailable(Failure.INVALID)
        content = response.read(limit + 1)
        if length is not None and len(content) != int(length):
            raise Unavailable(Failure.INCOMPLETE)
    if len(content) > limit:
        raise Unavailable(Failure.INVALID)
    if not content:
        raise Unavailable(Failure.MISSING)
    return content
