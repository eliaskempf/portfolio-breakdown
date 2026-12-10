"""Company ownership ranking for the Assets view of Exposure."""
from portfolio_app.interface.shared.language import format_message, tr
from hashlib import sha256

import streamlit as st

from portfolio_app.interface.views.exposure.stock_contribution_ui import render_stock_detail_views, stock_detail_heading

from portfolio_app.exposure.exposure_tables import asset_search_mask
from portfolio_app.exposure.exposure_workspace import analytical_signature
from portfolio_app.exposure.stock_exposure import load_company_identities, stock_exposure
from portfolio_app.interface.shared.company_tables import render_company_sources
from portfolio_app.interface.shared.currency_display import currency_symbol, money
from portfolio_app.interface.shared.detail_panels import render_detail_panel, render_view_fragment
from portfolio_app.interface.shared.dialog_runtime import close_dialog_button
from portfolio_app.interface.shared.input_cache import cached_input
from portfolio_app.interface.shared.list_ui import BOUNDED_LIST_HEIGHT, ListColumn, packed_frame_rows, render_list
from portfolio_app.interface.views.exposure.exposure_assets_ui import preview_facts, render_ranked_exposure_chart
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.strategic import category_labels


def _company_previews(sources, valued):
    # The source tree groups multiple securities in one fund by position.
    exposures = sources.rename(columns={'Company ID': 'asset_id', 'Source position': 'source_position_id',
                                        'Value': 'value', 'Origin': 'source_channel'})
    exposures['direct_or_indirect'] = exposures.source_channel.map({'Direct': 'direct', 'ETF-derived': 'indirect'})
    return preview_facts(exposures, valued)


def _render_ranking(companies, sources, facts, labels, list_key, current_view, show_tickers, wealth_detail):
    def pack():
        def count_label(company):
            more, *visible = facts['assets'][company]
            count = more + len(visible)
            return f'{count} position' + ('s' if count != 1 else '')
        table = companies.assign(Sources=companies['Company ID'].map(count_label))
        if show_tickers:
            # One issuer may represent multiple explicitly linked securities.
            symbols = sources[['Company ID', 'Ticker']].dropna().drop_duplicates()
            tickers = symbols.loc[symbols.Ticker.ne('')].groupby('Company ID', sort=False).Ticker.agg(', '.join)
            table['Tickers'] = table['Company ID'].map(tickers)
        return packed_frame_rows(table, id_column='Company ID')

    rows = cached_input('company_ranking_rows', list_key, pack, immutable=True)
    revision = sha256(repr(list_key).encode()).hexdigest()
    columns = [
        ListColumn('Company', 'Company', width=250, translate_label=True),
        ListColumn('Total', 'Total', numeric=True, width=145, help=tr('Direct shares plus ownership through selected funds.'), translate_label=True),
        ListColumn('Selected stock-universe %', '% of stocks', numeric=True, width=168,
                   help=tr('Share of selected equity holdings, including unresolved equity.'), translate_label=True),
        ListColumn('Whole-portfolio %', '% of selected portfolio', numeric=True, width=180,
                   help=tr('Share of the selected source portfolio before any company-specific category exclusions.'), translate_label=True),
        ListColumn('Sources', 'Sources', width=175, help=tr('Show the positions contributing to this company.'), translate_label=True),
        ListColumn('Direct', 'Direct', numeric=True, width=125, help=tr('Value of company shares held directly.'), translate_label=True),
        ListColumn('ETF-derived', 'ETF-derived', numeric=True, width=135,
                   help=tr('Value of company shares held through funds, using each fund’s constituent weights.'), translate_label=True),
    ]
    if show_tickers:
        columns.insert(1, ListColumn('Tickers', 'Tickers', width=110,
                                     help=tr('Tickers of the shares contributing to this company.'), translate_label=True))
    previews = dict(facts, symbol=currency_symbol(), entity='company', plural=tr('companies'), shareLabel=tr('of this exposure'))
    if len(rows.ids) < len(facts['assets']):
        previews['assets'] = {company: facts['assets'][company] for company in rows.ids}

    def open_company(event):
        tab_key = f"company_detail_view_{event['id']}"
        st.session_state[tab_key] = 'Contribution'
        st.session_state['exposure_open_company'] = event['id']

    def draw():
        render_list(rows, columns, key='exposure_company_ranking', context='exposure_company_ranking',
                    title=tr('Company exposure'), revision=revision, on_open=open_company, default_sort='Total',
                    max_height=BOUNDED_LIST_HEIGHT, page_size=100 if len(companies) > 200 else None,
                    preview_column='Sources', preview_value_column='Total', preview_share_column='Selected stock-universe %',
                    previews=previews)
        company = st.session_state.pop('exposure_open_company', None)
        if company in rows.ids:
            @st.dialog(tr('Company details'), width='large')
            def details():
                stock_detail_heading(companies.loc[companies['Company ID'].eq(company), 'Company'].iloc[0])
                render_stock_detail_views(company, key=f'company_detail_view_{company}',
                    sources=lambda active: render_company_sources(sources.loc[sources['Company ID'].eq(company)], labels),
                    contribution=wealth_detail)
                close_dialog_button(tr('Close company details'), key='exposure_company_sources_close')
            details()

    render_view_fragment('exposure_company_list', draw, current=current_view)


