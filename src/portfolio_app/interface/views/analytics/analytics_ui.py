"""Shared analytics display helpers and controls."""

from portfolio_app.interface.shared.language import format_message, tr
from portfolio_app.interface.shared.number_format import signed_percent
from portfolio_app.interface.shared.currency_display import reporting_currency
from hashlib import sha256

import pandas as pd
import streamlit as st

from portfolio_app.analytics.fundamentals import DEFINITIONS, finite
from portfolio_app.analytics.risk import DEFAULT_BENCHMARK


def context_key(data_dir, demo=False):
    return 'analytics_' + sha256(f'{data_dir.resolve()}:{demo}:{reporting_currency()}'.encode()).hexdigest()[:12]


def fundamentals_refresh_reason(holdings, demo):
    listed = holdings.ticker.fillna('').ne('')
    if 'instrument_type' in holdings:
        listed &= holdings.instrument_type.fillna('').isin({'equity', 'etf', 'unknown', ''})
    if not listed.any():
        return 'A stock or fund with a linked ticker is required.'
    return 'Fundamentals use fixed demo data.' if demo else ''


def benchmark_name(symbol):
    if symbol == DEFAULT_BENCHMARK or symbol.startswith(DEFAULT_BENCHMARK + ':'):
        return 'MSCI ACWI · Net return'
    return 'MSCI ACWI · ETF proxy' if symbol == 'IUSQ.DE' else symbol


def display_value(metric, key):
    value = finite(metric.value)
    if value is None:
        return '—'
    if key in {'trailing_pe', 'forward_pe', 'fund_pe'} and value <= 0:
        return 'Not meaningful'
    if metric.unit == 'fraction' and key in {'revenue_growth', 'earnings_growth'}:
        return signed_percent(value * 100)
    if metric.unit == 'fraction':
        return f'{value * 100:,.2f}%'
    if metric.unit not in {'ratio', ''}:
        for scale, suffix in ((1e12, 'T'), (1e9, 'B'), (1e6, 'M')):
            if abs(value) >= scale:
                return f'{value / scale:,.2f}{suffix} {metric.unit}'
    return f'{value:,.2f}' + (f' {metric.unit}' if metric.unit not in {'ratio', ''} else '')


def benchmark_required():
    return format_message('Enter a benchmark ticker in Risk settings. Use {ticker} for MSCI ACWI Net Return.',
                          ticker=DEFAULT_BENCHMARK)


def risk_settings(key):
    benchmark = st.text_input(tr('Benchmark ticker'), DEFAULT_BENCHMARK, help=tr('MSCI:892400:NETR selects the MSCI ACWI net-return index in the reporting currency. Alternatively enter a quote ticker. This does not add a holding.'), key=key + '_benchmark').strip().upper()
    years = st.selectbox(tr('History window'), [1, 3, 5], help=tr('Historical period used to estimate returns and risk; insufficient data remains visible.'), index=1,
                         format_func=lambda years: f'{years} year' + ('s' if years != 1 else ''), key=key + '_years')
    st.caption(format_message('Default: MSCI ACWI Net Return · {reporting_currency}. IUSQ.DE is a disclosed fallback when '
        'index history is unavailable.',
        reporting_currency=reporting_currency()))
    return benchmark, years


def render_sources(snapshots):
    records = []
    for snapshot in snapshots.values():
        for name, metric in snapshot.metrics.items():
            records.append({'Instrument': snapshot.ticker, 'Metric': DEFINITIONS[name].label,
                'Value': display_value(metric, name), 'Source': metric.source,
                'Verified / period': metric.as_of or 'Provider period unspecified',
                'Retrieved': snapshot.fetched_at or 'Dated metadata',
                'Status': snapshot.status, 'Note': metric.note or snapshot.note})
    if records:
        table = pd.DataFrame(records)
        links = table.Source.str.startswith(('https://', 'http://'), na=False)
        columns = {}
        if links.any():
            link_column = 'Source'
            if (table.Source.fillna('').ne('') & ~links).any():
                link_column = 'Source link'
                table.insert(table.columns.get_loc('Source') + 1, link_column, table.Source.where(links))
                table.loc[links, 'Source'] = ''
            columns[link_column] = st.column_config.LinkColumn(link_column)
        st.dataframe(table, hide_index=True, width='stretch', column_config=columns)
    st.caption(tr('Missing values are unavailable, not zero. Company ratios and fund-reported ratios use different definitions. '
               'Issuer fee observations are dated; use the position’s Key metrics view to update an annual fee.'))


def data_quality_caption(snapshots):
    stale = sum(snapshot.status == 'stale' for snapshot in snapshots.values())
    missing = sum(not any(metric.value is not None for metric in snapshot.metrics.values()) for snapshot in snapshots.values())
    if stale or missing:
        st.caption(' · '.join([*([f'{stale} instruments use cached fallback data'] if stale else []),
                               *([f'Metrics unavailable for {missing} instruments'] if missing else [])]))
