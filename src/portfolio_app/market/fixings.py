"""Dated ECB reference fixings, expressed as foreign units per EUR.

The ECB file is public. Holdings, transaction amounts, the event calendar and
the local selection of observations are never part of a bulk request.
"""
from concurrent.futures import Future
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from functools import partial
from hashlib import sha256
from io import BytesIO
import os
import re
from threading import Lock
from xml.etree import ElementTree as ET

from portfolio_app.market import datahub, fixing_mirrors, nbb
from portfolio_app.market.acquisition import (
    Attempt, Capability, Coverage, Failure, Provenance, Result, Unavailable, refresh_requested,
)
from portfolio_app.market.feeds import (
    BUNDESBANK, BUNDESBANK_BASKET, DATAHUB_ECB, ECB_EXR, ECB_XML, FRANKFURTER, FRANKFURTER_BASKET,
    NBB_STAT, Feeds, public_feeds,
)
from portfolio_app.market.fixing_book import FixingBook, compact
from portfolio_app.market.fixing_mirrors import bundesbank, frankfurter
from portfolio_app.market.official_feeds import _day, ecb_exr, fixing_units
from portfolio_app.market.rate_evidence import can_correct, can_supersede, check_rates
from portfolio_app.market.target_calendar import FRANKFURT, fixing_expected, fixing_latest, fixing_release, target_day
from portfolio_app.market.transport import get_bytes
from portfolio_app.portfolio.holdings import DataError

_XML = 'https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.xml'
_BASIS = 'ECB daily reference, foreign units per EUR'
_TTL = 3600.
# The current mirrors and the ECB's own historical delivery cover different
# series. A retired currency never gains a new fixing through a lookback.
_EXR_CODES = frozenset('AUD BRL CAD CHF CNY CZK DKK GBP HKD HUF IDR ILS INR ISK JPY KRW '
                       'MXN MYR NOK NZD PHP PLN RON SEK SGD THB TRY USD ZAR'.split())
_FIRST = date(2017, 12, 25)
_CLOSED_THROUGH = {'BGN': 2025, 'HRK': 2022, 'RUB': 2021}
_PARTIAL_EXR = {
    ('ISK', 2018): (date(2018, 2, 1), date.max),
    ('RUB', 2022): (date.min, date(2022, 3, 1)),
}


def _historical_exr(currency: str, year: int, days: frozenset[date]) -> bool:
    if 2018 <= year <= _CLOSED_THROUGH.get(currency, 0):
        return True
    # Both boundary years have gaps. Require an explicit, wholly covered
    # event set and let the normal publication checks verify each due fixing.
    bounds = _PARTIAL_EXR.get((currency, year))
    return bool(days and bounds and bounds[0] <= min(days) and max(days) <= bounds[1])


def _exr_window(currency, first, last):
    """Keep approved lookbacks but never confirm a suspended effective date."""
    low, high = _PARTIAL_EXR.get((currency, last.year), (first, last))
    return max(first, low), min(last, high)


