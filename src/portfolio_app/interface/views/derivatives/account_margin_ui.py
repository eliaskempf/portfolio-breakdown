"""Manual collateral ownership and requirement coverage for actual accounts."""
from portfolio_app.interface.shared.language import option_labels, tr
from dataclasses import replace
from datetime import date
from hashlib import sha256
from uuid import uuid4

import pandas as pd
import streamlit as st
from portfolio_app.interface.shared.display_names import position_names

from portfolio_app.ledger.account_journal import Event, MarginRequirement, replay, save_journal
from portfolio_app.derivatives.account_margin import (
    adopt_liability, bind_holding, margin_coverage, reserve_collateral, validate_reservations,
)
from portfolio_app.derivatives.derivative_types import CURRENCIES, decimal
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.interface.shared.money import format_money


def _amount(label, key, default='0'):
    return decimal(st.text_input(label, value=default, key=key), label)


def _requirement_row(item, holding_names):
    return {'Date': item.as_of, 'Currency': item.currency,
            'Initial requirement': str(item.initial),
            'Maintenance requirement': str(item.maintenance),
            'Holding': holding_names.get(item.position_id, 'Unavailable holding' if item.position_id else 'Account total'), 'Source': item.source}


def _review_rows(original, proposed, holding_names):
    account_names = {account.id: account.name for account in proposed.accounts}
    reservations = replay(original).reservations
    rows = []
    for event in proposed.events:
        if event in original.events:
            continue
        reservation = reservations.get(event.collateral_id)
        holding_id = event.holding_id or (reservation.holding_id if reservation else '')
        row = {'Date': event.date,
               'Action': {'reserve': 'Reserve collateral', 'release': 'Release reservation',
                          'debt_open': 'Adopt existing liability'}.get(event.kind, event.kind),
               'Account': account_names.get(event.account_id, 'Unknown account'),
               'Holding': holding_names.get(holding_id, 'Cash' if not holding_id else 'Unavailable holding'),
               'Currency': reservation.currency if reservation else event.currency,
               'Quantity / native cash': str(reservation.amount if reservation else event.amount)}
        if event.kind == 'reserve':
            row['Haircut (%)'] = float(event.haircut * 100)
        if event.note:
            row['Note'] = event.note
        rows.append(row)
    rows += [{'Action': 'Link holding to account', 'Account': account_names[item.account_id],
              'Holding': holding_names.get(item.position_id, 'Unavailable holding')}
             for item in proposed.holding_links if item not in original.holding_links]
    rows += [dict(Action='Record margin requirement', Account=account_names[item.account_id],
                  **_requirement_row(item, holding_names))
             for item in proposed.margin_requirements if item not in original.margin_requirements]
    return rows


def _review(directory, original, revision, candidate, holdings_revision, key, holding_names):
    pending = st.session_state.get(key+'pending')
    if pending and pending[:3] != (candidate, revision, holdings_revision):
        st.session_state.pop(key+'pending')
        pending = None
        st.caption(tr('Review expired'), help=tr('The inputs or journal changed. Review the current entries before saving.'))
    if pending is None:
        if st.button(tr('Review collateral changes'), type='primary', key=key+'review'):
            replay(candidate)
            st.session_state[key+'pending'] = candidate, revision, holdings_revision, uuid4().hex
            st.rerun()
        return
    proposed, expected, expected_holdings, review_id = pending
    st.markdown(tr('**Reviewed account changes**'))
    st.dataframe(pd.DataFrame(_review_rows(original, proposed, holding_names)).fillna(''), hide_index=True)
    with st.container(horizontal=True):
        save = st.button(tr('Save reviewed collateral changes'), type='primary', key=key+'save_'+review_id)
        st.button(tr('Cancel review'), key=key+'cancel', on_click=st.session_state.pop, args=(key+'pending', None))
    if save:
        try:
            from portfolio_app.portfolio.actual_portfolio import freeze_position_keys, validate_links
            from portfolio_app.workspace.workspace_lock import workspace_lock
            with workspace_lock(directory):
                snapshot = freeze_position_keys(directory, expected_holdings)
                validate_links(proposed, snapshot.holdings)
                from portfolio_app.ledger.security_history import effective_holdings
                validate_reservations(proposed, effective_holdings(snapshot.holdings, proposed.securities))
                save_journal(directory, proposed, expected)
        except (DataError, OSError) as exc:
            st.error(str(exc))
        else:
            st.session_state.pop(key+'pending', None)
            st.session_state['accounts_notice'] = 'Collateral and account requirements saved.'
            st.rerun()


