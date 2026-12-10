"""Signed exposure displays and opt-in settings; calculations stay in pure modules."""
from portfolio_app.interface.shared.language import column_labels, control_labels, format_message, preferences, tr
from portfolio_app.interface.shared.number_format import signed_percent
from portfolio_app.interface.shared.chart_hover import chart_hover
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from portfolio_app.interface.shared.money import euros, format_money
from portfolio_app.interface.shared.removal_ui import confirm_removal
from portfolio_app.interface.shared.charts import chart_config

from portfolio_app.interface.shared.charts import style_figure
from portfolio_app.exposure.exposure_targets import ExposureTargets, exposure_gaps, load_exposure_targets, save_exposure_targets
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.funds.leverage_settings import LeverageSettings, load_leverage_settings, save_leverage_settings, requires_leverage
from portfolio_app.portfolio.strategic import category_labels


def render_exposure_coverage(rows, sources, *, field='market_exposure_reporting'):
    """Explain unavailable exposure separately from source price/FX coverage."""
    missing = rows.loc[rows[field].isna()]
    if missing.empty:
        return
    st.caption(tr('Partial exposure'), help=tr('Known contributions remain visible. Total-exposure shares and leverage ratios need complete coverage.'))
    details = missing[['source_position_id', 'asset_name', 'status']].drop_duplicates().copy()
    names = sources.set_index('position_id')['name']
    details['source_position_id'] = details.source_position_id.map(names)
    details['status'] = details.status.replace({
        'Unknown composition': 'Constituent exposure cannot be determined from its reported market value.',
        'Missing valuation': 'Source price or currency conversion is unavailable.',
    })
    with st.expander(tr('Exposure coverage details')):
        st.dataframe(details.rename(columns={'source_position_id': 'Source', 'asset_name': 'Unresolved asset',
            'status': 'Reason'}).head(20), hide_index=True, width='stretch')
        if len(details) > 20:
            st.caption(tr('First 20 unresolved entries. Full details are available in Exposure provenance.'))
        st.caption(tr('A known fund price does not establish exposure for every constituent. Unresolved amounts are neither zero nor missing ETF prices.'))


def render_equity_exposure_metric(result, *, market=False, bucket_ids=None, freshness=None, freshness_rows=None):
    from portfolio_app.interface.shared.metric_interactions import toggle_metric_value
    gross = st.session_state.get('exposure_multiple_mode', 'net') == 'gross'
    value = result.selected_multiple(bucket_ids, gross=gross, market=market)
    if market:
        if bucket_ids is None:
            label = tr('Portfolio leverage · gross' if gross else 'Portfolio leverage · net')
        else:
            label = tr('Category leverage · gross' if gross else 'Category leverage · net')
        action = tr('Show net market exposure' if gross else 'Show gross market exposure')
    else:
        label = tr('Gross equity exposure' if gross else 'Net equity exposure')
        action = tr('Show net equity exposure' if gross else 'Show gross equity exposure')
    text = '—' if value is None else format_message('{value:.2f}×', value=value)
    calculation = ''
    if value is not None and bucket_ids is None:
        amount = result.market_amount(gross=gross) if market else result.gross_exposure if gross else result.net_exposure
        calculation = format_message('{amount} exposure / {equity} net equity = {value:.4f}×. ',
                                     amount=format_money(amount, result.reporting_currency),
                                     equity=format_money(result.net_equity, result.reporting_currency), value=value)
    from portfolio_app.interface.shared.freshness_ui import render_freshness
    from portfolio_app.derivatives.futures_valuation import summarize_freshness
    def render(rows):
        current_freshness = summarize_freshness(rows) if rows is not None else freshness
        with st.container(key='equity_exposure_metric'):
            st.metric(label, text,
                      help=calculation+tr('Click to switch net/gross. Net offsets longs and shorts; gross adds absolute exposures before offsets. '
                           'Exposure / selected capital, including allocated futures cash and cumulative P&L. '
                           'Futures contribute contract notional to exposure; their allocated cash is counted only in capital. '
                           'Portfolio debt is included only at portfolio scope; category leverage is unavailable with unassigned debt. '
                           'Physical assets and crypto count; cash contributes zero exposure.'))
            if current_freshness and current_freshness[0]:
                st.caption(current_freshness[0], help=current_freshness[1])
    render_freshness(freshness_rows, render)
    def toggle():
        st.session_state['exposure_multiple_mode'] = 'net' if gross else 'gross'
    toggle_metric_value(label=action,
                        on_toggle=toggle, container_key='equity_exposure_metric', interaction_key='equity_exposure')