class FixingBatch(Feeds):
    """Keep one publication result per delivery during a single tax action.

    Every listing still runs Feeds.select with its own currency and event dates.
    Keep the original result, including retrieval time and any failure, only
    until the last job releases this reader. A suspended batch must still
    respect the delivery's lifetime when work resumes.
    """
    def __init__(self):
        registry = public_feeds()
        super().__init__(registry.gateway, registry.policies)
        self._documents = {}
        self._overruns = {}
        self._lock = Lock()

    def _expired(self, pending, ttl):
        if not pending.done() or pending.exception():
            return False
        answer = pending.result()
        if answer.source is None:
            # A caller that only ran out of time waiting did not establish
            # a delivery failure. Let the next listing try to join again.
            return bool(answer.failures) and all(f.suppressed and f.reason == Failure.BUDGET
                                                 for f in answer.failures)
        return (answer.receipt is None or
                answer.receipt.age(self.gateway.clock(), self.gateway.now()) >= ttl)

    def read(self, capability, variant, key, basis, loaders, *, pin='', timeout=24., ttl, **options):
        if capability != Capability.FIXING or not pin:
            raise ValueError('Expected a pinned fixing publication.')
        identity = variant, key, basis, pin
        # A delivery that overran this action's deadline has no process-wide
        # cooldown. Share it here without letting an ordinary warm hit satisfy
        # a queued sibling upgraded to a forced refresh.
        live = pin == NBB_STAT.id or refresh_requested()
        # NBB.Stat requests no storage. Share parsed observations only while
        # computing this action. The gateway still receives a zero lifetime.
        lifetime = 60. if pin == NBB_STAT.id else ttl
        pending = existing = None
        with self._lock:
            if live:
                existing = self._documents.get(identity)
                if existing is None or self._expired(existing, lifetime):
                    existing = None
                    self._documents[identity] = pending = Future()
            elif identity in self._overruns:
                existing = self._documents.get(identity)
                if existing is None or existing.done():
                    return self._overruns[identity].reused()
        if existing is not None:
            try:
                answer = existing.result(timeout)
                if self._expired(existing, lifetime):
                    return Result(failures=(Attempt(pin, Failure.BUDGET, True),))
                return answer.reused()
            except TimeoutError:
                return Result(failures=(Attempt(pin, Failure.BUDGET, True),))
        try:
            result = super().read(capability, variant, key, basis, loaders, pin=pin, timeout=timeout, ttl=ttl, **options)
        except BaseException as exc:
            if pending is not None:
                pending.set_exception(exc)
            raise
        with self._lock:
            if result.source is not None:
                self._overruns.pop(identity, None)
            elif (live or identity not in self._documents) and any(
                    f.reason == Failure.BUDGET and not f.suppressed for f in result.failures):
                self._overruns[identity] = result
        if pending is not None:
            pending.set_result(result)
        return result


def _xml_days(payload):
    """Reject duplicate observations, silent unit changes and invalid cells."""
    seen = set()
    codes = {}
    today = date.today()
    for _, node in ET.iterparse(BytesIO(payload)):
        if 'time' not in node.attrib:
            continue
        stamp = node.attrib['time']
        if stamp in seen or not date(1999, 1, 4) <= _day(stamp) <= today:
            raise DataError('Invalid or duplicate ECB fixing date.')
        values = {}
        for child in node:
            raw = child.get('currency', '')
            # Every daily row repeats the same alphabet. Validate each
            # distinct token once, while still checking every rate and pair.
            if (code := codes.get(raw)) is None:
                if not re.fullmatch('[A-Z]{3}', raw) or raw == 'EUR':
                    raise DataError('Invalid or duplicate ECB reference rate.')
                codes[raw] = code = raw
            rate = fixing_units(child.get('rate'))
            if code in values:
                raise DataError('Invalid or duplicate ECB reference rate.')
            values[code] = rate
        if not values:
            raise DataError('Empty ECB reference day.')
        seen.add(stamp)
        node.clear()
        yield stamp, values
    if not seen:
        raise DataError('Missing ECB reference rates.')


def parse_ecb(payload):
    return dict(_xml_days(payload))


def _bulk_xml():
    raw = get_bytes(_XML, hosts={'www.ecb.europa.eu'}, limit=16 * 1024**2, timeout=20, redirects=False)
    return FixingBook.from_days(_xml_days(raw))


def can_correct_fixing(prior, current):
    return can_correct(prior, current, ECB_XML)


def _identity(rate: Decimal) -> bytes:
    """Keep only an equality check outside the originating calculation.

    All rates are positive. Remove insignificant zeros without rounding to
    the active Decimal context or expanding an exponent into a long string.
    """
    _, digits, exponent = rate.as_tuple()
    significant = bytes(digits).rstrip(b'\x00')
    return sha256(significant + b':' + str(exponent + len(digits)).encode('ascii')).digest()


@dataclass(frozen=True)
class SavedFixings:
    """Local comparison only. Never cache or transmit a consumer's event dates."""
    source: Provenance
    uses: tuple[tuple[str, str, Decimal], ...]  # Event, actual fixing date, units per EUR.

    def check(self, source, rates, *, full_file):
        if not can_supersede(self.source, source):
            raise Unavailable(Failure.CONFLICT)
        through = max(self.source.coverage.last, max(stamp for _, stamp, _ in self.uses))
        if full_file and (not rates or max(rates) < through):
            raise Unavailable(Failure.INCOMPLETE)
        revisable = can_correct_fixing(self.source, source)
        for event, stamp, original in self.uses:
            if full_file and stamp not in rates:
                raise Unavailable(Failure.INCOMPLETE)
            if revisable:
                continue
            if stamp in rates and rates[stamp] != original:
                raise Unavailable(Failure.CONFLICT)
            # A new trailing publication is legitimate. Inserting a date
            # inside a previously covered lookback would revise the choice.
            first = date.fromisoformat(stamp)
            for offset in range(1, 8):
                day = (first + timedelta(days=offset)).isoformat()
                if day > min(event, through):
                    break
                if day in rates:
                    raise Unavailable(Failure.CONFLICT)


