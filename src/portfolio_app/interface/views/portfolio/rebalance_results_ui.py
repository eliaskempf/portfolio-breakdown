"""Shared result layout for portfolio and category plans."""

from portfolio_app.interface.shared.language import column_labels, control_labels, format_message, localized_dialog, preferences, tr
from portfolio_app.interface.shared.currency_display import money_format, money, currency_symbol
from portfolio_app.interface.shared.ui_help import column_help
from html import escape

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.number_format import percentage, signed_number
from portfolio_app.interface.shared.list_ui import ListColumn, frame_rows, render_list
from portfolio_app.portfolio.rebalance_tables import portfolio_impact, suggested_trades
from portfolio_app.interface.shared.planning_labels import planning_category_labels


def planned_range_status(within_bands):
    return tr('Within target ranges') if within_bands else tr('Outside target ranges')


def show_table(table, *, scope=None, cap_scope='portfolio', category_display=None):
    scope = tr('portfolio') if scope is None else scope
    regional = preferences().region == 'de-DE'
    amount_format = None if regional else money_format()
    percent_format = None if regional else '%.2f %%'
    monetary = {'Trade', 'Current', 'After', 'Reserved', 'Invested', 'Unallocated', 'Budget', 'Value', 'Known subtotal'}
    config = column_labels(*table.columns)
    config.update({column: st.column_config.NumberColumn(tr(column), format=amount_format) for column in table if column in monetary})
    config.update({column: st.column_config.NumberColumn(
        format_message('{metric} (% of {scope})', metric=tr('Planned' if column == 'After %' else column.removesuffix(' %')), scope=scope), help=tr('Allocation as a percentage of the scope named in this column.'), format=percent_format)
        for column in table if column.endswith(' %')})
    config.update({'After': st.column_config.NumberColumn(tr('Planned value'), help=tr('Estimated value after applying the suggested contribution plan.'), format=amount_format),
                   'Current': st.column_config.NumberColumn(tr('Current value'), help=tr('Current quantity multiplied by its price and converted to the portfolio currency where available.'), format=amount_format),
                   'Trade': st.column_config.NumberColumn(tr('Amount'), help=tr('Suggested purchase amount in the portfolio currency; no trade is placed.'), format=amount_format),
                   'Max allocation %': st.column_config.NumberColumn(format_message('Maximum (% of {scope})', scope=tr(cap_scope)), help=tr('Allocation as a percentage of the scope named in this column.'), format=percent_format),
                   'Gap (pp)': st.column_config.NumberColumn(tr('Planned − target (pp)'), help=tr('Planned allocation minus its target, in percentage points.'), format=None)})
    formats = {'Gap (pp)': signed_number} if 'Gap (pp)' in table else {}
    if 'Action' in table and preferences().language != 'en':
        formats['Action'] = tr
    if regional:
        formats.update({column: money for column in table if column in monetary})
        formats.update({column: lambda value: percentage(value, 2) for column in table if column.endswith(' %')})
    if (formats or category_display) and 'Gap (pp)' not in table:
        # A new text-only Styler also generates strings for untouched numeric cells.
        # An empty native grid format retains its inferred precision for those columns.
        for column in table.select_dtypes(include='number'):
            if column not in formats and isinstance(config.get(column, ''), str):
                config[column] = st.column_config.NumberColumn(tr(column), format='')
    styled = table.style.format(formats, na_rep='—' if regional else None) if formats or category_display else table
    for row, name in (category_display or {}).items():
        styled.format(lambda value, label=name: label, subset=([row], ['Category']))
    st.dataframe(styled, hide_index=True, height='content', width='stretch', column_config=config)


def render_summary(table, amount, cash, *, minimum=False):
    columns = st.columns(4)
    trades = table['Trade']
    columns[0].metric(tr('Trades'), int(trades.ne(0).sum()),
                      help=format_message('{sum} buys · {trades_lt_sum} sells', sum=int(trades.gt(0).sum()), trades_lt_sum=int(trades.lt(0).sum())))
    columns[1].metric(tr('Minimum new money') if minimum else tr('New money'), money(amount), help=tr('Additional contribution used by this plan.'))
    columns[2].metric(tr('Invested contribution'), money(amount - cash),
                      help=tr('New money invested, excluding sale proceeds reinvested within the plan.'))
    columns[3].metric(tr('Unallocated cash'), money(cash),
                      help=tr('Included in the final planning value. This preview does not create a saved cash holding.'))


def render_trades(table, *, category_display=None):
    st.subheader(tr('Suggested trades'))
    trades = suggested_trades(table)
    if trades.empty:
        st.info(tr('No trades in this plan.'))
    else:
        labels = {'Trade': 'Amount', 'Current': 'Current value',
                  'After': 'Planned value'}
        columns = [ListColumn(column, labels.get(column, column), translate_label=True, help=tr(column_help(column)) if column_help(column) else '',
                              numeric=column in {'Trade', 'Current', 'After', 'Reserved', 'Invested', 'Unallocated', 'Budget', 'Value', 'Known subtotal'},
                              prefix=currency_symbol() + ' ' if column in {'Trade', 'Current', 'After', 'Reserved', 'Invested', 'Unallocated', 'Budget', 'Value', 'Known subtotal'} else '', color_signed=False)
                   for column in trades]
        if category_display:
            trades = trades.copy()
            for row in trades.index.intersection(category_display):
                trades.at[row, 'Category'] = category_display[row]
        if 'Action' in trades and preferences().language != 'en':
            trades = trades.assign(Action=trades.Action.map(tr))
        render_list(frame_rows(trades), columns, key='rebalance_trades_list',
                    context=f"trades:{st.session_state.get('portfolio_workspace_context', '')}",
                    title=tr('Suggested trades'))


