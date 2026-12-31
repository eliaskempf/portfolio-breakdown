"""Synthetic risk history evidence, including cross rates and older saved facts."""
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.analytics.analytics_service import load_risk
from portfolio_app.analytics.risk import weekly_returns
from portfolio_app.analytics.risk_data import AdjustedHistory, RiskHistoryService
from portfolio_app.market.acquisition import Coverage, Provenance
from test_actual_risk import TODAY, actual, future, history, market, qualified, row


EARLY = '2026-09-26T05:30:00+00:00'
LATE = '2026-09-26T14:00:00+00:00'


def observed(prices, currency, provider, *, stale=False, complete=True, through=''):
    retrieved = EARLY if stale else LATE
    day = prices.index[-1].date().isoformat()
    coverage = Coverage(day, currency, last=day, complete=complete, confirmed_through=through or day)
    return AdjustedHistory(prices, currency, 'stale' if stale else 'fresh', retrieved,
        'Invented check failed' if stale else '', Provenance(provider, 'Invented origin', 'Adjusted', retrieved, coverage))


class Inputs(RiskHistoryService):
    def __init__(self, data):
        super().__init__(None)
        self.data = data
        self.reads, self.pairs = [], []

    def get(self, ticker, years=3, *, refresh=False):
        self.reads.append(ticker)
        return self.data[ticker]

    def cash(self, source, target, years=3, **kwargs):
        self.pairs.append((source, target))
        return super().cash(source, target, years, **kwargs)


def test_one_stale_history_for_cash_debt_claim_and_variation(tmp_path):
    fx = history(market())
    service = Inputs({'BENCH': observed(fx, 'EUR', 'Index'),
                      'USDEUR=X': observed(fx, 'EUR', 'Currency vendor', stale=True)})
    portfolio = actual([row('cash', 'cash', 100), row('debt', 'liability', -40), future(10)])
    result, status = load_risk(portfolio, tmp_path, False, 'BENCH', 3, service=service, today=TODAY,
        portfolio_result=SimpleNamespace(net_equity=70.), qualified_histories=qualified(fx * 0 + 100))
    assert service.reads == ['BENCH', 'USDEUR=X']
    assert service.pairs == [('USD', 'EUR')]
    assert result.status == 'complete' and result.beta == pytest.approx(1.)
    assert result.holdings.loc['future:synthetic', 'Beta contribution'] == 0
    assert result.holdings.loc['debt', 'Weight'] == pytest.approx(-40/70)
    assert result.holdings.loc['risk-claim:future:synthetic', 'Weight'] == pytest.approx(10/70)
    older = status.loc[status.Status == 'stale']
    assert set(older.Role) == {'Cash', 'Debt', 'Unsettled claim', 'Variation'}
    assert set(older.Input) == {'USD/EUR'}
    assert set(older.Provider) == {'Currency vendor'}
    assert set(older.Retrieved) == {EARLY}
    assert set(older['As of']) == {'2026-09-25'}
    assert older.Note.str.contains('Invented check failed').all()
    proxy = status.loc[status.Role == 'Futures proxy'].iloc[0]
    assert proxy.Status == 'provided' and not proxy.Retrieved
    assert status.attrs['benchmark_symbol'] == 'BENCH'


def test_historical_fx_keeps_each_pair_and_its_own_status(tmp_path):
    prices = history(market())
    sterling = prices * 0 + 1.1
    service = Inputs({'BENCH': observed(prices, 'GBP', 'Index'),
                      'USDEUR=X': observed(prices, 'EUR', 'Dollar'),
                      'GBPEUR=X': observed(sterling, 'EUR', 'Pound', stale=True)})
    portfolio = actual([row('cash', 'cash', 101), row('debt', 'liability', -1, 'EUR'),
                        row('pounds', 'cash', 5, 'GBP')], target='GBP')
    result, status = load_risk(portfolio, tmp_path, False, 'BENCH', 3, service=service, today=TODAY, refresh=True,
                               portfolio_result=SimpleNamespace(net_equity=105.))
    assert result.status == 'complete'
    assert service.reads == ['BENCH', 'USDEUR=X', 'GBPEUR=X']
    assert sorted(service.pairs) == [('EUR', 'GBP'), ('USD', 'GBP')]
    assert set(status.loc[status.Status == 'stale', 'Input']) == {'GBP/EUR'}
    cash = status.loc[status.Role == 'Cash'].set_index('Input')
    assert set(cash.index) == {'USD/EUR', 'GBP/EUR'}
    assert cash.at['USD/EUR', 'Operation'] == 'Multiply' and cash.at['USD/EUR', 'Retrieved'] == LATE
    assert cash.at['GBP/EUR', 'Operation'] == 'Divide' and cash.at['GBP/EUR', 'Retrieved'] == EARLY
    debt = status.loc[status.Role == 'Debt'].iloc[0]
    assert debt.Input == 'GBP/EUR' and debt.Operation == 'Divide'
    assert debt.Provider == 'Pound' and debt.Origin == 'Invented origin'


