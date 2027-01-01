"""One actionable history checklist inside the existing Positions views."""
from portfolio_app.interface.shared.language import format_message, tr
from datetime import date
from hashlib import sha256

import streamlit as st

from portfolio_app.interface.shared.background_ui import refresh_allowed, status_fragment
from portfolio_app.interface.shared.dialog_runtime import local_fragment_updates
from portfolio_app.interface.shared.render_sections import render_sections

from portfolio_app.ledger.account_journal import load_journal
from portfolio_app.interface.shared.currency_display import reporting_currency
from portfolio_app.interface.shared.display_names import position_names
from portfolio_app.interface.views.history.history_data_ui import HistoryReasonFormatter
from portfolio_app.performance.history_observations import HistoryScope
from portfolio_app.performance.history_status import position_history_statuses
from portfolio_app.interface.shared.input_cache import cached_input, observation_snapshot
from portfolio_app.interface.shared.list_ui import ListColumn, render_list
from portfolio_app.interface.views.positions.position_list import list_context


def render_history_status_list(path, snapshot, holdings, *, demo=False, option_rows=None):
    from portfolio_app.performance.personal_history_refresh import refresher, RefreshStatus
    journal, _ = load_journal(path.parent)
    children = {}
    if option_rows is not None:
        from portfolio_app.derivatives.option_presentation import option_groups
        for legs in option_groups(option_rows):
            if len(legs) > 1:
                children[legs.position_id.iloc[0]] = [
                    dict(id='contract:' + leg.position_id, name=f'{leg.contracts:g} × {leg.option_contract}',
                         freshness=leg.quote_date or '—', action=tr('Strategy details'))
                    for leg in legs.itertuples()
                ]
    selected = set(holdings.position_id)
    owners = {p.id: p.account_id for p in (*journal.positions, *journal.investments)}
    owners.update({p.position_id: p.account_id for p in journal.cash_links})
    accounts = {owners[p] for p in selected if p in owners}
    performance_ids = set(journal.performance_ids)
    strategies = {s.id: s.performance_id for s in journal.option_strategies}
    for row in holdings.itertuples():
        if getattr(row, 'instrument_type', '') == 'option' and row.strategy_id in strategies:
            accounts.add(strategies[row.strategy_id])
        elif getattr(row, 'account_id', '') in performance_ids:
            accounts.add(row.account_id)
    scope = HistoryScope(tuple(b.position_id for b in journal.securities if b.active and b.position_id in selected), tuple(accounts))
    target = reporting_currency()
    refresh = RefreshStatus() if demo else refresher.request(path.parent, journal, scope, target)

    @st.fragment
    def checklist():
        current, revision = load_journal(path.parent)
        observations, evidence_revision = observation_snapshot(path.parent)
        displayed = revision, evidence_revision
        published = displayed
        sections = render_sections('history_status_', 'refresh', 'list')

        @local_fragment_updates()
        def update_checklist():
            st.rerun()

        @status_fragment()
        def status(poll):
            nonlocal refresh, published
            if refresh.pending and not refresher.pending(path.parent):
                latest, journal_revision = load_journal(path.parent)
                refresh = refresher.request(path.parent, latest, scope, target)
                published = journal_revision, observation_snapshot(path.parent)[1]
            if refresh.pending:
                st.caption(tr('Loading historical prices and FX…'))
                poll(2)
            elif published != displayed:
                if refresh_allowed():
                    if published[0] != revision:
                        st.rerun()  # A journal edit can also change the holdings on the parent page.
                    update_checklist()
                poll(2)
            elif refresh.errors:
                if st.button(tr('Retry prices'), key='history_status_retry'):
                    latest, _ = load_journal(path.parent)
                    refresh = refresher.request(path.parent, latest, scope, target, force=True)
                    update_checklist()

        with sections['list']:
            _render_history_status_list(path, snapshot, holdings, current, observations, displayed, children)
        with sections['refresh']:
            status()

    checklist()


def _render_history_status_list(path, snapshot, holdings, journal, observations, revisions, children=None):
    journal_revision, observations_revision = revisions
    target = reporting_currency()
    signature = (str(path.parent.resolve()), snapshot.revision, journal_revision, observations_revision,
                 target, date.today(), tuple((row.position_id, getattr(row, 'instrument_type', ''), getattr(row, 'account_id', '')) for row in holdings.itertuples()))
    statuses = cached_input('position_history_status', signature,
        lambda: position_history_statuses(holdings, journal, observations, target=target))
    only_issues = st.checkbox(tr('Only show positions needing attention'), value=True, key='positions_history_only_issues',
        help=tr('Checks use saved evidence and the recorded interval. Matching balances cannot prove that no transactions are missing.'))
    st.caption(tr('Select a position to review its history.'))
    names = position_names(holdings)
    options = set(holdings.loc[holdings.instrument_type.eq('option'), 'position_id']) if 'instrument_type' in holdings else set()
    formatter = HistoryReasonFormatter(journal, lambda: names)
    details = {item.position_id: item for item in statuses}
    rows = []
    for item in statuses:
        if only_issues and not item.needs_attention:
            continue
        explanations = formatter.format(item.reasons, limit=4)
        rows.append(dict(id=item.position_id, name=names[item.position_id], transactions=item.transactions,
                         market=item.market, money_weighted=item.money_weighted, time_weighted=item.time_weighted, freshness=item.freshness, action=tr('Strategy details') if item.position_id in options else item.action, explanation=((f'Checked {item.start} – {item.end}. ' if item.start else '')+' '.join(explanations))))
        if children and item.position_id in children:
            legs = children[item.position_id]
            rows[-1].update(openOnSelect=True, groupLabel=format_message('{count} legs', count=len(legs)))
            for leg in legs:
                details[leg['id']] = item
    if not rows:
        st.info(tr('No missing history inputs detected for these positions.') if statuses else tr('No positions to check.'))
        return
    def open_position(event):
        item = details[event['id']]
        if children and item.position_id in children:
            event = dict(event, id=item.position_id)
        st.session_state['position_edit_open_request'] = dict(event, context=list_context(path), revision=snapshot.revision, history_target=item.target, history_screen=item.screen)
        from portfolio_app.interface.shared.dialog_runtime import route_position_callback
        route_position_callback()
    columns = [ListColumn('name', 'Position', translate_label=True), ListColumn('transactions', 'Transactions', tooltip='explanation', translate_label=True),
               ListColumn('market', 'Market data', tooltip='explanation', translate_label=True),
               ListColumn('money_weighted', 'Annualized', tooltip='explanation', translate_label=True),
               ListColumn('time_weighted', 'TWR', tooltip='explanation', translate_label=True),
               ListColumn('freshness', 'Valuation', translate_label=True), ListColumn('action', 'Next step', translate_label=True)]
    render_list(rows, columns, key='positions_history_list', context=list_context(path)+'-history', title=tr('History status'),
                revision=sha256(repr((signature, children, only_issues)).encode()).hexdigest(), children=children or None, on_open=open_position, search_label=tr('Filter history'),
                search_hint=tr('Find by name, history status or next step…'),
                search_fields=['name', 'transactions', 'market', 'freshness', 'money_weighted', 'time_weighted', 'action'], default_sort='name')
