"""Read-only position details and instrument market-price history."""

from portfolio_app.interface.shared.language import column_labels, format_message, option_labels, tr
from functools import partial

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.currency_display import reporting_currency, money
from portfolio_app.interface.shared.display_names import instrument_name
from portfolio_app.interface.shared.quote_sources import describe_source, display_valuation_note
from portfolio_app.portfolio.valuation import valuation_sources
from portfolio_app.market.history import HistoryService, DemoHistoryProvider
from portfolio_app.market.market_data import history_for
from portfolio_app.portfolio.physical_assets import METALS
from portfolio_app.interface.shared.number_format import return_metric


def position_header(title):
    # Keep the native accessible dialog name; put visible actions alongside the
    # same asset heading, rather than in a separate, widely spaced metadata row.
    st.html('''<style>\n    [role="dialog"]:has(.st-key-position_detail_header) > h2[slot="title"] {display:none;}\n    [role="dialog"] .st-key-position_detail_header {padding-right:40px;}\n    /* Keep the top edge fixed as the content changes height.
       Only the body scrolls when the window reaches the viewport limit. */
    .stDialog:has(.st-key-position_detail_header) {padding:0;}
    .stDialog > div:has(.st-key-position_detail_header) {margin:24px auto;}
    [role="dialog"]:has(.st-key-position_detail_header) {
        max-height:calc(100dvh - 48px);
        display:flex;flex-direction:column;box-sizing:border-box;overflow:hidden;
    }
    [role="dialog"]:has(.st-key-position_detail_header) > div:last-child {
        flex:0 1 auto;min-height:0;overflow-y:auto;scrollbar-gutter:stable;overscroll-behavior:contain;
    }
    .st-key-position_summary [data-testid="stMetric"] {min-height:104px;}
    </style>''')
    with st.container(horizontal=True, horizontal_alignment='distribute', vertical_alignment='center', key='position_detail_header'):
        st.subheader(title, width='content')
        return st.container(horizontal=True, width='content', gap='small')


def render_position_detail(row, data_dir, *, demo=False, allocation=None, on_edit=None, funds=(),
                           input_revisions=None, checked_journal=None, qualified_name=None):
    actions = position_header(qualified_name or instrument_name(row))
    identifiers = [str(row.get(k) or '') for k in ('ticker', 'isin')]
    if any(identifiers):
        st.caption(' · '.join(x for x in identifiers if x))
    from portfolio_app.ledger.account_journal import load_journal
    journal, journal_revision = checked_journal() if checked_journal is not None else load_journal(data_dir)
    has_history = any(b.position_id == row.position_id and b.active for b in journal.securities)
    if input_revisions is None:
        from portfolio_app.portfolio.positions import read_snapshot
        # Standalone detail views have no owning CSV snapshot. Only an automatic
        # refresh will need its revision for the background publication check.
        holdings_revision = read_snapshot(data_dir / 'holdings.csv').revision if has_history and not demo else None
        input_revisions = holdings_revision, journal_revision
    elif input_revisions[1] != journal_revision:
        # A journal was published between selecting the effective row and opening it.
        st.rerun()
    view_key = f'position_edit_detail_view_{row.position_id}'
    views = ['History', 'Key metrics', 'Transactions', 'Details']
    if st.session_state.get(view_key) == 'Price history':
        st.session_state[view_key] = 'History'
    view = st.segmented_control(tr('Position detail view'), views, format_func=option_labels(),
        default='History', required=True, key=view_key, label_visibility='collapsed') or views[0]
    from portfolio_app.performance.position_summary import render_position_summary
    view_guard = partial(_position_view_guard, row.position_id, checked_journal=checked_journal)
    headline_repairs = render_position_summary(row, data_dir, journal, has_history=has_history, demo=demo, input_revisions=input_revisions,
                            is_active=view_guard(include_view=False))
    # The browser changes the radio before Python switches views. Remove the
    # outgoing panel from layout and hit testing as soon as the user selects
    # another view. Incoming controls can appear as soon as they are rendered.
    panels = {name: 'position_active_'+name.replace(' ', '_') for name in views}
    rules = []
    for index, panel in enumerate(panels.values(), 1):
        selected = f'[class*="st-key-position_edit_detail_view_"] [role="radio"]:nth-of-type({index})[aria-checked="true"]'
        rules.append(f'[role="dialog"]:has({selected}) .st-key-position_view_body '
                     f'[class*="st-key-position_active_"]:not(.st-key-{panel}) {{display:none!important;}}')
    st.html('<style>'+''.join(rules)+'</style>')
    with st.container(key='position_view_body'):
        # Streamlit addresses nested chart fragments by their position. Give
        # each view its own slot so a late chart update cannot replace the list.
        for name, panel in panels.items():
            with st.container(key=panel):
                if view == name:
                    _render_position_view(view, row, data_dir, journal, has_history, demo=demo, allocation=allocation, funds=funds,
                                          input_revisions=input_revisions, view_guard=view_guard, headline_repairs=headline_repairs)
                    st.html(f'<span hidden data-position-view-ready="{view}"></span>')
    # Header actions replace this dialog. Mount them after its body so a fast
    # click cannot interrupt the first render while it is still emitting rows.
    with actions:
        if on_edit:
            st.button(tr('Edit position'), icon=':material/edit:', on_click=on_edit)
        if row.get('ticker'):
            from portfolio_app.interface.views.monitoring.monitoring_ui import request_monitoring
            st.button(tr('Track'), help=tr('Track this asset in Monitoring'), icon=':material/notifications:',
                key='position_track_'+row.position_id, on_click=request_monitoring, kwargs={'symbol':row.ticker})


