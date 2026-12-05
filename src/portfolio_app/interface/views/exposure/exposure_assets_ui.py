"""One searchable exposure table, with on-demand source and fund details."""
from portfolio_app.interface.shared.chart_hover import chart_hover

from portfolio_app.interface.shared.currency_display import currency_symbol, money
from portfolio_app.interface.shared.display_names import instrument_name
from portfolio_app.interface.shared.input_cache import cached_input
from portfolio_app.interface.shared.ui_help import column_help
from hashlib import sha256
from portfolio_app.interface.shared.dialog_runtime import close_dialog_button, route_dialog_callback
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from portfolio_app.interface.views.exposure.stock_contribution_ui import render_stock_detail_views, stock_detail_heading
from portfolio_app.interface.shared.charts import chart_config

from portfolio_app.interface.shared.charts import style_figure
from portfolio_app.funds.etf import matching_fund
from portfolio_app.interface.views.funds.etf_ui import render_fund_details
from portfolio_app.exposure.exposure_tables import asset_exposure_table, asset_search_mask, asset_source_values, exposure_sources
from portfolio_app.exposure.label_presentation import taxonomy_colors
from portfolio_app.interface.shared.list_ui import BOUNDED_LIST_HEIGHT, ListColumn, frame_rows, packed_frame_rows, render_list
from portfolio_app.exposure.taxonomy import copy_classifications, describe, taxonomy_names


def preview_facts(exposures, selected):
    """Numeric facts for local disclosure. Share each distinct source label across assets."""
    values = asset_source_values(exposures).sort_values('Value', ascending=False, na_position='last')
    counts = values.asset_id.value_counts().to_dict()
    top = values.groupby('asset_id', sort=False).head(4)
    names = {}
    for row in selected.itertuples(index=False):
        name = instrument_name(row)
        account = getattr(row, 'account', None)
        names[row.position_id] = f'{name} · {account}' if pd.notna(account) and account else name

    prefixes = top.Exposure.where(top.Exposure.isin(('Direct', 'Future', 'Futures proxy')), '')
    label_ids = {}
    source_labels = {}
    by_asset = {}
    amounts = top.Value.to_numpy(dtype=object, na_value=None).tolist()
    shares = top['% of asset exposure'].to_numpy(dtype=object, na_value=None).tolist()
    for asset, position, prefix, amount, share in zip(top.asset_id.tolist(), top.source_position_id.tolist(),
                                                     prefixes.tolist(), amounts, shares):
        key = (position, prefix)
        if key not in source_labels:
            label = names.get(position, 'Unavailable')
            if prefix:
                label = f'{prefix} · {label}'
            source_labels[key] = label_ids.setdefault(label, len(label_ids))
        if asset not in by_asset:
            by_asset[asset] = [max(0, int(counts[asset]) - 4)]
        by_asset[asset].append([source_labels[key], round(amount, 2) if amount is not None else None,
                               round(share, 2) if share is not None else None])
    return {'labels': list(label_ids), 'assets': by_asset}


def render_asset_sources(exposures, selected, asset, *, key, measure=None):
    sources = exposure_sources(exposures, selected, asset, measure=measure)
    render_list(frame_rows(sources), [ListColumn('Source', 'Source', help=column_help('Source')), ListColumn('Account', 'Account', help=column_help('Account')),
                ListColumn('Exposure', 'Source type', help=column_help('Exposure')), ListColumn('Position value', 'Source exposure' if measure == 'Market exposure' else 'Position', help=column_help('Position value'), numeric=True),
                ListColumn('Asset weight (%)', 'Asset weight (%)', help=column_help('Asset weight (%)'), numeric=True),
                ListColumn('Value', 'Contribution', help=column_help('Value'), numeric=True),
                ListColumn('% of asset exposure', '% of asset exposure', help=column_help('% of asset exposure'), numeric=True)],
                key=f'{key}_sources', context=f'{key}_{asset}_sources', title='Exposure sources', default_sort='Value')


def render_ranked_exposure_chart(table, name_column):
    chart_amount = 'Known exposure' if 'Known exposure' in table else 'Total'
    known = table.dropna(subset=[chart_amount])
    largest = known.loc[known[chart_amount].abs().nlargest(30).index].iloc[::-1]
    if chart_amount == 'Known exposure':
        st.caption('Chart shows known exposure only; unresolved contributions are excluded.')
    if len(known) > 30:
        st.caption('Chart: 30 largest absolute contributions. The table retains every asset and percentages use the full selection.')
    figure = style_figure(go.Figure(go.Bar(x=largest[chart_amount], y=largest[name_column], orientation='h')))
    figure.update_layout(height=max(260, 30 * len(largest)), xaxis_title='Exposure', margin=dict(t=12, b=20, l=12, r=12))
    st.plotly_chart(chart_hover(figure), width='stretch', config=chart_config())


