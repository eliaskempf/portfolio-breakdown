"""Performance's read-only statement at a selected day's close."""
from portfolio_app.interface.shared.language import format_message, tr
from datetime import date

import streamlit as st

from portfolio_app.interface.shared.currency_display import money, reporting_currency
from portfolio_app.interface.shared.list_ui import ListColumn, render_list
from portfolio_app.interface.views.history.history_data_ui import HistoryReasonFormatter, scope_names
from portfolio_app.interface.shared.number_format import return_percent
from portfolio_app.interface.views.history.history_ui import portfolio_history_scope, prepared_history_calculation
from portfolio_app.performance.history_diagnostics import issue_kind
from portfolio_app.performance.history_observations import load_observations
from portfolio_app.performance.portfolio_snapshot import daily_change, portfolio_snapshot
from portfolio_app.portfolio.holdings import DataError


def open_date_view(default_date):
    st.session_state['strategic_historical_open'] = True
    st.session_state.setdefault('strategic_historical_date', default_date)


def _coverage_label(row):
    value = row.value
    if row.kind == 'Security' and row.quantity is None:
        return 'Supplied value · quantity unknown' if value.supplied else 'Quantity unknown'
    if value.amount is None:
        gaps = {issue_kind(reason) for reason in value.reasons}
        if gaps == {'price'}:
            return 'Missing price'
        if gaps == {'fx'}:
            return 'Missing FX'
        return 'Missing inputs'
    return 'Supplied value' if value.supplied else 'Valued'


def render_date_view(directory, config, holdings, displayed, journal, observation_snapshot, *, journal_revision):
    scope = portfolio_history_scope(directory, holdings, config, journal, '', displayed)
    observations, revision = observation_snapshot or load_observations(directory)
    calculation = prepared_history_calculation(directory, journal, observations, revision, journal_revision=journal_revision)
    names = scope_names(directory, journal, scope, holdings=holdings)
    formatter = HistoryReasonFormatter(journal, lambda: names)
    st.button(tr('Back to Performance'), key='historical_portfolio_back', type='tertiary', icon=':material/arrow_back:',
              on_click=st.session_state.update, kwargs={'strategic_historical_open': False})

    @st.fragment
    def statement():
        with st.container(key='historical_portfolio'):
            today = date.today()
            default = min(date.fromisoformat(st.session_state.get('strategic_historical_date') or today.isoformat()), today)
            earliest = calculation.event_dates(scope)
            minimum = min(default, date.fromisoformat(earliest[0]) if earliest else default,
                          date(today.year-10, 1, 1))
            heading = st.empty()
            stamp = st.date_input(tr('Portfolio date'), value=default, min_value=minimum, max_value=today,
                                  key=f'strategic_historical_picker_{directory.resolve()}_{scope.key}')
            if stamp is None:
                return
            st.session_state['strategic_historical_date'] = stamp.isoformat()
            currency = reporting_currency()
            heading.subheader(format_message('Portfolio on {stamp}', stamp=stamp.isoformat()))
            st.caption(format_message('End of day · {currency}', currency=currency), help=tr('Account equity includes cash, debt, outstanding payments and unsettled futures profit or loss.'))
            try:
                view = portfolio_snapshot(calculation, scope, stamp.isoformat(), currency)
            except (DataError, ValueError) as exc:
                st.error(str(exc))
                return
            _metrics(view, formatter)
            _daily_change(view, calculation, scope, formatter)
            _holdings(view, names, currency, scope.key)
            _account_balances(view, names, scope.key)
            _coverage_details(view, names, formatter)
    statement()


def _metrics(view, formatter):
    total, gain, twr = st.columns(3)
    total.metric(tr('Historical value'), money(view.value.amount), help='\n'.join(formatter.format(view.value.reasons)) or
                 ('Supplied total valuation.' if view.value.supplied else 'Total recorded equity at the selected close.'))
    if view.value.amount is None and view.known_subtotal is not None:
        total.caption(format_message('Partial · Known subtotal {known_subtotal}', known_subtotal=money(view.known_subtotal)))
    elif view.value.supplied:
        total.caption(tr('Supplied total'), help=tr('Dated total valuation. Individual values and quantities need their own evidence.'))
    gain_label = 'Known gain' + (' · partial' if view.gain.amount is not None and view.gain.partial else '')
    gain.metric(gain_label, money(view.gain.amount, signed=True), help='\n'.join(formatter.format(view.gain.reasons)) or view.gain.coverage_help)
    return_label = 'TWR' + (' · estimated' if view.estimated_return and view.time_weighted is not None else '')
    twr.metric(return_label, return_percent(view.time_weighted*100 if view.time_weighted is not None else None),
               help='\n'.join(formatter.format(view.return_reasons)) or f'Cumulative time-weighted return since {view.return_start}.')



