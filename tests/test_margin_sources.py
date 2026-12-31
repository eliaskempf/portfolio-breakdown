"""Synthetic public tables, HTTP replies and account data. Never connect to a broker."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Event

import pytest

from portfolio_app.derivatives.contract_margin import Margins, PublicMargins, parse_overnight
from portfolio_app.derivatives.derivative_market import make_contract
from portfolio_app.derivatives.margin_sources import broker_snapshot, gateway_accounts
from portfolio_app.ledger.account_journal import Account, load_journal, replay, save_journal
from portfolio_app.ledger.futures_strategy import combine_investments
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.studies.collateral_stress import stress
from portfolio_app.derivatives.strategy_policy import Band
from test_account_margin import CSV, fixture
from test_futures_comparison import synthetic_reference_html
from test_futures_strategies import POOL, pair


STAMP = datetime(2026, 2, 20, 12, tzinfo=timezone.utc)
CONTRACT = make_contract('FMWN', '2027-03-19')


def test_side_currency_spec_and_duplicate_checks():
    html = synthetic_reference_html()[1]
    europe = html.replace('FMWN', 'FXXP').replace('2000', '2,100.10')
    book = parse_overnight(html+europe, observed=STAMP)
    assert book.lookup(CONTRACT, 3) == Margins(2000, 1500)
    assert book.lookup(CONTRACT, -2) == Margins(1800, 1400)
    assert book.lookup(make_contract('FXXP', '2027-06-18'), 1).initial == Decimal('2100.10')
    assert book.lookup(CONTRACT, 0) is None
    assert book.lookup(replace(CONTRACT, multiplier=10), 1) is None
    assert book.lookup(replace(CONTRACT, exchange='OTHER'), 1) is None
    for bad in (html+html, html.replace('EUR', 'GBP'), html.replace('Trading Class', 'Symbol')):
        with pytest.raises(DataError):
            parse_overnight(bad)
    for invalid in ('NaN', '2,5', '-1', '1', '1e10', 'N/A'):
        partial = parse_overnight(html.replace('2000', invalid), observed=STAMP)
        assert partial.lookup(CONTRACT, 1) is None
        assert partial.lookup(CONTRACT, -1) == Margins(1800, 1400)


def test_single_public_fetch_retry_and_stale_result():
    clock = [1]
    start, finish = Event(), Event()
    calls = []
    book = parse_overnight(synthetic_reference_html()[1])

    def fetch():
        calls.append(True)
        start.set()
        assert finish.wait(3)
        if len(calls) > 1:
            raise OSError
        return book

    cache = PublicMargins(fetch, lambda: clock[0])
    try:
        assert cache.read() == (None, True, False)
        assert start.wait(2)
        assert cache.read(refresh=True) == (None, True, False)
        finish.set()
        cache._task.result(timeout=3)
        assert cache.read() == (book, False, False)
        assert len(calls) == 1
        clock[0] += 3600
        assert cache.read() == (book, True, False)
        with pytest.raises(OSError):
            cache._task.result(timeout=3)
        assert cache.read() == (book, False, True)
        assert len(calls) == 2
    finally:
        finish.set()
        cache._pool.shutdown()


@pytest.mark.parametrize('wall_shift', [3600, 7200, -600])
def test_public_margins_recheck_wall_time_even_when_monotonic_time_stops(monkeypatch, wall_shift):
    from portfolio_app.derivatives import contract_margin

    wall = STAMP
    clock = 0.
    calls = []

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return wall.astimezone(tz)

    def fetch():
        calls.append(wall)
        if len(calls) == 2:
            raise OSError
        return parse_overnight(synthetic_reference_html()[1], observed=wall)

    monkeypatch.setattr(contract_margin, 'datetime', Clock)
    cache = PublicMargins(fetch, lambda: clock)
    try:
        original = cache.download()
        wall += timedelta(seconds=wall_shift)
        eligible = original if wall_shift > 0 else None
        assert cache.read() == (eligible, True, True)
        with pytest.raises(OSError):
            cache._task.result(timeout=3)
        clock += 299
        assert cache.read() == (eligible, False, True)
        if wall_shift < 0:
            wall = STAMP
            assert cache.read() == (original, False, True)
        clock += 1
        assert cache.read() == (original, True, True)
        cache._task.result(timeout=3)
        replacement, pending, stale = cache.read()
        assert replacement.observed == wall and not pending and not stale
        assert len(calls) == 3
    finally:
        cache._pool.shutdown()


def test_future_dated_margin_book_cannot_overwrite_a_valid_estimate():
    original = parse_overnight(synthetic_reference_html()[1])
    later = replace(original, observed=original.observed + timedelta(hours=1))
    incoming = iter([original, later])
    cache = PublicMargins(lambda: next(incoming))
    try:
        cache.download()
        with pytest.raises(DataError):
            cache.download(refresh=True)
        assert cache.read() == (original, False, True)
    finally:
        cache._pool.shutdown()


def test_live_contract_estimates_only_need_the_public_table(monkeypatch):
    from streamlit.testing.v1 import AppTest
    from portfolio_app.derivatives.contract_margin import public_margins

    book = parse_overnight(synthetic_reference_html()[1])
    monkeypatch.setattr(public_margins, 'read', lambda **kwargs: (book, False, False))
    app = AppTest.from_string("""
