"""Verify listed option terms before an external price can identify a series."""
from datetime import date
from decimal import Decimal, InvalidOperation
import re

from portfolio_app.market.acquisition import Failure, Unavailable
from portfolio_app.market.contracts import OptionChain


_OCC = re.compile(r'(.*?)([0-9]{6})([A-Za-z])([0-9]{8})')


def matches_symbol(symbol, listing, expiry, right, strike):
    """Compare OCC fields exactly. An opaque provider ID has no fields to infer."""
    if not isinstance(symbol, str) or not symbol or symbol != symbol.strip():
        return False
    try:
        amount = Decimal(str(strike))
        if not amount.is_finite() or amount <= 0:
            return False
        match = _OCC.fullmatch(symbol)
        if not match:
            return True
        root, day, side, digits = match.groups()
        # A padded root may contain trailing spaces. Digits and share-class
        # punctuation are significant, including adjusted deliverable suffixes.
        return (
            root.rstrip(' ').upper() == listing.upper()
            and date.fromisoformat('20' + day).isoformat() == expiry
            and {'C': 'call', 'P': 'put'}.get(side.upper()) == right
            and Decimal(digits[:-3] + '.' + digits[-3:]) == amount
        )
    except (InvalidOperation, ValueError):
        return False


def matches_contract(contract):
    """Automatic delivery covers the terms represented by chain discovery."""
    return (contract.revision == 'standard' and contract.multiplier == 100
            and contract.exercise == 'american' and contract.settlement == 'physical'
            and matches_symbol(contract.provider_symbol, contract.listing, contract.expiry, contract.right, contract.strike))


def series_by_symbol(series):
    """A provider ID cannot identify two distinct series, even across maturities."""
    symbols = {}
    for c in series:
        key = c.provider_symbol
        if key and symbols.setdefault(key, c) != c:
            symbols[key] = None
    return symbols


def automatic_listings(series):
    """Resolve the whole book once before selecting daily prices."""
    return {c.id: symbol for symbol, c in series_by_symbol(series).items() if c and matches_contract(c)}


def matches_close(row, contract, listings):
    """A manual confirmation identifies the contract directly, including nonstandard terms."""
    return (row.subject == contract.id and row.currency == contract.currency and not row.target
            and (row.manual or row.listing == listings.get(contract.id)))


def verified_chain(chain, listing, expiry):
    """Keep compatible rows in a mixed regular and adjusted chain."""
    underlying = chain.underlying or {}
    if (str(underlying.get('symbol', listing)).upper() != listing.upper()
            or getattr(chain, 'expiry', expiry) != expiry):
        raise Unavailable(Failure.CONFLICT)
    seen = set()

    def filter_rows(table, right):
        if table is None or table.empty:
            return table
        if not table.columns.is_unique or not {'contractSymbol', 'strike', 'currency', 'contractSize'} <= set(table):
            raise Unavailable(Failure.INCOMPLETE)
        keep = []
        for symbol, strike, unit, size in zip(table.contractSymbol, table.strike, table.currency, table.contractSize):
            if not isinstance(symbol, str) or not symbol or symbol in seen:
                raise Unavailable(Failure.CONFLICT)
            seen.add(symbol)
            keep.append(bool(isinstance(unit, str) and re.fullmatch('[A-Z]{3}', unit)
                             and isinstance(size, str) and size == 'REGULAR'
                             and matches_symbol(symbol, listing, expiry, right, strike)))
        return table if all(keep) else table.loc[keep]

    calls = filter_rows(chain.calls, 'call')
    puts = filter_rows(chain.puts, 'put')
    if all(t is None or t.empty for t in (calls, puts)):
        raise Unavailable(Failure.CONFLICT if seen else Failure.MISSING)
    return OptionChain(calls, puts, underlying, expiry, getattr(chain, 'source', None))
