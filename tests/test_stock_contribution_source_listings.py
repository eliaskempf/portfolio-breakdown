"""Synthetic ISIN-only source positions, local provider aliases and reporting FX."""
from datetime import date, timedelta

import pandas as pd
import pytest

from portfolio_app.exposure import contribution_sources as history
from portfolio_app.exposure.contribution_market import ContributionMarket
from portfolio_app.exposure.stock_contribution import estimate_contribution
from portfolio_app.funds.etf import FundSnapshot
from portfolio_app.ledger.security_history import SecurityBook, SecurityEvent
from portfolio_app.market.instruments import Instrument


START = date(2025, 2, 3)
END = START + timedelta(days=1)
STOCK = 'ZZ0000000001'
FUND = 'ZZ0000000002'


def positions():
    return pd.DataFrame([
        dict(position_id='stock', id='stock', name='Invented stock', ticker='', isin=STOCK, instrument_type='equity'),
        dict(position_id='fund', id='fund', name='Invented ETF', ticker='', isin=FUND, instrument_type='etf'),
    ])


def snapshot(tickers):
    constituents = pd.DataFrame([dict(constituent_id='issuer', name='Invented stock', ticker='WRONG-LOCAL',
                                      isin=STOCK, weight=.25, instrument_type='equity')])
    return FundSnapshot('invented', 'Invented ETF', FUND, tickers, START, 'synthetic', constituents, equity_fund=True)


def series(currency, first, last):
    data = dict(currency=currency, calendar='XNYS', prices={str(START): [first, first], str(END): [last, last]})
    return data, sorted(data['prices'])


@pytest.mark.parametrize('companies', [False, True])
def test_isin_only_direct_and_fund_sources_use_verified_listings_and_their_own_currencies(tmp_path, monkeypatch, companies):
    held = positions()
    catalog = [Instrument('WRONG-ISIN', 'Other stock', isin='ZZ0000000003'),
               Instrument('WRONG-KIND', 'Other fund', kind='ETF', isin=STOCK),
               Instrument('FAKE.STOCK', 'Invented stock', isin=STOCK),
               Instrument('FAKE.FUND', 'Invented fund', kind='ETF', isin=FUND)]
    monkeypatch.setattr(history, 'catalog_search', lambda query: catalog)
    asset = 'security:' + STOCK if companies else 'stock'
    direct, etf = history.contribution_sources(asset, held, held, [snapshot(())], START, END, companies=companies)
    assert direct.listing == etf.weights[START][0].listing == 'FAKE.STOCK'
    assert etf.listing == 'FAKE.FUND'
    books = []
    for position, shares in (('stock', 2), ('fund', 1)):
        opening = SecurityEvent('open-' + position, 'opening', str(START), quantity=shares)
        books.append(SecurityBook(position, position, ('1', '', ''), records=(opening,), active_ids=(opening.id,)))
    market = ContributionMarket(tmp_path, 'EUR')
    market.series.update({'FAKE.STOCK': series('USD', 100, 110), 'USDEUR=X': series('EUR', .9, .9),
                          'FAKE.FUND': series('EUR', 200, 200)})
    estimate = estimate_contribution([direct, etf], books, START, END, market)
    assert estimate.common_split == pytest.approx((18., 5.))
    assert estimate.combined.amount == pytest.approx(23.)


def test_tickerless_sources_reuse_held_or_configured_listing_and_allow_missing_evidence(monkeypatch):
    from dataclasses import replace
    held = positions()
    monkeypatch.setattr(history, 'catalog_search', lambda query: [])
    alias = snapshot(('INVENTED.ETF',))
    def listing(holdings, funds):
        sources = history.contribution_sources('stock', held, holdings, funds, START, END)
        return tuple(s.listing for s in sources)
    assert listing(held, [alias]) == ('isin:' + STOCK, 'INVENTED.ETF')
    extra = held.copy()
    extra['ticker'] = ['HELD.STOCK', 'HELD.ETF']
    assert listing(pd.concat([held, extra], ignore_index=True), [alias]) == ('HELD.STOCK', 'HELD.ETF')
    other = replace(alias, fund_id='different', isin='ZZ9999999999')
    assert listing(held, [alias, other]) == ('isin:' + STOCK, '')
    assert listing(held, [snapshot(())]) == ('isin:' + STOCK, '')
    monkeypatch.setattr(history, 'CATALOG_BY_TICKER', {'INVENTED.ETF': Instrument('INVENTED.ETF', 'Other stock', isin=STOCK)})
    assert listing(held, [alias]) == ('isin:' + STOCK, '')


