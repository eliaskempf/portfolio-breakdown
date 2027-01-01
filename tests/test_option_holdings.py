"""One strategy row, actual signed legs, and the same gain across reporting views."""
from dataclasses import replace
from datetime import date, datetime, timezone

import pandas as pd
import pytest

from test_options import DAY, CLOSE, ENTRY, EXIT, HIGH, LOW, SPREAD, account, opened, project
from portfolio_app.derivatives.option_valuation import OptionMark, strategy_results
from portfolio_app.interface.views.positions.position_list import overview_position_rows, position_rows, strategy_rows
from portfolio_app.ledger.account_journal import Journal, record_options, replay
from portfolio_app.market.prices import PriceService, UnavailableProvider
from portfolio_app.performance.gain_comparison import known_category_performance
from portfolio_app.performance.history_observations import HistoryScope, Observation, ObservationFX, ObservationStore
from portfolio_app.performance.history_scope import category_history_scope
from portfolio_app.performance.history_status import position_history_statuses
from portfolio_app.performance.history_view import full_history_summary
from portfolio_app.performance.option_performance import OptionHistory
from portfolio_app.performance.personal_performance import HistoryCalculation
from portfolio_app.portfolio.actual_portfolio import journal_positions
from portfolio_app.portfolio.allocation import Allocation, Bucket


def quotes(stamp=DAY):
    return {LOW.id: OptionMark(LOW, stamp, 55, 420, .8), HIGH.id: OptionMark(HIGH, stamp, 23, 420, .45)}


def parent(frame, percent=False):
    return next(row for row in strategy_rows(frame, position_rows(frame, percent=percent), percent=percent)
                if row.get('optionCombination'))


def test_signed_child_values_and_percent_toggle():
    frame = project(opened(), quotes())
    spread = parent(frame)
    assert spread['name'] == SPREAD.name
    assert (spread['quantity'], spread['value'], spread['exposure']) == (1, 3200, 14700)
    assert (spread['gain'], spread['gainReporting'], spread['returnPct']) == (1200, 1200, 60)
    legs = spread['products']
    assert len({spread['id'], *(leg['id'] for leg in legs)}) == 3
    assert [leg['quantity'] for leg in legs] == [1, -1]
    assert [leg['gain'] for leg in legs] == [2000, -800]
    assert [leg['value'] for leg in legs] == [5500, -2300]
    assert [leg['exposure'] for leg in legs] == [33600, -18900]
    pct = parent(frame, True)
    assert pct['gain'] == 60 and pct['products'][1]['gain'] is None
    assert pct['products'][0]['gain'] == pytest.approx(100 * 20 / 35)
    overview = next(r for r in overview_position_rows(frame, None) if r.get('optionCombination'))
    assert overview['returnPct'] == 60 and overview['gainReporting'] == 1200


def test_net_fill_needs_no_guessed_leg_costs_and_missing_quote_stays_unknown():
    net = replace(ENTRY, fills=tuple(replace(f, price=None, fee=1) for f in ENTRY.fills), net_premium=-2000)
    journal = record_options(account(), (net,), series=(LOW, HIGH), strategies=(SPREAD,))
    spread = parent(project(journal, quotes()))
    assert spread['gain'] == 1198 and spread['returnPct'] == pytest.approx(119800 / 2002)
    assert [leg['gain'] for leg in spread['products']] == [None, None]
    missing = parent(project(journal, {LOW.id: quotes()[LOW.id]}))
    assert missing['value'] is missing['gain'] is missing['returnPct'] is missing['exposure'] is None


def test_credit_and_partial_exit():
    credit = replace(ENTRY, fills=tuple(replace(f, quantity=-f.quantity) for f in ENTRY.fills))
    journal = record_options(account(), (credit,), series=(LOW, HIGH), strategies=(SPREAD,))
    spread = parent(project(journal, quotes()))
    assert spread['gain'] == -1200 and spread['returnPct'] is None
    remaining = project(opened(replace(EXIT, date='2025-01-06', fills=(EXIT.fills[1],))), quotes())
    row = next(r for r in overview_position_rows(remaining, None) if r['id'].startswith('leg:'))
    assert 'products' not in row and row['quantity'] == 1
    assert row['gainReporting'] == 1200 and row['returnPct'] == 60


