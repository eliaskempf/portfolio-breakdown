"""Position-list views and instrument metrics inside the existing detail dialog."""

from portfolio_app.interface.shared.language import column_labels, format_message, tr
from portfolio_app.interface.shared.currency_display import reporting_currency
from portfolio_app.interface.shared.removal_ui import confirm_removal
from datetime import date
from hashlib import sha256

import pandas as pd
import streamlit as st

from portfolio_app.analytics.analytics import metric_value
from portfolio_app.interface.shared.dialog_runtime import close_dialog_button
from portfolio_app.interface.shared.listing_picker import literal_label
from portfolio_app.interface.views.analytics.risk_source_ui import history_notices, render_histories
from portfolio_app.interface.views.analytics.risk_updates import view_risk
from portfolio_app.interface.views.analytics.metric_updates import view_metrics
from portfolio_app.interface.views.analytics.analytics_ui import (benchmark_required, benchmark_name, context_key, data_quality_caption, display_value,
    fundamentals_refresh_reason, render_sources, risk_settings)
from portfolio_app.analytics.fundamentals import DEFINITIONS, FundFee, Metric, fee_key, finite, load_fee_overrides, save_fee_override
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.display_preferences import load_preferences, save_position_metrics

PRESETS = {
    'Valuation': ['trailing_pe', 'forward_pe', 'fund_pe'],
    'Income & fees': ['distribution_yield', 'fee'],
    'Risk': ['beta', 'volatility'],
}
LABELS = {name: definition.label + (' (%)' if definition.unit == 'fraction' else '')
          for name, definition in DEFINITIONS.items()} | {
          'trailing_pe': 'Trailing P/E', 'forward_pe': 'Forward P/E', 'fund_pe': 'Fund P/E',
          'fee': 'Annual fund fee (%)', 'distribution_yield': 'Cash yield (%)',
          'beta': 'Beta', 'volatility': 'Volatility (%)'}


