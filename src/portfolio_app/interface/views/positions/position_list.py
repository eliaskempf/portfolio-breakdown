"""Accessible position list with stable row identities for opening the editor."""

from portfolio_app.interface.shared.language import format_message, tr
from portfolio_app.interface.shared.currency_display import money_label

from hashlib import sha256

import math

import pandas as pd
import streamlit as st
from portfolio_app.interface.shared.display_names import ambiguous_position_labels, instrument_name, position_names
from portfolio_app.interface.shared.list_ui import ListColumn, render_list
from portfolio_app.derivatives.option_presentation import option_groups, strategy_positions
from portfolio_app.derivatives.futures_presentation import future_summary, future_name


def list_context(path) -> str:
    return sha256(str(path.resolve()).encode()).hexdigest()[:16]


def position_rows(holdings, allocation=None, *, percent=False):
    buckets = {bucket.id: bucket.name for bucket in allocation.buckets} if allocation else {}
    total = holdings.current_value_reporting.sum() if 'current_value_reporting' in holdings else 0
    complete = 'current_value_reporting' in holdings and holdings.current_value_reporting.notna().all()
    def number(value):
        return float(value) if value is not None and math.isfinite(float(value)) else None
    unassigned = tr('Unassigned')
    rows = []
    for row in holdings.itertuples():
        value = number(getattr(row, 'current_value_reporting', None))
        gain = number(getattr(row, 'unrealized_gain_reporting', None))
        gain_reporting = gain
        return_pct = number(getattr(row, 'return_pct', None)) if gain is not None else None
        if percent and gain is not None:
            gain = number(getattr(row, 'return_pct', None))
        rows.append(dict(id=row.position_id, name=instrument_name(row), fullName=row.name,
            ticker=getattr(row, 'ticker', ''), isin=getattr(row, 'isin', ''),
            account=getattr(row, 'account', ''), portfolio=getattr(row, 'portfolio', ''),
            bucket=buckets.get(getattr(row, 'bucket_id', ''), unassigned),
            quantity=number(getattr(row, 'contracts', row.shares)) if getattr(row, 'instrument_type', '') in ('future','option') else row.shares,
            value=value, allocation=100 * value / total if complete and total > 0 and value is not None else None,
            gain=gain, gainReporting=gain_reporting, returnPct=return_pct,
            exposure=number(getattr(row, 'delta_exposure_reporting', None) if getattr(row, 'instrument_type', '') == 'option'
                            else getattr(row, 'signed_notional_reporting', None)), note=getattr(row, 'performance_note', ''),
            valuationLabel=getattr(row, 'valuation_label', '') if isinstance(getattr(row, 'valuation_label', ''), str) else '',
            valuationDetail=getattr(row, 'valuation_detail', '') if isinstance(getattr(row, 'valuation_detail', ''), str) else ''))
        products = holdings.attrs.get('strategy_products', {}).get(row.position_id, ())
        if products:
            rows[-1]['openOnSelect'] = True
            rows[-1]['products'] = [dict(
                id=item['position_id'], name=item['name'], fullName=item['name'], account=row.account,
                bucket=buckets.get(item['bucket_id'], unassigned), portfolio=row.name,
                quantity=item['contracts'], value=None, allocation=None, returnPct=None,
                exposure=number(item['signed_notional_reporting']),
                gain=None if percent else number(item['unrealized_gain_reporting']),
                gainReporting=number(item['unrealized_gain_reporting']),
                title=' · '.join(filter(None, (row.name, item['valuation_detail']))),
                note=tr('Recorded product P&L across all maturities.'),
                editLabel=format_message('Edit {name}', name=item['name'])) for item in products]
        compact = getattr(row, 'valuation_status', '') in {'settlement', 'market_closed'}
        rows[-1]['valuationCompact'] = compact
        if compact:
            if getattr(row, 'valuation_status', '') == 'settlement':
                status = tr('Not current') if getattr(row, 'valuation_qualified', False) else tr('Market closed')
                rows[-1]['valuationDetail'] = rows[-1]['valuationLabel'] + ' · ' + status
            else:
                rows[-1]['valuationDetail'] = tr('Market closed · Latest available quote')
            rows[-1]['valuationLabel'] = 'ⓘ'
        note = rows[-1]['note']
        rows[-1]['note'] = ((note if isinstance(note, str) else '') + ' ' + rows[-1]['valuationDetail']).strip()
    return rows


