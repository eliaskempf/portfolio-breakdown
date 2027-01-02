"""Stock attribution observes completed venue and FX bars across cached visits."""
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pandas as pd
import pytest
import yfinance as yf

from portfolio_app.exposure import contribution_market
from portfolio_app.exposure.contribution_market import ContributionMarket
from portfolio_app.exposure.stock_contribution import Source, Weight
from portfolio_app.interface.views.exposure.stock_contribution_ui import _completed_lifetime
from portfolio_app.ledger.security_history import SecurityBook, SecurityEvent


THURSDAY = date(2024, 7, 11)
FRIDAY = date(2024, 7, 12)
SUNDAY = date(2024, 7, 14)
MONDAY = date(2024, 7, 15)


@pytest.fixture
def venue(monkeypatch, tmp_path):
    # Monday morning in New York, already Tuesday in Tokyo.
    clock = [datetime(2024, 7, 15, 15, 30, tzinfo=timezone.utc)]
    monkeypatch.setattr(contribution_market, 'utc_now', lambda: clock[0])
    # Advance both the feature and the shared provider cache with this market.
    from portfolio_app.market.service import market_for
    gateway = market_for(tmp_path).gateway
    gateway.clock = lambda: clock[0].timestamp()
    gateway.now = lambda: clock[0]
    state = SimpleNamespace(calls=[], failed=False, missing=set(), unit='EUR')
    days = pd.to_datetime([THURSDAY, FRIDAY, MONDAY]).tz_localize('America/New_York')

    def instrument(ticker):
        def history(**kwargs):
            state.calls.append(ticker)
            if state.failed:
                raise ValueError('Invented provider outage')
            values = [1., 1., 1.] if ticker.endswith('=X') else [100., 110., 130.]
            frame = pd.DataFrame({'Close': values, 'Adj Close': values, 'Stock Splits': 0.}, index=days)
            return frame[[d.date() not in state.missing for d in days]]
        unit = ticker.removesuffix('=X')[-3:] if ticker.endswith('=X') else state.unit
        metadata = {'exchangeName': 'NYQ', 'exchangeTimezoneName': 'America/New_York',
                    'currency': unit, 'symbol': ticker}
        return SimpleNamespace(history=history, history_metadata=metadata)

    monkeypatch.setattr(yf, 'Ticker', instrument)

    def market():
        result = ContributionMarket(tmp_path, 'EUR', start=THURSDAY)
        result.cache.now = lambda: clock[0]
        return result

    return state, clock, market


def traded(position, *dates, opening=THURSDAY, source=''):
    records = [SecurityEvent(position + '-open', 'opening', str(opening), source=source)]
    for i, day in enumerate(dates):
        records.append(SecurityEvent(f'{position}-buy-{i}', 'buy', str(day), sequence=1,
                                     quantity=1, price=100, currency='EUR'))
    return SecurityBook(position, position, ('0', '', ''), records=tuple(records),
                        active_ids=tuple(e.id for e in records))


def test_warm_cache_admits_bars_at_each_market_boundary(venue, tmp_path):
    state, clock, market = venue
    before = market()
    assert before.price('STOCK', MONDAY) is None
    assert before.fx('USD', MONDAY) is None
    assert state.calls == ['STOCK', 'EUR=X', 'EURUSD=X']
    initial = len(state.calls)
    assert market().price('STOCK', MONDAY) is None
    assert len(state.calls) == initial

    clock[0] = datetime(2024, 7, 15, 20, 1, tzinfo=timezone.utc)
    assert market().price('STOCK', MONDAY) == 130
    assert market().fx('USD', MONDAY) is None
    assert len(state.calls) == initial + 1
    clock[0] = datetime(2024, 7, 16, 0, 1, tzinfo=timezone.utc)
    assert market().fx('USD', MONDAY) is None
    clock[0] = datetime(2024, 7, 16, 4, 1, tzinfo=timezone.utc)
    assert market().fx('USD', MONDAY) == 1
    assert len(state.calls) == initial + 2
    assert len(list((tmp_path / '.cache' / 'stock-contribution').glob('*.json'))) == initial


