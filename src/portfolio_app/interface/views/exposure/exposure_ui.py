"""Streamlit controls and presentation; calculations live in pure modules."""
from portfolio_app.interface.shared.language import guide_link, control_labels, format_message, option_labels, tr
from portfolio_app.interface.shared.number_format import percentage, change_columns
from portfolio_app.interface.shared.chart_hover import chart_hover

from portfolio_app.interface.shared.currency_display import money_format

import json
from collections import Counter
from hashlib import sha256

import pandas as pd
import streamlit as st
from portfolio_app.interface.shared.charts import chart_config

from portfolio_app.exposure.aggregation import aggregate, aggregate_dimension, dimension_measure, taxonomy_measure
from portfolio_app.interface.shared.charts import bar_chart, hierarchy_chart, hierarchy_table, pie_chart, sort_allocation_nodes
from portfolio_app.interface.shared.display_names import display_name, instrument_name, named_holdings
from portfolio_app.funds.etf import matching_fund
from portfolio_app.interface.views.funds.etf_refresh_ui import render_refresh_controls
from portfolio_app.interface.views.funds.etf_selection import render_etf_choices, render_etf_toggle
from portfolio_app.interface.views.exposure.exposure_assets_ui import render_assets
from portfolio_app.exposure.exposure_tables import complete_exposures
from portfolio_app.portfolio.strategic import category_labels
from portfolio_app.interface.shared.chart_navigation import sync_chart_category
from portfolio_app.exposure.exposure_analysis import select_sources, prepare_exposures
from portfolio_app.interface.views.portfolio.group_ui import render_group_members, smh_group_control
from portfolio_app.portfolio.grouping import group_classifications, group_exposures
from portfolio_app.interface.views.exposure.label_ui import render_label_comparison
from portfolio_app.exposure.label_presentation import asset_badges, badge_column, taxonomy_colors
from portfolio_app.portfolio.holdings import DataError, metadata_dimensions
from portfolio_app.portfolio.portfolio import prepare_portfolio
from portfolio_app.portfolio.valuation import valuation_sources
from portfolio_app.interface.shared.quote_sources import describe_source
from portfolio_app.interface.views.portfolio.performance_ui import performance_column_config
from portfolio_app.performance.performance_allocation import performance_exposures, add_performance_column
from portfolio_app.market.prices import PriceService, StaticProvider
from portfolio_app.interface.shared.presentation import allocation_total, value_metric
from portfolio_app.performance.performance import summarize_performance
from portfolio_app.exposure.taxonomy import branches, describe, taxonomy_names
from portfolio_app.portfolio.targets import add_target_columns, target_exposures, target_totals
from portfolio_app.interface.shared.target_ui import target_caption, target_column_config
from portfolio_app.interface.views.exposure.stock_ui import render_stock_exposure
from portfolio_app.exposure.stock_exposure import load_company_identities
from portfolio_app.exposure.company_merges import build_plan, load_company_names, load_settings
from portfolio_app.interface.views.exposure.company_merge_ui import render_company_merges
from portfolio_app.interface.shared.input_cache import cached_classifications, cached_input
from portfolio_app.exposure.exposure_workspace import analytical_signature
from portfolio_app.exposure.exposure_presentation import with_asset_tickers
from portfolio_app.exposure.geography import resolve_geography
from portfolio_app.interface.views.exposure.geography_ui import render_geography
from portfolio_app.exposure.sector_classification import sector_classifications


def _dimension_title(name):
    if name == 'bucket_id':
        return 'Portfolio category'
    title = name.replace('_', ' ').title()
    return f'{title} (position field)' if title.casefold() == 'portfolio category' else title


def _category_label(value, labels):
    if pd.isna(value) or value in ('', 'unassigned'):
        return 'Unassigned'
    return labels.get(value, f'Unknown category ({value})')


