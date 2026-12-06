"""Shared wording and columns for allocation targets."""

from portfolio_app.interface.shared.language import tr
import streamlit as st


def target_column_config() -> dict:
    return {
        "Current portfolio %": st.column_config.NumberColumn(tr("Current (% of portfolio)"), help=tr('Current value as a percentage of total portfolio value.'), format="%.2f %%"),
        "Target portfolio %": st.column_config.NumberColumn(tr("Target (% of portfolio)"), help=tr('Desired value as a percentage of the whole portfolio.'), format="%.2f %%"),
        "Gap (pp)": st.column_config.NumberColumn(tr("Current − target (pp)"), format=None,
                                                 help=tr("Positive means above target; negative means below. Both use the whole portfolio.")),
        "Known target portfolio %": st.column_config.NumberColumn(tr("Known target subtotal (%)"), help=tr('Sum of entered targets; blank targets are not inferred.'), format="%.2f %%"),
    }


def target_caption(*, valuation_complete: bool) -> None:
    if not valuation_complete:
        st.caption(tr("Missing prices: whole-portfolio current percentages and gaps are unavailable."))
