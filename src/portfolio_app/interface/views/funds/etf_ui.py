"""ETF snapshot presentation, separate from portfolio calculations."""
from urllib.parse import quote, urlsplit

from portfolio_app.interface.shared.language import format_message, option_labels, tr
from portfolio_app.interface.shared.chart_hover import chart_hover
from portfolio_app.interface.shared.ui_help import column_help
from portfolio_app.interface.shared.visible_choices import choose
from portfolio_app.interface.shared.listing_picker import literal_label

import pandas as pd
import plotly.express as px
import streamlit as st
from portfolio_app.interface.shared.charts import chart_config

from portfolio_app.funds.etf import FundSnapshot, fund_breakdown, group_fund_positions, constituent_resolver, snapshot_age_days
from portfolio_app.interface.shared.display_names import display_name, compact_fund_name, instrument_name
from portfolio_app.exposure.taxonomy import Classifications, describe, taxonomy_names
from portfolio_app.funds.providers.vaneck import refresh_snapshot
from portfolio_app.funds.etf_sources import SOURCES, refresh_snapshot as refresh_provider_snapshot
from portfolio_app.interface.shared.list_ui import BOUNDED_LIST_HEIGHT, ListColumn, frame_rows, render_list


def render_snapshot_controls(funds: list[FundSnapshot], *, demo: bool = False) -> list[FundSnapshot]:
    updated = []
    for fund in funds:
        source = SOURCES.get(fund.isin)
        if fund.provider != 'manual' and (fund.isin == "IE00BMC38736" or source is not None):
            provider = source.provider if source else 'VanEck'
            label = f'Update from {provider}' + (' (proxy)' if fund.proxy_source else '')
            if st.button(label, help=tr('Download and validate a fund snapshot from its configured provider. Offline demos retain their synthetic snapshots.'), disabled=demo, key=f"refresh_etf_{fund.fund_id}"):
                try:
                    with st.spinner(format_message('Downloading and validating {provider} holdings…', provider=provider)):
                        fund = (refresh_provider_snapshot if source else refresh_snapshot)(fund)
                    st.success(format_message('{provider} holdings checked; snapshot as of {as_of}.',
                        provider=provider, as_of=fund.as_of.isoformat()))
                except Exception as exc:
                    st.warning(format_message('{provider} update failed; keeping the snapshot from {as_of}: {exc}',
                        provider=provider, as_of=fund.as_of.isoformat(), exc=exc))
            age = snapshot_age_days(fund)
            caption = compact_fund_name(fund.name) if source else 'VanEck holdings'
            st.caption(format_message('{caption}: {as_of} · {age} day(s) old',
                caption=caption, as_of=fund.as_of.isoformat(), age=age))
            if age > 7:
                st.warning(format_message('{provider} holdings are {age} days old. Update the snapshot before relying on current ETF '
                    'weights.',
                    provider=provider, age=age))
            elif age < 0:
                st.warning(format_message('{provider} snapshot date is in the future; check the data file date.', provider=provider))
        updated.append(fund)
    return updated


def classified_fund_table(fund: FundSnapshot, holdings: pd.DataFrame, classifications: Classifications) -> pd.DataFrame:
    table = fund_breakdown(fund)
    resolve = constituent_resolver(holdings)
    asset_ids = [resolve(row)[0] for row in table.to_dict("records")]
    for name in taxonomy_names(classifications):
        table[f"classification:{name}"] = [describe(classifications, asset_id, name) for asset_id in asset_ids]
    return table.sort_values("weight", ascending=False, kind="stable", ignore_index=True)


def _source_url(value):
    """Keep external evidence inside a single Markdown link destination."""
    if not isinstance(value, str) or not value.startswith(('https://', 'http://')):
        return ''
    try:
        parsed = urlsplit(value)
        if parsed.scheme in ('http', 'https') and parsed.hostname and parsed.username is None:
            return quote(value, safe=":/?#@$&'+,;=%~")
    except ValueError:
        pass
    return ''