@pytest.mark.parametrize('proxy_older', [False, True])
def test_proxy_and_settlement_fx_have_separate_evidence(tmp_path, proxy_older):
    prices = history(market())
    (tmp_path / 'holdings.csv').write_text('id,name,shares,instrument_type,position_key,ticker\n'
        'proxy,Invented proxy,1,etf,proxy,SYNTH\n')
    portfolio = actual([row('cash', 'cash', 100, 'EUR'), future(proxy_position_id='proxy')])
    service = Inputs({'BENCH': observed(prices, 'EUR', 'Index'),
                      'SYNTH': observed(prices, 'USD', 'Proxy', stale=proxy_older),
                      'USDEUR=X': observed(prices * 0 + .9, 'EUR', 'FX', stale=not proxy_older)})
    _, status = load_risk(portfolio, tmp_path, False, 'BENCH', 3, service=service, today=TODAY,
                          portfolio_result=SimpleNamespace(net_equity=100.))
    old = status.loc[status.Status == 'stale']
    assert old.Input.tolist() == (['SYNTH'] if proxy_older else ['USD/EUR'])
    assert old.Retrieved.tolist() == [EARLY]
    assert set(status.loc[status.Status == 'fresh', 'Retrieved']) == {LATE}


def test_legacy_fx_cannot_promote_a_thursday_to_a_friday_close(tmp_path):
    prices = pd.Series([100., 110., 123.], index=pd.to_datetime(['2025-11-21', '2025-11-27', '2025-11-28']))
    prices.attrs['confirmed_through'] = '2025-11-28'
    fx = prices.iloc[:2].copy()
    fx.attrs['confirmed_through'] = '2025-11-27'
    service = Inputs({'LOCAL': AdjustedHistory(prices, 'USD'), 'USDEUR=X': AdjustedHistory(fx, 'EUR', 'stale')})
    result = service.in_currency('LOCAL', 'EUR')
    assert result.source is None
    assert result.prices.attrs.get('confirmed_through') == '2025-11-27'
    assert weekly_returns(result.prices, today='2025-11-30').dropna().empty


def test_partial_history_is_distinct_from_a_failed_refresh(tmp_path):
    prices = history(market())
    service = Inputs({'BENCH': observed(prices, 'EUR', 'Index'),
                      'USDEUR=X': observed(prices.iloc[:-1], 'EUR', 'Dollar', complete=False)})
    portfolio = actual([row('cash', 'cash', 100)])
    result, sources = load_risk(portfolio, tmp_path, False, 'BENCH', 3, service=service, today=TODAY)
    assert result.end == '2026-09-18'
    fx = sources.loc[sources.Role == 'Cash'].iloc[0]
    assert fx.Status == 'fresh' and fx.Coverage == 'partial'
    assert fx['Confirmed through'] == fx['As of'] == '2026-09-18'
    assert fx.Retrieved == LATE


def test_zero_missing_and_unused_currencies_do_not_request_fx(tmp_path):
    prices = history(market())
    service = Inputs({'BENCH': observed(prices, 'EUR', 'Index')})
    portfolio = actual([row('cash', 'cash', 100, 'EUR'), row('flat', 'cash', 0, 'USD'),
                        row('unknown', 'cash', float('nan'), 'GBP')])
    result, status = load_risk(portfolio, tmp_path, False, 'BENCH', 3, service=service, today=TODAY,
                               portfolio_result=SimpleNamespace(net_equity=100.))
    assert service.reads == ['BENCH'] and not service.pairs
    assert result.beta == 0 and result.status == 'partial'
    assert list(result.excluded) == ['unknown'] and 'flat' in result.holdings.index
    assert status.Role.tolist() == ['Benchmark']


def test_excluded_stale_cash_does_not_describe_the_included_estimate(tmp_path):
    prices = history(market())
    service = Inputs({'BENCH': observed(prices, 'EUR', 'Index'),
                      'USDEUR=X': observed(prices.iloc[-10:], 'EUR', 'Short series', stale=True)})
    portfolio = actual([row('cash', 'cash', 100, 'EUR'), row('foreign', 'cash', 10)])
    result, status = load_risk(portfolio, tmp_path, False, 'BENCH', 3, service=service, today=TODAY)
    assert result.status == 'partial' and 'foreign' in result.excluded
    assert status.loc[status.Status == 'stale', 'Use'].tolist() == ['Excluded']
    assert status.loc[status.Use == 'Included', 'Input'].tolist() == ['BENCH']


