"""Standalone option executions are external flows. No synthetic cash account."""
from dataclasses import replace
from datetime import date, datetime, timezone

import pandas as pd
import pytest

from test_options import DAY, CLOSE, LOW, HIGH, SPREAD, ENTRY, EXIT, CASH, account, trade

from portfolio_app.derivatives.option_valuation import OptionMark, strategy_results
from portfolio_app.interface.views.history.history_data_ui import scope_names
from portfolio_app.ledger.account_activity import activity_rows
from portfolio_app.ledger.account_journal import Journal, journal_from_dict, journal_to_dict, record_options, replay
from portfolio_app.ledger.option_commands import deliver
from portfolio_app.ledger.options import OptionFill
from portfolio_app.ledger.security_history import replay_securities
from portfolio_app.market.prices import PriceService, Quote
from portfolio_app.performance import personal_market
from portfolio_app.performance.gain_accounting import current_component_values
from portfolio_app.performance.history_observations import HistoryScope, Observation, ObservationStore
from portfolio_app.performance.history_scope import category_history_scope
from portfolio_app.performance.history_view import full_history_summary
from portfolio_app.performance.option_performance import OptionHistory, fund_strategy
from portfolio_app.performance.personal_performance import HistoryCalculation
from portfolio_app.performance.portfolio_snapshot import portfolio_snapshot
from portfolio_app.portfolio.actual_portfolio import journal_positions
from portfolio_app.portfolio.allocation import Allocation, Bucket
from portfolio_app.portfolio.holdings import DataError, parse_holdings

STRATEGY = replace(SPREAD, account_id='', bucket_id='opt')
SCOPE = HistoryScope(accounts=(STRATEGY.scope_id,))
HOLDINGS = 'id,name,ticker,shares,instrument_type\ninvented-stock,Invented,SYN,100,equity\n'


def standalone(*events, base=None):
    return record_options(base or Journal(), tuple(replace(e, account_id='') for e in events),
                          series=(LOW, HIGH), strategies=(STRATEGY,))


def test_unlinked_ledger_keeps_basis_and_existing_cash_separate():
    journal = standalone(ENTRY, EXIT, base=account())
    assert journal_from_dict(journal_to_dict(journal)) == journal
    state = replay(journal, as_of=DAY)
    assert [leg.cost for leg in state.options.values()] == [3500, -1500]
    assert state.cash == replay(journal).cash == {CASH: 10000}
    assert len(replay(journal).cash_movements) == 1
    assert [r['Amount'] for r in activity_rows(journal)[:2]] == ['3200.00', '-2000.00']
    with pytest.raises(DataError, match='linked'):
        fund_strategy(journal, SPREAD.id, DAY, 2000)
    with pytest.raises(DataError, match='linked'):
        replace(ENTRY, account_id='', value_date=CLOSE)
    calc = HistoryCalculation(journal, ObservationStore())
    for scope, gain in [(SCOPE, 1200), (HistoryScope(accounts=('broker',)), 0),
                        (HistoryScope(accounts=journal.performance_ids), 1200)]:
        assert full_history_summary(calc, scope, date.fromisoformat(CLOSE), 'USD').all_result.gain == gain


def test_automatic_historical_fx_for_closed_spread_without_broker(tmp_path, monkeypatch):
    journal = standalone(ENTRY, EXIT)
    assert not journal.accounts and not replay(journal).cash_movements
    config = Allocation((Bucket('opt', 'Options', target=1.),))
    holdings = pd.DataFrame(columns=['position_id', 'bucket_id'])
    for category in ('', 'opt'):
        assert category_history_scope(journal, holdings, config, category) == SCOPE
    (tmp_path / 'holdings.csv').write_text(HOLDINGS)
    calls = []

    def fx(source, target, start, end):
        calls.append((source, target, start, end))
        return [Observation('a', 'fx', source, start, '.90', source, target=target),
                Observation('b', 'fx', source, end, '.99', source, target=target)]

    monkeypatch.setattr(personal_market, 'fetch_fx', fx)
    empty = ObservationStore()
    missing = OptionHistory(journal, empty, SPREAD.id, 'EUR').report(CLOSE)
    assert missing.period_gain is missing.twr is missing.xirr is None
    assert 'Missing execution FX.' in missing.reasons
    store, errors = personal_market.download_scope_observations(tmp_path, journal, SCOPE, empty, DAY, CLOSE, 'EUR')
    assert not errors and calls == [('USD', 'EUR', DAY, CLOSE)]
    calc = HistoryCalculation(journal, store)
    result = full_history_summary(calc, SCOPE, date.fromisoformat(CLOSE), 'EUR').all_result
    strategy = OptionHistory(journal, store, SPREAD.id, 'EUR').report(CLOSE)
    assert strategy.period_gain == result.gain == 1368
    assert strategy.twr == result.time_weighted == pytest.approx(.76)
    assert strategy.xirr == result.money_weighted and strategy.xirr is not None
    snapshot = portfolio_snapshot(calc, SCOPE, CLOSE, 'EUR')
    assert snapshot.gain.amount == 1368 and snapshot.rows[0].kind == 'Option'
    assert scope_names(tmp_path, journal, SCOPE)[snapshot.rows[0].identity] == STRATEGY.name


