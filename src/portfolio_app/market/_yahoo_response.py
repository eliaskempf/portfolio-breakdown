"""Check Yahoo chart and option identities, prices and actions before SDK normalization."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
from numbers import Real
import re
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from portfolio_app.market._yahoo_fields import check_catalog
from portfolio_app.market.acquisition import Failure, Unavailable
from portfolio_app.market.contracts import Basis
from portfolio_app.market.currencies import quote_unit


def _positive_number(value):
    try:
        return isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value) and value > 0
    except OverflowError:
        return False


def _match_terms(terms, row):
    # Compare only listing fields. Financial statements, fund assets and
    # underlying securities can be reported in other currencies.
    for key in ('currency', 'quoteType', 'exchange', 'isin'):
        value = row.get(key)
        if not isinstance(value, str) or not value:
            continue
        if len(value) > 64:
            raise Unavailable(Failure.INVALID)
        if key == 'exchange' and not re.fullmatch('[A-Z0-9]{3}', value):
            continue  # Compare only short Yahoo venue codes.
        if key == 'currency':
            value = quote_unit(value)
        if key == 'isin':
            from portfolio_app.market.instruments import valid_isin

            value = valid_isin(value)
            if not value:
                continue
        if terms.setdefault(key, value) != value:
            raise Unavailable(Failure.CONFLICT)


def _check_listing(payload, symbol, url='', terms=None, expiries=None):
    """Inspect only the SDK's single-listing envelopes, before lossy parsing."""
    if payload is None:
        return None
    for key in ('quoteSummary', 'quoteResponse', 'chart', 'optionChain'):
        rows = (payload.get(key) or {}).get('result')
        if not rows:
            continue
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise Unavailable(Failure.IDENTITY)
        row = rows[0]
        if key == 'chart':
            # The timezone preflight uses this before history_metadata exists.
            sources = [row.get('meta')]
        elif key == 'optionChain':
            sources = [row.get('quote')]
        else:
            # Quote._fetch_info replaces the first row's symbol with the
            # requested string, even when Yahoo returned another listing.
            sources = [row, row.get('quoteType'), row.get('price'), row.get('summaryDetail')]
        symbols = [item['symbol'] for item in sources if isinstance(item, dict) and 'symbol' in item]
        if key == 'optionChain' and 'underlyingSymbol' in row:
            symbols.append(row['underlyingSymbol'])
        if not symbols and key != 'chart':
            raise Unavailable(Failure.INCOMPLETE)
        if any(not isinstance(value, str) or value.upper() != symbol for value in symbols):
            raise Unavailable(Failure.IDENTITY)
        for item in sources:
            if isinstance(item, dict):
                check_catalog(symbol, item, chart=key == 'chart')
                if terms is not None:
                    _match_terms(terms, item)
        if key == 'optionChain':
            if expiries is not None:
                _check_dates(expiries, row.get('expirationDates'))
            if row.get('options'):
                dates = parse_qs(urlsplit(url).query).get('date')
                if dates:
                    _check_expiry(row['options'][0], dates[0])
    return payload


def _check_dates(expiries, epochs):
    """Prevent the SDK from silently overwriting two identifiers on the same UTC day."""
    if not isinstance(epochs, list):
        raise Unavailable(Failure.INVALID)
    for epoch in epochs:
        if type(epoch) is not int:
            raise Unavailable(Failure.INVALID)
        try:
            key = datetime.fromtimestamp(epoch, timezone.utc).date().isoformat()
        except (OverflowError, OSError, ValueError):
            raise Unavailable(Failure.INVALID) from None
        if expiries.setdefault(key, epoch) != epoch:
            raise Unavailable(Failure.CONFLICT)


def _check_expiry(chain, requested):
    # The SDK drops these fields while building the option tables.
    if 'expirationDate' in chain and str(chain['expirationDate']) != requested:
        raise Unavailable(Failure.CONFLICT)
    for right in ('calls', 'puts'):
        if any('expiration' in leg and str(leg['expiration']) != requested
               for leg in chain.get(right) or ()):
            raise Unavailable(Failure.CONFLICT)


