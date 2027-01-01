"""One option position in the standard position dialog."""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from functools import partial
from html import escape

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.charts import PALETTE, chart_config
from portfolio_app.interface.shared.command_menu import command_menu
from portfolio_app.interface.shared.currency_display import money, reporting_currency
from portfolio_app.interface.shared.input_cache import observation_snapshot
from portfolio_app.interface.shared.language import display_date, option_labels, tr
from portfolio_app.interface.shared.number_format import return_metric
from portfolio_app.interface.views.derivatives.option_analysis_ui import (
    legs_table,
    strategy_payoff,
)
from portfolio_app.interface.views.derivatives.option_charts import (
    add_trade_markers,
    holdings_figure,
    transaction_labels,
)
from portfolio_app.interface.views.history.market_history_ui import (
    render_market_history,
)
from portfolio_app.interface.views.positions.position_detail import (
    _position_view_guard,
    position_header,
    position_tabs,
)
from portfolio_app.interface.views.derivatives.option_detail_ui import strategy_greeks, strategy_transactions
from portfolio_app.performance.history_view import PERIODS, period_start
from portfolio_app.performance.option_performance import OptionHistory
from portfolio_app.performance.position_summary import position_metrics
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.display_preferences import (
    load_preferences,
    save_option_chart,
)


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
    return currency, value, gain


def strike_overlay(figure, *, listing, legs, trades=None):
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
    add_trade_markers(figure, trades)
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


def _remember_chart(directory, strategy_id, mode_key, modes):
    selected = st.session_state.get(mode_key)
    if selected in modes:
        try:
            save_option_chart(directory, strategy_id, selected)
        except (DataError, OSError) as exc:
            st.warning(tr(str(exc)))


def _position_points(directory, journal, strategy, marks, currency, period, current):
    from portfolio_app.interface.views.history.history_ui import (
        prepared_history_calculation,
    )

    today = date.today()
    store, revision = observation_snapshot(directory)
    calculation = prepared_history_calculation(directory, journal, store, revision, target=currency)
    history = OptionHistory(journal, store, strategy.id, currency, current=marks, calculation=calculation)
    opening = history.events[0]
    legs = tuple((history.series[f.contract_id], f.quantity) for f in opening.fills)
    start = period_start(period, today, date.min).isoformat()
    points = history.position_points(today.isoformat(), start)
    return _current_endpoint(points, current), opening.date, legs, start


def _has_history(points):
    return sum(point.mark is not None for point in points) >= 2


def _current_endpoint(points, current):
    """Today can have live FX and trade-date rates before the history store does."""
    if not points or current is None or points[-1].day != date.today().isoformat():
        return points
    value, gain = current
    if pd.isna(value):
        return points
    last = points[-1]
    value = Decimal(str(value))
    invested = value - Decimal(str(gain)) if pd.notna(gain) else last.invested
    contribution = value - invested if invested is not None else None
    return [*points[:-1], replace(last, mark=value, invested=invested, contribution=contribution)]