def render_saved_collateral(future):
    with st.expander(tr('Saved position collateral')):
        cols = st.columns(3)
        cols[0].metric(tr('Saved initial margin'), euros(future.margin))
        cols[1].metric(tr('Saved maintenance margin'), euros(future.maintenance_margin))
        cols[2].metric(tr('Strategy cash balance') if future.reference_capital_eur is not None else tr('Sandbox collateral assumption'),
                       euros(future.capital_value if future.reference_capital_eur is not None else future.collateral_budget))
        st.caption(tr('A funded strategy owns its dedicated cash plus lifetime gains; cash earns 0%. No broker eligibility or liquidation model is implied. '
                   'Legacy collateral assumptions and standalone Starting cash do not create portfolio assets.'))


def render_capital_reconciliation(result, *, actual=False):
    if actual:
        st.caption(tr('Ordinary assets + account cash + unsettled claims − debt = net equity. Posted settlement is already in cash; collateral is an existing asset and notional is exposure only.'))
        st.dataframe(pd.DataFrame({'Capital component': ['Assets, cash and unsettled claims', 'Recorded debt / overdrafts', 'Net equity'],
            result.reporting_currency: [result.owned_assets, -result.liabilities if result.liabilities is not None else None, result.net_equity]}), hide_index=True, width='stretch')
        return
    st.caption(tr('Owned holdings + funded futures strategy + legacy mock settlement adjustment − liabilities = net equity. '
               'The funded strategy includes its dedicated cash and lifetime gains once. Notional is never wealth.'))
    st.dataframe(pd.DataFrame({'Capital component': ['Owned assets', 'Funded futures strategy', 'Mock settlement adjustment', 'Recorded liabilities', 'Net equity'],
        result.reporting_currency: [result.owned_assets, result.futures_capital_value, result.settlement_adjustment, -result.liabilities if result.liabilities is not None else None, result.net_equity]}),
        hide_index=True, width='stretch')


def signed_chart(table, label, measure, key, *, fullscreen=False, navigable=False):
    selected = table.dropna(subset=[measure])
    if selected.empty:
        st.info(tr('No complete values to chart for this selection.'))
        return
    if len(selected) > 30:
        st.caption(tr('Chart: 30 largest absolute exposure contributions. The table retains every row; percentages are not renormalized.'))
        selected = selected.loc[selected[measure].abs().nlargest(30).index]
    figure = style_figure(go.Figure(go.Bar(x=selected[measure].tolist(), y=list(range(len(selected))), orientation='h',
        ids=selected.node_id.tolist() if navigable else None,
        hovertext=selected.navigation_hint.tolist() if navigable else None,
        customdata=selected[label].tolist(),
        marker_color=['#b84655' if v < 0 else '#5470c6' for v in selected[measure]],
        hovertemplate='%{customdata}<br>%{x:,.2f}' + ('%{hovertext}' if navigable else '') + '<extra></extra>')))
    figure.update_yaxes(tickmode='array', tickvals=list(range(len(selected))), ticktext=selected[label].tolist())
    figure.update_xaxes(title=measure, zeroline=True, zerolinewidth=2, zerolinecolor='#888888')
    figure.update_layout(height=max(260, min(900, len(selected)*32)), margin=dict(l=10, r=10, t=40 if fullscreen else 10, b=35))
    st.plotly_chart(chart_hover(figure), key=key, width='stretch', config=chart_config(fullscreen=fullscreen))


