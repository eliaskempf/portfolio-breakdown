"""Acquire one native series and its required exact-date exchange rates."""
from dataclasses import asdict
from pathlib import Path

import pandas as pd

from portfolio_app.portfolio.holdings import DataError
from portfolio_app.studies.generalized_studies import CURRENCIES


def used_proxy_inputs(evidence, active, currency, reporting):
    """Keep edits and unused currencies out of the selected study receipts."""
    if (not isinstance(evidence, dict) or not isinstance(evidence.get('ticker'), str)
            or not evidence['ticker'].strip() or evidence.get('currency') != currency
            or evidence.get('reporting') != reporting or not isinstance(evidence.get('fx'), dict)):
        return None
    return dict(currency=currency, reporting=reporting, ticker=evidence.get('ticker'),
                price=evidence.get('price'),
                fx={code: source for code, source in evidence['fx'].items() if code in active and code != reporting})


def fetch_proxy_rows(ticker, years, reporting_currency, directory=None, *, active=(), service=None):
    """Free adjusted history plus exact-date FX; never infer instrument semantics."""
    required = {reporting_currency, *active}
    if not required.issubset(CURRENCIES):
        raise DataError('Choose a supported currency for each active cash balance, payment and collateral position.')
    if service is None:
        from portfolio_app.market.service import market_for_cache
        from portfolio_app.analytics.risk_data import RiskHistoryService, AdjustedRiskReader
        cache = Path(directory)/'.cache'/'generalized-study-history' if directory else None
        service = RiskHistoryService(AdjustedRiskReader(market_for_cache(cache)), cache)
    observed = service.get(ticker, years, refresh=True)
    if observed.prices.empty or observed.status not in ('fresh', 'cached') or observed.currency not in CURRENCIES:
        raise DataError('Fresh supported-currency proxy history is unavailable. Enter identified manual observations.')

    def provenance(series):
        source = getattr(series, 'source', None)
        return asdict(source) if source else None

    evidence = dict(ticker=ticker, currency=observed.currency, reporting=reporting_currency,
                    price=provenance(observed), fx={})
    # Keep the requested listing's own unit even when the contract check
    # will need correction. A second conversion may share an inverse leg.
    required.add(observed.currency)
    memo = {ticker: observed}
    fx = {}
    for currency in CURRENCIES:
        if currency not in required:
            continue
        if currency == reporting_currency:
            fx[currency] = pd.Series(1., index=observed.prices.index)
        else:
            rates = service.cash(currency, reporting_currency, years, refresh=True, memo=memo)
            if rates.status not in ('fresh', 'cached') or rates.currency != reporting_currency:
                raise DataError('Dated FX is unavailable. Existing observations are retained; manual entry remains available.')
            fx[currency] = rates.prices.reindex(observed.prices.index)
            evidence['fx'][currency] = provenance(rates)
    frame = pd.DataFrame(dict(price=observed.prices, **fx))
    if frame.isna().any().any():
        raise DataError('Proxy and FX dates do not fully align. Supply exact dated observations; no forward fill is applied.')
    # Keep editable, empty inactive columns. Activating a currency later
    # requires actual dated FX before a run can proceed.
    empty = dict.fromkeys(CURRENCIES)
    rows = [dict(date=stamp.date().isoformat(), **(empty | row)) for stamp, row in frame.to_dict('index').items()]
    return rows, evidence
