"""DataHub Core's compilation of ECB foreign currency units per euro.

This service and Agent Data Hub are separate providers. Use the documented
dataset link for every request. Its storage identity is a check on the
response route, never an alternative entry point.
"""
import csv
from datetime import date
from decimal import Decimal
from io import BytesIO, TextIOWrapper
import re

from portfolio_app.market.acquisition import Failure, Unavailable
from portfolio_app.market.fixing_book import FixingBook
from portfolio_app.market.official_feeds import Fetch, _day
from portfolio_app.portfolio.holdings import DataError

URL = 'https://datahub.io/core/euro-exchange-rates/_r/-/data/daily.csv'
STORAGE = 'https://r2.datahub.io/cmy4sk08b0038l60881g0rly0/main/raw/data/daily.csv'
_CODES = ('USD JPY BGN CYP CZK DKK EEK GBP HUF LTL LVL MTL PLN ROL RON SEK SIT SKK CHF ISK NOK '
          'HRK RUB TRL TRY AUD BRL CAD CNY HKD IDR ILS INR KRW MXN MYR NZD PHP SGD THB ZAR').split()
_NUMBER = re.compile(r'[0-9]{1,9}(?:\.[0-9]{1,9})?')


def check_storage(headers):
    """The ordinary feed cache requires reusable public data."""
    if any(key.lower() == 'cache-control' and 'no-store' in value.lower() for key, value in headers.items()):
        raise Unavailable(Failure.UNSUPPORTED)


def _days(payload: bytes):
    previous = None
    today = date.today()
    with TextIOWrapper(BytesIO(payload), encoding='ascii', newline='') as stream:
        rows = csv.reader(stream, strict=True)
        if next(rows, []) != ['date', *_CODES]:
            raise DataError('Unknown DataHub ECB exchange-rate columns.')
        for row in rows:
            if len(row) != 1 + len(_CODES):
                raise DataError('Incomplete DataHub exchange-rate row.')
            day = _day(row[0])
            if (previous is None and day != date(1999, 1, 4)
                    or previous is not None and day <= previous or day > today):
                raise DataError('Unexpected DataHub exchange-rate date.')
            previous = day
            values = {}
            for code, cell in zip(_CODES, row[1:], strict=True):
                if not cell:
                    continue
                if not _NUMBER.fullmatch(cell) or (rate := Decimal(cell)) <= 0:
                    raise DataError('Invalid DataHub exchange rate.')
                values[code] = rate
            if not values:
                raise DataError('Empty DataHub exchange-rate row.')
            yield row[0], values
    if previous is None:
        raise DataError('Missing DataHub exchange rates.')


def exchange_rates(fetch: Fetch) -> FixingBook:
    return FixingBook.from_days(_days(fetch(URL)))
