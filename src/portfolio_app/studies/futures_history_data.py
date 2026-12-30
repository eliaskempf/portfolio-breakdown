"""Private snapshots of observed EUR equity-proxy prices and historical €STR."""
from dataclasses import asdict
from datetime import date, datetime, timezone
import json

import numpy as np
import pandas as pd

from portfolio_app.market.acquisition import read_source
from portfolio_app.market.feeds import ECB_ESTR
from portfolio_app.market.rate_evidence import can_correct
from portfolio_app.studies.futures_market import PROXY_TICKER, check_proxy_refresh, proxy_source
from portfolio_app.studies.study_market import BENCHMARKS, benchmark_history, parse_benchmark_history
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.storage import revision, save_document

HISTORY_FILE = 'futures-history.json'
ESTR_SOURCE = BENCHMARKS['EUR'][2]


def _estr_values(history):
    if not history.values.between(-.1, .2).all():
        raise DataError('Invalid ECB observations.')
    return history.values


def parse_estr_history(content):
    return _estr_values(parse_benchmark_history('EUR', content))


def unpack_history(raw):
    try:
        if raw['version'] != 1 or raw['ticker'] != PROXY_TICKER:
            raise ValueError('Unsupported history snapshot')
        prices = pd.Series(raw['prices'], index=pd.to_datetime(raw['price_dates']), dtype=float)
        rates = pd.Series(raw['rates'], index=pd.to_datetime(raw['rate_dates']), dtype=float)
        for series in (prices, rates):
            if series.empty or series.index.has_duplicates or not series.index.is_monotonic_increasing or not np.isfinite(series).all():
                raise ValueError('Invalid historical observations')
        if prices.le(0).any() or not rates.between(-.1, .2).all():
            raise ValueError('Invalid price or rate')
        date.fromisoformat(raw['as_of'])
        datetime.fromisoformat(raw['fetched_at'])
        proxy_source(raw)
        if source := read_source(raw.get('rate_provenance')):
            if source.origin != ECB_ESTR.origin or source.basis != 'overnight percent' or source.coverage.currency != 'EUR':
                raise ValueError('Invalid historical ECB rate evidence')
        return prices, rates
    except (ValueError, KeyError, TypeError) as exc:
        raise DataError(f'Invalid futures history snapshot: {exc}') from exc


def load_history(directory):
    path = directory / HISTORY_FILE
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text())
        unpack_history(raw)
        return raw
    except (OSError, ValueError) as exc:
        raise DataError(f'Could not load futures history: {exc}') from exc


def refresh_history(directory, as_of, *, service=None, fetch=None):
    from portfolio_app.market.service import market_for_cache
    from portfolio_app.analytics.risk_data import RiskHistoryService, AdjustedRiskReader
    cutoff = pd.Timestamp(as_of)
    if cutoff.date() > date.today():
        raise DataError('Historical observations cannot end in the future.')
    cache = directory / '.cache' / 'futures-risk'
    service = service or RiskHistoryService(AdjustedRiskReader(market_for_cache(cache)), cache)
    path = directory / HISTORY_FILE
    expected = revision(path)
    observed = service.get(PROXY_TICKER, 5, refresh=True)
    if observed.currency != 'EUR' or observed.status not in ('fresh', 'cached'):
        raise DataError('Fresh EUR equity history unavailable; previous snapshot retained.')
    prices = observed.prices.loc[observed.prices.index <= cutoff]
    if (len(prices) < 250 or (cutoff-prices.index[-1]).days > 7
            or prices.index.to_series().diff().dt.days.gt(7).any()):
        raise DataError('Insufficient or stale equity history.')
    first = (prices.index[0]-pd.Timedelta(days=10)).date().isoformat()
    history = benchmark_history('EUR', first, cutoff.date(), fetch=fetch)
    rates = _estr_values(history)
    # Reconstruction needs a rate no more than seven days old throughout
    # the path, including the previous published rate for forward financing.
    before = rates.index.searchsorted(prices.index[0], side='right') - 1
    if (before < 0 or (cutoff-rates.index[-1]).days > 7
            or rates.index[before:].to_series().diff().dt.days.gt(7).any()):
        raise DataError('Historical €STR does not cover the equity history; previous snapshot retained.')
    previous = load_history(directory)
    raw = dict(version=1, ticker=PROXY_TICKER, as_of=as_of,
               price_dates=prices.index.strftime('%Y-%m-%d').tolist(), prices=prices.tolist(),
               rate_dates=rates.index.strftime('%Y-%m-%d').tolist(), rates=rates.tolist(),
               rate_source=ESTR_SOURCE, fetched_at=datetime.now(timezone.utc).isoformat())
    if getattr(observed, 'source', None):
        raw['price_provenance'] = asdict(observed.source)
    if history.provenance is not None:
        raw['rate_provenance'] = asdict(history.provenance)
    unpack_history(raw)
    if previous:
        old_prices, old_rates = unpack_history(previous)
        check_proxy_refresh(previous, raw, prices, previous=old_prices, years=5, cutoff=as_of)
        if (not old_prices.loc[prices.index[0]:cutoff].index.isin(prices.index).all()
                or not old_rates.loc[first:cutoff].index.isin(rates.index).all()):
            raise DataError('Updated observations do not cover the saved dates; previous snapshot retained.')
        prior = read_source(previous.get('rate_provenance'))
        if prior:
            overlap = old_rates.index.intersection(rates.index)
            if not history.provenance or (not rates.loc[overlap].equals(old_rates.loc[overlap])
                    and not can_correct(prior, history.provenance, ECB_ESTR)):
                raise DataError('The historical ECB rate refresh conflicts with the saved source.')
    save_document(path, json.dumps(raw) + '\n', expected)
    return raw
