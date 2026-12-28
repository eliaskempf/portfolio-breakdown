"""Show the holdings source for each active futures product."""
from dataclasses import replace
from hashlib import sha256

import streamlit as st

from portfolio_app.derivatives.index_proxies import DEFAULT_PROXIES, proxy_fund
from portfolio_app.funds.leverage_settings import load_leverage_settings, save_leverage_settings
from portfolio_app.interface.shared.display_names import instrument_name
from portfolio_app.interface.shared.language import tr
from portfolio_app.market.instruments import valid_isin
from portfolio_app.portfolio.holdings import DataError


def render_index_proxies(directory, holdings, funds, context):
    if 'contracts' not in holdings:
        return
    active = holdings.loc[holdings.instrument_type.eq('future') & holdings.contracts.fillna(0).ne(0)]
    if active.empty:
        return
    panel = st.expander(tr('Futures proxies'), key='exposure_proxies_open', on_change='rerun')
    if not panel.open:
        return
    positions = holdings.set_index('position_id')
    overrides = dict(context.settings.index_proxies)
    with panel:
        for row in active.drop_duplicates(['product', 'proxy_position_id']).to_dict('records'):
            product = row['index_proxy_product']
            fund = proxy_fund(row, positions, funds)
            if fund:
                label = f'{instrument_name(fund)} · {fund.isin} · {fund.as_of}'
            elif row['index_proxy_isin']:
                label = row['index_proxy_isin'] + ' · ' + tr('No usable holdings snapshot')
            else:
                label = tr('No breakdown available')
            st.markdown(f"**{row['product']}** · {label}")
            if row['proxy_position_id']:
                st.caption(tr('Linked ETF takes precedence'))
            elif product:
                _edit_proxy(directory, product, overrides, context)


def _edit_proxy(directory, product, overrides, context):
    default = DEFAULT_PROXIES.get(product, '')
    current = overrides.get(product, '')
    key = sha256(str((directory, product, current)).encode()).hexdigest()[:16]
    with st.form('proxy_' + key, border=False):
        entered = st.text_input(product + ' · ' + tr('ETF ISIN'), value=current, placeholder=default or None,
            help=tr('Choose an unleveraged physical ETF tracking the same index. Applies to unlinked expiries of this product. Clear to restore the default.'))
        if not st.form_submit_button(tr('Save proxy')):
            return
    try:
        settings, revision = load_leverage_settings(directory, future=context.sandbox[0] if context.sandbox else None)
        if settings != context.settings:
            raise DataError(tr('Settings changed. Reload before saving.'))
        updated = overrides.copy()
        isin = valid_isin(entered)
        if entered.strip() and not isin:
            raise DataError(tr('Enter a valid ETF ISIN.'))
        if isin and isin != default:
            updated[product] = isin
        else:
            updated.pop(product, None)
        save_leverage_settings(directory, replace(settings, index_proxies=tuple(sorted(updated.items()))), revision)
    except (DataError, OSError) as exc:
        st.error(str(exc))
        return
    st.rerun()
