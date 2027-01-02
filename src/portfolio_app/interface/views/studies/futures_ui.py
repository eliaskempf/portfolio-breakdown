"""Interactive futures overlay, separate from funded-asset targets."""
from portfolio_app.interface.shared.language import control_labels, format_message, option_labels, tr
from portfolio_app.interface.shared.chart_hover import chart_hover
from hashlib import sha256
from dataclasses import replace

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from portfolio_app.interface.shared.display_names import position_names
from portfolio_app.interface.shared.money import euros
from portfolio_app.interface.shared.charts import chart_config

from portfolio_app.studies.futures import CONTRACTS, futures_scenarios, summarize_future
from portfolio_app.interface.views.studies.futures_market_ui import render_market_reference, render_price_provenance
from portfolio_app.interface.views.studies.benchmark_notices import publisher_notice, source_detail
from portfolio_app.studies.study_market import BENCHMARKS
from portfolio_app.studies.futures_workspace import save_sandbox, switch_to_fmwn
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.studies.futures_reference import ECB_URL, IBKR_URL, load_references, refresh_references



def render_futures(valued, data_dir, position, revision, *, allocation=None, funds=(), leverage=None):
    st.subheader(format_message('{instrument} · {contracts} futures',
        instrument=position.instrument, contracts=CONTRACTS[position.instrument][0]))
    if position.instrument == 'FMAE':
        st.info(tr('This saved mock is still FMAE. Switching starts FMWN at invented 500-point entry and mark prices, '
                'resets margin and futures-beta assumptions, and keeps a private backup of the old position.'))
        if st.button(tr('Start FMWN mock position')):
            try:
                switch_to_fmwn(data_dir, revision)
            except (DataError, OSError) as exc:
                st.error(str(exc))
            else:
                st.rerun()
    context = sha256(str(data_dir.resolve()).encode()).hexdigest()[:12]
    view = st.segmented_control(tr('Futures analysis'), ['Funding policies', 'Stress & history', 'Investment outcomes'], format_func=option_labels(),
                                default='Funding policies', required=True, key=f'futures_input_{context}_view_v3',
                                label_visibility='collapsed')
    stress_mode = None
    if view == 'Stress & history':
        stress_mode = st.radio(tr('Stress analysis'), ['Funding replay', 'Price scenarios'], format_func=option_labels(), horizontal=True,
                               key=f'futures_input_{context}_stress_mode')
    shock = stress_mode == 'Price scenarios'
    results_area = st.container()
    settings_area = st.container()
    try:
        reference = load_references(data_dir)
    except DataError as exc:
        st.warning(str(exc))
        reference = None

    beta_area = None
    if shock:
        with results_area:
            with st.container(horizontal=True, vertical_alignment='center'):
                st.markdown(tr('**Move the market**'), width='content')
                editor = st.popover(tr('Mock position'), help=tr('Inspect or edit the contract, prices and funded capital used by this scenario.'))
                save_area = st.container(horizontal=True, width='content', vertical_alignment='center')
            mode = st.radio(tr('Scenario'), ['Futures only; base holdings stay flat', 'Global market; both respond to assumed beta'], format_func=option_labels(),
                            key=f'futures_input_{context}_mode', horizontal=True)
            move_base = mode.startswith('Global')
            if move_base:
                beta_area = st.container()
            move = st.slider(tr('Market move from current price (%)'), -30., 30., 0., step=1., key=f'futures_input_{context}_move')
    else:
        editor = settings_area
        save_area = settings_area
        with settings_area:
            st.subheader(tr('Position, assumptions & data'))
            _render_references(data_dir, position, revision, context, reference)
    with editor:
        preview = _render_position(valued, data_dir, position, revision, allocation, funds, context, reference,
                                   shock=shock, beta_area=beta_area)
    if preview is None:
        if shock:
            results_area.warning(tr('Review the inputs in Mock position to calculate this scenario.'))
        return
    with save_area:
        _save_mock_position(data_dir, position, preview, revision, shock=shock)
    summary = summarize_future(valued, preview)
    from portfolio_app.exposure.portfolio_exposure import calculate_portfolio_exposure
    marked = calculate_portfolio_exposure(valued, funds, future=preview, allocation=allocation,
        liabilities=leverage.liabilities if leverage else (), fund_factors=leverage.fund_factors if leverage else ())
    if shock:
        with results_area:
            _render_price_scenarios(data_dir, context, reference, preview, summary, marked, move, move_base)
        return
    with settings_area:
        from portfolio_app.interface.views.exposure.portfolio_exposure_ui import render_saved_collateral
        render_saved_collateral(position)
        with st.expander(tr('Portfolio effect')):
            _render_portfolio_effect(preview, summary, marked)
    with results_area:
        from portfolio_app.interface.views.studies.futures_assumptions_ui import render_shared_assumptions
        # Standalone cash belongs above outcome charts; it is not the funding-study reserve.
        with (results_area if view == 'Investment outcomes' else settings_area):
            assumptions, provenance = render_shared_assumptions(preview, data_dir, context, reference, settings_area)
        if assumptions is None:
            return
        if view == 'Investment outcomes':
            outcome = st.radio(tr('Investment analysis'), ['Collateral & savings', 'Historical quarters'], format_func=option_labels(), horizontal=True,
                               key=f'futures_input_{context}_outcome')
            st.caption(tr('Standalone investment comparison · no top-ups or re-entry after a model exit.'))
            if outcome == 'Historical quarters':
                from portfolio_app.interface.views.studies.futures_history_ui import render_historical
                render_historical(preview, data_dir, context, assumptions, settings_area)
            else:
                from portfolio_app.interface.views.studies.futures_comparison_ui import render_comparison
                render_comparison(preview, assumptions, provenance, summary.base_value)
            return
        if view == 'Funding policies':
            from portfolio_app.interface.views.studies.futures_funding_ui import render_funding
            render_funding(preview, assumptions, provenance, data_dir, context, settings_area)
            return
        if stress_mode == 'Funding replay':
            from portfolio_app.interface.views.studies.futures_funding_ui import render_funding
            render_funding(preview, assumptions, provenance, data_dir, context, settings_area, stress=True)
            return


