"""Synthetic personal observations at venue, holiday and request boundaries."""
from decimal import Decimal
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.ledger.account_journal import Journal
from portfolio_app.market.acquisition import Provenance
from portfolio_app.market.contracts import Basis, DailyBars
from portfolio_app.performance import history_valuation, personal_market
from portfolio_app.performance.history_observations import HistoryScope, Observation, ObservationStore


NY = 'America/New_York'


def feed(monkeypatch, days, started, *, venue='', zone='', index_zone=None, retrieved=None, splits=None):
    index = pd.to_datetime(days).tz_localize(index_zone)
    frame = pd.DataFrame({'Close': [10. + n for n in range(len(days))],
                          'Stock Splits': splits or [0.] * len(days)}, index=index)
    source = Provenance('synthetic', 'Test listing', Basis.ACTIONS, retrieved or started, started=started)
    bars = DailyBars(frame, 'EUR', venue, zone, source=source)
    monkeypatch.setattr(personal_market, 'current_market', lambda _: SimpleNamespace(daily=lambda request: bars))


@pytest.mark.parametrize(('zone', 'index_zone'), [
    ('Pacific/Honolulu', None), ('', 'Pacific/Honolulu'), ('Invalid/Zone', 'Pacific/Honolulu'),
])
def test_utc_midnight_cannot_complete_a_still_open_local_day(monkeypatch, zone, index_zone):
    days = ['2025-07-06', '2025-07-07']
    feed(monkeypatch, days, '2025-07-08T02:00:00+00:00', retrieved='2025-07-08T11:00:00+00:00',
         zone=zone, index_zone=index_zone)
    rows = personal_market.fetch_security_prices('SYN', 'pos', *days)
    assert [row.date for row in rows] == ['2025-07-06']
    assert rows[0].calendar == rows[0].exchange_timezone == ''


def test_calendar_free_daily_prices_remain_valid_even_on_weekends(monkeypatch):
    days = ['2025-07-05', '2025-07-06']
    feed(monkeypatch, days, '2025-07-07T01:00:00+00:00')
    rows = personal_market.fetch_security_prices('SYN', 'pos', *days)
    assert [row.date for row in rows] == days
    assert all(not row.calendar and not row.exchange_timezone for row in rows)


@pytest.mark.parametrize(('started', 'expected'), [
    ('2025-07-04T01:59:59+09:00', ['2025-07-02']),
    ('2025-07-03T17:00:00+00:00', ['2025-07-02', '2025-07-03']),
    ('2025-07-07T19:59:59+00:00', ['2025-07-02', '2025-07-03']),
    ('2025-07-07T20:00:00+00:00', ['2025-07-02', '2025-07-03', '2025-07-07']),
])
def test_exchange_early_close_holiday_and_weekend_use_request_start(monkeypatch, started, expected):
    days = ['2025-07-02', '2025-07-03', '2025-07-04', '2025-07-05', '2025-07-07']
    feed(monkeypatch, days, started, retrieved='2025-07-08T01:00:00+00:00', venue='NYQ', zone=NY)
    rows = personal_market.fetch_security_prices('SYN', 'pos', days[0], days[-1])
    assert [row.date for row in rows] == expected
    assert all(row.calendar == 'XNYS' and row.exchange_timezone == NY for row in rows)


def test_one_schedule_lookup_per_year_including_older_holidays(monkeypatch):
    days = ['2020-07-02', '2020-07-03', '2020-07-04', '2025-07-02', '2025-07-03', '2025-07-04']
    feed(monkeypatch, days, '2025-07-08T01:00:00+00:00', venue='NYQ', zone=NY)
    original, calls = history_valuation.exchange_calendar, []

    def calendar(name, year):
        calls.append((name, year))
        return original(name, year)

    monkeypatch.setattr(history_valuation, 'exchange_calendar', calendar)
    rows = personal_market.fetch_security_prices('SYN', 'pos', days[0], days[-1])
    assert [row.date for row in rows] == ['2020-07-02', '2025-07-02', '2025-07-03']
    assert calls == [('XNYS', 2020), ('XNYS', 2025)]


def test_unsupported_calendar_preserves_prior_downloads(tmp_path, monkeypatch):
    (tmp_path / 'holdings.csv').write_text('id,name,ticker,shares\nsynthetic,Synthetic,SYN,1\n')
    scope = HistoryScope(('position-0',))
    days = ['1975-07-02', '2025-07-02']
    store = ObservationStore((Observation('prev', 'price', 'position-0', days[1], 12, 'EUR',
                                          source='Earlier feed'),))
    feed(monkeypatch, days, '2025-07-08T01:00:00+00:00', venue='NYQ', zone=NY)

    def unsupported(name, year):
        assert year == 1975
        raise ValueError('Calendar cannot verify this year.')

    monkeypatch.setattr(history_valuation, 'exchange_calendar', unsupported)
    updated, errors = personal_market.download_scope_observations(
        tmp_path, Journal(version=2), scope, store, *days, 'EUR')
    assert updated is store and len(errors) == 1 and 'DataError' in errors[0]


def test_prices_use_all_split_evidence_even_beyond_the_closed_window():
    calls = []

    def history(**kwargs):
        calls.append(kwargs)
        return pd.DataFrame({'Close': [12., 13.], 'Stock Splits': [0., 3.]},
                            index=pd.to_datetime(['2025-07-02', '2025-07-03']).tz_localize('Asia/Tokyo'))

    def factory(ticker):
        return SimpleNamespace(history=history, history_metadata={'currency': 'JPY',
                               'exchangeName': 'JPX', 'exchangeTimezoneName': 'Asia/Tokyo'})

    rows = personal_market.fetch_security_prices('SYN', 'pos', '2025-07-02', '2025-07-02', factory=factory)
    assert [(row.date, row.amount) for row in rows] == [('2025-07-02', Decimal(36))]
    assert len(calls) == 1
    request = calls[0]
    assert request['start'] == '2025-07-02' and 'end' not in request
    assert request['actions'] and not request['repair'] and not request['auto_adjust'] and not request['back_adjust']
