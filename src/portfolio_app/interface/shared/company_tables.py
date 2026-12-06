"""Funded company ownership tables used in Exposure and Overview."""
from portfolio_app.interface.shared.language import tr
import streamlit as st

from portfolio_app.interface.shared.currency_display import money_format
from portfolio_app.interface.shared.ui_help import column_help


def render_company_totals(companies):
    st.dataframe(companies.drop(columns='Company ID'), hide_index=True, width='stretch', column_config={
        'Direct': st.column_config.NumberColumn(format=money_format(), help=tr('Value of shares held directly in the selected positions.')),
        'ETF-derived': st.column_config.NumberColumn(format=money_format(), help=tr('Value attributed to the company inside the selected funds, using each fund’s constituent weights.')),
        'Total': st.column_config.NumberColumn(format=money_format(), help=column_help('Total')),
        'Selected stock-universe %': st.column_config.NumberColumn(format='%.2f %%', help=tr('Share of selected equity holdings, including unresolved equity.')),
        'Whole-portfolio %': st.column_config.NumberColumn(tr('% of selected portfolio'), format='%.2f %%',
            help=tr('Share of all positions in the selected source scope, before additional company-view exclusions.')),
    })


def render_company_sources(rows, labels):
    table = rows.drop(columns=['Source position', 'Company ID', 'Bucket'], errors='ignore')
    if labels or rows['Bucket'].ne('').any():
        table['Category'] = rows['Bucket'].map({'': 'Unassigned', **labels}).fillna('Unknown category')
    if 'Origin' in table:
        columns = ['Company', 'Origin', 'Source instrument', 'Account', 'Value']
        amount_label = 'Contribution'
    else:
        columns = ['Exposure', 'Status', 'Source instrument', 'Account', 'Value']
        amount_label = 'Value'
    st.dataframe(table, hide_index=True, width='stretch',
        column_order=[*columns, *(['Category'] if 'Category' in table else [])],
        column_config={'Value': st.column_config.NumberColumn(amount_label, format=money_format())})
