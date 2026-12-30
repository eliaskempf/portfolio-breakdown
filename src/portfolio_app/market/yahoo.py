"""The yfinance boundary. No portfolio, account or ledger data enters this module."""
from __future__ import annotations

from dataclasses import replace
import os
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING

from portfolio_app.market.contracts import Basis, DailyBars, DailyRequest, FXPair, ListingDetails, OptionChain
from portfolio_app.market.listing_quality import quote_issue

if TYPE_CHECKING:
    from portfolio_app.analytics.fundamentals import Fundamentals
    from portfolio_app.market.instruments import Instrument


def provider_cache() -> Path:
    from portfolio_app.settings import state_path

    # yfinance owns these SQLite files. Never put session cookies into a
    # portable portfolio or point a process-global setting at the last search.
    return state_path() / 'provider-cache' / str(os.getpid())


_lock = RLock()
_configured = None


def _sdk():
    global _configured
    import yfinance as yf
    with _lock:
        if _configured != os.getpid():
            location = provider_cache()
            location.mkdir(parents=True, exist_ok=True)
            yf.set_tz_cache_location(str(location))
            # The SDK settings are process-global. Configure once, before
            # creating any ticker, so concurrent jobs cannot hide failures.
            yf.config.debug.hide_exceptions = False
            yf.config.network.retries = 0
            _configured = os.getpid()
    return yf


def fx_symbol(pair: FXPair) -> str:
    return f'{pair.base}{pair.target}=X'


class YahooAdapter:
    """No hidden feature or workspace cache. A factory permits completely offline tests."""

    def __init__(self, factory=None):
        self._factory = factory

    def _ticker(self, symbol):
        return (self._factory or _sdk().Ticker)(symbol)

    def daily(self, request: DailyRequest) -> DailyBars:
        pair = request.instrument if isinstance(request.instrument, FXPair) else None
        symbol = fx_symbol(pair) if pair else request.instrument
        if issue := quote_issue(symbol):
            raise ValueError(issue)
        ticker = self._ticker(symbol)
        kwargs = {'auto_adjust': request.basis == Basis.ADJUSTED,
                  'actions': request.basis in (Basis.ACTIONS, Basis.DIVIDENDS),
                  'timeout': request.timeout, 'interval': '1d'}
        if request.period:
            kwargs['period'] = request.period
        else:
            kwargs['start'] = request.start
            if request.end:
                kwargs['end'] = request.end
        if request.basis == Basis.ACTIONS:
            kwargs.update(back_adjust=False, repair=False)
        if request.include_session:
            kwargs['keepna'] = True
        frame = ticker.history(**kwargs)
        if pair:
            return DailyBars(frame, pair.target)
        if request.basis == Basis.PREMIUM and frame.empty:
            return DailyBars(frame, '')
        # Access individual keys only. Enumerating this lazy object triggers
        # unrelated requests for intraday trading periods.
        meta = ticker.history_metadata
        currency = meta.get('currency') or ''
        venue = meta.get('exchangeName') or ''
        zone = meta.get('exchangeTimezoneName') or ''
        if not request.include_session:
            return DailyBars(frame, currency, venue, zone)
        regular = (meta.get('currentTradingPeriod') or {}).get('regular') or {}
        price, stamp = meta.get('regularMarketPrice'), meta.get('regularMarketTime')
        if not stamp:
            try:
                info = ticker.get_info() or {}
            except Exception:
                info = {}  # Completed history is still useful.
            price = info.get('regularMarketPrice', price)
            stamp = info.get('regularMarketTime')
        return DailyBars(frame, currency, venue, zone, regular.get('end'), price, stamp)

    def search(self, query: str, limit: int = 20) -> list[Instrument]:
        from portfolio_app.market.instruments import normalize_results

        result = _sdk().Search(query, max_results=limit, news_count=0, lists_count=0,
                               include_cb=False, timeout=10)
        return normalize_results(result.quotes)

    def details(self, ticker: str) -> ListingDetails:
        from portfolio_app.market.instruments import valid_isin

        info = self._ticker(ticker).get_info() or {}
        if str(info.get('symbol', ticker)).upper() != ticker.upper():
            raise ValueError('Provider returned a different listing')
        return ListingDetails(str(info.get('currency') or ''), valid_isin(info.get('isin')))

    def fundamentals(self, ticker: str) -> Fundamentals:
        from portfolio_app.analytics.fundamentals import normalize_info

        instrument = self._ticker(ticker)
        info = instrument.get_info()
        if not info or not info.get('quoteType'):
            raise ValueError('No fundamentals returned')
        if str(info.get('symbol', ticker)).upper() != ticker.upper():
            raise ValueError('Provider returned a different listing')
        extra = {}
        note = ''
        if info.get('quoteType') == 'ETF':
            try:
                data = instrument.get_funds_data()
                operations, equity = data.fund_operations, data.equity_holdings
                for frame, row, key in ((operations, 'Annual Report Expense Ratio', 'fee'),
                                        (equity, 'Price/Earnings', 'fund_pe'), (equity, 'Price/Book', 'fund_pb')):
                    if ticker in frame and row in frame.index:
                        extra[key] = frame.at[row, ticker]
            except Exception:
                note = 'Some fund statistics are unavailable.'
        return replace(normalize_info(ticker, info, extra), note=note)

    def expiries(self, ticker: str) -> tuple[str, ...]:
        return tuple(self._ticker(ticker).options)

    def chain(self, ticker: str, expiry: str) -> OptionChain:
        value = self._ticker(ticker).option_chain(expiry)
        underlying = value.underlying or {}
        if str(underlying.get('symbol', ticker)).upper() != ticker.upper():
            raise ValueError('Option chain has the wrong underlying.')
        return OptionChain(value.calls, value.puts, underlying)
