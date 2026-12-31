"""On-demand listing evidence for Exposure, isolated from account valuations."""
from dataclasses import asdict
from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone
from math import isfinite

from portfolio_app.market.acquisition import read_source
from portfolio_app.market.contracts import Basis, DailyRequest, FXPair
from portfolio_app.market.conversion import check_history_unit
from portfolio_app.market.history import check_history_replacement
from portfolio_app.market.listing_quality import quote_issue
from portfolio_app.market.service import market_for, using_market
from portfolio_app.market.sessions import first_open_day, fx_closed_day, trading_days
from portfolio_app.analytics.analytics_cache import AnalyticsCache, utc_now
from portfolio_app.market.currencies import quote_unit
from portfolio_app.performance.history_valuation import closed_interval, listing_calendar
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
    if isinstance(metadata, dict):
        return venues.get((metadata.get('exchangeName'), metadata.get('exchangeTimezoneName')), '')
    return venues.get((metadata.venue, metadata.zone), '')


def _completed_day(zone, calendar, now, *, fx):
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    from portfolio_app.performance.history_valuation import exchange_calendar

    try:
        if zone.startswith(('UTC+', 'UTC-')):
            venue_zone = datetime.fromisoformat('2000-01-01T00:00:00' + zone[3:]).tzinfo
        else:
            venue_zone = ZoneInfo(zone)
    except (ValueError, ZoneInfoNotFoundError):
        # The whole labelled date must have elapsed at every possible venue.
        venue_zone = timezone(-timedelta(hours=12))
    venue_day = now.astimezone(venue_zone).date()
    if fx:
        return min(now.date(), venue_day) - timedelta(days=1)
    if calendar:
        exchange = exchange_calendar(calendar, venue_day.year)
        if exchange.is_session(str(venue_day)) and exchange.session_close(str(venue_day)).to_pydatetime() <= now:
            return venue_day
    return venue_day - timedelta(days=1)


def _could_trade(ticker, calendar, after, end):
    """Whether a not-yet-admitted date could introduce a new bar."""
    if pair := FXPair.from_key(ticker):
        day = end
        while day > after and fx_closed_day(day, pair.base, pair.target):
            day -= timedelta(days=1)
        return day > after
    if calendar:
        from portfolio_app.performance.history_valuation import exchange_calendar
        exchange = exchange_calendar(calendar, end.year)
        return not exchange.sessions_in_range(str(after + timedelta(days=1)), str(end)).empty
    return True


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
    if pair := FXPair.from_key(ticker):
        rates = {'EUR': 1., 'USD': .9, 'GBP': 1.2, 'CHF': 1.05}
        source, target = pair.base, pair.target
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
    return dict(currency='EUR', calendar='XNYS', prices=prices, splits={})


def _series_source(symbol, data):
    source = read_source(data.get('source'))
    check_history_unit(symbol, data['currency'], source, listing_basis=Basis.ACTIONS, normalized=True)
    return source


def _usable_series(symbol, data):
    if data is not None:
        try:
            _series_source(symbol, data)
        except (ValueError, KeyError, TypeError, AttributeError):
            return None
    return data


def _check_replacement(previous, incoming, since, symbol):
    """Keep the converted close, total-return close and share units together."""
    saved = previous.data
    try:
        before = _series_source(symbol, saved)
    except (ValueError, KeyError, TypeError, AttributeError):
        return  # Unrelated evidence cannot veto a repair.
    after = read_source(incoming.get('source'))
    if (any(saved.get(key) and saved[key] != incoming.get(key) for key in ('currency', 'zone', 'calendar'))
            or saved.get('through', '') > incoming.get('through', '')
            or before and (not after or before.basis != after.basis)):
        raise ValueError('Historical quote identity or coverage changed.')
    check_history_replacement(saved['prices'].items(), incoming['prices'].items(),
                              since=since, old_source=before, new_source=after)
    if 'splits' in saved:
        # A completed split affects every preceding as-traded price. A
        # different delivery cannot introduce one inside the old window.
        original = {day: ratio for day, ratio in saved['splits'].items() if day >= str(since)}
        current = incoming['splits']
        if not current.keys() >= original.keys():
            raise ValueError('Missing prior stock split.')
        if before and (before.provider, before.origin) != (after.provider, after.origin):
            last = saved.get('through') or max(saved['prices'])
            if {k: v for k, v in current.items() if str(since) <= k <= last} != original:
                raise ValueError('Conflicting split histories.')


