"""One option position in the standard position dialog."""

from datetime import date
from functools import partial
from html import escape

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from portfolio_app.interface.shared.charts import PALETTE
from portfolio_app.interface.shared.command_menu import command_menu
from portfolio_app.interface.shared.currency_display import money, reporting_currency
from portfolio_app.interface.shared.input_cache import observation_snapshot
from portfolio_app.interface.shared.language import display_date, option_labels, tr
from portfolio_app.interface.shared.number_format import return_metric
from portfolio_app.interface.views.derivatives.option_analysis_ui import (
    legs_table,
    strategy_greeks,
    strategy_payoff,
    transactions,
)
from portfolio_app.interface.views.history.market_history_ui import (
    render_market_history,
)
from portfolio_app.interface.views.positions.position_detail import (
    _position_view_guard,
    position_header,
    position_tabs,
)
from portfolio_app.ledger.account_journal import OptionEvent, effective_events
from portfolio_app.performance.history_observations import index_observations
from portfolio_app.performance.history_view import PERIODS, period_start
from portfolio_app.performance.option_performance import OptionHistory
from portfolio_app.performance.position_summary import position_metrics


def _summary(valued, strategy, result):
    # Match the positions table, including trade-date FX and unallocated net fills.
    # A closed strategy (Performance shortcut) has no current holdings row.
    legs = None
    if valued is not None and "option_gain" in valued:
        legs = valued.loc[valued.strategy_id.eq(strategy.id) & valued.instrument_type.eq("option")]
    if legs is not None and not legs.empty and len(legs) == legs.option_leg_count.iloc[0]:
        info = legs.iloc[0]
        currency = reporting_currency()
        value = legs.current_value_reporting.sum(min_count=len(legs))
        gain, debit, pct = info.option_gain, info.option_opening_debit, info.option_return
    else:
        currency, value, gain = result.currency, result.value, result.gain
        debit = result.initial_debit
        pct = None if result.return_on_debit is None else 100 * result.return_on_debit
    with st.container(key="position_summary"):
        _, second, third = position_metrics(
            value,
            gain,
            currency=currency,
            help=tr("Strategy gain includes all trades and charges. Return uses the opening debit."),
        )
        second.metric(tr("Opening debit"), money(debit, currency=currency))
        third.metric(tr("Return on opening debit"), return_metric(pct))
    return currency


def strike_overlay(figure, *, listing, legs):
    """Keep a single line per strike even when multiple expiries share it."""
    mixed = len({c.expiry for c, _ in legs}) > 1
    levels = {}
    for contract, quantity in legs:
        side = tr("Long") if quantity > 0 else tr("Short")
        right = tr("Call") if contract.right == "call" else tr("Put")
        label = f"{side} {right.lower()}"
        if abs(quantity) > 1:
            label += f" × {abs(quantity)}"
        if mixed:
            label += " · " + display_date(date.fromisoformat(contract.expiry))
        levels.setdefault(contract.strike, []).append(label)
    figure.data[0].name = escape(listing)
    figure.update_layout(showlegend=True, legend=dict(orientation="h", yanchor="top", y=-0.14, x=0))
    for i, (strike, labels) in enumerate(sorted(levels.items())):
        number = f"{strike.normalize():f}"
        figure.add_hline(
            y=float(strike),
            name=f"{number} · {' / '.join(labels)}",
            showlegend=True,
            line=dict(color=PALETTE[1 + i % (len(PALETTE) - 1)], dash="dash" if i % 2 else "dot", width=1.8),
            layer="below",
        )


def _history(directory, journal, strategy, result, marks, currency, key, *, online):
    groups = {}
    if online:
        for leg in result.legs:
            contract = leg.balance.contract
            if leg.balance.quantity:
                groups.setdefault(contract.listing, []).append((contract, leg.balance.quantity))

    controls = st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center")
    listed = [(c, n) for legs in groups.values() for c, n in legs if c.provider_symbol]
    if groups:
        modes = ["Holdings", "Price", "Underlying"] if listed else ["Holdings", "Underlying"]
        mode_key = key + "mode"
        if mode_key not in st.session_state:
            closes = index_observations(observation_snapshot(directory)[0]).price_dates
            today = date.today().isoformat()
            # A daily chart needs evidence after the opening trade and before today.
            dated = all(
                any(leg.balance.lots[0].date <= day < today for day in closes.get(leg.balance.contract.id, ()))
                for leg in result.legs
                if leg.balance.quantity
            )
            st.session_state[mode_key] = "Holdings" if dated else "Underlying"
        mode = controls.segmented_control(
            tr("History type"),
            modes,
            format_func=option_labels(),
            required=True,
            key=mode_key,
            label_visibility="collapsed",
        )
    else:
        mode = "Holdings"
    controls.button(
        tr("Performance details"),
        key=key + "more",
        on_click=st.session_state.__setitem__,
        args=(key + "action", "Performance"),
    )
    if mode == "Price":
        from portfolio_app.derivatives.option_price_history import OptionPriceHistory
        from portfolio_app.market.market_data import history_for

        choices = {c.id: c.label for c, _ in listed}
        if (
            len(listed) > 1
            and len(listed) == sum(map(len, groups.values()))
            and len({c.multiplier for c, _ in listed}) == 1
        ):
            choices = {"": tr("Strategy"), **choices}
        selected = (
            next(iter(choices))
            if len(choices) == 1
            else st.selectbox(tr("Contract"), list(choices), format_func=choices.get, key=key + "price_leg")
        )
        legs = tuple((c, 1) for c, _ in listed if c.id == selected) if selected else tuple(listed)
        active = _position_view_guard(strategy.performance_id, include_view=False)
        render_market_history(
            strategy.id,
            directory,
            key=key + "price_",
            compact=True,
            heading="",
            expected_currency=strategy.currency,
            native_only=True,
            service=OptionPriceHistory(history_for(directory), legs),
            overlay=lambda fig: fig.update_traces(mode="lines+markers", marker_size=4),
            is_active=lambda: active() and st.session_state.get(mode_key) == "Price",
        )
        if not selected:
            st.caption(
                tr(
                    "Premium per unit at the current leg ratio. Only dates with a close for every leg are shown."
                )
            )
    elif mode == "Underlying":
        listing = (
            next(iter(groups))
            if len(groups) == 1
            else st.selectbox(tr("Underlying"), list(groups), key=key + "listing")
        )
        active = _position_view_guard(strategy.performance_id, include_view=False)
        render_market_history(
            listing,
            directory,
            key=key + "underlying_" + listing,
            compact=True,
            heading="",
            expected_currency=strategy.currency,
            native_only=True,
            is_active=lambda: active() and st.session_state.get(mode_key) == "Underlying",
            overlay=partial(strike_overlay, listing=listing, legs=groups[listing]),
        )
    else:
        _holdings(directory, journal, strategy, marks, currency, key)


