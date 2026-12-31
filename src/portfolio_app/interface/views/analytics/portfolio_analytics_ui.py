"""Analytics within Overview's existing category navigation and visual style."""
from portfolio_app.interface.shared.language import column_labels, control_labels, format_message, tr
from functools import cache
from hashlib import sha256

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.dialog_runtime import close_dialog_button
from portfolio_app.interface.shared.listing_picker import literal_label
from portfolio_app.interface.shared.visible_choices import select_scope
from portfolio_app.interface.views.analytics.risk_source_ui import history_notices, render_histories
from portfolio_app.interface.shared.chart_hover import chart_hover
from portfolio_app.interface.shared.charts import chart_config
from portfolio_app.interface.shared.company_tables import render_company_sources, render_company_totals
from portfolio_app.interface.shared.currency_display import money, reporting_currency
from portfolio_app.interface.shared.detail_panels import render_detail_panel, render_view_fragment

from portfolio_app.analytics.analytics import snapshot_analytics
from portfolio_app.interface.views.analytics.risk_updates import mounted_risk_current, view_risk
from portfolio_app.interface.views.analytics.metric_updates import view_metrics
from portfolio_app.interface.views.analytics.analytics_ui import benchmark_required, benchmark_name, context_key, data_quality_caption, display_value, fundamentals_refresh_reason, render_sources, risk_settings
from portfolio_app.interface.shared.charts import correlation_chart
from portfolio_app.exposure.company_analysis import load_company_analysis
from portfolio_app.interface.shared.display_names import instrument_name
from portfolio_app.analytics.fundamentals import Metric
from portfolio_app.portfolio.holdings import DataError


def coverage(metric, universe):
    return (f'{100 * metric.covered_value / metric.eligible_value:.0f}% of {universe} covered'
            if metric.eligible_value > 0 else f'No valued {universe}')


