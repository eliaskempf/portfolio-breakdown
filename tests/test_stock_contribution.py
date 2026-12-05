"""Invented companies, weights, trades and market data for Exposure attribution."""
from dataclasses import replace
from datetime import date, timedelta
from hashlib import sha256

import pandas as pd
import pytest
import yaml

from portfolio_app.exposure.contribution_market import ContributionMarket
from portfolio_app.exposure.contribution_sources import contribution_sources
from portfolio_app.exposure.stock_contribution import Source, Weight, estimate_contribution
from portfolio_app.funds.etf import FundSnapshot
from portfolio_app.funds.etf_sources import publish_snapshot
from portfolio_app.ledger.security_history import SecurityBook, SecurityEvent

DAY = date(2025, 2, 3)


def book(position, quantity, *more):
    events = (SecurityEvent(position+'-open', 'opening', str(DAY), quantity=quantity), *more)
    return SecurityBook(position, position, ('1', '', ''), records=events, active_ids=tuple(e.id for e in events))


class Market:
    def change(self, listing, opening, closing):
        return {'AAA': .1, 'BBB': -.05}.get(listing)

    def price(self, listing, opening):
        return {'AAA': 100, 'FUND': 200}.get(listing)


def test_same_period_combination_uses_opening_shares_and_weights():
    buy = SecurityEvent('purchase', 'buy', str(DAY + timedelta(days=1)), quantity=3, price=100, currency='EUR')
    sell = SecurityEvent('sale', 'sell', str(DAY + timedelta(days=2)), quantity=5, price=100, currency='EUR')
    a, b = Weight('AAA', .25), Weight('BBB', .1)
    sources = [Source('stock', 'AAA'), Source('fund', 'FUND', {DAY + timedelta(days=1): (a, b),
                                                               DAY + timedelta(days=2): (Weight('AAA', .5),)})]
    result = estimate_contribution(
        sources, [book('stock', 2, buy, sell), book('fund', 4)], DAY, DAY+timedelta(days=3), Market())
    assert result.direct.amount == 70  # 2, then 5, then zero shares. Trade proceeds are never gain.
    assert result.etf.amount == pytest.approx(56)
    assert result.combined.amount == pytest.approx(106)
    assert result.common_split == pytest.approx((50, 56))
    assert result.direct.start == DAY and result.etf.start == result.combined.start == DAY + timedelta(days=1)


def test_expired_unknown_prices_and_missing_quantities_limit_their_own_interval():
    end = DAY + timedelta(days=38)
    weights = {DAY: (Weight('AAA', .2),), end - timedelta(days=2): (Weight('unknown', .2),)}
    result = estimate_contribution(
        [Source('stock', 'AAA'), Source('fund', 'FUND', weights)], [book('fund', 1)], DAY, end, Market())
    assert result.direct is result.combined is result.common_split is None
    assert (result.etf.start, result.etf.end) == (DAY, DAY + timedelta(days=32))
    assert result.etf.amount == pytest.approx(128)
    only = estimate_contribution([Source('fund', 'FUND', {DAY: ()})], [book('fund', 1)], DAY, end, Market())
    assert only.etf.amount == only.combined.amount == 0


def test_replacement_boundary_and_unresolved_events():
    reset_day = DAY + timedelta(days=2)
    replacement = SecurityEvent('new-balance', 'checkpoint', str(reset_day), quantity=2)
    unknown = SecurityEvent('gap', 'note', str(reset_day + timedelta(days=2)), note='Invented unresolved split')
    result = estimate_contribution([Source('p', 'AAA')], [book('p', 1, replacement, unknown)],
                                           DAY, reset_day + timedelta(days=4), Market())
    assert result.direct.start == reset_day
    assert result.direct.end == reset_day + timedelta(days=1)


def test_archive_rebalance_corrections_absence_and_scope(tmp_path):
    def frame(ticker, weight):
        return pd.DataFrame([dict(constituent_id=ticker, name=ticker, ticker=ticker, isin='', weight=weight)])
    path = tmp_path / 'invented.yaml'
    fund = FundSnapshot('invented', 'Invented equity ETF', 'ZZ1234567890', ('FUND',), date.min,
                        'invented', frame('AAA', .5), path, equity_fund=True)
    for offset, ticker, weight in [(0, 'AAA', .5), (0, 'AAA', .4), (1, 'BBB', 1.), (2, 'BBB', .8)]:
        fund = publish_snapshot(fund, frame(ticker, weight), DAY + timedelta(days=offset),
                                prior=path.read_bytes() if path.exists() else None)
    held = pd.DataFrame([dict(position_id='p', id='stock', name='Company A', ticker='AAA', isin='', instrument_type='equity'),
                         dict(position_id='fund', id='f', name='Fund', ticker='FUND', isin='', instrument_type='etf')])
    def sources():
        return contribution_sources('stock', held, held, [fund], DAY, DAY + timedelta(days=4))
    direct, etf = sources()
    assert direct.weights is None
    assert etf.weights == {DAY: (Weight('AAA', .4),), DAY + timedelta(days=1): (), DAY + timedelta(days=2): None}
    assert [s.position for s in contribution_sources('stock', held.iloc[1:], held, [fund], DAY, DAY+timedelta(days=4))] == ['fund']
    assert len(contribution_sources('stock', held, held, [], DAY, DAY+timedelta(days=4))) == 1
    assert len(contribution_sources('stock', held, held, [replace(fund, proxy_source='invented')], DAY, DAY+timedelta(days=4))) == 1
    first = yaml.safe_load(path.read_text())['holdings_history'][str(DAY)]
    archive = tmp_path / first['file']
    assert sha256(archive.read_bytes()).hexdigest() == first['sha256']
    archive.write_bytes(b'changed')
    assert sources()[1].weights[DAY] is None