def strategy_rows(holdings, rows, *, percent=False):
    """Render one strategy total and keep each signed contract available inline."""
    if 'option_strategy_name' not in holdings:
        return rows
    records = {row['id']: row for row in rows}
    omitted = set()
    for legs in option_groups(holdings):
        items = [records[pid] for pid in legs.position_id]
        first = items[0]
        first['openOnSelect'] = True
        info = legs.iloc[0]
        if len(items) > 1:
            children = []
            for item, leg in zip(items, legs.itertuples()):
                label = getattr(leg, 'option_contract', leg.name)
                children.append(dict(item, id='contract:' + item['id'], name=label, title=label,
                                     note=tr('Open contracts only. A net premium may have no individual fill prices.')))
            first.update(name=info.option_strategy_name, fullName=' · '.join(child['name'] for child in children),
                         quantity=info.get('option_units'), optionCombination=True, products=children)
            for field in ('value', 'allocation', 'exposure'):
                values = [item[field] for item in items]
                first[field] = sum(values) if None not in values else None
            omitted.update(legs.position_id.iloc[1:])
        if 'option_gain' in legs and len(legs) == info.option_leg_count:
            gain = float(info.option_gain) if pd.notna(info.option_gain) else None
            pct = float(info.option_return) if pd.notna(info.option_return) else None
            note = tr('Strategy gain includes all trades and charges. Return uses the opening debit.')
            if info.option_transfer_pending:
                note = tr('Missing share transfer price.')
            elif info.option_missing_fx:
                note = tr('Missing execution FX.')
            elif gain is None:
                note = tr('Missing option price or current exchange rate.')
            elif pct is None:
                note = tr('Strategy gain includes all trades. A percentage requires a single opening debit.')
            first.update(gainReporting=gain, returnPct=pct, gain=pct if percent else gain, note=note)
    return [row for row in rows if row['id'] not in omitted]


def _sold_position_lookup(path, revision, hidden):
    labels = position_names(hidden, account='always')
    for row in hidden.itertuples():
        ticker = getattr(row, 'ticker', '')
        if ticker and not labels[row.position_id].endswith(' · ' + ticker):
            labels[row.position_id] += ' · ' + ticker
    key = 'positions_hidden_lookup_' + list_context(path)

    def open_transactions():
        identity = st.session_state[key]
        if identity in labels:
            st.session_state[key] = None
            st.session_state['position_edit_open_request'] = dict(id=identity, action='details', history_target='transactions',
                                                                 context=list_context(path), revision=revision)

    label = tr('Find a sold or empty position')
    st.selectbox(label, sorted(labels, key=labels.get), format_func=labels.get, index=None, placeholder=label,
                 key=key, on_change=open_transactions, label_visibility='collapsed', width=290,
                 help=tr('Open a zero-unit position to review its transactions. Your display preference stays the same.'))


def render_position_list(path, snapshot, allocation=None, *, valued=None, account_valued=None,
                         exposure_result=None, percent=False, demo=False, hide_empty=False) -> None:
    from portfolio_app.interface.views.analytics.position_metrics_ui import position_metric_toolbar, render_position_metric_sources
    all_holdings = snapshot.holdings if valued is None else valued
    held = all_holdings.shares.ne(0) if hide_empty else None
    holdings = all_holdings.loc[held] if hide_empty else all_holdings
    displayed = strategy_positions(holdings)
    view, metric_columns, metrics, detail = position_metric_toolbar(
        displayed, path.parent, demo=demo, account_valued=account_valued, exposure_result=exposure_result)
    if view in ('Holdings', 'History') and len(holdings) < len(all_holdings):
        _sold_position_lookup(path, snapshot.revision, all_holdings.loc[~held])
    if view == 'History':
        from portfolio_app.interface.views.history.history_status_ui import render_history_status_list
        render_history_status_list(path, snapshot, displayed, demo=demo, option_rows=holdings)
        return
    rows = strategy_rows(holdings, position_rows(holdings, allocation, percent=percent), percent=percent)
    instruments = holdings.set_index('position_id').id.to_dict()
    for row in rows:
        # A representative leg is a navigation link, never a strategy metric.
        if row.get('optionCombination'):
            continue
        row.update(metrics.get(instruments[row['id']], {}))
    context = list_context(path)
    def open_position(event):
        st.session_state['position_edit_open_request'] = dict(event, revision=snapshot.revision)

    columns = [('name', 'Investment'), ('bucket', 'Category') if allocation else ('portfolio', 'Portfolio / sleeve'),
               ('quantity', 'Quantity'), ('value', 'Value'), ('allocation', 'Allocation (%)'),
               ('gain', 'Return (%)' if percent else 'Gain')]
    if view != 'Holdings':
        columns = [('name', 'Investment'), ('value', 'Value'), *metric_columns]
    elif 'option_strategy_name' in holdings or any('products' in row for row in rows):
        columns.append(('exposure', 'Exposure'))
    _render_table(rows, columns, context=context, revision=snapshot.revision, on_open=open_position, freshness_rows=holdings)
    render_position_metric_sources(detail)