def _valid_prices(column, count):
    return (isinstance(column, list) and len(column) == count
            and all(value is None or _positive_number(value) for value in column))


def _event_amounts(events, zone, currency, *, dividends):
    """Preserve ex-dates before the SDK aligns events to available quote rows."""
    expected = {}
    seen = set()
    if not events:
        return expected
    try:
        local = ZoneInfo(zone)
        for event in events.values():
            if type(event.get('date')) is not int:
                raise Unavailable(Failure.INVALID)
            day = datetime.fromtimestamp(event['date'], local).date().isoformat()
            if dividends:
                # The SDK drops the payout currency even with repair disabled.
                unit = event.get('currency')
                if unit not in (None, '') and (not isinstance(unit, str) or quote_unit(unit) != quote_unit(currency)):
                    raise Unavailable(Failure.CONFLICT)
                if not _positive_number(event.get('amount')):
                    raise Unavailable(Failure.INVALID)
                identity = (event['date'], event['amount'], event.get('dividendType'), event.get('id'))
                if identity in seen:
                    raise Unavailable(Failure.CONFLICT)
                seen.add(identity)
                # Several cash distributions can legitimately share one ex-date.
                expected[day] = expected.get(day, 0.) + event['amount']
            else:
                if not _positive_number(event.get('numerator')) or not _positive_number(event.get('denominator')):
                    raise Unavailable(Failure.INVALID)
                if day in expected:
                    raise Unavailable(Failure.CONFLICT)
                ratio = event['numerator'] / event['denominator']
                if not _positive_number(ratio):
                    raise Unavailable(Failure.INVALID)
                if event.get('splitRatio'):
                    left, right = map(float, event['splitRatio'].split(':'))
                    if not (left > 0 and right > 0 and math.isclose(ratio, left / right, rel_tol=1e-12)):
                        raise Unavailable(Failure.CONFLICT)
                expected[day] = ratio
    except Unavailable:
        raise
    except (ArithmeticError, AttributeError, OSError, TypeError, ValueError, ZoneInfoNotFoundError):
        raise Unavailable(Failure.INVALID) from None
    return expected


def _check_action(request, column, expected):
    amounts = {day: amount for day, amount in expected.items()
               if request.start <= day and (not request.end or day < request.end)}
    # Events in a price gap can move to an earlier trading day or disappear
    # when the SDK clips its action table to the available quotes.
    for stamp, value in column[column != 0].items():
        amount = amounts.pop(stamp.date().isoformat(), None)
        if amount is None or not _positive_number(value) or not math.isclose(value, amount, rel_tol=1e-12):
            raise Unavailable(Failure.CONFLICT)
    if amounts:
        raise Unavailable(Failure.INCOMPLETE)


