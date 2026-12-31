"""Explicit local choices for a position and its purchase destination."""
from collections import Counter

import streamlit as st

from portfolio_app.interface.shared.display_names import instrument_name
from portfolio_app.interface.shared.language import control_labels, tr
from portfolio_app.interface.shared.source_text import literal_label
from portfolio_app.interface.shared.visible_choices import distinct_labels


def saved_labels(holdings):
    rows = {row.id: row for row in holdings.itertuples()}
    tickers = Counter(row.ticker for row in rows.values() if row.ticker)
    labels = {}
    for key, row in rows.items():
        label = f"{instrument_name(row)} ({row.ticker or key.upper()})"
        if tickers[row.ticker] > 1 and row.isin:
            label += f' · {row.isin}'
        labels[key] = label
    labels = distinct_labels(labels, show_key=True)
    return control_labels({'': tr('New instrument')}, labels)


def position_choice(label, labels, key, *, initial='', help=None, on_change=None):
    """A search narrows the other options. It must never choose a holding."""
    default = initial if initial in labels else None
    selected = st.session_state.get(key, default)
    visible = labels
    if len(labels) > 6:
        query = st.text_input(f"{tr('Search')} · {label}", key='position_edit_filter_' + key).strip().casefold()
        if query:
            matches = {k for k, text in labels.items() if k and query in text.casefold()}
            if not matches:
                st.caption(tr('No matching rows.'))
            visible = {k: v for k, v in labels.items() if k in matches or k in ('', selected)}
    panel = st.container(height=200) if len(visible) > 6 else st
    options = list(visible)
    return panel.radio(label, options, key=key, horizontal=len(visible) <= 4,
                       index=options.index(default) if default in visible else None,
                       format_func=lambda value: literal_label(labels[value]),
                       help=help, on_change=on_change)


def matching_destination(positions, draft):
    """The selected market listing identifies no particular account."""
    for field, column in (('account', 'account'), ('portfolio', 'portfolio'), ('bucket', 'bucket_id')):
        value = str(draft.get(field) or '').strip()
        if value:
            if column not in positions:
                return ''
            positions = positions.loc[positions[column].eq(value)]
    if positions.empty:
        return ''  # Keep the new account details for a new holding.
    return positions.iloc[0].position_id if len(positions) == 1 else None


def purchase_destination(positions, category_names, identity):
    labels = {row.position_id: ' · '.join(filter(None, (row.account or tr('Unspecified account'),
              row.portfolio, category_names.get(getattr(row, 'bucket_id', ''), ''))))
              for row in positions.itertuples()}
    labels = distinct_labels(labels, show_key=True)
    labels[''] = control_labels({'': tr('New account / holding')}, labels)['']
    key = 'position_edit_fields_destination_' + identity
    transfer = 'position_edit_fields_transfer_' + identity
    if fields := st.session_state.pop('position_edit_pending_fields', None):
        # A draft awaiting a destination belongs only to the resolved ID.
        st.session_state[transfer] = fields
        st.session_state[key] = matching_destination(positions, fields)
    initial = positions.iloc[0].position_id if len(positions) == 1 else None
    destination = position_choice(tr('Purchase destination'), labels, key, initial=initial)
    if destination is not None and transfer in st.session_state:
        st.session_state['position_edit_pending_fields'] = st.session_state.pop(transfer)
    return destination


def classification_choices(prefix, row):
    kinds = {'unknown': tr('Unknown'), 'equity': tr('Equity'), 'etf': tr('ETF'), 'etc': tr('ETC'),
             'crypto': tr('Crypto'), 'physical': tr('Physical asset'), 'cash': tr('Cash'), 'other': tr('Other')}
    exposures = {'unknown': tr('Unknown / mixed'), 'equity': tr('Equity'), 'non_equity': tr('Non-equity')}
    instrument = st.radio(tr('Instrument type'), list(kinds), key=prefix + 'instrument_type', horizontal=True,
                          index=list(kinds).index(row.get('instrument_type')) if row.get('instrument_type') in kinds else 0,
                          format_func=kinds.__getitem__,
                          help=tr('Legal or product type of the holding, separate from the assets it contains.'))
    exposure = st.radio(tr('Underlying exposure'), list(exposures), key=prefix + 'exposure_kind', horizontal=True,
                        index=list(exposures).index(row.get('exposure_kind')) if row.get('exposure_kind') in exposures else 0,
                        format_func=exposures.__getitem__, help=tr('Leave mixed or uncertain composition unknown.'))
    return instrument, exposure
