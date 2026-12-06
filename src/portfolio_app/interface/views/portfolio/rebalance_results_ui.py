"""Shared result layout for portfolio and category plans."""

from portfolio_app.interface.shared.language import localized_dialog, format_message, tr
from portfolio_app.interface.shared.currency_display import money_format, money, currency_symbol
from portfolio_app.interface.shared.ui_help import column_help
import streamlit as st

from portfolio_app.interface.shared.number_format import change_columns
from portfolio_app.interface.shared.list_ui import ListColumn, frame_rows, render_list
from portfolio_app.portfolio.rebalance_tables import portfolio_impact, suggested_trades
from portfolio_app.portfolio.strategic import category_labels


def planned_range_status(within_bands):
    return (tr('The proposed allocation meets all target ranges.') if within_bands
            else tr('The proposed allocation falls outside some target ranges.'))


def show_table(table, *, scope='portfolio', cap_scope='portfolio'):
    config = {column: st.column_config.NumberColumn(format=money_format()) for column in table if column in {'Trade', 'Current', 'After', 'Reserved', 'Invested', 'Unallocated', 'Budget', 'Value', 'Known subtotal'}}
    config.update({column: st.column_config.NumberColumn(
        format_message('{metric} (% of {scope})', metric=tr('Planned' if column == 'After %' else column.removesuffix(' %')), scope=scope), help=tr('Allocation as a percentage of the scope named in this column.'), format='%.2f %%')
        for column in table if column.endswith(' %')})
    config.update({'After': st.column_config.NumberColumn(tr('Planned value'), help=tr('Estimated value after applying the suggested contribution plan.'), format=money_format()),
                   'Current': st.column_config.NumberColumn(tr('Current value'), help=tr('Current quantity multiplied by its price and converted to the portfolio currency where available.'), format=money_format()),
                   'Trade': st.column_config.NumberColumn(tr('Amount'), help=tr('Suggested purchase amount in the portfolio currency; no trade is placed.'), format=money_format()),
                   'Max allocation %': st.column_config.NumberColumn(format_message('Maximum (% of {scope})', scope=cap_scope), help=tr('Allocation as a percentage of the scope named in this column.'), format='%.2f %%'),
                   'Gap (pp)': st.column_config.NumberColumn(tr('Planned − target (pp)'), help=tr('Planned allocation minus its target, in percentage points.'), format=None)})
    st.dataframe(change_columns(table, points=["Gap (pp)"]), hide_index=True, height='content', width='stretch', column_config=config)


def render_summary(table, amount, cash, *, minimum=False):
    columns = st.columns(4)
    trades = table['Trade']
    columns[0].metric(tr('Trades'), int(trades.ne(0).sum()),
                      help=format_message('{sum} buys · {trades_lt_sum} sells',
                          sum=int(trades.gt(0).sum()), trades_lt_sum=int(trades.lt(0).sum())))
    columns[1].metric(tr('Minimum new money') if minimum else tr('New money'), money(amount), help=tr('Additional contribution used by this plan.'))
    columns[2].metric(tr('Invested contribution'), money(amount - cash),
                      help=tr('New money invested, excluding sale proceeds reinvested within the plan.'))
    columns[3].metric(tr('Unallocated cash'), money(cash),
                      help=tr('Included in the final planning value. This preview does not create a saved cash holding.'))
    if cash:
        st.info(tr('Some contribution remains unallocated under the purchase rules. It is included in the final planning value.'))


def render_trades(table):
    st.subheader(tr('Suggested trades'))
    trades = suggested_trades(table)
    if trades.empty:
        st.info(tr('No trades in this plan.'))
    else:
        labels = {'Trade': 'Amount', 'Current': 'Current value',
                  'After': 'Planned value'}
        columns = [ListColumn(column, labels.get(column, column), help=column_help(column),
                              numeric=column in {'Trade', 'Current', 'After', 'Reserved', 'Invested', 'Unallocated', 'Budget', 'Value', 'Known subtotal'},
                              prefix=currency_symbol() + ' ' if column in {'Trade', 'Current', 'After', 'Reserved', 'Invested', 'Unallocated', 'Budget', 'Value', 'Known subtotal'} else '', color_signed=False)
                   for column in trades]
        render_list(frame_rows(trades), columns, key='rebalance_trades_list',
                    context=f"trades:{st.session_state.get('portfolio_workspace_context', '')}",
                    title=tr('Suggested trades'))


def render_impact(before, after, allocation, *, cash=0., key):
    with st.expander(tr('Portfolio impact')):
        names = {'': 'Portfolio', **category_labels(allocation)}
        parents = ['', *[b.id for b in allocation.buckets if allocation.children(b.id)]]
        if st.session_state.get(key, '') not in parents:
            st.session_state[key] = ''
        parent = st.selectbox(tr('Compare categories within'), parents, help=tr('Choose the parent whose child-category allocations should be compared.'), format_func=names.get, key=key)
        st.caption(f'Percentages of {names[parent]}. Planned values include this plan’s trades.' +
                   (' Unallocated contribution is included in the portfolio total.' if cash and not parent else ''))
        show_table(portfolio_impact(before, after, allocation, extra_cash=cash, parent=parent), scope=names[parent])