CONFIG = Allocation((Bucket('opt', 'Options', target=1.),))
EMPTY = pd.DataFrame(columns=['position_id', 'id', 'name', 'instrument_type', 'reporting_currency', 'bucket_id'])


@pytest.mark.parametrize('linked', [True, False])
def test_reporting_fx_and_history_are_strategy_specific(linked):
    strategy = replace(SPREAD, account_id='broker' if linked else '', bucket_id='opt')
    journal = record_options(account() if linked else Journal(), (replace(ENTRY, account_id=strategy.account_id),),
                             series=(LOW, HIGH), strategies=(strategy,))
    store = ObservationStore((Observation('a', 'fx', 'USD', DAY, '.90', 'USD', target='EUR'),
                              Observation('b', 'fx', 'USD', CLOSE, '.99', 'USD', target='EUR'),
                              Observation('l', 'price', LOW.id, CLOSE, 55, 'USD'),
                              Observation('h', 'price', HIGH.id, CLOSE, 23, 'USD')))
    today = date.fromisoformat(CLOSE)

    def valued(evidence):
        return journal_positions(EMPTY, journal, PriceService(UnavailableProvider()), reporting_currency='EUR',
                                 now=datetime(2025, 3, 5, tzinfo=timezone.utc), option_marks=quotes(CLOSE),
                                 fx_rates={('USD','EUR'): {'rate':.99}}, historical=ObservationFX(evidence))

    frame = valued(store)
    spread = parent(frame)
    assert frame.loc[frame.instrument_type.eq('option'), 'option_opening_debit'].tolist() == [1800, 1800]
    assert spread['gain'] == pytest.approx(1368) and spread['returnPct'] == pytest.approx(76)
    assert sum(leg['gain'] for leg in spread['products']) == pytest.approx(1368)
    missing = parent(valued(ObservationStore()))
    assert missing['gain'] is missing['returnPct'] is None and missing['value'] == pytest.approx(3168)
    category = category_history_scope(journal, EMPTY, CONFIG, 'opt')
    assert category == HistoryScope(accounts=(strategy.performance_id,))
    assert category_history_scope(journal, EMPTY, CONFIG, '').accounts == (strategy.scope_id,)
    calculation = HistoryCalculation(journal, store)
    result = full_history_summary(calculation, category, today, 'EUR').all_result
    detail = OptionHistory(journal, store, strategy.id, 'EUR').report(CLOSE)
    assert result.gain == detail.period_gain == 1368
    assert result.time_weighted == detail.twr == pytest.approx(.76)
    statuses = position_history_statuses(frame[frame.instrument_type.eq('option')], journal, store, today=today)
    assert all(s.scope == category for s in statuses)
    comparison = known_category_performance(frame, EMPTY, CONFIG, journal, store, frame, 'opt', today=today)
    assert comparison.Gain.tolist() == [1368] and comparison['Return (%)'].tolist() == [76]
    if linked:
        broker = HistoryScope(accounts=('broker',))
        assert calculation.value(broker, CLOSE, 'USD').amount == 11200
        assert not calculation.flows(broker, DAY, CLOSE, 'USD')[0]


@pytest.mark.parametrize('linked', [True, False])
def test_closed_strategy_stays_in_performance_without_reappearing_in_holdings(linked):
    strategy = replace(SPREAD, account_id='broker' if linked else '', bucket_id='opt')
    events = tuple(replace(event, account_id=strategy.account_id) for event in (ENTRY, EXIT))
    journal = record_options(account() if linked else Journal(), events, series=(LOW, HIGH), strategies=(strategy,))
    frame = project(journal, {})
    assert not frame.instrument_type.eq('option').any()
    table = known_category_performance(frame, EMPTY, CONFIG, journal, ObservationStore(), frame,
                                       'opt', today=date.fromisoformat(CLOSE), target='USD')
    assert table.Category.tolist() == [SPREAD.name] and table.Gain.tolist() == [1200]
    assert table['Return (%)'].tolist() == [60]