def render_portfolio_analytics(valued, data_dir, funds, *, demo=False, scope='Portfolio', future=None, portfolio_result=None, scoped=False, portfolio_net_equity=None, current_view=None, allocation=None):
    key = context_key(data_dir, demo) + '_overview'
    with st.container(key='tour_risk'):
        with st.container(key='tour_risk_controls'):
            heading, action = st.columns([4, 1], vertical_alignment='center')
            heading.markdown(tr('**Historical risk**'))
            accounts = sorted(valued.account.unique())
            future_account = '__future_overlay__'
            while future_account in accounts:
                future_account += '_'
            if future is not None:
                accounts.append(future_account)
            # Changing categories can also change the eligible accounts.
            scope_key = key + '_accounts_' + sha256(repr(accounts).encode()).hexdigest()[:16]
            # A blank option label drops off the browser's selection on rerun.
            # Keep the account key and distinguish any literal namesakes.
            implicit = {'': tr('Unassigned account')} if '' in accounts else {}
            if future is not None:
                implicit[future_account] = tr('Futures position · no account assigned')
            labels = control_labels(implicit, {value: str(value) for value in accounts if value not in implicit})
            account_names = {value: labels[value] for value in accounts}
            with st.container(horizontal=True, vertical_alignment='top'):
                benchmark, years = risk_settings(key)
                selected_accounts, _ = select_scope('Accounts', account_names, scope_key)
            selected = valued.loc[valued.account.isin(selected_accounts) & valued.shares.gt(0)].copy()
            scope_active = scoped or set(selected_accounts) != set(accounts)
            risk_future = future if future_account in selected_accounts else None
            if selected.empty and risk_future is None:
                st.info(tr('No held positions in this category and account selection.'))
                return
            if set(selected_accounts) != set(accounts):
                heading.caption(format_message('{scope} · Account filter active', scope=scope))
            benchmark_slot = heading.container()
            from portfolio_app.interface.views.onboarding.tour import active
            loaded = st.session_state.get(key + '_risk_loaded', False) or (demo and active())
            refresh_risk = False
            if loaded:
                refresh_risk = action.button(tr('Refresh risk'), help=tr('Request updated historical prices for this selection.'),
                    icon=':material/refresh:', disabled=not benchmark, key=key + '_risk_refresh', width='stretch')
            else:
                action.button(tr('Calculate risk'), help=tr('Calculate historical risk using available price histories.'),
                    icon=':material/analytics:', disabled=not benchmark, key=key + '_risk_calculate', width='stretch',
                    on_click=st.session_state.update, args=({key + '_risk_loaded': True},))
        benchmark_symbol = benchmark
        if loaded and benchmark:
            with st.spinner(tr('Calculating historical risk…')):
                risk, status = view_risk(selected, data_dir, demo, benchmark, years, refresh_risk and not demo,
                    future=risk_future, portfolio_result=portfolio_result, scoped=scope_active,
                    portfolio_net_equity=portfolio_net_equity)
            benchmark_symbol = status.attrs.get('benchmark_symbol', benchmark)
            render_risk_dashboard(risk, status, selected, future=risk_future, scoped=scope_active,
                current_view=(lambda: current_view() and mounted_risk_current(risk)) if current_view else None)
        else:
            st.caption(tr('Calculate to view risk and holdings correlations.') if benchmark else benchmark_required())
        with benchmark_slot:
            render_benchmark(benchmark_symbol, years)
    if selected.empty:
        return
    st.divider()
    with st.container(horizontal=True, vertical_alignment='center', key='fundamentals_toolbar'):
        st.markdown(tr('**Valuation & income**'), width='content')
        refresh_reason = fundamentals_refresh_reason(selected, demo)
        refresh = st.button(tr('Refresh fundamentals'), icon=':material/refresh:', disabled=bool(refresh_reason),
                            help=refresh_reason or 'Refresh public fundamentals for the selected holdings.', key=key + '_refresh')
    try:
        snapshots = view_metrics(selected, data_dir, demo=demo, refresh=refresh)
    except DataError as exc:
        st.error(str(exc))
        return
    summary = snapshot_analytics(selected, snapshots)
    if not summary.valuation_complete:
        st.caption(format_message('{missing_valuations} unvalued · Percentages use known values',
            missing_valuations=summary.missing_valuations))
    data_quality_caption(snapshots)
    pe, cost, income = (summary.metrics[name] for name in ('trailing_pe', 'fee_reporting', 'distribution_yield'))
    columns = st.columns(3)
    with columns[0]:
        st.metric(tr('Direct-stock P/E'), display_value(Metric(pe.value, 'ratio'), 'trailing_pe'),
                  help=tr('Value-weighted earnings yield, inverted. Profitable direct equities only; fund-reported ratios are kept separate.'))
        st.caption(coverage(pe, 'direct-equity'))
    with columns[1]:
        st.metric(tr('Known annual fund costs'), '—' if cost.value is None else money(cost.value),
                  help=tr('Current fund values × annual fees. Already reflected in fund prices; not deducted again from gains.'))
        st.caption(coverage(cost, 'fund'))
    with columns[2]:
        st.metric(tr('Trailing cash yield'), display_value(Metric(income.value, 'fraction'), 'distribution_yield'),
                  help=tr('Trailing stock dividends and fund cash distributions for covered holdings. Not a forecast or income received; accumulating share classes pay no cash distributions.'))
        st.caption(coverage(income, 'equity and fund'))
    render_detail_panel('Valuation, income & fee details', key + '_valuation_details',
                        lambda: render_valuation_details(summary), current=current_view)
    render_detail_panel('Fundamental sources & data quality', key + '_fundamental_sources',
                        lambda: render_sources(snapshots), current=current_view)
    st.markdown(tr('**Concentration**'))
    columns = st.columns(3)
    columns[0].metric(tr('Largest holding'), '—' if summary.largest_weight is None else f'{summary.largest_weight:.1%}', help=tr('Largest instrument weight in the selected portfolio; repeated instrument IDs are combined.'))
    columns[1].metric(tr('Top five'), '—' if summary.top_five_weight is None else f'{summary.top_five_weight:.1%}', help=tr('Combined weight of the five largest instruments in this selection.'))
    columns[2].metric(tr('Effective holdings'), '—' if summary.effective_holdings is None else f'{summary.effective_holdings:.1f}',
                      help=tr('1 / sum of squared value weights. Repeated instrument IDs are combined; fund wrappers count as holdings here.'))

    @cache
    def company_details():
        prepared = load_company_analysis(selected, snapshots, funds, data_dir)
        # Only these tables and notes are displayed on this mounted view.
        return prepared.exposure.companies.head(10).copy(), prepared.exposure.unresolved, prepared.proxy_notes

    render_detail_panel('Underlying company exposure', key + '_company_exposure',
                        lambda: render_company_exposure(company_details, allocation), current=current_view)


