"""Synthetic funded strategy reconciliations."""

import pytest
from dataclasses import replace
from decimal import Decimal as D
from test_options import (
    DAY,
    CLOSE,
    LOW,
    HIGH,
    SPREAD,
    EXIT,
    account,
    opened,
    trade,
    OptionFill,
    record_options,
    replay,
    DataError,
    journal_from_dict,
    journal_to_dict,
)
from portfolio_app.performance.history_observations import ObservationStore, Observation, HistoryScope
from portfolio_app.performance.option_performance import OptionHistory, fund_strategy
from portfolio_app.performance.personal_performance import calculate_history


def test_funded_return_and_boundary_diagnostics():
    original = opened(EXIT)
    journal = fund_strategy(original, SPREAD.id, DAY, 2000)
    assert journal_from_dict(journal_to_dict(journal)) == journal
    scope = HistoryScope(accounts=('broker',))
    empty = ObservationStore()
    for candidate in (original, journal):
        h = calculate_history(candidate, scope, empty, '2025-01-02', CLOSE, 'USD')
        assert h.time_weighted == pytest.approx(0.12)
        assert replay(candidate).cash == replay(original).cash
    full = OptionHistory(journal, empty, SPREAD.id, 'USD').report(CLOSE)
    assert full.period_gain == 1200
    assert full.twr == pytest.approx(0.60) and full.xirr is not None
    assert full.points[0].gain is None and full.points[-1].equity == 3200
    updated = fund_strategy(journal, SPREAD.id, '2025-01-08', 1000)
    partial = OptionHistory(updated, empty, SPREAD.id, 'USD').report(CLOSE)
    assert partial.twr is None and partial.xirr is not None
    assert partial.period_gain == 1200
    quotes = ObservationStore(
        (
            Observation('l', 'price', LOW.id, '2025-01-07', 40, 'USD'),
            Observation('h', 'price', HIGH.id, '2025-01-07', 17, 'USD'),
        )
    )
    restored = OptionHistory(updated, quotes, SPREAD.id, 'USD').report(CLOSE)
    assert restored.twr == pytest.approx(1.15 * 4200 / 3300 - 1)
    with pytest.raises(DataError, match='available'):
        fund_strategy(journal, SPREAD.id, DAY, 9999)


def test_credit_requires_capital_and_fx_only_gain():
    put = replace(LOW, right='put')
    events = (
        trade('in', OptionFill(put.id, -1, 5, 'open')),
        trade('out', OptionFill(put.id, 1, 5, 'close'), date=CLOSE),
    )
    journal = record_options(account(), events, series=(put,), strategies=(SPREAD,))
    quotes = ObservationStore(
        (
            Observation('a', 'fx', 'USD', DAY, '.90', 'USD', target='EUR'),
            Observation('b', 'fx', 'USD', CLOSE, '.99', 'USD', target='EUR'),
        )
    )
    unfunded = OptionHistory(journal, quotes, SPREAD.id, 'EUR').report(CLOSE)
    assert unfunded.twr is None and unfunded.xirr is None
    assert unfunded.period_gain == -45
    funded = fund_strategy(journal, SPREAD.id, DAY, 1000)
    report = OptionHistory(funded, quotes, SPREAD.id, 'EUR').report(CLOSE)
    assert report.twr == pytest.approx(0.1) and report.period_gain == D('90')
    assert report.points[-1].contribution == -45


def test_period_irr_and_missing_funding_fx():
    journal = fund_strategy(opened(EXIT), SPREAD.id, DAY, 2000)
    quotes = ObservationStore(
        (
            Observation('l', 'price', LOW.id, '2025-01-07', 40, 'USD'),
            Observation('h', 'price', HIGH.id, '2025-01-07', 17, 'USD'),
        )
    )
    report = OptionHistory(journal, quotes, SPREAD.id, 'USD').report(CLOSE, '2025-01-08')
    assert report.period_gain == 900
    assert report.xirr == pytest.approx((3200 / 2300) ** (365 / 56) - 1, rel=0.03)
    fx = ObservationStore((Observation('b', 'fx', 'USD', CLOSE, '.99', 'USD', target='EUR'),))
    report = OptionHistory(journal, fx, SPREAD.id, 'EUR').report(CLOSE)
    assert report.xirr is report.period_gain is None
    assert 'Missing funding FX.' in report.reasons


def test_leg_history_keeps_actual_fill_contributions():
    journal = fund_strategy(opened(EXIT), SPREAD.id, DAY, 2000)
    for contract, gain in [(LOW, 2000), (HIGH, -800)]:
        result = OptionHistory(journal, ObservationStore(), SPREAD.id, 'USD', contract_id=contract.id).report(
            CLOSE
        )
        assert result.period_gain == gain
        assert result.twr is None


def test_daily_points_share_one_ledger_pass(monkeypatch):
    from portfolio_app.ledger import account_journal

    journal = fund_strategy(opened(EXIT), SPREAD.id, DAY, 2000)
    calls = []
    original = account_journal._replay_states

    def counted(*args, **kwargs):
        calls.append(kwargs.get('snapshots'))
        yield from original(*args, **kwargs)

    monkeypatch.setattr(account_journal, '_replay_states', counted)
    history = OptionHistory(journal, ObservationStore(), SPREAD.id, 'USD')
    result = history.report('2025-12-31')
    assert len(result.points) > 350 and result.period_gain == 1200
    assert calls.count(True) == 1
    assert len(calls) <= 2
