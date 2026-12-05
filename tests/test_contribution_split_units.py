"""Reconcile ledger unit changes against dated provider corporate actions."""

from datetime import date, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.exposure.contribution_lifetime import since_first_purchase
from portfolio_app.exposure.contribution_market import ContributionMarket
from portfolio_app.exposure.stock_contribution import Source, Weight, estimate_contribution
from portfolio_app.ledger.security_history import SecurityBook, SecurityEvent

MON = date(2024, 2, 5)
TUE, WED, THU, FRI = [MON + timedelta(days=n) for n in range(1, 5)]


def trade(name, day, units, price, kind='buy'):
    return SecurityEvent(name, kind, str(day), sequence=1, quantity=units, price=str(price), currency='EUR')


def book(key, events):
    opening = SecurityEvent(key + '-opening', 'opening', str(MON), quantity=0)
    rows = (opening, *events)
    return SecurityBook(key, key, ('', '', ''), records=rows, active_ids=tuple(e.id for e in rows))


def seed_market(tmp_path, symbol='STOCK'):
    market = ContributionMarket(tmp_path, 'EUR')
    stamps = [str(d) for d in [MON, TUE, WED, THU, FRI]]
    for ticker, quotes, splits in (
        (symbol, [[100, 50], [50, 50], [55, 55], [55, 55], [56, 56]], {str(TUE): 2.0}),
        ('OTHER', [[20 + i, 20 + i] for i in range(5)], {}),
    ):
        data = dict(currency='EUR', calendar='XNYS', prices=dict(zip(stamps, quotes)), splits=splits)
        market.series[ticker] = data, stamps
    return market


def test_late_posted_split_preserves_direct_cash_gain_and_etf_gain(tmp_path):
    late = SecurityEvent('split', 'split', str(WED), quantity=2)
    for is_etf in (False, True):
        market = seed_market(tmp_path)
        source = Source('p', 'STOCK', {MON: (Weight('STOCK', 0.25),)} if is_etf else None)
        position = book('p', [trade('buy', MON, 1, 100), late, trade('exit', THU, 2, 55, 'sell')])
        # A recorded NAV on the ledger's old unit basis must not be used on Tuesday.
        saved = (lambda key, day: 100.0 if day == TUE else None) if is_etf else None
        result = estimate_contribution([source], [position], MON, THU, market, saved_price=saved)
        expected = 2.5 if is_etf else 10.0
        assert result.combined.amount == pytest.approx(expected)
        assert result.combined.start == MON and result.combined.end == THU
        lifetime = since_first_purchase([source], [position], THU, market)['p']
        assert lifetime.gain.amount == pytest.approx(expected)
        assert lifetime.return_on_cost == pytest.approx(0.10)


def test_missing_or_different_split_before_selected_window_remains_unknown_until_checkpoint(tmp_path):
    for posting in ([], [SecurityEvent('wrong', 'split', str(WED), quantity=3)]):
        reset = SecurityEvent('reset', 'checkpoint', str(THU), quantity=2)
        position = book('p', [trade('buy', MON, 1, 100), *posting, reset])
        other = book('other', [trade('extra', MON, 1, 20)])
        market = seed_market(tmp_path)
        sources = [Source('p', 'STOCK'), Source('other', 'OTHER')]
        before = estimate_contribution(sources, [position, other], WED, THU, market)
        assert before.combined is None and before.by_position['other'].amount == pytest.approx(1)
        after = estimate_contribution(sources, [position, other], WED, FRI, market)
        assert after.combined.start == THU and after.common_split == pytest.approx((3.0, 0.0))
        assert after.by_position['p'].amount == pytest.approx(2)


def test_mismatched_unit_bases_with_intervening_trade_do_not_cancel(tmp_path):
    position = book(
        'p',
        [
            trade('original', MON, 1, 100),
            trade('additional', TUE, 1, 50),
            SecurityEvent('late', 'split', str(WED), quantity=2),
        ],
    )
    source, market = Source('p', 'STOCK'), seed_market(tmp_path)
    assert estimate_contribution([source], [position], WED, FRI, market).combined is None
    assert since_first_purchase([source], [position], FRI, market)['p'].gain is None


def test_split_before_purchase_and_constituent_split_do_not_change_fund_units(tmp_path):
    market = seed_market(tmp_path)
    position = book('p', [trade('buy', TUE, 1, 50)])
    gain = since_first_purchase([Source('p', 'STOCK')], [position], THU, market)['p'].gain
    assert gain.amount == pytest.approx(5.0)
    fund = book('f', [trade('fund-buy', MON, 1, 20)])
    source = Source('f', 'OTHER', {MON: (Weight('STOCK', 0.5),)})
    # Fund close was 21 on Tuesday. Its units are unaffected by the underlying split.
    assert since_first_purchase([source], [fund], THU, market)['f'].gain.amount == pytest.approx(21 * 0.5 * 0.1)