def position_metric_toolbar(holdings, data_dir, *, demo=False, account_valued=None, exposure_result=None):
    key = context_key(data_dir, demo) + '_positions'
    toolbar = st.container(horizontal=True, vertical_alignment='center')
    with toolbar:
        view = st.segmented_control(tr('Position view'), ['Holdings', 'History', *PRESETS], format_func={name: tr('Yield & fund fees' if name == 'Income & fees' else name) for name in ('Holdings', 'History', *PRESETS)}.__getitem__,
                                    help=tr('Switch the position list between holdings, history coverage, fundamentals and risk views.'),
                                    required=True, default='Holdings',
                                    key=key + '_view', label_visibility='collapsed') or 'Holdings'
    if view in {'Holdings', 'History'}:
        return view, [], {}, None
    with st.container(horizontal=True, vertical_alignment='top'):
        benchmark, years = risk_settings(key) if view == 'Risk' else ('', 3)
        choices = list(PRESETS[view])
        choices += (['price_book', 'price_sales', 'market_cap', 'fund_pb', 'revenue_growth',
                     'earnings_growth', 'profit_margin', 'return_equity'] if view == 'Valuation' else
                    ['payout_ratio', 'fund_assets'] if view == 'Income & fees' else [])
        columns_key = key + '_columns_' + view
        if columns_key not in st.session_state:
            try:
                st.session_state[columns_key] = load_preferences(data_dir).visible_metrics(view, choices, PRESETS[view])
            except DataError as exc:
                st.session_state[columns_key] = PRESETS[view]
                st.warning(str(exc))

        def remember_columns():
            try:
                save_position_metrics(data_dir, view, st.session_state[columns_key])
            except (DataError, OSError) as exc:
                st.warning(str(exc))

        chosen = st.pills(tr('Visible metrics'), choices, selection_mode='multi', wrap=True,
                          help=tr('Metric columns saved for this view in this portfolio.'),
                          format_func=LABELS.get, key=columns_key, on_change=remember_columns)
    with toolbar:
        if view == 'Risk':
            reason = '' if benchmark and 'current_value_reporting' in holdings else 'Choose a benchmark and include valued holdings.'
            if demo:
                reason = 'Risk uses fixed demo price history.'
            label, help_text = 'Refresh risk', 'Refresh the price histories used to estimate risk.'
        else:
            reason = fundamentals_refresh_reason(holdings, demo)
            label, help_text = 'Refresh fundamentals', 'Refresh public fundamentals for the displayed holdings.'
        refresh = st.button(label, help=reason or help_text, icon=':material/refresh:', disabled=bool(reason),
                            key=key + '_refresh_' + view)
    snapshots, risk = {}, None
    benchmark_label = benchmark_name(benchmark)
    if view == 'Risk':
        if 'current_value_reporting' not in holdings:
            st.info(tr('Current valuations are needed to calculate risk.'))
        elif not benchmark:
            st.caption(benchmark_required())
        else:
            with st.spinner(tr('Calculating risk…')):
                from portfolio_app.derivatives.investment_presentation import investment_risk_positions
                risk_positions = investment_risk_positions(holdings, account_valued) if account_valued is not None else holdings
                # Actual accounts include debt and signed contract exposure.
                # The separate futures simulation is absent from this list.
                integrated = exposure_result if risk_positions.attrs.get('actual_accounts') else None
                risk, status = view_risk(risk_positions, data_dir, demo, benchmark, years, refresh,
                                         portfolio_result=integrated)
            if holdings.attrs.get('investment_members'):
                st.caption(tr('Grouped futures investment metrics are shown by their exact contract and cash components in Overview → Analytics.'))
            benchmark_label = benchmark_name(status.attrs.get('benchmark_symbol', benchmark))
            st.caption(format_message('{benchmark_label} · {years}-year window · {reporting_currency} weekly returns · {observations}'
                ' common observations',
                benchmark_label=literal_label(benchmark_label), years=years, reporting_currency=reporting_currency(), observations=risk.observations))
            if risk.excluded:
                st.caption(format_message('{excluded_count} instruments lack comparable history or valuation. Open data details for '
                    'exclusions.',
                    excluded_count=len(risk.excluded)))
            if notices := history_notices(status):
                st.caption(' · '.join(notices))
            if risk.status == 'unavailable':
                st.info(risk.note)
    else:
        try:
            snapshots = view_metrics(holdings, data_dir, demo=demo, refresh=refresh)
            data_quality_caption(snapshots)
        except DataError as exc:
            st.error(str(exc))
    values = {}
    for identity in holdings.id.unique():
        entry = {}
        for name in chosen:
            field = 'metric_' + name
            if name in {'beta', 'volatility'}:
                value = finite(risk.holdings.loc[identity, 'Beta' if name == 'beta' else 'Annual volatility']) if risk and identity in risk.holdings.index else None
                if name == 'volatility' and value is not None:
                    value *= 100
                entry[field + '_note'] = f'{benchmark_label} · {years} years · {reporting_currency()} weekly returns'
            else:
                snapshot = snapshots.get(identity)
                metric = snapshot.metrics.get(name, Metric()) if snapshot else Metric()
                value = metric_value(snapshot, name)
                if name in {'trailing_pe', 'forward_pe', 'fund_pe'} and value is not None and value <= 0:
                    value = None
                    entry[field + '_display'] = 'N/M'
                if DEFINITIONS[name].unit == 'fraction' and value is not None:
                    value *= 100
                if DEFINITIONS[name].unit == 'currency' and value is not None:
                    entry[field + '_display'] = display_value(metric, name)
                entry[field + '_note'] = f'{DEFINITIONS[name].description} {metric.note} {metric.source}'
            entry[field] = value
        values[identity] = entry
    detail = {'snapshots': snapshots} if view != 'Risk' else {'risk': risk, 'status': status} if risk else None
    return view, [('metric_' + name, LABELS[name]) for name in chosen], values, detail


def render_position_metric_sources(detail):
    if not detail:
        return
    if not st.button(tr('Metric sources & coverage'), icon=':material/receipt_long:'):
        return

    @st.dialog(tr('Metric sources & coverage'), width='large')
    def inspect_sources():
        if 'snapshots' in detail:
            render_sources(detail['snapshots'])
        else:
            risk = detail['risk']
            st.caption(risk.note)
            if risk.excluded:
                st.dataframe(pd.DataFrame(risk.excluded.items(), columns=['Instrument', 'Reason']), column_config=column_labels('Instrument', 'Reason'), hide_index=True)
            render_histories(detail['status'])
        close_dialog_button(tr('Close sources'), key='metric_sources_close')

    inspect_sources()


