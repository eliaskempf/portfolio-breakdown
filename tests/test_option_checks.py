"""Only the affected confirmed option input may lose its fresh status."""
from dataclasses import replace
from datetime import timedelta
from functools import partial
from types import SimpleNamespace

import pytest

from portfolio_app.interface.views.derivatives import option_refresh as ui
from portfolio_app.interface.views.exposure.source_details import price_columns
from portfolio_app.ledger.account_journal import record_options, replay
from portfolio_app.market import option_market as market, rate_feeds
from portfolio_app.market.market_data import RequestCoordinator
from test_option_input_sources import Provider, TIMES
from test_option_market import NOW, SERIES
from test_options import ENTRY, EXIT, SPREAD, account, project


def unavailable(*args):
    raise ValueError('Invented sensitive response')


@pytest.fixture
def check(tmp_path, monkeypatch):
    journal = record_options(account(), (ENTRY,), series=SERIES, strategies=(SPREAD,))
    state = replay(journal)
    provider = Provider()
    provider.history = lambda *args: [(f'2025-01-0{n}', 20) for n in (3, 6, 7)]
    monkeypatch.setattr(rate_feeds, 'treasury', provider.curve)
    monkeypatch.setattr(ui, 'date', SimpleNamespace(today=NOW.date))
    monkeypatch.setattr(ui, 'st', SimpleNamespace(session_state={}))
    monkeypatch.setattr(ui, 'update_market', partial(market.update_market, provider=provider, now=TIMES[-1]))
    revisions = []

    def queue(workspace, name, job, *, channel):
        assert name == 'option marks' and channel == 'valuation'
        revisions.append(job())
        return True

    monkeypatch.setattr(ui.coordinator, 'request', queue)

    def poll(*, online=True, force=True, directory=tmp_path):
        return ui.portfolio_snapshot(directory, journal, state, online=online, force=force)

    return provider, poll, revisions, journal


def test_repeated_failure_and_unchanged_recovery_are_visible_without_a_disk_write(check, tmp_path):
    provider, poll, revisions, journal = check
    original, notice = poll()
    assert not notice and len(original) == 2
    path = tmp_path / market.FILE
    evidence = path.read_bytes()
    chain = provider.chain
    provider.chain = unavailable
    for _ in range(2):
        retained, notice = poll()
        assert 'Using saved premiums' in notice and 'sensitive' not in notice
        assert ui.portfolio_marks(tmp_path, journal, replay(journal)) == retained
        assert all(m.refresh_failed and not m.inputs_incomplete for m in retained.values())
        assert path.read_bytes() == evidence
    assert poll(directory=tmp_path / 'other', online=False) == ({}, '')
    rows = project(journal, retained)
    legs = rows[rows.instrument_type.eq('option')].copy()
    assert set(legs.price_status) == {'cached fallback'}
    assert sorted(legs.current_value_native) == [-1800, 1800]
    price_columns(legs, rows)
    for label in legs['Price source']:
        assert TIMES[0].isoformat() in label and 'Refresh failed' in label
        assert 'Synthetic Exchange' in label and 'sensitive' not in label
    provider.chain = chain
    assert poll() == (original, '')
    assert revisions == [True, True, False, True]
    assert path.read_bytes() == evidence


@pytest.mark.parametrize('bad', ['absent', 'late', 'mismatched', 'missing spot', 'wrong currency'])
def test_partial_chain_affects_only_the_unconfirmed_input(check, bad):
    provider, poll, revisions, journal = check
    chain = provider.chain

    def serve(*args):
        data = chain(*args)
        if bad == 'absent':
            return replace(data, calls=data.calls.iloc[1:].copy())
        if bad == 'late':
            data.calls.loc[0, 'lastTradeDate'] = NOW - timedelta(days=8)
        elif bad == 'mismatched':
            data.calls.loc[0, 'strike'] = 999
        else:
            field = 'currency' if bad == 'wrong currency' else 'regularMarketPrice'
            return replace(data, underlying=data.underlying | {field: None})
        return data

    provider.chain = serve
    marks, notice = poll()
    rows = project(journal, marks)
    legs = rows[rows.instrument_type.eq('option')].set_index('contract_id')
    a, b = [c.id for c in SERIES]
    assert legs.at[b, 'price_status'] == 'fresh'
    if bad in ('missing spot', 'wrong currency'):
        assert 'model inputs' in notice and 'premiums' not in notice
        assert all(m.inputs_incomplete and m.premium == 18 for m in marks.values())
        assert legs.at[a, 'price_status'] == 'fresh'
        assert legs.option_inputs_incomplete.all()
    else:
        assert 'unavailable' in notice and 'Using saved' not in notice
        assert a not in marks and legs.at[a, 'price_status'] == 'unavailable'
        assert not marks[b].refresh_failed and not marks[b].inputs_incomplete


