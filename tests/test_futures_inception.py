"""Automatic investment inception from complete, invented trading records."""
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from portfolio_app.ledger.account_journal import Event, append_event, replay
from portfolio_app.ledger.futures_strategy import (
    combine_investments, funding_history, investment_strategy, record_strategy,
    split_strategy, starts_before_trading,
)
from portfolio_app.ledger.security_history import CapitalAllocation
from portfolio_app.performance.history_observations import Observation, ObservationStore
from portfolio_app.performance.strategy_performance import latest_strategy_close, strategy_performance
from portfolio_app.portfolio.holdings import DataError
from test_futures_investments import grouped
from test_futures_strategies import FIRST, POOL, observations, pair

START = '2026-01-02'
END = '2026-01-05'


@pytest.mark.parametrize('dated', [True, False])
@pytest.mark.parametrize('settled', [False, True])
def test_inception_precedes_first_fill_and_preserves_close_comparisons(tmp_path, dated, settled):
    _, journal, _ = grouped(tmp_path, capital=12000)
    if dated:
        journal = replace(journal, version=2, capital_history=(CapitalAllocation('start', FIRST, START, 12000),))
    if settled:
        journal = append_event(journal, Event('first', START, 'settlement', position_id='p', price=1010))
    store = observations([(START, 1010, None), (END, 1020, None)])
    pool = investment_strategy(journal, FIRST)
    assert pool.start == START and starts_before_trading(journal, pool)
    result = strategy_performance(journal, pool, store, END, .25)
    # Two units at ten per point, including eight in opening fees.
    assert result.history[0] == (START, 12192, 12000)
    assert result.history[-1] == (END, 12392, 12000)
    assert result.gain == result.products[0].gain == result.contracts[0].gain == 392
    assert result.twr == pytest.approx(392 / 12000)
    assert result.xirr == pytest.approx((12392 / 12000)**(365/3) - 1)
    assert float(result.products[0].contribution_pp) == pytest.approx(100*392/12000)
    assert result.products[0].active_days == 4
    first = strategy_performance(journal, pool, store, START, .25)
    assert first.gain == 192 and first.twr == pytest.approx(192/12000)
    assert first.xirr is None and first.xirr_issue
    assert first.products[0].average_target == 5000
    period = strategy_performance(journal, pool, store, END, opening_date=START)
    assert period.gain == 200 and period.twr == pytest.approx(200/12192)
    assert period.xirr == result.xirr
    saved, renamed = record_strategy(journal, pool, 'owner', pool.start)
    assert strategy_performance(saved, renamed, store, END, .25) == result
    assert not journal.strategies and bool(journal.capital_history) == dated


def test_reference_and_later_allocations_reconstruct_flows_without_dated_opening(tmp_path):
    _, journal, _ = grouped(tmp_path, capital=8000)
    item, = journal.investments
    journal = replace(journal, version=2, investments=(replace(item, allocated_capital=11000),),
                      capital_history=(CapitalAllocation('old', FIRST, '2026-01-03', 11500),
                                       CapitalAllocation('increase', FIRST, '2026-01-03', 12000, replaces='old'),
                                       CapitalAllocation('decrease', FIRST, END, 11000)))
    pool = investment_strategy(journal, FIRST)
    assert pool.start == START
    opening, changes = funding_history(journal, pool)
    assert opening == 8000 and [c.amount for c in changes] == [4000, -1000]
    store = observations([(START, 1010, None), (END, 1020, None)])
    result = strategy_performance(journal, pool, store, END)
    assert result.gain == 392
    assert result.twr == pytest.approx((8192/8000)*(12392/12192)-1)
    assert result.history[-1][1] == 11392
    ambiguous = replace(journal, capital_history=())
    assert not investment_strategy(ambiguous, FIRST).start


def test_start_fx_and_missing_first_mark_are_distinct(tmp_path):
    _, journal, _ = grouped(tmp_path, capital=12000)
    pool = investment_strategy(journal, FIRST)
    store = observations([(END, 1020, None)])
    result = strategy_performance(journal, pool, store, END)
    assert result.gain == 392 and result.history[0][1] is None
    final = Observation('final', 'fx', 'EUR', END, 1.2, 'EUR', 'USD')
    partial = ObservationStore((*store.observations, final))
    gap = strategy_performance(journal, pool, partial, END, reporting='USD')
    assert gap.twr is gap.xirr is gap.gain is None
    assert gap.issue_date == START
    initial = Observation('initial', 'fx', 'EUR', START, 1.1, 'EUR', 'USD')
    complete = ObservationStore((*partial.observations, initial))
    converted = strategy_performance(journal, pool, complete, END, reporting='USD')
    assert converted.gain == Decimal('12392')*Decimal('1.2') - 13200
    assert converted.twr == pytest.approx(12392*1.2/13200-1)
    assert converted.fx_gain == 1200


def test_supplied_later_start_and_separation_remain_close_boundaries(tmp_path):
    _, journal = pair(tmp_path)
    journal = replace(journal, version=2, capital_history=(
        CapitalAllocation('confirmed', FIRST, '2026-01-03', 10000),))
    pool = investment_strategy(journal, FIRST)
    assert pool.start == '2026-01-03' and not starts_before_trading(journal, pool)
    store = observations([('2026-01-03', 1010, None), (END, 1020, None)])
    assert strategy_performance(journal, pool, store, END).gain == 200
    combined = combine_investments(journal, POOL)
    separated = split_strategy(combined, POOL.id, '2026-01-04', {FIRST: 10000, 'second': 5000})
    single = investment_strategy(separated, FIRST)
    assert single.start == '2026-01-04' and not starts_before_trading(separated, single)


