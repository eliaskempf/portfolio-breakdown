"""Reconcile stock attribution with cash flows and independent month-end valuations."""
from datetime import date, timedelta
from decimal import Decimal

import pytest

from portfolio_app.exposure.contribution_lifetime import since_first_purchase, total_lifetime
from portfolio_app.exposure.contribution_market import ContributionMarket, _demo_series
from portfolio_app.exposure.stock_contribution import Source, Weight, estimate_contribution
from portfolio_app.ledger.security_history import SecurityBook, SecurityEvent

DAY = timedelta(days=1)


def make_book(key, start, events):
    records = (SecurityEvent(key + '-open', 'opening', str(start)), *events)
    return SecurityBook(key, key, ('0', '', ''), records=records, active_ids=tuple(e.id for e in records))


def market_series(currency, rows):
    prices = {str(day): (float(close), float(adjusted)) for day, close, adjusted in rows}
    return dict(currency=currency, calendar='XNYS', splits={}, prices=prices), sorted(prices)


def test_five_year_savings_plans_reconcile_with_month_ends_and_execution_cash(tmp_path):
    """Fractional units, changing fund weights, changing FX, a sale and later repurchases."""
    # The invented stock and fund follow the same EUR price path. Holding a fixed
    # weight between month ends lets us verify the ETF sum without a daily replay.
    months = [date(2019 + i // 12, 1 + i % 12, 1) for i in range(61)]
    start, end = months[0], months[-1]
    d = Decimal

    def native(day):
        return d(100) + d((day - start).days) / 40

    def fx(day):
        return d('.8') + d((day - start).days) / 10000

    def price(day):
        return native(day) * fx(day)

    days = [start + DAY * i for i in range((end - start).days + 1)]
    market = ContributionMarket(tmp_path, 'EUR', start=start)
    market.series['STOCK'] = market_series('USD', ((day, native(day), native(day)) for day in days))
    market.series['FUND'] = market_series('EUR', ((day, price(day), price(day)) for day in days))
    market.series['USDEUR=X'] = market_series('EUR', ((day, fx(day), fx(day)) for day in days))

    stock_units = fund_units = d(0)
    stock_cost = sales = fund_cost = fund_gain = d(0)
    weights, stock_events, fund_events = {}, [], []
    stock_window = fund_window = d(0)
    for i, (day, following) in enumerate(zip(months, months[1:])):
        weight = d((2, 4, 8)[i % 3]) / 100
        weights[day] = (Weight('STOCK', float(weight)),)
        stock_qty, fund_qty = d('1.25'), d('3.5')
        if i == 30:  # Both positions are fully sold; next month's plan buys them again.
            stock_qty, fund_qty = stock_units, fund_units
            kind, sign = 'sell', -1
        else:
            kind, sign = 'buy', 1
        execution = native(day) + sign * d('.75')
        stock_events.append(SecurityEvent(f's-{i}', kind, str(day), sequence=1, quantity=stock_qty,
                                          price=execution, currency='USD', charges_known=True))
        fund_events.append(SecurityEvent(f'f-{i}', kind, str(day), sequence=1, quantity=fund_qty,
                                         price=price(day), currency='EUR', charges_known=True))
        stock_units += sign * stock_qty
        fund_units += sign * fund_qty
        if kind == 'buy':
            stock_cost += stock_qty * execution * fx(day)
            fund_cost += fund_qty * price(day) * weight
        else:
            sales += stock_qty * execution * fx(day)
        move = price(following) - price(day)
        fund_gain += fund_units * weight * move
        # The interior window starts with units accumulated in earlier months.
        if 19 <= i < 44:
            stock_window += stock_units * move
            fund_window += fund_units * weight * move

    sources = [Source('s', 'STOCK'), Source('f', 'FUND', weights)]
    books = [make_book('s', start, stock_events), make_book('f', start, fund_events)]
    gain = stock_units * price(end) + sales - stock_cost
    result = since_first_purchase(sources, books, end, market)
    assert result['s'].gain.amount == pytest.approx(float(gain))
    assert result['f'].gain.amount == pytest.approx(float(fund_gain))
    total = total_lifetime(list(result.values()), end)
    assert total.cost == pytest.approx(float(stock_cost + fund_cost))
    assert total.return_on_cost == pytest.approx(float((gain + fund_gain) / (stock_cost + fund_cost)))
    period = estimate_contribution(sources, books, months[19], months[44], market)
    assert (period.combined.start, period.combined.end) == (months[19], months[44])
    assert period.common_split == pytest.approx((float(stock_window), float(fund_window)))


def test_split_dividend_and_full_sale_reconcile_with_actual_cash(tmp_path):
    market = ContributionMarket(tmp_path, 'EUR')
    start = date(2024, 2, 5)
    days = [start + DAY * i for i in range(4)]
    close = [100., 98., 51.45, 50.]
    # Day 1 goes ex-dividend at €4 per old share. Day 2 splits two-for-one.
    adjusted = [100., 102., 102 * 1.05, 102 * 1.05 * 50 / 51.45]
    market.series['STOCK'] = market_series('EUR', zip(days, close, adjusted))
    market.series['STOCK'][0]['splits'] = {str(days[2]): 2.}
    trades = [
        SecurityEvent('b', 'buy', str(start), sequence=1, quantity=2, price=98, currency='EUR'),
        SecurityEvent('div', 'distribution', str(days[1]), amount=8, currency='EUR'),
        SecurityEvent('split', 'split', str(days[2]), quantity=2),
        SecurityEvent('s', 'sell', str(days[-1]), quantity=4, price='49.5', currency='EUR'),
    ]
    book = make_book('s', start, trades)
    result = since_first_purchase([Source('s', 'STOCK')], [book], days[-1], market)['s']
    expected = 4 * 49.5 + 8 - 2 * 98
    assert result.gain.amount == pytest.approx(expected)
    assert result.return_on_cost == pytest.approx(expected / 196)


def test_unknown_incoming_transfer_preserves_other_sources():
    start = date(2024, 2, 5)
    transfer = SecurityEvent('in', 'transfer_in', str(start), sequence=1, quantity=2)
    buy = SecurityEvent('buy', 'buy', str(start), sequence=1, quantity=1, price=10, currency='EUR')
    sources = [Source('moved', 'STOCK'), Source('purchased', 'STOCK')]
    books = [make_book('moved', start, [transfer]), make_book('purchased', start, [buy])]
    class Market:
        def price(self, symbol, day):
            return 10

        def fx(self, unit, day):
            return 1

        def change(self, symbol, opening, closing):
            return .1

    results = since_first_purchase(sources, books, start + DAY, Market())
    assert results['moved'].gain is None
    assert results['purchased'].gain.amount == pytest.approx(1)
    assert total_lifetime(list(results.values()), start + DAY).gain is None


def test_demo_quotes_span_requested_history_and_use_real_closures(tmp_path):
    start, end = date(2019, 1, 1), date(2024, 4, 1)
    years = _demo_series('INVENTED', start, end)
    week = _demo_series('INVENTED', date(2024, 3, 25), end)
    assert all(years['prices'][day] == value for day, value in week['prices'].items())
    assert '2019-01-02' in years['prices']
    assert '2024-03-29' not in week['prices']  # Good Friday
    market = ContributionMarket(tmp_path, 'EUR', demo=True)
    market.series['INVENTED'] = years, sorted(years['prices'])
    thursday = date(2024, 3, 28)
    assert all(market.price('INVENTED', thursday + DAY * i) == market.price('INVENTED', thursday) for i in range(4))
    assert market.change('INVENTED', thursday, end) is not None


def test_etf_price_listing_prefers_held_or_catalogued_security_over_provider_ticker():
    import pandas as pd

    from portfolio_app.exposure.contribution_sources import contribution_sources
    from portfolio_app.funds.etf import FundSnapshot

    day = date(2024, 1, 2)
    twin = 'TW0002330008'
    held = pd.DataFrame([dict(position_id='p', id='fund', name='Invented ETF', ticker='FUND',
                              isin='ZZ0000000001', instrument_type='etf')])

    def listing(isin, ticker, holdings):
        frame = pd.DataFrame([dict(constituent_id='issuer', name='Invented stock', ticker=ticker,
                                   isin=isin, weight=.1, instrument_type='equity')])
        fund = FundSnapshot('f', 'Invented ETF', 'ZZ0000000001', ('FUND',), day, 'invented', frame,
                            equity_fund=True)
        source, = contribution_sources('security:' + isin, held, holdings, [fund], day, day + DAY, companies=True)
        return source.weights[day][0].listing

    # These three deliberately wrong issuer tickers must never price a different share class.
    assert listing(twin, 'TSM', held) == 'isin:' + twin
    assert listing('US67066G1040', 'TSM', held) == 'NVDA'
    direct = pd.DataFrame([dict(position_id='s', id='stock', name='Invented owned listing', ticker='2330.TW',
                                isin=twin, instrument_type='equity')])
    assert listing(twin, 'TSM', pd.concat([held, direct])) == '2330.TW'


def test_lookup_filters_exact_stock_symbol_without_changing_broad_search():
    from portfolio_app.market.instruments import parse_isin_candidates

    payload = ('new Array("Other", "Stocks", "2330|US8740391003|2330"),'
               'new Array("Wrong class", "ETFs", "2330.TW|IE00BMC38736"),'
               'new Array("Name match only", "Stocks", "|US67066G1040|"),'
               'new Array("Ordinary equity", "Stocks", "2330.TW|TW0002330008|2330")')
    assert parse_isin_candidates(payload) == ['US8740391003', 'IE00BMC38736', 'US67066G1040', 'TW0002330008']
    assert parse_isin_candidates(payload, exact_stock_symbol='2330.tw') == ['TW0002330008']
    assert parse_isin_candidates(payload, exact_stock_symbol='2330.HK') == []


def test_isin_resolution_rejects_unverified_wrong_and_ambiguous_shares(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import yfinance as yf
    from portfolio_app.market import instruments

    target = 'TW0002330008'
    wrong = 'US8740391003'
    quotes = [{'symbol': 'TSM', 'quoteType': 'EQUITY', 'isin': wrong},
              {'symbol': '2330.TW', 'quoteType': 'EQUITY'}]
    monkeypatch.setattr(yf, 'Search', lambda *args, **kwargs: SimpleNamespace(quotes=quotes))
    checks = []

    def directory_row(query, *, exact_stock_symbol):
        checks.append((query, exact_stock_symbol))
        return [target, wrong]

    monkeypatch.setattr(instruments, 'lookup_isin_candidates', directory_row)
    market = ContributionMarket(tmp_path, 'EUR')
    market.cache.get('isin:' + target, lambda: {'ticker': 'TSM'})  # Older name-based lookup cache.
    monkeypatch.setattr(market, '_fetch', lambda symbol: pytest.fail(f'Unexpected price request for {symbol}'))
    assert market.price('isin:' + target, date(2024, 1, 2)) is None
    assert checks == [('2330.TW', '2330.TW')]

    monkeypatch.setattr(instruments, 'lookup_isin_candidates', lambda query, **kwargs: [target])
    assert market._listing(target) == {
        'ticker': '2330.TW', 'isin': target, 'verification': 'exact equity symbol and ISIN'}
    quotes.append({'symbol': 'SAFE.TW', 'quoteType': 'EQUITY', 'isin': target})
    monkeypatch.setattr(instruments, 'lookup_isin_candidates', lambda *a, **k: pytest.fail('Unneeded lookup'))
    from portfolio_app.market.acquisition import fresh_request
    with fresh_request():
        assert market._listing(target) == {'ticker': 'SAFE.TW', 'isin': target, 'verification': 'listing metadata'}


def test_remote_bars_use_market_close_even_after_midnight_in_user_timezone(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo
    import pandas as pd
    import yfinance as yf
    from portfolio_app.exposure import contribution_market

    # 00:30 on Tuesday in Tokyo is still 11:30 on Monday in New York.
    local = datetime(2024, 7, 9, 0, 30, tzinfo=ZoneInfo('Asia/Tokyo'))
    now = [local.astimezone(timezone.utc)]
    monkeypatch.setattr(contribution_market, 'utc_now', lambda: now[0])
    days = pd.to_datetime(['2024-07-05', '2024-07-08']).tz_localize('America/New_York')
    bars = pd.DataFrame({'Close': [100., 110.], 'Adj Close': [100., 110.], 'Stock Splits': [0., 0.]}, index=days)
    metadata = {'exchangeName': 'NYQ', 'exchangeTimezoneName': 'America/New_York', 'currency': 'EUR'}
    listing = SimpleNamespace(history=lambda **kwargs: bars, history_metadata=metadata)
    monkeypatch.setattr(yf, 'Ticker', lambda ticker: listing)
    market = ContributionMarket(tmp_path, 'EUR', start=date(2024, 7, 5))
    assert set(market._fetch('STOCK')['prices']) == {'2024-07-05'}
    assert set(market._fetch('USDEUR=X')['prices']) == {'2024-07-05'}
    now[0] = datetime(2024, 7, 8, 20, 1, tzinfo=timezone.utc)
    assert '2024-07-08' in market._fetch('STOCK')['prices']  # Regular session has closed.
    assert '2024-07-08' not in market._fetch('USDEUR=X')['prices']
    now[0] = datetime(2024, 7, 9, 0, 1, tzinfo=timezone.utc)
    assert '2024-07-08' not in market._fetch('USDEUR=X')['prices']  # Still Monday on the supplied NY index.
    now[0] = datetime(2024, 7, 9, 4, 1, tzinfo=timezone.utc)
    assert '2024-07-08' in market._fetch('USDEUR=X')['prices']


def test_unknown_venue_and_empty_provider_responses_preserve_only_completed_evidence(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    import pandas as pd
    import yfinance as yf
    from portfolio_app.exposure import contribution_market

    now = datetime(2024, 7, 9, 8, tzinfo=timezone.utc)
    monkeypatch.setattr(contribution_market, 'utc_now', lambda: now)
    days = pd.to_datetime(['2024-07-05', '2024-07-08'])
    bars = pd.DataFrame({'Close': [100., 110.], 'Adj Close': [100., 110.], 'Stock Splits': [0., 0.]}, index=days)
    metadata = {'exchangeName': 'OTHER', 'exchangeTimezoneName': 'Unknown/Venue', 'currency': 'EUR'}
    listing = SimpleNamespace(history=lambda **kwargs: bars, history_metadata=metadata)
    monkeypatch.setattr(yf, 'Ticker', lambda ticker: listing)
    market = ContributionMarket(tmp_path, 'EUR', start=date(2024, 7, 5))
    day = date(2024, 7, 5)
    assert market.price('STOCK', day) == 100
    assert market.price('STOCK', date(2024, 7, 8)) is None  # It is still Monday in UTC−12.
    metadata['exchangeTimezoneName'] = 'America/New_York'
    from portfolio_app.market.acquisition import fresh_request
    with fresh_request():
        assert '2024-07-08' in market._fetch('STOCK')['prices']

    # An empty refresh is a failed acquisition; the previous completed close
    # remains eligible only for its own covered date.
    listing.history = lambda **kwargs: bars.iloc[0:0]
    market.cache.now = lambda: datetime.now(timezone.utc) + timedelta(days=2)
    market.market.gateway.now = market.cache.now
    market.series.clear()
    assert market.price('STOCK', day) == 100
    assert market.price('STOCK', date(2024, 7, 8)) is None
