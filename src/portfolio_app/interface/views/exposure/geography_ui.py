"""Region/country exploration over the same normalized portfolio exposures."""
from portfolio_app.interface.shared.language import format_message, option_labels, tr
from portfolio_app.interface.shared.chart_hover import chart_hover
from portfolio_app.interface.shared.input_cache import cached_input

from portfolio_app.interface.shared.currency_display import money, money_format, currency_symbol
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from portfolio_app.interface.shared.charts import chart_config

from portfolio_app.interface.shared.charts import style_figure
from portfolio_app.exposure.exposure_tables import asset_search_mask
from portfolio_app.interface.views.exposure.exposure_assets_ui import render_asset_sources
from portfolio_app.exposure.geography import (
    COUNTRY_UNSPECIFIED, SPECIAL, UNKNOWN, Geography, geography_allocations, geography_table,
)


def render_geography(exposures: pd.DataFrame, geography: Geography, selected: pd.DataFrame, *, contribution_key, complete: bool, query: str = '', equity=None, measure=None):
    def prepare():
        allocations = geography_allocations(exposures, geography)
        total = exposures.value.sum()
        unknown = allocations.loc[allocations.path.map(lambda p: p[0] == UNKNOWN), 'value'].sum()
        regional_only = allocations.loc[allocations.path.map(lambda p: p[-1] == COUNTRY_UNSPECIFIED), 'value'].sum()
        special = allocations.loc[allocations.path.map(lambda p: p[0] in SPECIAL), 'value'].sum()
        return allocations, total, unknown, regional_only, special

    allocations, total, unknown, regional_only, special = cached_input(
        'geography_allocations', (contribution_key, complete), prepare, immutable=True)
    country_value = total - unknown - regional_only - special
    searching = bool(query.strip())
    if searching:
        matching_assets = exposures.loc[asset_search_mask(exposures.asset_name, exposures.ticker, query), 'asset_id']
        term = query.strip().casefold()
        matching_paths = {path for path in allocations.path.unique() if term in ' / '.join(path).casefold()}
        allocations = allocations.loc[allocations.asset_id.isin(matching_assets) | allocations.path.isin(matching_paths)]
    if allocations.empty:
        st.info(tr('No matching geography or asset.'))
        return
    level_col, detail_col = st.columns([1, 2])
    level = level_col.segmented_control(tr('Geography granularity'), ['Regions', 'Countries'], format_func=option_labels(),
                                       help=tr('Company country from local classifications and ETF metadata, not revenue by region. '
                                            'Group by country or region; Europe includes the UK. Precious metals, crypto, cash and money market are shown separately.'), required=True, default='Regions',
                                       key='geography_level') or 'Regions'
    paths = sorted({p[:i] for p in allocations.path for i in range(1, len(p) + 1)})
    if st.session_state.get('geography_detail', ()) not in [(), *paths]:
        st.session_state['geography_detail'] = ()
    root = detail_col.selectbox(tr('Geography detail'), [(), *paths], help=tr('Choose the geography breakdown to inspect. Search and drill-down keep percentages relative to the selected portfolio.'),
                               format_func=lambda p: 'Entire selection' if not p else ' › '.join(p),
                               key='geography_detail')
    if root:
        st.button(tr('Back to geography overview'), help=tr('Return from this geographic detail to the full geography view.'), on_click=lambda: st.session_state.update(geography_detail=()))
    rows = allocations.loc[allocations.path.map(lambda p: p[:len(root)] == root)]
    assets = bool(root) and (len(root) == 2 or root[0] in SPECIAL | {UNKNOWN})
    if assets:
        grouped = rows.groupby(['asset_id', 'asset_name'], sort=False).value
        table = grouped.sum(min_count=1).rename('Value').to_frame()
        table['Missing valuations'] = grouped.size() - grouped.count()
        table = table.reset_index().rename(columns={'asset_name': 'Asset'})
        table['% of selected portfolio'] = 100 * table['Value'] / total if complete and total > 0 else float('nan')
        table['Classification source'] = table.asset_id.map(geography.sources).fillna('No local metadata')
        table['Classification note'] = table.asset_id.map(geography.reasons).fillna('')
        residuals = set(exposures.loc[exposures.source_type.eq('etf_other'), 'asset_id'])
        table.loc[table.asset_id.isin(residuals), 'Classification note'] = 'Unresolved ETF residual'
        table = table.sort_values(['Value', 'Asset'], ascending=[False, True], na_position='last')
        asset_names = table.set_index('asset_id')['Asset'].to_dict()
        table = table.drop(columns='asset_id')
        category = 'Asset'
    else:
        table = geography_table(allocations, level='Countries' if root else level, root=root,
                                denominator=total, complete=complete)
        category = 'Category'
    if measure == 'Market exposure':
        table = table.rename(columns={'% of selected portfolio': '% of selected exposure'})
        table['% of portfolio equity'] = 100 * table['Value'] / equity if complete and equity and equity > 0 else float('nan')
    chart_area, table_area = st.columns([1, 1.3], gap='large')
    plotted = table.loc[table['Value'].notna() & table['Value'].ne(0)]
    if len(plotted) > 30:
        st.caption(tr('Chart: 30 largest absolute contributions. The table retains every row.'))
        plotted = plotted.loc[plotted.Value.abs().nlargest(30).index]
    plotted = plotted.iloc[::-1]
    if not plotted.empty:
        figure = style_figure(go.Figure(go.Bar(x=plotted['Value'], y=plotted[category], orientation='h',
                                              hovertemplate='%{y}<br>' + currency_symbol() + '%{x:,.2f}<extra></extra>')))
        figure.update_layout(height=min(900, max(280, len(plotted) * 28)), xaxis_title='Matching exposure' if searching else 'Exposure',
                             margin=dict(t=12, b=20, l=12, r=12))
        chart_area.plotly_chart(chart_hover(figure), width='stretch', config=chart_config())
    else:
        chart_area.info(tr('No nonzero priced exposure in this selection.'))
    if not table['Missing valuations'].any():
        table = table.drop(columns='Missing valuations')
    value_label = 'Matching value' if searching else 'Value'
    if not complete:
        value_label = 'Known ' + value_label.lower()
    table_area.dataframe(table, hide_index=True, width='stretch', column_config={
        'Value': st.column_config.NumberColumn(value_label, help=tr('Exposure in the portfolio currency with available valuations; unavailable prices remain excluded.'), format=money_format()),
        '% of selected portfolio': st.column_config.NumberColumn(format='%.2f %%'),
    })
    if exposures.value.lt(0).any():
        st.caption(tr('Signed exposure includes short positions. Unknown geography and non-geographic amounts remain separate; offsets can reduce totals.'))
    elif total > 0:
        basis = "market exposure" if measure == "Market exposure" else "value"
        st.caption((format_message('Country coverage: {country_value:.1%} of {description}{basis} in the selected portfolio · '
            'Non-geographic: {special} · Region only: {regional_only} · Unknown geography: {unknown}',
            country_value=country_value / total, description='' if complete else 'priced ', basis=basis, special=money(special), regional_only=money(regional_only), unknown=money(unknown))))
    if not complete:
        st.caption(tr('Amounts include known values only; full-portfolio percentages are unavailable while prices are missing.'))
    if assets:
        field = 'exposure_geography_source_asset'
        if st.session_state.get(field) is not None and st.session_state[field] not in asset_names:
            st.session_state[field] = None
        asset = st.selectbox(tr('Source holdings across all geographies'), list(asset_names),
            index=None, placeholder=tr('Choose an asset'), format_func=asset_names.get, key=field, width=400,
            help=tr('Show the positions contributing to the whole asset within the selected portfolio scope.'))
        if asset is not None:
            render_asset_sources(exposures, selected, asset, key='geography_asset', measure=measure)