def render_company_move(result, rows):
    from portfolio_app.exposure.exposure_presentation import company_move
    panel = st.expander(tr('Company move'), key='exposure_company_open', on_change='rerun')
    if not panel.open:
        return
    with panel:
        candidates = rows.loc[rows.exposure_reporting.notna() & rows.exposure_reporting.ne(0)
                              & ~rows.status.str.contains('Unresolved|Unknown|Funding|Non-equity', case=False)]
        names = candidates.groupby('asset_id').asset_name.first().to_dict()
        if not names:
            st.info(tr('No identified company exposures in this selection.'))
            return
        asset = st.selectbox(tr('Company'), sorted(names, key=lambda key: names[key]), index=None,
            format_func=lambda key: names[key], key='exposure_company_move', placeholder=tr('Search for a company'))
        change = st.number_input(tr('Price change (%)'), min_value=-100., value=-5., step=1., key='exposure_company_change')
        if asset is not None:
            pnl, impact = company_move(result, asset, change, rows=rows)
            left, right = st.columns(2)
            left.metric(tr('Estimated P&L'), format_money(pnl, result.reporting_currency))
            right.metric(tr('Portfolio impact'), signed_percent(impact))
            sources = rows.loc[rows.asset_id.eq(asset)].copy()
            sources['Channel'] = sources.source_type.map(lambda kind: 'Futures proxy' if kind == 'future' else 'ETF holdings' if kind.startswith('etf_') else 'Direct holdings')
            table = sources.groupby('Channel').exposure_reporting.sum().rename(f'Exposure ({result.reporting_currency})').reset_index()
            table[f'Estimated P&L ({result.reporting_currency})'] = table[f'Exposure ({result.reporting_currency})'] * change / 100
            st.dataframe(table, hide_index=True, width='stretch')
        st.caption(tr('Identified exposure only. Isolated company price move with other prices and FX unchanged. Futures contribution uses approximate index weights; this is not a forecast of correlated market moves.'))


def _render_gap_table(gaps, config, scope, currency):
    from portfolio_app.interface.views.portfolio.target_dialog import target_table_height
    if not gaps.empty:
        gaps = gaps.sort_values('Desired (% equity)', ascending=False, kind='stable', ignore_index=True)
    visible = gaps.drop(columns=['Bucket ID', 'Owner ID', 'Position ID'], errors='ignore')
    if not gaps.empty and preferences().language != 'en':
        # Style generated labels by ID so user names and grid downloads keep their original text.
        owners = gaps['Owner ID'] if 'Owner ID' in gaps else gaps['Bucket ID']
        unassigned = owners.eq('') & gaps['Coverage'].eq('Unassigned')
        visible = visible.style.format({'Coverage': tr}, na_rep='')
        if 'Position ID' in gaps:
            unassigned &= gaps['Position ID'].eq('')
        elif scope and config.children(scope):
            direct = gaps.index[gaps['Bucket ID'].eq(scope)]
            if len(direct):
                name = next(b.name for b in config.buckets if b.id == scope)
                label = format_message('{category} · Direct investments', category=name)
                visible.format(lambda value: label, subset=(direct, ['Category']))
        if unassigned.any():
            visible.format(lambda value: tr('Unassigned'), subset=(gaps.index[unassigned], ['Category']))
    columns = column_labels('Category', 'Coverage')
    # An explicit empty format uses the grid's normal numeric renderer and takes precedence
    # over pandas' Styler strings, including for missing values and very small fractions.
    for key in ('Current (% equity)', 'Desired (% equity)', 'Current composition (%)', 'Desired composition (%)'):
        columns[key] = st.column_config.NumberColumn(tr(key), format='')
    for template in ('Current exposure ({currency})', 'Desired exposure ({currency})'):
        columns[template.format(currency=currency)] = st.column_config.NumberColumn(format_message(template, currency=currency), format='')
    columns[f'Gap ({currency})'] = st.column_config.NumberColumn(format_message('Gap ({currency})', currency=currency), format='',
        help=tr('Desired minus current exposure in reporting currency. A cash trade can require a different amount.'))
    columns['Gap (pp)'] = st.column_config.NumberColumn(tr('Gap (pp)'), format='',
        help=tr('Desired minus current exposure as a percentage of net equity.'))
    columns['Composition gap (pp)'] = st.column_config.NumberColumn(tr('Composition gap (pp)'), format='',
        help=tr('Desired minus current share of total exposure, in percentage points.'))
    st.dataframe(visible,
                 hide_index=True, width='stretch', height=target_table_height(gaps), row_height=35, column_config=columns)