def render_valuation_details(summary):
    names = {'trailing_pe': 'Trailing P/E · direct stocks', 'forward_pe': 'Forward P/E · direct stocks',
             'fee': 'Weighted annual fee · covered funds', 'fee_reporting': 'Known annual fund costs',
             'distribution_yield': 'Trailing cash yield', 'distribution_yield_reporting': 'Annualized trailing distributions'}
    rows = []
    for name, metric in summary.metrics.items():
        unit = reporting_currency() if name.endswith('_reporting') else 'ratio' if name.endswith('_pe') else 'fraction'
        rows.append({'Metric': names[name], 'Value': display_value(Metric(metric.value, unit), name),
                     'Covered value': metric.covered_value, 'Eligible value': metric.eligible_value,
                     'Missing / nonmeaningful positions': metric.excluded_count})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width='stretch')
    st.caption(tr('Missing metrics stay unavailable. Loss-making equities are excluded from P/E. Fees are already reflected in prices; '
               'trailing distributions are not a forecast. Buy-in performance is available in the Performance view.'))


def render_company_exposure(load_details, allocation):
    from portfolio_app.portfolio.strategic import category_labels
    try:
        companies, unresolved, proxy_notes = load_details()
        render_company_totals(companies)
        if not unresolved.empty:
            st.caption(tr('Unresolved look-through exposure is excluded from the named-company ranking.'))
            render_company_sources(unresolved, category_labels(allocation) if allocation else {})
        for note in proxy_notes:
            st.caption(note)
    except DataError as exc:
        st.error(str(exc))


def render_benchmark(symbol, years):
    label = benchmark_name(symbol) or tr('No benchmark selected')
    period_title = '{label} · {reporting_currency} · 1 year' if years == 1 else '{label} · {reporting_currency} · {years} years'
    help_text = format_message('Weekly returns in {reporting_currency}. Currency conversion does not hedge currency risk. At '
        'least 52 common weekly observations are required.', reporting_currency=reporting_currency())
    if symbol == 'IUSQ.DE':
        help_text = (tr('iShares MSCI ACWI UCITS ETF USD (Acc) · IUSQ.DE') + '\n\n' +
                     tr('Adjusted ETF history, including fund costs and tracking differences. '
                        'The ETF tracks the MSCI ACWI Net Return index; these are ETF returns, not direct index levels.') +
                     '\n\n' + help_text)
    st.caption(format_message(period_title, label=literal_label(label), reporting_currency=reporting_currency(),
                              years=years), help=help_text)


def render_risk_details(result, status, names, *, scoped=False):
    """Keep exclusions and calculation basis one action from the status line."""
    if result.note:
        st.write(result.note)
    denominator = (tr('modeled weight amounts (absolute)') if result.integrated else
                   tr('portfolio value') if result.valuation_complete else
                   tr('known valued assets; whole-portfolio coverage unavailable'))
    st.caption(format_message('Coverage basis: {denominator}.', denominator=denominator))
    if result.start:
        st.caption(format_message('{observations} common weekly returns · {start} to {end}',
            observations=result.observations, start=result.start, end=result.end))
    st.write(tr('Today’s weights held constant; not personal historical performance. '
             'Excluded positions may increase or decrease actual risk.'))
    if scoped:
        st.write(tr('Subset risk uses covered selected holdings’ net value, or selected capital backing futures. '
                 'Futures retain signed notional weights; margin is not used as capital. '
                 'Portfolio beta contribution uses whole-portfolio net equity and this subset’s common sample.'))
    elif result.integrated:
        st.write(tr('Risk weights use whole-portfolio net equity; debt reduces that denominator. '
                 'Futures use signed notional with identified contract-currency proxies. '
                 'Foreign cash, debt and unsettled claims include FX risk. '
                 'Fund price histories already include their embedded leverage.'))
    if result.excluded:
        st.dataframe(pd.DataFrame([(names.get(key, key), reason) for key, reason in result.excluded.items()],
                                  columns=['Investment', 'Reason']), column_config=column_labels('Investment', 'Reason'), hide_index=True, width='stretch')
    render_histories(status)