def _render_references(data_dir, position, revision, context, reference):
    with st.expander(tr('ECB and IBKR reference data')):
        ecb_url = ECB_URL
        if reference:
            if reference.get('ecb_source') == BENCHMARKS['EUR'][2]:
                ecb_url = reference['ecb_source']
            observed = reference.get('ibkr_observed')
            st.caption(format_message('€STR {estr_rate:.3%} · Reference date {estr_reference_date} · IBKR margins observed '
                '{fetched_at}. Snapshots do not update automatically.',
                estr_rate=reference['estr_rate'], estr_reference_date=reference['estr_reference_date'],
                fetched_at=observed[:10] if observed else tr('Unknown')),
                help=' · '.join([publisher_notice('EUR'), source_detail(reference.get('rate_provenance'))]))
        else:
            st.info(tr('No published reference snapshot saved. Inputs below are hypothetical until you load one.'))
        st.markdown(format_message('[ECB €STR]({ecb_url}) · [IBKR Ireland futures margins]({ibkr_url})',
            ecb_url=ecb_url, ibkr_url=IBKR_URL))
        if st.button(tr('Refresh ECB / IBKR reference data')):
            try:
                with st.spinner(tr('Reading published rates and margins…')):
                    refresh_references(data_dir)
            except (OSError, ValueError) as exc:
                st.error(format_message('Refresh failed; existing snapshot retained. {exc}', exc=exc))
            else:
                if position.instrument == 'FMWN':
                    st.session_state[f'futures_input_{context}_published'] = True
                st.rerun()
    render_market_reference(data_dir, position, revision)


