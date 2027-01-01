"""Synthetic quotes for a USD vertical held across a US exchange closure."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from test_option_market import Provider, SERIES
from test_options import ENTRY, LOW, SPREAD, account
from portfolio_app.derivatives.option_valuation import OptionMark, strategy_results, value_leg
from portfolio_app.exposure.portfolio_exposure import calculate_portfolio_exposure
from portfolio_app.ledger.account_journal import record_options, replay
from portfolio_app.ledger.options import OptionBalance, OptionLot
from portfolio_app.market.option_market import ModelInputs, YahooOptions, current_marks, read_quotes, refresh_quotes
from portfolio_app.market.prices import PriceService, UnavailableProvider
from portfolio_app.portfolio.actual_portfolio import journal_positions

FRIDAY = datetime(2025, 1, 3, 17, tzinfo=timezone.utc)
SATURDAY = FRIDAY + timedelta(days=1)


@pytest.mark.parametrize('observed, entered, today, listed, usable', [
    ('2025-01-03', '2025-01-04', '2025-01-05', True, True),
    ('2025-01-03', '2025-01-04', '2025-01-06', True, False),
    ('2025-01-03', '2025-01-05', '2025-01-04', True, False),
    ('2025-01-03', '2025-01-04', '2025-01-04', False, False),
    ('2025-01-02', '2025-01-03', '2025-01-04', True, False),
    ('2025-01-04', '2025-01-05', '2025-01-05', True, False),
    ('2025-01-06', '2025-01-04', '2025-01-05', True, False),
    ('2026-12-31', '2027-01-01', '2027-01-01', True, True),
])
def test_pre_entry_marks_require_the_last_listed_session(observed, entered, today, listed, usable):
    c = replace(SERIES[0] if listed else LOW, expiry='2027-12-17')
    leg = OptionBalance(SPREAD, c, 1, (OptionLot('buy', entered, 1, 3500),))
    mark = OptionMark(c, observed, 55, 420, '.75', 'Test')
    result = value_leg(leg, {c.id: mark}, today)
    assert result.value == (5500 if usable else None)
    assert result.effective_shares == (75 if usable else None)


class Quotes(YahooOptions):
    def __init__(self):
        from portfolio_app.market.service import Market
        from portfolio_app.market.yahoo import YahooAdapter

        super().__init__(Market(adapters={'yahoo': YahooAdapter(self.ticker)}))
        self.calls = []
        self.history_metadata = dict(currency='USD', symbol='SYN', dataGranularity='1m')
        self.close_time = FRIDAY + timedelta(hours=4)

    def chain(self, symbol, expiry):
        chain = Provider().chain(symbol, expiry)
        chain.underlying.update(regularMarketTime=self.close_time.timestamp(), symbol=symbol, currency='USD')
        chain.calls['lastTradeDate'] = [FRIDAY + timedelta(minutes=m, seconds=15) for m in (1, 3)]
        chain.calls['lastPrice'] = [55, 23]
        return chain

    def ticker(self, symbol):
        assert symbol == 'SYN'
        return self

    def dividends(self, ticker):
        from portfolio_app.market.contracts import DailyBars
        return DailyBars(self.history(period='2y', auto_adjust=False), 'USD')

    def history(self, **kwargs):
        self.calls.append(kwargs['period'])
        assert not kwargs['auto_adjust']
        if kwargs['period'] == '2y':
            return pd.DataFrame({'Dividends': 0.0}, index=pd.bdate_range('2023-01-03', FRIDAY.date()))
        assert kwargs['interval'] == '1m' and not kwargs['actions']
        # The bars in progress at each print would give impossible model prices.
        return pd.DataFrame({'Close': [420, 900, 421, 950]}, index=pd.date_range(FRIDAY, periods=4, freq='min'))


def weekend_quotes(tmp_path, provider):
    entry = replace(ENTRY, date=SATURDAY.date().isoformat())
    journal = record_options(account(), (entry,), series=SERIES, strategies=(SPREAD,))
    inputs = ModelInputs(provider, lambda year: {FRIDAY.date(): {'1 Yr': '4'}})
    assert not refresh_quotes(tmp_path, replay(journal), provider, SATURDAY, enrich=inputs)
    return journal, current_marks(tmp_path, journal, SATURDAY.date())


def test_spread_uses_print_prices_and_projects_both_deltas_to_one_spot_in_eur(tmp_path):
    provider = Quotes()
    journal, marks = weekend_quotes(tmp_path, provider)
    assert provider.calls == ['5d', '2y']
    quotes = read_quotes(tmp_path)[0]
    for c, price in zip(SERIES, (420, 421)):
        q = quotes[c.id]
        assert q.spot == 430 and 0 < q.delta < 1 and float(q.iv) != pytest.approx(.25)
        assert f'1m close {price}' in q.assumptions
    result = strategy_results(replay(journal), '2025-01-04', marks)[SPREAD.id]
    assert result.value == 3200 and result.gain == 1200
    shares = sum(leg.effective_shares for leg in result.legs)
    assert 0 < shares < 100
    frame = pd.DataFrame(columns=['position_id', 'id', 'name', 'instrument_type', 'reporting_currency'])
    valued = journal_positions(
        frame, journal, PriceService(UnavailableProvider()), reporting_currency='EUR', now=SATURDAY,
        fx_rates={('USD', 'EUR'): {'rate': .9}}, option_marks=marks,
    )
    options = valued.loc[valued.instrument_type.eq('option')]
    assert options.current_value_reporting.sum() == pytest.approx(3200 * .9)
    assert set(options.quote_date) == {'2025-01-03'}
    assert set(options.price_status) == {'stale'}
    exposure = calculate_portfolio_exposure(valued, reporting_currency='EUR')
    assert exposure.market_amount() == pytest.approx(float(shares) * 430 * .9)
    assert exposure.net_equity == pytest.approx(11200 * .9)


@pytest.mark.parametrize('metadata', [dict(currency='EUR'), dict(symbol='OTHER'), dict(dataGranularity='1d')])
def test_wrong_intraday_evidence_keeps_premiums_without_delta(tmp_path, metadata):
    provider = Quotes()
    provider.history_metadata.update(metadata)
    _, marks = weekend_quotes(tmp_path, provider)
    assert provider.calls == ['5d']
    assert [marks[c.id].premium for c in SERIES] == [55, 23]
    assert all(mark.delta is None for mark in marks.values())


def test_matching_excludes_unfinished_stale_and_future_data(tmp_path):
    provider = Quotes()
    assert provider.spot_before(LOW, FRIDAY + timedelta(seconds=30)) is None
    assert provider.spot_before(LOW, FRIDAY + timedelta(minutes=35)) is None
    provider.close_time = FRIDAY + timedelta(days=1, seconds=1)
    _, marks = weekend_quotes(tmp_path, provider)
    assert all(mark.spot is None and mark.delta is None for mark in marks.values())
    assert provider.calls == ['5d']


def test_intraday_snapshot_refresh_does_not_change_quote_or_daily_cache():
    from portfolio_app.market.acquisition import Capability, fresh_request, Unavailable

    provider = Quotes()
    first = provider.market.minute_closes('SYN', 'USD')
    assert first.source.provider == 'yahoo'
    first.prices.iloc[0] = 999
    assert provider.spot_before(LOW, FRIDAY + timedelta(minutes=1))[0] == 420
    assert provider.calls == ['5d']
    with fresh_request():
        provider.market.minute_closes('SYN', 'USD')
        provider.market.minute_closes('SYN', 'USD')
    assert provider.calls == ['5d', '5d']
    with pytest.raises(Unavailable):
        provider.market.minute_closes('SYN', 'GBP')
    assert provider.calls == ['5d'] * 3
    assert set(key[0] for key in provider.market.gateway.counts()) == {Capability.MINUTE}


@pytest.mark.parametrize('bad', ['naive', 'duplicate', 'future', 'nonpositive', 'fractional', 'wrong zone'])
def test_unusable_intraday_data_is_rejected(monkeypatch, bad):
    provider = Quotes()
    start = FRIDAY
    if bad == 'naive':
        start = start.replace(tzinfo=None)
    if bad == 'future':
        start = datetime.now(timezone.utc) + timedelta(days=1)
    if bad == 'fractional':
        start += timedelta(seconds=1)
    if bad == 'wrong zone':
        provider.history_metadata['exchangeTimezoneName'] = 'Europe/Berlin'
    index = [start, start if bad == 'duplicate' else start + timedelta(minutes=1)]
    bars = pd.DataFrame({'Close': [0 if bad == 'nonpositive' else 410, 405]}, index=index)
    monkeypatch.setattr(provider, 'history', lambda **kwargs: bars)
    assert provider.spot_before(LOW, FRIDAY + timedelta(minutes=4)) is None