def render_exposure_targets(directory, config, result, *, active_basis):
    st.subheader(tr('Exposure targets'))
    if config is None or not config.leaves():
        st.info(tr('Save strategic categories first to configure exposure targets using stable category IDs.'))
        return
    valid = True
    try:
        saved, revision = load_exposure_targets(directory, config)
        if saved and saved.weights == 'mixed':
            from portfolio_app.exposure.mixed_exposure_targets import validate_source_membership
            validate_source_membership(result, saved, config)
    except DataError as exc:
        valid = False
        st.warning(str(exc))
        try:
            saved, revision = load_exposure_targets(directory, config, validate=False)
            if saved and (saved.weights not in {'leaves', 'parent_relative', 'mixed'} or saved.universe not in {'equity', 'market'}):
                raise DataError('The saved exposure policy format is unsupported.')
        except DataError as read_error:
            st.error(str(read_error))
            return
    from portfolio_app.interface.views.portfolio.target_dialog import request_target_edit, render_target_dialog
    if saved:
        st.caption(format_message('{exposure} · {multiple:g}× whole-portfolio net equity',
            exposure=tr('Market exposure') if saved.universe == 'market' else tr('Equity exposure'), multiple=saved.multiple))
        labels = control_labels({'': tr('Portfolio')}, category_labels(config))
        scope = st.selectbox(tr('Target hierarchy'), list(labels), format_func=labels.get, key='exposure_control_target_hierarchy')
        try:
            gaps = exposure_gaps(result, saved, config, parent=scope)
            _render_gap_table(gaps, config, scope, result.reporting_currency)
        except DataError as exc:
            st.warning(str(exc))
        if valid:
            overlay = saved.policy == 'overlay_only'
            st.button(tr('Edit targets'), icon=':material/edit:', key='targets_edit_exposure',
                      help=tr('Change the total exposure multiple for the whole portfolio.') if overlay else None,
                      on_click=request_target_edit, args=(directory, config, '' if overlay else scope),
                      kwargs={'market': True, 'exposure_result': result, 'policy_settings': True})
    else:
        st.info(tr('Exposure targets are unset.'))
    with st.expander(tr('Configure exposure targets'), expanded=not saved or not valid):
        labels = category_labels(config)
        universe = st.selectbox(tr('Target exposure universe'), ['equity', 'market'], index=['equity', 'market'].index(saved.universe) if saved else 1,
            format_func={'equity': tr('Equity only'), 'market': tr('Total market (including physical assets and crypto)')}.__getitem__, key='exposure_control_universe_' + str(revision))
        conventions = ['leaves', 'parent_relative', 'mixed']
        mixed_owners = {b.parent for b in config.buckets if b.parent}
        mixed = result.capital.bucket_id.isin(mixed_owners).any() if 'bucket_id' in result.capital else False
        weights = st.selectbox(tr('Composition weights'), conventions, index=conventions.index(saved.weights) if saved else 2 if mixed else 1,
            format_func={'leaves': tr('Leaf shares of total exposure'), 'parent_relative': tr('Category shares within each parent'),
                'mixed': tr('Categories and investments within each parent')}.__getitem__, key='exposure_control_weights_' + str(revision))
        converting = saved is not None and (universe != saved.universe or weights != saved.weights)
        if converting:
            st.warning(tr('Review the replacement exposure policy before saving.'))
        if weights == 'mixed':
            from portfolio_app.interface.views.exposure.mixed_targets_ui import render_mixed_targets
            render_mixed_targets(directory, config, result, saved, revision, universe, valid=valid)
        else:
            _category_exposure_targets(directory, config, saved, revision, universe, weights, labels, converting, valid)
        if valid and saved and saved.policy == 'composition' and saved.weights == 'leaves':
            st.button(tr('Edit whole-portfolio leaf shares'), on_click=request_target_edit, args=(directory,config,''),
                      kwargs={'market':True,'exposure_result':result,'policy_settings':True,'whole_leaf_split':True},
                      help=tr('Set absolute shares of portfolio exposure, including branches with a zero current target.'))
        if saved and active_basis == 'exposure':
            st.caption(tr('To remove these targets, first switch the plan to category targets under Change planning policy.'))
        elif saved and confirm_removal('Clear exposure targets', scope=(directory, 'exposure targets', revision),
                             keep='Keep exposure targets',
                             consequence='Clearing removes the saved exposure policy, including its total multiple and target weights.'):
            try:
                if load_leverage_settings(directory)[0].active_basis == 'exposure':
                    raise DataError('Activate the capital policy before clearing the active exposure policy.')
                save_exposure_targets(directory, None, config, revision)
            except (DataError, OSError) as exc:
                st.error(str(exc))
            else:
                st.rerun()
    render_target_dialog(directory)


