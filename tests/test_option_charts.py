"""Synthetic strategy charts, independent of broker cash and historical price feeds."""
from dataclasses import replace
from decimal import Decimal

import plotly.graph_objects as go
import pytest

from test_options import CLOSE, DAY, ENTRY, EXIT, HIGH, LOW, SPREAD, account, opened, trade
from portfolio_app.interface.views.derivatives.option_charts import (
    add_trade_markers, holdings_figure, transaction_labels,
)
from portfolio_app.interface.views.derivatives.option_position_ui import _has_history
from portfolio_app.ledger.account_journal import record_options
from portfolio_app.ledger.options import OptionFill
from portfolio_app.performance.history_observations import Observation, ObservationStore
from portfolio_app.performance.option_performance import OptionHistory, fund_strategy
from portfolio_app.workspace.display_preferences import (
    FILE, load_preferences, save_option_chart, save_overview_view,
)


def test_roll_and_partial_close_follow_actual_cash_and_signed_positions(monkeypatch):
    later = replace(LOW, expiry='2026-03-20')
    roll = trade('roll', OptionFill(LOW.id, -1, 41, 'close', fee=1),
                 OptionFill(later.id, 1, 45, 'open', tax=2), date='2025-01-06')
    partial = trade('buyback', OptionFill(HIGH.id, 1, 12, 'close'), date='2025-01-07')
    journal = record_options(account(), (ENTRY, roll, partial), series=(LOW, HIGH, later), strategies=(SPREAD,))
    store = ObservationStore((
        Observation('l', 'price', LOW.id, DAY, 35, 'USD'),
        Observation('h', 'price', HIGH.id, DAY, 15, 'USD'),
        Observation('new', 'price', later.id, roll.date, 46, 'USD'),
        Observation('short', 'price', HIGH.id, roll.date, 13, 'USD'),
        Observation('last', 'price', later.id, partial.date, 47, 'USD'),
    ))
    def unused(*args):
        pytest.fail('A position value chart must not solve annualized returns')
    monkeypatch.setattr('portfolio_app.performance.option_performance.solve_xirr', unused)
    points = OptionHistory(journal, store, SPREAD.id, 'USD').position_points(partial.date)
    assert _has_history(points) and not _has_history(points[:1])
    assert (points[0].invested, points[0].mark) == (2000, 2000)
    assert (points[-2].invested, points[-2].mark, points[-2].contribution) == (2403, 3300, 897)
    assert (points[-1].invested, points[-1].mark, points[-1].contribution) == (3603, 4700, 1097)
    value, capital = holdings_figure(points, 'USD').data
    assert value.customdata[-1] == '+$1,097.00' and 'Gain' in value.hovertemplate
    assert capital.line.shape == 'hv' and capital.y[-2:] == (2403, 3603)
    sliced = OptionHistory(journal, store, SPREAD.id, 'USD').position_points(partial.date, roll.date)
    assert sliced == points[-2:]


def test_funding_does_not_change_position_outlay_and_missing_prices_stay_missing():
    journal = fund_strategy(opened(EXIT), SPREAD.id, DAY, 3000)
    store = ObservationStore((
        Observation('entry', 'fx', 'USD', DAY, '.90', 'USD', target='EUR'),
        Observation('exit', 'fx', 'USD', CLOSE, '.99', 'USD', target='EUR'),
    ))
    points = OptionHistory(journal, store, SPREAD.id, 'EUR').position_points(CLOSE)
    assert points[0].invested == Decimal('1800') and points[0].mark is None
    assert points[-1].invested == -1368 and points[-1].contribution == 1368
    value, capital = holdings_figure(points, 'EUR').data
    assert value.y[0] is None and not value.connectgaps and capital.y[0] == 1800
    assert value.customdata[-1] == '+€1,368.00'
    missing = OptionHistory(journal, ObservationStore(), SPREAD.id, 'EUR').position_points(CLOSE)
    assert missing[-1].invested is None and missing[-1].contribution is None


def test_transaction_markers_do_not_assign_share_prices_or_move_dates():
    labels = transaction_labels(opened(EXIT), SPREAD.id, LOW.listing)
    assert list(labels) == [DAY, CLOSE] and '+1 × 400' in labels[DAY] and '-1 × 450' in labels[DAY]
    assert not transaction_labels(opened(), 'other', LOW.listing)
    figure = go.Figure(go.Scatter(x=['2025-02-01', '2025-03-04'], y=[410, 430]))
    add_trade_markers(figure, labels)
    price, trades = figure.data
    assert list(price.y) == [410, 430] and list(trades.x) == [CLOSE]
    assert trades.yaxis == 'y2' and '%{y' not in trades.hovertemplate


