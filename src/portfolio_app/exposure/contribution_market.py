"""On-demand listing evidence for Exposure, isolated from account valuations."""
from bisect import bisect_right
from datetime import date, timedelta, timezone
from math import isfinite

from portfolio_app.analytics.analytics_cache import AnalyticsCache, utc_now
from portfolio_app.market.currencies import quote_unit
from portfolio_app.performance.history_valuation import closed_interval, fx_closed_day, listing_calendar
from portfolio_app.performance.personal_market import as_traded_prices


def _equity_calendar(metadata):
    calendar, _ = listing_calendar(metadata)
    if calendar:
        return calendar
    # Match the provider's listing venue AND timezone before carrying a close.
    venues = {
        ('JPX', 'Asia/Tokyo'): 'XTKS', ('TOR', 'America/Toronto'): 'XTSE',
        ('ASX', 'Australia/Sydney'): 'XASX', ('HKG', 'Asia/Hong_Kong'): 'XHKG',
        ('TAI', 'Asia/Taipei'): 'XTAI', ('KSC', 'Asia/Seoul'): 'XKRX',
        ('SHH', 'Asia/Shanghai'): 'XSHG',
    }
    return venues.get((metadata.get('exchangeName'), metadata.get('exchangeTimezoneName')), '')


def _completed_equity_day(metadata, calendar, now):
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    from portfolio_app.performance.history_valuation import exchange_calendar

    try:
        venue_zone = ZoneInfo(metadata.get('exchangeTimezoneName') or '')
    except (ValueError, ZoneInfoNotFoundError):
        # The whole labelled date must have elapsed at every possible venue.
        venue_zone = timezone(-timedelta(hours=12))
    venue_day = now.astimezone(venue_zone).date()
    if calendar:
        exchange = exchange_calendar(calendar, venue_day.year)
        if exchange.is_session(str(venue_day)) and exchange.session_close(str(venue_day)).to_pydatetime() <= now:
            return venue_day
    return venue_day - timedelta(days=1)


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


def _demo_series(ticker, start, end):
    from hashlib import sha256
    from math import exp, sin

    from portfolio_app.performance.history_valuation import exchange_calendar

    prices = {}
    if ticker.endswith('=X'):
        rates = {'EUR': 1., 'USD': .9, 'GBP': 1.2, 'CHF': 1.05}
        source, target = ticker[:3], ticker[3:6]
        rate = rates[source] / rates[target]
        day = start
        while day <= end:
            if not fx_closed_day(day, source, target):
                prices[str(day)] = [rate, rate]
            day += timedelta(days=1)
        return dict(currency=target, calendar='', prices=prices)

    # Every exchange session has the same invented close across all viewing windows.
    phase = int.from_bytes(sha256(ticker.encode()).digest()[:2], 'big') / 1000
    for year in range(start.year, end.year + 1):
        first = max(start, date(year, 1, 1))
        last = min(end, date(year, 12, 31))
        sessions = exchange_calendar('XNYS', year).sessions_in_range(str(first), str(last))
        for stamp in sessions:
            day = stamp.date()
            t = (day - date(2020, 1, 1)).days
            value = 100 * exp(.00005 * t + .13 * sin(t / 94 + phase) + .025 * sin(t / 11 + phase))
            prices[str(day)] = [value, value]
    return dict(currency='EUR', calendar='XNYS', prices=prices)


