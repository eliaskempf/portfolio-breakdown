"""Retrieve prices into a draft, then explicitly review and post daily settlements."""
from portfolio_app.interface.shared.language import tr
from datetime import date, timedelta

import pandas as pd
import streamlit as st

from portfolio_app.ledger import account_journal as ledger
from portfolio_app.interface.views.derivatives.accounts_ui import _save_review
from portfolio_app.derivatives.settlement_collection import fetch_archived
from portfolio_app.derivatives.settlement_archive import SettlementArchive
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.derivatives.investment_history import settlement_history
from portfolio_app.derivatives.settlement_backfill import propose_settlements, retrieve_settlements


def render_settlement_backfill(directory, journal, revision, members, *, key):
    state = ledger.replay(journal)
    st.markdown(tr('**Retrieve daily settlements**'))
    identity = st.selectbox(tr('Contract'), members,
        format_func=lambda pid: f'{state.positions[pid].contract.product} · {state.positions[pid].contract.expiry}',
        key=key+'contract')
    key += identity+'_'
    events = [e for e in ledger.effective_events(journal) if e.position_id == identity
              and e.kind in {'trade', 'snapshot', 'settlement', 'final_settlement'}]
    yesterday = date.today()-timedelta(days=1)
    first = min((date.fromisoformat(e.date)+timedelta(days=e.kind == 'snapshot') for e in events), default=yesterday)
    left, right = st.columns(2)
    start = left.date_input(tr('From'), value=min(yesterday, max(first, yesterday-timedelta(days=6))),
        max_value=yesterday, key=key+'from')
    end = right.date_input(tr('Through'), value=yesterday, max_value=yesterday, key=key+'through')
    context = (revision, start.isoformat(), end.isoformat(), SettlementArchive(directory).revision())
    if st.button(tr('Retrieve settlements'), icon=':material/download:', key=key+'fetch',
                 help=tr('Free exact-contract daily prices, up to 31 calendar days. Eligible settlements update automatically; missing dates remain visible.')):
        try:
            def fetch(contract, day):
                return fetch_archived(directory,contract,day)
            with st.spinner(tr('Retrieving exact-contract settlements…')):
                days = retrieve_settlements(journal, identity, start.isoformat(), end.isoformat(), fetch=fetch)
            context = (revision, start.isoformat(), end.isoformat(), SettlementArchive(directory).revision())
            st.session_state[key+'download'] = (context, days)
        except (DataError, OSError, ValueError) as exc:
            st.error(str(exc))
    downloaded = st.session_state.get(key+'download')
    if downloaded is None or downloaded[0] != context:
        return
    days = downloaded[1]
    if not days:
        st.info(tr('No weekdays in this range.'))
        return
    st.dataframe(pd.DataFrame([{'Date': day.date, 'Settlement price': str(day.observation.price) if day.observation else '',
        'Status': day.status} for day in days]), hide_index=True, width='stretch')
    with st.expander(tr('Sources & missing dates')):
        st.dataframe(pd.DataFrame([{'Date': day.date,
            'Source / detail': day.observation.source if day.observation else day.message or day.status}
            for day in days]), hide_index=True, width='stretch')
    observations = [day.observation for day in days if day.observation]
    if not observations:
        return
    selected = st.multiselect(tr('Dates to record'), [item.date for item in observations],
        default=[item.date for item in observations], key=key+'selected_'+str(start)+'_'+str(end),
        help=tr('Only selected available days are posted. Each settlement follows that day’s trades and posts cash on its business date. Use Record transaction for different cash posting dates.'))
    try:
        candidate = propose_settlements(journal, identity, start.isoformat(), end.isoformat(),
            [item for item in observations if item.date in selected])
        history = settlement_history(candidate, [identity])
        st.dataframe(history.loc[history.Date.isin(selected), ['Date','Contracts','Settlement P&L','Currency']],
            hide_index=True, width='stretch')
        _save_review(directory, journal, revision, candidate, key+'posting_',
            review_label='Review settlements', save_label='Save settlements')
    except (DataError, ValueError) as exc:
        st.info(str(exc))