def test_short_window_fetches_dated_actions_back_to_owned_history_and_invalidates_old_cache(tmp_path, monkeypatch):
    import yfinance as yf

    market = ContributionMarket(tmp_path, 'EUR')
    # Force the normal display fetch to begin after the historical split.
    market.start = THU
    opens = [MON, TUE, WED, THU, FRI]
    frame = pd.DataFrame(
        {
            'Close': [50.0, 50.0, 55.0, 55.0, 56.0],
            'Adj Close': [50.0, 50.0, 55.0, 55.0, 56.0],
            'Stock Splits': [0.0, 2.0, 0.0, 0.0, 0.0],
        },
        index=pd.to_datetime(opens),
    )
    requests = []

    def fetch(**kw):
        requests.append(kw['start'])
        return frame.loc[kw['start'] :]

    listing = SimpleNamespace(
        history=fetch,
        history_metadata={'currency': 'EUR', 'exchangeName': 'NYQ', 'exchangeTimezoneName': 'America/New_York'},
    )
    monkeypatch.setattr(yf, 'Ticker', lambda ticker: listing)
    market.cache.get(
        'prices-completed-v3:STOCK',
        lambda: {'currency': 'EUR', 'calendar': 'XNYS', 'prices': {str(FRI): [66.0, 66.0]}},
    )
    book_no_split = book('p', [trade('buy', MON, 1, 100)])
    assert estimate_contribution([Source('p', 'STOCK')], [book_no_split], THU, FRI, market).combined is None
    assert len(requests) == 1 and requests[0] <= str(MON)
    assert market.price('STOCK', MON) == 100
    assert market.unit_splits('STOCK', MON, FRI)[2] == {TUE: 2.0}


def test_missing_market_session_can_hide_a_split_before_the_visible_window(tmp_path):
    market = seed_market(tmp_path)
    data, _ = market.series['STOCK']
    del data['prices'][str(TUE)]
    data['splits'] = {}
    market.series['STOCK'] = data, sorted(data['prices'])
    position = book('p', [trade('buy', MON, 1, 100)])
    assert estimate_contribution([Source('p', 'STOCK')], [position], WED, THU, market).combined is None
    # A directly observed balance after the omitted market session restores the basis.
    confirmed = book(
        'p', [trade('buy', MON, 1, 100), SecurityEvent('balance', 'checkpoint', str(WED), quantity=2)]
    )
    assert estimate_contribution(
        [Source('p', 'STOCK')], [confirmed], WED, FRI, market
    ).combined.amount == pytest.approx(2)


def test_confirmed_fund_balance_and_dated_nav_work_without_a_market_fund_listing(tmp_path):
    market = seed_market(tmp_path)
    market.series['FUND'] = (None, [])
    position = book('p', [SecurityEvent('verified', 'checkpoint', str(TUE), quantity=1)])
    source = Source('p', 'FUND', {TUE: (Weight('STOCK', 0.5),)})
    period = estimate_contribution([source], [position], TUE, THU, market, saved_price=lambda key, day: 200)
    assert period.combined.start == TUE and period.combined.end == WED
    assert period.combined.amount == pytest.approx(10)


def test_absent_provider_action_column_and_mocked_unverified_ledger_split(tmp_path, monkeypatch):
    import yfinance as yf

    frame = pd.DataFrame({'Close': [50.0, 55.0], 'Adj Close': [50.0, 55.0]}, index=pd.to_datetime([TUE, WED]))
    listing = SimpleNamespace(history=lambda **kw: frame, history_metadata={'currency': 'EUR'})
    monkeypatch.setattr(yf, 'Ticker', lambda symbol: listing)
    market = ContributionMarket(tmp_path, 'EUR')
    assert market.price('STOCK', WED) is None
    ledger = book('p', [trade('buy', MON, 1, 100), SecurityEvent('action', 'split', str(TUE), quantity=2)])
    injected = SimpleNamespace(change=lambda *a: 0.1, price=lambda *a: 50.0)
    assert estimate_contribution([Source('p', 'STOCK')], [ledger], WED, THU, injected).combined is None


def test_unknown_action_history_and_a_fund_without_applicable_weights_are_independent(tmp_path, monkeypatch):
    market = seed_market(tmp_path)
    data, _ = market.series['STOCK']
    del data['splits']  # Unknown coverage must not be interpreted as no splits.
    inactive = Source('fund', 'UNUSED', {MON: None, WED: (), FRI: (Weight('STOCK', 0.2),)})
    positions = [book('stock', [trade('buy', MON, 1, 100)]), book('fund', [trade('fund-buy', MON, 1, 20)])]
    monkeypatch.setattr(
        market, '_fetch', lambda *args, **kwargs: pytest.fail('A zero-weight fund requested prices')
    )
    result = estimate_contribution([Source('stock', 'STOCK'), inactive], positions, WED, THU, market)
    assert result.by_position['stock'] is None
    assert result.by_position['fund'].amount == 0.0


def test_unavailable_historical_exchange_calendar_is_local_to_missing_days(tmp_path, monkeypatch):
    from portfolio_app.performance import history_valuation

    market = seed_market(tmp_path)
    data, _ = market.series['STOCK']
    del data['prices'][str(TUE)]
    data['splits'] = {}
    market.series['STOCK'] = data, sorted(data['prices'])

    def unsupported(*args):
        raise ValueError('Invented venue schedule predates coverage')

    monkeypatch.setattr(history_valuation, 'exchange_calendar', unsupported)
    assert market.unit_splits('STOCK', MON, FRI)[3] == {TUE}
    assert market.unit_splits('OTHER', MON, FRI)[3] == set()
