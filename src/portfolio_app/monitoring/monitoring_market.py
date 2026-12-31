"""Timestamped monitoring series, isolated from valuation and existing chart caches."""
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
import json
import math
from numbers import Real
from threading import RLock
from weakref import WeakValueDictionary

import pandas as pd

from portfolio_app.market.acquisition import Provenance, preserves_order, read_source
from portfolio_app.market.contracts import Basis, DailyRequest, DailyBars
from portfolio_app.market.service import market_for, current_market
from portfolio_app.market.sessions import (
    confirmed_through, legacy_yahoo_calendar, listing_calendar, through_last_session, trading_days,
)
from portfolio_app.analytics.analytics_cache import AnalyticsCache
from portfolio_app.market.currencies import quote_unit
from portfolio_app.market.index_sources import index_etf, RETIRED_INDEX
from portfolio_app.market.listing_quality import quote_issue
from portfolio_app.monitoring.monitoring import MarketSeries, SeriesSpec, SYNTHETIC_NOTE, utc_now


def _yahoo_source(stamp):
    return Provenance('yahoo', 'Yahoo Finance', Basis.ACTIONS, stamp)


def _provider_timestamp(value):
    # yfinance may already normalize metadata epoch seconds to aware timestamps.
    return pd.to_datetime(value, unit='s' if isinstance(value, Real) else None, utc=True)


def yahoo_series(frame, metadata, basis, now):
    """Compatibility wrapper for callers supplying a historical frame."""
    regular = (metadata.get('currentTradingPeriod') or {}).get('regular') or {}
    bars = DailyBars(frame, metadata.get('currency', ''), zone=metadata.get('exchangeTimezoneName'),
                     regular_end=regular.get('end'), price=metadata.get('regularMarketPrice'),
                     price_time=metadata.get('regularMarketTime'))
    return replace(monitoring_series(bars, basis, now), source=_yahoo_source(now.isoformat()))


def monitoring_series(bars, basis, now):
    """Daily bars can still be developing. Never infer a close from fetch time."""
    frame, zone = bars.frame, bars.zone
    unit, factor = quote_unit(bars.currency)
    if len(unit) != 3 or not zone or 'Close' not in frame:
        raise ValueError('Currency, exchange timezone or closing prices are missing.')
    if isinstance(bars.source, Provenance):
        now = bars.source.as_of(now)
    local = pd.Timestamp(now).tz_convert(zone)
    frame = frame.sort_index()
    if frame.index.has_duplicates:
        raise ValueError('Duplicate trading dates')
    # Yahoo includes empty placeholders (holidays and absent bars) in max history.
    # Omit empty rows only. Handle a partial final bar explicitly below.
    empty = frame[['Open', 'High', 'Low', 'Close']].isna().all(axis=1) & frame['Volume'].fillna(0).eq(0) if all(
        c in frame for c in ('Open', 'High', 'Low', 'Close', 'Volume')) else pd.Series(False, index=frame.index)
    omitted = int(empty.sum())
    frame = frame.loc[~empty]
    calendar, _ = listing_calendar(bars)
    if calendar:
        # A non-session row must not become the adjustment anchor or count
        # towards an average. Keep an actual open session for display only.
        frame = frame.loc[trading_days(frame.index, calendar)]
    # A partial final bar must not erase the chart or authorize decisions.
    # An interior gap still invalidates the response, even for adjusted prices.
    fields = ['Close', 'Adj Close'] if basis == 'adjusted' else ['Close']
    incomplete = ''
    if len(frame) > 1 and frame[fields].iloc[-1].isna().any():
        incomplete = pd.Timestamp(frame.index[-1]).date().isoformat()
        frame = frame.iloc[:-1]
    if frame[fields].isna().any().any():
        raise ValueError('Missing closing observation in source history')
    raw = frame['Close']
    if basis == 'adjusted':
        adjusted = frame['Adj Close']
        anchor = pd.concat([raw, adjusted], axis=1).dropna().iloc[-1]
        if anchor.iloc[0] <= 0 or anchor.iloc[1] <= 0:
            raise ValueError('Invalid adjustment basis')
        # Rebase dividend-adjusted history to current quote units. Ratios remain
        # unchanged; current raw quotes and the SMA share the same scale.
        prices = adjusted * (anchor.iloc[0]/anchor.iloc[1])
    else:
        prices = raw
    end = _provider_timestamp(bars.regular_end) if bars.regular_end else None
    cutoff = now - timedelta(minutes=15)
    through = confirmed_through(bars, cutoff) if calendar else None
    current_close_confirmed = (
        end is not None and end.tz_convert(zone).date() == local.date() and end <= cutoff
        and (through is None or through >= local.date())
    )
    dates, values, complete = [], [], []
    for stamp, value in prices.items():
        day = pd.Timestamp(stamp).date()
        if day > local.date():
            continue
        if not math.isfinite(value) or value <= 0:
            raise ValueError('Invalid closing observation')
        dates.append(day.isoformat()); values.append(float(value)*factor)
        complete.append(day < local.date() or current_close_confirmed)
    quote, quote_time = bars.price, bars.price_time
    if quote is not None and quote_time:
        quote = float(quote)*factor
        if not math.isfinite(quote) or quote <= 0:
            quote = None
        stamp = _provider_timestamp(quote_time).isoformat()
    else:
        quote, stamp = None, ''
    if not dates:
        raise ValueError('No market history')
    if through is not None and not incomplete:
        # A developing bar or fresh quote may follow an entirely absent close.
        last = next((day for day, closed in zip(reversed(dates), reversed(complete)) if closed), None)
        if last:
            covered = through_last_session(date.fromisoformat(last), through, calendar)
            if covered < through:
                incomplete = (covered + timedelta(days=1)).isoformat()
    note = 'Provider observations may be delayed. Regular-session quotes only.'
    if omitted:
        note += f' {omitted} empty source rows omitted; no prices filled. Averages use available closing observations.'
    if incomplete:
        note = f'Missing closing price for {incomplete}. Showing earlier history. Alerts are paused.'
    source = getattr(bars, 'source', None)
    return MarketSeries(tuple(dates), tuple(values), tuple(complete), unit,
                        source.retrieved if source else now.isoformat(), quote, stamp,
                        'stale' if incomplete else 'valid', note, zone, source=source)


