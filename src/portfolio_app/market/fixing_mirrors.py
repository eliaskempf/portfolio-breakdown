"""ECB daily reference rate mirrors, in foreign units per EUR.

Each fixed request shape has its own eligibility. The 25-currency request
never reveals which of its columns a calculation will use. Callers check
coverage for the relevant event dates before selecting a delivery.
"""
import csv
from collections import defaultdict
from datetime import date
from decimal import Decimal
from io import BytesIO, TextIOWrapper
import re
from urllib.parse import urlencode

from portfolio_app.market.official_feeds import Fetch, _day, _decimal
from portfolio_app.market.provider_json import decode_json
from portfolio_app.market.target_calendar import fixing_expected, fixing_release
from portfolio_app.portfolio.holdings import DataError


SINGLE = frozenset({'USD', 'GBP', 'CHF', 'JPY'})
BASKET = tuple('AUD BRL CAD CNY CZK DKK HKD HUF IDR ILS INR ISK KRW MXN MYR NOK NZD '
               'PHP PLN RON SEK SGD THB TRY ZAR'.split())
# The first eligible tax year includes the preceding seven calendar days.
# The Bundesbank records a flagged ISK observation and footnote in 2018.
BANK_START = date(2018, 12, 25)
MIRROR_START = date(2017, 12, 25)
_BANK_PLACES = {
    **dict.fromkeys(('USD', 'CHF', *BASKET), 4), 'GBP': 5,
    **dict.fromkeys(('CZK', 'PHP', 'THB'), 3),
    **dict.fromkeys(('JPY', 'HUF', 'IDR', 'ISK', 'KRW'), 2),
}
_NUMBER = {places: re.compile(rf'[0-9]+,[0-9]{{{places}}}') for places in set(_BANK_PLACES.values())}


def _check_dates(start, end, earliest):
    if type(start) is not date or type(end) is not date or not earliest <= start <= end <= date.today():
        raise DataError('Invalid ECB mirror date range.')


def _check_request(currency, start, end):
    if currency not in SINGLE:
        raise DataError('Unsupported ECB mirror currency.')
    _check_dates(start, end, date(1999, 1, 4))


def _check_year(start, end, earliest):
    _check_dates(start, end, earliest)
    if start != date(end.year - 1, 12, 25):
        raise DataError('Invalid annual ECB mirror window.')


def _fixings(start, end, rows, *, leading=False):
    rates, seen, clipped = {}, defaultdict(set), set()
    for stamp, currency, value in rows:
        day = _day(stamp)
        dates = seen[currency]
        # Frankfurter can include the preceding publication for each
        # currency on a closed start date. Never shift it into the window.
        if (leading and not dates and day < start and day == fixing_expected(start, fixing_release(start))
                and _decimal(value) > 0):
            clipped.add(currency)
            dates.add(stamp)
            continue
        if not start <= day <= end or stamp in dates or currency in clipped and day == start:
            raise DataError('Duplicate or out-of-range ECB fixing.')
        dates.add(stamp)
        if value is None:
            continue
        rate = _decimal(value)
        if rate <= 0:
            raise DataError('Invalid ECB fixing.')
        rates.setdefault(stamp, {})[currency] = rate
    if not rates:
        raise DataError('No published ECB fixings in the requested period.')
    return rates


def _bank_rows(payload, currencies):
    places = [_BANK_PLACES[code] for code in currencies]
    required = {'Einheit': list(currencies), 'Dimension': ['Eins'] * len(currencies),
                'Format der Zeitangabe': ['P1D'] * len(currencies), 'Dezimalstellen': list(map(str, places)),
                'Quelle': ['Europäische Zentralbank (EZB).'] * len(currencies)}
    header = [''] + [f'BBEX3.D.{c}.EUR.BB.AC.000{suffix}' for c in currencies for suffix in ('', '_FLAGS')]
    seen = set()
    started = False
    with TextIOWrapper(BytesIO(payload), encoding='utf-8-sig', newline='') as stream:
        rows = csv.reader(stream, delimiter=';', strict=True)
        if next(rows, []) != header:
            raise DataError('Unexpected Bundesbank series.')
        for row in rows:
            if not row:
                continue
            if len(row) != len(header):
                raise DataError('Incomplete Bundesbank row.')
            stamp = row[0].strip()
            values = [cell.strip() for cell in row[1::2]]
            flags = [cell.strip() for cell in row[2::2]]
            if not started and not stamp[:1].isdigit():
                if stamp in required:
                    if stamp in seen or any(flags) or values != required[stamp]:
                        raise DataError('Unexpected Bundesbank metadata.')
                    seen.add(stamp)
                elif any(value.startswith('BBEX3.') or value in ('.', '...')
                         or re.fullmatch(r'[0-9]+(?:,[0-9]+)?', value) for value in values):
                    raise DataError('Missing Bundesbank date.')
                continue
            if not started and seen != required.keys():
                raise DataError('Missing Bundesbank metadata.')
            started = True
            for code, value, flag, precision in zip(currencies, values, flags, places, strict=True):
                # Missing cells can carry a reason. A flag on a numeric rate
                # needs independent review before that value can be used.
                if value in ('.', '...'):
                    yield stamp, code, None
                elif flag or not _NUMBER[precision].fullmatch(value):
                    raise DataError('Invalid or flagged Bundesbank fixing.')
                else:
                    yield stamp, code, value.replace(',', '.')


def _bank(currencies, start, end, fetch):
    key = 'D.' + '+'.join(currencies) + '.EUR.BB.AC.000'
    query = urlencode({'startPeriod': start, 'endPeriod': end, 'format': 'bbk_csv', 'lang': 'de'})
    payload = fetch(f'https://api.statistiken.bundesbank.de/rest/data/BBEX3/{key}?{query}')
    try:
        return _fixings(start, end, _bank_rows(payload, currencies))
    except (UnicodeError, csv.Error):
        raise DataError('Unreadable Bundesbank CSV.') from None


def bundesbank(currency: str, start: date, end: date, fetch: Fetch) -> dict[str, dict[str, Decimal]]:
    """Read the specific Bundesbank daily ECB series in German CSV format."""
    _check_request(currency, start, end)
    return _bank((currency,), start, end, fetch)


def bundesbank_basket(start: date, end: date, fetch: Fetch) -> dict[str, dict[str, Decimal]]:
    _check_year(start, end, BANK_START)
    return _bank(BASKET, start, end, fetch)


def _frankfurter(currencies, start, end, fetch):
    # The default blends providers. The central-bank filter is essential.
    query = urlencode({'providers': 'ecb', 'base': 'eur', 'quotes': ','.join(currencies).lower(),
                       'from': start, 'to': end})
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
                    or row['base'] != 'EUR' or row['quote'] not in currencies
                    or type(row['rate']) not in (int, Decimal)):
                raise DataError('Unexpected Frankfurter series or value.')
            yield row['date'], row['quote'], row['rate']

    return _fixings(start, end, rows(), leading=True)


def frankfurter(currency: str, start: date, end: date, fetch: Fetch) -> dict[str, dict[str, Decimal]]:
    _check_request(currency, start, end)
    return _frankfurter((currency,), start, end, fetch)


def frankfurter_basket(start: date, end: date, fetch: Fetch) -> dict[str, dict[str, Decimal]]:
    _check_year(start, end, MIRROR_START)
    return _frankfurter(BASKET, start, end, fetch)
