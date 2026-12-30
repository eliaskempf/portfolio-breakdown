"""Current cross rates and dated cost conversions, independent of rendering."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import math
import re

import pandas as pd

from portfolio_app.market.acquisition import Coverage, Provenance
from portfolio_app.market.contracts import Basis, DailyRequest, FXPair
from portfolio_app.market.service import current_market, market_for_cache
from portfolio_app.analytics.analytics_cache import AnalyticsCache
from portfolio_app.market.prices import PriceResult, Quote


def valid_currency(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Z]{3}', value) is not None


def _leg(currency, source=None, *, target='EUR'):
    leg = {'pair': f'{currency}/{target}'}
    if currency == target:
        leg.update(provider='local', origin='Same currency')
    elif isinstance(source, Provenance):
        leg.update(provider=source.provider, origin=source.origin)
    return leg


def _rate_label(legs):
    def label(leg):
        attribution = f"{leg['provider']} · {leg['origin']}" if 'provider' in leg else 'source not recorded'
        return f"{leg['pair']} ({attribution})"
    return ' ÷ '.join(label(leg) for leg in legs)


def current_rate(prices, source, target, *, refresh=False):
    return rate_with_sources(prices, source, target, refresh=refresh)[0]


def rate_with_sources(prices, source, target, *, refresh=False):
    """Return the conversion and its ordered inputs from one snapshot."""
    if not valid_currency(source) or not valid_currency(target):
        return PriceResult(None, 'unavailable', 'Missing or invalid currency'), ()
    if source == target:
        now = prices.now()
        identity = Provenance('local', 'Same currency', Basis.FX, now.isoformat(), Coverage(currency=target))
        return PriceResult(Quote(1., target, now, identity), 'identity'), (_leg(source, target=target),)
    a, b = prices.fx(source, refresh=refresh), prices.fx(target, refresh=refresh)
    if a.quote is None or b.quote is None or a.quote.currency != 'EUR' or b.quote.currency != 'EUR':
        return PriceResult(None, 'unavailable', f'Missing {source}/{target} exchange rate'), ()
    rate = a.quote.price / b.quote.price
    if not math.isfinite(rate) or rate <= 0:
        return PriceResult(None, 'unavailable', 'Invalid cross rate'), ()
    stamp = min(a.quote.observed_at, b.quote.observed_at)
    status = 'stale' if any(r.status in {'stale', 'cached fallback'} for r in (a, b)) else 'fresh'
    numerator = getattr(a.quote, 'source', None)
    denominator = getattr(b.quote, 'source', None)
    legs = (_leg(source, numerator), _leg(target, denominator))
    # A direct EUR quote retains the publisher's evidence. An inverse or
    # cross rate is a calculation, even if both legs share a publisher.
    provenance = numerator if target == 'EUR' else None
    if target != 'EUR':
        retrieved = [s.retrieved for s in (numerator, denominator) if isinstance(s, Provenance)]
        if retrieved:
            provenance = Provenance('calculated', _rate_label(legs), Basis.FX,
                                    max(retrieved, key=datetime.fromisoformat),
                                    Coverage(stamp.isoformat(), target))
    quote = Quote(rate, target, stamp, provenance)
    return PriceResult(quote, status, '; '.join(r.error for r in (a, b) if r.error)), legs


@dataclass(frozen=True)
class DatedRate:
    rate: float | None = None
    observed_on: str = ''
    source: str = 'Historical FX (source not recorded)'
    note: str = ''
    pending: bool = False


class PurchaseRates:
    def __init__(self, market=None):
        self.market = market or current_market()

    def fetch(self, currency, start, end):
        bars = self.market.daily(DailyRequest(FXPair(currency), Basis.FX, start, end))
        result = pd.to_numeric(bars.frame['Close'], errors='coerce')
        result.index = pd.DatetimeIndex(result.index).tz_localize(None).normalize()
        result = result[~result.index.duplicated(keep='last')].sort_index()
        result.attrs['source'] = getattr(bars, 'source', None)
        return result


# Compatibility for existing provider injection and instrumentation.
YahooFXHistory = PurchaseRates


def _dated_rate(raw, when, note=''):
    rate, observed = float(raw['rate']), date.fromisoformat(raw['observed_on'])
    if not math.isfinite(rate) or rate <= 0 or not when - timedelta(days=7) <= observed <= when:
        raise ValueError
    label = raw.get('source', DatedRate.source)
    if not isinstance(label, str) or not label.strip():
        raise ValueError
    return DatedRate(rate, observed.isoformat(), label, note=note)


class HistoricalFX:
    def __init__(self, provider=None, directory=None):
        self.provider = provider or PurchaseRates(market_for_cache(directory))
        self.cache = AnalyticsCache(directory)

    def get(self, source, target, day, *, refresh=False):
        try:
            when = date.fromisoformat(day)
            if when > date.today() or not valid_currency(source) or not valid_currency(target):
                raise ValueError
        except (ValueError, TypeError):
            return DatedRate(note='Supply a valid purchase date and currency.')
        if source == target:
            return DatedRate(1., day, 'Same currency')
        def fetch():
            start, end = when - timedelta(days=7), when + timedelta(days=1)
            days = pd.date_range(start, when)
            legs, evidence = [], []
            for currency in (source, target):
                series = pd.Series(1., index=days) if currency == 'EUR' else self.provider.fetch(currency, start.isoformat(), end.isoformat())
                legs.append(series.reindex(days))
                evidence.append(_leg(currency, series.attrs.get('source')))
            rates = (legs[0] / legs[1]).replace([math.inf, -math.inf], float('nan')).dropna()
            rates = rates.loc[rates.gt(0)]
            if rates.empty:
                raise ValueError('No historical FX within seven days')
            return dict(rate=float(rates.iloc[-1]), observed_on=rates.index[-1].date().isoformat(),
                        source=_rate_label(evidence))
        result = self.cache.get(f'purchase-fx-v1:{source}:{target}:{day}', fetch, refresh=refresh, ttl=timedelta(days=3650))
        if result.data is None:
            return DatedRate(note='Historical FX unavailable; supply a rate or converted cost.')
        try:
            return _dated_rate(result.data, when, result.note)
        except (ValueError, TypeError, KeyError):
            return DatedRate(note='Invalid historical FX cache; refresh or supply a conversion.')

    def cached(self, source, target, day):
        """Nonblocking validated cache read for the existing request coordinator."""
        import json
        from datetime import timezone
        from hashlib import sha256
        key = f'purchase-fx-v1:{source}:{target}:{day}'
        try:
            when = date.fromisoformat(day)
            if when > date.today() or not valid_currency(source) or not valid_currency(target):
                return DatedRate(note='Invalid purchase date or currency.'), False
            if source == target:
                return DatedRate(1., day, 'Same currency'), False
            entry = self.cache.memory.get(key)
            if entry is None and self.cache.directory:
                path = self.cache.directory / (sha256(key.encode()).hexdigest() + '.json')
                entry = json.loads(path.read_text())
            if entry and entry.get('data'):
                return _dated_rate(entry['data'], when), False
            if entry:
                age = datetime.now(timezone.utc) - datetime.fromisoformat(entry['attempted_at'])
                if timedelta(0) <= age < timedelta(minutes=15):
                    return DatedRate(note='Historical FX unavailable; supply a rate or converted cost.'), False
        except (OSError, ValueError, TypeError, KeyError):
            pass
        return DatedRate(note='Historical FX loading; gains remain unavailable until it is ready.'), True