def test_after_bell_outage_keeps_cooldown_without_masking_a_completed_gap(venue):
    state, clock, market = venue
    assert market().price('STOCK', MONDAY) is None
    clock[0] = datetime(2024, 7, 15, 20, 1, tzinfo=timezone.utc)
    state.failed = True
    latest = market()
    assert latest.price('STOCK', MONDAY) is None
    assert latest.completed_through('STOCK', MONDAY) == MONDAY
    assert latest.price('STOCK', FRIDAY) == 110
    assert market().price('STOCK', MONDAY) is None
    assert state.calls == ['STOCK'] * 2
    state.failed = False
    clock[0] = datetime(2024, 7, 15, 20, 17, tzinfo=timezone.utc)
    assert market().price('STOCK', MONDAY) == 130


def test_lifetime_uses_common_date_and_excludes_pending_direct_and_fund_buys(venue):
    _, clock, market = venue
    sources = [Source('s', 'STOCK'), Source('f', 'FUND', {THURSDAY: (Weight('STOCK', .5),)})]
    books = [traded('s', THURSDAY, MONDAY), traded('f', MONDAY)]
    estimates, end = _completed_lifetime(sources, books, MONDAY, market())
    assert end == SUNDAY
    assert estimates['s'].gain.amount == pytest.approx(10.)
    assert estimates['s'].cost == 100
    assert estimates['f'].gain.amount == estimates['f'].cost == 0
    clock[0] = datetime(2024, 7, 15, 20, 1, tzinfo=timezone.utc)
    estimates, end = _completed_lifetime(sources, books, MONDAY, market())
    assert end == MONDAY and estimates['s'].cost == 200 and estimates['f'].cost == 50
    assert estimates['s'].gain.amount == pytest.approx(60.)


def test_first_fund_buy_alone_waits_for_its_venue_close(venue):
    _, _, market = venue
    fund = Source('f', 'FUND', {THURSDAY: (Weight('STOCK', .5),)})
    estimates, end = _completed_lifetime([fund], [traded('f', MONDAY)], MONDAY, market())
    assert end == SUNDAY and estimates['f'].cost == 0


def test_new_source_zero_requires_confirmed_inception_and_no_earlier_incoming_movement(venue):
    from dataclasses import replace

    _, _, market = venue
    sources = [Source('old', 'STOCK'), Source('new', 'STOCK')]
    old = traded('old', THURSDAY)
    confirmed = traded('new', MONDAY, opening=MONDAY, source='confirmed_zero_start')
    estimates, end = _completed_lifetime(sources, [old, confirmed], MONDAY, market())
    assert end == SUNDAY and estimates['new'].cost == estimates['new'].gain.amount == 0
    ordinary = traded('new', MONDAY, opening=MONDAY)
    estimates, _ = _completed_lifetime(sources, [old, ordinary], MONDAY, market())
    assert estimates['new'].gain is None

    transfer = SecurityEvent('transfer', 'transfer', str(FRIDAY), quantity=1, other_position_id='new')
    sender = replace(old, records=old.records + (transfer,), active_ids=old.active_ids + (transfer.id,))
    estimates, _ = _completed_lifetime(sources, [sender, confirmed], SUNDAY, market())
    assert estimates['new'].gain is None


