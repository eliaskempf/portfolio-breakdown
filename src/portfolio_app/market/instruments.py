"""Public listing search, independent of holdings and Streamlit."""

from dataclasses import dataclass, replace
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import urlencode

from portfolio_app.market.acquisition import Capability, Coverage, Failure, Unavailable
from portfolio_app.market.contracts import ListingDetails, RejectedListings, SearchResults, verify_listing
from portfolio_app.market.feeds import INSIDER, Feeds
from portfolio_app.market.service import current_market, market_for_cache, using_market
from portfolio_app.market.transport import get_bytes
from portfolio_app.market.yahoo import normalize_results as normalize_results
from portfolio_app.interface.shared.display_names import display_name
from portfolio_app.market.currencies import quote_unit
from portfolio_app.market.listing_quality import quote_issue


@dataclass(frozen=True)
class Instrument:
    ticker: str
    name: str
    exchange: str = ""
    kind: str = "EQUITY"
    isin: str = ""
    currency: str = ""

    @property
    def instrument_type(self) -> str:
        return {'EQUITY': 'equity', 'ETF': 'etf', 'ETC': 'etc',
                'CRYPTOCURRENCY': 'crypto'}.get(self.kind, 'unknown')

    @property
    def label(self) -> str:
        return f"{display_name(self.name)} · {self.ticker} · {self.exchange or 'Exchange unavailable'} · {self.kind}"


# Public listing metadata, not portfolio holdings. VanEck trading information:
# https://www.vaneck.com/uk/en/library/fact-sheets/smh-fact-sheet.pdf
CATALOG = (
    # Official EUR listings; the London EQS quote feed is unreliable.
    # https://live.euronext.com/en/product/etfs/LU1190417599-XPAR
    # https://live.euronext.com/en/product/etfs/LU1190417599-ETFP
    Instrument("CSH2.PA", "Amundi Smart Overnight Return UCITS ETF Acc", "Euronext Paris", "ETF", "LU1190417599", "EUR"),
    Instrument("SMART.MI", "Amundi Smart Overnight Return UCITS ETF Acc", "Milan", "ETF", "LU1190417599", "EUR"),
    # Exchange-verified Yahoo listing aliases; issuer display tickers differ.
    # https://live.deutsche-boerse.com/etf/ishares-core-dax-ucits-etf-de-eur-acc
    Instrument("EXS1.DE", "iShares Core DAX UCITS ETF (DE) EUR (Acc)", "Xetra", "ETF", "DE0005933931", "EUR"),
    # https://live.deutsche-boerse.com/etf/ishares-core-global-aggregate-bond-ucits-etf-eur-hedged-acc
    Instrument("EUNA.DE", "iShares Core Global Aggregate Bond UCITS ETF EUR Hedged (Acc)", "Xetra", "ETF", "IE00BDBRDM35", "EUR"),
    # Yahoo's broad crypto search can omit EUR quotes; keep verified pairs
    # discoverable by both name and symbol without guessing token identities.
    # https://finance.yahoo.com/quote/ETH-EUR/
    # https://finance.yahoo.com/quote/BTC-EUR/
    # https://finance.yahoo.com/quote/SOL-EUR/
    *(Instrument(f"{symbol}-{currency}", f"{name} {currency}", "CCC", "CRYPTOCURRENCY", currency=currency)
      for symbol, name in (("ETH", "Ethereum"), ("BTC", "Bitcoin"), ("SOL", "Solana"))
      for currency in ("EUR", "USD")),
    # Issuer listing identifiers: https://www.euwax-gold.de/ewg2ld/
    Instrument("EWG2.SG", "EUWAX Gold II", "Stuttgart", "ETC", "DE000EWG2LD7", "EUR"),
    *(Instrument(ticker, "VanEck Semiconductor UCITS ETF", exchange, "ETF", "IE00BMC38736", currency)
      for ticker, exchange, currency in (
          ("VVSM.DE", "Xetra", "EUR"), ("SMH.L", "London", "USD"),
          ("SMGB.L", "London", "GBP"), ("SMH.MI", "Milan", "EUR"), ("SMH.PA", "Paris", "EUR"),
      )),
    Instrument("NVDA", "NVIDIA Corporation", "NASDAQ", isin="US67066G1040", currency="USD"),
    Instrument("ENR.DE", "Siemens Energy AG", "Xetra", isin="DE000ENER6Y0", currency="EUR"),
    Instrument("TSM", "Taiwan Semiconductor Manufacturing Company ADR", "NYSE", isin="US8740391003", currency="USD"),
    Instrument("ANET", "Arista Networks", "NYSE", isin="US0404132054", currency="USD"),
)
CATALOG_BY_TICKER = {listing.ticker: listing for listing in CATALOG}
_CATALOG_ORDER = {listing.ticker: index for index, listing in enumerate(CATALOG)}