class ContributionMarket:
    def __init__(self, directory, target, *, demo=False, start=None, observations=None):
        from portfolio_app.performance.history_observations import index_observations
        self.target, self.demo = target, demo
        self.market = None if demo else market_for(directory)
        self.observations = index_observations(observations) if observations is not None else None
        recent = date.today() - timedelta(days=380)
        self.start = recent if start is None or start >= recent + timedelta(days=10) else date(start.year - 1, 12, 1)
        self.range_key = '' if self.start == recent else str(self.start) + ':'
        self.cache = AnalyticsCache(None if demo else directory / '.cache' / 'stock-contribution')
        self.series = {}
        self.download_starts = {}
        self.notes = set()
        self.cutoffs = {}
        self.pending_end = None

    def _fetch(self, ticker, *, start=None):
        start = start or self.start
        if self.demo:
            return _demo_series(ticker, start, date.today() - timedelta(days=1))
        # A request started during trading can return its intraday bar after the bell.
        now = utc_now()
        market = self.market
        if pair := FXPair.from_key(ticker):
            bars = market.daily(DailyRequest(pair, Basis.FX, str(start)))
            frame = bars.frame
            if bars.source:
                now = bars.source.as_of(now)
            # FX has no equity bell. Wait for the labelled daily bar to finish in
            # both UTC and the timezone supplied with the provider's daily index.
            fx_zone = frame.index.tz or timezone.utc
            zone = getattr(fx_zone, 'key', None) or getattr(fx_zone, 'zone', None)
            if not zone:
                offset = fx_zone.utcoffset(None)
                zone = str(timezone(offset)) if offset is not None else str(fx_zone)
            zone = bars.zone or zone
            through = min(_completed_day(zone, '', now, fx=True), first_open_day(bars, now) - timedelta(days=1))
            rows = {str(d.date()): [float(v), float(v)] for d, v in frame['Close'].items()
                    if isfinite(v) and v > 0 and d.date() <= through}
            if not rows:
                raise ValueError('Missing historical exchange rates.')
            return dict(currency=pair.target, calendar='', zone=zone, through=str(through), prices=rows,
                        source=asdict(bars.source) if bars.source else None)
        bars = market.daily(DailyRequest(ticker, Basis.ACTIONS, str(start), required=('Adj Close', 'Stock Splits')))
        if bars.source:
            now = bars.source.as_of(now)
        frame = bars.frame
        unit, factor = quote_unit(bars.currency)
        if len(unit) != 3 or 'Adj Close' not in frame:
            raise ValueError('Missing quote currency or adjusted prices.')
        calendar = _equity_calendar(bars)
        zone = bars.zone
        through = str(_completed_day(zone, calendar, now, fx=False))
        sessions = frame.loc[trading_days(frame.index, calendar)]
        adjusted = {str(d.date()): value for d, value in sessions['Adj Close'].items()}
        rows = {day: [float(price) * factor, adjusted[day] * factor] for day, price in as_traded_prices(frame)
                if isfinite(adjusted.get(day, float('nan'))) and adjusted[day] > 0 and day <= through}
        if not rows:
            raise ValueError('Missing completed equity closes.')
        # yfinance Stock Splits is the new/old share ratio on the local ex-date.
        splits = {str(d.date()): float(ratio) for d, ratio in frame['Stock Splits'].items()
                  if ratio and ratio != 1 and str(d.date()) <= through}
        return dict(currency=unit, calendar=calendar, zone=zone, through=through, prices=rows, splits=splits,
                    source=asdict(bars.source) if bars.source else None)

    def _listing(self, isin):
        from portfolio_app.market.instruments import lookup_isin_candidates, valid_isin
        if not valid_isin(isin):
            raise ValueError('Invalid security identifier.')
        matches = self.market.search(isin, 3)
        equities = [item for item in matches if item.kind == 'EQUITY' and not quote_issue(item.ticker)]
        for listing in equities:
            if listing.isin == isin:
                return {'ticker': listing.ticker, 'isin': isin, 'verification': 'listing metadata'}
        for listing in equities:
            if listing.isin:
                continue
            # The yfinance .isin property permits loose name matches. Require
            # one independent, exact-symbol directory row for this equity.
            try:
                with using_market(self.market):
                    candidates = lookup_isin_candidates(listing.ticker, exact_stock_symbol=listing.ticker)
            except (OSError, ValueError):
                continue
            if candidates == [isin]:
                return {'ticker': listing.ticker, 'isin': isin, 'verification': 'exact equity symbol and ISIN'}
        raise ValueError('No verified equity listing.')

    def _series(self, ticker, *, start=None):
        start = start or self.start
        if ticker not in self.series or start < self.download_starts.get(ticker, date.min):
            symbol = ticker
            if ticker.startswith('local:'):
                if not self.demo:
                    self.notes.add('A fund constituent has only an issuer-local ticker. Its market listing is unverified.')
                    return None, []
                symbol = ticker.removeprefix('local:')
            if ticker.startswith('isin:'):
                isin = ticker[5:]
                if self.demo:
                    symbol = isin
                else:
                    result = self.cache.get('verified-listing:' + isin, lambda: self._listing(isin),
                                            preserve_updates=True)
                    # Preserve the last confirmed mapping on disk during an
                    # outage, but never silently re-certify a stale identity.
                    evidence = result.data or {}
                    symbol = evidence.get('ticker', '') if (
                        result.status in {'fresh', 'cached'} and evidence.get('isin', isin) == isin) else ''
                    if not isinstance(symbol, str) or not symbol.strip():
                        symbol = ''
                        self.notes.add('A security listing could not be verified. Its contribution is unavailable.')
            # A saved ISIN mapping can predate an exclusion. Never revive
            # an excluded listing from its warm prices or split records.
            if symbol and (issue := quote_issue(symbol)):
                self.notes.add(issue)
                symbol = ''

            def fetch():
                data = self._fetch(symbol) if start == self.start else self._fetch(symbol, start=start)
                _series_source(symbol, data)
                return data

            data = None
            if symbol:
                range_key = self.range_key if start == self.start else str(start) + ':'
                key = 'prices-units-v5:' + range_key + symbol
                result, due = self.cache.cached(key)
                data = _usable_series(symbol, result.data)
                repair = data is None and result.data is not None and result.status == 'cached'
                now = utc_now()
                cutoff = self._cutoff(data, ticker, now)
                newly_completed = (cutoff is not None and result.status == 'cached' and data['through'] < str(cutoff)
                                   and _could_trade(ticker, data['calendar'], date.fromisoformat(data['through']), cutoff))
                if due or newly_completed or repair:
                    result = self.cache.get(key, fetch, refresh=newly_completed or repair, preserve_updates=True,
                                            validate_update=lambda old, new: _check_replacement(old, new, start, symbol))
                    data = _usable_series(symbol, result.data)
                    cutoff = self._cutoff(data, ticker, utc_now())
                if result.status == 'stale' and data:
                    self.notes.add('The refresh failed. Contribution estimates use saved market observations.')
                self.cutoffs[ticker] = cutoff
            self.download_starts[ticker] = start
            self.series[ticker] = (data, sorted(data['prices'])) if data else (None, [])
        return self.series[ticker]

    @staticmethod
    def _cutoff(data, ticker, now):
        if data and 'through' in data:
            return _completed_day(data['zone'], data['calendar'], now, fx=FXPair.from_key(ticker) is not None)
        return None

    def completed_through(self, ticker, day):
        """Date admissible at the venue, independent of how much history a feed actually supplied."""
        cutoff = self.cutoffs.get(ticker)
        if cutoff is None or day <= cutoff:
            return day
        data, _ = self.series[ticker]
        # A local calendar day may already be settled by a verified market closure.
        return cutoff if _could_trade(ticker, data['calendar'], cutoff, day) else day

    def _missing_close(self, ticker, day):
        through = self.completed_through(ticker, day)
        if through < day:
            self.pending_end = min(through, self.pending_end or through)

    def unit_splits(self, ticker, anchor, end):
        """Cover the owned units back to their balance anchor, independently of the visible window."""
        start = self.start
        if anchor <= start + timedelta(days=7):
            start = min(start, date(anchor.year - 1, 12, 1))
        data, stamps = self._series(ticker, start=start)
        if not data or not stamps or 'splits' not in data:
            return None
        from portfolio_app.performance.history_valuation import exchange_calendar
        first, last = date.fromisoformat(stamps[0]), date.fromisoformat(stamps[-1])
        actions = {date.fromisoformat(d): ratio for d, ratio in data['splits'].items()}
        calendar = data['calendar']
        if last < end and calendar:
            exchange = exchange_calendar(calendar, last.year)
            if exchange.is_session(str(last)):
                next_session = exchange.next_session(str(last)).date()
                last = min(end, next_session - timedelta(days=1))
        # A clipped feed can lose the split itself together with the day’s bar.
        # Check continuity since the balance anchor, including before the chart.
        known = data['prices'].keys() | data['splits'].keys()
        missing = set()
        low, high = max(anchor, first), min(end, last)
        for year in range(low.year, high.year + 1):
            left, right = max(low, date(year, 1, 1)), min(high, date(year, 12, 31))
            if left > right:
                continue
            if calendar:
                try:
                    sessions = exchange_calendar(calendar, year).sessions_in_range(str(left), str(right))
                    missing.update(d.date() for d in sessions if str(d.date()) not in known)
                    continue
                except (KeyError, ValueError, OverflowError):
                    # Some exchange holiday schedules cover fewer years than the price feed.
                    pass
            day = left
            while day <= right:
                if str(day) not in known:
                    missing.add(day)
                day += timedelta(days=1)
        return first, last, actions, missing

    def _quote(self, ticker, day, *, fx=False):
        data, stamps = self._series(ticker)
        stamp = str(day)
        previous = bisect_right(stamps, stamp) - 1
        if previous < 0:
            return None
        observed = stamps[previous]
        if observed != stamp:
            if fx:
                pair = FXPair.from_key(ticker)
                if pair is None:
                    return None
                while fx_closed_day(day, pair.base, pair.target):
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
        else:
            self._missing_close(ticker, day)
        self.notes.add('A listing, closing price or exchange rate is missing.')
        return None

    def fx(self, unit, day):
        if unit == self.target:
            return 1.
        if self.observations is not None:
            from portfolio_app.performance.history_valuation import valuation_fx_quotes
            saved, _ = valuation_fx_quotes(self.observations, unit, self.target, str(day))
            if saved is not None:
                return float(saved)
        quote = self._quote(FXPair(unit, self.target).key, day, fx=True)
        if quote and quote[1] == self.target:
            return quote[0][0]
        inverse = self._quote(FXPair(self.target, unit).key, day, fx=True)
        if inverse and inverse[1] == unit and inverse[0][0] > 0:
            return 1. / inverse[0][0]
        self._missing_close(FXPair(unit, self.target).key, day)
        self._missing_close(FXPair(self.target, unit).key, day)
        return None

    def price(self, ticker, day):
        return self._converted(ticker, day, 0)

    def change(self, ticker, opening, closing):
        first = self._converted(ticker, opening, 1)
        last = self._converted(ticker, closing, 1)
        return last / first - 1 if first and last else None
