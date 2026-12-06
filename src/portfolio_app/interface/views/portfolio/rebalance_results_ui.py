"""Shared result layout for portfolio and category plans."""

from portfolio_app.interface.shared.currency_display import money_format, money, currency_symbol
from portfolio_app.interface.shared.ui_help import column_help
from html import escape

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.number_format import change_columns
from portfolio_app.interface.shared.list_ui import ListColumn, frame_rows, render_list
from portfolio_app.portfolio.rebalance_tables import portfolio_impact, suggested_trades
from portfolio_app.portfolio.strategic import category_labels


def planned_range_status(within_bands):
    return 'Within target ranges' if within_bands else 'Outside target ranges'


def show_table(table, *, scope='portfolio', cap_scope='portfolio'):
    config = {column: st.column_config.NumberColumn(format=money_format()) for column in table if column in {'Trade', 'Current', 'After', 'Reserved', 'Invested', 'Unallocated', 'Budget', 'Value', 'Known subtotal'}}
    config.update({column: st.column_config.NumberColumn(
        f'{"Planned" if column == "After %" else column.removesuffix(" %")} (% of {scope})', help='Allocation as a percentage of the scope named in this column.', format='%.2f %%')
        for column in table if column.endswith(' %')})
    config.update({'After': st.column_config.NumberColumn('Planned value', help='Estimated value after applying the suggested contribution plan.', format=money_format()),
                   'Current': st.column_config.NumberColumn('Current value', help='Current quantity multiplied by its price and converted to the portfolio currency where available.', format=money_format()),
                   'Trade': st.column_config.NumberColumn('Amount', help='Suggested purchase amount in the portfolio currency; no trade is placed.', format=money_format()),
                   'Max allocation %': st.column_config.NumberColumn(f'Maximum (% of {cap_scope})', help='Allocation as a percentage of the scope named in this column.', format='%.2f %%'),
                   'Gap (pp)': st.column_config.NumberColumn('Planned − target (pp)', help='Planned allocation minus its target, in percentage points.', format=None)})
    st.dataframe(change_columns(table, points=["Gap (pp)"]), hide_index=True, height='content', width='stretch', column_config=config)


def render_summary(table, amount, cash, *, minimum=False):
    columns = st.columns(4)
    trades = table['Trade']
    columns[0].metric('Trades', int(trades.ne(0).sum()),
                      help=f'{int(trades.gt(0).sum())} buys · {int(trades.lt(0).sum())} sells')
    columns[1].metric('Minimum new money' if minimum else 'New money', money(amount), help='Additional contribution used by this plan.')
    columns[2].metric('Invested contribution', money(amount - cash),
                      help='New money invested, excluding sale proceeds reinvested within the plan.')
    columns[3].metric('Unallocated cash', money(cash),
                      help='Included in the final planning value. This preview does not create a saved cash holding.')


def render_trades(table):
    st.subheader('Suggested trades')
    trades = suggested_trades(table)
    if trades.empty:
        st.info('No trades in this plan.')
    else:
        labels = {'Trade': 'Amount', 'Current': 'Current value',
                  'After': 'Planned value'}
        columns = [ListColumn(column, labels.get(column, column), help=column_help(column),
                              numeric=column in {'Trade', 'Current', 'After', 'Reserved', 'Invested', 'Unallocated', 'Budget', 'Value', 'Known subtotal'},
                              prefix=currency_symbol() + ' ' if column in {'Trade', 'Current', 'After', 'Reserved', 'Invested', 'Unallocated', 'Budget', 'Value', 'Known subtotal'} else '', color_signed=False)
                   for column in trades]
        render_list(frame_rows(trades), columns, key='rebalance_trades_list',
                    context=f"trades:{st.session_state.get('portfolio_workspace_context', '')}",
                    title='Suggested trades')


def render_impact(before, after, allocation, *, cash=0., key, scope=''):
    if st.button('View impact', key=key+'_preview'):
        open_impact(before, after, allocation, cash=cash, key=key, scope=scope)


