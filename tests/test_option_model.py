"""Invented vanilla contracts and an independent one-year European benchmark."""

from dataclasses import replace
from datetime import date
import math
import pandas as pd
import pytest

from test_options import LOW, HIGH, OptionMark, project, opened
from portfolio_app.derivatives.option_model import sensitivities, payoff
from portfolio_app.exposure.portfolio_exposure import calculate_portfolio_exposure
from portfolio_app.exposure.exposure_workspace import analysis_sources, analysis_contributions
from portfolio_app.funds.etf import FundSnapshot
from portfolio_app.portfolio.holdings import DataError

CALL = replace(LOW, strike=100, expiry='2026-01-01', exercise='european')
DAY = '2025-01-01'


def test_benchmark_and_units():
    def model(s=100, v=0.2, r=0.05):
        return sensitivities(CALL, DAY, s, r, 0, v)

    g = model()
    assert g.value == pytest.approx(10.4505836)
    assert g.delta == pytest.approx(0.63683065)
    assert g.gamma == pytest.approx((model(100.01).delta - model(99.99).delta) / 0.02)
    assert g.vega == pytest.approx(0.37524, rel=0.001)
    assert g.rho == pytest.approx(0.53232, rel=0.001)
    assert g.theta == pytest.approx(-0.01758, rel=0.001)
    assert sensitivities(CALL, DAY, 100, 0.05, 0, premium=g.value).volatility == pytest.approx(0.2)
    put = replace(CALL, right='put', exercise='american')
    early = sensitivities(put, DAY, 100, 0.05, 0, 0.2)
    assert early.value == pytest.approx(6.09, abs=0.015)
    assert -0.43 < early.delta < -0.39
    assert sensitivities(put, DAY, 100, 0.05, 0, premium=early.value).volatility == pytest.approx(0.2)
    assert sensitivities(CALL, '2025-12-31', 100, 0.05, 0, 0.2).theta < 0
    for args in [(DAY, 150, 0.05, 0, None, 2), (DAY, 100, 0.05, None, 0.2), (CALL.expiry, 100, 0.05, 0, 0.2)]:
        with pytest.raises(DataError):
            sensitivities(CALL, *args)


def test_kinks_and_tail():
    result = payoff([(replace(CALL, strike=k), n) for k, n in [(180, 1), (200, -2), (220, 1)]], -400)
    assert result.breakevens == (184, 216)
    assert (result.max_profit, result.max_loss) == (1600, 400)
    assert payoff([(CALL, -1)], 500).max_loss == math.inf
    assert payoff([(CALL, 1)], -500).breakevens == (105,)
    with pytest.raises(DataError):
        payoff([(CALL, 1), (LOW, -1)], 0)


def test_option_on_fund_preserves_residual_and_funded_value():
    marks = {c.id: OptionMark(c, '2025-01-07', p, 420, d) for c, p, d in [(LOW, 55, 0.8), (HIGH, 23, 0.45)]}
    valued = project(opened(), marks)
    fund = FundSnapshot(
        'f',
        'Invented fund',
        'ZZ0000000000',
        ('SYN',),
        date(2025, 1, 1),
        'Synthetic',
        pd.DataFrame([dict(constituent_id='company', name='Company', ticker='', isin='', weight=0.8)]),
        equity_fund=True,
    )
    exposure = calculate_portfolio_exposure(valued, funds=[fund], reporting_currency='USD')
    sources = analysis_sources(valued, exposure)
    legs = sources.loc[sources.instrument_type.eq('option')].position_id.tolist()
    rows = analysis_contributions(exposure, sources, [fund], legs, expanded_funds=[fund])
    assert len(rows) == 4 and rows.value.sum() == pytest.approx(14700)
    assert rows.value[rows.asset_name.str.contains('Other')].sum() == pytest.approx(2940)
    assert exposure.market_amount(gross=True) == pytest.approx(52500)
    single = analysis_contributions(exposure, sources, [fund], legs)
    assert set(single.asset_id) == {LOW.underlying_id}
    funded = analysis_contributions(exposure, sources, [fund], legs, measure='Funded value', expanded_funds=[fund])
    assert len(funded) == 2 and funded.value.sum() == pytest.approx(3200)


def test_scenario_equity_and_exposure_do_not_double_count_the_premium():
    from portfolio_app.derivatives.option_scenarios import scenario

    args = dict(
        legs=[(CALL, 2)],
        debit=2000,
        rate=0.05,
        dividend=0,
        volatility=0.2,
        equity=10000,
        gross=7000,
        underlying=500,
    )
    what = scenario(**args, stamp=DAY, spot=100)
    assert what.equity == pytest.approx(10000 + 200 * 10.45058 - 2000)
    assert what.shares == pytest.approx(127.36613)
    assert what.weight == pytest.approx((500 + 100 * what.shares) / what.equity)
    assert what.gross_multiple == pytest.approx((7000 + 100 * what.shares) / what.equity)
    end = scenario(**args, stamp=CALL.expiry, spot=120)
    assert end.gain == 2000 and end.shares is end.gross_multiple is None
    short = scenario([(CALL, -1)], -1000, DAY, 100, 0, 0, 0.2)
    assert short.shares < 0


def test_signed_greeks_keep_missing_legs_unknown_and_skip_unneeded_model(monkeypatch):
    from test_options import DAY, SPREAD
    from portfolio_app.derivatives import option_model
    from portfolio_app.derivatives.option_valuation import strategy_results
    from portfolio_app.ledger.account_journal import replay
    from portfolio_app.market.option_market import Quote

    def unexpected(*args):
        pytest.fail("A complete quote already has all sensitivities")

    quotes = {c.id: Quote(c.id, DAY, 25, 420, "Synthetic", DAY + "T12:00:00+00:00",
                          delta=d, gamma=.01, theta=-.02, vega=.5, rho=.3)
              for c, d in ((LOW, .8), (HIGH, .45))}
    marks = {c.id: quotes[c.id].mark(c) for c in (LOW, HIGH)}
    legs = strategy_results(replay(opened()), DAY, marks)[SPREAD.id].legs
    monkeypatch.setattr(option_model, "sensitivities", unexpected)
    rows, totals = option_model.position_greeks(legs, quotes)
    assert sorted(row["Theta"] for row in rows) == [-2, 2]
    assert totals == {"Delta": 35, "Theta": 0, "Rho": 0, "Gamma": 0, "Vega": 0}
    partial = strategy_results(replay(opened()), DAY, {LOW.id: marks[LOW.id]})[SPREAD.id]
    assert option_model.position_greeks(partial.legs, quotes)[1] == {}
    other = replace(legs[0].balance.contract, underlying_id="another")
    mixed = [replace(legs[0], balance=replace(legs[0].balance, contract=other)), legs[1]]
    assert option_model.position_greeks(mixed, quotes)[1] == {}