def render_fund_details(funds: list[FundSnapshot], selected: pd.DataFrame, *, holdings: pd.DataFrame | None = None,
                        classifications: Classifications | None = None, show_tickers: bool = False,
                        classification_names: list[str] | None = None, key_prefix: str = '',
                        percentages_only: bool = False) -> None:
    if not funds:
        return
    source = selected if holdings is None else holdings
    source_groups = group_fund_positions(funds, source.to_dict('records'))
    selected_groups = source_groups if source is selected else None
    choices = {}
    for fund, positions in zip(funds, source_groups, strict=True):
        label = instrument_name(positions[0]) if positions else compact_fund_name(fund.name)
        choices[fund.fund_id] = format_message('ETF breakdown: {label}', label=label)
    selected_id = choose(tr('Fund breakdowns'), choices, key_prefix + 'etf_breakdown', required=False)
    if selected_id is None:
        return
    index = next(i for i, fund in enumerate(funds) if fund.fund_id == selected_id)
    fund = funds[index]
    label = instrument_name(source_groups[index][0]) if source_groups[index] else compact_fund_name(fund.name)
    if fund.proxy_source:
        st.info(format_message('Approximate breakdown · {proxy_source}', proxy_source=literal_label(fund.proxy_source)))
    from portfolio_app.interface.views.funds.etf_refresh_ui import render_publication
    render_publication(fund)
    if link := _source_url(fund.source):
        st.markdown(format_message('[Holdings source]({source})', source=link))
    elif not isinstance(fund.source, str) or '://' in fund.source:
        st.caption(tr('Source link unavailable'))
    else:
        st.caption(format_message('Source: {source}', source=literal_label(fund.source)))
    st.caption(format_message('{constituents_count:,} components · {text:.2f}% covered',
        constituents_count=len(fund.constituents), text=100 * fund.constituents.weight.sum()))
    if fund.notes:
        st.caption(literal_label(fund.notes))
    views = ['Holdings', 'Summary']
    if fund.basket is not None:
        views.append('Substitute basket')
    view = st.segmented_control(tr('Breakdown view'), views, format_func=option_labels(), help=tr('Choose between fund composition summaries and individual underlying holdings.'),
        required=True, default='Summary' if fund.asset_class in {'fixed_income', 'money_market'} else 'Holdings',
        key=f'{key_prefix}fund_view_{fund.fund_id}')
    if view == 'Summary':
        render_fund_summary(fund, key_prefix=key_prefix)
        return
    if view == 'Substitute basket':
        st.caption(tr('Actual substitute basket · excluded from portfolio exposure'))
        st.caption(format_message('These are fund-held securities, not the overnight-rate economic allocation. Signed weights are'
            ' retained. Net basket coverage: {sum:.4%}.', sum=fund.basket.weight.sum()))
        basket = fund.basket.copy()
        basket['Basket weight %'] = basket.pop('weight') * 100
        st.dataframe(basket.drop(columns=['constituent_id'], errors='ignore'), hide_index=True, height=350)
        return
    if fund.breakdown_basis == 'economic':
        st.info(tr('Economic allocation · Substitute assets do not enter portfolio exposure.'))
    table = classified_fund_table(fund, selected if holdings is None else holdings, classifications or {})
    table["name"] = table["name"].map(display_name)
    table["Fund allocation %"] = table["weight"] * 100
    if not percentages_only and selected_groups is None:
        selected_groups = group_fund_positions(funds, selected.to_dict('records'))
    fund_positions = () if percentages_only else selected_groups[index]
    columns = ["name", "ticker", "Fund allocation %"]
    if fund.asset_class in {'fixed_income', 'money_market'}:
        columns += [c for c in ('isin', 'instrument_type', 'issuer', 'market_currency', 'maturity', 'credit_rating') if c in table]
    if fund_positions:
        values = pd.Series([row["current_value_reporting"] for row in fund_positions])
        if values.notna().any():
            table["Selected ETF exposure"] = table["weight"] * values.sum()
            columns.append("Selected ETF exposure")
        if values.isna().any():
            st.caption(tr("Exposure amounts exclude ETF positions that could not be valued."))
    elif percentages_only:
        st.caption(tr('Fund composition is available independently of position pricing.'))
    else:
        st.caption(tr("No position in this ETF is selected. Fund percentages are available independently of your holdings."))
    columns += [column for column in table if column.startswith("classification:") and
                (classification_names is None or column.removeprefix("classification:") in classification_names)]
    labels = {'name': 'Holding', 'ticker': 'Ticker'}
    specs = [ListColumn(column, labels.get(column, column.removeprefix('classification:').replace('_', ' ').title()
                        if column.startswith('classification:') else column),
                        numeric=column in {'Fund allocation %', 'Selected ETF exposure'})
             for column in columns if column != 'ticker' or show_tickers]
    render_list(frame_rows(table[columns]), specs, key=f'{key_prefix}etf_holdings_{fund.fund_id}',
                context=f'{key_prefix}etf_holdings_{fund.fund_id}', title=f'{label} holdings', max_height=BOUNDED_LIST_HEIGHT,
                default_sort='Fund allocation %', search_label=tr('Filter ETF holdings'),
                search_hint=tr('Find by holding name or ticker…'), search_fields=['name', 'ticker'])
    st.caption(tr("Other retains the weight not assigned to named constituents, including cash and rounding residuals. Partial holdings are never scaled up to 100%."))