def render_analysis(data_dir, holdings, classifications, funds, *, demo, price_service, refresh=False, source_valued=None, performance_percent=False, allocation=None, fund_revision=None, on_toggle_gain=None, exposure_result=None, leverage_context=None, current_view=None):
    dimensions = metadata_dimensions(holdings)
    category_paths = category_labels(allocation) if allocation else {}
    unified = exposure_result is not None
    if unified:
        from portfolio_app.exposure.exposure_workspace import analysis_sources, analysis_contributions
        from portfolio_app.application import prepare_exposure
        original_valued = source_valued
        source_valued = analysis_sources(source_valued, exposure_result, leverage_context.future)
        # Source filters include actual accounts and the sandbox overlay. Only
        # original metadata dimensions become controls, not calculated fields.
        holdings = source_valued.copy()
        for dimension in dimensions:
            if dimension not in holdings:
                holdings[dimension] = ''
            holdings[dimension] = holdings[dimension].fillna('')
    elif source_valued is not None:
        holdings = holdings.loc[holdings.position_id.isin(source_valued.position_id)]
    # A portfolio can have categories before any holding has an assignment.
    if allocation and 'bucket_id' not in holdings:
        holdings = holdings.assign(bucket_id='')
    measure, field = 'Funded value', 'market_exposure_reporting'
    if st.session_state.get('exposure_view') == 'Companies':
        st.session_state['exposure_view'] = 'Assets'
        st.session_state['exposure_companies_only'] = True
    if not st.session_state.get('exposure_view'):
        st.session_state['exposure_view'] = 'Assets'
    view = st.session_state['exposure_view']

    with st.container(key='exposure_toolbar'):
        scope_col, search_col, breakdown_col, filter_col, settings_col = st.columns([2, 2, 1.4, 1, 1.4], vertical_alignment='bottom')
        with scope_col:
            actions = {'': tr('Entire portfolio')}
            sources = category_paths if allocation else {name: name for name in sorted(set(holdings.portfolio) - {''})}
            scope_options = ['', *sources]
            if allocation and holdings.bucket_id.eq('').any():
                actions['unassigned'] = tr('Unassigned')
                scope_options.append('unassigned')
            scope_labels = control_labels(actions, sources)
            if st.session_state.get('exposure_scope', '') not in scope_labels:
                st.session_state['exposure_scope'] = ''
            scope = st.selectbox(tr('Source scope'), scope_options, help=tr('Choose the portfolio positions contributing to this exposure calculation.'), format_func=scope_labels.get, key='exposure_scope')
        with search_col:
            query = st.text_input(tr('Search exposure'), disabled=view == 'Themes & sectors', key='exposure_search',
                help=tr('Search by name, ticker or ISIN in Assets, or by location or asset in Geography.'),
                placeholder=tr({'Assets': 'Asset, ticker or ISIN…',
                             'Geography': 'Region, country, asset or ticker…'}.get(view, 'Search…')))
        with breakdown_col, st.container(key='tour_etf_breakdown'):
            lookthrough = render_etf_toggle(data_dir, futures=unified and holdings.instrument_type.eq('future').any())
        with filter_col:
            filters = st.popover(tr('Filters'), help=tr('Choose which positions contribute and which assets to display.'), width='stretch')
        with settings_col:
            settings_panel = (st.expander(tr('Data & settings'), expanded=True) if st.session_state.get('exposure_notification_sources') else
                st.popover(tr('Data & settings'), help=tr('Configure fund breakdowns, refresh sources and exposure-specific settings.'), width='stretch'))
    # Place results before the settings content in the page's document order.
    summary_area = st.container(key='exposure_summary')
    results_area = st.container(key='exposure_results')
    companies_only = False
    excluded_buckets = []
    if view == 'Assets':
        with filters:
            companies_only = st.checkbox(tr('Companies only'), key='exposure_companies_only',
                help=tr('Show direct shares and company holdings inside the selected funds, ranked by funded value.'))
            if companies_only:
                company_filters = st.container()
    with settings_panel:
        guide_link('ETF breakdowns', 'exposure/')
        if unified and companies_only:
            st.caption(tr('Analysis measure · Funded value'), help=tr('Company ownership includes direct shares and fund holdings. Futures notional is excluded.'))
        elif unified:
            if st.session_state.get('exposure_measure') == 'Funded holdings analysis':
                st.session_state['exposure_measure'] = 'Funded value'
            measure = st.selectbox(tr('Analysis measure'), ['Market exposure', 'Funded value'], format_func=option_labels(), key='exposure_measure',
                help=tr('Market exposure includes signed futures notional. Funded value shows capital, cash and claims.'))
            basis = st.segmented_control(tr('Exposure basis'), ['Total market', 'Equity only'], format_func=option_labels(), required=True,
                default=None if st.session_state.get('exposure_market_basis') else 'Total market',
                key='exposure_market_basis') if measure == 'Market exposure' else 'Total market'
            field = 'exposure_reporting' if basis == 'Equity only' else 'market_exposure_reporting'
        show_tickers = st.checkbox(tr('Show tickers'), help=tr('Display quote tickers alongside investment names.'), value=False, key='display_tickers')
        show_chart = st.checkbox(tr('Show largest exposures chart'), help=tr('Show a chart of the largest exposures in the current selection.'), key='exposure_show_chart')
        expanded_funds = render_etf_choices(holdings, funds, data_dir, enabled=lookthrough)
        if unified and 'index_proxy_product' in holdings:
            from portfolio_app.interface.views.exposure.index_proxies_ui import render_index_proxies
            render_index_proxies(data_dir, holdings, funds, leverage_context)
        if st.session_state.pop('exposure_notification_sources', False):
            st.session_state['exposure_refresh_open'] = True
        refresh_panel = st.expander(tr('ETF refresh & snapshots'), key='exposure_refresh_open', on_change='rerun')
        if refresh_panel.open:
            with refresh_panel:
                render_refresh_controls(data_dir, holdings, funds, demo=demo)
        display_group = smh_group_control(holdings, funds)
        try:
            settings = load_settings(data_dir / 'company-merges.yaml')
            identities = load_company_identities(data_dir / 'company-identities.yaml')
            company_names = load_company_names(data_dir / 'company-names.yaml')
            # Record just the listing identities consumed by the merge planner. A
            # quote or quantity update must flow through the current valued rows.
            fields = ('id', 'name', 'instrument_type', 'isin', 'wkn', 'ticker', 'index_proxy_isin')
            listings = holdings.loc[:, [field for field in fields if field in holdings]]
            listings.attrs = {}
            identity_key = analytical_signature(listings, funds, str(data_dir.resolve()),
                settings, identities, company_names, classifications, fund_revision=fund_revision)
            signature = analytical_signature(holdings, (), identity_key)

            def load_plan():
                return cached_input('company_plan', identity_key,
                    lambda: build_plan(listings, funds, identities, settings, classifications, company_names), immutable=True)

            render_company_merges(load_plan, settings, data_dir / 'company-merges.yaml')
            if lookthrough:
                plan = load_plan()
                direct, funds, classifications = cached_input('exposure_identities', identity_key,
                    lambda: plan.apply(listings, funds, classifications))
                holdings = holdings.assign(analysis_asset_id=direct.analysis_asset_id, analysis_asset_name=direct.analysis_asset_name)
                active_isins = {fund.isin for fund in expanded_funds}
                expanded_funds = [fund for fund in funds if fund.isin in active_isins]
        except DataError as exc:
            st.error(str(exc))
            return
    # Resolve from manual classifications before adding provider fallbacks, so
    # provider metadata is never mistaken for an authoritative manual override.
    manual_classifications = classifications

    def load_geography():
        return cached_input('geography', (signature, lookthrough),
                            lambda: resolve_geography(holdings, funds, manual_classifications), immutable=True)
    def classify():
        return sector_classifications(classifications, holdings, funds, include_provider=True)
    classifications = cached_classifications('exposure_classifications', (signature, lookthrough), classify)
    names = taxonomy_names(classifications)
    with filters:
        with st.container():
            metadata = {}
            source_filters = []
            for dimension in dimensions:
                choices = sorted(holdings[dimension].unique())
                meta_key = f'filter_meta_{dimension}'
                previous = st.session_state.get(meta_key+'_options')
                if previous is not None and set(st.session_state.get(meta_key, previous)) == set(previous) and previous != choices:
                    st.session_state[meta_key] = choices
                st.session_state[meta_key+'_options'] = choices
                metadata[dimension] = st.multiselect(
                    _dimension_title(dimension), choices, help=tr('Filter contributing positions by this saved classification.'), default=choices,
                    format_func=(lambda value: _category_label(value, category_paths)) if dimension == "bucket_id" else (lambda value: value or "Unspecified"),
                    key=f"filter_meta_{dimension}",
                )
                if len(metadata[dimension]) < len(choices):
                    source_filters.append(_dimension_title(dimension))
            ids = list(holdings["id"].unique())
            labels = {row.id: (f"{instrument_name(row)} ({row.ticker or row.id.upper()})" if show_tickers else instrument_name(row)) for row in holdings.itertuples()}
            counts = Counter(labels.values())
            labels = {asset: f"{label} [{index + 1}]" if counts[label] > 1 else label for index, (asset, label) in enumerate(labels.items())}
            # Streamlit serializes multiselect options by their formatted text.
            # A changed display mode needs a fresh widget while selections stay
            # tied to stable asset IDs, not the previous display strings.
            filter_key = "filter_holdings_" + sha256(repr(labels).encode()).hexdigest()[:16]
            previous = st.session_state.get('filter_holdings_options', ids)
            selected = st.session_state.get('filter_holdings_selection', previous)
            defaults = ids if set(selected) == set(previous) else [asset for asset in selected if asset in ids]
            st.session_state['filter_holdings_options'] = ids
            st.session_state["filter_holdings_widget"] = filter_key
            # Send the remembered selection as the widget default too, so a
            # remounted browser control cannot publish an unintended empty list.
            selected_ids = st.multiselect(tr("Holdings"), ids, default=defaults, format_func=labels.get, key=filter_key,
                                         help=tr("Enable Show tickers to distinguish exchange listings with the same name."))
            st.session_state["filter_holdings_selection"] = selected_ids
            if len(selected_ids) < len(ids):
                if len(ids) - len(selected_ids) <= 2:
                    included = set(selected_ids)
                    excluded = ', '.join(labels[asset] for asset in ids if asset not in included)
                    source_filters.append(f'Excluded holdings: {excluded}')
                else:
                    source_filters.append(f'{len(ids) - len(selected_ids)} holdings excluded')
            taxonomy_filters = {}
            with st.expander(tr("Taxonomy branch filters")):
                st.caption(tr("Include whole instruments matching any selected branch, before ETF expansion. Filters across taxonomies are combined."))
                for name in names:
                    selected = st.multiselect(
                        format_message('{name} branches', name=name), branches(classifications, ids, name), help=tr('Limit the displayed hierarchy to these branches.'),
                        format_func=lambda path: " > ".join(path), key=f"filter_taxonomy_{name}",
                    )
                    if selected:
                        taxonomy_filters[name] = selected
                        source_filters.append(f'{name} branches')
    with filters:
        st.caption(tr('Source filters apply before ETF expansion. Search filters the resulting assets without changing their percentage denominator.'))
        def clear_filters():
            for key in list(st.session_state):
                if key.startswith('filter_'):
                    del st.session_state[key]
            st.session_state['exposure_scope'] = ''
            st.session_state['exposure_search'] = ''
            st.session_state['exposure_companies_only'] = False
            st.session_state['exposure_stock_excluded'] = []
            st.session_state[filter_key] = ids
            st.session_state['filter_holdings_selection'] = ids
            for dimension in dimensions:
                st.session_state[f'filter_meta_{dimension}'] = sorted(holdings[dimension].unique())
            for name in names:
                st.session_state[f'filter_taxonomy_{name}'] = []
        active_filters = scope or query or source_filters or companies_only
        st.button(tr('Clear filters'), disabled=not active_filters, help=tr('Reset the source scope, filters and search.'),
                  on_click=clear_filters)
    if source_filters:
        summary_area.caption("Source filters · " + " · ".join(source_filters))
    if price_service is None:
        try:
            from portfolio_app.market.market_data import services
            price_service = PriceService(StaticProvider(data_dir / "demo_prices.json")) if demo else services(data_dir)[0]
        except (OSError, ValueError) as exc:
            st.error(format_message('Cannot load demo prices: {exc}', exc=exc))
            return
    valued = prepare_portfolio(holdings, price_service, refresh=refresh) if source_valued is None else source_valued.copy()
    if allocation and 'bucket_id' not in valued:
        valued['bucket_id'] = ''
    for column in ('analysis_asset_id', 'analysis_asset_name'):
        if column in holdings:
            valued[column] = valued.position_id.map(holdings.set_index('position_id')[column])
    valued = named_holdings(valued)
    if price_service.cache_warning:
        st.warning(price_service.cache_warning)
    selection = select_sources(valued, classifications, metadata=metadata, asset_ids=selected_ids,
                               taxonomy_branches=taxonomy_filters, scope=scope, allocation=allocation)
    selected = selection.positions
    if companies_only:
        buckets = sorted(set(selected.bucket_id.dropna()) - {''}) if 'bucket_id' in selected else []
        with company_filters:
            excluded_buckets = st.multiselect(tr('Exclude source categories'), buckets,
                format_func=lambda value: category_paths.get(value, value), key='exposure_stock_excluded',
                help=tr('Exclude positions in these categories before calculating company ownership.'))
        if excluded_buckets:
            summary_area.caption('Excluded from company ownership · ' + ', '.join(category_paths.get(b, b) for b in excluded_buckets))
    total, selected_total = selection.total, selection.selected_total
    missing, all_missing = selection.missing, selection.all_missing
    if not unified:
        with summary_area:
            first, second = st.columns([2, 1])
            with first:
                from portfolio_app.derivatives.futures_valuation import summarize_freshness
                value_metric(selected_total, summarize_performance(selected), missing=missing,
                             percent=performance_percent, key='exposure_value', on_toggle_gain=on_toggle_gain,
                             freshness=summarize_freshness(selected), freshness_rows=selected)
            second.metric(tr('Portfolio share'), percentage(100 * selected_total / total) if not missing and not all_missing and total else '—', help=tr('Current value of this selection divided by total portfolio value.'))
    if lookthrough and refresh_panel.open:
        with refresh_panel:
            intact = sum(row.get('shares', 0) > 0 and row.get('instrument_type') == 'etf'
                         and matching_fund(row, expanded_funds) is None for row in selected.to_dict('records'))
            if intact:
                st.caption(format_message('{intact} ETF(s) remain whole instruments · Breakdown unavailable or disabled in Individual '
                    'ETFs',
                    intact=intact))
    if missing:
        results_area.warning(format_message('{missing} source position(s) missing prices. Their exposure is unavailable; full portfolio '
            'percentages are blank.',
            missing=missing))
    if selected.empty:
        with results_area:
            st.info(tr('No holdings match the selected filters.'))
        return valued
    def named_contributions(exposures):
        names = {name: display_name(name) for name in exposures.asset_name.unique()}
        exposures['asset_name'] = exposures.asset_name.map(names)
        residual = exposures.source_type.eq('etf_other')
        source_names = {row.id: instrument_name(row) for row in holdings.itertuples()}
        exposures.loc[residual, 'asset_name'] = exposures.loc[residual, 'source_instrument'].map(
            lambda asset: f'{source_names.get(asset, "ETF")} / Other')
        return exposures

    try:
        if unified:
            # Recalculate only when analytical inputs or company identities change.
            # Proxy lookup keeps the full source universe, independent of scope.
            merged_valued = valued.loc[valued.position_id.isin(original_valued.position_id)].copy()
            result_key = analytical_signature(merged_valued, (), signature, lookthrough, allocation, leverage_context.exposure_options(merged_valued))
            result = cached_input('analysis_exposure', result_key,
                lambda: prepare_exposure(merged_valued, funds, allocation, leverage_context))
            contribution_key = (result_key, tuple(selected.position_id), measure, field, tuple(f.isin for f in expanded_funds))
            exposures = cached_input('analysis_contributions', contribution_key,
                lambda: named_contributions(analysis_contributions(result, valued, funds, selected.position_id,
                    measure=measure, field=field, expanded_funds=expanded_funds)))
            missing = int(exposures.value.isna().sum())
            selected_total = exposures.known_value.sum(min_count=1)
            with summary_area:
                first, second = st.columns([2, 1])
                from portfolio_app.interface.shared.currency_display import money
                measure_label = 'Equity exposure' if measure == 'Market exposure' and field == 'exposure_reporting' else measure
                first.metric(tr(measure_label if not missing else 'Known ' + measure_label.lower()), money(selected_total))
                second.metric(tr('Portfolio equity'), money(result.net_equity) if result.net_equity is not None else '—')
                st.caption((tr('Shares use selected exposure; portfolio impact uses whole-portfolio equity. Cash has zero market exposure.')
                    if measure == 'Market exposure' else tr('Funded value includes cash and claims; futures notional is excluded.')))
            if missing:
                from portfolio_app.interface.views.exposure.portfolio_exposure_ui import render_exposure_coverage
                with results_area:
                    if measure == 'Market exposure':
                        render_exposure_coverage(result.exposures.loc[result.exposures.source_position_id.isin(selected.position_id)], valued, field=field)
                    else:
                        render_exposure_coverage(exposures, valued, field='value')
        else:
            # The merge-plan signature covers the full resolver universe and fund snapshots.
            # Selected valued rows additionally cover quote, currency, metadata and scope changes.
            contribution_key = (analytical_signature(selected, (), signature), lookthrough, tuple(f.isin for f in expanded_funds))
            exposures = None
            if not companies_only:
                resolved_components = (cached_input('resolved_fund_components', identity_key, dict, immutable=True)
                                       if lookthrough else None)
                exposures = cached_input('analysis_contributions', contribution_key,
                    lambda: named_contributions(prepare_exposures(selected, expanded_funds, holdings, lookthrough=lookthrough,
                                                                 resolved_components=resolved_components)))
    except DataError as exc:
        st.error(str(exc))
        return valued
    effective_exposures = exposures
    saved_classifications = classifications
    mode = results_area.segmented_control(tr('Exposure view'), ['Assets', 'Themes & sectors', 'Geography'], format_func=option_labels(), help=tr('Choose the exposure analysis to display.'), required=True, key='exposure_view')
    targets, performance = None, None
    if mode == 'Themes & sectors':
        if display_group is not None:
            try:
                exposures = group_exposures(exposures, display_group)
                classifications = group_classifications(classifications, display_group)
            except DataError as exc:
                st.error(str(exc))
                return valued
        measure_fields = ("asset_id", "asset_name", *dimensions)
        if not unified and "target_allocation" in valued and valued["target_allocation"].notna().any():
            try:
                targets = target_exposures(selected, expanded_funds, lookthrough=lookthrough, group=display_group,
                                           holdings=holdings, resolved_components=resolved_components, output_columns=measure_fields)
            except DataError as exc:
                st.error(str(exc))
                return valued
        if not unified:
            try:
                performance = performance_exposures(selected, expanded_funds, lookthrough=lookthrough, group=display_group,
                                                     holdings=holdings, resolved_components=resolved_components, output_columns=measure_fields)
            except DataError as exc:
                st.error(str(exc))
                return valued
    match_note = '* Estimated company match · Review or undo in Data & settings → Company merges' if lookthrough and any(group.enabled and group.basis == 'Estimated name match' for group in plan.groups) else ''
    complete = missing == 0
    equity = result.denominator if unified else None
    display_exposures = effective_exposures if unified or not missing or companies_only else complete_exposures(effective_exposures, selected)
    def wealth_detail(asset):
        from portfolio_app.interface.views.exposure.stock_contribution_ui import render_stock_contribution
        positions = selected
        if companies_only and excluded_buckets:
            positions = positions.loc[~positions.bucket_id.isin(excluded_buckets)]
        if unified and leverage_context.settings.fund_factors:
            factors = {f.position_id for f in leverage_context.settings.fund_factors}
            positions = positions.loc[~positions.position_id.isin(factors)]
        render_stock_contribution(asset, positions, holdings, expanded_funds, data_dir,
                                  demo=demo, companies=companies_only, identities=identities)

    with results_area:
        if mode == 'Assets' and companies_only:
            def current_companies():
                return st.session_state.get('exposure_view') == 'Assets' and st.session_state.get('exposure_companies_only') and current_view()
            render_stock_exposure(selected, expanded_funds, data_dir, query=query, allocation=allocation,
                                  excluded_buckets=excluded_buckets, show_chart=show_chart, show_tickers=show_tickers,
                                  current_view=current_companies if current_view else None,
                                  contribution_key=contribution_key, identities=identities, wealth_detail=wealth_detail)
        elif mode == 'Geography':
            with st.container(key='tour_geography'):
                render_geography(display_exposures, load_geography(), selected, contribution_key=contribution_key, complete=complete, query=query,
                    equity=equity, measure=measure if unified else None)
            if match_note:
                st.caption(match_note)
        elif mode != 'Themes & sectors':
            with st.container(key='tour_exposure_assets'):
                render_assets(display_exposures, selected, holdings, funds, saved_classifications,
                              query=query, show_tickers=show_tickers, show_chart=show_chart, complete=missing == 0,
                              breakdown=lookthrough, context=str(data_dir.resolve()) + measure, footer=match_note, load_geography=load_geography,
                              measure=measure if unified else None, equity=equity, contribution_key=contribution_key, current_view=current_view, wealth_detail=wealth_detail)
        else:
            render_theme_view(exposures, selected, holdings, classifications, names, dimensions, targets, performance,
                              total, all_missing, selected_total, show_tickers, performance_percent,
                              measure=measure if unified else None, equity=equity, complete=complete, category_paths=category_paths)
            if match_note:
                st.caption(match_note)
    if unified:
        from portfolio_app.interface.views.exposure.portfolio_exposure_ui import render_company_move
        if measure == 'Market exposure':
            render_company_move(result, exposures)
        provenance_area = settings_panel if companies_only else st
        provenance = provenance_area.expander(tr('Exposure provenance & unresolved coverage'), key='exposure_provenance_open', on_change='rerun')
        if provenance.open:
            with provenance:
                fields = {'source_position_id': 'Source', 'asset_name': 'Asset', 'value': measure_label,
                    'market_exposure_reporting': 'Total market exposure', 'exposure_reporting': 'Equity exposure',
                    'status': 'Coverage', 'method': 'Method', 'as_of': 'As of'}
                details = exposures[[column for column in fields if column in exposures]].copy()
                details['source_position_id'] = details.source_position_id.map(valued.set_index('position_id').name)
                # Selected amount and the two analytical bases can have the same
                # display label; present each measure once.
                details = details.rename(columns=fields)
                st.dataframe(details.loc[:, ~details.columns.duplicated()], hide_index=True, width='stretch')
                st.caption(tr('Futures proxy weights approximate index composition. Dates and unresolved amounts remain explicit; notional is never wealth.'))
    with settings_panel:
        if display_group is not None:
            render_group_members(selected, display_group)
        source_panel = st.expander(tr('Source positions & price details'), key='exposure_sources_open', on_change='rerun')
        if source_panel.open:
            with source_panel:
                if unified:
                    totals = exposures.groupby('source_position_id').value
                    amounts = totals.sum().mask(totals.count() < totals.size())
                    sources = selected[['position_id', 'name', 'account']].copy()
                    sources[measure] = sources.position_id.map(amounts)
                    if measure == 'Market exposure':
                        sources['% of portfolio equity'] = sources[measure] * 100 / equity if complete and equity else float('nan')
                    st.dataframe(sources.drop(columns='position_id'), hide_index=True, width='stretch')
                else:
                    render_source_positions(selected, valued, names, saved_classifications, show_tickers, performance_percent, dimensions, allocation=allocation)
    return valued