from types import SimpleNamespace
from portfolio_app.derivatives.derivative_market import make_contract
from portfolio_app.interface.views.derivatives.margin_ui import contract_estimates
position = SimpleNamespace(spec=SimpleNamespace(account_id='a'), quantity=2,
                           contract=make_contract('FMWN', '2099-03-19'))
contract_estimates([position], 'sample', owners={'a': 'Example account'})
""")
    app.session_state['live_margin_data'] = True
    app.run()
    assert not app.exception
    assert [b.label for b in app.button] == ['Refresh margins']
    assert not app.get('popover')
    assert app.dataframe[0].value.iloc[0]['Maintenance total'] == '€3,000.00'


def summary():
    row = dict(currency='EUR', timestamp=int(STAMP.timestamp()*1000))
    return dict(accountcode=dict(value='SYNTHETIC'), initmarginreq=dict(row, amount=300),
                maintmarginreq=dict(row, amount=205), maintmarginreqC=dict(row, amount=100))


def test_account_snapshot_separates_whole_account_and_segments():
    assert gateway_accounts(lambda path: [{'accountId': 'SYNTHETIC'}]) == ('SYNTHETIC',)
    journal, _, _ = fixture()
    result = broker_snapshot('SYNTHETIC', fetch=lambda path: summary(), now=STAMP)
    candidate = result.apply(journal, 'broker')
    initial, = candidate.margin_requirements
    assert (initial.initial, initial.maintenance, initial.as_of) == (300, 205, '2026-02-20')
    assert result.apply(candidate, 'broker') == candidate
    assert candidate.events == journal.events
    for altered in (replace(initial, currency='USD'), replace(initial, as_of='2026-02-21')):
        with pytest.raises(DataError):
            result.apply(replace(candidate, margin_requirements=(altered,)), 'broker')
    for overrides in (dict(amount=None), dict(isNull=True), dict(currency='USD'), dict(amount=301),
                      dict(timestamp=1), dict(amount=-1), dict(amount='Infinity')):
        broken = summary()
        broken['maintmarginreq'].update(overrides)
        with pytest.raises(DataError):
            broker_snapshot('SYNTHETIC', fetch=lambda path: broken, now=STAMP)
    with pytest.raises(DataError):
        broker_snapshot('WRONG', fetch=lambda path: summary(), now=STAMP)


@pytest.mark.parametrize('missing', ['isNull', 'isNone'])
def test_missing_account_code_is_not_an_identity_even_with_matching_text(missing):
    value = summary()
    value['accountcode'][missing] = True
    with pytest.raises(DataError):
        broker_snapshot('SYNTHETIC', fetch=lambda path: value, now=STAMP)


def test_ibkr_review_respects_same_account_instants_after_journal_round_trip(tmp_path):
    journal, _, _ = fixture()
    journal = replace(journal, accounts=journal.accounts+(Account('other', 'Another broker'),))
    current = broker_snapshot('SYNTHETIC', fetch=lambda path: summary(), now=STAMP)
    previous = current.apply(journal, 'broker')
    save_journal(tmp_path, previous, None)
    saved, revision = load_journal(tmp_path)
    candidate = replace(current, observed=STAMP-timedelta(milliseconds=1), initial=Decimal('250'))
    with pytest.raises(DataError, match='newer'):
        candidate.apply(saved, 'broker')
    assert load_journal(tmp_path) == (saved, revision)
    assert current.apply(saved, 'broker') == saved
    advanced = replace(candidate, observed=STAMP+timedelta(milliseconds=1)).apply(saved, 'broker')
    assert advanced.margin_requirements[0].initial == 250
    distinct = candidate.apply(saved, 'other')
    assert distinct.margin_requirements[0] == saved.margin_requirements[0]
    assert distinct.margin_requirements[1].account_id == 'other'


@pytest.mark.parametrize('source', [
    'manual', 'IBKR · paper statement', 'Other broker · 2026-02-20T14:00:00+00:00',
    'IBKR · 2026-02-20T13:00:00+02:00',
])
def test_manual_notes_other_sources_and_earlier_instants_can_still_be_reviewed(source):
    journal, _, _ = fixture()
    current = broker_snapshot('SYNTHETIC', fetch=lambda path: summary(), now=STAMP)
    target = current.apply(journal, 'broker')
    prior = replace(target.margin_requirements[0], source=source, initial=Decimal('250'))
    assert current.apply(replace(target, margin_requirements=(prior,)), 'broker') == target


@pytest.mark.parametrize('time', ['11:00:00-02:00', '13:00:00', '25:01:00+00:00'])
def test_later_or_ambiguous_ibkr_source_timestamp_cannot_be_overwritten(time):
    journal, _, _ = fixture()
    current = broker_snapshot('SYNTHETIC', fetch=lambda path: summary(), now=STAMP)
    target = current.apply(journal, 'broker')
    prior = replace(target.margin_requirements[0], source='IBKR · 2026-02-20T'+time)
    with pytest.raises(DataError):
        current.apply(replace(target, margin_requirements=(prior,)), 'broker')


def test_import_requires_review_and_explicit_save(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from portfolio_app.interface.views.derivatives import margin_ui
    from test_ui import by_label
    journal, _, _ = fixture()
    (tmp_path/'holdings.csv').write_text(CSV)
    save_journal(tmp_path, journal, None)
    monkeypatch.setattr(margin_ui, 'gateway_accounts', lambda: ('SYNTHETIC',))
    monkeypatch.setattr(margin_ui, 'broker_snapshot', lambda i: broker_snapshot(i, fetch=lambda path: summary(), now=STAMP))
    app = AppTest.from_string(f"""
