"""Public overnight estimates. A single anonymous table covers both sides and all products."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from html.parser import HTMLParser
import re
from threading import Lock
from time import monotonic

from portfolio_app.derivatives.derivative_market import CATALOG, _known_product
from portfolio_app.derivatives.derivative_types import decimal
from portfolio_app.derivatives.futures_clock import business_date
from portfolio_app.market.acquisition import Capability, Coverage
from portfolio_app.market.feeds import IBKR_TABLE, public_feeds
from portfolio_app.market.transport import get_bytes
from portfolio_app.portfolio.holdings import DataError

IBKR_URL = 'https://www.interactivebrokers.ie/en/trading/margin-futures-fops.php?ex=eu&hm=eu&pm=0&rgt=0&rsk=1&rst=040404040404040104'
_PUBLIC_TTL = 3600


class TableRows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.row, self.cell = [], [], None

    def handle_starttag(self, tag, attrs):
        if tag == 'tr':
            self.row = []
        if tag in ('td', 'th'):
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self.cell is not None:
            self.row.append(' '.join(' '.join(self.cell).split()))
            self.cell = None
        if tag == 'tr' and self.row:
            self.rows.append(self.row)
            self.row = []


@dataclass(frozen=True)
class Margins:
    initial: Decimal
    maintenance: Decimal


@dataclass(frozen=True)
class Overnight:
    observed: datetime
    rates: dict[tuple[str, int], Margins]

    def lookup(self, contract, quantity):
        if not quantity or (contract.last_trade_date or contract.expiry) < business_date(self.observed).isoformat():
            return None
        try:
            product = _known_product(contract)
        except DataError:
            return None
        return self.rates.get((product.product, 1 if quantity > 0 else -1))


def maintenance_total(positions, book) -> Decimal | None:
    """Standalone overnight requirements in one settlement currency, without offsets."""
    total = Decimal(0)
    for position in positions:
        if not position.quantity:
            continue
        pair = book.lookup(position.contract, position.quantity) if book else None
        if pair is None:
            return None
        total += abs(position.quantity) * pair.maintenance
    return total


def _amount(value):
    if not re.fullmatch(r'(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?', value):
        raise ValueError
    return decimal(value.replace(',', ''))


def parse_overnight(html, *, observed=None):
    """Match the exchange, trading class, currency and header for each row."""
    table = TableRows()
    table.feed(html)
    valid = False
    seen = set()
    rates = {}
    for row in table.rows:
        if row[0].startswith('Exchange'):
            valid = (row[0] in ('Exchange', 'Exchange EUREX') and len(row) == 12
                     and row[3] == 'Trading Class'
                     and row[6:9] == ['Overnight Initial', 'Overnight Maintenance', 'Currency']
                     and row[10:] == ['Short Overnight Initial', 'Short Overnight Maintenance'])
            continue
        if not valid or len(row) != 12 or row[0] != 'EUREX':
            continue
        code = row[3]
        if code not in CATALOG or row[8] != CATALOG[code].currency:
            continue
        for sign, index in ((1, 6), (-1, 10)):
            key = code, sign
            if key in seen:
                rates.pop(key, None)
                continue
            seen.add(key)
            try:
                pair = Margins(_amount(row[index]), _amount(row[index + 1]))
            except (ValueError, DataError):
                continue
            if 0 < pair.maintenance <= pair.initial:
                rates[key] = pair
    if not rates:
        raise DataError('Could not verify the IBKR overnight margin table.')
    return Overnight(observed or datetime.now(timezone.utc), rates)


def _read_table():
    html = get_bytes(IBKR_URL, hosts={'www.interactivebrokers.ie'}, limit=5_000_000, timeout=8,
                     headers={'User-Agent': 'Mozilla/5.0'}, redirects=False)
    return parse_overnight(html.decode('utf-8'))


def _copy_book(book):
    return replace(book, rates=book.rates.copy())


def _public_table(refresh):
    result = public_feeds().read(
        Capability.MARGIN, 'IBKR', 'EUREX', 'overnight per contract by direction',
        {IBKR_TABLE: _read_table}, validate=lambda book: Coverage(observed=book.observed.isoformat()),
        ttl=_PUBLIC_TTL, timeout=8, refresh=refresh, copy=_copy_book, size=lambda book: 256 + 640 * len(book.rates))
    if result.value is None or result.stale:
        raise DataError('Could not verify the IBKR overnight margin table.')
    return result.value


class PublicMargins:
    """One bounded, in-memory public snapshot. Never cache portfolio or account data here."""

    def __init__(self, fetch=None, clock=monotonic):
        self._fetch, self._clock = fetch, clock
        self._lock = Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='public-margin')
        self._task = self._last = None
        self._retry = 0
        self._failed = False

    def download(self, *, refresh=False):
        """Publish the same dated snapshot to studies and to the nonblocking views."""
        try:
            book = self._fetch() if self._fetch else _public_table(refresh)
            age = (datetime.now(timezone.utc) - book.observed).total_seconds()
            if not 0 <= age < _PUBLIC_TTL:
                raise DataError('The public margin table is outside its freshness window.')
        except Exception:
            with self._lock:
                self._failed = True
                self._retry = self._clock() + 300
            raise
        with self._lock:
            if self._last is not None and not self._last.rates.keys() <= book.rates.keys():
                # The synchronous caller must see which directions are missing.
                # Keep the prior complete estimate separately for stale display.
                self._failed = True
                self._retry = self._clock() + 300
                return book
            self._last = _copy_book(book)
            self._failed = False
            # A hit in the shared feed must not restart the one-hour lifetime.
            self._retry = self._clock() + _PUBLIC_TTL - age
        return book

    def read(self, *, refresh=False):
        with self._lock:
            now = self._clock()
            # A suspended laptop can advance only the wall clock. Do not
            # display an estimate from the future or defeat a failed retry.
            age = (datetime.now(timezone.utc) - self._last.observed).total_seconds() if self._last else 0
            expired = not 0 <= age < _PUBLIC_TTL
            if self._task is not None and self._task.done():
                self._task = None
            if self._task is None and (refresh or now >= self._retry or expired and not self._failed):
                # A partial table may still be in the gateway's one-hour cache.
                self._task = self._pool.submit(self.download, refresh=refresh or self._failed or expired)
            visible = _copy_book(self._last) if self._last and age >= 0 else None
            return visible, self._task is not None, self._failed or expired


public_margins = PublicMargins()


def download_overnight(*, refresh=False):
    """Read the public table synchronously for a dated reference snapshot."""
    return public_margins.download(refresh=refresh)