def render_theme_view(exposures, selected, holdings, classifications, names, dimensions, targets, performance,
                      total, all_missing, selected_total, show_tickers, performance_percent, *, category_paths, measure=None, equity=None, complete=True):
    market = measure == 'Market exposure'
    metadata_titles = {_dimension_title(name).casefold() for name in dimensions}
    taxonomy_titles = {name: name.replace('_', ' ').title() for name in names}
    options = [('selected_labels', tr('Selected labels')),
               *[(f'taxonomy:{name}', format_message('{title} (classification)', title=title) if title.casefold() in metadata_titles else title)
                 for name, title in taxonomy_titles.items()],
               *[(f'metadata:{name}', _dimension_title(name)) for name in dimensions],
               ('holding', tr('Investment'))]
    view_col, root_col, options_col = st.columns([2, 3, 1.4], vertical_alignment='bottom')
    view = view_col.selectbox(tr('Group by'), [key for key, _ in options], help=tr('Choose the taxonomy or dimension used to combine exposures.'), format_func=dict(options).get, key='exposure_group')
    root, depth, include_holdings = (), None, False
    show_paths = False
    chart_settings = options_col.popover(tr('Chart options'), help=tr('Adjust the grouping, hierarchy and display of this chart.')) if view != 'selected_labels' else None
    if view.startswith('taxonomy:'):
        taxonomy = view.removeprefix('taxonomy:')
        if taxonomy == 'ai':
            st.caption(tr('AI themes describe business roles, not the proportion of company revenue from AI.'))
        roots = [(), *branches(classifications, exposures.asset_id.tolist(), taxonomy)]
        root_key = f'exposure_root_{taxonomy}'
        if st.session_state.get(root_key, ()) not in roots:
            st.session_state[root_key] = ()
        navigation, back = root_col.columns([5, 1], vertical_alignment='bottom')
        root = navigation.selectbox(tr('Hierarchy root'), roots, help=tr('Start the chart at this taxonomy node and show its descendants.'), format_func=lambda path: ' › '.join(path) if path else tr('Entire taxonomy'), key=root_key)
        if root:
            back.button(tr('Up one level'), help=tr('Open the parent of the current selection.'), on_click=lambda: st.session_state.update({root_key: root[:-1]}))
        with chart_settings:
            max_depth = max((len(path) - len(root) for path in roots if path[:len(root)] == root), default=0)
            depth = st.selectbox(tr('View depth'), [None, *range(1, max_depth + 1)], help=tr('Number of hierarchy levels displayed beneath the current root.'), format_func=lambda value: tr('Full tree') if value is None else format_message('{levels} level(s) below root', levels=value), key=f'depth_{taxonomy}_{root}')
            include_holdings = st.checkbox(tr('Show individual assets beneath labels'),
                help=tr('Show the assets contributing to each label, including ETF constituents when fund breakdown is enabled.'),
                key='exposure_control_holdings')
            show_paths = st.checkbox(tr('Show classification paths'), help=tr('Show the taxonomy breadcrumb for each category.'), key='exposure_control_paths')
    if view != 'selected_labels':
        with chart_settings:
            chart_type = st.selectbox(tr('Chart'), ['Sunburst', 'Treemap', 'Bar', 'Pie'], format_func=option_labels(), help=tr('Choose how the selected analysis is visualized.'), key='exposure_control_chart')
    chart_exposures = exposures
    if show_tickers and view.startswith('taxonomy:') and include_holdings and chart_type not in {'Bar', 'Pie'}:
        chart_exposures = with_asset_tickers(exposures, holdings)
    if view == "selected_labels":
        render_label_comparison(chart_exposures, classifications, targets=targets, portfolio_value=total, valuation_complete=all_missing == 0,
                                performance=performance, performance_percent=performance_percent, measure=measure, equity=equity, complete=complete,
                                ticker_holdings=holdings if show_tickers else None)
    else:
        def display_nodes(rows):
            if view.startswith('taxonomy:'):
                nodes = aggregate(rows, classifications, taxonomy=taxonomy, root=root, depth=depth,
                                  include_holdings=include_holdings and chart_type not in {'Bar', 'Pie'})
            else:
                dimension = 'holding' if view == 'holding' else view.removeprefix('metadata:')
                nodes = aggregate_dimension(rows, dimension, show_tickers=show_tickers)
                nodes.loc[nodes.parent_id.eq(''), 'label'] = 'Selected holdings'
                if dimension == 'bucket_id':
                    leaves = nodes.depth.eq(1)
                    nodes.loc[leaves, 'label'] = nodes.loc[leaves, 'label'].map(lambda value: _category_label(value, category_paths))
                    nodes['path'] = [(label,) if path else () for label, path in zip(nodes.label, nodes.path)]
            return sort_allocation_nodes(nodes)

        nodes = display_nodes(chart_exposures)
        chart_nodes = nodes
        if not complete:
            known = chart_exposures.assign(value=chart_exposures.value.fillna(0.))
            chart_nodes = display_nodes(known)
        with st.container(key='exposure_theme_results'):
            chart_area, table_area = st.columns([1, 1.3], gap='large', vertical_alignment='center')
        if nodes.empty:
            st.info(tr("No positive valued allocation is available for this selection."))
        else:
            root_value = nodes.iloc[0]["value"]
            if chart_nodes.iloc[0]['value'] <= 0 and targets is None and not exposures.value.lt(0).any():
                st.info(tr("The selected hierarchy root has no positive valued allocation."))
            else:
                st.caption(tr("Allocation is relative to the selected category."))
                if exposures.value.lt(0).any() or len(nodes) > 300:
                    from portfolio_app.interface.views.exposure.portfolio_exposure_ui import signed_chart
                    with chart_area:
                        st.caption(tr('Signed contributions') if exposures.value.lt(0).any() else tr('Largest contributions; all rows remain in the table.'))
                        signed_chart(chart_nodes.loc[chart_nodes.is_leaf, ['label', 'value']], 'label', 'value', 'exposure_theme_signed')
                elif chart_nodes.iloc[0]["value"] > 0:
                    figure = bar_chart(chart_nodes) if chart_type == "Bar" else pie_chart(chart_nodes) if chart_type == "Pie" else hierarchy_chart(chart_nodes, chart_type)
                    if not complete:
                        figure.update_traces(hovertemplate='%{label}<br>Known amount: %{value:,.2f}<extra></extra>')
                    figure.update_layout(height=400, uniformtext=None, margin=dict(t=12, b=12, l=12, r=12))
                    chart_key = 'exposure_theme_chart_' + sha256(repr((view, root, depth, include_holdings)).encode()).hexdigest()[:16]
                    with chart_area:
                        st.plotly_chart(chart_hover(figure), width='stretch', key=chart_key, config=chart_config())
                        if chart_type in {'Sunburst', 'Treemap'} and view.startswith('taxonomy:'):
                            categories = {row.node_id: tuple(row.path) for row in nodes.itertuples() if row.kind == 'category'}
                            categories[nodes.iloc[0].node_id] = root[:-1] if root else ()
                            sync_chart_category(chart_key, categories, root_key, event_name=f'plotly_{chart_type.lower()}click')
                else:
                    st.info(tr("This selection has no current allocation. Its targets are shown below."))
                if view.startswith("taxonomy:"):
                    st.caption(tr("Parent rows include their descendants."))
                total_label = f"{nodes.iloc[0]['label']} — total" if view.startswith("taxonomy:") else "Selected holdings — total"
                allocation_total(total_label, root_value)
                allocation = hierarchy_table(nodes, show_paths=show_paths)
                if not complete:
                    allocation['Allocation %'] = float('nan')
                if market:
                    allocation['% of portfolio equity'] = allocation.Value * 100 / equity if complete and equity and equity > 0 else float('nan')
                def measure_totals(measure):
                    if view.startswith("taxonomy:"):
                        return taxonomy_measure(measure, classifications, taxonomy=taxonomy, root=root, depth=depth,
                                                include_holdings=include_holdings and chart_type not in {"Bar", "Pie"})
                    return dimension_measure(measure, "holding" if view == "holding" else view.removeprefix("metadata:"))

                if targets is not None:
                    totals = target_totals(measure_totals(targets.known), measure_totals(targets.missing), key="node_id")
                    allocation = add_target_columns(allocation, nodes.loc[nodes["parent_id"] != "", "node_id"].tolist(), totals,
                                                    portfolio_value=total, valuation_complete=all_missing == 0)
                    target_caption(valuation_complete=all_missing == 0)
                if performance is not None:
                    performance_measures = [measure_totals(measure) for measure in performance.measures()]
                    allocation = add_performance_column(allocation, nodes.loc[nodes["parent_id"] != "", "node_id"].tolist(),
                                                    performance_measures, key="node_id", percent=performance_percent)
                label_config = {}
                if view == "holding" and names:
                    label_set = "labels" if "labels" in names else "sector" if "sector" in names else names[0]
                    allocation["Labels"] = [asset_badges(classifications, json.loads(node.node_id)[1][0], label_set)
                                            for node in nodes.loc[nodes["parent_id"] != ""].itertuples()]
                    label_config["Labels"] = badge_column("Labels", taxonomy_colors(classifications, label_set))
                table_area.dataframe(change_columns(allocation, percent=["Performance"] if performance_percent else [], points=["Gap (pp)"]), column_order=['Category', 'Value', 'Allocation %', *(['Labels'] if 'Labels' in allocation else []), *(['Classification path'] if show_paths else []), *(['% of portfolio equity'] if market else [])], hide_index=True, width="stretch", height="content", column_config={
                    "Category": "Investment" if view == "holding" else "Category",
                    "Classification path": st.column_config.TextColumn(help=tr("Full breadcrumb within the selected taxonomy.")),
                    "Value": st.column_config.NumberColumn(format=money_format()),
                    "Allocation %": st.column_config.NumberColumn(format="%.2f %%"),
                } | label_config | target_column_config() | performance_column_config(percent=performance_percent))


