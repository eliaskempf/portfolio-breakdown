"""Analytics data loading and orchestration, independent of Streamlit rendering."""
from datetime import date

import pandas as pd

from portfolio_app.market.service import market_for
from portfolio_app.market.contracts import FXPair
from portfolio_app.analytics.fundamentals import (PUBLIC_FEES, DemoFundamentalsProvider, Fundamentals,
    FundamentalsService, FundFee, Metric, MetricsReader, apply_fund_metadata, fee_key,
    load_fee_overrides, finite)
from portfolio_app.analytics.risk import risk_analytics, native_future_weekly_returns
from portfolio_app.analytics.risk_data import AdjustedHistory, RiskHistoryService, equity_risk_history
from portfolio_app.analytics.risk_sources import record_history, source_table


def load_metrics(holdings, data_dir, *, demo=False, fetch=True, refresh=False):
    provider = DemoFundamentalsProvider() if demo else MetricsReader(market_for(data_dir))
    service = FundamentalsService(provider, None if demo else data_dir / '.cache' / 'fundamentals')
    return compose_metrics(holdings, data_dir, lambda ticker: service.get(ticker, refresh=refresh), demo=demo, fetch=fetch)


def compose_metrics(holdings, data_dir, listing, *, demo=False, fetch=True):
    overrides = load_fee_overrides(data_dir / 'fund-fees.json')
    result, listings = {}, {}
    for row in holdings.drop_duplicates('id').to_dict('records'):
        kind = row.get('instrument_type') or 'unknown'
        ticker = row['ticker']
        if fetch and kind in {'equity', 'etf', 'unknown'} and ticker:
            if ticker not in listings:
                listings[ticker] = listing(ticker)
            snapshot = listings[ticker]
        else:
            snapshot = Fundamentals(ticker, kind)
        if demo and (kind == 'etf' or row.get('isin') in PUBLIC_FEES):
            snapshot = Fundamentals(ticker, 'etf', {
                'fee': Metric(.0025, 'fraction', 'Synthetic demo'),
                'distribution_yield': Metric(.01, 'fraction', 'Synthetic demo'),
                'fund_pe': Metric(22., 'ratio', 'Synthetic demo'),
                'fund_pb': Metric(2.5, 'ratio', 'Synthetic demo'),
                'fund_assets': Metric(5e8, 'EUR', 'Synthetic demo')}, 'fresh', note='Synthetic demo fund metrics')
            # Avoid presenting public issuer fees as invented demo observations.
            synthetic = dict(overrides)
            synthetic.setdefault(fee_key(row), FundFee(.0025, 'Synthetic demo', date.today().isoformat()))
            snapshot = apply_fund_metadata(snapshot, row, synthetic)
        else:
            snapshot = apply_fund_metadata(snapshot, row, overrides)
        result[row['id']] = snapshot
    return result