def open_impact(before, after, allocation, *, cash, key, scope, purchase_ids=None, funding=None):
    st.session_state[key+'_scope'] = scope
    impact_dialog(before, after, allocation, cash=cash, key=key, purchase_ids=purchase_ids, funding=funding)


@st.dialog('Portfolio impact', width='large')
def impact_dialog(before, after, allocation, *, cash, key, purchase_ids=None, funding=None):
    names = {'': 'Whole portfolio', **category_labels(allocation)}
    parent = st.selectbox('Share of', list(names), format_func=names.get, key=key+'_scope')
    if parent:
        capital = after.loc[after.bucket_id.isin(allocation.descendants(parent)), 'current_value_reporting'].sum(skipna=False)
        st.metric('Planned category capital', money(capital, missing='Unknown'))
    if parent and purchase_ids is not None:
        from portfolio_app.portfolio.category_rebalancing import covered_members
        covered = covered_members(before, purchase_ids) | before.bucket_id.ne(parent)
        if not covered.all():
            st.caption('Share of holdings covered by targets')
            after = after.loc[after.position_id.isin(before.loc[covered, 'position_id'])]
            before = before.loc[covered]
    if funding:
        payer = before.loc[before.position_id.eq(funding), 'name']
        if not payer.empty:
            st.caption('Funding · ' + str(payer.iloc[0]))
    elif purchase_ids is not None:
        st.caption('Outside contribution')
    if not parent:
        st.metric('Planned portfolio capital', money(after.current_value_reporting.sum(skipna=False) + cash, missing='Unknown'))
    frame = portfolio_impact(before, after, allocation, extra_cash=cash, parent=parent)

    def number(value, suffix='', signed=False):
        if pd.isna(value):
            return '—'
        rounded = round(value, 2) or 0.
        text = f'{rounded:+.2f}' if signed and rounded else f'{rounded:.2f}'
        return text.rstrip('0').rstrip('.') + suffix

    def change(current, planned, suffix='', signed=False):
        if pd.isna(current) and pd.isna(planned):
            return '—'
        return (f'<span class="impact-pair"><span><span class="impact-sr">Current </span>{number(current, suffix, signed)}</span>'
                f' <span aria-hidden="true">→</span> <strong><span class="impact-sr">Planned </span>'
                f'{number(planned, suffix, signed)}</strong></span>')

    rows = []
    for name, current, planned, target, previous_gap, planned_gap in frame.itertuples(index=False, name=None):
        if current == planned == 0 and (pd.isna(target) or target == 0):
            continue
        rows.append(f'<tr><th scope="row">{escape(str(name))}</th><td>{number(target, "%")}</td>'
                    f'<td>{change(current, planned, "%")}</td><td>{change(previous_gap, planned_gap, signed=True)}</td></tr>')
    label = 'Category / investment' if parent else 'Category'
    st.html("""<style>
      .impact-sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
      .impact-table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
      .impact-table :is(td,th){padding:.55rem .35rem;text-align:right;border-bottom:1px solid var(--st-border-color)}
      .impact-table th:first-child{text-align:left;overflow-wrap:anywhere}
      .impact-table tbody th{font-weight:500}.impact-pair{display:inline-flex;align-items:center;gap:.32rem}
      .impact-pair strong{color:var(--st-link-color,var(--st-primary-color));font-weight:650}
      @media(max-width:600px){.impact-pair{flex-direction:column;gap:0;align-items:flex-end}
      .impact-pair [aria-hidden]{display:none}.impact-table :is(td,th){padding:.45rem .15rem}}
      </style><table class="impact-table"><thead><tr><th scope="col">""" + label + """</th><th scope="col">Target</th>
      <th scope="col">Weight<br><small>Current → Planned</small></th><th scope="col" title="Weight minus target in percentage points">Gap (pp)<br><small>Current → Planned</small></th>
      </tr></thead><tbody>""" + ''.join(rows) + '</tbody></table>')