def test_replay_only_for_pending_marks_and_display_as_of(venue, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from portfolio_app.exposure import contribution_lifetime

    _, _, market = venue
    calls = []
    replay = contribution_lifetime.since_first_purchase

    def counting(sources, books, end, market, **kwargs):
        calls.append(end)
        return replay(sources, books, end, market, **kwargs)

    monkeypatch.setattr(contribution_lifetime, 'since_first_purchase', counting)
    sources, books = [Source('s', 'STOCK')], [traded('s', THURSDAY)]
    _completed_lifetime(sources, books, FRIDAY, market())
    assert calls == [FRIDAY]
    _completed_lifetime(sources, books, MONDAY, market())
    assert calls == [FRIDAY, MONDAY, SUNDAY]

    app = AppTest.from_string("""
from datetime import date
import pandas as pd
from portfolio_app.exposure.contribution_lifetime import Lifetime
from portfolio_app.exposure.stock_contribution import Estimate, Source
from portfolio_app.interface.views.exposure.stock_contribution_ui import _render_lifetime
start, end = date(2024, 7, 11), date(2024, 7, 14)
_render_lifetime({'s': Lifetime(Estimate(10., start, end), 100.)}, [Source('s', 'STOCK')],
                 pd.DataFrame({'position_id': ['s'], 'name': ['Invented stock']}), end,
                 requested=date(2024, 7, 15), market_notes={'Saved contribution fixture'})
""").run()
    assert not app.exception
    assert any('As of 14 Jul 2024' in caption.value for caption in app.caption)
    assert any('Saved contribution fixture' in caption.value for caption in app.caption)


def test_lifetime_fx_can_finish_after_equity_but_missing_sessions_do_not_move_cutoff(venue):
    state, clock, market = venue
    state.unit = 'USD'
    clock[0] = datetime(2024, 7, 15, 22, 1, tzinfo=timezone.utc)
    sources, books = [Source('s', 'STOCK')], [traded('s', THURSDAY)]
    estimates, end = _completed_lifetime(sources, books, MONDAY, market())
    assert end == SUNDAY and estimates['s'].gain.amount == pytest.approx(10)

    clock[0] = datetime(2024, 7, 17, 4, 1, tzinfo=timezone.utc)
    state.missing = {FRIDAY}
    estimates, end = _completed_lifetime(sources, books, MONDAY, market())
    assert end == MONDAY and estimates['s'].gain is None


@pytest.mark.parametrize('bad', [
    'short', 'calendar', 'zone', 'currency', 'venue', 'lost-source', 'basis', 'through', 'split-missing',
    'split-changed', 'split-extra', 'close', 'adjusted', 'fx', 'unavailable',
])
def test_restart_rejects_weaker_or_contradictory_evidence_without_losing_closes(venue, bad):
    from copy import deepcopy
    from datetime import timedelta

    _, clock, market = venue
    symbol = 'USDEUR=X' if bad == 'fx' else 'STOCK'
    first = market()
    old = first._fetch(symbol)
    if bad.startswith('split-') and bad != 'split-extra':
        old['splits'] = {str(FRIDAY): 2.}
    first._fetch = lambda _: old
    saved = first._series(symbol)[0]
    clock[0] += timedelta(days=2)
    incoming = deepcopy(saved)
    incoming['source'].update(provider='another', origin='Other', started=clock[0].isoformat(),
                              retrieved=clock[0].isoformat())
    if bad == 'short':
        del incoming['prices'][str(THURSDAY)]
    elif bad in {'calendar', 'zone', 'currency'}:
        incoming[bad] = {'calendar': 'XETR', 'zone': 'Europe/Berlin', 'currency': 'USD'}[bad]
    elif bad == 'venue':
        incoming['source']['coverage']['venue'] = 'OTHER'
    elif bad == 'through':
        incoming['through'] = str(THURSDAY)
    elif bad == 'lost-source':
        incoming.pop('source')
    elif bad == 'basis':
        incoming['source']['basis'] = 'some other price'
    elif bad == 'split-missing':
        incoming['splits'] = {}
    elif bad in ('split-changed', 'split-extra'):
        incoming['splits'] = {str(FRIDAY): 3.}
    elif bad in ('close', 'adjusted', 'fx'):
        incoming['prices'][str(FRIDAY)][int(bad == 'adjusted')] = 65.
    calls = []
    def fetch(ticker):
        calls.append(ticker)
        if bad == 'unavailable':
            raise ValueError('Invented provider outage')
        return incoming

    for _ in range(2):
        restarted = market()
        restarted._fetch = fetch
        assert restarted._series(symbol)[0] == saved
        assert any('saved market' in note for note in restarted.notes)
    assert calls == [symbol]


@pytest.mark.parametrize('same_provider', [True, False])
def test_checked_history_can_advance_and_the_publisher_can_correct_adjustments(venue, same_provider):
    from datetime import timedelta

    _, clock, market = venue
    assert market().price('STOCK', FRIDAY) == 110.
    clock[0] += timedelta(days=2)
    restarted = market()
    incoming = restarted._fetch('STOCK')
    if same_provider:
        incoming['prices'][str(FRIDAY)][1] = 90.
    else:
        incoming['source'].update(provider='another', origin='Other')
    restarted._fetch = lambda _: incoming
    assert restarted._series('STOCK')[0] == incoming
    assert restarted.price('STOCK', MONDAY) == 130.
    assert not restarted.notes