def _daily_change(view, calculation, scope, formatter):
    panel = st.expander(tr('Daily change'), on_change='rerun')
    if not panel.open:
        return
    change = daily_change(calculation, scope, view)
    with panel:
        st.caption(format_message('{previous_date} → {stamp} · Closing values',
            previous_date=change.previous_date, stamp=view.stamp))
        total, flows, result = st.columns(3)
        total.metric(tr('Value change'), money(change.value_change, signed=True, missing='Unavailable'),
                     help=format_message('Previous close {amount} · Selected close {view_value_amount}',
                         amount=money(change.previous_close.amount), view_value_amount=money(view.value.amount)))
        flows.metric(tr('Net external flows'), money(change.net_flows, signed=True, missing='Unavailable'),
                     help=tr('Recorded contributions less withdrawals, including assets moved into or out of this portfolio.'))
        result.metric(tr('Investment result'), money(change.investment_result, signed=True, missing='Unavailable'),
                      help=tr('Change in value after external flows. Includes market prices, exchange rates, income and fees.'))
        if change.estimated and change.net_flows is not None:
            st.caption(tr('Estimated · Uses estimated transaction amounts'))
        for stamp, close in ((change.previous_date, change.previous_close), (view.stamp, view.value)):
            if close.supplied:
                st.caption(format_message('{stamp} · Supplied total valuation', stamp=stamp))
            carried = sorted({row.as_of for row in close.evidence if row.as_of != stamp})
            if carried:
                st.caption(format_message('{stamp} · Uses closing observations from {text}', stamp=stamp, text=', '.join(carried)))
        reasons = (*change.previous_close.reasons, *view.value.reasons, *change.flow_reasons)
        for reason in formatter.format(tuple(dict.fromkeys(reasons))):
            st.caption(reason)



def _holdings(view, names, currency, context):
    records = []
    for row in view.rows:
        amount = row.value.amount
        records.append({'id': row.kind + ':' + row.identity, 'Holding': names.get(row.identity, row.identity), 'Type': row.kind,
                        'Quantity': float(row.quantity) if row.quantity is not None else None,
                        'Value': float(amount) if amount is not None else None,
                        'Weight (%)': float(100*amount/view.value.amount) if amount is not None and view.value.amount else None,
                        'Coverage': _coverage_label(row)})
    if records:
        columns = [ListColumn('Holding', 'Holding', secondary='Type', translate_label=True), ListColumn('Quantity', 'Quantity', numeric=True, decimals=10, translate_label=True),
                   ListColumn('Value', f'Value ({currency})', numeric=True), ListColumn('Weight (%)', 'Weight (%)', numeric=True, translate_label=True),
                   ListColumn('Coverage', 'Coverage', translate_label=True)]
        render_list(records, columns, key='historical_holdings_list', title=tr('Historical holdings'),
                    context=context, default_sort='Value')
    else:
        st.caption(tr('No recorded holdings on this date.'))



def _account_balances(view, names, context):
    accounts = [row for row in view.rows if row.components]
    if not accounts:
        return
    panel = st.expander(tr('Account balances'), on_change='rerun')
    if panel.open:
        with panel:
            balances = []
            for row in accounts:
                for index, part in enumerate(row.components):
                    balances.append({'id': f'{row.identity}:{index}', 'Account': names[row.identity],
                                     'Balance': part.label, 'Amount': float(part.amount) if part.amount is not None else None,
                                     'Unit': part.unit})
            render_list(balances, [ListColumn('Account', 'Account', translate_label=True), ListColumn('Balance', 'Balance', translate_label=True),
                        ListColumn('Amount', 'Amount', numeric=True, decimals=10, translate_label=True), ListColumn('Unit', 'Unit', translate_label=True)],
                        key='historical_account_balances', title=tr('Account balances'), context=context)



def _coverage_details(view, names, formatter):
    panel = st.expander(tr('Coverage and valuation dates'), on_change='rerun')
    if not panel.open:
        return
    with panel:
        for row in view.rows:
            reasons = list(formatter.format(row.value.reasons))
            reasons.extend(f'{q.kind} · {q.as_of} · {q.source}' for q in row.value.evidence)
            if reasons:
                st.text(names.get(row.identity, row.identity) + ' — ' + ' · '.join(dict.fromkeys(reasons)))
        for reason in formatter.format((*view.value.reasons, *view.gain.reasons, *view.return_reasons)):
            st.text(str(reason))
        if view.value.supplied:
            for mark in view.value.evidence:
                st.text(format_message('Supplied total · {as_of} · {source}', as_of=mark.as_of, source=mark.source))