def _category_exposure_targets(directory, config, saved, revision, universe, weights, labels, converting, valid):
    leaves = sorted(config.leaves()) if weights == 'leaves' else [b.id for b in config.buckets]
    policy = st.selectbox(tr('Exposure policy'), ['composition', 'overlay_only'], index=(['composition', 'overlay_only'].index(saved.policy) if saved else None),
        format_func={'composition': tr('Category composition'), 'overlay_only': tr('Keep funded allocation; overlay in one category')}.__getitem__, key=f'exposure_target_{revision}_{universe}_{weights}' + '_policy')
    overlay_categories = sorted(config.descendants())
    overlay = st.selectbox(tr('Overlay destination (overlay-only policy)'), overlay_categories,
                          index=overlay_categories.index(saved.overlay_bucket) if saved and saved.overlay_bucket in overlay_categories else None,
                          format_func=labels.get, key=f'exposure_target_{revision}_{universe}_{weights}' + '_overlay') if policy == 'overlay_only' else ''
    if saved and valid and not converting and policy == saved.policy:
        if policy == 'overlay_only' and overlay and overlay != saved.overlay_bucket:
            if st.button(tr('Save overlay destination')):
                from dataclasses import replace
                try:
                    save_exposure_targets(directory, replace(saved, overlay_bucket=overlay), config, revision)
                except (DataError, OSError) as exc:
                    st.error(str(exc))
                else:
                    st.rerun()
        return
    if policy is None:
        return
    with st.form(f'exposure_target_form_{revision}_{universe}_{weights}_{policy}'):
        multiple = st.number_input(tr('Desired total exposure (× net equity)'), min_value=0., value=saved.multiple if saved else None, step=.05, key=f'exposure_target_{revision}_{universe}_{weights}' + '_multiple')
        if policy == 'composition':
            frame = pd.DataFrame({'Bucket ID': leaves, 'Category': [labels[x] for x in leaves],
                                  'Exposure composition (%)': [saved.composition.get(x, 0.)*100 if saved and not converting and saved.policy == 'composition' else None for x in leaves]})
            from portfolio_app.interface.shared.view_state import persistent_editor
            edited = persistent_editor(frame, key='exposure_composition_' + str(revision) + universe + weights, hide_index=True, disabled=['Bucket ID', 'Category'], width='stretch',
                column_config={'Exposure composition (%)': st.column_config.NumberColumn(min_value=0., max_value=100.)})
        save = st.form_submit_button(tr('Save exposure targets'), type='primary')
    if save:
        try:
            if multiple is None or policy is None:
                raise DataError('Choose an exposure policy and total multiple.')
            composition = {row['Bucket ID']: float(row['Exposure composition (%)']) for row in edited.to_dict('records') if pd.notna(row['Exposure composition (%)'])} if policy == 'composition' else {}
            if policy == 'composition' and len(composition) != len(leaves):
                raise DataError('Set every leaf composition explicitly, including zeros.')
            target = ExposureTargets(float(multiple), policy, {k: v/100 for k, v in composition.items()} if policy == 'composition' else {}, overlay or '' if policy == 'overlay_only' else '', version=2, universe=universe, weights=weights)
            save_exposure_targets(directory, target, config, revision)
        except (DataError, OSError) as exc:
            st.error(str(exc))
        else:
            st.rerun()