def _actual_future_risk(valued, data_dir, service, target, years, refresh, memo, histories, failures, status,
                        *, cash_history, today=None, qualified_histories=None):
    """Risk-only projections; actual journal and recorded balances are untouched."""
    from types import SimpleNamespace
    from portfolio_app.derivatives.derivative_market import CATALOG
    from portfolio_app.portfolio.holdings import DataError
    from portfolio_app.funds.leverage_settings import load_leverage_settings
    from portfolio_app.portfolio.positions import read_snapshot
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.ledger.security_history import effective_holdings
    from portfolio_app.workspace.workspace_lock import workspace_lock
    from portfolio_app.studies.study_market import validate_history_for_contract
    factors = {item.position_id for item in load_leverage_settings(data_dir)[0].fund_factors}
    source_positions = None
    extras, exposures, returns = [], {}, {}
    for identity, rows in valued.loc[valued.instrument_type.eq('future')].groupby('id'):
        row = rows.iloc[0]
        native = row.quote_currency
        exposures[identity] = row.get('signed_notional_reporting', float('nan'))
        claim = row.current_value_reporting
        # An unsettled or pending foreign-currency claim has FX risk independent
        # of the future's native market move. This row exists only in risk input.
        if pd.notna(claim) and claim != 0:
            claim_id = 'risk-claim:' + str(identity)
            extras.append(dict(row, id=claim_id, position_id=claim_id, instrument_type='cash',
                               name=str(row['name']) + ' · unsettled claim', shares=1., ticker=''))
            if native != target:
                cash_fx = cash_history(native, 'Unsettled claim', claim_id)
                if cash_fx.prices.empty:
                    failures[claim_id] = 'Unsettled-claim FX history unavailable'
                else:
                    histories[claim_id] = cash_fx.prices
        if pd.notna(exposures[identity]) and exposures[identity] == 0:
            continue
        product = row.get('product', '')
        if not isinstance(product, str) or not product:
            parts = str(row.get('contract_id', '')).split(':')
            product = parts[1] if len(parts) == 3 else ''
        catalog = CATALOG.get(product)
        try:
            supplied = (qualified_histories or {}).get(identity)
            if supplied is not None:
                expected = row.get('proxy_benchmark') or (catalog.underlying if catalog else '')
                convention = row.get('return_convention') or (catalog.return_convention if catalog else 'unknown')
                validate_history_for_contract(supplied, SimpleNamespace(currency=native, return_convention=convention),
                                              benchmark=expected)
                proxy = AdjustedHistory(supplied.values, native, 'provided')
                ticker = supplied.benchmark
                note = 'Explicit qualified contract-currency proxy: ' + supplied.source
            else:
                proxy_id = row.get('proxy_position_id', '')
                candidates = valued.loc[valued.position_id.eq(proxy_id)] if 'position_id' in valued else valued.iloc[:0]
                if candidates.empty and isinstance(proxy_id, str) and proxy_id:
                    if source_positions is None:
                        with workspace_lock(data_dir):
                            holdings = read_snapshot(data_dir / 'holdings.csv').holdings
                            journal, _ = load_journal(data_dir)
                        source_positions = effective_holdings(holdings, journal.securities)
                    candidates = source_positions.loc[source_positions.position_id.eq(proxy_id)]
                if (product not in ('FMWN', 'FMWO', 'FMWB') or len(candidates) != 1 or proxy_id in factors
                        or candidates.iloc[0].get('instrument_type') != 'etf' or candidates.iloc[0].shares <= 0
                        or not candidates.iloc[0].ticker):
                    raise DataError('A qualified contract-currency index proxy is required; no automatic proxy substitution.')
                ticker = candidates.iloc[0].ticker
                proxy = service.in_currency(ticker, native, years, refresh=refresh, memo=memo)
                note = f'Explicit linked ETF {ticker}: approximate MSCI World NTR in {native}; fund costs/tracking differ.'
            record_history(status, str(identity), 'Futures proxy', proxy, member=identity, symbol=ticker,
                           note=note + ' Native variation translated at week-end FX; no FX gain on full notional.')
            if proxy.prices.empty:
                raise DataError('Contract-currency proxy history unavailable')
            fx = None
            current_fx = 1.
            if native != target:
                current_fx = row.get('current_fx_rate', float('nan'))
                observed_fx = cash_history(native, 'Variation', identity)
                if observed_fx.prices.empty:
                    raise DataError('Historical futures settlement FX unavailable')
                fx = observed_fx.prices
            returns[identity] = native_future_weekly_returns(proxy.prices, fx=fx, current_fx=current_fx, today=today)
        except (DataError, ValueError, TypeError) as exc:
            failures[identity] = str(exc)
            record_history(status, str(identity), 'Futures risk',
                           AdjustedHistory(pd.Series(dtype=float), native, 'unavailable', note=str(exc)), member=identity)
    if extras:
        valued = pd.concat([valued, pd.DataFrame(extras)], ignore_index=True)
    return valued, exposures, returns


def _risk_instruments(selected):
    """Keep the first listing for an instrument and require every lot to have a value."""
    # Most selections already have a single row per identity. Avoid constructing
    # a pandas frame and a Series per instrument on that common calculation path.
    ordered = selected.sort_values('id', kind='stable')
    if ordered.id.is_unique:
        for row in ordered.itertuples(index=False):
            if pd.notna(row.id):
                yield row, finite(row.current_value_reporting)
        return
    for _, rows in ordered.groupby('id', sort=False):
        value = rows.current_value_reporting.sum(min_count=len(rows))
        yield next(rows.itertuples(index=False)), finite(value)