def test_close_suggestion_respects_settlements_fx_and_explicit_missing_close(tmp_path):
    _, journal, _ = grouped(tmp_path, capital=12000)
    journal = append_event(journal, Event('first', START, 'settlement', position_id='p', price=1010))
    pool = investment_strategy(journal, FIRST)
    store = observations([(END, 1020, None)])
    state = replay(journal)
    now = date(2026, 1, 7)
    assert latest_strategy_close(journal, pool, state, store, 'EUR', now) == date.fromisoformat(END)
    assert latest_strategy_close(journal, pool, state, store, 'USD', now) is None
    assert latest_strategy_close(journal, pool, state, observations([]), 'EUR', now) == date.fromisoformat(START)
    gap = strategy_performance(journal, pool, store, now.isoformat())
    assert gap.twr is gap.gain is None and gap.issue_date == now.isoformat()
    with pytest.raises(DataError):
        strategy_performance(journal, pool, store, START, opening_date=START)


def test_first_day_withdrawal_leaves_after_performance(tmp_path):
    _, journal, _ = grouped(tmp_path, capital=12000)
    item, = journal.investments
    journal = replace(journal, version=2, investments=(replace(item, allocated_capital=11000),),
                      capital_history=(CapitalAllocation('initial', FIRST, START, 12000),
                                       CapitalAllocation('reduction', FIRST, START, 11000)))
    pool = investment_strategy(journal, FIRST)
    result = strategy_performance(journal, pool, observations([(START, 1010, None)]), START)
    assert result.history[-1][1] == 11192
    assert result.gain == 192 and result.twr == pytest.approx(192/12000)


def test_corrected_first_trade_changes_automatic_date_without_mutating_the_journal(tmp_path):
    _, journal, _ = grouped(tmp_path, capital=12000)
    original = next(e for e in journal.events if e.kind == 'trade')
    revised = replace(original, id='corrected', date='2026-01-03', replaces=original.id)
    updated = append_event(journal, revised)
    assert investment_strategy(updated, FIRST).start == revised.date
    assert investment_strategy(journal, FIRST).start == START
    assert not updated.capital_history and not updated.strategies


def test_snapshot_requires_confirmation_and_preserves_partial_history(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal, save_journal
    from test_accounts_ui import launch_actual
    from test_ui import activate, by_label

    _, journal, _ = grouped(tmp_path, capital=12000)
    journal = replace(journal, events=tuple(
        replace(e, kind='snapshot') if e.kind=='trade' else e for e in journal.events))
    save_journal(tmp_path, journal, None)
    app = launch_actual(tmp_path)
    activate(app, 'Futures')
    by_label(app.get('button_group'), 'Strategy view').set_value('Performance').run()
    by_label(app.button, 'Set strategy start').click().run()
    assert not app.exception and by_label(app.date_input, 'Strategy start')
    assert load_journal(tmp_path)[0] == journal
    dated = replace(journal, version=2, capital_history=(CapitalAllocation('initial', FIRST, START, 12000),))
    pool = investment_strategy(dated, FIRST)
    assert not starts_before_trading(dated, pool)
    store = observations([(START, 1010, None), (END, 1020, None)])
    assert strategy_performance(dated, pool, store, END).gain == 200


def test_performance_defaults_to_inception_and_preserves_a_manual_close(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal, save_journal
    from portfolio_app.performance.history_observations import save_observations
    from test_accounts_ui import launch_actual
    from test_ui import activate, by_label

    _, journal, _ = grouped(tmp_path, capital=12000)
    save_journal(tmp_path, journal, None)
    store = observations([(START, 1010, None), (END, 1020, None)])
    save_observations(tmp_path, store, None)
    app = launch_actual(tmp_path)
    activate(app, 'Futures')
    by_label(app.get('button_group'), 'Strategy view').set_value('Performance').run()
    period = by_label(app.get('button_group'), 'Period')
    assert period.value == 'All' and not any(d.label == 'Closing date' for d in app.date_input)
    assert '392.00' in by_label(app.metric, 'Period gain').value
    period.set_value('Custom').run()
    assert by_label(app.toggle, 'Since first trade').value
    assert by_label(app.date_input, 'Closing date').value == date.fromisoformat(END)
    assert '392.00' in by_label(app.metric, 'Period gain').value
    by_label(app.toggle, 'Since first trade').set_value(False).run()
    assert by_label(app.date_input, 'Opening close').value == date.fromisoformat(START)
    assert '200.00' in by_label(app.metric, 'Period gain').value
    by_label(app.date_input, 'Closing date').set_value(date(2026,1,7)).run()
    assert by_label(app.metric, 'Cumulative TWR').value == 'Unavailable'
    assert by_label(app.date_input, 'Closing date').value == date(2026,1,7)
    assert load_journal(tmp_path)[0] == journal and not app.exception


def test_preset_uses_first_supported_close_while_explicit_dates_stay_exact(tmp_path):
    _, journal, _ = grouped(tmp_path, capital=12000)
    pool = investment_strategy(journal, FIRST)
    store = observations([(START, 1010, None), ('2026-02-03', 1015, None), ('2026-03-02', 1020, None)])
    result = strategy_performance(journal, pool, store, '2026-03-02', opening_date='2026-02-02',
                                  align_opening=True)
    assert result.history[0][0] == '2026-02-03'
    assert result.gain == 100
    assert result.twr == pytest.approx(100 / 12292)
    explicit = strategy_performance(journal, pool, store, '2026-03-02', opening_date='2026-02-02')
    assert explicit.twr is None and explicit.issue_date == '2026-02-02'
    assert explicit.xirr == result.xirr