def render_fund_summary(fund, *, key_prefix=''):
    from portfolio_app.funds.fund_summary import composition_summary, DIMENSIONS
    if fund.breakdown_basis == 'economic':
        description = ' · '.join(fund.constituents['name'].astype(str))
        basket_note = tr('See Substitute basket for the securities held.') if fund.basket is not None else tr('Substitute basket unavailable.')
        st.info(format_message('{description}. This represents the economic benchmark, not a bank deposit. {basket_note}',
            description=literal_label(description), basket_note=basket_note))
        st.caption(tr('100% economic representation · Basket coverage is reported separately. No basket securities enter portfolio allocation.'))
        return
    dimension = st.radio(tr('Summarize by'), list(DIMENSIONS), horizontal=True, format_func=option_labels(),
                          help=tr('Choose the dimension used to summarize fund holdings.'), key=f'{key_prefix}fund_summary_{fund.fund_id}')
    frame = composition_summary(fund, dimension)
    provider = fund.summaries.get(dimension)
    if provider and 'rows' in provider and frame[dimension].isin(['Unknown', 'Other']).all():
        frame = pd.DataFrame(provider['rows']).rename(columns={'label': dimension, 'percentage': 'Fund allocation %'})
        st.caption(format_message('Provider aggregate · {as_of} · These categories are not assigned to individual securities.',
            as_of=provider['as_of']))
        if link := _source_url(provider['source']):
            st.markdown(format_message('[Summary source]({source})', source=link))
    else:
        coverage = fund.constituents.weight.sum()
        if coverage < 1 - 1e-8:
            st.caption(format_message('Partial holdings summary · {coverage:.2%} covered; Other retains the remainder. These are not '
                'whole-fund issuer, country or currency totals.',
                coverage=coverage))
        st.caption(format_message('Calculated from holdings dated {as_of}; missing metadata remains Unknown.', as_of=fund.as_of))
    if dimension == 'Denomination currency':
        st.caption(tr('Security denomination, not net currency risk after hedging.'))
    if dimension == 'Issuer':
        st.caption(tr('Issuer identifiers group bonds without combining their security identities or merging with shares.'))
    chart = px.bar(frame, x='Fund allocation %', y=dimension, orientation='h')
    chart.update_layout(yaxis={'categoryorder': 'total ascending'}, height=max(280, min(650, len(frame) * 28)))
    st.plotly_chart(chart_hover(chart), width='stretch', key=f'{key_prefix}fund_summary_chart_{fund.fund_id}',
                    config=chart_config(toolbar='hover'))
    st.dataframe(frame, hide_index=True, width='stretch')
    labels = {'modelOad': 'Effective duration (years)', 'effectiveDuration': 'Effective duration (years)',
              'weightedAvgLife': 'Weighted average maturity (years)', 'weightedAverageMaturity': 'Weighted average maturity (years)',
              'yieldToWorst': 'Yield to worst (%)', 'weightedAverageYieldToMaturity': 'Yield to maturity (%)',
              'weightedAvgCoupon': 'Weighted average coupon (%)', 'weightedAverageCoupon': 'Weighted average coupon (%)'}
    for key, item in fund.summaries.items():
        if key in labels and 'value' in item:
            st.caption(format_message('{labels}: {value:.2f} · Provider figure as of {as_of}',
                labels=labels[key], value=item['value'], as_of=item['as_of']))
            if link := _source_url(item['source']):
                st.markdown(format_message('[Metric source]({source})', source=link))
