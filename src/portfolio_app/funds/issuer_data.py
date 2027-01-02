"""Acquire one public issuer document. Only validated snapshots are durable."""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit

from portfolio_app.market.acquisition import Capability, Coverage, Result
from portfolio_app.market.feeds import ISSUERS, public_feeds
from portfolio_app.market.transport import get_bytes
from portfolio_app.portfolio.holdings import DataError


_HOLDINGS_HOST = {
    'iShares': 'www.blackrock.com',
    'Xtrackers': 'etf.dws.com',
    'Amundi': 'www.amundietf.lu',
    'State Street/SPDR': 'www.ssga.com',
    'Vanguard': 'www.vanguard.co.uk',
    'VanEck': 'www.vaneck.com',
}
_AMUNDI_PAGE = 'https://www.amundietf.lu/mapi/PageContentAPI/getProductPageUrlByIdAndContext'
_AGENT = 'Mozilla/5.0 (Portfolio breakdown)'


@dataclass(frozen=True)
class Holdings:
    isin: str
    provider: str
    url: str
    basis: str = 'holdings'


def _amundi(url, body, holdings):
    from portfolio_app.funds.providers import amundi
    from portfolio_app.market.instruments import valid_isin

    if url == _AMUNDI_PAGE and not holdings:
        isin = valid_isin(body.get('productPageId'))
        return isin and body == {'productPageId': isin, 'context': amundi.request_body(isin)['context']}
    ids = body.get('productIds')
    if url != amundi.API_URL or not isinstance(ids, list) or len(ids) != 1:
        return False
    isin = valid_isin(ids[0])
    return isin and (not holdings or holdings.isin == isin) and body == amundi.request_body(isin)


def _vanguard(url, body, headers, holdings):
    from portfolio_app.funds.providers import vanguard

    if (url != vanguard.API_URL or headers != {'x-consumer-id': 'uk2'}
            or set(body) != {'query', 'variables'} or not isinstance(body['variables'], dict)):
        return False
    variables = body['variables']
    ids = variables.get('ids')
    if (not isinstance(ids, list) or not ids
            or any(not isinstance(pid, str) or not re.fullmatch('[A-Z0-9]+', pid) for pid in ids)):
        return False
    if not holdings:
        return body['query'] == vanguard.PROFILE_QUERY and set(variables) == {'ids'}
    return (body['query'] == vanguard.HOLDINGS_QUERY and len(ids) == 1
            and set(variables) == {'ids', 'cursor'}
            and (variables['cursor'] is None or isinstance(variables['cursor'], str)))


def _allowed(url, host, body, headers, holdings):
    if holdings and (url != holdings.url or _HOLDINGS_HOST.get(holdings.provider) != host):
        return False
    if host == 'www.amundietf.lu':
        return not headers and isinstance(body, dict) and _amundi(url, body, holdings)
    if host == 'www.vanguard.co.uk':
        from portfolio_app.funds.providers import vanguard
        if body is None:
            return not headers and not holdings and url == vanguard.SITEMAP
        return isinstance(body, dict) and _vanguard(url, body, headers, holdings)
    if body is not None or headers:
        return False
    if host == 'www.vaneck.com':
        from portfolio_app.funds.providers import vaneck
        return holdings and holdings.isin == 'IE00BMC38736' and url == vaneck.SOURCE
    return True


def read_document(url: str, *, json_body=None, request_headers=None, holdings: Holdings | None = None) -> Result[bytes]:
    """Share identical in-flight downloads while each caller validates its own fund.

    The issuer export date and portfolio coverage are established by the parser.
    A successful transport supplies retrieval provenance only.
    """
    parsed = urlsplit(url)
    host = parsed.hostname
    issuer = ISSUERS.get(host)
    if (not issuer or parsed.scheme != 'https' or parsed.netloc.lower() not in {host, f'{host}:443'}
            or parsed.fragment or len(url) > 8192):
        raise DataError('Unsupported issuer URL.')
    headers = dict(request_headers or {})
    # Freeze public POST variables (including page cursors) before admission.
    encoded = json.dumps(json_body, allow_nan=False).encode() if json_body is not None else b''
    if len(encoded) > 256 * 1024:
        raise DataError('Unsupported issuer request.')
    body = json.loads(encoded) if encoded else None
    if not _allowed(url, host, body, headers, holdings):
        raise DataError('Unsupported issuer request.')
    cookies = issuer.id == 'vaneck'
    timeout, limit = (20, 5 * 1024**2) if cookies else (25, 15 * 1024**2)
    headers['User-Agent'] = _AGENT
    # Keep cleartext selection IDs, URLs and pagination cursors out of cooldown records.
    key = (sha256(holdings.isin.encode()).digest() if holdings else b'', sha256(url.encode()).digest(),
           'POST' if encoded else 'GET', tuple(sorted(headers.items())), sha256(encoded).digest())

    def load():
        return get_bytes(url, hosts={host}, limit=limit, timeout=timeout, headers=headers,
                         json_body=body, cookies=cookies, redirects=holdings is None or body is not None)

    return public_feeds().read(Capability.HOLDINGS if holdings else Capability.FUND, issuer.id,
        key, holdings.basis if holdings else 'issuer directory', {issuer: load}, pin=issuer.id,
        validate=lambda _: Coverage(), ttl=0, retry=not encoded, timeout=timeout, wire_limit=5)


def download(url: str, *, json_body=None, request_headers=None, holdings: Holdings | None = None) -> bytes:
    return read_document(url, json_body=json_body, request_headers=request_headers, holdings=holdings).require()


class IssuerDocuments:
    """Keep candidate compositions only for one fund resolution and import."""

    def __init__(self, fetch=download):
        self.fetch = fetch
        self.retrieved_at = ''
        self._candidates = {}

    def __call__(self, url, **options):
        return self.fetch(url, **options)

    def _read(self, selection, options):
        if self.fetch is download:
            return read_document(selection.url, holdings=selection, **options)
        # An injected byte reader has no verified delivery timestamp.
        return Result(self.fetch(selection.url, **options))

    def candidate(self, selection: Holdings, **options) -> bytes:
        # A workbook used to discover its name must already be subject to
        # the stricter holdings policy, including the redirect prohibition.
        key = selection, json.dumps(options, allow_nan=False)
        if key in self._candidates:
            return self._candidates[key].require()
        result = self._read(selection, options)
        content = result.require()
        self._candidates[key] = result
        return content

    def holdings(self, selection: Holdings, url, **options) -> bytes:
        if url != selection.url:
            raise DataError('Unsupported issuer request.')
        result = None
        if self._candidates:
            result = self._candidates.get((selection, json.dumps(options, allow_nan=False)))
            self._candidates.clear()
        if result is None:
            result = self._read(selection, options)
        content = result.require()
        # A paginated composition is complete on delivery of its last page.
        self.retrieved_at = result.source.retrieved if result.source else ''
        return content


def documents_for(fetch) -> IssuerDocuments:
    return fetch if isinstance(fetch, IssuerDocuments) else IssuerDocuments(fetch)