def test_model_and_history_never_turn_a_confirmed_premium_into_a_failed_one(check, tmp_path):
    provider, poll, revisions, journal = check
    provider.history = lambda *a: []
    saved, notice = poll()
    assert 'gaps' in notice and 'model' not in notice
    assert all(m.delta is not None for m in saved.values())
    original = (tmp_path / market.FILE).read_bytes()
    provider.dividends = unavailable
    checked, notice = poll()
    assert 'model inputs' in notice and 'gaps' in notice and 'sensitive' not in notice
    assert all(m.inputs_incomplete and not m.refresh_failed and m.delta == saved[k].delta for k, m in checked.items())
    assert (tmp_path / market.FILE).read_bytes() == original
    assert revisions == [True, True]
    provider.dividends = Provider().dividends
    ui.st.session_state.clear()
    provider.history = unavailable
    _, notice = poll()
    assert 'gaps' in notice and 'model inputs' not in notice and 'sensitive' not in notice
    provider.history = lambda *args: [(f'2025-01-0{n}', 20) for n in (3, 6, 7)]
    assert poll() == (saved, '')


def test_same_day_manual_replacement_and_changed_balances_retire_only_their_own_checks(check, tmp_path):
    provider, poll, revisions, journal = check
    poll()
    provider.chain = unavailable
    assert 'Using saved premiums' in poll()[1]
    quotes, revision = market.read_quotes(tmp_path)
    for c in SERIES:
        quotes[c.id] = market.Quote(c.id, NOW.date().isoformat(), 23, 410, 'Manual', NOW.isoformat())
        market.write_quotes(tmp_path, quotes, revision)
        revision = market.read_quotes(tmp_path)[1]
        marks, notice = poll(online=False)
        assert not marks[c.id].refresh_failed and marks[c.id].premium == 23
        assert bool(notice) == (c == SERIES[0])
    assert not poll()[1]
    closed = record_options(account(), (ENTRY, EXIT), series=SERIES, strategies=(SPREAD,))
    assert ui._scope(closed, replay(closed)) != ui._scope(journal, replay(journal))
    assert not ui.portfolio_snapshot(tmp_path, closed, replay(closed))[1]


def test_worker_issues_advance_the_actual_valuation_channel_on_a_failed_write(check, tmp_path, monkeypatch):
    provider, poll, revisions, journal = check
    saved, _ = poll()
    jobs = RequestCoordinator(workers=1)
    monkeypatch.setattr(ui, 'coordinator', jobs)
    provider.offset = timedelta(seconds=1)
    monkeypatch.setattr(market, 'write_quotes', unavailable)
    try:
        poll()
    finally:
        jobs.close()
    assert jobs.channel_state(str(tmp_path.resolve()), 'valuation') == (1, False)
    marks, notice = poll(online=False)
    assert 'Using saved premiums' in notice and 'sensitive' not in notice
    assert all(m.refresh_failed and m.premium == saved[k].premium for k, m in marks.items())

def test_older_trade_cannot_be_described_as_pricing_a_newer_open_leg(check, tmp_path):
    provider, poll, _, journal = check
    quotes = {c.id: market.Quote(c.id, '2025-01-03', 20, 400, 'Invented', NOW.isoformat()) for c in SERIES}
    market.write_quotes(tmp_path, quotes, None)
    provider.chain = unavailable
    newer = record_options(account(), (replace(ENTRY, date='2025-01-06'),), series=SERIES, strategies=(SPREAD,))
    marks, notice = ui.portfolio_snapshot(tmp_path, newer, replay(newer), online=True, force=True)
    assert 'unavailable' in notice and 'Using saved' not in notice
    rows = project(newer, marks)
    assert set(rows.loc[rows.instrument_type.eq('option'), 'price_status']) == {'unavailable'}


def test_premium_only_recheck_does_not_clear_failed_history(check, monkeypatch):
    provider, poll, _, journal = check
    provider.history = unavailable
    assert 'gaps' in poll()[1]
    monkeypatch.setattr(ui, 'monotonic', lambda: float('inf'))
    provider.history = lambda *args: pytest.fail('A premium check must not request history')
    assert 'gaps' in poll(force=False)[1]

def test_manually_edited_mark_keeps_the_automatic_price_in_account_details(check, tmp_path):
    from portfolio_app.market.option_reuse import carry_prices

    _, poll, _, journal = check
    poll()
    quotes, revision = market.read_quotes(tmp_path)
    for i, contract in enumerate(SERIES):
        saved = quotes[contract.id]
        entered = market.Quote(contract.id, saved.date, 18 if i else None, None, 'Manual',
                               (TIMES[-1] + timedelta(minutes=5)).isoformat(), delta='.6')
        quotes[contract.id] = carry_prices(contract, saved, entered)
    market.write_quotes(tmp_path, quotes, revision)
    marks = market.current_marks(tmp_path, journal, NOW.date())
    rows = project(journal, marks)
    legs = rows[rows.instrument_type.eq('option')].copy()
    assert set(legs.price_status) == {'manual'}
    assert sorted(legs.current_value_native) == [-1800, 1800]
    price_columns(legs, rows)
    first, second = [legs.set_index('contract_id').loc[c.id, 'Price source'] for c in SERIES]
    assert 'last trade' in first and 'last trade' not in second
    for value in (first, second):
        assert 'Manually set' in value and 'Spot' in value and TIMES[0].isoformat() in value
        assert 'Synthetic Exchange' in value and 'Alternative' in value
        assert 'Treasury' not in value and 'Synthetic Publisher' not in value
