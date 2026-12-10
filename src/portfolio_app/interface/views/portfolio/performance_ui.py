"""Performance summary with explicit coverage and currency semantics."""

from portfolio_app.interface.shared.language import format_message, tr
from portfolio_app.interface.shared.number_format import return_percent
from portfolio_app.interface.shared.currency_display import money_format, money

import streamlit as st

from portfolio_app.performance.performance import summarize_performance


def render_performance_summary(performance) -> None:
    summary = summarize_performance(performance)
    if summary.covered_count:
        first, second, third = st.columns(3)
        first.metric(tr("Unrealized gain / loss"), money(summary.gain_reporting, signed=True), help=tr('Current value minus known purchase cost in the portfolio currency. Missing or incompatible costs are excluded.'))
        second.metric(tr("Return on cost"), return_percent(summary.return_pct), help=tr('Unrealized gain divided by matching known purchase cost; partial coverage remains indicated.'))
        third.metric(tr("Cost basis"), money(summary.cost_reporting), help=tr('Recorded purchase cost for holdings with known converted purchase costs.'))
        st.caption(format_message('Coverage: {coverage} eligible positions · comparable converted costs',
            coverage=summary.coverage))
    elif summary.cash_only:
        st.info(tr("N/A — cash balance. Interest and FX gains require their own records; a balance is not a purchase-based return."))
    else:
        st.info(tr("Add average buy-in prices and their currencies in Manage positions to see performance. "
                "The summary requires complete converted costs. Original purchase currencies remain available in position details."))
    if summary.estimated_count:
        st.warning(format_message('Gains include {estimated_count} positions with confirmed FX estimates.',
            estimated_count=summary.estimated_count))
    st.caption(tr("Unrealized performance · Whole portfolio · Excludes dividends and realized gains"))


def performance_column_config(*, percent: bool, grouped: bool = True) -> dict:
    return {"Performance": st.column_config.NumberColumn(
        tr("Return (%)") if percent else tr("Gain / loss") if grouped else tr("Gain / loss"),
        format=None if percent else money_format(signed=True) if grouped else "%+.2f",
        help=tr("Unrealized gain divided by matching total cost. Partial means only covered positions contribute.") if percent else
             tr("Unrealized gain on covered positions.") if grouped else tr("Amount in portfolio reporting currency.")),
        "Performance coverage": st.column_config.TextColumn(help=tr("Complete: all eligible contributions have converted costs and valuations. Cash balances without a recorded basis are outside this measure. Partial: some contributions are excluded. Unavailable: no comparable performance. Estimated: includes confirmed FX approximations."))}
