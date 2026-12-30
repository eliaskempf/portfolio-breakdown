"""Timestamped monitoring series, isolated from valuation and existing chart caches."""
from dataclasses import asdict, replace
from datetime import timedelta
import json
import math
from numbers import Real
from threading import RLock

import pandas as pd

from portfolio_app.analytics.analytics_cache import AnalyticsCache
from portfolio_app.market.currencies import quote_unit
from portfolio_app.market.index_sources import index_etf, select_history
from portfolio_app.market.listing_quality import quote_issue
from portfolio_app.monitoring.monitoring import MarketSeries, SeriesSpec, utc_now


def _provider_timestamp(value):
    # yfinance may already normalize metadata epoch seconds to aware timestamps.
    return pd.to_datetime(value, unit='s' if isinstance(value, Real) else None, utc=True)


def yahoo_series(frame, metadata, basis, now):
    """Daily bars can still be developing. Never infer a close from fetch time."""
    unit, factor = quote_unit(metadata.get('currency', ''))
    zone = metadata.get('exchangeTimezoneName')
    if len(unit) != 3 or not zone or 'Close' not in frame:
        raise ValueError('Currency, exchange timezone or closing prices are missing.')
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
    regular = (metadata.get('currentTradingPeriod') or {}).get('regular') or {}
    end = _provider_timestamp(regular['end']) if regular.get('end') else None
    current_close_confirmed = end is not None and end.tz_convert(zone).date() == local.date() and pd.Timestamp(now) >= end+pd.Timedelta(minutes=15)
    dates, values, complete = [], [], []
    for stamp, value in prices.items():
        day = pd.Timestamp(stamp).date()
        if day > local.date():
            continue
        if not math.isfinite(value) or value <= 0:
            raise ValueError('Invalid closing observation')
        dates.append(day.isoformat()); values.append(float(value)*factor)
        complete.append(day < local.date() or current_close_confirmed)
    quote = metadata.get('regularMarketPrice')
    quote_time = metadata.get('regularMarketTime')
    if quote is not None and quote_time:
        quote = float(quote)*factor
        if not math.isfinite(quote) or quote <= 0:
            quote = None
        stamp = _provider_timestamp(quote_time).isoformat()
    else:
        quote, stamp = None, ''
    if not dates:
        raise ValueError('No market history')
    note = 'Provider observations may be delayed. Regular-session quotes only.'
    if omitted:
        note += f' {omitted} empty source rows omitted; no prices filled. Averages use available closing observations.'
    if incomplete:
        note = f'Missing closing price for {incomplete}. Showing earlier history. Alerts are paused.'
    return MarketSeries(tuple(dates), tuple(values), tuple(complete), unit, now.isoformat(), quote, stamp,
                        'stale' if incomplete else 'valid', note, zone)


def select_series(spec, fetch, *, mode, max_age_minutes, now):
    """Resolve the rule's source without caching a proxy under the original identity."""
    ticker = index_etf(spec.symbol)
    if mode == 'direct':
        return fetch(spec)
    if not ticker or spec.currency != spec.symbol.split(':')[-1]:
        raise ValueError('Unsupported ETF comparison.')

    def usable(series):
        if series.quality != 'valid' or series.currency != spec.currency or not series.dates:
            return False
        stamp = pd.Timestamp(series.dates[-1]).tz_localize(series.timezone)
        return timedelta(0) <= pd.Timestamp(now) - stamp <= timedelta(minutes=max_age_minutes)

    def proxy():
        value = fetch(SeriesSpec(ticker, currency=spec.currency))
        if value.dates and value.currency != spec.currency:
            value = MarketSeries(note='ETF currency does not match the selected index.')
        return replace(value, proxy_ticker=ticker)

    selected, _ = select_history(mode, lambda: fetch(spec), proxy, usable)
    if mode == 'auto' and not selected.dates:
        original = fetch(spec)
        if original.dates and original.currency == spec.currency:
            return replace(original, quality='stale',
                           note=f'Index and ETF proxy {ticker} unavailable. Showing saved index history.')
    return selected