def _render_position(valued, data_dir, position, revision, allocation, funds, context, reference, *, shock, beta_area):
    key = f'futures_input_{context}_{revision}_'
    with (st.container() if shock else st.expander(tr('Mock position'))):
        from portfolio_app.portfolio.strategic import category_labels
        labels = control_labels({'': tr('Unassigned')}, category_labels(allocation) if allocation else {})
        choices = ['', *sorted(allocation.descendants())] if allocation else ['']
        bucket_id = st.selectbox(tr('Futures strategy category'), choices, index=choices.index(position.bucket_id) if position.bucket_id in choices else 0, format_func=labels.get, key=key + 'bucket')
        from portfolio_app.funds.etf import matching_fund
        names = position_names(valued, account='always')
        companions = {'': 'None · keep index constituents unresolved'}
        for row in valued.to_dict('records'):
            fund = matching_fund(row, funds)
            if fund and fund.equity_fund:
                companions[row['position_id']] = names[row['position_id']]
        if position.proxy_position_id and position.proxy_position_id not in companions:
            companions[position.proxy_position_id] = 'Unavailable saved companion · review selection'
        proxy_position_id = st.selectbox(tr('Companion ETF / holdings proxy'), list(companions),
            index=list(companions).index(position.proxy_position_id), format_func=companions.get,
            key=key + 'proxy', help=tr('Choose an ETF tracking the same index. Its holdings approximate the future’s company, sector and geographic exposure; weights and dates may differ from the index.'))
        left, middle, right = st.columns(3)
        contracts = left.number_input(tr('Signed contracts'), min_value=-10000, max_value=10000,
            value=position.contracts, step=1, key=key + 'contracts', help=tr('Positive = long; negative = short; zero removes exposure.'))
        entry = middle.number_input(tr('Entry price (points)'), min_value=0.05, value=float(position.entry_price),
                                    step=0.05, format='%.2f', key=key + 'entry')
        mark = right.number_input(tr('Current mock price (points)'), min_value=0.05, value=float(position.mark_price),
                                 step=0.05, format='%.2f', key=key + 'mark')
        render_price_provenance(position, entry, mark)
    with (st.container() if shock else st.expander(tr('Margin assumptions'))):
        published = st.checkbox(tr('Use published IBKR overnight margins'), value=bool(reference) and position.instrument == 'FMWN',
            disabled=not reference or position.instrument != 'FMWN', key=f'futures_input_{context}_published')
        side = 'short' if contracts < 0 else 'long'
        use_reference = published and reference is not None and position.instrument == 'FMWN'
        initial_value = reference[f'{side}_initial'] if use_reference else position.margin_per_contract
        maintenance_value = reference[f'{side}_maintenance'] if use_reference else (position.maintenance_per_contract if position.maintenance_per_contract is not None else position.margin_per_contract)
        left, right = st.columns(2)
        source_key = f"{side}_{reference['fetched_at']}" if use_reference else 'custom'
        margin = left.number_input(tr('Initial margin per contract (€)'), min_value=0., value=float(initial_value),
                                   step=100., key=key + source_key + '_margin', disabled=bool(use_reference))
        maintenance = right.number_input(tr('Maintenance margin per contract (€)'), min_value=0., value=float(maintenance_value),
                                   step=100., key=key + source_key + '_maintenance', disabled=bool(use_reference))
        collateral = position.collateral_budget  # Legacy position metadata; analysis cash is shared below.
        if position.instrument == 'FMWN':
            st.caption(tr('Published mode uses the IBKR overnight margin for the selected contract direction. '
                       'Account-specific offsets and future changes are excluded.'))
        else:
            st.caption(format_message('{instrument} uses custom margin assumptions.', instrument=position.instrument))
        base_beta = st.session_state.get(key+'base_beta', position.base_beta)
        future_beta = st.session_state.get(key+'future_beta', position.futures_beta)
        if beta_area is not None:
            left, right = beta_area.columns(2)
            base_beta = left.number_input(tr('Base portfolio beta (assumption)'), min_value=-3., max_value=3.,
                                          value=float(position.base_beta), step=.05, key=key+'base_beta',
                                          help=tr('Sensitivity of funded base holdings to the selected global market move.'))
            future_beta = right.number_input(tr('Futures beta (assumption)'), min_value=-3., max_value=3.,
                                             value=float(position.futures_beta), step=.05, key=key+'future_beta',
                                             help=tr('Sensitivity of the futures price to the same global market move.'))
    with (st.container() if shock else st.expander(tr('Strategy capital & lifetime gains'))):
        reference_capital = st.number_input(tr('Reference capital (€)'), min_value=0.01, value=position.reference_capital_eur,
            key=key + 'reference_capital', help=tr('Dedicated cash not already recorded in other holdings. Leave blank for a legacy unfunded overlay.'))
        net_funding = st.number_input(tr('Net additional funding (€)'), value=float(position.net_funding_eur), key=key + 'net_funding')
        closed_pnl = st.number_input(tr('Previous contracts P&L (€)'), value=float(position.closed_pnl_eur), key=key + 'closed_pnl')
        fees = st.number_input(tr('Lifetime transaction fees (€)'), min_value=0., value=float(position.fees_eur), key=key + 'fees')
        st.caption(tr('Value = reference capital + net additional funding + previous and active contract P&L − fees. '
                   'Net funding is extra deposits minus withdrawals; it changes value, not gain. '
                   'Return always uses fixed reference capital. Cash earns 0%. No transaction ledger is required. '
                   'Standalone Starting cash is an independent analysis input.'))
        st.caption(tr('To roll: save the old contract’s closing mark and fees, close it below, then enter the new contract. '
                   'Closing preserves cash and moves its P&L into Previous contracts P&L. '
                   'Updating a mark never resets lifetime gains. This model does not simulate automatic liquidation.'))
        if st.button(tr('Close saved contract and retain cash'), disabled=position.reference_capital_eur is None or not position.contracts):
            from portfolio_app.studies.futures import close_contract
            try:
                save_sandbox(data_dir, close_contract(position), revision)
            except (DataError, OSError) as exc:
                st.error(str(exc))
            else:
                st.rerun()
    try:
        preview = replace(position, contracts=contracts, entry_price=entry, mark_price=mark, margin_per_contract=margin,
                          collateral_budget=collateral, base_beta=base_beta, futures_beta=future_beta,
                          maintenance_per_contract=maintenance, bucket_id=bucket_id, proxy_position_id=proxy_position_id,
                          reference_capital_eur=reference_capital, net_funding_eur=net_funding,
                          closed_pnl_eur=closed_pnl, fees_eur=fees)
    except DataError as exc:
        st.error(str(exc))
        return
    return preview