def test_current_fx_applies_to_signed_premiums_and_delta_without_broker():
    now = datetime(2025, 1, 3, 18, tzinfo=timezone.utc)
    calls = []

    class Rates:
        def fx(self, currency):
            calls.append(currency)
            return Quote(.95, 'EUR', now)

    journal = standalone(ENTRY)
    marks = {LOW.id: OptionMark(LOW, DAY, 55, 420, '.80'), HIGH.id: OptionMark(HIGH, DAY, 23, 420, '.45')}
    empty = pd.DataFrame(columns=['position_id', 'id', 'name', 'instrument_type', 'reporting_currency'])
    valued = journal_positions(empty, journal, PriceService(Rates(), now=lambda: now), reporting_currency='EUR',
                               now=now, option_marks=marks)
    assert calls == ['USD'] and len(valued) == 2
    assert valued.current_value_reporting.sum() == pytest.approx(3200 * .95)
    assert valued.delta_exposure_reporting.sum() == pytest.approx(35 * 420 * .95)
    assert current_component_values(valued, journal)['account:' + STRATEGY.scope_id] == 3040


def test_unlinked_short_charges_do_not_create_return_capital():
    entry = trade('enter', OptionFill(LOW.id, -1, 5, 'open', fee=2))
    exit_trade = trade('exit', OptionFill(LOW.id, 1, 3, 'close', tax=1), date=CLOSE)
    journal = standalone(entry, exit_trade)
    result = OptionHistory(journal, ObservationStore(), SPREAD.id, 'USD').report(CLOSE)
    assert result.period_gain == 197 and result.twr is result.xirr is None
    assert not replay(journal).pending
    assert 'net credit' in result.reasons[0]
    calc = HistoryCalculation(journal, ObservationStore())
    portfolio = full_history_summary(calc, SCOPE, date.fromisoformat(CLOSE), 'USD').all_result
    assert portfolio.gain == 197 and portfolio.money_weighted is portfolio.time_weighted is None


def test_unlinked_exercise_transfers_shares_without_cash():
    holdings = parse_holdings(HOLDINGS)
    pid = holdings.iloc[0].position_id
    journal = standalone(trade('enter', OptionFill(LOW.id, 1, 2, 'open')))
    saved = deliver(journal, SPREAD.id, LOW.id, 1, CLOSE, 405, holdings=holdings,
                    position_id=pid, opening_date=DAY, notice_date='2025-03-08')
    state = replay(journal_from_dict(journal_to_dict(saved)))
    assert not state.cash and not state.pending
    assert replay_securities(saved.securities).positions[pid].quantity == 200
    assert strategy_results(state, CLOSE)[SPREAD.id].realized == 300


def test_net_debit_and_exit_with_fees_need_no_per_leg_basis_or_closes():
    entry = replace(ENTRY, fills=tuple(replace(f, price=None, fee=1) for f in ENTRY.fills), net_premium=-2000)
    exit_trade = replace(EXIT, fills=tuple(replace(f, price=None) for f in EXIT.fills), net_premium=3200)
    journal = standalone(entry, exit_trade)
    result = OptionHistory(journal, ObservationStore(), SPREAD.id, 'USD').report(CLOSE)
    assert result.period_gain == 1198 and result.twr == pytest.approx(1198 / 2002)
    assert replay(journal).option_cash[SPREAD.id].opening_debit == 2002


def test_prior_fx_close_is_not_execution_evidence():
    weekend = replace(ENTRY, date='2025-01-04')
    journal = standalone(weekend, EXIT)
    fx = ObservationStore((Observation('a', 'fx', 'USD', DAY, '.90', 'USD', target='EUR'),
                           Observation('b', 'fx', 'USD', CLOSE, '.99', 'USD', target='EUR')))
    strategy = OptionHistory(journal, fx, SPREAD.id, 'EUR').report(CLOSE)
    assert strategy.period_gain is None and 'Missing execution FX.' in strategy.reasons
    calc = HistoryCalculation(journal, fx)
    assert full_history_summary(calc, SCOPE, date.fromisoformat(CLOSE), 'EUR').all_result.gain is None
