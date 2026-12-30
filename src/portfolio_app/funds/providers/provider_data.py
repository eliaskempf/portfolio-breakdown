"""Small validation helpers shared by official ETF adapters."""
from hashlib import sha256
from html.parser import HTMLParser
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


def published_frame(records, *, partial_reason=''):
    """Never rescale published weights; an explicit partial view preserves Other.

    A small rounding excess can require a partial view. Larger excesses, short
    securities and malformed rows fail closed. Callers handle identified cash
    liabilities separately and must explain their resulting partial view.
    """
    if not records:
        raise DataError('No supported holdings in provider export')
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
    return validate_constituents(frame), notes
