"""Read-only display of purchase batches saved by earlier versions."""
import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.language import format_message, tr
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.purchases import HISTORY_COLUMN, read_purchase_history


def render_purchase_history(row: dict) -> None:
    if not row.get(HISTORY_COLUMN):
        return
    with st.expander(tr("Saved purchase batches")):
        st.caption(tr("These are the inputs saved with earlier updates. Historical cost recalculations may overlap earlier batches; do not sum batches to reconstruct your current holding. Manual summary edits remain authoritative."))
        try:
            batches = read_purchase_history(row[HISTORY_COLUMN])
        except DataError as exc:
            st.warning(str(exc))
            return
        for number, batch in enumerate(batches, start=1):
            label = "New purchases" if batch["mode"] == "add" else "Historical cost calculation"
            st.caption(format_message('Batch {number} · {label} · {currency} · saved {saved_at}',
                number=number, label=label, currency=batch['currency'], saved_at=batch['saved_at']))
            st.dataframe(pd.DataFrame(batch["purchases"]), hide_index=True, width="stretch")