def select_series(spec, fetch, *, mode):
    """Legacy Auto rules already permitted the ETF. Exact-only rules require an edit."""
    def selected(request):
        value = fetch(request)
        if value.proxy_ticker or not value.selected_for(request):
            return MarketSeries(note='The observation does not match the selected source.')
        return value

    if not spec.symbol.startswith('MSCI:'):
        return selected(spec)
    ticker = index_etf(spec.symbol)
    if mode not in {'etf', 'auto'} or not ticker or spec.currency != spec.symbol.split(':')[-1]:
        return MarketSeries(note=RETIRED_INDEX)
    source = 'Yahoo Finance' if spec.source == 'MSCI' else spec.source
    value = selected(SeriesSpec(ticker, currency=spec.currency, source=source))
    if value.dates and value.currency != spec.currency:
        value = MarketSeries(note='ETF currency does not match the selected index.')
    return replace(value, proxy_ticker=ticker)


class MonitoringProvider:
    def __init__(self, market=None):
        self.market = market or current_market()

    def fetch(self, spec, *, now=None):
        now = now or utc_now()
        if issue := quote_issue(spec.symbol):
            raise ValueError(issue)
        bars = self.market.daily(DailyRequest(spec.symbol, Basis.ACTIONS, period='max', currency=spec.currency,
                                              include_session=True, timeout=15, pin=spec.provider_pin,
                                              required=('Adj Close',) if spec.basis == 'adjusted' else ()))
        if (getattr(bars, 'instrument', None) not in (None, spec.symbol)
                or getattr(bars, 'basis', None) not in (None, Basis.ACTIONS)):
            raise ValueError('The provider returned a different listing or price basis.')
        series = monitoring_series(bars, spec.basis, now)
        if not spec.accepts(series.source):
            raise ValueError('Could not verify the selected monitoring provider.')
        return series


class SyntheticMonitoringProvider:
    """Invented data only; no network or personal workspace reads."""
    def fetch(self, spec, *, now=None):
        now = now or utc_now()
        dates = pd.bdate_range(end=pd.Timestamp(now).date()-timedelta(days=1), periods=1600)
        values = tuple(100+i*.015+5*math.sin(i/25) for i in range(len(dates)))
        return MarketSeries(tuple(x.date().isoformat() for x in dates), values, (True,)*len(dates), spec.currency or 'EUR',
                            now.isoformat(), values[-1]*.995, now.replace(second=0, microsecond=0).isoformat(), 'valid',
                            SYNTHETIC_NOTE,
                            source=Provenance('synthetic', 'Synthetic', spec.basis, now.isoformat()))


def series_cache_key(spec):
    return 'monitoring-v2:'+json.dumps(asdict(spec), sort_keys=True)


def _read_series(spec, data):
    raw = dict(data)
    for name in ('dates', 'closes', 'complete'):
        raw[name] = tuple(raw[name])
    if 'source' not in raw:
        # Legacy v2 entries came from either the demo generator or Yahoo.
        if raw.get('note') == SYNTHETIC_NOTE:
            raw['source'] = Provenance('synthetic', 'Synthetic', spec.basis, raw['fetched_at'])
        elif spec.provider_pin == 'yahoo':
            raw['source'] = _yahoo_source(raw['fetched_at'])
    else:
        raw['source'] = read_source(raw['source'])
    return MarketSeries(**raw)


