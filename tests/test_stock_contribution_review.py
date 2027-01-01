"""Reproductions from independent reviews. All values and rows are invented."""
from datetime import date, timedelta
from dataclasses import replace

import pandas as pd
import pytest

from portfolio_app.exposure.contribution_lifetime import since_first_purchase
from portfolio_app.exposure.contribution_market import ContributionMarket, _equity_calendar
from portfolio_app.exposure.contribution_sources import contribution_sources
from portfolio_app.exposure.stock_contribution import Source, estimate_contribution
from portfolio_app.funds.etf import FundSnapshot
from portfolio_app.funds.etf_sources import publish_snapshot
from portfolio_app.ledger.security_history import SecurityBook, SecurityEvent
from portfolio_app.performance.history_observations import Observation, ObservationStore

START = date(2025, 2, 3)


def holding(key, *events):
    return SecurityBook(key, key, ('', '', ''), records=events, active_ids=tuple(e.id for e in events))


def flat_market(tmp_path, price):
    market = ContributionMarket(tmp_path, 'EUR')
    stamps = [str(START + timedelta(days=n)) for n in range(10)]
    market.series['A'] = (dict(currency='EUR', calendar='XNYS', splits={},
                               prices={day: [price(n), price(n)] for n, day in enumerate(stamps)}), stamps)
    return market


def test_flat_closed_round_trip_cannot_gain_from_inconsistent_saved_marks(tmp_path):
    opening = SecurityEvent('zero', 'opening', str(START))
    buy = SecurityEvent('purchase', 'buy', str(START), sequence=1, quantity=1, price=100, currency='EUR')
    end = START + timedelta(days=1)
    sell = SecurityEvent('sale', 'sell', str(end), quantity=1, price=100, currency='EUR')
    market = flat_market(tmp_path, lambda i: 100.)
    by_position = since_first_purchase([Source('example', 'A')], [holding('example', opening, buy, sell)], end, market,
                                       saved_price=lambda key, day: 120 if day == START else 100)
    assert by_position['example'].gain.amount == by_position['example'].return_on_cost == 0


def test_confirmed_empty_period_before_later_purchase_preserves_earlier_direct_gains(tmp_path):
    later = START + timedelta(days=4)
    first = holding('early', SecurityEvent('existing', 'opening', str(START), quantity=1))
    empty = SecurityEvent('zero', 'opening', str(later), source='confirmed_zero_start')
    buy = SecurityEvent('buy', 'buy', str(later), quantity=2, sequence=1, price=104, currency='EUR')
    end = START + timedelta(days=6)
    sources = [Source('early', 'A'), Source('late', 'A')]
    def result(event):
        return estimate_contribution(sources, [first, holding('late', event, buy)], START, end,
                                     flat_market(tmp_path, lambda n: 100. + n)).combined
    combined = result(empty)
    assert combined.start == START and combined.amount == pytest.approx(6 + 4)
    assert result(replace(empty, source='manual')).start == later


def test_exact_saved_inverse_trade_fx_and_live_fx_without_stock_actions(tmp_path, monkeypatch):
    fx = Observation('invented', 'fx', 'EUR/USD', str(START), '2', 'EUR', target='USD')
    market = ContributionMarket(tmp_path, 'EUR', start=START, observations=ObservationStore(observations=(fx,)))
    assert market.fx('USD', START) == .5
    market.series['A'] = (dict(currency='USD', calendar='', prices={str(START): [10., 8.]}), [str(START)])
    assert market.price('A', START) == 5.
    import yfinance as yf
    class FX:
        history_metadata = {'currency': 'EUR', 'symbol': 'USDEUR=X'}

        def history(self, **kw):
            assert not kw['actions']
            return pd.DataFrame({'Close': [.9]}, index=pd.DatetimeIndex([str(START)]))
    monkeypatch.setattr(yf, 'Ticker', lambda name: FX())
    assert market._fetch('USDEUR=X')['prices'][str(START)] == [.9, .9]


@pytest.mark.parametrize('venue,zone,calendar', [('JPX','Asia/Tokyo','XTKS'), ('TOR','America/Toronto','XTSE'),
                                                 ('ASX','Australia/Sydney','XASX')])
def test_world_listings_carry_weekends_but_never_fill_missing_weekdays(tmp_path, venue, zone, calendar):
    assert _equity_calendar({'exchangeName':venue,'exchangeTimezoneName':zone}) == calendar
    assert not _equity_calendar({'exchangeName':venue,'exchangeTimezoneName':'Europe/Berlin'})
    market = ContributionMarket(tmp_path, 'EUR')
    friday = '2025-02-07'
    market.series['foreign'] = (dict(currency='EUR', calendar=calendar, prices={friday:[7., 7.]}), [friday])
    assert market.price('foreign', date(2025,2,9)) == 7.
    assert market.price('foreign', date(2025,2,10)) is None


def test_renamed_and_reused_provider_keys_follow_verified_security_across_funds(tmp_path):
    def row(key, isin):
        return pd.DataFrame([dict(constituent_id=key, name='Invented '+key, ticker='', isin=isin, weight=1.)])
    a, b = 'ZZ0000000001', 'ZZ0000000002'
    def publish(key, original, current):
        fund = FundSnapshot(key, key, 'ZZ11111111'+key, (key,), date.min, 'Synthetic', original,
                            tmp_path/(key+'.yaml'), equity_fund=True)
        fund = publish_snapshot(fund, original, START)
        return publish_snapshot(fund, current, START+timedelta(days=1), prior=fund.manifest_path.read_bytes())
    # Fund 01 reused the key for B; fund 02 sold A and renamed its provider key.
    funds = [publish('01', row('selected', b), row('selected', a)),
             publish('02', row('former', a), row('new', b))]
    held = pd.DataFrame([dict(position_id=f.fund_id, id=f.fund_id, isin=f.isin, ticker=f.fund_id,
                              name=f.name, instrument_type='etf') for f in funds])
    sources = contribution_sources('selected', held, held, funds, START, START+timedelta(days=2))
    assert sources[0].weights[START] == ()
    assert sources[1].weights[START][0].listing == 'isin:'+a
    assert sources[1].weights[START+timedelta(days=1)] == ()


def test_inverse_market_fx_fills_only_dates_with_eligible_exchange_evidence(tmp_path):
    market = ContributionMarket(tmp_path, 'EUR')
    market.series['TWDEUR=X'] = (None, [])
    day = str(START)
    market.series['EURTWD=X'] = (dict(currency='TWD', calendar='', prices={day: [35., 35.]}), [day])
    assert market.fx('TWD', START) == pytest.approx(1/35)
    assert market.fx('TWD', START+timedelta(days=1)) is None