class MonitoringProvider:
    def fetch(self, spec, *, now=None):
        now = now or utc_now()
        if spec.symbol.startswith('MSCI:'):
            from portfolio_app.market.msci_history import MarketHistoryProvider
            result = MarketHistoryProvider().history(spec.symbol, 'max')
            return MarketSeries(result.dates, result.prices, (True,)*len(result.dates), result.currency,
                                now.isoformat(), quality='valid', note=result.note)
        if issue := quote_issue(spec.symbol):
            raise ValueError(issue)
        import yfinance as yf
        instrument = yf.Ticker(spec.symbol)
        frame = instrument.history(period='max', interval='1d', auto_adjust=False, actions=True, keepna=True, timeout=15)
        source = instrument.history_metadata
        # Do not enumerate this lazy mapping: that fetches unrelated intraday
        # tradingPeriods and can fail even when daily history is complete.
        metadata = {key: source.get(key) for key in ('currency', 'exchangeTimezoneName',
                    'currentTradingPeriod', 'regularMarketPrice', 'regularMarketTime')}
        # Only the quote endpoint provides an actual observation timestamp on
        # sources whose daily chart metadata omits regularMarketTime.
        if not metadata.get('regularMarketTime'):
            try:
                info = instrument.get_info()
            except Exception:
                info = {}  # Daily history remains usable without intraday metadata.
            for key in ('regularMarketTime', 'regularMarketPrice'):
                if key in info:
                    metadata[key] = info[key]
        return yahoo_series(frame, metadata, spec.basis, now)


class SyntheticMonitoringProvider:
    """Invented data only; no network or personal workspace reads."""
    def fetch(self, spec, *, now=None):
        now = now or utc_now()
        dates = pd.bdate_range(end=pd.Timestamp(now).date()-timedelta(days=1), periods=1600)
        values = tuple(100+i*.015+5*math.sin(i/25) for i in range(len(dates)))
        return MarketSeries(tuple(x.date().isoformat() for x in dates), values, (True,)*len(dates), spec.currency or 'EUR',
                            now.isoformat(), values[-1]*.995, now.replace(second=0, microsecond=0).isoformat(), 'valid', 'Synthetic invented market observations')


def series_cache_key(spec):
    return 'monitoring-v2:'+json.dumps(asdict(spec), sort_keys=True)


class MonitoringMarket:
    def __init__(self, directory, *, provider=None, now=utc_now):
        self.now = now
        self.lock = RLock()
        self.source_locks = {}
        self.provider = provider or MonitoringProvider()
        self.cache = AnalyticsCache(directory / '.cache' / 'monitoring', now=now)

    def get(self, spec, *, refresh=False):
        key = series_cache_key(spec)
        with self.lock:
            source_lock = self.source_locks.setdefault(key, RLock())
        with source_lock:
            return self._get(spec, key, refresh)

    def _get(self, spec, key, refresh):
        def fetch():
            raw = asdict(self.provider.fetch(spec, now=self.now()))
            # Source selection belongs to a rule, never to the shared instrument cache.
            if raw.pop('proxy_ticker'):
                raise ValueError('Expected an original market series.')
            return raw

        result = self.cache.get(key, fetch, refresh=refresh, ttl=timedelta(minutes=5))
        if result.data is None:
            return MarketSeries(note=result.note or 'Market history unavailable.')
        try:
            raw = dict(result.data)
            for name in ('dates', 'closes', 'complete'):
                raw[name] = tuple(raw[name])
            series = MarketSeries(**raw)
            if series.proxy_ticker:
                raise ValueError('Unexpected proxy in an instrument cache.')
            if result.status == 'stale':
                series = replace(series, quality='stale', note=result.note)
            return series
        except (TypeError, ValueError, KeyError):
            return MarketSeries(note='Invalid monitoring cache; refresh this source.')
