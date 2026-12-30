"""Dated ECB reference fixings, expressed as foreign units per EUR.

The ECB file is public. Holdings, transaction amounts, the event calendar and
the local selection of observations are never part of a bulk request.
"""
from concurrent.futures import Future
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import partial
from io import BytesIO
import re
from threading import Lock
from xml.etree import ElementTree as ET

from portfolio_app.market.acquisition import Attempt, Capability, Coverage, Failure, Request, Result, Unavailable
from portfolio_app.market.feeds import (
    BUNDESBANK, ECB_EXR, ECB_XML, FRANKFURTER, Feeds, public_feeds,
)
from portfolio_app.market.fixing_mirrors import bundesbank, frankfurter
from portfolio_app.market.official_feeds import _day, _decimal, ecb_exr
from portfolio_app.market.transport import get_bytes
from portfolio_app.portfolio.holdings import DataError

_XML = 'https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.xml'
_BASIS = 'ECB daily reference, foreign units per EUR'
# Date windows of verified equivalence to the XML delivery. No aliasing of
# redenominated series, or use of extra EXR observations outside this set.
_EXR_CODES = frozenset('AUD BGN BRL CAD CHF CNY CZK DKK GBP HKD HRK HUF IDR ILS INR ISK JPY KRW '
                       'MXN MYR NOK NZD PHP PLN RON RUB SEK SGD THB TRY USD ZAR'.split())
_FIRST = date(2017, 12, 25)
_END = {'RUB': date(2022, 3, 1), 'HRK': date(2022, 12, 30), 'BGN': date(2025, 12, 31)}


class FixingBatch(Feeds):
    """Keep one publication result per delivery during an explicit refresh.

    Every listing still runs Feeds.select with its own currency and event dates.
    Keep the original result, including retrieval time and any failure, only
    until the last job in the batch releases this reader.
    """
    def __init__(self):
        registry = public_feeds()
        super().__init__(registry.gateway, registry.policies)
        self._documents = {}
        self._lock = Lock()

    def read(self, capability, variant, key, basis, loaders, *, pin='', timeout=24., **options):
        if capability != Capability.FIXING or not pin:
            raise ValueError('Expected a pinned fixing publication.')
        identity = variant, key, basis, pin
        with self._lock:
            existing = self._documents.get(identity)
            if existing is None:
                self._documents[identity] = pending = Future()
        if existing is not None:
            try:
                return replace(existing.result(timeout), cached=True)
            except TimeoutError:
                return Result(failures=(Attempt(pin, Failure.BUDGET, True),))
        try:
            result = super().read(capability, variant, key, basis, loaders, pin=pin, timeout=timeout, **options)
        except BaseException as exc:
            pending.set_exception(exc)
            raise
        pending.set_result(result)
        return result


def parse_ecb(payload):
    """Reject duplicate observations, silent unit changes and invalid cells."""
    result = {}
    codes = {}
    today = date.today()
    for _, node in ET.iterparse(BytesIO(payload)):
        if 'time' not in node.attrib:
            continue
        stamp = node.attrib['time']
        if stamp in result or not date(1999, 1, 4) <= _day(stamp) <= today:
            raise DataError('Invalid or duplicate ECB fixing date.')
        values = {}
        for child in node:
            raw = child.get('currency', '')
            code = codes.setdefault(raw, raw)
            rate = _decimal(child.get('rate'))
            if not re.fullmatch('[A-Z]{3}', code) or code == 'EUR' or code in values or rate <= 0:
                raise DataError('Invalid or duplicate ECB reference rate.')
            values[code] = rate
        if not values:
            raise DataError('Empty ECB reference day.')
        result[stamp] = values
        node.clear()
    if not result:
        raise DataError('Missing ECB reference rates.')
    return result


def _bulk_xml():
    return parse_ecb(get_bytes(_XML, hosts={'www.ecb.europa.eu'}, limit=16 * 1024**2, timeout=20, redirects=False))


def _coverage(book):
    if not book:
        raise Unavailable(Failure.MISSING)
    return Coverage(first=min(book), last=max(book))