def _check_update(previous, incoming, *, legacy=False):
    """Keep every known completed session of a Max request through restarts."""
    if not preserves_order(previous.source, incoming.source):
        raise ValueError('Monitoring history predates the saved observation.')
    if previous.currency != incoming.currency or previous.timezone != incoming.timezone:
        raise ValueError('Monitoring currency or time zone changed.')
    if previous.source.coverage.venue and previous.source.coverage.venue != incoming.source.coverage.venue:
        raise ValueError('The monitoring venue changed.')
    if previous.quote is not None and incoming.quote is not None and (
            datetime.fromisoformat(incoming.quote_at) < datetime.fromisoformat(previous.quote_at)):
        raise ValueError('Monitoring quote time regressed.')
    switched = (previous.source.provider, previous.source.origin) != (incoming.source.provider, incoming.source.origin)
    completed = {day: price for day, price, closed in zip(incoming.dates, incoming.closes, incoming.complete) if closed}
    closed_days = previous.complete
    if legacy and not switched and (calendar := legacy_yahoo_calendar(incoming.source, zone=previous.timezone)):
        closed_days = trading_days(pd.DatetimeIndex(previous.dates), calendar) & previous.complete
    for day, price, closed in zip(previous.dates, previous.closes, closed_days):
        if closed and (day not in completed or switched and price != completed[day]):
            raise ValueError('Missing or conflicting completed monitoring session.')


class MonitoringMarket:
    def __init__(self, directory, *, provider=None, now=utc_now):
        self.now = now
        self.lock = RLock()
        self.source_locks = WeakValueDictionary()
        self.provider = provider or MonitoringProvider(market_for(directory))
        self.cache = AnalyticsCache(directory / '.cache' / 'monitoring', now=now)

    def get(self, spec, *, refresh=False):
        if spec.symbol.startswith('MSCI:'):
            return MarketSeries(note=RETIRED_INDEX)
        key = series_cache_key(spec)
        with self.lock:
            # Every waiting and running call keeps a strong local reference.
            source_lock = self.source_locks.setdefault(key, RLock())
        with source_lock:
            return self._get(spec, key, refresh)

    def _get(self, spec, key, refresh):
        synthetic = isinstance(self.provider, SyntheticMonitoringProvider)

        def verify(series):
            if series.proxy_ticker:
                raise ValueError('Expected an original market series.')
            if spec.currency and series.currency != spec.currency:
                raise ValueError('The source returned a different currency.')
            if synthetic:
                if not series.source or series.source.provider != 'synthetic':
                    raise ValueError('Expected synthetic observations.')
            elif not spec.accepts(series.source) or series.source.basis != Basis.ACTIONS:
                raise ValueError('Could not verify the selected monitoring provider.')
            if series.quote is not None:
                stamp = datetime.fromisoformat(series.quote_at)
                if (stamp.tzinfo is None or stamp > self.now() + timedelta(minutes=1)
                        or isinstance(series.quote, bool) or not math.isfinite(series.quote) or series.quote <= 0):
                    raise ValueError('Invalid monitoring quote.')
            if not series.dates or not len(series.dates) == len(series.closes) == len(series.complete):
                raise ValueError('Missing monitoring observations.')
            last = ''
            for day, value, closed in zip(series.dates, series.closes, series.complete):
                if (day <= last or date.fromisoformat(day).isoformat() != day or type(closed) is not bool
                        or isinstance(value, bool) or not math.isfinite(value) or value <= 0):
                    raise ValueError('Invalid monitoring observation.')
                last = day

        def validate_update(previous, incoming):
            try:
                saved = _read_series(spec, previous.data)
                verify(saved)
            except (TypeError, ValueError, KeyError, OverflowError):
                return  # Allow repair of malformed or incompatible prior evidence.
            _check_update(saved, _read_series(spec, incoming), legacy='source' not in previous.data)

        def fetch():
            series = self.provider.fetch(spec, now=self.now())
            verify(series)
            raw = asdict(series)
            # Source selection belongs to a rule, never to the shared instrument cache.
            raw.pop('proxy_ticker')
            return raw

        result = self.cache.get(key, fetch, refresh=refresh, ttl=timedelta(minutes=5),
                                preserve_updates=True, validate_update=None if synthetic else validate_update)
        if result.data is None:
            return MarketSeries(note=result.note or 'Market history unavailable.')
        try:
            series = _read_series(spec, result.data)
            if result.status != 'fresh':
                verify(series)
            if result.status == 'stale':
                series = replace(series, quality='stale', note=result.note)
            return series
        except (TypeError, ValueError, KeyError, OverflowError):
            return MarketSeries(note='Invalid monitoring cache; refresh this source.')