def _holdings(directory, journal, strategy, marks, currency, key):
    from portfolio_app.interface.views.history.history_ui import (
        prepared_history_calculation,
    )

    today = date.today()
    store, revision = observation_snapshot(directory)
    calculation = prepared_history_calculation(directory, journal, store, revision, target=currency)
    history = OptionHistory(journal, store, strategy.id, currency, current=marks, calculation=calculation)
    first = date.fromisoformat(history.start)
    if first >= today:
        st.caption(tr("A history chart needs at least two dated position values."))
        return
    period = (
        st.segmented_control(
            tr("Period"), PERIODS, default="1Y", required=True, key=key + "period", label_visibility="collapsed"
        )
        or "1Y"
    )
    start = period_start(period, today, first)
    report = history.report(today.isoformat(), start.isoformat())
    points = report.points
    if sum(p.mark is not None for p in points) < 2:
        st.caption(tr("A history chart needs at least two dated position values."))
        return
    plot = go.Figure(
        go.Scatter(
            x=[p.day for p in points],
            y=[float(p.mark) if p.mark is not None else None for p in points],
            mode="lines+markers",
            marker_size=3,
            connectgaps=False,
        )
    )
    plot.update_layout(height=280, margin=dict(t=10, b=10), yaxis_title=f"{tr('Position value')} · {currency}")
    st.plotly_chart(plot, width="stretch")
    if any(p.mark is None for p in points):
        st.caption(tr("Gaps indicate missing prices or exchange rates."))


def position_view(directory, title, strategy, result, valued, journal, marks, quotes, views, key, *, online):
    """Render one read-only view or dispatch the chosen command to the strategy editor."""
    if request := st.session_state.pop("position_edit_option_request", None):
        action, period = request
        st.session_state[key + "action"] = None if action == "History" else action
        st.session_state.pop(key + "tab", None)
        if action == "Performance" and period:
            st.session_state.option_requested_dates = period
    actions = position_header(title)
    current = st.session_state.get(key + "action")
    if current in views:
        actions.button(
            tr("Back"),
            icon=":material/arrow_back:",
            key=key + "back",
            on_click=st.session_state.pop,
            args=(key + "action", None),
        )
        st.subheader(views[current])
        return current

    with actions, command_menu(tr("Edit position"), icon=":material/edit:", key="option_position_actions"):
        for action, label in views.items():
            if action not in ("Analysis", "Performance", "Evidence"):
                st.button(
                    label,
                    width="stretch",
                    key=key + "choose_" + action,
                    on_click=st.session_state.__setitem__,
                    args=(key + "action", action),
                )

        st.divider()
        st.button(
            views["Evidence"],
            width="stretch",
            key=key + "choose_Evidence",
            on_click=st.session_state.__setitem__,
            args=(key + "action", "Evidence"),
        )
    view = position_tabs(key + "tab")
    currency = _summary(valued, strategy, result)
    if view == "History":
        _history(directory, journal, strategy, result, marks, currency, key, online=online)
    elif view == "Key metrics":
        if not any(x.balance.quantity for x in result.legs):
            st.caption(tr("Closed"))
            return
        mode = st.segmented_control(
            tr("Key metrics"),
            ["Expiration payoff", "Greeks"],
            format_func=option_labels(),
            default="Expiration payoff",
            required=True,
            key=key + "metric",
            label_visibility="collapsed",
        )
        if mode == "Greeks":
            strategy_greeks(result, quotes)
        else:
            st.caption(result.currency)
            strategy_payoff(result)
    elif view == "Transactions":
        events = (
            e for e in effective_events(journal) if isinstance(e, OptionEvent) and e.strategy_id == strategy.id
        )
        transactions(journal, strategy, events)
    else:
        account = next((a.name for a in journal.accounts if a.id == strategy.account_id), tr("Not tracked"))
        st.caption(f"{tr('Cash account')} · {account} · {result.currency}")
        legs_table(result)
        st.table(
            pd.DataFrame(
                [
                    {
                        tr(label): money(value, currency=result.currency)
                        for label, value in (
                            ("Realized", result.realized),
                            ("Unrealized", result.unrealized),
                            ("Fees", result.fees),
                            ("Taxes", result.taxes),
                        )
                    }
                ]
            ),
            hide_index=True,
        )