def _stock_detail(asset, rows, holdings, funds):
    types = rows.get('instrument_type', pd.Series('', index=rows.index))
    if (types.eq('equity') & rows.source_type.isin(('instrument', 'etf_constituent'))).any():
        return True
    if not (types.eq('etf') & rows.source_type.eq('etf_constituent')).any():
        return False
    # Unified market rows can carry the parent ETF's instrument type.
    from portfolio_app.funds.constituents import fund_kind, interpret_constituent
    from portfolio_app.funds.etf import constituent_records, constituent_resolver
    resolve = constituent_resolver(holdings)
    return any(interpret_constituent(item, fallback_kind=fund_kind(fund)).kind == 'equity'
               and resolve(item)[0] == asset
               for fund in funds for item in constituent_records(fund.constituents))


def render_assets(exposures, selected, holdings, funds, classifications, *, query='', show_tickers=False, show_chart=False, complete=True, breakdown=False, context='exposure', footer='', load_geography, measure=None, equity=None, contribution_key, current_view=None, wealth_detail=None):
    default = 'labels' if any('labels' in item for item in classifications.values()) else 'sector'
    titles = {'labels': 'Themes', 'sector': 'Sector', 'geography': 'Geography'}
    taxonomy = st.selectbox('Asset classifications', list(titles), help='Inspect the classifications used to aggregate this asset’s exposure.', index=list(titles).index(default),
                            format_func=titles.get, key='exposure_asset_classifications')
    def geographic_labels(geography):
        labels = copy_classifications(classifications)
        for asset, entry in geography.classifications(exposures.asset_id).items():
            labels.setdefault(asset, {}).update(entry)
        return labels

    def prepare_table():
        labels = geographic_labels(load_geography()) if taxonomy == 'geography' else classifications
        table = asset_exposure_table(exposures, classifications=labels, taxonomy=taxonomy, complete=complete, equity=equity)
        return table, taxonomy_colors(labels, taxonomy)

    table, colors = cached_input('exposure_assets_table', (contribution_key, taxonomy, complete, equity), prepare_table)
    if query.strip():
        matches = asset_search_mask(table.Asset, table.Ticker, query)
        if 'isin' in exposures:
            identifiers = exposures['isin'].fillna('').str.contains(query.strip(), case=False, regex=False)
            matches |= table.asset_id.isin(exposures.loc[identifiers, 'asset_id'])
        table = table.loc[matches].reset_index(drop=True)
        st.caption(f'{len(table)} matching assets · Search keeps percentages relative to the selected portfolio')
    if table.empty:
        st.info('No assets match this search.')
        return
    signature = sha256(repr((context, list(selected.position_id), breakdown)).encode()).hexdigest()[:16]
    key = f'exposure_assets_{signature}'
    host_key = 'exposure_asset_dialog_host'
    def select(event):
        tab_key = f"asset_detail_view_{event['id']}"
        st.session_state[tab_key] = 'Sources' if event['action'] == 'sources' else 'Contribution'
        st.session_state['exposure_asset_detail'] = event['id']
        st.session_state['exposure_asset_dialog_generation'] = st.session_state.get('exposure_asset_dialog_generation', 0) + 1
        if current_view and st.session_state.get('exposure_asset_dialog_host_ready'):
            route_dialog_callback(host_key)
    columns = [ListColumn('Asset', 'Asset', help=column_help('Asset'), width=260)]
    if show_tickers:
        columns.append(ListColumn('Ticker', 'Ticker', help=column_help('Ticker'), width=110))
    columns += [ListColumn('Total', 'Total', help=column_help('Total'), numeric=True, width=140),
                ListColumn('Allocation %', '% of selected exposure' if measure == 'Market exposure' else '% of selected portfolio', help=column_help('Allocation %'), numeric=True, width=190),
                ListColumn('Sources', 'Sources', help=column_help('Sources'), width=190),
                ListColumn('Labels', titles[taxonomy], help=column_help('Labels'), badges=colors)]
    if measure == 'Market exposure':
        if 'Equity %' not in table:
            table['Equity %'] = float('nan')
        columns.insert(4 if show_tickers else 3, ListColumn('Equity %', '% of portfolio equity', numeric=True, width=170,
            help='Signed exposure / whole-portfolio net equity. Unavailable when equity or exposure is incomplete.'))
    if 'Known exposure' in table:
        columns.insert(3 if show_tickers else 2, ListColumn('Known exposure', 'Known exposure', numeric=True, width=150,
            help='Sum of resolved contributions only. An unavailable total can still have known contributions; the remainder is not zero.'))
    fields = ['asset_id', *(column.key for column in columns)]
    list_key = (contribution_key, taxonomy, complete, equity, query.strip().casefold(), tuple(fields))
    rows = cached_input('exposure_asset_rows', list_key,
                        lambda: packed_frame_rows(table[fields], id_column='asset_id'), immutable=True)
    revision = sha256(repr(list_key).encode()).hexdigest()
    facts = cached_input('exposure_preview_facts', contribution_key,
                        lambda: preview_facts(exposures, selected), immutable=True)
    if query.strip():
        facts = dict(facts, assets={asset: facts['assets'][asset] for asset in table.asset_id})
    render_list(rows, columns, revision=revision, key=key, context=key, title='Exposure assets',
                on_open=select, max_height=BOUNDED_LIST_HEIGHT if breakdown else None, default_sort='Total',
                page_size=100 if len(table) > 200 else None, preview_column='Sources', preview_value_column='Total', preview_share_column='Allocation %', previews=dict(facts, symbol=currency_symbol()))
    if footer:
        st.caption(footer)
    if show_chart:
        render_ranked_exposure_chart(table, 'Asset')
    def current():
        return (st.session_state.get('exposure_view', 'Assets') == 'Assets'
                and not st.session_state.get('exposure_companies_only') and current_view())

    def show_details(asset):
        generation = st.session_state.get('exposure_asset_dialog_generation')
        drawn = False

        def dismiss():
            if st.session_state.get('exposure_asset_dialog_generation') == generation:
                st.session_state.pop('exposure_asset_detail', None)
            if current_view and st.session_state.get('exposure_asset_dialog_host_ready'):
                route_dialog_callback(host_key)

        @st.dialog('Exposure details', width='large', on_dismiss=dismiss)
        def details():
            nonlocal drawn
            if drawn and current_view and not current():
                st.rerun()
            drawn = True
            row = table.loc[table.asset_id.eq(asset)].iloc[0]
            stock_detail_heading(row.Asset)
            asset_rows = exposures.loc[exposures.asset_id.eq(asset)]
            source_positions = selected.loc[selected.position_id.isin(asset_rows.source_position_id)]
            relevant = {f.isin for position in source_positions.to_dict('records') if (f := matching_fund(position, funds)) is not None}
            relevant_funds = [f for f in funds if f.isin in relevant]
            def show_sources(active):
                st.caption('Unknown values remain unavailable; they are not treated as zero.') if pd.isna(row['Total']) else st.metric('Total exposure', money(row["Total"]), help='Combined direct and indirect exposure to this asset in the portfolio currency.')
                render_asset_sources(exposures, selected, asset, key=key, measure=measure)
                if not active:
                    return
                geography = load_geography()
                labels = geographic_labels(geography)
                with st.expander('Classifications'):
                    for name in taxonomy_names(labels):
                        st.write(f'{titles.get(name, name.replace("_", " ").title())}: {describe(labels, asset, name)}')
                    st.caption('Geography source: ' + geography.sources.get(asset, 'No local metadata'))
                    if reason := geography.reasons.get(asset):
                        st.caption(reason)
                if 'method' in asset_rows:
                    provenance = asset_rows.loc[asset_rows.source_type.eq('future'), ['method', 'as_of', 'status']].drop_duplicates()
                    for item in provenance.fillna('').itertuples():
                        st.caption(' · '.join(str(x) for x in (item.method, item.as_of, item.status) if x))
                render_fund_details(relevant_funds, source_positions, holdings=holdings,
                                    classifications=labels, show_tickers=show_tickers)

            eligible = wealth_detail and _stock_detail(asset, asset_rows, holdings, relevant_funds)
            render_stock_detail_views(asset, key=f'asset_detail_view_{asset}', sources=show_sources,
                                     contribution=wealth_detail if eligible else None)
            close_dialog_button('Close exposure details', key='exposure_asset_detail_close')
        details()

    mounted = False
    @st.fragment(key=host_key)
    def host():
        nonlocal mounted
        st.session_state['exposure_asset_dialog_host_ready'] = True
        asset = st.session_state.get('exposure_asset_detail')
        if mounted and current_view and not current():
            st.rerun()
        mounted = True
        if asset in rows.ids:
            show_details(asset)
        else:
            st.session_state.pop('exposure_asset_detail', None)
    host()
