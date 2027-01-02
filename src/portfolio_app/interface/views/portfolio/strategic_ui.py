"""Overview with a single authoritative category scope."""
from portfolio_app.interface.shared.language import control_labels, format_message, option_labels, tr
from portfolio_app.interface.shared.chart_hover import chart_hover

from portfolio_app.interface.shared.currency_display import money, currency_symbol
from portfolio_app.interface.shared.ui_help import column_help
from hashlib import sha256
from html import escape
import json

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from portfolio_app.interface.shared.charts import chart_config

from portfolio_app.settings import GAIN_COLOR, LOSS_COLOR
from portfolio_app.interface.shared.charts import hatch_foregrounds, hierarchy_chart, sort_allocation_nodes, strategic_colors, style_figure
from portfolio_app.interface.shared.chart_navigation import sync_chart_category
from portfolio_app.interface.views.positions.position_list import render_overview_positions
from portfolio_app.interface.views.studies.futures_position_ui import render_future_position
from portfolio_app.interface.shared.display_names import ambiguous_position_labels
from portfolio_app.interface.shared.list_ui import ListColumn, frame_rows, render_list
from portfolio_app.interface.shared.presentation import value_metric
from portfolio_app.interface.shared.number_format import percentage, return_percent
from portfolio_app.performance.performance import position_performance, summarize_performance
from portfolio_app.derivatives.option_presentation import option_combinations
from portfolio_app.portfolio.strategic import allocation_positions, allocation_chart_nodes, bucket_paths, category_labels, bucket_positions, strategic_summary, strategic_tree, strategic_performance


def _allocation_legs(selection, combinations, *, market):
    """Show the signed inputs to each displayed total without assigning leg targets."""
    if not combinations:
        return {}
    values = selection.current_value_reporting
    total = values.sum() if values.notna().all() else None
    legs = selection.loc[selection.instrument_type.eq('option')].set_index('position_id', drop=False)
    amount = 'Exposure' if market else 'Value'
    share = '% of exposure' if market else 'Current (%)'
    result = {}
    for parent, members in combinations.items():
        if parent not in legs.index:
            continue
        rows = []
        for pid in members:
            leg = legs.loc[pid]
            value = leg.current_value_reporting
            value = float(value) if pd.notna(value) else None
            quantity = leg.get('contracts', leg.shares)
            rows.append({'id': 'contract:' + pid, 'position_id': pid,
                         'Category': leg.get('option_contract', leg['name']),
                         'subtitle': f'{tr("Contracts")} · {quantity:g}', amount: value,
                         share: 100 * value / total if total and total > 0 and value is not None else None})
        result[parent] = rows
    return result