def render_account_margin(directory, journal, revision, holdings, valued, reporting_currency, fx_rates=None):
    """Display coverage without predicting broker margin calls or execution."""
    from portfolio_app.portfolio.positions import read_snapshot
    key = 'margin_'+sha256(str(directory.resolve()).encode()).hexdigest()[:10]+'_'
    if key+'event_ids' not in st.session_state or st.session_state.get(key+'revision') != revision:
        for stored in list(st.session_state):
            if stored.startswith(key) and stored.endswith('pending'):
                st.session_state.pop(stored, None)
        # Keep candidate identities stable across input reruns until a journal write.
        st.session_state[key+'event_ids'] = uuid4().hex, uuid4().hex
        st.session_state[key+'revision'] = revision
    event_id, reservation_id = st.session_state[key+'event_ids']
    if not journal.has_broker_workspace:
        st.info(tr('Create an account in Cash & financing before recording collateral.'))
        return
    snapshot = read_snapshot(directory/'holdings.csv')
    from portfolio_app.ledger.security_history import effective_holdings
    current_holdings = effective_holdings(snapshot.holdings, journal.securities)
    stale_history = ('history_journal_revision' in holdings.attrs
                     and holdings.attrs['history_journal_revision'] != revision)
    if stale_history or (not snapshot.holdings.equals(holdings) and not current_holdings.equals(holdings)):
        st.info(tr('Holdings changed. Reload before changing account bindings or collateral.'))
        return
    holdings = current_holdings
    if fx_rates is None:
        from portfolio_app.ledger.account_observations import load_observations
        _, fx_rates, _ = load_observations(directory)
    names = {account.id: account.name for account in journal.accounts if not account.cash_type}
    holding_names = dict(zip(holdings.position_id, holdings.name))
    contracts = {c.id: f'{c.product} · {c.expiry}' for c in journal.contracts}
    holding_names.update({p.id: contracts[p.contract_id] for p in journal.positions})
    from portfolio_app.interface.views.monitoring.monitoring_ui import request_monitoring
    left, middle, right = st.columns([3, 2, 2], vertical_alignment='bottom')
    account = left.selectbox(tr('Collateral account'), list(names), format_func=names.get, key=key+'account')
    denomination = middle.selectbox(tr('Coverage currency'), CURRENCIES, index=CURRENCIES.index(reporting_currency),
                                    key=key+'currency', help=tr('Pledged assets after haircuts, compared with recorded margin requirements. Foreign collateral does not settle cash obligations automatically.'))
    right.button(tr('Create account alert'), key=key+'monitoring', on_click=request_monitoring, kwargs={'account':account})
    try:
        coverage = margin_coverage(journal, holdings, valued, account, denomination,
                                   reporting_currency=reporting_currency, fx_rates=fx_rates)
        for issue in coverage.issues:
            st.warning(issue)
        columns = st.columns(3)
        for column, label, amount in zip(columns,
            ('Eligible collateral', 'Initial requirement headroom', 'Maintenance requirement headroom'),
            (coverage.eligible_collateral, coverage.initial_headroom, coverage.maintenance_headroom)):
            column.metric(tr(label), format_money(float(amount), denomination) if amount is not None else '—',
                          help=tr('Pending cash is excluded. Loans remain separate liabilities.'))
        if coverage.initial_requirement is None:
            st.caption(tr('Headroom needs complete FX and a recorded margin requirement.'))
        else:
            columns[1].caption(tr('Initial requirement')+' · '+format_money(coverage.initial_requirement, denomination))
            columns[2].caption(tr('Maintenance requirement')+' · '+format_money(coverage.maintenance_requirement, denomination))
        liquidity = pd.DataFrame([{'Currency': denomination,
            'Settled cash': str(coverage.settled_cash) if coverage.settled_cash is not None else 'Unavailable',
            'Cash less reservations': str(coverage.unreserved_cash) if coverage.unreserved_cash is not None else 'Unavailable',
            'Pending receipts / payments': str(coverage.pending_cash),
            'Explicit loans': str(coverage.loans)}])
        st.dataframe(liquidity, hide_index=True)
        if coverage.collateral:
            reservations = replay(journal).reservations
            st.dataframe(pd.DataFrame([{'Holding': holding_names.get(row.holding_id, 'Cash' if not row.holding_id else 'Unavailable holding'),
                'Unit': 'Shares / units' if row.holding_id else reservations[row.id].currency,
                'Quantity / native cash': str(row.reserved), 'Haircut (%)': float(row.haircut*100),
                f'Eligible ({denomination})': float(row.eligible_value) if row.eligible_value is not None else None,
                'Status': row.issue or 'Known'} for row in coverage.collateral]), hide_index=True)
    except DataError as exc:
        st.warning(str(exc))
    requirements = [item for item in journal.margin_requirements if item.account_id == account]
    if requirements:
        st.dataframe(pd.DataFrame([_requirement_row(item, holding_names) for item in requirements]), hide_index=True)
    actions = ('Reserve collateral', 'Release reservation', 'Link holding to account',
               'Record margin requirement', 'Adopt existing liability')
    if st.session_state.get('live_margin_data', False):
        actions += ('Import IBKR margin',)
    action = st.selectbox(tr('Collateral action'), actions, index=None, format_func=option_labels(),
                          key=key+'action')
    action_key = key+account+'_'+str(actions.index(action))+'_' if action else None
    if st.session_state.get(key+'current_action') != action_key:
        previous = st.session_state.get(key+'current_action')
        if previous:
            st.session_state.pop(previous+'pending', None)
            for name in list(st.session_state):
                if name.startswith(previous) and name.endswith(('_accounts', '_snapshot')):
                    st.session_state.pop(name, None)
        st.session_state[key+'current_action'] = action_key
    if action is None:
        return
    try:
        if action == 'Import IBKR margin':
            from portfolio_app.interface.views.derivatives.margin_ui import import_account
            candidate = import_account(journal, account, action_key+str(revision)+'_')
            if candidate == journal:
                st.caption(tr('Account margin is up to date.'))
                return
            if candidate is None:
                st.session_state.pop(action_key+'pending', None)
                return
            _review(directory, journal, revision, candidate, snapshot.revision, action_key, holding_names)
            return
        day = st.date_input(tr('Collateral / requirement date'), max_value=date.today(), key=action_key+'date')
        candidate = journal
        if action == 'Adopt existing liability':
            from portfolio_app.funds.leverage_settings import load_leverage_settings
            settings, _ = load_leverage_settings(directory)
            available = {item.id: item for item in settings.liabilities if item.id not in journal.adopted_liability_ids}
            if not available:
                st.info(tr('No unadopted legacy liabilities remain.'))
                return
            selected = st.selectbox(tr('Existing liability'), list(available), format_func=lambda x: available[x].name, key=action_key+'legacy')
            st.caption(tr('Adoption records its existing EUR debt without adding cash. The original settings remain preserved and are excluded from duplicate totals.'))
            candidate = adopt_liability(journal, available[selected], account, day.isoformat(), event_id)
        elif action == 'Record margin requirement':
            unit = st.selectbox(tr('Requirement currency'), CURRENCIES, key=action_key+'unit')
            identity = f'account-total:{account}:{unit}'
            existing = next((r for r in journal.margin_requirements if r.id == identity), None)
            initial = _amount('Initial margin requirement', action_key+unit+'initial', str(existing.initial) if existing else '0')
            maintenance = _amount('Maintenance margin requirement', action_key+unit+'maintenance', str(existing.maintenance) if existing else '0')
            source = st.text_input(tr('Requirement source / note'), value='Manual account requirement', key=action_key+'source')
            requirement = MarginRequirement(identity, account, unit, initial, maintenance, day.isoformat(), source)
            candidate = replace(journal, margin_requirements=tuple(item for item in journal.margin_requirements if item.id != identity)+(requirement,))
            st.caption(tr('This saves the account total for the selected currency, replacing the total previously entered here.'))
        elif action == 'Release reservation':
            reservations = {item.id: item for item in replay(journal).reservations.values() if item.account_id == account}
            if not reservations:
                st.info(tr('No reservations to release in this account.'))
                return
            labels = {}
            for index, (identity, item) in enumerate(reservations.items(), 1):
                name = holding_names.get(item.holding_id, 'Unavailable holding') if item.holding_id else f'{item.currency} cash'
                amount = f'{item.amount:g} units' if item.holding_id else format_money(item.amount, item.currency)
                labels[identity] = f'{index}. {name} · {amount} · {item.haircut:.0%} haircut'
            selected = st.selectbox(tr('Reservation to release'), list(reservations), format_func=labels.get,
                                    key=action_key+'release')
            candidate = reserve_collateral(journal, Event(event_id, day.isoformat(), 'release',
                account_id=account, collateral_id=selected,
                sequence=max((e.sequence for e in journal.events), default=0)+1), holdings)
        else:
            security = action == 'Link holding to account' or st.radio(tr('Collateral asset'), ('Cash', 'Security / asset'), format_func=option_labels(), key=action_key+'asset') == 'Security / asset'
            holding_id = ''
            unit = denomination
            if security:
                rows = {row['position_id']: row for row in holdings.to_dict('records')}
                bound = {item.position_id: item.account_id for item in journal.holding_links}
                adopted_cash = {item.position_id for item in journal.cash_links}
                eligible = [pid for pid, row in rows.items() if row.get('instrument_type') != 'cash'
                    and pid not in adopted_cash and (pid not in bound or bound[pid] == account)]
                if not eligible:
                    st.info(tr('No unassigned or account-owned security holdings are available.'))
                    return
                names = position_names(holdings.loc[holdings.position_id.isin(eligible)])
                holding_id = st.selectbox(tr('Collateral holding'), eligible, format_func=names.get, key=action_key+'holding')
                candidate = bind_holding(journal, holdings, holding_id, account)
            if action != 'Link holding to account':
                if security:
                    amount = _amount('Shares / units to reserve', action_key+'quantity')
                else:
                    unit = st.selectbox(tr('Cash collateral currency'), CURRENCIES, key=action_key+'cash_currency')
                    amount = _amount('Cash amount to reserve', action_key+'amount')
                haircut = _amount('Collateral haircut (%)', action_key+'haircut')/100
                if amount <= 0:
                    raise DataError('Enter a positive collateral amount or quantity.')
                candidate = reserve_collateral(candidate, Event(event_id, day.isoformat(), 'reserve',
                    account_id=account, currency=unit, amount=amount, holding_id=holding_id, haircut=haircut,
                    collateral_id=reservation_id, sequence=max((e.sequence for e in journal.events), default=0)+1), holdings)
        _review(directory, journal, revision, candidate, snapshot.revision, action_key, holding_names)
    except (DataError, ValueError) as exc:
        st.session_state.pop(action_key+'pending', None)
        st.info(tr(str(exc)))
