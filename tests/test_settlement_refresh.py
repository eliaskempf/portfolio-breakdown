"""Polling schedules work; only new financial inputs request a global render."""
from dataclasses import replace
from datetime import timedelta
import os

import pytest

from portfolio_app.ledger import account_journal as ledger
from portfolio_app.interface.views.derivatives import settlement_archive_ui as ui
from portfolio_app.derivatives.futures_quotes import record_result, collector as quotes
from test_futures_freshness import setup, quote, NOW


@pytest.mark.parametrize('shared_mtime', [False, True])
def test_watcher_ignores_ticks_starts_retrievals_and_notices_but_defers_new_prices(tmp_path, monkeypatch, shared_mtime):
    _, journal, contract = setup(tmp_path)
    def record(observation, error='', *, now=NOW):
        record_result(tmp_path, contract, observation, error, attempted_at=now, now=now)
        if shared_mtime:
            # Rapid atomic replacements may share a filesystem timestamp.
            os.utime(tmp_path / 'futures-quotes.json', (NOW.timestamp(), NOW.timestamp()))
    observed = quote(contract)
    record(observed)
    clock = [NOW]; allowed = [True]; callbacks = []; reruns = []; scheduled = []
    import portfolio_app.derivatives.futures_valuation as valuation
    monkeypatch.setattr(valuation, 'utc_now', lambda: clock[0])
    monkeypatch.setattr(ui, 'refresh_allowed', lambda: allowed[0])
    monkeypatch.setattr(ui.collector, 'schedule', lambda *a, **k: scheduled.append(('settlement', k)) or True)
    monkeypatch.setattr(quotes, 'schedule', lambda *a, **k: scheduled.append(('quote', k)) or True)
    def fragment(**options):
        assert options == {'run_every': 2}
        def decorate(fn):
            callbacks.append(fn)
            return fn
        return decorate
    monkeypatch.setattr(ui.st, 'fragment', fragment)
    monkeypatch.setattr(ui.st, 'rerun', lambda: reruns.append(True))
    state = ledger.replay(journal)
    ui.watch_settlements(tmp_path, journal, state=state, force=True)
    assert scheduled == [(service, {'force': True, 'state': state}) for service in ('settlement', 'quote')]
    tick = callbacks[0]
    clock[0] += timedelta(minutes=5)
    tick()
    assert not reruns
    assert scheduled[2:] == [(service, {'state': state}) for service in ('settlement', 'quote')]
    # A later download time cannot make the same source observation fresh.
    record(replace(observed, observed_at=clock[0].isoformat()), now=clock[0])
    tick(); assert not reruns
    record(None, 'Invented outage', now=clock[0])
    tick(); assert not reruns
    assert 'Futures quote refresh unavailable' in ui.settlement_notices(tmp_path, journal)[0][-1]
    # New quotes can be newer than the clock at the last full render.
    newer = replace(observed, price=observed.price+1, quote_at=clock[0].isoformat())
    allowed[0] = False
    record(newer, now=clock[0])
    tick(); tick(); assert not reruns
    allowed[0] = True
    tick(); assert reruns == [True]


def test_watcher_financial_inputs_reuse_the_validated_account_state(tmp_path, monkeypatch):
    from portfolio_app.derivatives import futures_valuation
    from portfolio_app.derivatives.futures_quotes import active_contracts
    from portfolio_app.derivatives.settlement_collection import tracked_contracts

    _, journal, _ = setup(tmp_path)
    state = ledger.replay(journal)
    active = active_contracts(journal, NOW)
    tracked = tracked_contracts(journal, NOW.date(), include_today=True)
    signature = ui.valuation_signature(tmp_path, journal, now=NOW)

    def unexpected_replay(*args, **kwargs):
        pytest.fail('A validated account state was already supplied')

    monkeypatch.setattr(ledger, 'replay', unexpected_replay)
    monkeypatch.setattr(futures_valuation, 'replay', unexpected_replay)
    assert active_contracts(journal, NOW, state=state) == active
    assert tracked_contracts(journal, NOW.date(), include_today=True, state=state) == tracked
    assert ui.valuation_signature(tmp_path, journal, now=NOW, state=state) == signature


def test_journal_changes_refresh_even_without_new_quote(tmp_path, monkeypatch):
    _, journal, _ = setup(tmp_path)
    callbacks = []; reruns = []
    monkeypatch.setattr(ui.collector, 'schedule', lambda *a, **k: False)
    monkeypatch.setattr(quotes, 'schedule', lambda *a, **k: False)
    monkeypatch.setattr(ui, 'refresh_allowed', lambda: True)
    def decorate(fn):
        callbacks.append(fn)
        return fn
    monkeypatch.setattr(ui.st, 'fragment', lambda **k: decorate)
    monkeypatch.setattr(ui.st, 'rerun', lambda: reruns.append(True))
    ui.watch_settlements(tmp_path, journal)
    current, revision = ledger.load_journal(tmp_path)
    current = ledger.append_event(current, ledger.Event('invented-fee', '2026-01-07', 'fee',
                                                       position_id='p', amount=1))
    ledger.save_journal(tmp_path, current, revision)
    callbacks[0]()
    assert reruns == [True]


@pytest.mark.parametrize('demo,journal', [(True, object()), (False, None), (False, ledger.Journal())])
def test_inactive_watcher_does_not_schedule(tmp_path, monkeypatch, demo, journal):
    monkeypatch.setattr(ui.collector, 'schedule', lambda *a, **k: pytest.fail('unexpected collection'))
    ui.watch_settlements(tmp_path, journal, demo=demo)
