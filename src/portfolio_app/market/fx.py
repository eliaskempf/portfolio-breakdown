"""Current cross rates and dated cost conversions, independent of rendering."""
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
import math
import re

import pandas as pd

from portfolio_app.market.acquisition import Coverage, Provenance, preserves_order, read_source
from portfolio_app.market.contracts import Basis, DailyRequest, FXPair
from portfolio_app.market.conversion import ConversionLeg, ConvertedSource, timestamp
from portfolio_app.market.service import current_market, market_for_cache
from portfolio_app.market.sessions import first_open_day, fx_closed_day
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
        evidence = [s for s in (numerator, denominator) if isinstance(s, Provenance)]
        if evidence:
            ordered = tuple(ConversionLeg('EUR', original, original.retrieved if original else '',
                            item.status, FXPair(code), inverse=inverse)
                            for code, item, original, inverse in (
                                (source, a, numerator, False), (target, b, denominator, True)))
            provenance = ConvertedSource('calculated', _rate_label(legs), Basis.FX,
                timestamp((s.retrieved for s in evidence), latest=True), Coverage(stamp.isoformat(), target),
                started=timestamp(s.started or s.retrieved for s in evidence), legs=ordered)
    quote = Quote(rate, target, stamp, provenance)
    return PriceResult(quote, status, '; '.join(r.error for r in (a, b) if r.error)), legs


@dataclass(frozen=True)
class DatedRate:
    rate: float | None = None
    observed_on: str = ''
    source: str = 'Historical FX (source not recorded)'
    note: str = ''
    pending: bool = False


def completed_fx_day(bars, now=None):
    return first_open_day(bars, now or datetime.now(timezone.utc)) - timedelta(days=1)


class PurchaseRates:
    def __init__(self, market=None):
        self.market = market or current_market()

    def fetch(self, currency, start, end):
        bars = self.market.daily(DailyRequest(FXPair(currency), Basis.FX, start, end))
        through = completed_fx_day(bars)
        result = pd.to_numeric(bars.frame['Close'], errors='coerce')
        result.index = pd.DatetimeIndex(result.index).tz_localize(None).normalize()
        result = result[~result.index.duplicated(keep='last')].sort_index()
        result = result.loc[:through.isoformat()]
        result.attrs['source'] = getattr(bars, 'source', None)
        result.attrs['through'] = through
        return result


# Compatibility for existing provider injection and instrumentation.
YahooFXHistory = PurchaseRates


def _leg_source(leg):
    evidence = read_source(leg.get('source'))
    if evidence and (evidence.basis != Basis.FX or evidence.coverage.currency not in ('', 'EUR')
                     or evidence.provider != leg.get('provider') or evidence.origin != leg.get('origin')):
        raise ValueError('Invalid purchase FX source.')
    return evidence


def _dated_rate(result, when, source, target):
    raw = result.data
    rate, observed = float(raw['rate']), date.fromisoformat(raw['observed_on'])
    acquired = datetime.fromisoformat(result.fetched_at).astimezone(timezone.utc)
    through = acquired.date() - timedelta(days=1)
    if 'through' in raw:
        through = min(through, date.fromisoformat(raw['through']))
    if (isinstance(raw['rate'], bool) or not math.isfinite(rate) or rate <= 0
            or not when - timedelta(days=7) <= observed <= min(when, through)):
        raise ValueError
    label = raw.get('source', DatedRate.source)
    if not isinstance(label, str) or not label.strip():
        raise ValueError
    if 'legs' in raw:
        legs = raw['legs']
        if not isinstance(legs, list) or len(legs) != 2:
            raise ValueError
        for leg, currency in zip(legs, (source, target)):
            if (not isinstance(leg, dict) or leg.get('pair') != f'{currency}/EUR'
                    or isinstance(leg.get('value'), bool) or not math.isfinite(leg['value']) or leg['value'] <= 0
                    or currency == 'EUR' and leg['value'] != 1.):
                raise ValueError
            _leg_source(leg)
        if label != _rate_label(legs) or legs[0]['value'] / legs[1]['value'] != rate:
            raise ValueError
    return DatedRate(rate, observed.isoformat(), label, note=result.note), through


_HISTORY_TTL = timedelta(days=3650)