import streamlit as st
from pathlib import Path
from portfolio_app.ledger.account_journal import load_journal
from portfolio_app.interface.views.derivatives.account_margin_ui import render_account_margin
from portfolio_app.portfolio.positions import read_snapshot
directory = Path({str(tmp_path)!r})
st.session_state.live_margin_data = True
journal, revision = load_journal(directory)
holdings = read_snapshot(directory/'holdings.csv').holdings
valued = holdings.copy()
valued['current_value_reporting'] = 1000.
render_account_margin(directory, journal, revision, holdings, valued, 'EUR', fx_rates={{'USD': '.9'}})
""").run()
    by_label(app.selectbox, 'Collateral action').set_value('Import IBKR margin').run()
    by_label(app.button, 'Load IBKR accounts').click().run()
    by_label(app.selectbox, 'IBKR account').set_value('SYNTHETIC').run()
    by_label(app.button, 'Fetch account margin').click().run()
    by_label(app.button, 'Review collateral changes').click().run()
    assert load_journal(tmp_path)[0] == journal
    by_label(app.button, 'Save reviewed collateral changes').click().run()
    assert not app.exception
    saved = load_journal(tmp_path)[0]
    assert saved.margin_requirements[0].maintenance == 205
    assert saved.events == journal.events


def test_stress_settles_pool_once_and_uses_absolute_notionals(tmp_path):
    _, journal = pair(tmp_path)
    combined = combine_investments(journal, POOL)
    state = replay(combined)
    marks = {'p': 1050, 'q': 810}
    result = stress(combined, state, POOL.id, marks, -.1, added=100, band=Band(POOL.start, .6, .7))
    assert result.baseline == 15892
    assert result.change == -2100+810
    assert result.projected == 14702
    assert result.gross == 26190
    assert result.minimum_gap == 1012 and result.target_gap == 3631
    assert result.maintenance(parse_overnight(synthetic_reference_html()[1])) is None
    with pytest.raises(DataError):
        stress(combined, state, POOL.id, {'q': 810}, -.1)
    assert stress(combined, state, POOL.id, marks, 0).target_gap is None


def test_planning_copy_is_a_draft_and_uses_higher_side_for_shorts():
    from streamlit.testing.v1 import AppTest
    from test_ui import by_label
    app = AppTest.from_string("""
import streamlit as st
from portfolio_app.derivatives.derivative_market import make_contract
from portfolio_app.interface.views.derivatives.margin_ui import planning_estimate
st.number_input('Initial margin per contract', value=500., key='draft_margin')
planning_estimate(make_contract('FMWN', '2099-03-19'), [-1, 1], 'draft_')
""")
    app.session_state['offline_margin_table'] = parse_overnight(synthetic_reference_html()[1])
    app.run()
    assert app.number_input[0].value == 500
    by_label(app.button, 'Use higher initial margin').click().run()
    assert not app.exception
    assert app.number_input[0].value == 2000


def test_stress_requires_both_sides_and_excludes_pending_receipts(tmp_path):
    _, journal = pair(tmp_path)
    combined = combine_investments(journal, POOL)
    state = replay(combined)
    from portfolio_app.ledger.account_journal import PendingCash
    state.pending['receipt'] = PendingCash('receipt', 'a', 'EUR', Decimal(300), 'p', '2026-01-03', 'settlement')
    state.pending['debit'] = PendingCash('debit', 'a', 'EUR', Decimal(-45), 'q', '2026-01-03', 'settlement')
    result = stress(combined, state, POOL.id, {'p': 1050, 'q': 810}, 0)
    assert result.projected == 15892-45
    class Book:
        def lookup(self, contract, quantity):
            return Margins(2000, 1500 if quantity > 0 else 800)
    assert result.maintenance(Book()) == 3800


def test_partial_maintenance_is_unavailable():
    from types import SimpleNamespace
    from portfolio_app.derivatives.contract_margin import maintenance_total

    book = parse_overnight(synthetic_reference_html()[1], observed=STAMP)
    covered = SimpleNamespace(contract=CONTRACT, quantity=2)
    missing = SimpleNamespace(contract=make_contract('FXXP', '2027-03-19'), quantity=-1)
    assert maintenance_total([covered, missing], book) is None
    missing.quantity = 0
    assert maintenance_total([covered, missing], book) == 3000