def load_risk(valued, data_dir, demo, benchmark, years, refresh=False, *, future=None, portfolio_result=None,
              service=None, today=None, qualified_histories=None, scoped=False, portfolio_net_equity=None):
    service = service or RiskHistoryService.for_workspace(data_dir, demo)
    target = valued.reporting_currency.iloc[0] if len(valued) and 'reporting_currency' in valued else 'EUR'
    actual = (future is None and bool(valued.attrs.get('actual_accounts'))
              and 'instrument_type' in valued and valued.instrument_type.eq('future').any())
    if future is not None and target != 'EUR':
        from portfolio_app.portfolio.holdings import DataError
        raise DataError('Integrated leverage risk currently requires EUR reporting.')
    memo, histories, failures, status = {}, {}, {}, []
    cash = {}

    def cash_history(native, role, member):
        # A foreign balance and its variation can use the same converted
        # series, while still representing distinct economic exposures.
        if native not in cash:
            cash[native] = service.cash(native, target, years, refresh=refresh, memo=memo)
        record_history(status, f'{native}/{target}', role, cash[native],
                       member=member, symbol=FXPair(native, target).key)
        return cash[native]

    bench = service.in_currency(benchmark, target, years, refresh=refresh, memo=memo)
    record_history(status, benchmark, 'Benchmark', bench)
    listings = []
    selected = valued.loc[valued.shares.gt(0)]
    for row, value in _risk_instruments(selected):
        identity = row.id
        kind = getattr(row, 'instrument_type', '')
        if actual and kind == 'future':
            continue
        # Valuation exclusions and zero-weight rows cannot use a history.
        if value is None or value == 0 or (value < 0 and not actual and portfolio_result is None):
            continue
        if kind in ('cash', 'liability'):
            if row.quote_currency != target:
                history = cash_history(row.quote_currency, 'Cash' if row.instrument_type == 'cash' else 'Debt', identity)
                if not history.prices.empty:
                    histories[identity] = history.prices
                else:
                    failures[identity] = 'Historical cash FX unavailable'
            continue
        if not row.ticker or pd.notna(getattr(row, 'manual_price', float('nan'))):
            failures[identity] = 'no supported history for a manual or unlisted asset'
            continue
        listings.append((identity, row))
    if isinstance(service, RiskHistoryService) and service.cached_read is not None:
        tickers = (row.ticker for _, row in listings if row.ticker not in memo)
        memo.update(service.get_many(tickers, years, refresh=refresh))
    for identity, row in listings:
        if getattr(row, 'instrument_type', '') == 'equity':
            isin = getattr(row, 'isin', '')
            history = equity_risk_history(service, row.ticker, isin if pd.notna(isin) else '', target,
                bench.prices, years, refresh=refresh, memo=memo, today=today)
        else:
            history = service.in_currency(row.ticker, target, years, refresh=refresh, memo=memo)
        record_history(status, row.ticker, 'Holding', history, member=identity)
        if not history.prices.empty:
            histories[identity] = history.prices
        else:
            failures[identity] = history.note or 'history unavailable'
    exposures = None
    explicit_returns = None
    # Capital is measured before projecting an unsettled claim into an extra FX
    # risk row. That claim already belongs to the contract's current value.
    capital = selected.current_value_reporting
    kinds = selected.get('instrument_type', pd.Series('', index=selected.index))
    has_backing = selected.loc[kinds.ne('future'), 'current_value_reporting'].gt(0).any()
    if future is not None:
        capital = pd.concat([capital, pd.Series([future.capital_value])], ignore_index=True)
        has_backing = has_backing or future.reference_capital_eur is not None
    subset_capital = float(capital.sum()) if has_backing and capital.map(finite).notna().all() else None
    if actual:
        valued, exposures, explicit_returns = _actual_future_risk(valued, data_dir, service, target, years, refresh,
            memo, histories, failures, status, cash_history=cash_history, today=today, qualified_histories=qualified_histories)
    if portfolio_result is not None and not actual:
        exposures = {}
        if future is not None:
            from portfolio_app.studies.futures_market import PROXY_TICKER
            from portfolio_app.studies.future_projections import FUTURE_SOURCE_ID, risk_position
            identity = FUTURE_SOURCE_ID
            valued = pd.concat([valued, pd.DataFrame([risk_position(future)])], ignore_index=True)
            exposures[identity] = future.notional
            if future.contracts and future.instrument == 'FMWN':
                proxy = service.eur(PROXY_TICKER, years, refresh=refresh, memo=memo)
                if not proxy.prices.empty:
                    histories[identity] = proxy.prices
                else:
                    failures[identity] = 'MSCI World EUR proxy history unavailable'
                record_history(status, f'{future.instrument} via {PROXY_TICKER}', 'Futures proxy', proxy,
                    member=identity, symbol=PROXY_TICKER,
                    note='Approximate index beta using adjusted EUR ETF proxy; signed notional weight.')
            elif future.contracts:
                failures[identity] = 'No supported index-risk proxy for this contract'
    result = risk_analytics(valued, histories, bench.prices, years=years, failures=failures, today=today,
        exposures=exposures, net_equity=portfolio_result.net_equity if portfolio_result is not None else portfolio_net_equity,
        return_series=explicit_returns, scoped=scoped, subset_capital=subset_capital)
    if actual:
        result.note += ' Futures replay native weekly moves at current native notional, converting variation at historical week-end FX; cash, debt and unsettled claims carry separate FX risk.'
    return result, source_table(status, benchmark, result)
