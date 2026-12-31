"""Session-local ETF look-through choices, independent of allocation ownership."""

from portfolio_app.interface.shared.language import format_message, tr
from hashlib import sha256
import streamlit as st

from portfolio_app.interface.shared.display_names import instrument_name
from portfolio_app.interface.shared.listing_picker import literal_label
from portfolio_app.funds.etf import matching_fund
from portfolio_app.derivatives.index_proxies import proxy_isins


def render_etf_toggle(data_dir, *, futures=False):
    context = sha256(str(data_dir.resolve()).encode()).hexdigest()[:16]
    key = f'etf_lookthrough_{context}'
    def remember():
        choices = dict(st.session_state.get('etf_breakdown_preferences', {}))
        choices[context] = st.session_state[key]
        st.session_state['etf_breakdown_preferences'] = choices
    return st.toggle(tr('Look through funds & futures') if futures else tr('Break down ETFs'), key=key, on_change=remember,
                     value=st.session_state.get('etf_breakdown_preferences', {}).get(context, True))


def _available(holdings, funds, *, describe_missing=False):
    positions, missing = {}, set()
    for row in holdings.to_dict('records'):
        fund = matching_fund(row, funds)
        if fund:
            positions.setdefault(fund.isin, row)
        elif describe_missing and row.get('instrument_type') == 'etf':
            missing.add(instrument_name(row))
    proxies = proxy_isins(holdings)
    known = [fund for fund in funds if fund.isin in positions or fund.isin in proxies]
    return known, positions, missing


def active_funds(holdings, funds, data_dir, *, enabled=True):
    """The calculation reads the same selection when the editor is closed."""
    if not enabled:
        return []
    context = sha256(str(data_dir.resolve()).encode()).hexdigest()[:16]
    excluded = set(st.session_state.get(f'etf_excluded_{context}', ()))
    known, _, _ = _available(holdings, funds)
    return [fund for fund in known if fund.isin not in excluded]


def render_etf_choices(holdings, funds, data_dir):
    context = sha256(str(data_dir.resolve()).encode()).hexdigest()[:16]
    excluded_key = f'etf_excluded_{context}'
    excluded = set(st.session_state.get(excluded_key, ()))
    known, positions, missing = _available(holdings, funds, describe_missing=True)

    def remember_fund(isin, widget_key):
        # A filter or dialog dismissal may remove the widget on this rerun.
        saved = set(st.session_state.get(excluded_key, ()))
        if st.session_state[widget_key]:
            saved.discard(isin)
        else:
            saved.add(isin)
        st.session_state[excluded_key] = sorted(saved)

    query = ''
    if len(known) > 6:
        query = st.text_input(f"{tr('Search')} · {tr('Individual ETFs')}",
                              key=f'etf_setup_filter_{context}').strip().casefold()
    shown = 0
    for fund in known:
        label = instrument_name(positions.get(fund.isin, fund))
        if fund.isin not in positions:
            products = holdings.loc[holdings.index_proxy_isin.eq(fund.isin), 'product']
            label = ', '.join(sorted(set(products))) + ' · ' + label
        elif fund.proxy_source:
            label += ' (proxy)'
        if query and query not in f'{label} {fund.isin}'.casefold():
            continue
        shown += 1
        key = f'etf_setup_expand_{context}_{fund.isin}'
        st.toggle(literal_label(label), value=fund.isin not in excluded, key=key,
                  on_change=remember_fund, args=(fund.isin, key),
                  help=format_message('{isin} · Snapshot {as_of}', isin=fund.isin, as_of=fund.as_of.isoformat()))
        if fund.proxy_source:
            st.caption(format_message('Proxy: {proxy_source} · {as_of}',
                proxy_source=literal_label(fund.proxy_source), as_of=fund.as_of.isoformat()))
    if query and not shown:
        st.caption(tr('No matching rows.'))
    if missing:
        st.info(format_message('No breakdown available: {names}. These remain whole fund positions.',
                               names=literal_label(', '.join(sorted(missing)))))
    if not known and not missing:
        st.caption(tr('No supported ETF positions in this portfolio.'))
