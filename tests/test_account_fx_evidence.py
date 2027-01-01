"""One invented account. Neither the FX clock nor the leg sources are inferred from the portfolio."""
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from portfolio_app.ledger.account_journal import Event, append_events
from portfolio_app.market.acquisition import Coverage, Failure, Provenance
from portfolio_app.market.contracts import Basis
from portfolio_app.market.prices import PriceResult, Quote
from portfolio_app.portfolio.actual_portfolio import journal_positions
from portfolio_app.portfolio.portfolio import prepare_portfolio
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.portfolio.valuation import valuation_sources
from test_actual_portfolio import invented


NOW = datetime(2026, 9, 4, 17, tzinfo=timezone.utc)
EARLIER = NOW - timedelta(hours=5)


def inputs(directory):
    prices, journal, _ = invented(directory)
    from portfolio_app.application import PortfolioInputs
    snapshot = read_snapshot(directory / 'holdings.csv')
    journal = append_events(journal, (
        Event('usd', '2026-01-03', 'cash_open', account_id='a', currency='USD', amount=30),
        Event('loan', '2026-01-03', 'debt_open', account_id='a', currency='USD', amount=7, reference='synthetic')))
    return PortfolioInputs(snapshot, None, {}, []), journal, prepare_portfolio(snapshot.holdings, prices)


def market(stale=True, missing=False):
    def fx(code, *, refresh):
        if code == 'EUR':
            return PriceResult(Quote(1., 'EUR', NOW), 'identity')
        if missing and code == 'USD':
            return PriceResult(None, 'unavailable', 'sensitive reason')
        usd = code == 'USD'
        observed = EARLIER if usd else NOW
        src = Provenance('u' if usd else 'p', 'Test prices', Basis.FX, observed.isoformat(),
                         Coverage(currency='EUR'), Failure.TEMPORARY if usd else None)
        failed = usd and stale
        return PriceResult(Quote(.9 if usd else 1.2, 'EUR', observed, src),
                           'cached fallback' if failed else 'fresh', 'sensitive reason' if failed else '')
    return SimpleNamespace(fx=Mock(side_effect=fx), now=lambda: NOW)


def test_current_conversion_keeps_earliest_observation_and_each_leg_after_projection(tmp_path):
    from portfolio_app.interface.shared.quote_sources import describe_source

    _, journal, valued = inputs(tmp_path)
    prices = market()
    projected = journal_positions(valued, journal, prices, reporting_currency='GBP')
    rows = projected.loc[projected.quote_currency == 'USD']
    assert len(rows) == 2 and rows.fx_status.eq('stale').all()
    assert rows.fx_observed_at.eq(EARLIER.isoformat()).all() and rows.fx_age_hours.eq(5.).all()
    assert rows.current_value_reporting.sum() == pytest.approx((30-7)*.9/1.2)
    assert rows.fx_to_reporting.tolist() == pytest.approx([.75, .75])
    assert 'sensitive reason' not in projected.to_csv()
    assert 'Test prices' not in json.dumps(projected.attrs['valuation_sources'])
    for position in rows.position_id:
        source = valuation_sources(projected.copy(), position).fx
        assert source.retrieved == NOW.isoformat() and source.provider == 'calculated'
        assert [leg.status for leg in source.legs] == ['cached fallback', 'fresh']
        detail = describe_source(source, display=False)
        assert EARLIER.isoformat() in detail and NOW.isoformat() in detail
        assert 'Backup source' in detail and 'Refresh failed' in detail
    assert valuation_sources(valued, 'position-0').fx.provider == 'local'
    assert valuation_sources(projected, 'position-0').fx.provider == 'calculated'