class ContributionMarket:
    def __init__(self, directory, target, *, demo=False, start=None, observations=None):
        from portfolio_app.performance.history_observations import index_observations
        self.target, self.demo = target, demo
        self.observations = index_observations(observations) if observations is not None else None
        recent = date.today() - timedelta(days=380)
        self.start = recent if start is None or start >= recent + timedelta(days=10) else date(start.year - 1, 12, 1)
        self.range_key = '' if self.start == recent else str(self.start) + ':'
        self.cache = AnalyticsCache(None if demo else directory / '.cache' / 'stock-contribution')
        self.series = {}
        self.notes = set()

    def _fetch(self, ticker):
        if self.demo:
            return _demo_series(ticker, self.start, date.today() - timedelta(days=1))
        import yfinance as yf
        # A request started during trading can return its intraday bar after the bell.
        now = utc_now()
        instrument = yf.Ticker(ticker)
        if ticker.endswith('=X'):
            frame = instrument.history(start=str(self.start), auto_adjust=False, actions=False,
                                       repair=False, timeout=10, raise_errors=True)
            # FX has no equity bell. Wait for the labelled daily bar to finish in
            # both UTC and the timezone supplied with the provider's daily index.
            fx_zone = frame.index.tz or timezone.utc
            first_open_day = min(now.date(), now.astimezone(fx_zone).date())
            rows = {str(d.date()): [float(v), float(v)] for d, v in frame['Close'].items()
                    if isfinite(v) and v > 0 and d.date() < first_open_day}
            if not rows:
                raise ValueError('Missing historical exchange rates.')
            return dict(currency=ticker[3:6], calendar='', prices=rows)
        frame = instrument.history(start=str(self.start), auto_adjust=False, back_adjust=False, actions=True,
                                   repair=False, timeout=10, raise_errors=True)
        meta = instrument.history_metadata
        unit, factor = quote_unit(meta.get('currency', ''))
        if len(unit) != 3 or 'Adj Close' not in frame:
            raise ValueError('Missing quote currency or adjusted prices.')
        calendar = _equity_calendar(meta)
        through = str(_completed_equity_day(meta, calendar, now))
        adjusted = {str(d.date()): value for d, value in frame['Adj Close'].items()}
        rows = {day: [float(price) * factor, adjusted[day] * factor] for day, price in as_traded_prices(frame)
                if isfinite(adjusted.get(day, float('nan'))) and adjusted[day] > 0 and day <= through}
        if not rows:
            raise ValueError('Missing completed equity closes.')
        return dict(currency=unit, calendar=calendar, prices=rows)

    def _listing(self, isin):
        import yfinance as yf
        from portfolio_app.market.instruments import lookup_isin_candidates, normalize_results, valid_isin
        if not valid_isin(isin):
            raise ValueError('Invalid security identifier.')
        matches = normalize_results(yf.Search(isin, max_results=3, news_count=0, lists_count=0, timeout=10).quotes)
        equities = [item for item in matches if item.kind == 'EQUITY']
        for listing in equities:
            if listing.isin == isin:
                return {'ticker': listing.ticker}
        for listing in equities:
            if listing.isin:
                continue
            # The yfinance .isin property permits loose name matches. Require
            # one independent, exact-symbol directory row for this equity.
            try:
                candidates = lookup_isin_candidates(listing.ticker, exact_stock_symbol=listing.ticker)
            except (OSError, ValueError):
                continue
            if candidates == [isin]:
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
                    result = self.cache.get('verified-listing:' + isin, lambda: self._listing(isin))
                    symbol = (result.data or {}).get('ticker', '')
            data = self.cache.get('prices-completed-v3:' + self.range_key + symbol, lambda: self._fetch(symbol)).data if symbol else None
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
            fx = self.fx(unit, day)
            if fx is not None:
                return prices[field] * fx
        self.notes.add('A listing, closing price or exchange rate is missing.')
        return None

    def fx(self, unit, day):
        if unit == self.target:
            return 1.
        if self.observations is not None:
            from portfolio_app.performance.history_observations import rate
            saved = rate(self.observations, unit, self.target, str(day), side='close')
            if saved is not None:
                return float(saved)
        quote = self._quote(unit + self.target + '=X', day, fx=True)
        if quote and quote[1] == self.target:
            return quote[0][0]
        inverse = self._quote(self.target + unit + '=X', day, fx=True)
        if inverse and inverse[1] == unit and inverse[0][0] > 0:
            return 1. / inverse[0][0]
        return None

    def price(self, ticker, day):
        return self._converted(ticker, day, 0)

    def change(self, ticker, opening, closing):
        first = self._converted(ticker, opening, 1)
        last = self._converted(ticker, closing, 1)
        return last / first - 1 if first and last else None
