"""Shared result layout for portfolio and category plans."""

from portfolio_app.interface.shared.currency_display import money_format, money, currency_symbol
from portfolio_app.interface.shared.ui_help import column_help
import streamlit as st

from portfolio_app.interface.shared.number_format import change_columns
from portfolio_app.interface.shared.list_ui import ListColumn, frame_rows, render_list
from portfolio_app.portfolio.rebalance_tables import portfolio_impact, suggested_trades
from portfolio_app.portfolio.strategic import category_labels


def planned_range_status(within_bands):
    return ('The proposed allocation meets all target ranges.' if within_bands
            else 'The proposed allocation falls outside some target ranges.')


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
    if cash:
        st.info('Some contribution remains unallocated under the purchase rules. It is included in the final planning value.')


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


def render_impact(before, after, allocation, *, cash=0., key):
    with st.expander('Portfolio impact'):
        names = {'': 'Portfolio', **category_labels(allocation)}
        parents = ['', *[b.id for b in allocation.buckets if allocation.children(b.id)]]
        if st.session_state.get(key, '') not in parents:
            st.session_state[key] = ''
        parent = st.selectbox('Compare categories within', parents, help='Choose the parent whose child-category allocations should be compared.', format_func=names.get, key=key)
        st.caption(f'Percentages of {names[parent]}. Planned values include this plan’s trades.' +
                   (' Unallocated contribution is included in the portfolio total.' if cash and not parent else ''))
        show_table(portfolio_impact(before, after, allocation, extra_cash=cash, parent=parent), scope=names[parent])