def overview_position_rows(valued, config, *, future=None):
    selected = valued.loc[valued.position_id.ne('future:overlay')]
    rows = strategy_rows(selected, position_rows(selected, config))
    # Overview has no quantity column. Show the count under each product name.
    for row in rows:
        for product in row.get('products', ()):
            product['valuationLabel'] = tr('Contracts') + f" · {product['quantity']:g}"
    if future is not None and (future.contracts or future.reference_capital_eur is not None):
        funded = future.reference_capital_eur is not None
        total = valued.loc[valued.position_id.ne('future:overlay'), 'current_value_reporting'].sum() + (future.capital_value if funded else 0.)
        if funded:
            for row in rows:
                row['allocation'] = 100 * row['value'] / total if total > 0 and row['value'] is not None and valued.current_value_reporting.notna().all() else None
        rows.append(dict(id='future:overlay', name=future_name(future), details=future_summary(future),
            fullName='Saved mock equity index future', ticker=future.instrument, isin='', account='',
            portfolio='', bucket=future.bucket_id, quantity=future.contracts, value=future.capital_value if funded else None,
            allocation=100 * future.capital_value / total if funded and total > 0 and valued.current_value_reporting.notna().all() else None,
            gainReporting=future.lifetime_gain, returnPct=future.reference_return_pct, exposure=future.notional,
            note='Lifetime gain after transaction fees / fixed reference capital; funding is not gain.' if funded else 'Cumulative mock futures P&L, included once in portfolio value. No return on margin is implied.'))
    return rows


def render_overview_positions(valued, config, *, context, scope, open_position=None, edit_position=None,
                              future=None, open_future=None):
    rows = overview_position_rows(valued, config, future=future)
    if future and future.proxy_position_id:
        for row in rows:
            if row['id'] == 'future:overlay':
                row['companionId'] = future.proxy_position_id
    revision = sha256(repr(rows).encode()).hexdigest()

    def open_row(event):
        if event['id'] == 'future:overlay':
            if open_future:
                open_future()
            return
        callback = edit_position if event['action'] == 'edit' else open_position
        if callback:
            callback(event['id'])

    columns = [('name', 'Investment'), ('value', 'Value'), ('allocation', f'% of {scope}'),
               ('returnPct', 'Return (%)'), ('gainReporting', 'Gain')]
    _render_table(rows, columns, context=context, revision=revision, on_open=open_row,
                  interactive=bool(open_position), editable=bool(edit_position), details_column='name', freshness_rows=valued)


