"""On-demand listing evidence for Exposure, isolated from account valuations."""
from bisect import bisect_right
from datetime import date, timedelta
from math import isfinite

from portfolio_app.analytics.analytics_cache import AnalyticsCache
from portfolio_app.analytics.risk_data import DemoRiskHistoryProvider
from portfolio_app.market.currencies import quote_unit
from portfolio_app.performance.history_valuation import closed_interval, fx_closed_day, listing_calendar
from portfolio_app.performance.personal_market import as_traded_prices


def saved_opening_prices(books, store, currency):
    """Prefer a dated, as-traded close recorded for the position or its instrument."""
    from portfolio_app.ledger.security_history import selected_events
    from portfolio_app.performance.history_observations import index_observations
    from portfolio_app.performance.history_valuation import price_at, valuation_fx_quotes
    observations = index_observations(store)
    events = {position: selected_events(book) for position, book in books.items()}

    def price(position, day):
        stamp = str(day)
        quote = price_at(observations, (position, books[position].instrument_id), stamp, events=events[position])
        if quote:
            fx, _ = valuation_fx_quotes(observations, quote.currency, currency, stamp)
            if fx is not None:
                return float(quote.amount * fx)
        return None
    return price


class ContributionMarket:
    def __init__(self, directory, target, *, demo=False, start=None):
        self.target, self.demo = target, demo
        recent = date.today() - timedelta(days=380)
        self.start = recent if start is None or start >= recent + timedelta(days=10) else date(start.year - 1, 12, 1)
        self.range_key = '' if self.start == recent else str(self.start) + ':'
        self.cache = AnalyticsCache(None if demo else directory / '.cache' / 'stock-contribution')
        self.series = {}
        self.notes = set()

    def _fetch(self, ticker):
        if self.demo:
            sample = DemoRiskHistoryProvider().fetch(ticker, 1)
            if ticker.endswith('=X'):
                # Demo funds quote in EUR. The fixed rates have no market-data dependency.
                rates = {'EUR': 1., 'USD': .9, 'GBP': 1.2, 'CHF': 1.05}
                source, target = ticker[:3], ticker[3:6]
                rate = rates[source] / rates[target]
                return dict(currency=target, calendar='', prices={str(day.date()): [rate, rate] for day in sample.prices.index})
            rows = {str(day.date()): [value, value] for day, value in sample.prices.items()}
            return dict(currency=sample.currency, calendar='XNYS', prices=rows)
        import yfinance as yf
        instrument = yf.Ticker(ticker)
        frame = instrument.history(start=str(self.start), auto_adjust=False, back_adjust=False, actions=True,
                                   repair=False, timeout=10, raise_errors=True)
        meta = instrument.history_metadata
        unit, factor = quote_unit(meta.get('currency', ''))
        if len(unit) != 3 or 'Adj Close' not in frame:
            raise ValueError('Missing quote currency or adjusted prices.')
        adjusted = {str(d.date()): value for d, value in frame['Adj Close'].items()}
        rows = {day: [float(price) * factor, adjusted[day] * factor] for day, price in as_traded_prices(frame)
                if isfinite(adjusted.get(day, float('nan'))) and adjusted[day] > 0 and day < str(date.today())}
        return dict(currency=unit, calendar=listing_calendar(meta)[0], prices=rows)

    def _listing(self, isin):
        import yfinance as yf
        from portfolio_app.market.instruments import normalize_results, valid_isin
        if not valid_isin(isin):
            raise ValueError('Invalid security identifier.')
        matches = normalize_results(yf.Search(isin, max_results=3, news_count=0, lists_count=0, timeout=10).quotes)
        for listing in matches:
            if listing.kind == 'EQUITY' and (listing.isin or yf.Ticker(listing.ticker).isin) == isin:
                return {'ticker': listing.ticker}
        raise ValueError('No verified equity listing.')

    def _series(self, ticker):
        if ticker not in self.series:
            symbol = ticker
            if ticker.startswith('isin:'):
                isin = ticker[5:]
                if self.demo:
                    symbol = isin
                else:
                    result = self.cache.get(ticker, lambda: self._listing(isin))
                    symbol = (result.data or {}).get('ticker', '')
            data = self.cache.get('prices:' + self.range_key + symbol, lambda: self._fetch(symbol)).data if symbol else None
            self.series[ticker] = (data, sorted(data['prices'])) if data else (None, [])
        return self.series[ticker]

    def _quote(self, ticker, day, *, fx=False):
        data, stamps = self._series(ticker)
        stamp = str(day)
        previous = bisect_right(stamps, stamp) - 1
        if previous < 0:
            return None
        observed = stamps[previous]
        if observed != stamp:
            if fx:
                while fx_closed_day(day, ticker[:3], ticker[3:6]):
                    day -= timedelta(days=1)
                if str(day) != observed:
                    return None
            elif not data['calendar'] or not closed_interval(data['calendar'], observed, stamp):
                return None
        return data['prices'][observed], data['currency']

    def _converted(self, ticker, day, field):
        record = self._quote(ticker, day)
        if record:
            prices, unit = record
            if unit == self.target:
                return prices[field]
            fx = self._quote(unit + self.target + '=X', day, fx=True)
            if fx and fx[1] == self.target:
                return prices[field] * fx[0][0]
        self.notes.add('A listing, closing price or exchange rate is missing.')
        return None

    def fx(self, unit, day):
        if unit == self.target:
            return 1.
        quote = self._quote(unit + self.target + '=X', day, fx=True)
        return quote[0][0] if quote and quote[1] == self.target else None

    def price(self, ticker, day):
        return self._converted(ticker, day, 0)

    def change(self, ticker, opening, closing):
        first = self._converted(ticker, opening, 1)
        last = self._converted(ticker, closing, 1)
        return last / first - 1 if first and last else None