def test_missing_fx_marks_the_pair_without_labelling_the_proxy_stale(tmp_path):
    prices = history(market())
    service = Inputs({'BENCH': observed(prices, 'EUR', 'Index'),
                      'USDEUR=X': AdjustedHistory(pd.Series(dtype=float), '', 'unavailable')})
    portfolio = actual([row('cash', 'cash', 100, 'EUR'), future(2.)])
    result, status = load_risk(portfolio, tmp_path, False, 'BENCH', 3, service=service, today=TODAY,
        portfolio_result=SimpleNamespace(net_equity=102.), qualified_histories=qualified(prices))
    assert result.status == 'partial' and result.beta == 0
    fx = status.loc[status.Input == 'USD/EUR']
    assert fx.Status.eq('unavailable').all() and set(fx.Role) == {'Unsettled claim', 'Variation'}
    assert fx.Use.eq('Excluded').all()
    assert status.loc[status.Role == 'Futures proxy', 'Status'].tolist() == ['provided']
    assert service.pairs == [('USD', 'EUR')]


def test_benchmark_and_adjusted_holding_with_same_symbol_keep_both_roles(tmp_path):
    prices = history(market())
    service = Inputs({'SAME': observed(prices, 'EUR', 'Index')})
    position = row('owned', 'etf', 100, 'EUR')
    position['ticker'] = 'SAME'
    result, status = load_risk(actual([position]), tmp_path, False, 'SAME', 3, service=service, today=TODAY)
    assert result.beta == pytest.approx(1.)
    assert service.reads == ['SAME']
    assert status.Instrument.tolist() == ['SAME', 'SAME']
    assert status.Role.tolist() == ['Benchmark', 'Holding']


def test_cross_with_missing_dollar_rate_names_the_missing_input(tmp_path):
    prices = history(market())
    service = Inputs({'BENCH': observed(prices, 'GBP', 'Index'),
                      'USDEUR=X': AdjustedHistory(pd.Series(dtype=float), '', 'unavailable')})
    portfolio = actual([row('cash', 'cash', 100, 'GBP'), row('foreign', 'cash', 5)], target='GBP')
    result, status = load_risk(portfolio, tmp_path, False, 'BENCH', 3, service=service, today=TODAY)
    assert 'foreign' in result.excluded
    cash = status.loc[status.Role == 'Cash'].iloc[0]
    assert cash.Instrument == 'USD/GBP' and cash.Input == 'USD/EUR'
    assert cash.Status == 'unavailable' and cash.Use == 'Excluded'


def test_conversion_marks_skipped_dates_without_misattributing_refresh_failure(tmp_path):
    prices = history(market())
    service = Inputs({'BENCH': observed(prices, 'EUR', 'Index'),
                      'LOCAL': observed(prices, 'USD', 'Listing'),
                      'USDEUR=X': observed(prices.drop(prices.index[-4]), 'EUR', 'FX', stale=True)})
    portfolio = actual([dict(row('share', 'equity', 100), ticker='LOCAL')])
    result, status = load_risk(portfolio, tmp_path, False, 'BENCH', 3, service=service, today=TODAY)
    assert result.status == 'complete'
    holding = status.loc[status.Role == 'Holding'].set_index('Input')
    assert set(holding.Coverage) == {'Dates omitted'}
    assert holding.loc['LOCAL', 'Status'] == 'fresh'
    assert not holding.loc['LOCAL', 'Note']
    assert holding.loc['USD/EUR', 'Note'] == 'Invented check failed'


@pytest.mark.parametrize('second', [50., float('nan')], ids=['complete', 'missing'])
def test_one_history_per_valued_instrument_across_accounts(tmp_path, second):
    prices = history(market())
    service = Inputs({'BENCH': observed(prices, 'EUR', 'Index'),
                      'LOCAL': observed(prices, 'EUR', 'Listing')})
    portfolio = actual([dict(row('share', 'equity', 50., 'EUR'), ticker='LOCAL', account='First'),
                        dict(row('share', 'equity', second, 'EUR'), ticker='LOCAL', account='Second'),
                        row('base', 'cash', 50., 'EUR')])
    result, status = load_risk(portfolio, tmp_path, False, 'BENCH', 3, service=service, today=TODAY)
    if pd.notna(second):
        assert service.reads == ['BENCH', 'LOCAL']
        assert status.Role.tolist() == ['Benchmark', 'Holding']
        assert result.holdings.loc['share', 'Weight'] == pytest.approx(2/3)
    else:
        assert service.reads == ['BENCH']
        assert result.status == 'partial'
        assert 'missing current valuation' in result.excluded['share']
