"""Adjusted market histories, isolated from unadjusted chart price histories."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from contextvars import copy_context
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta, timezone
from functools import partial
from hashlib import sha256
from threading import BoundedSemaphore
from typing import Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np
import pandas as pd

from portfolio_app.market.contracts import Basis, DailyRequest, FXPair
from portfolio_app.market.conversion import check_history_unit, converted_source, timestamp
from portfolio_app.market.service import current_market, market_for
from portfolio_app.market.acquisition import Provenance, read_source
from portfolio_app.market.currencies import quote_unit
from portfolio_app.market.history import check_history_replacement
from portfolio_app.market.sessions import (
    confirmed_through, fx_closed_day, legacy_yahoo_calendar, listing_calendar, through_last_session, trading_days,
)
from portfolio_app.workspace.workspace_lock import in_workspace_transaction

from portfolio_app.analytics.analytics_cache import AnalyticsCache, ObservedCacheInput, utc_now
from portfolio_app.analytics.risk_sources import HistoryInput, inputs_for
from portfolio_app.market.index_sources import select_history
from portfolio_app.market.listing_quality import quote_issue
from portfolio_app.analytics.risk import DEFAULT_BENCHMARK, MIN_OBSERVATIONS, daily_prices, eur_prices as eur_prices, weekly_returns


# Reviewed same-share listings, used only for equity risk history. Never replace
# valuation quotes, splice currencies, or infer equivalence from company names.
# https://live.deutsche-boerse.com/equity/vertiv-hol-cl-a-dl-0001
# https://investors.vertiv.com/overview/default.aspx
EQUITY_HISTORY_ALTERNATIVES = {'49V.DE': ('US92537N1081', 'VRT')}


def equity_risk_history(service, ticker, isin, target, benchmark, years=3, *, refresh=False, memo=None, today=None):
    """Prefer the held listing; use a reviewed same-share listing if coverage fails.

    Both histories are independently adjusted and converted at historical FX.
    Compare completed weekly returns in the requested benchmark/window; never
    extend a series by stitching together prices from different trading venues.
    """
    memo = memo if memo is not None else {}
    original = service.in_currency(ticker, target, years, refresh=refresh, memo=memo)
    alternative = EQUITY_HISTORY_ALTERNATIVES.get(ticker)
    if alternative is None or (isin and isin != alternative[0]):
        return original
    end = pd.Timestamp(today or date.today())
    bench = weekly_returns(benchmark, today=end)
    if bench.empty:
        return original
    bench = bench.loc[bench.index >= end - pd.DateOffset(years=years)]

    def observations(prices):
        returns = weekly_returns(prices, today=end).reindex(bench.index)
        return int((returns.notna() & bench.notna()).sum())

    symbol = alternative[1]
    fallback, switched = select_history('auto', lambda: original,
        lambda: service.in_currency(symbol, target, years, refresh=refresh, memo=memo),
        lambda value: observations(value.prices) >= MIN_OBSERVATIONS)
    if not switched:
        return original
    if observations(fallback.prices) < MIN_OBSERVATIONS:
        reason = f'Alternative {symbol} history lacks sufficient comparable returns.'
        return replace(original, selection=reason, inputs=inputs_for(original, ticker),
                       note=f'{original.note} {reason}'.strip())
    reason = (f'Risk history: {ticker} → {symbol}, reviewed same-share listing; '
              f'adjusted prices converted to {target} at historical FX. Held listing has insufficient comparable history.')
    return replace(fallback, inputs=inputs_for(fallback, symbol), selection=reason,
                   note=f'{reason} {fallback.note}'.strip())


@dataclass(frozen=True)
class AdjustedHistory:
    prices: pd.Series
    currency: str
    status: str = 'fresh'
    fetched_at: str = ''
    note: str = ''
    source: Provenance | None = None
    inputs: tuple[HistoryInput, ...] = ()
    selection: str = ''
    omitted: bool = False


class RiskHistoryProvider(Protocol):
    def fetch(self, ticker: str, years: int) -> AdjustedHistory: ...


def _request_start(today, years):
    return (pd.Timestamp(today) - pd.DateOffset(years=years) - pd.Timedelta(days=14)).date()


def _dated(prices, source):
    if source and source.coverage.confirmed_through:
        prices.attrs['confirmed_through'] = source.coverage.confirmed_through
    return prices


def _week_due(raw, fetched, now):
    """Recheck a developing week once, after Friday has ended in both clocks."""
    source = raw.get('source') or {}
    coverage = source.get('coverage') or {}
    through = coverage.get('confirmed_through')
    if not through:
        return False
    try:
        zone = ZoneInfo(coverage.get('zone') or 'UTC')
    except (ValueError, ZoneInfoNotFoundError):
        zone = timezone.utc

    def earlier_day(stamp):
        return min(stamp.astimezone(timezone.utc).date(), stamp.astimezone(zone).date())

    day = earlier_day(now)
    last_friday = day - timedelta(days=(day.weekday() - 5) % 7 + 1)
    return through < str(last_friday) and earlier_day(fetched) <= last_friday


def _decoded_history(ticker, raw, fetched_at=''):
    source = read_source(raw.get('source'))
    check_history_unit(ticker, raw['currency'], source, listing_basis=Basis.ADJUSTED)
    series = pd.Series(raw['prices'], index=pd.to_datetime(raw['dates']), dtype=float)
    if series.empty or series.index.hasnans or (~np.isfinite(series) | series.le(0)).any():
        raise ValueError('Invalid history cache')
    prices = daily_prices(series)
    if source and source.coverage.confirmed_through and prices.index[-1] > pd.Timestamp(source.coverage.confirmed_through):
        raise ValueError('Adjusted prices extend beyond confirmed sessions.')
    if fetched_at and ('source' not in raw or source and source.provider == 'yahoo' and not source.coverage.confirmed_through):
        # Older adjusted files recorded neither close status nor venue. Do
        # not promote the acquisition day's bar while waiting for a refresh.
        started = datetime.fromisoformat(fetched_at)
        if source:
            started = source.as_of(started)
        through = started.astimezone(timezone(-timedelta(hours=12))).date() - timedelta(days=1)
        prices = prices.loc[:str(through)]
        prices.attrs['confirmed_through'] = str(through)
    return _dated(prices, source), source


class AdjustedRiskReader:
    def __init__(self, market=None):
        self.market = market or current_market()

    def fetch(self, ticker, years):
        start = _request_start(date.today(), years)
        pair = FXPair.from_key(ticker)
        basis = Basis.FX_ADJUSTED if pair else Basis.ADJUSTED
        bars = self.market.daily(DailyRequest(pair or ticker, basis, start=start.isoformat()))
        frame, currency = bars.frame, bars.currency
        if frame.empty or 'Close' not in frame:
            raise ValueError('No adjusted market history')
        through = confirmed_through(bars, utc_now())
        calendar, _ = listing_calendar(bars)
        prices = daily_prices(frame.Close)
        prices = prices.loc[trading_days(prices.index, calendar)].loc[:str(through)]
        if prices.empty:
            raise ValueError('No completed adjusted market history')
        source = bars.source
        if source:
            first, last = (stamp.date().isoformat() for stamp in (prices.index[0], prices.index[-1]))
            admitted = through_last_session(prices.index[-1].date(), through, calendar)
            if pair and prices.index[-1].date() < through:
                admitted = prices.index[-1].date()
                while admitted < through and fx_closed_day(admitted + timedelta(days=1), pair.base, pair.target):
                    admitted += timedelta(days=1)
            coverage = replace(source.coverage, first=first, last=last, observed=last,
                               complete=False if admitted < through else source.coverage.complete,
                               confirmed_through=admitted.isoformat())
            source = replace(source, coverage=coverage)
        return AdjustedHistory(_dated(prices, source), currency, source=source)


# Compatibility for existing provider injection and instrumentation.
YahooRiskHistoryProvider = AdjustedRiskReader


class DemoRiskHistoryProvider:
    def fetch(self, ticker, years):
        end = pd.Timestamp(date.today())
        dates = pd.date_range(end - pd.DateOffset(years=years) - pd.Timedelta(days=14), end - pd.Timedelta(days=1), freq='B')
        if (pair := FXPair.from_key(ticker)) and pair.target == 'EUR':
            rate = {'USD': .9, 'GBP': 1.2}.get(pair.base)
            return AdjustedHistory(pd.Series(rate, index=dates, dtype=float), 'EUR', note='Synthetic FX history')
        # Deterministic invented correlated series, never live demo data.
        seed = int(sha256(ticker.encode()).hexdigest()[:8], 16)
        market = np.random.default_rng(41).normal(.0002, .009, len(dates))
        noise = np.random.default_rng(seed).normal(0, .004, len(dates))
        returns = market if ticker == DEFAULT_BENCHMARK else market * (.5 + seed % 100 / 100) + noise
        return AdjustedHistory(pd.Series(100 * np.cumprod(1 + returns), index=dates),
                               'EUR', note='Synthetic adjusted history')


# The requesting thread can always acquire its own missing histories. Additional
# provider calls are limited across workspaces and never wait for another batch.
_cold_helpers = BoundedSemaphore(2)


def _acquire_missing(tickers, acquire):
    if len(tickers) < 2 or in_workspace_transaction():
        return {ticker: acquire(ticker) for ticker in tickers}
    pending = deque(tickers)

    def drain():
        results = {}
        while True:
            try:
                ticker = pending.popleft()
            except IndexError:
                return results
            results[ticker] = acquire(ticker)

    with ExitStack() as capacity:
        helpers = 0
        while helpers < len(tickers) - 1 and _cold_helpers.acquire(blocking=False):
            capacity.callback(_cold_helpers.release)
            helpers += 1
        if not helpers:
            return drain()
        with ThreadPoolExecutor(helpers, thread_name_prefix='risk-history') as pool:
            jobs = [pool.submit(copy_context().run, drain) for _ in range(helpers)]
            results = drain()
            for job in jobs:
                results.update(job.result())
            return results


class RiskHistoryService:
    @staticmethod
    def make_cache(directory=None, *, now=None, track_inputs=True):
        return AnalyticsCache(directory, now=now or utc_now, expires=_week_due, capture_digest=track_inputs)

    def __init__(self, provider: RiskHistoryProvider, directory=None, *, now=None, track_inputs=False,
                 cached_read=None, before_fetch=None, cache=None):
        self.cached_read, self.before_fetch = cached_read, before_fetch
        self.due = False
        self.acquired = set()
        # AdjustedRiskReader requests local calendar days. Cache ages use UTC.
        self._today = date.today if now is None else lambda: now().date()
        self.provider = provider
        self.cache = cache if cache is not None else self.make_cache(directory, now=now, track_inputs=track_inputs)
        self._inputs = {} if track_inputs else None

    @classmethod
    def for_workspace(cls, directory, demo, *, track_inputs=False, cached_read=None, before_fetch=None, cache=None):
        return cls(DemoRiskHistoryProvider() if demo else AdjustedRiskReader(market_for(directory)),
                   None if demo else directory / '.cache' / 'risk-history', track_inputs=track_inputs,
                   cached_read=cached_read, before_fetch=before_fetch, cache=None if demo else cache)

    def pending_inputs(self):
        """Previously read observations that another selection may need during an explicit refresh."""
        return {key: (value.result, True) for key, value in self._inputs.items()}

    def inputs_current(self, *, allow_due=False):
        """Include FX, unsuccessful listings and benchmark fallbacks in the same freshness check."""
        if self._inputs is None:
            return False
        for key, previous in self._inputs.items():
            latest, due = self.cache.cached(key, observed=previous)
            if (due and not allow_due) or latest != previous.result:
                return False
        return True

    def _fetch(self, ticker, years):
        result = self.provider.fetch(ticker, years)
        check_history_unit(ticker, result.currency, result.source, listing_basis=Basis.ADJUSTED)
        values = result.prices
        if pd.api.types.is_bool_dtype(values.dtype) or (
                values.dtype == object and any(isinstance(v, (bool, np.bool_)) for v in values)):
            raise ValueError('Invalid adjusted prices')
        prices = daily_prices(result.prices)
        if prices.empty or prices.index.hasnans:
            raise ValueError('No valid adjusted prices')
        return dict(dates=[stamp.date().isoformat() for stamp in prices.index], prices=prices.tolist(),
                    currency=result.currency, note=result.note, source=asdict(result.source) if result.source else None)

    def _validate_update(self, ticker, years, saved, incoming):
        previous = saved.data
        try:
            prices, old_source = _decoded_history(ticker, previous, saved.fetched_at)
        except (ValueError, TypeError, KeyError, AttributeError):
            return  # A malformed legacy cache cannot block its own repair.
        if (previous['currency'] != incoming['currency'] and
                (FXPair.from_key(ticker) or quote_unit(previous['currency']) != quote_unit(incoming['currency']))):
            raise ValueError('The quote currency changed.')
        new_source = read_source(incoming.get('source'))
        if 'source' not in previous and (calendar := legacy_yahoo_calendar(new_source)):
            prices = prices.loc[trading_days(prices.index, calendar)]
        check_history_replacement(prices.items(),
                                  zip(incoming['dates'], incoming['prices']),
                                  since=_request_start(self._today(), years),
                                  old_source=old_source, new_source=new_source)

    def get(self, ticker, years=3, *, refresh=False):
        return self.get_many([ticker], years, refresh=refresh)[ticker]

    def get_many(self, tickers, years=3, *, refresh=False):
        """Read the requested base listings once, overlapping independent cold acquisitions."""
        keys = {ticker: f'adjusted-daily-v1:{ticker}:{years}' for ticker in tickers}
        if years not in (1, 3, 5, 10) or any(not ticker for ticker in keys):
            raise ValueError('A listing ticker and 1, 3, 5 or 10 years are required')
        blocked = {ticker: AdjustedHistory(pd.Series(dtype=float), '', 'unavailable', note=issue)
                   for ticker in keys if (issue := quote_issue(ticker))}
        results, missing = {}, []

        def acquire(ticker, *, force=False, before_fetch=None):
            return self.cache.get(keys[ticker], partial(self._fetch, ticker, years),
                                  refresh=force, preserve_updates=True, before_fetch=before_fetch,
                                  validate_update=partial(self._validate_update, ticker, years))

        for ticker, key in keys.items():
            if ticker in blocked:
                continue
            if self.cached_read is None:
                results[ticker] = acquire(ticker, force=refresh and key not in self.acquired,
                                          before_fetch=self.before_fetch)
                continue
            result, expired = self.cached_read(self.cache, key)
            if result.data is None and expired and not result.note:
                missing.append(ticker)
            else:
                self.due |= expired or refresh
                results[ticker] = result

        results.update(_acquire_missing(missing, acquire))
        self.acquired.update(keys[ticker] for ticker in missing)
        return {ticker: blocked[ticker] if ticker in blocked else self._history(ticker, key, results[ticker])
                for ticker, key in keys.items()}

    def _history(self, ticker, key, result):
        if self._inputs is not None:
            cached = replace(result, status='cached') if result.status == 'fresh' else result
            self._inputs[key] = ObservedCacheInput(cached)
        if result.data is None:
            return AdjustedHistory(pd.Series(dtype=float), '', result.status, result.fetched_at, result.note)
        try:
            raw = result.data
            series, source = _decoded_history(ticker, raw, result.fetched_at)
            if series.empty:
                raise ValueError('No confirmed prices in legacy history')
            return AdjustedHistory(series, raw['currency'], result.status, source.retrieved if source else result.fetched_at,
                                   result.note or raw.get('note', ''), source)
        except (ValueError, TypeError, KeyError, AttributeError):
            return AdjustedHistory(pd.Series(dtype=float), '', 'unavailable', note='Invalid cached history; refresh to retry.')

    def eur(self, ticker, years=3, *, refresh=False, memo=None):
        return self.in_currency(ticker, 'EUR', years, refresh=refresh, memo=memo)

    def _listing(self, ticker, years, refresh, memo):
        if ticker not in memo:
            memo[ticker] = self.get(ticker, years, refresh=refresh)
        return memo[ticker]

    def in_currency(self, ticker, target, years=3, *, refresh=False, memo=None):
        memo = memo if memo is not None else {}
        result = self._listing(ticker, years, refresh, memo)
        native_pair = FXPair.from_key(ticker)
        if result.prices.empty:
            return replace(result, inputs=inputs_for(result, ticker)) if native_pair else result
        currency, factor = quote_unit(result.currency)
        if len(currency) != 3 or not currency.isalpha() or not currency.isupper():
            return AdjustedHistory(pd.Series(dtype=float), '', 'unavailable', note='History currency is unavailable')
        if native_pair and result.currency != native_pair.target:
            return _missing_fx(target, inputs_for(result, ticker))
        if currency == target and factor == 1:
            return result
        prices = result.prices * factor
        inputs = [HistoryInput.from_history(ticker, result, factor=factor)]
        if currency != target:
            for units, inverse in ((currency, False), (target, True)):
                if units == 'EUR':
                    continue
                pair = FXPair(units)
                fx = self._listing(pair.key, years, refresh, memo)
                inputs.append(HistoryInput.from_history(pair.key, fx, inverse=inverse))
                if fx.prices.empty or fx.currency != 'EUR':
                    return _missing_fx(target, inputs)
                rates = fx.prices.reindex(prices.index)
                prices = prices / rates if inverse else prices * rates
        return _converted_history(prices, target, result, inputs)

    def cash(self, source, target, years=3, *, refresh=False, memo=None):
        # EUR cash starts with a constant EUR value on target FX observation dates.
        if source == 'EUR':
            pair = FXPair(target)
            fx = self._listing(pair.key, years, refresh, memo if memo is not None else {})
            inputs = [HistoryInput.from_history(pair.key, fx, inverse=True)]
            if fx.prices.empty or fx.currency != 'EUR':
                return _missing_fx(target, inputs)
            return _converted_history(1 / fx.prices, target, fx, inputs)
        return self.in_currency(FXPair(source).key, target, years, refresh=refresh, memo=memo)


def _missing_fx(target, inputs=()):
    return AdjustedHistory(pd.Series(dtype=float), target, 'unavailable',
                           note=f'Historical {target} exchange rates unavailable', inputs=tuple(inputs))


def _converted_history(prices, target, original, inputs):
    prices = daily_prices(prices)
    legs = tuple(item.delivery for item in inputs)
    # pandas can discard both series' attributes during alignment. The earlier
    # confirmed session still governs a legacy pair without publisher metadata.
    through = min(filter(None, (leg.confirmed_through or
                  (leg.source.coverage.confirmed_through if leg.source else '') for leg in legs)), default='')
    if through and not prices.empty:
        if prices.index[-1] > pd.Timestamp(through):
            prices = prices.loc[:through]
        prices.attrs['confirmed_through'] = through
    if prices.empty:
        return _missing_fx(target, inputs)
    stale = any(leg.status == 'stale' for leg in legs)
    omitted = len(prices) < len(original.prices)
    source = converted_source(legs, prices.index, target, omitted=omitted)
    return AdjustedHistory(_dated(prices, source), target, 'stale' if stale else original.status,
                           timestamp(leg.fetched_at for leg in legs),
                           'Cached market or FX history is stale.' if stale else original.note, source,
                           tuple(inputs), omitted=omitted)