def render_instrument_metrics(row, data_dir, *, demo=False):
    key = context_key(data_dir, demo) + '_detail_' + row['id']
    header, refresh_column = st.columns([4, 1], vertical_alignment='center')
    header.markdown(tr('**Key metrics**'))
    refresh = refresh_column.button(tr('Refresh'), help=tr('Request updated market data for this view.'), icon=':material/refresh:', type='tertiary',
                                    disabled=demo, key=key + '_refresh')
    try:
        snapshots = view_metrics(pd.DataFrame([dict(row)]), data_dir, demo=demo, refresh=refresh, dialog=True, editing_key=key + '_fee_open')
    except DataError as exc:
        st.error(str(exc))
        return
    snapshot = snapshots[row['id']]
    if snapshot.kind not in {'equity', 'etf'}:
        st.info(tr('Fundamental metrics are not available for this instrument type.'))
        return
    primary = ['trailing_pe', 'forward_pe', 'distribution_yield'] if snapshot.kind == 'equity' else ['fee', 'fund_pe', 'distribution_yield']
    for column, name in zip(st.columns(3), primary):
        column.metric(DEFINITIONS[name].label, display_value(snapshot.metrics.get(name, Metric()), name),
                      help=DEFINITIONS[name].description)
    data_quality_caption(snapshots)
    if snapshot.kind == 'equity':
        groups = [('Valuation', ['market_cap', 'price_book', 'price_sales']),
                  ('Profitability & growth', ['profit_margin', 'return_equity', 'payout_ratio', 'revenue_growth', 'earnings_growth'])]
    else:
        groups = [('Fund details', ['fund_assets', 'fund_pb'])]
    for column, (title, keys) in zip(st.columns(len(groups)), groups):
        with column:
            st.markdown(f'**{title}**')
            frame = pd.DataFrame([{'Metric': DEFINITIONS[name].label,
                                   'Value': display_value(snapshot.metrics.get(name, Metric()), name)} for name in keys])
            st.dataframe(frame, hide_index=True, width='stretch', height='content')
    with st.expander(tr('Definitions & sources')):
        st.dataframe(pd.DataFrame([{'Metric': DEFINITIONS[name].label, 'Definition': DEFINITIONS[name].description}
                                  for name in snapshot.metrics]), hide_index=True, width='stretch')
        render_sources(snapshots)
    if snapshot.kind == 'etf' and (row.get('isin') or row.get('ticker')):
        render_fee_editor(row, data_dir, key)


def render_fee_editor(row, data_dir, key):
    with st.expander(tr('Maintain fund fee'), key=key + '_fee_open', on_change='rerun'):
        st.caption(tr('A private override for this share class, with its verification date and source.'))
        path = data_dir / 'fund-fees.json'
        current = load_fee_overrides(path).get(fee_key(row))
        draft_key = key + '_fee_' + sha256(repr(current).encode()).hexdigest()[:12]
        with st.form(key + '_fee'):
            rate = st.number_input(tr('Annual fund fee (%)'), help=tr('Annual ongoing fund charge in percent, used as an indicative fee estimate.'), min_value=0., max_value=100.,
                                    value=current.rate * 100 if current else None, step=.01, format='%.4f', key=draft_key + '_rate')
            source = st.text_input(tr('Fee source'), help=tr('Reference supporting the fund fee entered here.'), value=current.source if current else '', key=draft_key + '_source')
            verified = st.date_input(tr('Fee verification date'), value=date.fromisoformat(current.verified_on) if current else date.today(), max_value=date.today(), key=draft_key + '_date')
            accumulating = st.checkbox(tr('Verified accumulating share class'), help=tr('Confirm the share class reinvests distributions; this affects interpretation of its price history.'), value=current.accumulating if current else False, key=draft_key + '_accumulating')
            save = st.form_submit_button(tr('Save private fee'), type='primary')
        remove = current is not None and confirm_removal(
            'Remove private fee', scope=(data_dir, 'fee', fee_key(row), current), keep='Keep private fee',
            consequence='Removing the private fee also removes its source, verification date and income-policy override.')
        if save or remove:
            try:
                if save and rate is None:
                    raise DataError('Enter the annual fee.')
                fee = FundFee(rate / 100, source, verified.isoformat(), 'User-verified annual fee', accumulating) if save else None
                save_fee_override(path, fee_key(row), fee)
                st.rerun()
            except (DataError, OSError, ValueError) as exc:
                st.error(str(exc))