def _size(book):
    # Bound the nested dictionaries and Decimal cells, including currency keys.
    return 256 + sum(320 + 220 * len(row) for row in book.values())


def _selection(gateway, currency, first, last, days):
    """Compare exact decimals before applying the seven-day lookback.

    A partial primary is evidence for rows it did supply. Never take its
    prices to fill an alternate file, or silently move to an older fixing.
    """
    year = last.year
    intervals = [tuple((day - timedelta(days=i)).isoformat() for i in range(8)) for day in days]
    partials = []

    def check(known, current, *, correction=False):
        for window in intervals:
            prior = next((stamp for stamp in window if stamp in known), None)
            if prior and prior not in current:
                raise Unavailable(Failure.INCOMPLETE)
        changed = any(rate != current[stamp] for stamp, rate in known.items() if stamp in current)
        if changed and not correction:
            raise Unavailable(Failure.CONFLICT)
        return changed

    def select(source, document):
        current = {}
        for offset in range((last - first).days + 1):
            key = (first + timedelta(days=offset)).isoformat()
            if (rate := document.value.get(key, {}).get(currency)) is not None:
                current[key] = rate
        if not current or any(not any(day in current for day in window) for window in intervals):
            if current:
                partials.append(current)
            raise Unavailable(Failure.INCOMPLETE)
        for known in partials:
            check(known, current)

        def compare(route, _rows, key, saved):
            if key[:2] != (currency, year):
                return False
            known = dict(saved.value)
            if any(day <= str(last) and day not in current for day in known):
                raise Unavailable(Failure.INCOMPLETE)
            earlier = saved.source
            current_at = datetime.fromisoformat(document.source.started or document.source.retrieved)
            prior_at = datetime.fromisoformat(earlier.started or earlier.retrieved)
            return check(known, current, correction=route == ECB_XML and current_at >= prior_at)

        gateway.check_projection(Request(Capability.FIXING, (currency, year, last), _BASIS), source, document.source,
                                 tuple(current.items()), compare=compare, size=384 + len(current) * 256)
        return ({day: {currency: rate} for day, rate in current.items()},
                Coverage(currency=currency, first=min(current), last=max(current)))

    return select


def dated_fixings(currency: str, year: int, today: date, required, *, feeds=None, pin='') -> Result[dict[str, dict[str, Decimal]]]:
    """One complete delivery per calculation, including the seven-day lookback."""
    start = date(year, 1, 1)
    first, last = start - timedelta(days=7), min(date(year, 12, 31), today)
    days = frozenset(_day(day) for day in required)
    if (not re.fullmatch('[A-Z]{3}', currency) or currency == 'EUR'
            or today > date.today() or last < start or any(not start <= d <= last for d in days)):
        raise DataError('Invalid ECB fixing request.')
    publications = {ECB_XML: (today, _bulk_xml)}
    if (currency in _EXR_CODES and first >= _FIRST and last <= _END.get(currency, last)
            and (currency != 'ISK' or first >= date(2018, 2, 1))):
        fetch = partial(get_bytes, hosts={'data-api.ecb.europa.eu'}, limit=32 * 1024**2, timeout=20, redirects=False)
        publications[ECB_EXR] = (today, partial(ecb_exr, fetch))
    if currency in {'USD', 'GBP', 'JPY', 'CHF'}:
        for route, loader, host in ((BUNDESBANK, bundesbank, 'api.statistiken.bundesbank.de'),
                                    (FRANKFURTER, frankfurter, 'api.frankfurter.dev')):
            # The request is part of the proof of origin. A redirect could
            # drop the central-bank selector and return blended rates.
            fetch = partial(get_bytes, hosts={host}, limit=128 * 1024, timeout=15, redirects=False)
            publications[route] = ((currency, first, last, today), partial(loader, currency, first, last, fetch))
    registry = feeds or public_feeds()
    return registry.select(
        Capability.FIXING, 'EUR', _BASIS, publications, pin=pin,
        select=_selection(registry.gateway, currency, first, last, days),
        validate=_coverage, ttl=3600, size=_size, timeout=50)