def render_strategic_overview(valued, config, *, open_position=None, percent=False, on_toggle_gain=None, edit_position=None, position_context="overview", analytics=None, exposure_result=None, future=None, data_dir=None, leverage_enabled=True, open_exposure_targets=None, open_capital_targets=None, invest_in_category=None, current_valued=None, automatic_history=False, show_sold_positions=False, history_holdings=None, journal=None, observation_snapshot=None, input_revisions=None):
    from portfolio_app.workspace.display_preferences import load_preferences, save_overview_view
    from portfolio_app.portfolio.holdings import DataError
    modes = ['Allocation', 'Performance', *(['Analytics'] if analytics else [])]
    selected_view = st.session_state.get('strategic_view')
    if data_dir is not None and not selected_view:
        try:
            saved_view = load_preferences(data_dir).overview_view
            if saved_view in modes:
                selected_view = saved_view
        except DataError as exc:
            st.caption(str(exc))
    selected_view = selected_view or 'Allocation'
    def remember_view():
        if data_dir is not None:
            try:
                save_overview_view(data_dir, st.session_state['strategic_view'])
            except (DataError, OSError) as exc:
                st.warning(str(exc))
    if (data_dir is not None and st.session_state.get('strategic_view') == 'Performance'
            and st.session_state.get('strategic_historical_open')):
        from portfolio_app.interface.views.history.portfolio_snapshot_ui import render_date_view
        from portfolio_app.portfolio.positions import read_snapshot
        from portfolio_app.ledger.account_journal import load_journal
        if history_holdings is None:
            history_holdings = read_snapshot(data_dir / 'holdings.csv').holdings
        if journal is None:
            journal, _ = load_journal(data_dir)
        render_date_view(data_dir, config, history_holdings, valued, journal, observation_snapshot,
                         journal_revision=input_revisions[1] if input_revisions else None)
        return
    if 'unrealized_gain_reporting' not in valued:
        valued = position_performance(valued)
    from portfolio_app.studies.futures import funded_strategy_positions
    valued = funded_strategy_positions(valued, future, config)
    has_strategy = (future is not None and future.reference_capital_eur is not None) or bool(valued.attrs.get('investment_members'))
    paths = bucket_paths(config)
    names = {b.id: b.name for b in config.buckets} | {'unassigned': 'Unassigned'}
    labels = control_labels({'': tr('Portfolio'), 'unassigned': tr('Unassigned')}, category_labels(config))
    # Unassigned can retain closed-history gains even with no current value.
    options = ['', *[b.id for b in config.buckets], 'unassigned']
    key = 'strategic_category'
    if st.session_state.get(key, '') not in options:
        st.session_state[key] = ''
    bucket = st.session_state.get(key, '')
    crumbs = ['', *paths[bucket]]
    if bucket:
        with st.container(horizontal=True, vertical_alignment='center', gap='small'):
            for index, node in enumerate(crumbs):
                if index:
                    st.caption('›')
                st.button(names.get(node, 'Portfolio'), help=tr('Navigate to this category and show its holdings and allocation.'), key=f'strategic_crumb_{node}', type='tertiary',
                          disabled=node == bucket, on_click=lambda node=node: st.session_state.update({key: node}))
    else:
        # Reserve the breadcrumb row so scope changes replace the metrics at the same Streamlit paths.
        st.empty()
    with st.container(key='tour_overview_scope'):
        navigation, back = st.columns([5, 1], vertical_alignment='bottom')
        bucket = navigation.selectbox(tr('Category'), options, help=tr('Choose the category to inspect; figures use that category’s current holdings.'), key=key,
            format_func=labels.get)
        back.button(tr('Up one level'), help=tr('Open the parent of the current selection.'), disabled=not bucket, width='stretch',
                    on_click=lambda: st.session_state.update({key: paths[bucket][-2] if len(paths[bucket]) > 1 else ''}))
        scope = names.get(bucket, 'Portfolio')
        selected = bucket_positions(valued, config, bucket)
        from portfolio_app.derivatives.futures_valuation import summarize_freshness
        freshness = summarize_freshness(selected)
        subtotal = float(selected.current_value_reporting.sum())
        missing = int(selected.current_value_reporting.isna().sum())
        whole = float(valued.current_value_reporting.sum())
        performance = summarize_performance(selected)
        bucket_ids = ({''} if bucket == 'unassigned' else config.descendants(bucket)) if bucket else None

    scoped_future = future
    if future is not None and bucket:
        assigned = future.bucket_id if future.bucket_id in config.descendants() else ''
        if assigned not in bucket_ids:
            scoped_future = None
    history = None
    if data_dir is not None:
        from portfolio_app.interface.views.history.history_ui import prepare_portfolio_history
        from portfolio_app.portfolio.positions import read_snapshot
        from portfolio_app.portfolio.holdings import DataError
        try:
            if history_holdings is None:
                history_holdings = read_snapshot(data_dir / 'holdings.csv').holdings
            history = prepare_portfolio_history(data_dir, history_holdings, journal=journal, observation_snapshot=observation_snapshot,
                journal_revision=input_revisions[1] if input_revisions else None,
                config=config,bucket=bucket,displayed=valued, current_valued=current_valued if current_valued is not None else valued,
                include_points=selected_view == 'Performance',
                annualized=selected_view == 'Performance')
        except (DataError,ValueError,OSError) as exc:
            st.caption(str(exc))
    from portfolio_app.performance.history_scope import can_start_history_chart
    has_history = history is not None and (history['view'].useful or
        can_start_history_chart(history['journal'], history['scope']))
    measure = 'Capital allocation'
    view_controls = st.container(horizontal=True, vertical_alignment='center', gap='medium', key='overview_view_controls')
    with view_controls:
        mode = st.segmented_control(tr('Overview view'), modes, format_func=option_labels(), help=tr('Switch between allocation, performance and available portfolio analytics. Your choice is remembered for this portfolio.'), default=selected_view, key='strategic_view', on_change=remember_view, selection_mode='single', required=True, label_visibility='collapsed')
    if mode != 'Performance' or not has_history:
        columns = st.columns([2, 1, 1] if exposure_result is not None and leverage_enabled else [2, 1])
        first, share = columns[:2]
        second = columns[2] if len(columns) == 3 else None
        share.metric(tr('Portfolio share'), percentage(100 * subtotal / whole) if not missing and valued.current_value_reporting.notna().all() and whole else '—',
                     help=tr('Selected capital as a share of all owned capital, including a funded futures strategy. Excludes debt and any legacy unfunded settlement adjustment.'))
        with first:
            twr_help = ''
            if percent and history and history['view'].all_result.time_weighted_reasons:
                from portfolio_app.interface.views.history.history_data_ui import brief_reasons, readable_reasons
                reasons = readable_reasons(data_dir, history['journal'], history['scope'],
                    history['view'].all_result.time_weighted_reasons)
                twr_help = brief_reasons(reasons)
            if percent and history and history['view'].all_result.twr_option_estimate:
                twr_help = tr('Estimated TWR uses recorded option premiums where closing prices were missing.')
            if percent and performance.cash_only and not has_history:
                twr_help = 'A cash balance alone cannot establish an investment return.'
            value_metric(exposure_result.net_equity if exposure_result is not None and not bucket else subtotal,
                         performance, missing=missing, percent=percent, key='overview_value',
                         on_toggle_gain=on_toggle_gain,
                         label=tr('Category value' if bucket else 'Portfolio value') if exposure_result is not None else None,
                         funded_gain=exposure_result is not None, strategy_gain=has_strategy, freshness=freshness, freshness_rows=selected,
                         known=history.get('current_gain') if history else None,
                         twr=history['view'].all_result.time_weighted if history else None,
                         twr_help=twr_help, balance_only=performance.cash_only and not has_history,
                         twr_estimated=history['view'].all_result.estimated if history else False)
            if percent and history and history['view'].all_result.time_weighted is None:
                from portfolio_app.interface.views.history.history_data_ui import render_return_inputs
                render_return_inputs(data_dir, history['journal'], history['scope'], history['observations'],
                    history['revision'], history['view'].all_result.time_weighted_reasons,
                    history['key']+'allocation_twr_', indexed=history['calculation'].observations)
        if second is not None:
            with second:
                from portfolio_app.interface.views.exposure.portfolio_exposure_ui import render_equity_exposure_metric
                render_equity_exposure_metric(exposure_result, market=True, bucket_ids=bucket_ids, freshness=freshness, freshness_rows=selected)

    if mode == 'Analytics':
        analytics(selected.loc[selected.position_id.ne('future:overlay')], scope, scoped_future, bool(bucket))
        return
    if mode == 'Performance':
        # The statement always covers the portfolio, including when the selected
        # category has no dated records of its own.
        source = history['journal'] if history else journal
        if source and (source.events or any(book.active for book in source.securities)
                       or (history and history['view'].useful)):
            from portfolio_app.interface.views.history.portfolio_snapshot_ui import open_date_view
            view_controls.button(tr('Holdings and daily change'), key='historical_portfolio_open', type='tertiary',
                                 icon=':material/calendar_month:', on_click=open_date_view,
                                 args=(history['view'].all_end if history else None,))
        if has_history:
            from portfolio_app.interface.views.history.history_ui import render_portfolio_history
            render_portfolio_history(data_dir,history,label='Category value' if bucket else 'Portfolio value',
                                     percent=percent,on_toggle_gain=on_toggle_gain,automatic=automatic_history, input_revisions=input_revisions)
        elif history is not None:
            from portfolio_app.interface.views.history.history_data_ui import brief_reasons, readable_reasons
            reasons = history['view'].all_result.value_reasons
            detail = brief_reasons(readable_reasons(data_dir, history['journal'], history['scope'], reasons))
            st.caption(tr('History chart needs two dated valuations.'), help=detail or
                       'Review the selected holdings in Positions → History for missing transactions or valuations.')
        if source and source.option_strategies:
            from portfolio_app.interface.views.positions.position_ui import request_option_position
            scope = config.descendants(bucket) if bucket and bucket != 'unassigned' else {''}
            available = [s for s in source.option_strategies if not bucket or s.bucket_id in scope]
            if available:
                from portfolio_app.interface.shared.command_menu import command_menu
                with command_menu(tr('Option strategies'), key='performance_options_menu'):
                    period = (history['view'].requested_start, history['view'].today) if history else (None,None)
                    for strategy in available:
                        st.button(strategy.name,key='performance_option_'+strategy.id, width='stretch', on_click=request_option_position,
                                  args=(strategy,), kwargs={'period': period})
        with st.container(key='tour_performance'):
            if history is None:
                table = strategic_performance(valued, config, bucket)
            else:
                from portfolio_app.performance.gain_comparison import known_category_performance
                from portfolio_app.interface.shared.currency_display import reporting_currency
                table = known_category_performance(valued, history_holdings,
                    config, history['journal'], history['observations'],
                    current_valued if current_valued is not None else valued, bucket, target=reporting_currency(),
                    calculation=history['calculation'], current_values=history['current_values'])
            heading = st.empty()
            if history is not None:
                chart_help = ('Gain includes supported recorded income and retained closed holdings. '
                              'Return is cumulative time-weighted return over the full supported history. '
                              'The selected chart period does not limit the comparison. Current category membership applies, '
                              'and unsupported account splits remain unavailable.')
                measure_help = 'TWR uses dated valuations and cash flows. Gain shows supported monetary subtotals.'
            else:
                chart_help = 'Compares the available purchase costs and valuations of the current holdings in each category.'
                measure_help = 'Gain and return use the purchase costs available for the displayed holdings.'
            measure = st.segmented_control(tr('Chart measure'), ['Return (%)', 'Gain'], format_func=option_labels(), help=measure_help,
                required=True, default='Gain', key='strategic_performance_measure') or 'Gain'
            chart_percent = measure == 'Return (%)'
            basis = ('TWR over recorded history' if chart_percent else 'total known gain to date') if history is not None else 'current holdings'
            heading.markdown(format_message('**Category comparison · {basis}**', basis=basis), help=chart_help)
            available = table.dropna(subset=[measure]).sort_values(measure)
            if not available.empty:
                hover = [[money(row["Cost"]), money(row["Gain"], signed=True),
                          return_percent(row['Return (%)']) if pd.notna(row['Return (%)']) else 'Unavailable',
                          row['Coverage'], row['Status']] for _, row in available.iterrows()]
                figure = style_figure(go.Figure(go.Bar(x=available[measure], y=available.Category, orientation='h',
                    marker_color=[LOSS_COLOR if row[measure] < 0 else GAIN_COLOR for _, row in available.iterrows()],
                    text=[return_percent(value) if chart_percent else money(value, signed=True) for value in available[measure]], textposition='auto',
                    customdata=hover, hovertemplate='%{y}<br>' + ('TWR' if history is not None else 'Return') + ': %{customdata[2]}<br>Gain: %{customdata[1]}<br>Capital basis: %{customdata[0]}<br>Coverage: %{customdata[3]} · %{customdata[4]}<extra></extra>')))
                figure.update_layout(height=max(260, 36 * len(available)), xaxis_title=measure, margin=dict(l=12, r=12, t=40, b=30))
                st.plotly_chart(chart_hover(figure), width='stretch', config=chart_config(fullscreen=True), key='category_performance_chart')
                from portfolio_app.interface.shared.freshness_ui import render_comparison_freshness
                render_comparison_freshness(valued, table.attrs.get('valuation_members', {}),
                    available.Category.tolist())
            elif chart_percent and table['Gain'].notna().any():
                st.caption(tr('TWR unavailable') if history is not None else tr('Return unavailable'), help=tr('Choose Gain to see supported monetary results.'))
            elif performance.cash_only:
                st.caption(tr('N/A · Cash balance'), help=tr('Purchase-based return needs a recorded acquisition or conversion basis. Interest is separate.'))
            elif chart_percent:
                st.caption(tr('TWR unavailable'), help=tr('Requires dated valuations and cash flows for the selected category.'))
            else:
                st.caption(tr('Gain unavailable'), help=tr('Requires comparable purchase costs and valuations for the selected category.'))
        return
    else:
        with st.container(key='overview_allocation'):
            chart_column, table_column = st.columns([1, 1.3], gap='large', vertical_alignment='top')
            with table_column:
                if exposure_result is not None and leverage_enabled:
                    # Recover sessions left with no selection by the former toggle behavior.
                    if st.session_state.get('strategic_allocation_measure', 'Market exposure') is None:
                        st.session_state['strategic_allocation_measure'] = 'Market exposure'
                    measure = st.segmented_control(tr('Allocation measure'), ['Market exposure', 'Capital allocation'], format_func=option_labels(),
                        default='Market exposure', required=True, key='strategic_allocation_measure', label_visibility='collapsed',
                        help=tr('Exposure compares market exposure shares with target percentages. Capital compares invested value with target percentages.'))
            from portfolio_app.exposure.exposure_presentation import exposure_positions, companion_nodes
            market = measure == 'Market exposure'
            plotted = exposure_positions(valued, exposure_result, future) if market else valued
            plotted_selection = bucket_positions(plotted, config, bucket) if market else selected
            partial = market and plotted_selection.current_value_reporting.isna().any()
            chart_positions = exposure_positions(valued, exposure_result, future, known_only=True) if partial else plotted
            if partial:
                from portfolio_app.interface.views.exposure.portfolio_exposure_ui import render_exposure_coverage
                scoped_rows = exposure_result.exposures.loc[exposure_result.exposures.source_position_id.isin(plotted_selection.position_id)]
                render_exposure_coverage(scoped_rows, plotted)
                st.caption(tr('Chart and Known exposure show only resolved contributions. Total exposure stays unavailable for affected rows.'))
            combinations = option_combinations(valued)
            plotted = allocation_positions(plotted, combinations)
            chart_positions = allocation_positions(chart_positions, combinations, known_only=True) if partial else plotted
            with chart_column:
                chart_selection = bucket_positions(chart_positions, config, bucket) if partial or combinations else plotted_selection
                values = chart_selection.current_value_reporting
                signed = values.lt(0).any()
                has_chart = signed or values.gt(0).any()
                if has_chart:
                    allocation_tree = strategic_tree(chart_positions, config, bucket)
                    nodes = allocation_chart_nodes(allocation_tree, config, signed=signed)
                    nodes['navigation_hint'] = [
                        '<br>Open ' + escape(names[group]) if group else '' for group in nodes.drill_group
                    ]
                    categories = {row.node_id: row.path[-1] for row in nodes.itertuples() if row.kind == 'category' and row.path}
                    promoted = nodes.loc[nodes.drill_group.ne('')]
                    categories.update(zip(promoted.node_id, promoted.drill_group))
                    positions = {row.node_id: json.loads(row.node_id)[2] for row in nodes.itertuples()
                                 if row.kind == 'holding' and not row.drill_group}
                if signed:
                    from portfolio_app.interface.views.exposure.portfolio_exposure_ui import signed_chart
                    amount = 'Exposure' if market else 'Value'
                    chart_key = 'strategic_exposure_chart' if market else 'signed_capital_chart'
                    table = nodes.rename(columns={'current_value': amount})
                    signed_chart(table, 'label', amount, chart_key, fullscreen=True, navigable=True)
                elif has_chart:
                    tree = companion_nodes(sort_allocation_nodes(nodes), future)
                    figure = hierarchy_chart(tree, 'Sunburst', preserve_order=True)
                    reference = allocation_tree
                    if market or bucket:
                        capital = allocation_positions(valued, combinations) if market else plotted
                        reference = strategic_tree(capital, config)
                    colors = dict(zip(reference.node_id, strategic_colors(reference, config)))
                    position_colors = {json.loads(row.node_id)[2]: colors[row.node_id] for row in reference.itertuples() if row.kind == 'holding'}
                    linked_color = position_colors.get(future.proxy_position_id) if future else None
                    shades, patterns = [], []
                    for row in tree.itertuples():
                        derivative = row.kind == 'holding' and json.loads(row.node_id)[2] == 'future:overlay'
                        shade = colors.get(row.node_id, '#7b8493')
                        shades.append(linked_color if derivative and linked_color else shade)
                        patterns.append('/' if derivative else '')
                    figure.update_traces(maxdepth=3, hovertext=tree.navigation_hint.tolist(), insidetextorientation='auto', marker_colors=shades,
                        leaf=dict(opacity=1),
                        marker_pattern=dict(shape=patterns, fillmode='overlay', bgcolor=shades,
                                            fgcolor=hatch_foregrounds(shades), fgopacity=1, size=8, solidity=.12),
                        hovertemplate='%{label}<br>' + currency_symbol() + '%{value:,.2f}<br>%{customdata[0]:.2%} of ' + ('selected market exposure' if market else escape(scope)) + '%{hovertext}<extra></extra>')
                    figure.update_layout(height=420, uniformtext=None, margin=dict(t=10, b=10, l=10, r=10))
                    if partial:
                        figure.update_traces(hovertemplate='%{label}<br>Known exposure: ' + currency_symbol() + '%{value:,.2f}%{hovertext}<extra></extra>')
                    signature = sha256(repr((config, list(plotted.position_id), bucket, market)).encode()).hexdigest()[:16]
                    chart_key = f'strategic_chart_{signature}'
                    st.plotly_chart(chart_hover(figure), width='stretch', height=420, theme='streamlit', key=chart_key, config=chart_config(fullscreen=True))
                    parent = paths[bucket][-2] if len(paths[bucket]) > 1 else ''
                    categories[tree.loc[tree.parent_id.eq(''), 'node_id'].iloc[0]] = parent
                    categories[''] = parent
                else:
                    st.info(tr('No positive exposure in this category.') if market else tr('No priced holdings in this category.') if missing else tr('No current holdings in this category.'))
                if has_chart:
                    sync_chart_category(chart_key, categories, key, positions=positions,
                        event_name='plotly_click' if signed else 'plotly_sunburstclick',
                        open_position=lambda pid: render_future_position(future, data_dir) if pid == 'future:overlay' else open_position(pid) if open_position else None)
            with table_column, st.container(key='overview_allocation_summary'):
                title = tr('Market exposure' if market else 'Allocation')
                with st.container(horizontal=True, vertical_alignment='center', key='overview_allocation_heading'):
                    st.markdown(f'**{title}**', width='stretch', help=(
                        tr('Market exposure includes signed futures notional and leveraged fund exposure.')
                        if market else tr('Capital allocated to each category, including futures investment equity. Uses capital allocation targets.')))
                    target_controls = st.container(width='content')
                    from portfolio_app.workspace.display_preferences import load_preferences, save_allocation_view
                    preference_key = f'strategic_flat_table_{data_dir}'
                    flat_default = st.session_state.get(preference_key)
                    if flat_default is None:
                        try:
                            flat_default = bool(data_dir and load_preferences(data_dir).allocation_view == 'All investments')
                        except DataError:
                            flat_default = False
                    def remember_layout():
                        if data_dir:
                            save_allocation_view(data_dir, 'All investments' if st.session_state[preference_key] else 'By category')
                    flat = st.checkbox(tr('Flatten groups'), value=flat_default, key=preference_key,
                        on_change=remember_layout, width='content',
                        help=tr('List and sort all investments in this scope together. The chart keeps its category hierarchy.'))
                from portfolio_app.interface.views.portfolio.target_dialog import request_target_edit
                def edit_targets():
                    request_target_edit(data_dir, config, bucket, market=market,
                        exposure_result=exposure_result, displayed_positions=valued)
                if not market and open_capital_targets is not None:
                    with target_controls:
                        st.button(tr('Edit targets'), icon=':material/edit:', key='overview_capital_targets',
                                  on_click=edit_targets, type='tertiary', help=tr('Edit targets for this category.'))
                if not market and invest_in_category and bucket in config.descendants():
                    from portfolio_app.interface.shared.planning_ui import open_category_targets
                    with st.container(horizontal=True):
                        st.button(tr('Invest in this category'), key='strategic_invest_category', type='tertiary',
                                  on_click=invest_in_category, args=(bucket,))
                        if config.flexible(bucket):
                            st.button(tr('Buy and sell priorities'), type='tertiary',
                                      on_click=open_category_targets, args=(bucket,))
                        st.button(tr('Category settings'), type='tertiary', on_click=open_category_targets,
                                  args=(bucket,), kwargs={'settings': True})
                table = strategic_summary(plotted, config, bucket,
                    flat=flat, hierarchy=not flat, identities=True,
                    known_exposure=chart_positions.set_index('position_id').current_value_reporting if partial else None)
                if partial:
                    table['Status'] = table.Status.replace('Missing price', 'Partial exposure: see unresolved assets above.')
                target_help = {}
                if market:
                    table = table.rename(columns={'Value': 'Exposure', 'Current (%)': '% of exposure'})
                    from portfolio_app.exposure.exposure_target_presentation import TARGET_COLUMN_HELP
                    target_help = TARGET_COLUMN_HELP
                if market:
                    from portfolio_app.exposure.exposure_target_presentation import TARGET_COLUMN_HELP, render_market_target_summary
                    target_table = render_market_target_summary(exposure_result, config, data_dir, bucket,
                                                                open_targets=edit_targets if open_exposure_targets is not None else None, controls=target_controls,
                                                                composition_table=table, combinations=combinations,
                                                                open_composition=edit_targets if open_capital_targets is not None else None, flat=flat)
                    if target_table is not None:
                        table = target_table
                        target_help = {**TARGET_COLUMN_HELP, 'Target (%)': 'Saved target share within this scope. A percentage comparison does not require a total exposure multiple.'}
                    else:
                        table[['Target (%)', 'Gap (pp)']] = float('nan')
                # Hide closed members only after computing targets and scope totals.
                # Their history and planned targets remain part of the portfolio.
                if not show_sold_positions:
                    sold = set(valued.loc[valued.shares.eq(0), 'position_id'])
                    table = table.loc[~table.position_id.isin(sold)].copy()
                identity_columns = {'row_id', 'parent_id', 'position_id', 'category_id'}
                for col in table:
                    if col not in {'Category', 'Status', 'Assigned category', 'Account'} | identity_columns:
                        table[col] = pd.to_numeric(table[col], errors='coerce')
                # Keep row qualifications on hover instead of a sparse Status column.
                table['Row details'] = table['Status'].replace({
                    'Unresolved constituents': 'Market exposure is known; some underlying constituents are unresolved.',
                    'Unassigned': 'No strategic category assigned.',
                    'Missing price': 'Missing valuation; percentages are unavailable.',
                    'Empty': 'No current holdings.'})
                columns = [column for column in table if column not in {'Status', 'Row details'} | identity_columns |
                           ({'Target exposure', 'Gap'} if market else set()) |
                           {'Assigned category', 'Account'}]
                rows = frame_rows(table, id_column='row_id')
                # Resolve only visible positions, after filtering sold holdings.
                qualified = ambiguous_position_labels(
                    (r['id'], r['Category'], r['Category'], r.get('Account'))
                    for r in rows if r['position_id'])
                legs = _allocation_legs(plotted_selection, combinations, market=market)
                children = {}
                roots, positions = [], {}
                for row in rows:
                    if row['position_id']:
                        if row['id'] in qualified:
                            row['Category'] = qualified[row['id']]
                        elif row.get('Account') and row['Account'] != row['Category']:
                            row['Row details'] = ' · '.join(filter(None, (row['Row details'], row['Account'])))
                        row['subtitle'] = row.get('Assigned category', '')
                        positions[row['id']] = row['position_id']
                        if contracts := legs.get(row['position_id']):
                            row['openOnSelect'] = True
                            children[row['id']] = contracts
                            positions.update({leg['id']: leg['position_id'] for leg in contracts})
                    if not flat and row['parent_id']:
                        children.setdefault(row['parent_id'], []).append(row)
                    else:
                        roots.append(row)
                def open_allocation_row(event):
                    pid = positions.get(event['id'])
                    if pid == 'future:overlay':
                        render_future_position(future, data_dir)
                    elif pid and open_position:
                        open_position(pid)
                render_list(roots, [ListColumn(column, 'Investment' if flat and column == 'Category' else f'% of {scope}' if column == 'Current (%)' else column,
                            wrap=column == 'Category', tooltip='Row details' if column == 'Category' else '',
                            secondary='subtitle' if column == 'Category' else '',
                            help=target_help.get(column, column_help(column, scope=scope)), numeric=column != 'Category', signed=column in {'Gap', 'Gap (pp)'}, color_signed=False) for column in columns],
                            key='strategic_allocation_table', context=f'{position_context}_{bucket}_{measure}_{flat}',
                            title=title, default_sort='% of exposure' if market else 'Value',
                            children=children or None, on_open=open_allocation_row)
    st.subheader(tr('Positions'))
    visible = selected if show_sold_positions else selected.loc[selected.shares.ne(0)]
    render_overview_positions(visible, config, context=f'overview_{position_context}_{bucket}', scope=scope,
                              open_position=open_position, edit_position=edit_position, future=scoped_future,
                              open_future=lambda: render_future_position(scoped_future, data_dir))

    if exposure_result is not None and not bucket:
        from portfolio_app.interface.views.exposure.portfolio_exposure_ui import render_capital_reconciliation
        with st.expander(tr('Portfolio value reconciliation')):
            render_capital_reconciliation(exposure_result, actual=bool(valued.attrs.get('actual_accounts')) and future is None)

    from portfolio_app.interface.views.portfolio.target_dialog import render_target_dialog
    render_target_dialog(data_dir, manage_capital=open_capital_targets, manage_exposure=open_exposure_targets)