def _save_mock_position(data_dir, position, preview, revision, *, shock):
    changed = preview != position
    if (changed or not shock) and st.button(tr('Save mock position'), type='primary', key='futures_save',
            help=tr('Save the current contract, capital, margin and beta assumptions in this sandbox.')):
        try:
            if position.reference_capital_eur is not None and position.contracts and preview.contracts != position.contracts:
                raise DataError('Close the saved contract first to preserve its P&L before changing contract count.')
            save_sandbox(data_dir, preview, revision)
        except (DataError, OSError) as exc:
            st.error(str(exc))
        else:
            st.session_state['futures_saved_notice'] = True
            st.rerun()
    if st.session_state.pop('futures_saved_notice', False):
        st.success(tr('Mock position saved in this sandbox.'))
    if changed:
        st.caption(tr('Unsaved mock position'), help=tr('The scenario uses these edits. Save to use them across the sandbox and after restart.'))


def _render_portfolio_effect(preview, summary, marked):
    columns = st.columns(4)
    columns[0].metric(tr('Base holdings value'), euros(summary.base_value))
    columns[1].metric(tr('Cumulative futures P&L'), euros(preview.lifetime_gain))
    columns[2].metric(tr('Net equity'), euros(marked.net_equity), delta=euros(preview.lifetime_gain))
    columns[3].metric(tr('Signed futures exposure'), euros(preview.notional))
    from portfolio_app.interface.views.exposure.portfolio_exposure_ui import render_equity_exposure_metric
    render_equity_exposure_metric(marked)
    st.caption(tr('Current equity exposure uses classified funded assets plus signed futures notional. Cash contributes zero. '
               'Integrated beta is unavailable without suitable underlying beta coverage. Scenario beta inputs remain illustrative.'))
    for issue in marked.issues:
        st.warning(issue)
    if summary.missing_prices:
        st.warning(format_message('{missing_prices} held positions have missing valuations. Whole-portfolio equity, leverage and '
            'beta are unavailable; futures P&L remains calculable.',
            missing_prices=summary.missing_prices))
    elif summary.equity is not None and summary.equity <= 0:
        st.warning(tr('Simulated net equity is zero or negative. Leverage and beta ratios are undefined.'))
    if preview.reference_capital_eur is None and summary.base_value is not None and preview.collateral_budget > summary.base_value:
        st.warning(tr('The collateral budget exceeds the base portfolio value. It is not added as new capital.'))