def normalized_query(query: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", query).casefold().split())[:120]


def catalog_search(query: str) -> list[Instrument]:
    query = normalized_query(query)
    if len(query) < 2:
        return []
    tokens = re.findall(r"[a-z0-9]+", query)
    if not tokens:
        return []
    matches = []
    for listing in CATALOG:
        words = f"{listing.name} {listing.ticker} {listing.isin} {listing.exchange}".casefold()
        if listing.isin == "IE00BMC38736":
            words += " van eck semiconductors semiconductor chips chip smh ucits etf"
        if listing.isin == "DE000EWG2LD7":
            words += " euwax gold 2 etc"
        if all(token in words for token in tokens):
            matches.append(listing)
    return sorted(matches, key=lambda listing: listing.ticker.casefold() != query)


def _identity(item: Instrument) -> ListingDetails:
    return ListingDetails(item.currency, item.isin, item.instrument_type)


def disputed_listing(picked: Instrument, results: list[Instrument], *, suggested: bool) -> bool:
    """Keep a draft on omissions and outages, but stop on positive disagreement."""
    if isinstance(results, SearchResults) and (picked.ticker in results.conflicts
                                               or suggested and results.unscoped_conflict):
        return True
    for candidate in results:
        if candidate.ticker != picked.ticker:
            continue
        if picked.exchange and candidate.exchange and picked.exchange.casefold() != candidate.exchange.casefold():
            return True
        try:
            verify_listing(_identity(picked), _identity(candidate), replacing=False)
        except Unavailable:
            return True
    return False


def merge_search_results(query: str, local: list[Instrument], remote: list[Instrument]) -> SearchResults:
    """Prefer complete catalogue fields only for compatible listings."""
    excluded = set(remote.conflicts) if isinstance(remote, SearchResults) else set()
    by_ticker = {item.ticker: item for item in local}
    for item in remote:
        if old := by_ticker.get(item.ticker):
            try:
                verify_listing(_identity(old), _identity(item), replacing=False)
            except Unavailable:
                excluded.add(item.ticker)
                continue
            item = replace(old, currency=old.currency or item.currency, isin=old.isin or item.isin,
                           exchange=old.exchange or item.exchange)
        by_ticker[item.ticker] = item
    for symbol in excluded:
        by_ticker.pop(symbol, None)
    exact = normalized_query(query).upper()
    rows = sorted(by_ticker.values(), key=lambda item: item.ticker != exact)
    if isin := valid_isin(query):
        # Filter on the listing's own evidence only after detecting conflicts.
        excluded.update(item.ticker for item in rows if item.isin and item.isin != isin)
        rows = [item for item in rows if item.ticker not in excluded]
        rows.sort(key=lambda item: item.isin != isin)
    return SearchResults(rows[:24], conflicts=excluded)


def listing_currency(listing: Instrument) -> str:
    if listing.currency:
        return listing.currency
    if listing.kind == 'CRYPTOCURRENCY' and '-' in listing.ticker:
        return listing.ticker.rsplit('-', 1)[1]
    return ''


def preferred_listing(listings, *, query='', selected_ticker='', held_tickers=(), currency='') -> Instrument | None:
    """Pick a price source among listings already identified as the same security."""
    available = {item.ticker: item for item in listings if not quote_issue(item.ticker)}
    if not available:
        return None
    exact = normalized_query(query).upper()
    if exact in available:
        return available[exact]
    if selected_ticker in available:
        return available[selected_ticker]
    held = available.keys() & held_tickers
    if len(held) == 1:
        return available[held.pop()]

    def rank(item):
        unit = quote_unit(listing_currency(item))[0].upper()
        # Catalog order is stable across provider result order changes. It is
        # only a tie-breaker, not an estimate of liquidity or execution venue.
        return (not unit or unit != currency, unit != 'USD', not unit,
                _CATALOG_ORDER.get(item.ticker, len(CATALOG)), item.ticker)

    return min(available.values(), key=rank)


def result_groups(results: list[Instrument], *, query='', selected_ticker='', held_tickers=(), currency='') -> list[dict]:
    groups = {}
    seen = set()
    for item in results:
        if item.ticker in seen or quote_issue(item.ticker):
            continue
        seen.add(item.ticker)
        isin = valid_isin(item.isin)
        key = (item.kind, 'isin', isin) if isin else (item.kind, 'ticker', item.ticker)
        groups.setdefault(key, []).append(item)

    cards = []
    held = {str(ticker).strip().upper() for ticker in held_tickers}
    for items in list(groups.values())[:10]:
        item = items[0]
        suggested = preferred_listing(items, query=query, selected_ticker=selected_ticker, held_tickers=held, currency=currency)
        cards.append({
            'name': display_name(item.name),
            'kind': {'ETF': 'ETF', 'ETC': 'ETC', 'CRYPTOCURRENCY': 'Crypto'}.get(item.kind, 'Equity'),
            'isin': valid_isin(item.isin), 'ucits': 'UCITS' in item.name.upper(),
            'suggested_ticker': suggested.ticker,
            'listings': [{'ticker': listing.ticker, 'exchange': listing.exchange or 'Exchange unavailable',
                          'currency': listing_currency(listing)} for listing in items],
        })
    return cards


def valid_isin(value: object) -> str:
    """Return a normalized ISIN only when its format and check digit are valid."""
    isin = str(value or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", isin):
        return ""
    digits = "".join(str(ord(char) - 55) if char.isalpha() else char for char in isin)
    total = 0
    for index, digit in enumerate(reversed(digits)):
        number = int(digit) * (2 if index % 2 else 1)
        total += number // 10 + number % 10
    return isin if total % 10 == 0 else ""


def _suggestion_rows(payload: str):
    """Read the suggestion endpoint's quoted fields without executing JavaScript."""
    quoted = r'"(?:[^"\\]|\\.)*"'
    rows = re.findall(r"new Array\((" + quoted + r"(?:\s*,\s*" + quoted + r")*)\)", payload)
    for row in rows:
        try:
            fields = json.loads("[" + row + "]")
        except ValueError:
            continue
        if len(fields) < 3 or fields[1] not in {"Stocks", "ETFs", "Funds"}:
            continue
        tokens = fields[2].split("|")
        isins = tuple(dict.fromkeys(isin for token in tokens if (isin := valid_isin(token))))
        if isins:
            yield fields[1], tokens[0].strip().upper(), isins


def _candidates(rows, exact_stock_symbol):
    wanted = exact_stock_symbol.upper()
    return list(dict.fromkeys(
        isin for kind, symbol, isins in rows
        if not wanted or (kind == 'Stocks' and symbol == wanted)
        for isin in isins
    ))


def parse_isin_candidates(payload: str, *, exact_stock_symbol: str = '') -> list[str]:
    return _candidates(_suggestion_rows(payload), exact_stock_symbol)


def verification_candidates(candidates):
    """Return unique hints or None if three lookups cannot cover the full set."""
    identifiers = {}
    for candidate in candidates:
        key = str(candidate or '').strip().upper()
        if key:
            identifiers[key] = None
            if len(identifiers) > 3:
                return None
    return tuple(identifiers)


def lookup_isin_candidates(query: str, *, exact_stock_symbol: str = '') -> list[str]:
    """Unverified hints only. The caller must independently verify a match."""
    if not isinstance(query, str) or not query.strip() or len(query) > 160:
        return []
    url = "https://markets.businessinsider.com/ajax/SearchController_Suggest?" + urlencode({"max_results": 10, "query": query})
    def suggestions():
        payload = get_bytes(url, hosts={'markets.businessinsider.com'}, headers={'User-Agent': 'Mozilla/5.0'},
                            limit=500_000, timeout=10)
        return tuple(_suggestion_rows(payload.decode('utf-8'))) or None

    # Only the query goes on the wire. Exact-symbol selection is local to
    # the caller, including when a broad result contains no matching stock.
    registry = Feeds(current_market().gateway)
    result = registry.read(Capability.IDENTIFIERS, 'suggestions', query,
                           'Unconfirmed ISIN candidates', {INSIDER: suggestions},
                           validate=lambda _: Coverage(), ttl=300, retry=False,
                           size=lambda rows: sum(256 + 4*len(symbol) + 96*len(ids) for _, symbol, ids in rows))
    return _candidates(result.value or (), exact_stock_symbol)


SEARCH_CONFLICT = 'Some listings have conflicting identifiers, currencies, exchanges or types and were excluded.'


class InstrumentSearch:
    def __init__(self, cache_dir: Path, *, market=None):
        self.market = market or market_for_cache(cache_dir)
        self.last_error = ""

    def search(self, query: str) -> list[Instrument]:
        query = query.strip()
        if not query:
            return []
        local = catalog_search(query)
        self.last_error = ""
        try:
            results = self.market.search(query, 20)
        except RejectedListings as error:
            results = SearchResults([], conflicts=error.conflicts)
        except Exception as error:
            if isinstance(error, Unavailable) and error.reason in (Failure.CONFLICT, Failure.IDENTITY):
                # With no usable live response we cannot identify the disputed
                # subset. Explicit local-only browsing remains independent.
                self.last_error = SEARCH_CONFLICT
                return SearchResults([], unscoped_conflict=True)
            self.last_error = "Live search is temporarily unavailable. Showing matching listings from the local catalog."
            if local:
                return local
            if isinstance(error, Unavailable):
                raise ConnectionError(self.last_error) from None
            raise
        results = merge_search_results(query, local, results)
        if results.conflicts:
            self.last_error = SEARCH_CONFLICT
        return results

    def details(self, listing: Instrument) -> Instrument:
        """Missing optional fields are acceptable. Contradictions stop selection."""
        if listing.isin and listing.currency:
            return listing
        try:
            details = self.market.details(listing.ticker)
        except Exception as error:
            if isinstance(error, Unavailable) and error.reason in (Failure.CONFLICT, Failure.IDENTITY):
                raise
            details = ListingDetails()
        verify_listing(_identity(listing), details, replacing=False)
        result = replace(listing, currency=listing.currency or details.currency)
        if listing.kind == "CRYPTOCURRENCY":
            return result
        # Metadata fetched for this exact ticker can provide an identifier even
        # when search suggestions omit it. Invalid provider values stay unknown.
        result = replace(result, isin=result.isin or details.isin)
        if result.isin:
            return result
        for query in dict.fromkeys([listing.ticker, listing.name]):
            try:
                with using_market(self.market):
                    candidates = verification_candidates(lookup_isin_candidates(query))
                if candidates is None:
                    return result
                # The browsing list also includes local catalogue entries, even
                # on an outage. Only returned rows can confirm a directory hint.
                confirmed = set()
                for candidate in candidates:
                    rows = self.market.search(candidate, 20)
                    if disputed_listing(result, rows, suggested=True):
                        return result
                    matches = [item for item in rows if item.ticker == listing.ticker]
                    if matches and all(
                        item.kind == listing.kind and item.isin in ('', candidate)
                        and (not item.currency or not result.currency or quote_unit(item.currency) == quote_unit(result.currency))
                        for item in matches
                    ):
                        confirmed.add(candidate)
                if confirmed:
                    return replace(result, isin=confirmed.pop()) if len(confirmed) == 1 else result
            except Exception:
                break
        return result
