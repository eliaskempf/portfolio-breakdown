"""Public overnight estimates. A single anonymous table covers both sides and all products."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from html.parser import HTMLParser
import re
from threading import Lock
from time import monotonic
from urllib.request import Request, urlopen

from portfolio_app.derivatives.derivative_market import CATALOG, _known_product
from portfolio_app.derivatives.derivative_types import decimal
from portfolio_app.derivatives.futures_clock import business_date
from portfolio_app.portfolio.holdings import DataError

IBKR_URL = 'https://www.interactivebrokers.ie/en/trading/margin-futures-fops.php?ex=eu&hm=eu&pm=0&rgt=0&rsk=1&rst=040404040404040104'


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


def download_overnight():
    with urlopen(Request(IBKR_URL, headers={'User-Agent': 'Mozilla/5.0'}), timeout=8) as response:
        return parse_overnight(response.read(5_000_000).decode('utf-8'))


class PublicMargins:
    """One bounded, in-memory public snapshot. Never cache portfolio or account data here."""

    def __init__(self, fetch=download_overnight, clock=monotonic):
        self._fetch, self._clock = fetch, clock
        self._lock = Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='public-margin')
        self._task = self._last = None
        self._started = self._retry = 0
        self._failed = False

    def read(self, *, refresh=False):
        with self._lock:
            now = self._clock()
            if self._task is not None and self._task.done():
                try:
                    self._last = self._task.result()
                    self._failed = False
                except Exception:
                    self._failed = True
                self._task = None
                self._retry = now+300 if self._failed else self._started+3600
            if self._task is None and (refresh or now >= self._retry):
                self._started = now
                self._task = self._pool.submit(self._fetch)
            return self._last, self._task is not None, self._failed


public_margins = PublicMargins()