def _selection(gateway, currency, first, last, days, saved, *, alternate, compare=None):
    """Compare exact decimals before applying the seven-day lookback.

    A partial delivery is evidence for the rows it did supply. Never take
    its prices to fill another file, or silently move to an older fixing.
    """
    intervals = [tuple((day - timedelta(days=i)).isoformat() for i in range(8)) for day in days]
    partials = []

    def check(source, known, current):
        if any(rate != current[stamp] for stamp, rate in known.items() if stamp in current):
            raise Unavailable(Failure.CONFLICT)
        through = max(known)
        for window in intervals:
            prior = next((stamp for stamp in window if stamp in known), None)
            if not prior:
                continue
            # Every delivery establishes a lower bound for the effective
            # date, even before the deadline. Only XML can establish gaps.
            if source != ECB_XML:
                latest = next(stamp for stamp in window if stamp in current)
                if latest < prior:
                    raise Unavailable(Failure.INCOMPLETE)
                continue
            if prior not in current:
                raise Unavailable(Failure.INCOMPLETE)
            if any(prior < stamp <= through and stamp in current for stamp in window):
                raise Unavailable(Failure.CONFLICT)

    def checked(source, document, current, now):
        if saved:
            # Check even partial responses before allowing them to restrict
            # another delivery. Do not poison the shared public comparison.
            if saved.source.coverage.currency != currency:
                raise Unavailable(Failure.CONFLICT)
            saved.check(document.source, current, full_file=True)
        if not current or any(not any(day in current for day in window) for window in intervals):
            raise Unavailable(Failure.INCOMPLETE)
        for earlier, known in partials:
            check(earlier, known, current)

        # A mirror may be behind the original publication. A usable lookback
        # alone does not establish that it has the most recent due fixing.
        complete = all(day.isoformat() in current or fixing_expected(day, now).isoformat() in current
                       for day in days)
        if not complete and (source != ECB_XML or alternate):
            raise Unavailable(Failure.INCOMPLETE)
        coverage = Coverage(currency=currency, first=min(current), last=max(current), complete=complete)
        if compare:
            uses = []
            for window in intervals:
                stamp = next(day for day in window if day in current)
                uses.append((window[0], stamp, current[stamp]))
            compare(SavedFixings(replace(document.source, coverage=coverage), tuple(uses)))
        identities = {stamp: _identity(rate) for stamp, rate in current.items()}
        check_rates(gateway, Capability.FIXING, currency, identities, document.source, ECB_XML,
                    first=first.isoformat(), last=last.isoformat(), sequence=document.sequence,
                    confirms_gaps=source == ECB_XML)
        return {day: {currency: rate} for day, rate in current.items()}, coverage

    def select(source, document):
        now = gateway.now()
        latest = fixing_latest(document.source.as_of(now))
        current = {}
        opening, closing = _exr_window(currency, first, last) if source == ECB_EXR else (first, last)
        for offset in range((closing - opening).days + 1):
            day = opening + timedelta(days=offset)
            key = day.isoformat()
            if (rate := document.value.rate(key, currency)) is not None:
                if day > latest or day >= _FIRST and not target_day(day):
                    raise Unavailable(Failure.CONFLICT)
                current[key] = rate
        try:
            return checked(source, document, current, now)
        except Unavailable as exc:
            # Only well-dated rows reach this point. A later mirror cannot
            # hide an official revision by repeating the saved, older value.
            if current and exc.reason in (Failure.INCOMPLETE, Failure.CONFLICT):
                partials.append((source, current))
            raise

    return select