def render_impact(before, after, allocation, *, cash=0., key, scope=''):
    if st.button(tr('View impact'), key=key+'_preview'):
        open_impact(before, after, allocation, cash=cash, key=key, scope=scope)


def open_impact(before, after, allocation, *, cash, key, scope, purchase_ids=None, funding=None):
    st.session_state[key+'_scope'] = scope
    impact_dialog(before, after, allocation, cash=cash, key=key, purchase_ids=purchase_ids, funding=funding)


@localized_dialog('Portfolio impact', width='large')
def impact_dialog(before, after, allocation, *, cash, key, purchase_ids=None, funding=None):
    impact_body(before, after, allocation, cash=cash, key=key, purchase_ids=purchase_ids, funding=funding)


def impact_body(before, after, allocation, *, cash, key, purchase_ids=None, funding=None):
    names = control_labels({'': tr('Whole portfolio')}, planning_category_labels(allocation))
    parent = st.selectbox(tr('Share of'), list(names), format_func=names.get, key=key+'_scope')
    if parent:
        capital = after.loc[after.bucket_id.isin(allocation.descendants(parent)), 'current_value_reporting'].sum(skipna=False)
        st.metric(tr('Planned category capital'), money(capital, missing=tr('Unknown')))
    if parent and purchase_ids is not None:
        from portfolio_app.portfolio.category_rebalancing import covered_members
        covered = covered_members(before, purchase_ids) | before.bucket_id.ne(parent)
        if not covered.all():
            st.caption(tr('Share of holdings covered by targets'))
            after = after.loc[after.position_id.isin(before.loc[covered, 'position_id'])]
            before = before.loc[covered]
    if funding:
        payer = before.loc[before.position_id.eq(funding), 'name']
        if not payer.empty:
            st.caption(format_message('Funding · {account}', account=payer.iloc[0]))
    elif purchase_ids is not None:
        st.caption(tr('Outside contribution'))
    if not parent:
        st.metric(tr('Planned portfolio capital'), money(after.current_value_reporting.sum(skipna=False) + cash, missing=tr('Unknown')))
    frame = portfolio_impact(before, after, allocation, extra_cash=cash, parent=parent, summary_label=tr)

    def number(value, suffix='', signed=False):
        if pd.isna(value):
            return '—'
        rounded = round(value, 2) or 0.
        text = f'{rounded:+.2f}' if signed and rounded else f'{rounded:.2f}'
        text = text.rstrip('0').rstrip('.')
        if preferences().region == 'de-DE':
            text = text.replace('.', ',')
            if suffix == '%':
                suffix = ' %'
        return text + suffix

    current_label, planned_label = escape(tr('Current')), escape(tr('Planned'))

    def change(current, planned, suffix='', signed=False):
        if pd.isna(current) and pd.isna(planned):
            return '—'
        return (f'<span class="impact-pair"><span><span class="impact-sr">{current_label} </span>{number(current, suffix, signed)}</span>'
                f' <span aria-hidden="true">→</span> <strong><span class="impact-sr">{planned_label} </span>'
                f'{number(planned, suffix, signed)}</strong></span>')

    rows = []
    for name, current, planned, target, previous_gap, planned_gap in frame.itertuples(index=False, name=None):
        if current == planned == 0 and (pd.isna(target) or target == 0):
            continue
        rows.append(f'<tr><th scope="row">{escape(str(name))}</th><td>{number(target, "%")}</td>'
                    f'<td>{change(current, planned, "%")}</td><td>{change(previous_gap, planned_gap, signed=True)}</td></tr>')
    label = escape(tr('Category / investment') if parent else tr('Category'))
    direction = escape(tr('Current → Planned'))
    st.html("""<style>
      .impact-sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
      .impact-table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
      .impact-table :is(td,th){padding:.55rem .35rem;text-align:right;border-bottom:1px solid var(--st-border-color)}
      .impact-table th:first-child{text-align:left;overflow-wrap:anywhere}
      .impact-table tbody th{font-weight:500}.impact-pair{display:inline-flex;align-items:center;gap:.32rem}
      .impact-pair strong{color:var(--st-link-color,var(--st-primary-color));font-weight:650}
      @media(max-width:600px){.impact-pair{flex-direction:column;gap:0;align-items:flex-end}
      .impact-pair [aria-hidden]{display:none}.impact-table :is(td,th){padding:.45rem .15rem}}
      </style>""" + f"""<table class="impact-table"><thead><tr><th scope="col">{label}</th><th scope="col">{escape(tr('Target'))}</th>
      <th scope="col">{escape(tr('Weight'))}<br><small>{direction}</small></th><th scope="col" title="{escape(tr('Weight minus target in percentage points'))}">{escape(tr('Gap (pp)'))}<br><small>{direction}</small></th>
      </tr></thead><tbody>""" + ''.join(rows) + '</tbody></table>')