def _charts(directory, journal, strategy, result, marks, currency, key, *, online, current=None):
    groups = {}
    open_legs = [leg for leg in result.legs if leg.balance.quantity]
    if online:
        for leg in open_legs:
            contract = leg.balance.contract
            groups.setdefault(contract.listing, []).append((contract, leg.balance.quantity))
    listed = [(c, n) for legs in groups.values() for c, n in legs if c.provider_symbol]
    modes = ["Holdings"]
    if listed:
        modes.append("Premium")
    if groups:
        modes.append("Underlying")
    if open_legs:
        modes.append("Payoff")

    mode_key = key + "mode"
    prepared = None
    if st.session_state.get(mode_key) not in modes:
        try:
            saved = load_preferences(directory).option_charts.get(strategy.id)
        except (DataError, OSError) as exc:
            st.warning(tr(str(exc)))
            saved = None
        if saved in modes:
            initial = saved
        elif groups:
            prepared = _position_points(directory, journal, strategy, marks, currency, "1Y", current)
            initial = "Holdings" if _has_history(prepared[0]) else "Underlying"
        else:
            initial = "Holdings"
        st.session_state[mode_key] = initial

    controls = st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center")
    mode = controls.segmented_control(
        tr("Chart"),
        modes,
        format_func=option_labels(),
        required=True,
        key=mode_key,
        on_change=_remember_chart,
        args=(directory, strategy.id, mode_key, modes),
        label_visibility="collapsed",
    )
    controls.button(
        tr("Performance details"),
        key=key + "more",
        on_click=st.session_state.__setitem__,
        args=(key + "action", "Performance"),
    )
    if mode == "Payoff":
        strategy_payoff(result)
    elif mode == "Premium":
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
            is_active=lambda: active() and st.session_state.get(mode_key) == "Premium",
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
            overlay=partial(
                strike_overlay,
                listing=listing,
                legs=groups[listing],
                trades=transaction_labels(journal, strategy.id, listing),
            ),
        )
    else:
        period = st.segmented_control(
            tr("Period"), PERIODS, default="1Y", required=True,
            key=key + "period", label_visibility="collapsed",
        )
        if prepared is None or period != "1Y":
            prepared = _position_points(directory, journal, strategy, marks, currency, period, current)
        points, entry, opening, start = prepared
        if online and start < entry and all(c.provider_symbol for c, _ in opening):
            _holdings_with_comparison(directory, strategy, key, points, currency, period, opening, start, entry)
        else:
            _show_holdings(points, currency, entry)


def _show_holdings(points, currency, entry, comparison=None):
    if not any(p.mark is not None or p.invested is not None for p in points) and not (
        comparison and comparison.prices
    ):
        st.caption(tr("No position values or invested capital available for this period."))
        return
    figure = holdings_figure(points, currency, entry=entry, comparison=comparison)
    st.plotly_chart(figure, width="stretch", config=chart_config())
    if any(p.mark is None or p.invested is None for p in points):
        st.caption(tr("Gaps indicate missing prices or exchange rates."))


def _holdings_with_comparison(directory, strategy, key, points, currency, period, opening, start, entry):
    from portfolio_app.derivatives.option_price_history import before_entry
    from portfolio_app.interface.shared.background_ui import status_fragment
    from portfolio_app.market.market_data import history_for

    active = _position_view_guard(strategy.performance_id, include_view=False)
    service = history_for(directory)

    # A background update only redraws the plot. Never replay the ledger while polling quotes.
    @status_fragment()
    def draw(poll):
        if (not active() or st.session_state.get(key + "tab", "Charts") != "Charts"
                or st.session_state.get(key + "mode") != "Holdings"
                or st.session_state.get(key + "period") != period):
            return
        comparison, pending = before_entry(service, opening, currency, period, start, entry)
        _show_holdings(points, currency, entry, comparison)
        if pending:
            st.caption(tr("Loading market prices…"))
            poll(1)
        elif not comparison.prices:
            st.caption(tr("No matching contract closes and exchange rates before entry in this period."))
        elif comparison.status == "stale":
            st.caption(tr("Showing saved contract prices."))
        elif comparison.note:
            st.caption(tr("Dates without historical FX are omitted."))

    draw()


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
    st.session_state.pop(key + "execution", None)
    if st.session_state.pop(key + "from_transactions", False):
        st.session_state[key + "tab"] = "Transactions"
    view = position_tabs(key + "tab", first="Charts")
    currency, value, gain = _summary(valued, strategy, result)
    if view == "Charts":
        _charts(directory, journal, strategy, result, marks, currency, key, online=online, current=(value, gain))
    elif view == "Key metrics":
        if not any(x.balance.quantity for x in result.legs):
            st.caption(tr("Closed"))
            return
        strategy_greeks(result, quotes)
    elif view == "Transactions":
        strategy_transactions(journal, strategy, views, key)
    else:
        account = next((a.name for a in journal.accounts if a.id == strategy.account_id), tr("Not tracked"))
        st.caption(f"{tr('Cash account')} · {account} · {result.currency}")
        legs_table(result, quotes)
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
