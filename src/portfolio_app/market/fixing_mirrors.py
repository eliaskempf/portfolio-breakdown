"""Single-currency mirrors of the ECB daily reference rate, foreign units per EUR.

Both mirrors depend on the ECB publication. Callers own transport, admission,
and coverage checks for the specific dates needed by the calculation.
"""
import csv
from datetime import date
from decimal import Decimal
from io import BytesIO, TextIOWrapper
import re
from urllib.parse import urlencode

from portfolio_app.market.official_feeds import Fetch, _day, _decimal
from portfolio_app.market.provider_json import decode_json
from portfolio_app.portfolio.holdings import DataError


_CURRENCIES = ('USD', 'GBP', 'CHF', 'JPY')


def _check_request(currency, start, end):
    if currency not in _CURRENCIES:
        raise DataError('Unsupported ECB mirror currency.')
    if type(start) is not date or type(end) is not date or not date(1999, 1, 4) <= start <= end <= date.today():
        raise DataError('Invalid ECB mirror date range.')


def _fixings(currency, start, end, rows, *, leading=False):
    rates, seen = {}, set()
    clipped = False
    for stamp, value in rows:
        day = _day(stamp)
        # Frankfurter v2 includes one earlier publication if the first
        # requested day was closed. Never count that row as in-range evidence.
        if (leading and not seen and 0 < (start - day).days <= 7
                and value is not None and _decimal(value) > 0):
            clipped = True
            seen.add(stamp)
            continue
        if not start <= day <= end or stamp in seen or clipped and day == start:
            raise DataError('Duplicate or out-of-range ECB fixing.')
        seen.add(stamp)
        if value is None:
            continue
        rate = _decimal(value)
        if rate <= 0:
            raise DataError('Invalid ECB fixing.')
        rates[stamp] = {currency: rate}
    if not rates:
        raise DataError('No published ECB fixings in the requested period.')
    return rates


def _bank_rows(payload, currency, series):
    metadata = {'Einheit': currency, 'Dimension': 'Eins', 'Format der Zeitangabe': 'P1D'}
    started = False
    with TextIOWrapper(BytesIO(payload), encoding='utf-8-sig', newline='') as stream:
        rows = csv.reader(stream, delimiter=';', strict=True)
        if next(rows, []) != ['', series, series + '_FLAGS']:
            raise DataError('Unexpected Bundesbank series.')
        for row in rows:
            if not row:
                continue
            if len(row) != 3:
                raise DataError('Incomplete Bundesbank row.')
            stamp, value, flag = (field.strip() for field in row)
            if not started and not stamp[:1].isdigit():
                if stamp in metadata and value != metadata[stamp]:
                    raise DataError('Unexpected Bundesbank unit or frequency.')
                if (value.startswith('BBEX3.') or value in ('.', '...')
                        or stamp != 'Dezimalstellen' and re.fullmatch(r'[0-9]+(?:,[0-9]+)?', value)):
                    raise DataError('Missing Bundesbank date.')
                continue
            started = True
            # Missing cells can carry a reason. A flag on a numeric rate
            # needs independent review before that value can be used.
            if value in ('.', '...'):
                yield stamp, None
            elif flag or not re.fullmatch(r'[0-9]+(?:,[0-9]+)?', value):
                raise DataError('Invalid or flagged Bundesbank fixing.')
            else:
                yield stamp, value.replace(',', '.')


def bundesbank(currency: str, start: date, end: date, fetch: Fetch) -> dict[str, dict[str, Decimal]]:
    """Read the specific Bundesbank daily ECB series in German CSV format."""
    _check_request(currency, start, end)
    key = f'D.{currency}.EUR.BB.AC.000'
    query = urlencode({'startPeriod': start, 'endPeriod': end, 'format': 'csv'})
    payload = fetch(f'https://api.statistiken.bundesbank.de/rest/data/BBEX3/{key}?{query}')
    try:
        return _fixings(currency, start, end, _bank_rows(payload, currency, 'BBEX3.' + key))
    except (UnicodeError, csv.Error):
        raise DataError('Unreadable Bundesbank CSV.') from None


def frankfurter(currency: str, start: date, end: date, fetch: Fetch) -> dict[str, dict[str, Decimal]]:
    """Pin the Frankfurter v2 series to the ECB. The default blends providers."""
    _check_request(currency, start, end)
    query = urlencode({'providers': 'ecb', 'base': 'eur', 'quotes': currency.lower(), 'from': start, 'to': end})
    payload = fetch(f'https://api.frankfurter.dev/v2/rates?{query}')
    try:
        doc = decode_json(payload, parse_float=Decimal)
    except ValueError:
        raise DataError('Unreadable Frankfurter response.') from None
    if not isinstance(doc, list):
        raise DataError('Expected Frankfurter daily fixings.')

    def rows():
        for row in doc:
            if (not isinstance(row, dict) or set(row) != {'base', 'quote', 'date', 'rate'}
                    or row['base'] != 'EUR' or row['quote'] != currency
                    or type(row['rate']) not in (int, Decimal)):
                raise DataError('Unexpected Frankfurter series or value.')
            yield row['date'], row['rate']

    return _fixings(currency, start, end, rows(), leading=True)