@dataclass(repr=False)
class _Chart:
    """Keep track of inputs that the SDK drops, coerces or fills from another series."""
    excluded: dict[str, Failure] = field(default_factory=dict)
    observed: bool = False
    interval: str = '1d'
    expected: dict[str, dict[str, float]] = field(default_factory=dict)

    def inspect(self, row):
        stamps = row.get('timestamp')
        if not stamps:
            return row
        if not (row.get('meta') or {}).get('symbol'):
            raise Unavailable(Failure.INCOMPLETE)
        if (not isinstance(stamps, list) or any(type(t) is not int for t in stamps)
                or not isinstance(row.get('indicators'), dict)):
            raise Unavailable(Failure.INVALID)
        if len(set(stamps)) != len(stamps):
            raise Unavailable(Failure.CONFLICT)
        indicators = row['indicators']
        quotes = indicators.get('quote')
        if (not isinstance(quotes, list) or len(quotes) != 1 or not isinstance(quotes[0], dict)
                or not _valid_prices(quotes[0].get('close'), len(stamps))):
            raise Unavailable(Failure.INVALID)
        # parse_quotes defaults Adj Close to Close, including for auto_adjust.
        adjusted = indicators.get('adjclose')
        if (not isinstance(adjusted, list) or len(adjusted) != 1 or not isinstance(adjusted[0], dict)
                or not _valid_prices(adjusted[0].get('adjclose'), len(stamps))):
            self.excluded['Adj Close'] = Failure.INCOMPLETE
        events = row.get('events') or {}
        meta = row['meta']
        for field, column in (('dividends', 'Dividends'), ('splits', 'Stock Splits')):
            try:
                self.expected[column] = _event_amounts(events.get(field), meta.get('exchangeTimezoneName'),
                                                       meta.get('currency'), dividends=field == 'dividends')
            except Unavailable as exc:
                self.excluded[column] = exc.reason
        self.observed = True
        # A bad optional field can break SDK parsing even with actions=False.
        # Remove it from the SDK input and also discard the filled output.
        if 'Adj Close' in self.excluded:
            row = dict(row, indicators={key: v for key, v in indicators.items() if key != 'adjclose'})
        if 'Dividends' in self.excluded or 'Stock Splits' in self.excluded:
            events = dict(events)
            if 'Dividends' in self.excluded:
                events.pop('dividends', None)
            if 'Stock Splits' in self.excluded:
                events.pop('splits', None)
            row = dict(row, events=events)
        return row

    def checked(self, request, frame):
        required = set(request.required)
        if request.basis in (Basis.ADJUSTED, Basis.FX_ADJUSTED):
            required.add('Adj Close')
        if request.basis == Basis.DIVIDENDS:
            required.add('Dividends')
        for name, expected in self.expected.items():
            if name in frame and name not in self.excluded:
                try:
                    _check_action(request, frame[name], expected)
                except Unavailable as exc:
                    self.excluded[name] = exc.reason
        for name, reason in self.excluded.items():
            if name in required:
                raise Unavailable(reason)
        # A later projection may demand more evidence than this caller did.
        return frame.drop(columns=list(self.excluded), errors='ignore') if self.excluded else frame


@dataclass(repr=False)
class _ListingResponse:
    """Validate single-listing envelopes after one decode of the response."""
    response: object
    symbol: str
    requested_url: str
    chart: _Chart | None = None
    terms: dict | None = None
    expiries: dict | None = None

    def __getattr__(self, name):
        return getattr(self.response, name)

    def json(self, *args, **kwargs):
        payload = _check_listing(self.response.json(*args, **kwargs), self.symbol, self.requested_url,
                                 self.terms, self.expiries)
        if self.chart is not None:
            envelope = (payload or {}).get('chart') or {}
            if rows := envelope.get('result'):
                return dict(payload, chart=dict(envelope, result=[self.chart.inspect(rows[0])]))
        return payload


@dataclass(repr=False)
class _ListingData:
    """Ticker-local view of the shared YfData used by yfinance 1.8."""
    data: object
    symbol: str
    terms: dict
    chart: _Chart | None = None
    expiries: dict | None = None

    def get_raw_json(self, *args, **kwargs):
        return _check_listing(self.data.get_raw_json(*args, **kwargs), self.symbol, terms=self.terms)

    def _read(self, load, url, kwargs):
        # The timezone preflight also uses /chart and has no events parameter.
        params = kwargs.get('params') or {}
        chart = self.chart if self.chart and params.get('interval') == self.chart.interval and 'events' in params else None
        return _ListingResponse(load(url=url, **kwargs), self.symbol, url, chart,
                                self.terms if self.expiries is not None else None, self.expiries)

    def get(self, url, **kwargs):
        return self._read(self.data.get, url, kwargs)

    def cache_get(self, url, **kwargs):
        return self._read(self.data.cache_get, url, kwargs)


def _underlying(row, ticker):
    if not isinstance(row, dict):
        raise Unavailable(Failure.INVALID)
    if str(row.get('symbol', ticker)).upper() != ticker.upper():
        raise ValueError('Option chain has the wrong underlying.')
    check_catalog(ticker, row)
    fields = {}
    if 'symbol' in row:
        fields['symbol'] = row['symbol']
    unit = row.get('currency')
    if not isinstance(unit, str) or not re.fullmatch('[a-zA-Z]{3}', unit):
        return fields  # A premium currency cannot identify an underlying quote.
    fields['currency'] = unit
    for name in ('regularMarketPrice', 'regularMarketTime'):
        if _positive_number(row.get(name)):
            fields[name] = row[name]
    return fields
