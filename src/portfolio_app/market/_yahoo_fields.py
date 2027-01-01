"""Normalize Yahoo search, profile and statistics fields without retaining SDK responses."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
import re
from typing import TYPE_CHECKING

from portfolio_app.market.acquisition import Failure, Unavailable
from portfolio_app.market.contracts import ListingDetails, SearchResults
from portfolio_app.market.currencies import SUBUNITS, quote_unit
from portfolio_app.market.listing_quality import quote_issue

if TYPE_CHECKING:
    from portfolio_app.analytics.fundamentals import Fundamentals
    from portfolio_app.market.instruments import Instrument


_CATALOG_VENUES = {
    'NASDAQ': ('NMS', 'NGM', 'NCM'), 'NYSE': ('NYQ',), 'Xetra': ('GER',),
    'Stuttgart': ('STU',), 'London': ('LSE',), 'Milan': ('MIL',),
    'Euronext Paris': ('PAR',), 'Paris': ('PAR',), 'CCC': ('CCC',),
}


def _catalog_conflict(listing: Instrument, isin: str, currency: str, venue: str, kind: str) -> bool:
    # Yahoo categorizes this issuer-verified ETC as a mutual fund. The
    # exception does not authorize a different identifier, unit or venue.
    category_exception = listing.ticker == 'EWG2.SG' and kind == 'MUTUALFUND'
    venue_codes = _CATALOG_VENUES.get(listing.exchange, ())
    return bool(isin and isin != listing.isin
                or currency and quote_unit(currency) != quote_unit(listing.currency)
                or venue and venue != listing.exchange.upper() and venue not in venue_codes
                or kind and kind != listing.kind and not category_exception)


def check_catalog(ticker: str, row: Mapping, *, chart: bool = False) -> None:
    """Reject contradictory terms on the first read, even without a prior search."""
    from portfolio_app.market.instruments import CATALOG_BY_TICKER, valid_isin

    listing = CATALOG_BY_TICKER.get(ticker.upper())
    if listing is None:
        return

    # Read individual fields only. Some SDK mappings load unrelated data
    # when enumerated. An envelope can contain a nested quoteType object.
    def field(name):
        value = row.get(name)
        return value.strip() if isinstance(value, str) else ''

    venue = field('exchangeName' if chart else 'exchange').upper()
    kind = field('instrumentType' if chart else 'quoteType').upper()
    if _catalog_conflict(listing, valid_isin(field('isin')), field('currency'), venue, kind):
        raise Unavailable(Failure.CONFLICT)


def normalize_results(quotes: list[dict]) -> SearchResults:
    return search_evidence(quotes).checked()


def search_evidence(quotes: list[dict]) -> SearchResults:
    """Carry rejected symbols as data until the caller has a copy from the gateway."""
    from portfolio_app.market.instruments import CATALOG_BY_TICKER, Instrument, valid_isin

    results, identities, ambiguous = {}, {}, set()
    for quote in quotes:
        if not isinstance(quote, dict):
            continue
        ticker = str(quote.get("symbol") or "").strip().upper()
        if not ticker or ticker in ambiguous or quote_issue(ticker):
            continue
        kind = str(quote.get("quoteType") or "").upper()
        catalog = CATALOG_BY_TICKER.get(ticker)
        # A symbol cannot identify two different securities in one search.
        # Compare actual venue codes independently of display names. An
        # intermediate sparse row must not erase a field seen earlier.
        isin = valid_isin(quote.get('isin'))
        currency = str(quote.get('currency') or '')
        venue = str(quote.get('exchange') or '').strip().upper()
        if catalog:
            if _catalog_conflict(catalog, isin, currency, venue, kind):
                ambiguous.add(ticker)
                results.pop(ticker, None)
            else:
                results[ticker] = catalog
            continue
        identity = identities.setdefault(ticker, {})
        checks = {'isin': isin, 'kind': kind, 'venue': venue,
                  'unit': quote_unit(currency) if currency else None}
        if any(value and value != identity.setdefault(key, value) for key, value in checks.items()):
            ambiguous.add(ticker)
            results.pop(ticker, None)
            continue
        # A row missing the product type can still supply an identifier,
        # unit or venue. It cannot authorize displaying a symbol by itself.
        if currency:
            identity.setdefault('currency', currency)
        if exchange := str(quote.get("exchDisp") or quote.get("exchange") or ""):
            identity.setdefault('exchange', exchange)
        if identity.get('kind') not in {"EQUITY", "ETF", "CRYPTOCURRENCY"}:
            continue
        if ticker in results:
            # Do not let a sparse first row hide a later identifier or unit
            # from an ISIN constraint or the comparison with a saved holding.
            previous = results[ticker]
            results[ticker] = replace(previous, isin=previous.isin or isin,
                                      currency=previous.currency or currency,
                                      exchange=previous.exchange or exchange)
            continue
        results[ticker] = Instrument(
            ticker=ticker,
            name=str(quote.get("longname") or quote.get("shortname") or ticker).strip(),
            exchange=identity.get('exchange', ''),
            kind=identity['kind'],
            isin=identity.get('isin', ''), currency=identity.get('currency', ''),
        )
    return SearchResults(results.values(), conflicts=ambiguous)


_STAT_FIELDS = {
    'trailing_pe': 'trailingPE',
    'forward_pe': 'forwardPE',
    'price_book': 'priceToBook',
    'price_sales': 'priceToSalesTrailing12Months',
    'market_cap': 'marketCap',
    'distribution_yield': 'trailingAnnualDividendYield',
    'payout_ratio': 'payoutRatio',
    'revenue_growth': 'revenueGrowth',
    'earnings_growth': 'earningsGrowth',
    'profit_margin': 'profitMargins',
    'return_equity': 'returnOnEquity',
    'fund_assets': 'totalAssets',
}


def _details(info, retrieved):
    if info.get('quoteType') == 'UNKNOWN':
        # A supplied but unsupported product type is different from an
        # omitted type. Its currency and identifier cannot enrich a listing.
        raise Unavailable(Failure.CONFLICT)
    kind = {'EQUITY': 'equity', 'ETF': 'etf', 'CRYPTOCURRENCY': 'crypto'}.get(info.get('quoteType'), '')
    return ListingDetails(info.get('currency', ''), info.get('isin', ''), kind, retrieved)


def _listing_fields(raw: dict) -> dict[str, str | float]:
    """Keep scalar evidence only, without retaining quotes or the SDK response."""
    from portfolio_app.market.instruments import valid_isin

    fields = {}
    currency = raw.get('currency')
    if isinstance(currency, str) and (re.fullmatch('[A-Z]{3}', currency) or currency in SUBUNITS):
        fields['currency'] = currency
    if isinstance(raw.get('isin'), str) and (isin := valid_isin(raw['isin'])):
        fields['isin'] = isin
    kind = raw.get('quoteType')
    if not isinstance(kind, str) or not kind:
        return fields
    fields['quoteType'] = kind if kind in ('EQUITY', 'ETF', 'CRYPTOCURRENCY') else 'UNKNOWN'
    if kind not in ('EQUITY', 'ETF'):
        return fields
    fund_currency = raw.get('fundCurrency') or raw.get('financialCurrency')
    if kind == 'ETF' and isinstance(fund_currency, str) and re.fullmatch('[A-Z]{3}', fund_currency):
        fields['fundCurrency'] = fund_currency
    for metric, field in _STAT_FIELDS.items():
        if kind == 'ETF' and metric not in {'distribution_yield', 'fund_assets'}:
            continue
        if metric == 'fund_assets' and 'fundCurrency' not in fields:
            continue
        if metric == 'market_cap' and ('currency' not in fields or not currency.isupper()):
            continue
        if (value := _metric_value(metric, raw.get(field))) is not None:
            fields[field] = value
    if kind == 'ETF' and (fee := _metric_value('fee', raw.get('annualReportExpenseRatio'))) is not None:
        fields['annualReportExpenseRatio'] = fee
    return fields


def _metric_value(name: str, raw) -> float | None:
    from portfolio_app.analytics.fundamentals import finite

    try:
        value = finite(raw)
    except OverflowError:
        return None
    if value is None or (name in {'distribution_yield', 'market_cap', 'fund_assets'} and value < 0):
        return None
    if name == 'fee' and not 0 <= value <= 1:
        return None
    return value


def _has_statistics(fields: dict) -> bool:
    # Fund ratios come from a separate endpoint. No equity statistics apply
    # to crypto. A listing-only equity reply must not suppress a later lookup.
    kind = fields.get('quoteType')
    return kind in ('ETF', 'CRYPTOCURRENCY') or (
        kind == 'EQUITY' and any(field in fields for field in _STAT_FIELDS.values()))


def normalize_info(ticker: str, info: dict, fund_data=None, *, source: str | None = None) -> Fundamentals:
    from portfolio_app.analytics.fundamentals import DEFINITIONS, Fundamentals, Metric, finite

    kind = {'EQUITY': 'equity', 'ETF': 'etf', 'CRYPTOCURRENCY': 'crypto'}.get(info.get('quoteType'), 'unknown')
    allowed = (set(DEFINITIONS) - {'fee', 'fund_assets', 'fund_pe', 'fund_pb'}) if kind == 'equity' else (
        {'distribution_yield', 'fund_assets'} if kind == 'etf' else set())
    metrics = {}
    currency = str(info.get('currency') or '')
    if source is None:
        source = f'https://finance.yahoo.com/quote/{ticker}/'
    for name in allowed:
        definition = DEFINITIONS[name]
        value = _metric_value(name, info.get(_STAT_FIELDS[name]))
        # Fund assets can be reported in a different currency from the listing.
        units = str(info.get('fundCurrency') or info.get('financialCurrency') or '') if name == 'fund_assets' else currency
        unit = units if definition.unit == 'currency' else definition.unit
        if definition.unit == 'currency' and (len(units) != 3 or not units.isalpha() or not units.isupper()):
            value = None
        metrics[name] = Metric(value, unit, source, delivery='profile')
    if kind == 'etf':
        fund_data = fund_data or {}
        fee = _metric_value('fee', fund_data.get('fee', info.get('annualReportExpenseRatio')))
        metrics['fee'] = Metric(fee, 'fraction', source, note='Provider annual report expense ratio',
                                delivery='provider' if 'fee' in fund_data else 'profile')
        for name in ('fund_pe', 'fund_pb'):
            metrics[name] = Metric(finite(fund_data.get(name)), 'ratio', source)
    return Fundamentals(ticker, kind, metrics)