def _render_table(rows, columns, *, context, revision, on_open, interactive=True, editable=True, details_column=None, freshness_rows=None):
    holdings_view = any(field in ('gain', 'gainReporting') for field, _ in columns)
    products = {}
    for row in rows:
        children = row.pop('products', None)
        if not children or not (holdings_view or row.get('optionCombination')):
            continue
        products[row['id']] = children
        if not holdings_view:
            for child in children:
                child['valuationLabel'] = tr('Contracts') + f" · {child['quantity']:g}"
    if products:
        revision = sha256(repr((revision, products)).encode()).hexdigest()
    else:
        products = None
    contract_ids = {child['id']: child['id'].removeprefix('contract:')
                    for group in (products or {}).values() for child in group
                    if child['id'].startswith('contract:leg:')}
    qualified = ambiguous_position_labels((row['id'], row['name'], row['fullName'], row['account']) for row in rows)
    for row in rows:
        if row['id'] in qualified:
            row['name_display'] = qualified[row['id']]
        row['title'] = ' · '.join(value for value in [row['fullName'], row['ticker'], row['isin'], row['account']] if value)
        row['editLabel'] = format_message('Edit {name}', name=qualified.get(row['id'], row['name'] + (' · ' + row['account'] if row['account'] else '')))
    from portfolio_app.analytics.fundamentals import DEFINITIONS
    def metric_help(field):
        definition = DEFINITIONS.get(field.removeprefix('metric_'))
        return definition.description if definition else 'Saved position attribute; missing values appear as a dash.'
    numeric = {'quantity', 'value', 'allocation', 'gain', 'returnPct', 'gainReporting', 'exposure'}
    column_specs = [ListColumn(field, money_label(tr(label)) if field in {'value', 'gainReporting', 'exposure'} or (field == 'gain' and label == 'Gain') else tr(label), numeric=field in numeric or field.startswith('metric_'), decimals=10 if field == 'quantity' else 2,
                              signed=field in {'gainReporting', 'metric_revenue_growth', 'metric_earnings_growth'} or (field == 'gain' and label == 'Gain'),
                              directional=field == 'returnPct' or (field == 'gain' and label == 'Return (%)'),
                              wrap=field == 'name', secondary='valuationLabel' if field == 'name' else '',
                              secondary_help='valuationDetail' if field == 'name' else '',
                              secondary_compact='valuationCompact' if field == 'name' else '',
                              display=field + '_display' if field == 'name' or field.startswith('metric_') else '',
                              help={'name': 'Investment name; select a row for position details.',
                                    'quantity': 'Units held, contracts or sets of the displayed option legs.',
                                    'exposure': 'Signed futures notional in portfolio currency. Exposure is separate from capital value.',
                                    'value': 'Current signed market exposure in portfolio currency.' if label == 'Exposure' else 'Current value in portfolio currency at the available unit price and exchange rate.',
                                    'allocation': ('Current market exposure' if label == '% of exposure' else 'Current position value') + ' as a percentage of ' + (label.removeprefix('% of ') if label.startswith('% of ') else 'the displayed portfolio selection') + '.',
                                    'portfolio': 'Optional portfolio or strategy grouping saved with this position.',
                                    'account': 'Account or storage location saved with this position.',
                                    'returnPct': 'Gain relative to purchase cost, opening debit or futures reference capital.',
                                    'gainReporting': 'Unrealized holdings gain or cumulative strategy gain in portfolio currency.',
                                    'gain': 'Gain relative to purchase cost, opening debit or futures reference capital.' if label == 'Return (%)' else 'Unrealized holdings gain or cumulative strategy gain in portfolio currency.',
                                    'bucket': 'Category owning this position in the saved allocation hierarchy.',
                                    'metric_beta': 'Sensitivity to the selected benchmark on common weekly reporting-currency returns.',
                                    'metric_volatility': 'Annualized variability estimated from historical weekly reporting-currency returns.'}.get(field, metric_help(field)), tooltip='note' if field in {'gain', 'gainReporting', 'returnPct'} else ('title' if field == 'name' else field + '_note' if field.startswith('metric_') else '')) for field, label in columns]
    from portfolio_app.interface.shared.freshness_ui import render_freshness
    action = []
    def open_row(event):
        # A stale row can still receive a click before its replacement reaches
        # the browser. Let the full rerun finish mounting the new parent list.
        if event.get('stale'):
            st.session_state['position_dialog_host_ready'] = False
        if event['id'] in contract_ids:
            event = dict(event, id=contract_ids[event['id']])
        on_open(event)
        if st.session_state.get('position_edit_open_request') or st.session_state.get('position_edit_dialog'):
            from portfolio_app.interface.shared.dialog_runtime import route_position_callback
            route_position_callback()
        action.append(True)
    def render(current):
        if action:
            action.clear()
            st.rerun(scope='app')
        updated_rows = rows
        if current is not None:
            dynamic = {row['id']: row for row in position_rows(current)}
            fields = ('valuationLabel', 'valuationDetail', 'valuationCompact', 'note')
            updated_rows = [dict(row, **{field: dynamic[row['id']][field] for field in fields})
                            if row['id'] in dynamic and not row['id'].startswith('leg:') else row for row in rows]
        render_list(updated_rows, column_specs, key=f'position_list_{context}', context=context, title=tr('Positions'),
                    revision=revision, children=products, on_open=open_row if interactive else None, editable=editable, select_row=True,
                    search_label=tr('Filter positions'), search_hint=tr('Find by name, ticker, ISIN, account or category…'),
                    search_fields=['name', 'fullName', 'ticker', 'isin', 'account', 'portfolio', 'bucket'],
                    default_sort='value' if any(field == 'value' for field, _ in columns) else 'allocation', details_column=details_column)
    render_freshness(freshness_rows, render)