def render_source_positions(selected, valued, names, classifications, show_tickers, performance_percent, dimensions, *, allocation=None):
    displayed_classifications = ['labels'] if 'labels' in names else names
    table = selected.sort_values("portfolio_weight", ascending=False, kind="stable", na_position="last").copy()
    if 'within_bucket_target' in table:
        bucket_values = valued.groupby('bucket_id').current_value_reporting.agg(lambda values: values.sum() if values.notna().all() else float('nan'))
        if allocation is not None:
            bucket_values = pd.Series({b.id: (rows.current_value_reporting.sum() if rows.current_value_reporting.notna().all() else float('nan'))
                for b in allocation.buckets for rows in [valued.loc[valued.bucket_id.isin(allocation.descendants(b.id))]]})
        table['Current bucket %'] = 100 * table.current_value_reporting / table.bucket_id.map(bucket_values).replace(0, float('nan'))
        table['Target bucket %'] = table.within_bucket_target * 100
        if allocation is not None:
            table.loc[table.bucket_id.map(allocation.flexible), 'Target bucket %'] = float('nan')
    table["name"] = table["name"].map(display_name)
    for name in names:
        table[f"classification:{name}"] = table["id"].map(lambda asset_id: describe(classifications, asset_id, name))
    if "labels" in displayed_classifications:
        table["classification:labels"] = table["id"].map(lambda asset_id: asset_badges(classifications, asset_id, "labels"))
    table["portfolio_weight"] *= 100
    columns = ["id", "name", "shares", "ticker", "quote_currency", "current_price", "fx_to_reporting", "current_value_reporting", "portfolio_weight", *dimensions]
    if "target_allocation" in table and table["target_allocation"].notna().any():
        table["target_allocation"] *= 100
        columns.insert(columns.index("portfolio_weight") + 1, "target_allocation")
    if table["acquisition_price"].notna().any():
        table["Performance"] = table.return_pct.where(table.unrealized_gain_reporting.notna()) if performance_percent else table.unrealized_gain_reporting
        performance_columns = ["Performance"]
        if "acquisition_currency" in table:
            performance_columns.append("acquisition_currency")
        columns[columns.index("shares"):columns.index("shares")] = performance_columns
        columns += ["acquisition_price", "cost_basis", "performance_note"]
    columns += [f"classification:{name}" for name in displayed_classifications]
    if 'within_bucket_target' in table:
        columns += ['Current bucket %', 'Target bucket %']
    if 'holdings_confirmed_on' in table:
        columns += ['holdings_confirmed_on']
    if 'quantity_unit' in table and table.quantity_unit.ne('').any():
        columns += ['quantity_unit']
    manual = table.price_status.eq('manual')
    if st.checkbox(tr("Show price details"), key="exposure_show_price_details", help=tr("Quote timestamps, FX status and valuation notes")):
        if manual.any():
            saved_dates = table.get('manual_price_date')
            table.loc[manual, 'price_observed_at'] = saved_dates.loc[manual] if saved_dates is not None else ''
        sources = [valuation_sources(valued, key) for key in table.position_id]
        # Choose temporary table labels without overwriting user dimensions.
        def extra(label, values):
            name = tr(label)
            while name in table:
                name += ' '
            table[name] = values
            return name
        prices = extra('Price source', [
            describe_source(source.price) if not fixed and pd.notna(price) else ''
            for source, fixed, price in zip(sources, manual, table.current_price)])
        rates = extra('Exchange rate source', [
            describe_source(source.fx) if status != 'identity' and pd.notna(rate) else ''
            for source, status, rate in zip(sources, table.fx_status, table.fx_to_reporting)])
        columns += ["price_status", prices, "price_observed_at", "price_age_hours", "fx_status", rates,
                    "fx_observed_at", "fx_age_hours", "valuation_note"]
    if 'bucket_id' in dimensions:
        paths = category_labels(allocation) if allocation else {}
        table['bucket_id'] = table.bucket_id.map(lambda value: _category_label(value, paths))
    st.dataframe(change_columns(table[columns], percent=["Performance"] if performance_percent else [], points=["Gap (pp)"]), hide_index=True, width="stretch", height="content", column_config={
        "bucket_id": "Portfolio category", "id": None, "name": "Investment", "ticker": "Ticker" if show_tickers else None, "shares": st.column_config.NumberColumn(tr('Quantity'), help=tr('Number of held units, including fractional quantities.'), format='%.10f'),
        'Current bucket %': st.column_config.NumberColumn(tr('Current (% of category)'), help=tr('Current position value divided by the current value of its category.'), format='%.2f %%'),
        'Target bucket %': st.column_config.NumberColumn(tr('Target (% of category)'), help=tr('Desired share of this position’s assigned category.'), format='%.2f %%'),
        'holdings_confirmed_on': 'Holdings last confirmed', 'quantity_unit': 'Quantity unit',
        "quote_currency": "Currency", "fx_to_reporting": None,
        "price_observed_at": "Price observation date",
        "current_value_reporting": st.column_config.NumberColumn(tr("Current value"), help=tr('Current quantity multiplied by its price and converted to the portfolio currency where available.'), format=money_format()),
        "portfolio_weight": st.column_config.NumberColumn(tr("Selected weight (%)"), help=tr('Share of the currently selected exposure, normalized within that selection.'), format="%.2f %%"),
        "target_allocation": st.column_config.NumberColumn(tr("Target allocation (% of whole portfolio)"), help=tr('Desired position value as a share of the entire portfolio.'), format="%.2f %%"),
        "current_price": st.column_config.NumberColumn(tr("Price (quote currency)"), help=tr('Current price per unit in the listing’s trading currency.'), format="%.4f"),
        "acquisition_price": st.column_config.NumberColumn(tr("Average buy-in per unit"), help=tr('Average recorded purchase cost per held unit, including known purchase fees.'), format="%.6f"),
        "acquisition_currency": st.column_config.TextColumn(tr("Buy-in currency"), help=tr('Currency of recorded purchase costs; it may differ from the live quote currency.')),
        "cost_basis": st.column_config.NumberColumn(tr("Cost basis (buy-in currency)"), help=tr('Recorded average purchase cost multiplied by the quantity held.'), format="%.2f"),
        "performance_note": st.column_config.TextColumn(tr("Performance details"), help=tr('Reasons performance is incomplete or undefined, such as missing purchase cost or currency.')),
    } | {f"classification:{name}": (badge_column("Labels", taxonomy_colors(classifications, name)) if name == "labels" else
                                    "AI theme" if name == "ai" else name.replace("_", " ").title()) for name in names} | performance_column_config(percent=performance_percent))
    if manual.any():
        note = 'Manual valuations use their saved unit price and date.'
        if (~manual & table.price_observed_at.ne('')).any():
            note += ' Provider prices use the latest available close and may be delayed.'
        st.caption(note)
    else:
        st.caption(tr("Latest available daily close · Prices may be delayed"))