def render_risk_dashboard(result, status, holdings, *, future=None, scoped=False, current_view=None):
    names = {row.id: instrument_name(row) for row in holdings.itertuples()}
    if future is not None:
        names['future:overlay'] = f'{future.instrument} future · index proxy'
    with st.container(key='tour_risk_metrics'):
        columns = st.columns(3)
        columns[0].metric(tr('Subset beta') if scoped else tr('Beta'), '—' if result.beta is None else f'{result.beta:.2f}',
            help=format_message('Sensitivity to the selected benchmark on one common weekly {reporting_currency} sample. Subset'
                ' risk uses selected capital; whole-portfolio risk uses portfolio net equity. Foreign cash and '
                'debt include FX risk.',
                reporting_currency=reporting_currency()))
        if scoped:
            contribution = '—' if result.portfolio_beta_contribution is None else f'{result.portfolio_beta_contribution:.2f}'
            columns[0].caption(format_message('Portfolio contribution **{contribution}**', contribution=contribution),
                help=tr('Contribution to portfolio beta, using whole-portfolio net equity and the selected common sample; excludes holdings without usable history.'))
        columns[1].metric(tr('Subset volatility (annualized)') if scoped else tr('Annualized volatility'), '—' if result.volatility is None else f'{result.volatility:.2%}',
            help=tr('Standard deviation of the selected weekly return series, annualized with the square root of 52.'))
        columns[2].metric(tr('Benchmark correlation'), '—' if result.correlation is None else f'{result.correlation:.2f}',
            help=tr('Co-movement with the benchmark, from −1 to +1. Uses the same selected return series and common sample.'))
        ratio = result.covered_value / result.known_value if result.known_value > 0 else None
        state = {'partial': ':orange[●] ' + tr('Partial estimate'),
                 'unavailable': tr('Estimate unavailable')}.get(result.status, tr('Historical estimate'))
        parts = [state, format_message('{ratio} coverage', ratio=f'{ratio:.0%}') if ratio is not None else tr('Coverage unavailable')]
        if not result.valuation_complete:
            parts.append(tr('Incomplete valuation'))
        if result.excluded:
            parts.append(format_message('{excluded_count} excluded', excluded_count=len(result.excluded)))
        parts.extend(history_notices(status))
        summary, details = st.columns([5, 1], vertical_alignment='center')
        summary.caption(' · '.join(parts))
        if details.button(tr('Details'), help=tr('Coverage, excluded holdings, methodology and sources'), width='stretch'):
            @st.dialog(tr('Risk coverage & sources'), width='large')
            def inspect_sources():
                render_risk_details(result, status, names, scoped=scoped)
                close_dialog_button(tr('Close sources'), key='risk_sources_close')

            inspect_sources()
        if result.status == 'unavailable':
            # A blocked estimate needs its reason without requiring exploration.
            st.caption(result.note)
    if not result.holdings.empty:
        render_view_fragment('analytics_risk_matrix', lambda: render_risk_matrix(result, names), current=current_view)
        render_view_fragment('analytics_risk_table', lambda: render_risk_holdings(result, names, scoped), current=current_view)


def render_risk_matrix(result, names):
    correlations = result.correlations.dropna(how='all').dropna(axis=1, how='all')
    with st.container(key='risk_correlations'):
        heading, expand = st.columns([4, 1], vertical_alignment='center')
        heading.markdown(tr('**Holdings correlations**'), help=tr('Pairwise correlations on the same weekly sample. Positions with no defined correlations are omitted here but remain in the risk calculations. Foreign-currency cash retains its FX correlations; blank cells are not zero.'))
        if correlations.empty:
            st.caption(tr('No varying returns to compare.'))
        else:
            expanded = expand.toggle(tr('Expand'), key='analytics_correlations_expanded', help=tr('Enlarge the correlation matrix and show full investment names.'))
            figure = correlation_chart(correlations, names, compact=not expanded)
            st.plotly_chart(chart_hover(figure), width='stretch', config=chart_config())


def render_risk_holdings(result, names, scoped):
    frame = result.holdings.copy()
    frame.insert(0, 'Investment', [names.get(key, key) for key in frame.index])
    labels = {'Weight': 'Weight / subset capital (%)' if scoped else 'Weight / net equity (%)' if result.integrated else 'Allocation (%)',
              'Annual volatility': 'Volatility (%)', 'Volatility contribution': 'Volatility contribution (pp)',
              'Risk share': 'Share of risk (%)', 'Beta contribution': 'Contribution to subset beta' if scoped else 'Beta contribution'}
    for field in ('Weight', 'Annual volatility', 'Volatility contribution', 'Risk share'):
        frame[field] *= 100
    st.markdown(tr('**Holdings risk**'), help=tr('Volatility contributions sum to the displayed estimate. Negative contributions indicate diversification.'))
    visible = st.pills(tr('Risk columns'), [field for field in frame.columns if field != 'Investment'],
        default=['Weight', 'Beta', 'Annual volatility', 'Risk share'], selection_mode='multi', wrap=True,
        format_func=lambda field: labels.get(field, field), key='analytics_risk_columns')
    frame = frame.rename(columns=labels)
    st.dataframe(frame, hide_index=True, width='stretch',
        column_order=['Investment', *[labels.get(field, field) for field in visible]],
        column_config={field: st.column_config.NumberColumn(format='%.2f') for field in frame.columns if field != 'Investment'})