def test_adjusted_return_in_reporting_currency_uses_unadjusted_opening_value(tmp_path):
    market = ContributionMarket(tmp_path, 'EUR')
    def data(unit, rows):
        return dict(currency=unit, calendar='XNYS', prices=dict(rows)), sorted(dict(rows))
    end = DAY + timedelta(days=1)
    market.series['AAA'] = data('USD', [(str(DAY), [200, 80]), (str(end), [99, 81])])
    market.series['USDEUR=X'] = data('EUR', [(str(DAY), [.9, .9]), (str(end), [.95, .95])])
    result = estimate_contribution([Source('stock', 'AAA')], [book('stock', 2)], DAY, end, market)
    assert result.direct.amount == result.combined.amount == pytest.approx(360 * (81 * .95 / (80 * .9) - 1))
    market.series['USDEUR=X'] = data('EUR', [(str(DAY), [.9, .9])])
    assert market.change('AAA', DAY, end) is None


def test_etf_only_company_uses_each_linked_securitys_return_and_counts_funds_once():
    holdings = pd.DataFrame([dict(position_id='p1', id='f1', name='First fund', ticker='ONE', isin='', instrument_type='etf'),
                             dict(position_id='p2', id='f2', name='Second fund', ticker='TWO', isin='', instrument_type='etf')])
    def fund(key, ticker, share, fraction):
        frame = pd.DataFrame([dict(constituent_id=share, name='Invented company', ticker=share, isin='',
                                   weight=fraction, analysis_asset_id='reviewed-company')])
        return FundSnapshot(key, 'Invented fund', key.zfill(12), (ticker,), DAY, 'invented', frame, equity_fund=True)
    sources = contribution_sources('reviewed-company', holdings, holdings,
                                   [fund('1', 'ONE', 'AAA', .3), fund('2', 'TWO', 'BBB', .4)],
                                   DAY, DAY+timedelta(days=1), companies=True)
    result = estimate_contribution(sources, [book('p1', 10), book('p2', 10)], DAY, DAY+timedelta(days=1),
                                   Market(), saved_price=lambda position, day: 100)
    assert result.common_split == pytest.approx((0, 10))
    assert result.by_position['p1'].amount == pytest.approx(30)
    assert result.by_position['p2'].amount == pytest.approx(-20)
    assert result.combined.amount == pytest.approx(10)


def test_stock_return_and_as_traded_value_from_provider_are_distinct(monkeypatch, tmp_path):
    import yfinance as yf
    frame = pd.DataFrame({'Close': [100., 99.], 'Adj Close': [90., 91.], 'Stock Splits': [0., 2.]},
                         index=pd.date_range(DAY, periods=2))
    class Listing:
        history_metadata = {'currency': 'GBp'}
        def history(self, **options):
            assert not options['auto_adjust'] and options['actions']
            return frame
    monkeypatch.setattr(yf, 'Ticker', lambda ticker: Listing())
    market = ContributionMarket(tmp_path, 'GBP')
    assert market.price('INVENTED', DAY) == 2  # 100 pence, pre-split units doubled.
    assert market.change('INVENTED', DAY, DAY+timedelta(days=1)) == pytest.approx(91/90 - 1)


def test_source_gap_preserves_other_funds_estimate():
    first = Source('p1', 'FUND', {DAY: (Weight('AAA', .3),)})
    unknown = Source('p2', 'FUND', {DAY: None})
    result = estimate_contribution([first, unknown], [book('p1', 2), book('p2', 3)],
                                   DAY, DAY+timedelta(days=1), Market())
    assert result.by_position['p1'].amount == pytest.approx(12)
    assert result.by_position['p2'] is result.etf is result.combined is None


def test_reviewed_company_keeps_archived_share_identity_after_provider_key_change(tmp_path):
    held = pd.DataFrame([dict(position_id='p', id='fund', name='Fund', ticker='FUND', isin='', instrument_type='etf')])
    original = pd.DataFrame([dict(constituent_id='old-id', name='Invented B', ticker='BBB', isin='ZZ0000000002', weight=.4)])
    fund = FundSnapshot('invented', 'Invented fund', 'ZZ0000000001', ('FUND',), date.min, 'invented', original,
                        tmp_path/'fund.yaml', equity_fund=True)
    fund = publish_snapshot(fund, original, DAY)
    fund = publish_snapshot(fund, original.assign(constituent_id='new-id'), DAY+timedelta(days=1),
                            prior=fund.manifest_path.read_bytes())
    # Providers normally preserve IDs for known ISINs. A reviewed local link
    # may also follow a renamed legacy key across an imported snapshot.
    linked = replace(fund, constituents=fund.constituents.assign(constituent_id='new-id', analysis_asset_id='issuer',
                                                                 analysis_asset_name='Invented company'))
    source, = contribution_sources('issuer', held, held, [linked], DAY, DAY+timedelta(days=3))
    assert source.weights[DAY] == (Weight('BBB', .4),)