@pytest.mark.parametrize('rate,expected,dates', [
    ({('USD','EUR'): ('0.875', '2026-02-04')}, .875, ('2026-02-04',)),
    ({('EUR','USD'): ('1.25', '2026-02-03')}, .8, ('2026-02-03',)),
    ({('GBP','USD'): ('1.5', '2026-02-04'), ('GBP','EUR'): ('1.2', '2026-02-03')}, .8,
     ('2026-02-04', '2026-02-03')),
])
def test_manual_priority_keeps_actual_pair_dates_and_identity_without_market_calls(tmp_path, rate, expected, dates):
    _, journal, valued = inputs(tmp_path)
    manual = {pair: dict(rate=value, date=stamp, source='sensitive manual note')
              for pair, (value, stamp) in rate.items()}
    prices = market()
    projected = journal_positions(valued, journal, prices, fx_rates=manual)
    assert not prices.fx.called
    usd = projected.loc[projected.quote_currency == 'USD']
    assert usd.fx_status.eq('manual').all() and usd.fx_observed_at.eq(min(dates)).all()
    assert usd.fx_age_hours.isna().all()
    assert usd.current_value_reporting.sum() == pytest.approx((30-7)*expected)
    evidence = valuation_sources(projected, usd.position_id.iloc[0])
    assert evidence.fx is None
    assert evidence.manual_fx == tuple((*pair, when) for pair, when in zip(rate, dates, strict=True))
    assert 'sensitive manual note' not in repr(evidence) + projected.to_csv()
    assert projected.loc[projected.position_id == 'position-0', 'fx_status'].item() == 'identity'
    assert valuation_sources(projected, 'position-0').fx is None


def test_replaced_account_cash_does_not_count_as_a_manually_maintained_price(tmp_path):
    from portfolio_app.interface.shared.notifications_ui import notification_fingerprints

    _, journal, valued = inputs(tmp_path)
    projected = journal_positions(valued, journal, market())
    status = SimpleNamespace(estimated_costs=0, problems=pd.DataFrame())
    assert notification_fingerprints(valued, status)
    assert not notification_fingerprints(projected, status)

@pytest.mark.parametrize('missing', (False, True))
def test_projected_status_uses_current_rows_and_shares_refresh_between_account_and_ordinary_cash(tmp_path, missing):
    from dataclasses import replace
    from portfolio_app.application import AccountInputs, prepare_application
    from portfolio_app.ledger.account_journal import replay

    portfolio, journal, _ = inputs(tmp_path)
    journal = replace(journal, positions=(), contracts=(), events=tuple(
        event for event in journal.events if not event.position_id))
    with (tmp_path / 'holdings.csv').open('a') as holdings:
        holdings.write('other,Other cash,,10,cash,non_equity,1,EUR,2026-01-03,Independent,units\n')
    portfolio = portfolio._replace(snapshot=read_snapshot(tmp_path / 'holdings.csv'))
    accounts = AccountInputs(journal, replay(journal), {}, {}, {})
    prices = market(missing=missing)
    prepared = prepare_application(portfolio, prices, reporting_currency='GBP', accounts=accounts, refresh=True)
    status = prepared.status
    assert status.missing_costs == status.estimated_costs == 0
    assert (status.missing_prices, status.stale_quotes) == ((2, 0) if missing else (0, 2))
    assert len(status.problems) == 2
    assert not status.problems.attrs
    assert status.problems.valuation_note.str.contains('Missing USD/GBP' if missing else 'stale exchange rate').all()
    assert 'sensitive reason' not in status.problems.to_csv()
    assert sorted(call.args[0] for call in prices.fx.call_args_list) == ['EUR', 'GBP', 'USD']
    assert all(call.kwargs == {'refresh': True} for call in prices.fx.call_args_list)
    assert prepared.valued.attrs['account_fx_rates']['USD'] == (None if missing else .75)


def test_linked_cash_uses_manual_account_fx_without_first_fetching_a_discarded_price(tmp_path):
    from dataclasses import replace
    from portfolio_app.application import AccountInputs, prepare_application
    from portfolio_app.ledger.account_journal import replay
    from portfolio_app.portfolio.holdings import DataError

    portfolio, journal, _ = inputs(tmp_path)
    journal = replace(journal, positions=(), contracts=(), events=tuple(
        event for event in journal.events if not event.position_id))
    rates = {('EUR', 'GBP'): dict(rate='0.8', date='2026-01-04'),
             ('USD', 'EUR'): dict(rate='0.9', date='2026-01-03')}
    accounts = AccountInputs(journal, replay(journal), {}, rates, {})
    prices = market()
    result = prepare_application(portfolio, prices, reporting_currency='GBP', accounts=accounts, refresh=True)
    assert not prices.fx.called
    assert result.status.problems.empty and result.valued.fx_status.eq('manual').all()
    assert result.valued.current_value_reporting.sum() == pytest.approx((20000 + 23 * .9) * .8)
    # Validate the original opening snapshot even though only its replacement gets priced.
    portfolio.snapshot.holdings.loc[0, 'shares'] = 9999.
    with pytest.raises(DataError, match='changed outside Accounts'):
        prepare_application(portfolio, prices, reporting_currency='GBP', accounts=accounts)
    assert not prices.fx.called
