"""Candidate spot adapters. The caller supplies transport and records provenance."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
import re

from portfolio_app.market.prices import Quote, parse_time
from portfolio_app.market.provider_json import decode_json
from portfolio_app.portfolio.physical_assets import METALS

Fetch = Callable[[str], bytes]
_SYMBOLS = frozenset(metal.symbol for metal in METALS.values())
# Conservative qualification windows. A delayed observation keeps its source time.
_MAX_LIVE_AGE = timedelta(minutes=2)
_DELAY = timedelta(minutes=15)
_MAX_DELAYED_AGE = _DELAY + timedelta(minutes=5)


def _request(url: str, fetch: Fetch, now: datetime) -> dict:
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError('Expected an aware reference time.')
    payload = fetch(url)
    if not isinstance(payload, bytes) or len(payload) > 65_536:
        raise ValueError('Invalid spot response size.')
    data = decode_json(payload)
    if not isinstance(data, dict) or 'error' in data:
        raise ValueError('Invalid spot response.')
    return data


def _price(value: object) -> float:
    if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', str(value)):
        raise ValueError('Invalid spot price.')
    return float(value)


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError('Missing spot timestamp.')
    return parse_time(value)


def metalcharts_quote(symbol: str, *, fetch: Fetch, now: datetime) -> Quote:
    """The keyless endpoint is gold only, in USD per troy ounce."""
    if symbol != 'XAU':
        raise ValueError('MetalCharts keyless quotes only cover XAU.')
    data = _request('https://api.metalcharts.org/v1/gold', fetch, now)
    if (data.get('symbol') != symbol or data.get('currency') != 'USD'
            or data.get('unit') != 'toz' or data.get('stale') is not False):
        raise ValueError('Invalid or stale MetalCharts quote.')
    observed = _timestamp(data.get('timestamp'))
    if not timedelta(0) <= now.astimezone(UTC) - observed <= _MAX_LIVE_AGE:
        raise ValueError('MetalCharts timestamp outside the live window.')
    return Quote(_price(data.get('price')), 'USD', observed)


def goldprice_quote(symbol: str, *, fetch: Fetch, now: datetime) -> Quote:
    """Read one delayed USD spot observation from the shared four-metal payload."""
    if not isinstance(symbol, str) or symbol not in _SYMBOLS:
        raise ValueError('Unsupported precious metal.')
    data = _request('https://api.goldprice.dev/v1/prices?include=sources', fetch, now)
    rows = data.get('symbols')
    if (data.get('delayed_minutes') != 15 or not isinstance(rows, list)
            or not all(isinstance(row, dict) for row in rows)):
        raise ValueError('Invalid Goldprice feed or delay.')
    matches = [row for row in rows if row.get('symbol') == symbol
               and row.get('quote_currency') == 'USD' and row.get('contract_type') == 'spot']
    if len(matches) != 1:
        raise ValueError('Expected one matching Goldprice spot quote.')
    row = matches[0]
    sources = row.get('sources')
    if not isinstance(sources, list) or len(sources) != 1 or not isinstance(sources[0], dict):
        raise ValueError('Expected one Goldprice price source.')
    source = sources[0]
    if not isinstance(source.get('source'), str) or not source['source'].strip():
        raise ValueError('Missing Goldprice source identifier.')
    price = _price(row.get('price'))
    if (any(item.get('unit') != 'troy_ounce' or item.get('is_stale') is not False for item in (row, source))
            or _price(source.get('price')) != price):
        raise ValueError('Stale or inconsistent Goldprice evidence.')
    observed = _timestamp(source.get('source_timestamp'))
    fetched = _timestamp(source.get('fetched_at'))
    computed = _timestamp(row.get('computed_at'))
    current = now.astimezone(UTC)
    if not current - _MAX_DELAYED_AGE <= observed <= fetched <= computed <= current - _DELAY:
        raise ValueError('Goldprice timestamps inconsistent with the delayed feed.')
    return Quote(price, 'USD', observed)