def render_stock_exposure(valued, funds, data_dir, *, query='', allocation=None, current_view=None,
                          contribution_key=None, identities=None, excluded_buckets=(), show_chart=False, show_tickers=False, wealth_detail=None):
    labels = category_labels(allocation) if allocation else {}
    try:
        if identities is None:
            identities = load_company_identities(data_dir / 'company-identities.yaml')
        if contribution_key is None:
            contribution_key = analytical_signature(valued, funds, str(data_dir.resolve()), identities)
        key = (contribution_key, frozenset(excluded_buckets))
        result = cached_input('stock_exposure', key,
            lambda: stock_exposure(valued, funds, excluded_buckets=excluded_buckets, identities=identities), immutable=True)
    except DataError as exc:
        st.error(str(exc))
        return
    companies = result.companies
    query = query.strip()
    if query:
        names = companies.Company.str.contains(query, case=False, regex=False, na=False)
        security_ids = companies['Company ID'].str.extract(r'(?:^|:)([A-Za-z]{2}[A-Za-z0-9]{9}[0-9])$', expand=False)
        sources = result.sources
        matching_securities = sources.loc[asset_search_mask(sources['ISIN'], sources['Ticker'], query), 'Company ID']
        companies = companies.loc[names | companies['Company ID'].isin(matching_securities)
                                  | security_ids.str.contains(query, case=False, regex=False, na=False)]
    coverage = ('Partial company coverage · stock-universe percentages unavailable' if result.stock_value is None
                else f'Selected stock universe: {money(result.stock_value)}')
    st.caption(format_message('Companies only · Funded ownership · {coverage}', coverage=coverage), help=tr('Includes direct shares and the shares held through funds at their reported weights. '
               'Futures notional is excluded. Stock percentages include unresolved equity in the denominator. '
               'Portfolio percentages use the selected source scope before additional category exclusions. '
               'Search keeps both denominators unchanged. Separate share classes and depositary receipts combine only when linked to the same company.'))
    if not result.unresolved.empty:
        render_detail_panel('Holdings without a company breakdown', 'company_unresolved',
                            lambda: render_company_sources(result.unresolved, labels), current=current_view)
    if companies.empty:
        st.info(tr('No companies match this search.') if query else tr('No identified companies in the selected holdings.'))
    else:
        facts = cached_input('company_source_previews', key, lambda: _company_previews(result.sources, valued), immutable=True)
        _render_ranking(companies, result.sources, facts, labels, (key, query.casefold(), show_tickers), current_view, show_tickers, wealth_detail)
        if show_chart:
            render_ranked_exposure_chart(companies, 'Company')
    if not companies.empty:
        def show_sources():
            rows = result.sources
            if query:
                rows = rows.loc[rows['Company ID'].isin(companies['Company ID'])]
            render_company_sources(rows, labels)

        render_detail_panel('Company exposure by source', 'company_sources', show_sources, current=current_view)