def dated_fixings(currency: str, year: int, today: date, required, *, feeds=None, pin='',
                  saved: SavedFixings | None = None, compare=None) -> Result[dict[str, dict[str, Decimal]]]:
    """One complete delivery per calculation, including the seven-day lookback."""
    start = date(year, 1, 1)
    first, last = start - timedelta(days=7), min(date(year, 12, 31), today)
    days = frozenset(_day(day) for day in required)
    if (not re.fullmatch('[A-Z]{3}', currency) or currency == 'EUR'
            or today > date.today() or last < start or any(not start <= d <= last for d in days)):
        raise DataError('Invalid ECB fixing request.')
    registry = feeds or public_feeds()
    now = registry.gateway.now().astimezone(FRANKFURT)
    after_release = today == now.date() and target_day(today) and now >= fixing_release(today)
    latest = (today, 'after release') if after_release else today
    edition = latest if year == today.year else today

    earlier = {}
    if after_release and year < today.year:
        def relevant(book, window=(first, last)):
            # A current-only file says nothing about a closed year. Once
            # there are observations for this year and currency, the newer
            # edition must pass the full selection and correction checks.
            opening, closing = window
            return any(book.rate((opening + timedelta(days=i)).isoformat(), currency) is not None
                       for i in range((closing - opening).days + 1))

        earlier = {source: (today, relevant) for source in (ECB_XML, DATAHUB_ECB)}
        earlier[ECB_EXR] = (today, partial(relevant, window=_exr_window(currency, first, last)))

    publications = {ECB_XML: (latest, _bulk_xml)}
    current_series = currency in _EXR_CODES and first >= _FIRST and (currency != 'ISK' or year >= 2019)
    if current_series or _historical_exr(currency, year, days):
        fetch = partial(get_bytes, hosts={'data-api.ecb.europa.eu'}, limit=32 * 1024**2, timeout=20, redirects=False)
        publications[ECB_EXR] = (latest, partial(ecb_exr, fetch))
    if current_series:
        if currency in nbb.CODES and os.environ.get('PORTFOLIO_NBB_NONCOMMERCIAL') == '1':
            fetch = partial(get_bytes, hosts={nbb.HOST}, headers={'Accept': nbb.ACCEPT},
                            limit=4 * 1024**2, timeout=16, redirects=False)
            publications[NBB_STAT] = ((first, last, edition), partial(nbb.annual, first, last, fetch))
        if os.environ.get('PORTFOLIO_DATAHUB_PERSONAL') == '1':
            fetch = partial(get_bytes, hosts={'datahub.io', 'r2.datahub.io'}, redirect_to=datahub.STORAGE,
                            limit=4 * 1024**2, timeout=16, inspect_headers=datahub.check_storage)
            publications[DATAHUB_ECB] = (latest, partial(datahub.exchange_rates, fetch))
        if currency in fixing_mirrors.BASKET:
            for route, loader, host, earliest in (
                (BUNDESBANK_BASKET, fixing_mirrors.bundesbank_basket, 'api.statistiken.bundesbank.de',
                 fixing_mirrors.BANK_START),
                (FRANKFURTER_BASKET, fixing_mirrors.frankfurter_basket, 'api.frankfurter.dev',
                 fixing_mirrors.MIRROR_START),
            ):
                if first >= earliest:
                    fetch = partial(get_bytes, hosts={host}, limit=1024**2, timeout=15, redirects=False)
                    publications[route] = ((first, last, edition), partial(loader, first, last, fetch))
    if currency in fixing_mirrors.SINGLE and first >= _FIRST:
        for route, loader, host in ((BUNDESBANK, bundesbank, 'api.statistiken.bundesbank.de'),
                                    (FRANKFURTER, frankfurter, 'api.frankfurter.dev')):
            # The request is part of the proof of origin. A redirect could
            # drop the central-bank selector and return blended rates.
            fetch = partial(get_bytes, hosts={host}, limit=128 * 1024, timeout=15, redirects=False)
            publications[route] = ((currency, first, last, edition), partial(loader, currency, first, last, fetch))
    policy = registry.policies.get((Capability.FIXING, 'EUR'))
    alternate = not pin and bool(policy and any(s != ECB_XML and s in publications for s in policy.active))
    return registry.select(
        Capability.FIXING, 'EUR', _BASIS,
        {route: (key, partial(compact, load)) for route, (key, load) in publications.items()}, pin=pin,
        select=_selection(registry.gateway, currency, first, last, days, saved, alternate=alternate, compare=compare),
        validate=FixingBook.coverage, ttl=_TTL, lifetimes={NBB_STAT: 0.}, prior_editions=earlier,
        size=lambda book: book.size, timeout=50)