def _late_close_due(rate, when, source, target, acquired, now):
    """Revisit a missing weekday during its first week and once on a later visit."""
    age = (acquired.date() - when).days
    interval = timedelta(hours=1) if age <= 1 else timedelta(days=1)
    if age > 7 or now - acquired < interval:
        return False
    observed = date.fromisoformat(rate.observed_on)
    return any(not fx_closed_day(when - timedelta(days=i), source, target)
               for i in range((when - observed).days))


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

        def validate_update(previous, incoming):
            # The prior acquisition time determines whether a legacy value
            # came from a day still in progress. Such values need repair.
            try:
                saved, _ = _dated_rate(previous, when, source, target)
            except (ValueError, KeyError, TypeError, OverflowError):
                return
            if incoming['observed_on'] < saved.observed_on:
                raise ValueError('Historical FX lost a known purchase-date observation.')
            if incoming['observed_on'] == saved.observed_on:
                for old, new in zip(previous.data.get('legs', ()), incoming['legs']):
                    if not preserves_order(_leg_source(old), _leg_source(new)):
                        raise ValueError('A purchase FX leg predates the saved observation.')
                    if (old.get('provider') and old['value'] != new['value']
                            and (old['provider'] != new.get('provider') or old.get('origin') != new.get('origin'))):
                        raise ValueError('Conflicting purchase-day rates from different providers.')

        def fetch():
            start, end = when - timedelta(days=7), when + timedelta(days=1)
            days = pd.date_range(start, when)
            legs, evidence = [], []
            through = self.cache.now().astimezone(timezone.utc).date() - timedelta(days=1)
            for currency in (source, target):
                series = pd.Series(1., index=days) if currency == 'EUR' else self.provider.fetch(currency, start.isoformat(), end.isoformat())
                legs.append(series.reindex(days))
                provenance = series.attrs.get('source')
                leg = _leg(currency, provenance)
                if isinstance(provenance, Provenance):
                    leg['source'] = asdict(provenance)
                    _leg_source(leg)
                evidence.append(leg)
                through = min(through, series.attrs.get('through', through))
            rates = (legs[0] / legs[1]).replace([math.inf, -math.inf], float('nan')).dropna()
            rates = rates.loc[rates.gt(0) & (rates.index <= pd.Timestamp(through))]
            if rates.empty:
                raise ValueError('No historical FX within seven days')
            observed = rates.index[-1]
            for record, leg in zip(evidence, legs):
                record['value'] = float(leg.loc[observed])
                if not math.isfinite(record['value']) or record['value'] <= 0:
                    raise ValueError('Invalid purchase-day rate.')
            return dict(rate=float(rates.iloc[-1]), observed_on=observed.date().isoformat(),
                        source=_rate_label(evidence), through=through.isoformat(), legs=evidence)
        key = f'purchase-fx-v1:{source}:{target}:{day}'
        if not refresh:
            cached, expired = self.cache.cached(key, ttl=_HISTORY_TTL)
            previous, due = self._cached_rate(cached, expired, when, source, target)
            if not due:
                return previous
            # A legacy, invalid or preliminary acquisition can be younger
            # than the normal history TTL and still need a corrected reading.
            refresh = not expired
        result = self.cache.get(key, fetch, refresh=refresh, ttl=_HISTORY_TTL, preserve_updates=True,
                                validate_update=validate_update)
        if result.data is None:
            return DatedRate(note='Historical FX unavailable; supply a rate or converted cost.')
        try:
            return _dated_rate(result, when, source, target)[0]
        except (ValueError, TypeError, KeyError, OverflowError):
            return DatedRate(note='Invalid historical FX cache; refresh or supply a conversion.')

    def _cached_rate(self, result, due, when, source, target):
        if result.data is not None:
            try:
                rate, through = _dated_rate(result, when, source, target)
                now = self.cache.now().astimezone(timezone.utc)
                acquired = datetime.fromisoformat(result.fetched_at).astimezone(timezone.utc)
                if through < when < now.date() and not result.note:
                    due |= acquired.date() < now.date() or now - acquired >= timedelta(minutes=15)
                elif not due and not result.note and through >= when:
                    due = _late_close_due(rate, when, source, target, acquired, now)
                if not due:
                    return rate, False
            except (ValueError, KeyError, TypeError, OverflowError):
                due |= not result.note
        if not due:
            return DatedRate(note='Historical FX unavailable; supply a rate or converted cost.'), False
        return DatedRate(note='Historical FX loading; gains remain unavailable until it is ready.'), True

    def cached(self, source, target, day):
        """Nonblocking validated cache read for the existing request coordinator."""
        try:
            when = date.fromisoformat(day)
            if when > date.today() or not valid_currency(source) or not valid_currency(target):
                raise ValueError
        except (TypeError, ValueError):
            return DatedRate(note='Invalid purchase date or currency.'), False
        if source == target:
            return DatedRate(1., day, 'Same currency'), False
        cached = self.cache.cached(f'purchase-fx-v1:{source}:{target}:{day}', ttl=_HISTORY_TTL)
        return self._cached_rate(*cached, when, source, target)
