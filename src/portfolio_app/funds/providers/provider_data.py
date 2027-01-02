"""Small validation helpers shared by official ETF adapters."""
from hashlib import sha256
from html.parser import HTMLParser
import json
import math
from urllib.parse import urlparse

import pandas as pd

from portfolio_app.funds.etf import validate_constituents
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.market.instruments import valid_isin


class ConflictingField(DataError):
    """Issuer records disagree on a field needed to identify the product."""


def product_link(url):
    """Supported product pages identify the share class in the path alone.

    Never apply this to provider-built API URLs or holdings exports with
    purposeful selectors. Callers still verify the host, path and fund.
    """
    try:
        if not isinstance(url, str) or any(ord(char) < 32 for char in url):
            raise ValueError
        page = urlparse(url)
        if (page.scheme == 'https' and page.hostname and not page.params and '\\' not in page.path
                and page.netloc.lower() in {page.hostname, page.hostname + ':443'}):
            return page._replace(netloc=page.hostname, query='', fragment='').geturl()
    except ValueError:
        pass
    raise DataError('Supply an HTTPS official product page.')


def checked_fields(pairs, unique):
    """Accept repeated equal facts. Other labels may occur in multiple sections."""
    fields = {}
    for key, value in pairs:
        if key in unique and key in fields and fields[key] != value:
            raise ConflictingField(f'Conflicting issuer values for {key}.')
        fields[key] = value
    return fields


class ProductHTML(HTMLParser):
    def __init__(self, content, *, unique_meta=()):
        super().__init__(convert_charrefs=True)
        self._tags, self.links, self.rows = [], [], []
        self._row = None
        self.feed(content.decode('utf-8'))
        self.meta = checked_fields(self._tags, unique_meta)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'meta':
            self._tags.append((attrs.get('name', ''), attrs.get('content', '')))
        if tag == 'a' and attrs.get('href'):
            self.links.append(attrs['href'])
        if tag == 'tr':
            self._row = []

    def handle_data(self, data):
        if self._row is not None and data.strip():
            self._row.append(data.strip())

    def handle_endtag(self, tag):
        if tag == 'tr' and self._row is not None:
            self.rows.append(self._row)
            self._row = None


def weight(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise DataError('Provider weight must be a finite number')
    return float(value)


def security_id(provider, isin, fallback):
    isin = str(isin or '').strip().upper()
    if isin:
        if not valid_isin(isin):
            raise DataError('Invalid security ISIN in provider export')
        return 'isin:' + isin, isin
    if not fallback:
        raise DataError('Missing provider security identity')
    return provider + ':' + sha256(str(fallback).encode()).hexdigest()[:20], ''


LISTING_NOTE = (' Equity listings with the same ISIN are combined. The source_listings column '
                'in the holdings CSV preserves each listing and its share of the fund.')


def _listing_key(row):
    """Use one kind of evidence across a group. A ticker alone is ambiguous."""
    if 'source_sedol' in row:
        fields = ('source_sedol',)
    else:
        fields = ('source_ticker', 'market_currency')
    key = tuple(str(row.get(field) or '').strip().upper() for field in fields)
    if any(value in {'', '-', 'UNASSIGNED'} for value in key):
        raise DataError('Incomplete equity listing identifiers')
    return key


def combine_listings(records, *, allow_non_equity_lots=False):
    """Combine validated provider rows before ranking or publishing securities."""
    securities = {}
    repeated = {}
    for row in records:
        key = row['constituent_id']
        if key in securities:
            repeated.setdefault(key, [securities[key]]).append(row)
        else:
            securities[key] = row

    for key, rows in repeated.items():
        first = rows[0]
        if any(not isinstance(r['name'], str) or not r['name'].strip() for r in rows):
            raise DataError('Missing security name')
        if any(not 0 <= weight(r['weight']) <= 1 for r in rows):
            raise DataError('Invalid listing weight')
        for field in ('isin', 'instrument_type', 'maturity', 'name'):
            if any(r.get(field) != first.get(field) for r in rows):
                raise DataError(f'Conflicting metadata for the same security: {key}')
        equity = first['instrument_type'] == 'equity'
        if equity:
            if not valid_isin(first['isin']):
                raise DataError('Multiple equity listings require a valid ISIN')
            if len({_listing_key(r) for r in rows}) != len(rows):
                raise DataError(f'Duplicate equity listing: {key}')
            rows.sort(key=_listing_key)
        elif not allow_non_equity_lots:
            raise DataError(f'Duplicate security identity: {key}')

        combined = rows[0].copy()
        combined['weight'] = math.fsum(r['weight'] for r in rows)
        for field in combined.keys() - {'constituent_id', 'isin', 'weight', 'name'}:
            if any(r.get(field) != combined[field] for r in rows):
                combined[field] = ''
        if equity:
            combined['source_listings'] = json.dumps(rows, allow_nan=False, ensure_ascii=False)
        securities[key] = combined
    return list(securities.values())


def published_frame(records, *, partial_reason='', allow_non_equity_lots=False):
    """Never rescale published weights; an explicit partial view preserves Other.

    A small rounding excess can require a partial view. Larger excesses, short
    securities and malformed rows fail closed. Callers handle identified cash
    liabilities separately and must explain their resulting partial view.
    """
    if not records:
        raise DataError('No supported holdings in provider export')
    records = combine_listings(records, allow_non_equity_lots=allow_non_equity_lots)
    frame = pd.DataFrame(records)
    # Validate rows and identities before selecting a partial subset.
    for value in frame.weight:
        if not 0 <= weight(value) <= 1:
            raise DataError('Short or invalid security weights are unsupported')
    if frame.constituent_id.duplicated().any() or frame.name.fillna('').str.strip().eq('').any():
        raise DataError('Duplicate security identities or missing names in provider export')
    total = math.fsum(frame.weight)
    if total > 1 + 1e-12:
        if not partial_reason and total > 1.0001:
            raise DataError('Provider security weights exceed 100% beyond published rounding')
        partial_reason = partial_reason or 'published rounding exceeds 100%'
    if partial_reason:
        frame = frame.nlargest(10, 'weight').copy()
        if len(frame) == len(records) and total > 1 + 1e-12:
            raise DataError('Cannot form a valid partial holdings view')
        notes = f'Partial holdings: up to ten largest supported securities because {partial_reason}. Published whole-fund weights are not rescaled; the remainder stays in Other.'
    else:
        notes = 'Published whole-fund weights are not rescaled; any unreported holdings or rounding remainder stays in Other.'
    if 'source_listings' in frame and frame.source_listings.notna().any():
        notes += LISTING_NOTE
    return validate_constituents(frame), notes
