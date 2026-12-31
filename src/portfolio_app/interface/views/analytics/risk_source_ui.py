"""Shared risk receipts for the portfolio and position list."""
import re

import streamlit as st

from portfolio_app.interface.shared.language import column_labels, option_labels, tr


def history_notices(sources):
    """Summarize only histories used in the displayed calculation."""
    if sources.empty:
        return []
    used = sources.loc[sources.Use == 'Included'] if 'Use' in sources else sources
    notices = []
    for field, value, label in (('Status', 'stale', tr('Cached fallback data')),
                                ('Coverage', 'partial', tr('Partial history'))):
        if field not in used:
            continue
        affected = used.loc[used[field] == value]
        if affected.empty:
            continue
        pairs = sorted({pair for pair in affected.get('Input', ()) if re.fullmatch('[A-Z]{3}/[A-Z]{3}', pair)})
        if pairs:
            names = ', '.join(pairs[:3])
            label += ' · ' + (names if len(pairs) <= 3 else names + ' …')
        notices.append(label)
    return notices


def render_histories(status):
    if status.empty:
        st.caption(tr('No historical inputs available.'))
        return
    st.caption(tr('Each row identifies a price or exchange rate. The last observation, confirmed session and retrieval time can differ.'))
    translate = option_labels()
    local = status.assign(**{field: status[field].map(lambda value: translate(value) if value else '')
                             for field in ('Role', 'Status', 'Use', 'Operation', 'Coverage') if field in status})
    first = ['Input', 'Role', 'Status', 'Use', 'As of', 'Confirmed through', 'Retrieved', 'Provider']
    order = [name for name in first if name in status] + [name for name in status if name not in first]
    st.dataframe(local, hide_index=True, width='stretch', column_order=order, column_config=column_labels(*order))