def test_chart_preferences_persist_separately_and_preserve_other_settings(tmp_path):
    save_option_chart(tmp_path, 'one', 'Premium')
    save_overview_view(tmp_path, 'Analytics')
    save_option_chart(tmp_path, 'two', 'Payoff')
    save_option_chart(tmp_path, 'one', 'Underlying')
    saved = load_preferences(tmp_path)
    assert saved.overview_view == 'Analytics'
    assert saved.option_charts == {'one': 'Underlying', 'two': 'Payoff'}
    assert not load_preferences(tmp_path / 'other').option_charts
    stamp = (tmp_path / FILE).stat().st_mtime_ns
    save_option_chart(tmp_path, 'one', 'Underlying')
    assert (tmp_path / FILE).stat().st_mtime_ns == stamp


def test_two_dated_marks_default_to_holdings_and_saved_payoff_survives_reload(tmp_path, monkeypatch):
    import json
    from datetime import date, timedelta
    from streamlit.testing.v1 import AppTest
    from portfolio_app.performance.history_observations import save_observations

    from portfolio_app.market import market_data
    from portfolio_app.market.history import HistoryResult

    class NoPriorCloses:
        def snapshot(self, symbol, period):
            return HistoryResult(), False

    monkeypatch.setattr(market_data, "history_for", lambda directory: NoPriorCloses())
    today = date.today()
    first = (today - timedelta(days=4)).isoformat()
    second = (today - timedelta(days=3)).isoformat()
    call = replace(LOW, expiry=(today + timedelta(days=90)).isoformat(), provider_symbol="SYNTEST")
    entry = trade("synthetic-buy", OptionFill(call.id, 1, 25, "open"), date=first)
    journal = record_options(account(), (entry,), series=(call,), strategies=(SPREAD,))
    save_observations(tmp_path, ObservationStore((
        Observation("first", "price", call.id, first, 25, "USD"),
        Observation("second", "price", call.id, second, 30, "USD"),
    )), None)
    script = """
import streamlit as st
from datetime import date
from portfolio_app.derivatives.option_valuation import strategy_results
from portfolio_app.interface.views.derivatives.option_position_ui import _charts
from portfolio_app.ledger.account_journal import replay
journal = st.session_state.journal
strategy = journal.option_strategies[0]
result = strategy_results(replay(journal), date.today().isoformat())[strategy.id]
_charts(st.session_state.root, journal, strategy, result, {}, "USD", "synthetic_", online=True)
"""
    def launch():
        app = AppTest.from_string(script, default_timeout=10)
        app.session_state.journal = journal
        app.session_state.root = tmp_path
        return app.run()

    app = launch()
    assert not app.exception
    control = app.get("button_group")[0]
    assert control.value == "Holdings" and not load_preferences(tmp_path).option_charts
    plot = json.loads(app.get("plotly_chart")[0].proto.spec)
    assert [trace["name"] for trace in plot["data"]] == ["Position value", "Invested capital"]
    assert plot["data"][0]["customdata"][1] == "+$500.00"
    control.set_value("Payoff").run()
    assert not app.exception
    assert launch().get("button_group")[0].value == "Payoff"


def test_single_day_snapshot_uses_current_reporting_values_only_today():
    from datetime import date
    from portfolio_app.interface.views.derivatives.option_position_ui import _current_endpoint

    point = OptionHistory(opened(), ObservationStore(), SPREAD.id, "EUR").position_points(DAY)[0]
    assert _current_endpoint([point], (950, 50)) == [point]
    today = replace(point, day=date.today().isoformat())
    current = _current_endpoint([today], (950, 50))
    from portfolio_app.market.history import HistoryResult
    comparison = HistoryResult((DAY,), (800,), "EUR", "fresh")
    chart = holdings_figure(current, "EUR", entry=today.day, comparison=comparison)
    value, cost, prior = chart.data
    assert prior.line.dash == "dash" and prior.y == (800,)
    assert prior.customdata is None and "Gain" not in prior.hovertemplate
    assert chart.layout.shapes[0].x0 == today.day == chart.layout.annotations[0].x
    assert cost.type == value.type == "scatter" and cost.x == value.x == (today.day,)
    assert cost.y == (900,) and value.y == (950,)
    assert current[0].contribution == 50 and today.mark is None
    # A missing execution rate never becomes zero cost.
    missing = _current_endpoint([today], (-180, float("nan")))
    assert missing[0].invested is None and missing[0].contribution is None
    assert holdings_figure(missing, "EUR").data[1].y == (None,)
    assert holdings_figure(missing, "EUR").data[0].y == (-180,)


def test_one_mark_across_multiple_dates_keeps_capital_history_and_gaps():
    points = OptionHistory(opened(), ObservationStore(), SPREAD.id, "USD").position_points("2025-01-05")
    points[-1] = replace(points[-1], mark=Decimal(2300), contribution=Decimal(300))
    value, capital = holdings_figure(points, "USD").data
    assert value.y == (None, None, 2300) and not value.connectgaps
    assert capital.y == (2000, 2000, 2000)