def test_issuer_local_symbol_cannot_select_an_unrelated_live_listing(tmp_path, monkeypatch):
    held = positions().iloc[1:].copy()
    held['ticker'] = 'FAKE.FUND'
    fund = snapshot(('FAKE.FUND',))
    from dataclasses import replace
    local = fund.constituents.assign(name='Invented Paris Industrial', isin='', ticker='AI')
    fund = replace(fund, constituents=local)
    source, = history.contribution_sources('issuer', held, held, [fund], START, END)
    weight, = source.weights[START]
    assert weight.fraction == .25
    live = ContributionMarket(tmp_path, 'EUR')
    live.series['AI'] = series('EUR', 100, 150)
    monkeypatch.setattr(live, '_fetch', lambda *args, **kwargs: pytest.fail('Unverified price request'))
    assert live.change(weight.listing, START, END) is None
    assert any('unverified' in note for note in live.notes)
    demo = ContributionMarket(tmp_path, 'EUR', demo=True)
    symbols = []
    def fake_prices(ticker):
        symbols.append(ticker)
        return series('EUR', 100, 110)[0]
    monkeypatch.setattr(demo, '_fetch', fake_prices)
    assert demo.change(weight.listing, START, END) == pytest.approx(.10)
    assert symbols == ['AI']


def test_isinless_local_alias_requires_corroborating_held_security_or_explicit_yahoo_ticker():
    from dataclasses import replace
    held = positions()
    held.loc[0, ['id','name','isin','ticker']] = ['issuer','Invented Paris Industrial','','AI.PA']
    fund = snapshot(('FAKE.FUND',))
    local = fund.constituents.assign(name='Invented Paris Industrial', isin='', ticker='AI', company_asset_id='issuer')
    def symbol(frame):
        selected = held.iloc[1:]
        source, = history.contribution_sources('issuer', selected, held, [replace(fund, constituents=frame)], START, END)
        return source.weights[START][0].listing
    assert symbol(local) == 'AI.PA'
    assert symbol(local.assign(name='Invented unrelated issuer')).startswith('local:')
    # A provider that explicitly identifies its price feed can keep a separate display ticker.
    assert symbol(local.assign(yahoo_ticker='LOCAL.MK')) == 'LOCAL.MK'


def test_merged_classes_distinguish_partial_absence_from_exhaustive_or_zero(tmp_path):
    from dataclasses import replace
    from portfolio_app.funds.etf_sources import publish_snapshot
    from portfolio_app.exposure.stock_contribution import Weight
    held = positions().iloc[1:].copy()
    held['ticker'] = 'FAKE.FUND'
    def row(key, weight):
        return dict(constituent_id=key, name='Invented ' + key, ticker=key, yahoo_ticker='FAKE.' + key,
                    isin='', weight=weight, instrument_type='equity')
    fund = replace(snapshot(('FAKE.FUND',)), as_of=date.min, manifest_path=tmp_path/'fund.yaml')
    dates = [START + timedelta(days=n) for n in range(5)]
    frames = [[row('A', .25)], [row('A', .25), row('OTHER', .75)], [row('A', .25), row('B', 0.)],
              [row('A', .25), row('B', .10)], [row('A', .25), row('B', .15)]]
    for day, rows in zip(dates, frames):
        fund = publish_snapshot(fund, pd.DataFrame(rows), day,
                                prior=fund.manifest_path.read_bytes() if fund.manifest_path.exists() else None)
    reviewed = fund.constituents.assign(analysis_asset_id='merged', analysis_asset_name='Invented issuer')
    source, = history.contribution_sources('merged', held, held, [replace(fund, constituents=reviewed)],
                                           dates[0], dates[-1])
    assert source.weights[dates[0]] is None  # The partial archive omits the second known class.
    assert source.weights[dates[1]] == source.weights[dates[2]] == (Weight('FAKE.A', .25),)
    assert source.weights[dates[3]] == (Weight('FAKE.A', .25), Weight('FAKE.B', .10))
    # No evidence links OTHER to this issuer. Its absence cannot invalidate the reported class.
    one_class = fund.constituents.assign(analysis_asset_id=['single', 'other'], analysis_asset_name=['Single','Other'])
    single, = history.contribution_sources('single', held, held, [replace(fund, constituents=one_class)],
                                           dates[0], dates[-1])
    assert single.weights[dates[0]] == (Weight('FAKE.A', .25),)