def test_auto_name_follows_open_contracts_and_ratios():
    spread = replace(SPREAD, name='SYN 2025-12-19 · 400 call / 450 call')
    journal = record_options(account(), (ENTRY,), series=(LOW, HIGH), strategies=(spread,))
    assert 'Bull call spread' in parent(project(journal, quotes()))['name']
    exited = record_options(journal, (replace(EXIT, date='2025-01-06', fills=(EXIT.fills[1],)),))
    rows = overview_position_rows(project(exited, quotes()), None)
    row = next(r for r in rows if r['id'].startswith('leg:'))
    assert row['name'] == LOW.label


def test_two_strategies_sharing_a_broker_never_inherit_each_others_results():
    first = replace(SPREAD, bucket_id='opt')
    second = replace(SPREAD, id='other', name='Second spread')
    other_entry = replace(ENTRY, id='other-entry', strategy_id=second.id)
    journal = record_options(account(), (ENTRY, other_entry, EXIT), series=(LOW, HIGH), strategies=(first, second))
    details = strategy_results(replay(journal), CLOSE, quotes(CLOSE), strategy_id=second.id)
    assert list(details) == [second.id] and details[second.id].gain == 1200
    scope = category_history_scope(journal, EMPTY, CONFIG, 'opt')
    calc = HistoryCalculation(journal, ObservationStore())
    assert calc.event_dates(scope) == [DAY, CLOSE]
    assert full_history_summary(calc, scope, date.fromisoformat(CLOSE), 'USD').all_result.gain == 1200
    assert category_history_scope(journal, EMPTY, CONFIG, '').accounts == ('broker',)
    with_quotes = ObservationStore((Observation('l', 'price', LOW.id, CLOSE, 40, 'USD'),
                                   Observation('h', 'price', HIGH.id, CLOSE, 15, 'USD')))
    calc = HistoryCalculation(journal, with_quotes)
    assert calc.value(HistoryScope(accounts=(second.performance_id,)), CLOSE, 'USD').amount == 2500
    assert calc.value(HistoryScope(accounts=('broker',)), CLOSE, 'USD').amount == 11700


def test_strike_overlay_groups_shared_levels_and_identifies_calendar_legs():
    import plotly.graph_objects as go
    from portfolio_app.interface.views.derivatives.option_position_ui import strike_overlay

    figure = go.Figure(go.Scatter(x=[DAY, CLOSE], y=[398., 403.]))
    later = replace(LOW, expiry='2026-03-20')
    strike_overlay(figure, listing=LOW.listing, legs=[(HIGH, -1), (LOW, 2), (later, -1)])
    assert figure.data[0].name == LOW.listing
    assert list(figure.data[0].y) == [398., 403.]
    low, high = figure.layout.shapes
    assert low.y0 == low.y1 == 400 and high.y0 == high.y1 == 450
    assert 'Long call × 2' in low.name and 'Short call' in low.name
    assert '2025' in low.name and '2026' in low.name
    assert 'Short call' in high.name and low.line.dash != high.line.dash


def test_execution_rows_preserve_combined_fills_net_only_and_charges():
    from portfolio_app.interface.views.derivatives.option_detail_ui import execution_rows

    fills = tuple(replace(f, price=None, fee=1, tax=2) for f in ENTRY.fills)
    net = replace(ENTRY, fills=fills, net_premium=-2000)
    row, close = execution_rows([net, EXIT], {LOW.id: LOW, HIGH.id: HIGH}, "USD")
    assert row["editable"] and not row["removable"]
    assert row["cells"][1].count("Open") == 2 and "-1 × SYN 450" in row["cells"][1]
    assert row["cells"][2:] == ["Net premium -$2,000.00", "$2.00", "$4.00", "-$2,006.00"]
    assert close["cells"][-1] == "+$3,200.00"