def _position_view_guard(position_id, *, include_view=True, checked_journal=None):
    """A polling fragment must not write into a later dialog view's DOM path."""
    keys = ('portfolio_workspace_context', 'position_edit_selected', 'position_edit_action', 'position_detail_generation')
    if include_view:
        keys += (f'position_edit_detail_view_{position_id}', f'position_edit_history_mode_{position_id}')
    expected = {key: st.session_state.get(key) for key in keys}

    def active():
        if (not st.session_state.get('position_edit_dialog', True)
                or any(st.session_state.get(key) != value for key, value in expected.items())):
            return False
        if checked_journal is not None:
            checked_journal()
        return True
    return active


def _render_position_view(view, row, data_dir, journal, has_history, *, demo, allocation, funds=(), input_revisions, view_guard, headline_repairs=None):
    if view == 'History':
        _render_history_view(row, data_dir, journal, has_history, demo=demo, allocation=allocation, input_revisions=input_revisions, view_guard=view_guard, headline_repairs=headline_repairs)
        return
    if view == 'Holdings':
        if not has_history:
            if row.get('instrument_type') == 'cash':
                st.caption(tr('Cash history is available in Accounts & futures.'))
                return
            st.caption(tr('Add and review transactions to see your holdings history.'))
            def open_transactions():
                st.session_state[f'position_edit_detail_view_{row.position_id}'] = 'Transactions'
            st.button(tr('Add transactions'), on_click=open_transactions)
            return
        from portfolio_app.interface.views.history.history_ui import render_history_results, _key
        from portfolio_app.performance.history_observations import HistoryScope
        render_history_results(data_dir,journal,HistoryScope((row.position_id,)),key=_key(data_dir,row.position_id)+'result_',label='Position value',automatic=not demo,show_summary=False,include_inputs=False,
                               is_active=view_guard(), input_revisions=input_revisions, headline_repairs=headline_repairs)
        return
    if view == 'Transactions':
        from portfolio_app.interface.views.history.history_ui import render_position_history
        render_position_history(data_dir, row)
        return
    if view == 'Key metrics':
        from portfolio_app.interface.views.analytics.position_metrics_ui import render_instrument_metrics
        render_instrument_metrics(row, data_dir, demo=demo)
        return
    if view == 'Price':
        if metal := METALS.get(row.get('price_source')):
            st.caption(format_message('{name} spot price history is not available yet.', name=metal.name))
            return
        from portfolio_app.interface.views.history.market_history_ui import render_market_history
        synthetic_prices = demo and not (data_dir / '.market-history-demo').exists()
        service = HistoryService(DemoHistoryProvider(data_dir), data_dir / '.cache' / 'history') if synthetic_prices else history_for(data_dir)
        render_market_history(row.ticker, data_dir, key=f'position_edit_history_{row.position_id}_',
            demo=synthetic_prices, manual=pd.notna(row.get('manual_price', float('nan'))), service=service,
            native_currency=row.get('quote_currency'), heading='',
            is_active=view_guard())
        return
    names = {b.id: b.name for b in allocation.buckets} if allocation else {}
    from portfolio_app.performance.performance import is_cash_balance
    quote_currency = row.get('quote_currency')
    target = row.get('reporting_currency') or reporting_currency()
    manual = row.get('price_status') == 'manual'
    if manual:
        price_label = 'Snapshot unit price' if row.get('import_source') == 'snapshot' else 'Manual unit price'
        date_label, observed = 'Valuation date', row.get('manual_price_date')
    else:
        price_label = 'Market price'
        date_label, observed = 'Quote date', row.get('price_observed_at')
    details = {'Quantity': f"{row.shares:g} {row.get('quantity_unit') or 'units'}",
               price_label: money(row.get('current_price'), currency=quote_currency or ''),
               date_label: observed if pd.notna(observed) and observed else '—'}
    sources = valuation_sources(row, row.position_id)
    if not manual and pd.notna(row.get('current_price')):
        details[tr('Price source')] = describe_source(sources.price, status=row.get('price_status'))
    if isinstance(quote_currency, str) and quote_currency and quote_currency != target:
        rate = row.get('fx_to_reporting')
        details[f'Exchange rate ({target} per {quote_currency})'] = f'{rate:.12g}' if pd.notna(rate) else 'Unavailable'
        if observed := row.get('fx_observed_at'):
            details['Exchange rate date'] = observed
        if pd.notna(rate):
            from portfolio_app.interface.shared.quote_sources import describe_rate
            details[tr('Exchange rate source')] = describe_rate(sources, row.get('fx_status'))
    details.update({'Account': row.get('account') or '—',
               'Category': names.get(row.get('bucket_id'), row.get('portfolio') or 'Unassigned'),
               'Average buy-in': money(row.get('acquisition_price'), currency=row.get('acquisition_currency') or 'currency unspecified'),
               'Total buy-in': money(row.shares * row.acquisition_price, currency=row.get('acquisition_currency') or 'currency unspecified'),
               'Unrealized gain': money(row.get('unrealized_gain_reporting'), signed=True),
               'Return on cost': return_metric(row.get('return_pct'), cash_balance=is_cash_balance(row)),
               'Reporting buy-in': money(row.get('cost_basis_reporting')),
               'Reporting average buy-in': money(row.get('cost_basis_reporting') / row.shares if row.shares else None)})
    if has_history:
        from datetime import date
        from portfolio_app.interface.shared.input_cache import observation_snapshot
        from portfolio_app.interface.views.history.history_ui import prepared_history_calculation
        observations, revision = observation_snapshot(data_dir)
        target = reporting_currency()
        calculation = prepared_history_calculation(data_dir, journal, observations, revision,
                                                   target=target, journal_revision=input_revisions[1])
        from portfolio_app.performance.gain_components import security_gain_components
        from portfolio_app.performance.gain_accounting import amount
        components = security_gain_components(journal, row.position_id, observations, date.today().isoformat(),
            target, current_value=amount(row.get('current_value_reporting')), calculation=calculation)
        realized_label, realized = 'Recorded realized gain', components.realized
        if realized is None and components.known_realized is not None:
            realized_label, realized = 'Known realized gain (partial)', components.known_realized
        details.update({realized_label: money(realized, signed=True),
                        'Recorded income (net)': money(components.income, signed=True),
                        'Other recorded expenses': money(components.expenses),
                        'Recorded purchase payments': money(components.purchase_payments),
                        'Recorded sale proceeds (net)': money(components.sale_proceeds)})
    with st.container():
        st.dataframe(pd.DataFrame(details.items(), columns=['Position', 'Details']), column_config=column_labels('Position', 'Details'), hide_index=True, width='stretch')
        if has_history and components.reasons:
            st.caption(tr('Some gain components need evidence'), help=' '.join(components.reasons))
    if has_history:
        from portfolio_app.interface.views.history.history_data_ui import render_history_data
        from portfolio_app.performance.history_observations import HistoryScope
        render_history_data(data_dir, journal, HistoryScope((row.position_id,)), observations, revision,
                            None, target, key=f'position_detail_{row.position_id}_')
    from portfolio_app.funds.etf import matching_fund
    if fund := matching_fund(row, funds):
        from portfolio_app.interface.views.funds.etf_ui import render_fund_details
        render_fund_details([fund], row.to_frame().T, key_prefix='position_detail_',
                            percentages_only=True)
    from portfolio_app.performance.cost_basis import active_components
    with st.expander(tr('Original costs and conversions')):
        parts = active_components(row)
        records = []
        for part in parts:
            conversion = part.get('conversions', {}).get(reporting_currency(), {})
            records.append({'Quantity': part['shares'], 'Original cost': part['amount'] or 'Unknown',
                'Currency': part['currency'] or 'Unknown', 'Purchase date': part['date'] or 'Unknown',
                'Conversion': conversion.get('method', 'Historical lookup' if part['date'] else 'Not supplied'),
                'Saved rate': conversion.get('rate', ''), 'Rate date': conversion.get('observed_on', '')})
        st.dataframe(pd.DataFrame(records), hide_index=True)
    if row.get('performance_note'):
        st.caption(row.performance_note)
    if row.get('valuation_note'):
        st.caption(display_valuation_note(row.valuation_note))


