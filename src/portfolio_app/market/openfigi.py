"""Candidate OpenFIGI v3 cross-check for an already identified listing."""

from collections.abc import Callable
import os
from pathlib import Path
import re

from portfolio_app.market.acquisition import Capability, Coverage, Failure, Result, Unavailable
from portfolio_app.market.feeds import Feeds, OPENFIGI
from portfolio_app.market.instruments import valid_isin
from portfolio_app.market.provider_json import decode_json
from portfolio_app.market.service import current_market
from portfolio_app.market.transport import get_bytes


_MAPPING = 'https://api.openfigi.com/v3/mapping'
_SECURITY_TYPES = ('Common Stock', 'Depositary Receipt', 'Mutual Fund')


def _valid_figi(value: object) -> bool:
    if not isinstance(value, str) or not re.fullmatch(r'[B-DF-HJ-NP-TV-Z]{2}G[B-DF-HJ-NP-TV-Z0-9]{8}[0-9]', value):
        return False
    # FIGI doubles alternate base-36 character values, then sums decimal digits.
    products = (int(ch, 36) * (1 + index % 2) for index, ch in enumerate(value[:-1]))
    return (sum(n // 10 + n % 10 for n in products) + int(value[-1])) % 10 == 0


def _match(job: object) -> dict | None:
    if not isinstance(job, dict) or 'error' in job:
        raise ValueError('OpenFIGI mapping failed.')
    if 'warning' in job:
        # v3 uses a warning for a successful lookup without results.
        if 'data' in job or job['warning'] != 'No identifier found.':
            raise ValueError('Unexpected OpenFIGI warning.')
        return None
    rows = job.get('data')
    if not isinstance(rows, list):
        raise ValueError('Invalid OpenFIGI mapping data.')
    for row in rows:
        if not isinstance(row, dict) or not _valid_figi(row.get('figi')):
            raise ValueError('Invalid listing FIGI.')
        for field in ('ticker', 'exchCode', 'securityType2'):
            value = row.get(field)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError('Invalid OpenFIGI listing metadata.')
    return rows[0] if len(rows) == 1 else None


def verify_listing(
    isin: str, ticker: str, mic: str, currency: str, *,
    security_type: str,
    post: Callable[[str, list[dict[str, str]]], bytes],
) -> bool:
    """Require two jobs from the same directory to agree on one listing FIGI.

    The caller supplies the native exchange symbol and OpenFIGI securityType2.
    Never infer a provider symbol or security type from a vendor display label.
    Missing, ambiguous and conflicting evidence leave the listing unverified.
    Transport errors propagate. Invalid requests and payloads raise ValueError.
    """
    isin = valid_isin(isin) if isinstance(isin, str) else ''
    # Limit the pilot to simple native symbols. Dotted symbols require explicit
    # review because they can be indistinguishable from provider suffixes.
    if not (isin and all(isinstance(field, str) for field in (ticker, mic, currency))
            and re.fullmatch(r'[A-Z0-9][A-Z0-9/-]{0,19}', ticker)
            and re.fullmatch(r'[A-Z0-9]{4}', mic) and re.fullmatch(r'[A-Z]{3}', currency)):
        raise ValueError('Expected an ISIN, native exchange symbol, MIC and currency.')
    if security_type not in _SECURITY_TYPES:
        raise ValueError('Unsupported OpenFIGI security type.')
    filters = {'micCode': mic, 'currency': currency}
    jobs = [
        {'idType': 'ID_ISIN', 'idValue': isin, **filters},
        {'idType': 'ID_EXCH_SYMBOL', 'idValue': ticker, 'securityType2': security_type, **filters},
    ]
    payload = post(_MAPPING, jobs)
    if not isinstance(payload, bytes) or len(payload) > 1_048_576:
        raise ValueError('Invalid OpenFIGI response size.')
    response = decode_json(payload)
    if not isinstance(response, list) or len(response) != len(jobs):
        raise ValueError('Incomplete OpenFIGI response.')
    by_isin, by_symbol = map(_match, response)
    if not by_isin or not by_symbol or by_isin['figi'] != by_symbol['figi']:
        return False
    # exchCode and ticker are vendor labels. MIC and currency are request
    # filters and may be absent from the returned mapping.
    for row in (by_isin, by_symbol):
        if (row.get('micCode', mic) != mic or row.get('currency', currency) != currency
                or row.get('securityType2', security_type) != security_type):
            return False
    return all(by_isin.get(key) and by_isin[key] == by_symbol.get(key) for key in ('exchCode', 'ticker'))


def _personal_key() -> str:
    """Only a path may be inherited by desktop helpers. Read after route admission."""
    location = os.environ.get('PORTFOLIO_OPENFIGI_KEY_FILE')
    if not location:
        return ''
    try:
        path = Path(location)
        if (not path.is_absolute() or path.as_posix().startswith('//')
                or path.is_symlink() or not path.is_file()):
            raise ValueError
        with path.open('rb') as stream:
            data = stream.read(259)
        if match := re.fullmatch(rb'([!-~]{1,256})(?:\r?\n)?', data):
            return match[1].decode('ascii')
    except (OSError, ValueError):
        pass
    raise Unavailable(Failure.UNSUPPORTED)


def _post(url, jobs):
    headers = {'Accept': 'application/json'}
    if url != _MAPPING:
        raise Unavailable(Failure.UNSUPPORTED)
    # Never include a key in a URL, cache key, result, exception or log.
    if key := _personal_key():
        headers['X-OPENFIGI-APIKEY'] = key
    return get_bytes(url, hosts={'api.openfigi.com'}, json_body=jobs, headers=headers,
                     limit=1_048_576, timeout=10, redirects=False)


def listing_evidence(isin, ticker, mic, currency, *, security_type, registry=None) -> Result[bool]:
    """Verify an explicit native listing hypothesis if the route qualifies.

    An unavailable provider and a completed negative check are distinct.
    No search or reverse-ISIN result can be inferred from this check.
    """
    registry = registry or Feeds(current_market().gateway)
    key = (isin, ticker, mic, currency, security_type)
    def load():
        return verify_listing(isin, ticker, mic, currency, security_type=security_type, post=_post)
    return registry.read(Capability.IDENTIFIERS, 'verify', key, 'Native listing identity',
                         {OPENFIGI: load}, validate=lambda verified: Coverage(currency=currency, complete=verified),
                         ttl=3600, retry=False, size=lambda _: 128)