def render_leverage_editor(directory, valued, *, future=None, include_liabilities=True):
    label = 'Recorded liabilities & leveraged funds' if include_liabilities else 'Leveraged fund settings'
    section = st.expander(label, key='targets_leverage_records', on_change='rerun')
    if section.open:
        st.session_state['targets_leverage_records_loaded'] = True
    # Keep an opened form mounted so collapsing it preserves unsubmitted edits.
    if not st.session_state.get('targets_leverage_records_loaded'):
        return
    with section:
        from portfolio_app.interface.views.funds.leveraged_funds_ui import render_leveraged_funds
        if include_liabilities:
            from portfolio_app.interface.views.studies.liabilities_ui import render_liabilities
            render_liabilities(directory, future=future)
        render_leveraged_funds(directory, valued)


def target_policy_labels(config):
    return {'capital': 'Category targets' if config and config.buckets else 'Position targets',
            'exposure': 'Exposure targets'}


def render_policy_settings(directory, config, *, future=None):
    from dataclasses import replace
    panel = st.popover(tr('Change planning policy'), key='targets_change_policy', on_change='rerun',
                       help=tr('Choose between saved capital and exposure targets.'))
    if not panel.open:
        return
    settings, revision = load_leverage_settings(directory, future=future)
    with panel:
        with st.form('targets_policy_form_' + str(revision)):
            required = requires_leverage(settings, future)
            enabled = st.checkbox(tr('Enable leverage'), value=settings.enabled, disabled=required,
                                  help=tr('Enable separate targets for market or equity exposure, including leveraged holdings.'))
            if required:
                st.caption(tr('Existing futures, liabilities or fund factors require leverage controls.'))
            policies = target_policy_labels(config)
            basis = st.selectbox(tr('Targets used by plan'), list(policies), key=f'targets_policy_basis_{revision}', index=list(policies).index(settings.active_basis),
                                 format_func={key: tr(label) for key, label in policies.items()}.__getitem__, help=tr('Saving this choice sets which targets drive rebalancing.')) if settings.enabled else 'capital'
            save = st.form_submit_button(tr('Save active policy'))
        if save:
            try:
                if basis == 'exposure':
                    if config is None or load_exposure_targets(directory, config)[0] is None:
                        raise DataError('Save an exposure target policy first, then activate it.')
                    if not enabled:
                        raise DataError('Enable leverage to activate an exposure policy.')
                save_leverage_settings(directory, replace(settings, enabled=enabled, active_basis=basis), revision)
            except (DataError, OSError) as exc:
                st.error(str(exc))
            else:
                st.rerun()
