"""Private snapshots of observed EUR equity-proxy prices and historical €STR."""
from dataclasses import asdict
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json

import numpy as np
import pandas as pd

from portfolio_app.market.acquisition import read_source
from portfolio_app.market.feeds import ECB_ESTR
from portfolio_app.market.rate_evidence import can_supersede
from portfolio_app.market.rate_feeds import can_correct_overnight
from portfolio_app.studies.estr_evidence import check_estr_pair, retain_confirmations, validate_confirmations
from portfolio_app.studies.futures_market import PROXY_TICKER, check_proxy_refresh, proxy_source
from portfolio_app.studies.study_market import BENCHMARKS, benchmark_history, parse_benchmark_history
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.storage import revision, save_document
from portfolio_app.workspace.workspace_lock import workspace_lock

HISTORY_FILE = 'futures-history.json'
ESTR_SOURCE = BENCHMARKS['EUR'][2]


def _estr_values(history):
    if not history.values.between(-.1, .2).all():
        raise DataError('Invalid ECB observations.')
    return history.values


def parse_estr_history(content):
    return _estr_values(parse_benchmark_history('EUR', content))


def _validate_percentages(raw, rates):
    if 'rate_percent' not in raw:
        return  # Earlier version-one files retained only the annual fractions.
    exact = raw['rate_percent']
    if not isinstance(exact, dict) or len(exact) != len(rates):
        raise ValueError('Missing or extra published ECB observations')
    for stamp, value in rates.items():
        text = exact[stamp.date().isoformat()]
        if not isinstance(text, str) or not text or len(text) > 64:
            raise ValueError('Invalid published ECB percentage')
        percent = Decimal(text)
        if not percent.is_finite() or float(percent) / 100 != value:
            raise ValueError('Inconsistent published ECB percentage')


def _check_rate_refresh(previous, incoming, prior_rates, rates):
    prior = read_source(previous.get('rate_provenance'))
    current = read_source(incoming.get('rate_provenance'))
    old = previous.get('rate_percent', {})
    new = incoming.get('rate_percent', {})
    overlap = prior_rates.index.intersection(rates.index)
    if (prior and not current) or (not overlap.empty and (old and not new or not can_supersede(prior, current))):
        raise DataError('The historical ECB rate refresh conflicts with the saved source.')
    # A missing date inside the known interval also carries information.
    # A mirror may extend the series, but only the publisher can revise it.
    interior = rates.loc[prior_rates.index[0]:prior_rates.index[-1]]
    changed = (len(interior) != len(overlap)
               or not rates.loc[overlap].equals(prior_rates.loc[overlap])
               or any(Decimal(old[day]) != Decimal(new[day]) for day in old.keys() & new.keys()))
    if changed and not can_correct_overnight('EUR', prior, current):
        raise DataError('The historical ECB rate refresh conflicts with the saved source.')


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
        _validate_percentages(raw, rates)
        validate_confirmations(raw)
        date.fromisoformat(raw['as_of'])
        datetime.fromisoformat(raw['fetched_at'])
        proxy_source(raw)
        if source := read_source(raw.get('rate_provenance')):
            if source.origin != ECB_ESTR.origin or source.basis != 'overnight percent' or source.coverage.currency != 'EUR':
                raise ValueError('Invalid historical ECB rate evidence')
        return prices, rates
    except (ValueError, KeyError, TypeError, InvalidOperation) as exc:
        raise DataError(f'Invalid futures history snapshot: {exc}') from exc


def load_history(directory, *, with_revision=False):
    path = directory / HISTORY_FILE
    if not path.exists():
        return (None, None) if with_revision else None
    try:
        content = path.read_bytes()
        raw = json.loads(content)
        unpack_history(raw)
        return (raw, sha256(content).hexdigest()) if with_revision else raw
    except (OSError, ValueError) as exc:
        raise DataError(f'Could not load futures history: {exc}') from exc


def refresh_history(directory, as_of, *, service=None, fetch=None):
    from portfolio_app.market.service import market_for_cache
    from portfolio_app.analytics.risk_data import RiskHistoryService, AdjustedRiskReader
    from portfolio_app.studies.futures_reference import load_references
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
    if getattr(history, 'published', ()):
        raw['rate_percent'] = dict(history.published)
    unpack_history(raw)
    if previous:
        old_prices, old_rates = unpack_history(previous)
        check_proxy_refresh(previous, raw, prices, previous=old_prices, years=5, cutoff=as_of)
        if (not old_prices.loc[prices.index[0]:cutoff].index.isin(prices.index).all()
                or not old_rates.loc[first:cutoff].index.isin(rates.index).all()):
            raise DataError('Updated observations do not cover the saved dates; previous snapshot retained.')
        _check_rate_refresh(previous, raw, old_rates, rates)
        retain_confirmations(previous, raw)
    content = json.dumps(raw) + '\n'
    with workspace_lock(directory):
        check_estr_pair(raw, load_references(directory), incoming_history=True)
        save_document(path, content, expected)
    return raw