def _render_history_view(row, data_dir, journal, has_history, *, demo, allocation, input_revisions, view_guard, headline_repairs=None):
    from portfolio_app.interface.views.history.history_ui import _visible_records
    book = next((b for b in journal.securities if b.position_id == row.position_id), None)
    from portfolio_app.ledger.security_history import affected_positions, current_records
    related = any(affected_positions(owner, event).intersection({row.position_id})
                  for owner in journal.securities for event in current_records(owner))
    if book is None or not (_visible_records(book) or related):
        _render_position_view('Price', row, data_dir, journal, has_history, demo=demo, allocation=allocation, input_revisions=input_revisions, view_guard=view_guard, headline_repairs=headline_repairs)
        return
    key = f'position_edit_history_mode_{row.position_id}'
    preference = st.session_state.get('position_history_preferences', {}).get(row.position_id)
    default = preference or 'Price'
    if has_history and preference is None and key not in st.session_state:
        from portfolio_app.performance.history_scope import can_start_history_chart
        from portfolio_app.performance.history_observations import HistoryScope, load_observations
        scope = HistoryScope((row.position_id,))
        useful = can_start_history_chart(journal, scope)
        if not useful:
            from portfolio_app.interface.views.history.history_ui import prepared_history_view
            observations, revision = load_observations(data_dir)
            useful = prepared_history_view(data_dir, journal, scope, observations, revision).useful
        default = 'Holdings' if useful else 'Price'

    def remember():
        # Another queued callback may already have opened a different position
        # or workspace and retired this selector's widget state.
        selected = st.session_state.get(key)
        if selected not in ('Holdings', 'Price'):
            return
        preferences = dict(st.session_state.get('position_history_preferences', {}))
        preferences[row.position_id] = selected
        st.session_state['position_history_preferences'] = preferences

    mode = st.segmented_control(tr('History type'), ['Holdings', 'Price'], format_func=option_labels(), default=default,
        required=True, key=key, on_change=remember, label_visibility='collapsed',
        help=tr('Holdings: your value, invested capital and returns. Price: the instrument’s market price.')) or default
    # Clear the outgoing chart immediately, including its independently polling
    # fragment, while keeping the selector and outer dialog in place.
    rules = []
    for index, name in enumerate(['Holdings', 'Price'], 1):
        selector = (f'[role="dialog"]:has([class*="st-key-position_edit_history_mode_"] [role="radio"]:nth-of-type({index})[aria-checked="true"]) '
                    f'.st-key-position_history_body:not(:has([data-position-history-ready="{name}"]))')
        rules.append(selector+', '+selector+' * {visibility:hidden!important;}')
        other = 'Price' if name == 'Holdings' else 'Holdings'
        rules.append(f'[role="dialog"]:has([class*="st-key-position_edit_history_mode_"] [role="radio"]:nth-of-type({index})[aria-checked="true"]) '
                     f'.st-key-position_history_{other} {{display:none!important;}}')
    st.html('<style>'+''.join(rules)+'</style>')
    with st.container(key='position_history_body'):
        # Timed fragments address numeric DOM paths, not container keys. Keep
        # separate fixed slots so an in-flight Holdings update cannot land in
        # the new Price controls while the server processes a view switch.
        for name in ('Holdings', 'Price'):
            with st.container(key='position_history_'+name):
                if mode == name:
                    _render_position_view(mode, row, data_dir, journal, has_history, demo=demo, allocation=allocation, input_revisions=input_revisions, view_guard=view_guard, headline_repairs=headline_repairs)
                    st.html(f'<span hidden data-position-history-ready="{mode}"></span>')