def _render_price_scenarios(data_dir, context, reference, preview, summary, marked, move, move_base):
    from portfolio_app.interface.views.studies.futures_assumptions_ui import render_shock_assumptions
    gain_col, equity_col, shortfall_col = st.columns(3)
    gain = gain_col.empty()
    equity = equity_col.empty()
    shortfall = shortfall_col.empty()
    if marked.net_equity is None:
        equity_col.caption(tr('Incomplete portfolio valuation'))
    breakdown = equity_col.popover(tr('Starting portfolio'), key=f'futures_shock_portfolio_{context}', on_change='rerun',
                                      help=tr('Inspect the funded positions, futures exposure and debt before the selected move.'))
    if breakdown.open:
        with breakdown:
            _render_portfolio_effect(preview, summary, marked)
            table = marked.exposures[['asset_name', 'source_position_id', 'value', 'exposure_reporting', 'status']].copy()
            table.columns = ['Investment', 'Source position', 'Funded value (EUR)', 'Equity exposure (EUR)', 'Coverage']
            table['Exposure / net equity (%)'] = table['Equity exposure (EUR)'] / marked.denominator * 100 if marked.denominator and marked.exposure_complete else float('nan')
            st.dataframe(table, hide_index=True, width='stretch')
            from portfolio_app.interface.views.exposure.portfolio_exposure_ui import render_capital_reconciliation
            render_capital_reconciliation(marked)
    with shortfall_col.popover(tr('Collateral assumptions'), help=tr('Adjust the starting cash and maintenance margin used to estimate a shortfall.')):
        st.caption(format_message('Maintenance margin at the current mark · {maintenance_margin}',
            maintenance_margin=euros(preview.maintenance_margin)))
        assumptions = render_shock_assumptions(preview, data_dir, context, reference)
    if assumptions is None:
        st.warning(tr('Review Collateral assumptions to calculate the shortfall.'))
        return
    moves = sorted({*range(-30, 31), move})
    curve = futures_scenarios(summary, preview, [value / 100 for value in moves], move_base=move_base,
                              assumptions=assumptions, portfolio_result=marked)
    selected = curve.iloc[moves.index(move)]
    gain.metric(tr('Additional futures gain / loss'), euros(selected['Additional futures P&L (EUR)']))
    equity.metric(tr('Scenario net equity'), euros(None if pd.isna(selected['With futures (EUR)']) else selected['With futures (EUR)']))
    shortfall.metric(tr('Illustrative collateral shortfall'), euros(selected['Illustrative collateral shortfall (EUR)']))
    values = gain_col.popover(tr('Scenario values'), key=f'futures_shock_values_{context}', on_change='rerun',
                              help=tr('See gains, equity and collateral shortfalls across market moves.'))
    if values.open:
        with values:
            points = sorted({-30, -20, -10, -5, 0, 5, 10, 20, 30, move})
            st.dataframe(curve.iloc[[moves.index(point) for point in points]], hide_index=True, width='stretch')
    figure = go.Figure()
    if marked.net_equity is not None:
        for label, color in [('Without futures (EUR)', '#94a3b8'), ('With futures (EUR)', '#5470c6')]:
            figure.add_scatter(x=curve['Market move (%)'], y=curve[label], name=label.removesuffix(' (EUR)'),
                               mode='lines', line=dict(color=color, width=3))
        figure.update_yaxes(title='Portfolio equity (€)', tickprefix='€')
    else:
        figure.add_scatter(x=curve['Market move (%)'], y=curve['Cumulative futures P&L (EUR)'],
                           name='Cumulative futures P&L', mode='lines')
        figure.update_yaxes(title='Futures P&L (€)', tickprefix='€')
    figure.add_vline(x=move, line_dash='dot', line_color='#94a3b8')
    figure.update_layout(height=340, margin=dict(l=10, r=10, t=15, b=10),
                         xaxis_title='Move from current market (%)', legend=dict(orientation='h', y=1.12))
    st.plotly_chart(chart_hover(figure), width='stretch', config=chart_config(zoom=True))
    with st.expander(tr('How this price shock works')):
        multiplier = CONTRACTS[preview.instrument][1]
        st.markdown(format_message('Additional futures gain or loss = signed contracts × €{multiplier:g} per point × (scenario '
            'price − current mark). In Futures only, the selected move applies directly to the mark. In '
            'Global market, the futures beta scales that move. The base portfolio beta scales the change in'
            ' funded holdings.',
            multiplier=multiplier))
        st.markdown(tr('Scenario net equity includes the shocked base holdings, dedicated strategy capital and cumulative futures P&L, '
                    'less recorded EUR debt. Cumulative futures P&L includes previous contracts and the open contract at the '
                    'scenario price, after recorded lifetime fees. Debt stays fixed.'))
        st.markdown(tr('Illustrative shortfall = max(0, stressed maintenance margin − starting cash − cumulative futures P&L at the scenario price). '
                    'Starting cash comes from Collateral assumptions. The multiplier stresses current maintenance margin. '
                    'With price scaling enabled, margin also changes in proportion to the futures price. '
                    'An instantaneous shock accrues no financing or new fees and does not model broker liquidation.'))
        st.markdown(format_message('[{instrument} contract information at Eurex]({contracts})',
            instrument=preview.instrument, contracts=CONTRACTS[preview.instrument][2]))
