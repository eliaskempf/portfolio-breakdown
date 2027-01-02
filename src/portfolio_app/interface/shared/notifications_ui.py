"""Data-quality notices kept out of the portfolio's main views."""
from portfolio_app.interface.shared.language import format_message, tr
import streamlit as st
from hashlib import sha256
import json

from portfolio_app.interface.shared.update_ui import release_notification
from portfolio_app.interface.views.funds.etf_refresh_ui import REFRESH_PROGRESS, refresh_notices, refresh_revision, render_refresh_status
from portfolio_app.funds.etf_refresh import coordinator


def _manual_prices(valued):
    """Only dated position prices can be maintained using the pricing workflow."""
    manual = valued.price_status.eq('manual')
    if 'journal_managed' in valued:
        manual &= ~valued.journal_managed.eq(True)
    return manual


def notification_fingerprints(valued, status, *, refresh_issues=(), cache_warning='', exposure_issues=()):
    """Identify actual notices, excluding routine refresh progress and prices."""
    details = list(refresh_issues)
    manual = valued.loc[_manual_prices(valued)]
    for row in manual.to_dict('records'):
        details.append(('manual', row.get('position_id'), str(row.get('quote_date', ''))))
    if cache_warning:
        details.append(('cache', cache_warning))
    if status.estimated_costs:
        details.append(('estimated-costs', status.estimated_costs))
    details.extend(('exposure', issue) for issue in exposure_issues)
    details.extend(('valuation', *row) for row in status.problems.itertuples(index=False, name=None))
    return {sha256(json.dumps(item, default=str).encode()).hexdigest() for item in details}


def unread_notifications(current, seen, *, opened=False):
    """Resolved notices are forgotten so a later recurrence becomes unread."""
    retained = set(seen).intersection(current)
    return (False, set(current)) if opened else (bool(set(current)-retained), retained)


def _monitoring_document(directory):
    from portfolio_app.interface.shared.input_cache import monitoring_document
    from portfolio_app.portfolio.holdings import DataError
    try:
        from portfolio_app.monitoring.monitoring_store import retired_rule
        doc = monitoring_document(directory)
        retired = {r['id'] for r in doc['rules'] if retired_rule(r)}
        if not retired:
            return doc
        # The full notification history remains in Monitoring. Archived index
        # triggers are no longer active alerts or unread items on the bell.
        return {**doc, 'events': [e for e in doc['events'] if e['rule_id'] not in retired]}
    except DataError:
        return {'events': [], 'notice_seen': [], 'rules': []}


def notification_bell(slot, directory, funds, valued, status, *, etf_revision=None, demo=False, cache_warning='',
                      exposure_issues=(), disabled=False, journal=None, background_prices=False, on_notices_recorded=None,
                      launcher_directory=None):
    navigated = False
    displayed_issues = None
    contexts = valued.attrs.get('futures_freshness')
    open_contracts = ({ctx.contract.id for ctx in contexts.values() if ctx.contract and not ctx.closed}
                      if contexts is not None else None)

    def follow_notice(destination):
        nonlocal navigated
        navigate(destination, directory)
        navigated = True

    with slot:
        def indicator(revision):
            nonlocal navigated, displayed_issues
            if navigated:
                navigated = False
                st.rerun(scope='app')
            panel = st.popover(tr('Notifications'), icon=':material/notifications:',
                help=tr('Notifications'), key='workspace_notifications', on_change='rerun',
                width='stretch', disabled=disabled)
            refresh_messages, refresh_issues = refresh_notices(directory, funds, demo=demo, revision=revision,
                                                               holdings=valued)
            from portfolio_app.interface.views.derivatives.settlement_archive_ui import settlement_notices
            settlement_messages, settlement_issues = settlement_notices(directory, journal, open_contracts=open_contracts)
            current = notification_fingerprints(valued, status,
                refresh_issues=(*refresh_issues, *settlement_issues),
                cache_warning=cache_warning, exposure_issues=exposure_issues)
            doc = _monitoring_document(directory)
            seen = st.session_state.setdefault('notification_seen', {})
            workspace = str(directory.resolve())
            saved_seen = set(doc['notice_seen']) | set(seen.get(workspace, ()))
            unread_events = [e['id'] for e in doc['events'] if not e['read']]
            count = len(current-saved_seen) + len(unread_events)
            if not demo and not disabled and not panel.open:
                count += int(release_notification())
            _, seen[workspace] = unread_notifications(current, saved_seen, opened=panel.open)
            from portfolio_app.monitoring.monitoring_store import remember_notices
            from portfolio_app.portfolio.holdings import DataError
            try:
                remember_notices(directory, current, opened=panel.open, previously_seen=doc['notice_seen'],
                                 read_events=unread_events if panel.open else (), on_write=on_notices_recorded)
            except (DataError, OSError):
                pass  # The monitoring area provides persistence recovery guidance.
            badge = str(min(count, 99)) if count and not panel.open else ''
            st.html('<style>.st-key-header_notifications [data-testid="stPopoverButton"]::after {'
                + f'content:"{badge}";display:{"block" if badge else "none"};'
                + 'width:auto;min-width:15px;height:15px;padding:0 2px;right:0;top:0;font-size:10px;color:white;line-height:15px;border-radius:8px;text-align:center;}</style>')
            if panel.open:
                from portfolio_app.market.market_data import coordinator as market
                with panel:
                    render_notifications(directory, valued, status, doc, refresh_messages, settlement_messages,
                        etfs_pending=not demo and coordinator.running(directory),
                        prices_pending=background_prices and market.pending(workspace), cache_warning=cache_warning,
                        exposure_issues=exposure_issues, on_navigate=follow_notice, demo=demo, launcher_directory=launcher_directory)
            if revision is not None:
                displayed_issues = revision.issues

        render_refresh_status(directory, funds, etf_revision, demo=demo, show_messages=False,
                              render_indicator=indicator, periodic=bool(journal and journal.positions and not demo))

    def current_etf_notices():
        return demo or refresh_revision(directory).issues == displayed_issues

    return current_etf_notices


def navigate(destination, directory):
    from portfolio_app.interface.views.derivatives.accounts_ui import _key
    from portfolio_app.interface.views.monitoring.monitoring_ui import open_rule
    from portfolio_app.interface.views.positions.position_ui import request_position
    if destination.kind == 'rule':
        open_rule(destination.identity)
    elif destination.kind in {'pricing', 'costs'}:
        st.session_state.update(main_tabs='Positions', positions_workflow_request='Connect live prices' if destination.kind == 'pricing' else 'Update balances')
        if destination.identity:
            request_position(destination.identity, editing=True, local=False)
    elif destination.kind in {'settlements', 'account'}:
        st.session_state.update(main_tabs='Futures', **{_key(directory)+'view':'Settlement history' if destination.kind == 'settlements' else 'Collateral'})
    else:
        st.session_state.update(main_tabs='Exposure', exposure_measure='Funded holdings analysis', exposure_notification_sources=True)
    st.session_state['workspace_notifications'] = False


def _render_notice(message):
    with st.container(border=True):
        st.markdown(message)


def _card(notice, on_navigate):
    with st.container(border=True):
        st.markdown(f'**{notice.title}**')
        st.markdown(notice.message)
        st.caption(notice.severity.title() + (f' · Observed {notice.observed_at}' if notice.observed_at else ''))
        st.button(notice.action, key='notice_action_'+notice.id, on_click=on_navigate, args=(notice.destination,))


def render_notifications(directory, valued, status, doc, refresh_messages, settlement_messages, *,
                         etfs_pending, prices_pending, cache_warning, exposure_issues, on_navigate, demo, launcher_directory):
    from portfolio_app.interface.shared.notification_model import Notice, Destination
    from portfolio_app.interface.views.monitoring.monitoring_ui import acknowledge_event
    st.subheader(tr('Notifications'))
    if not demo:
        release_notification(opened=True, launcher_directory=launcher_directory)
    events = [e for e in doc['events'] if not e.get('resolved') and not e['acknowledged']]
    st.caption(format_message('{events_count} active rule alert(s) · Opening this panel marks entries read; acknowledgment is'
        ' separate.',
        events_count=len(events)))
    for event in reversed(events):
        value = event['evaluation']['value']
        value_text = f'{value:,.2f}%' if value is not None else 'Undefined ratio'
        definition = doc['definitions'][f"{event['rule_id']}:{event['revision']}"]
        if definition.get('comparison_window') is not None:
            from portfolio_app.monitoring.monitoring_presentation import comparison_observation
            from portfolio_app.monitoring.monitoring_store import rule_from_dict
            value_text = comparison_observation(rule_from_dict(definition), event['evaluation'])
        message = f"{event['condition'].title()} · {value_text} · Trigger {definition.get('threshold', '—')}%"
        if proxy := event['evaluation'].get('inputs', {}).get('proxy_ticker'):
            message += ' · ' + format_message('ETF proxy · {ticker}', ticker=proxy)
        if value is None and event['evaluation'].get('note'):
            message += ' · '+event['evaluation']['note']
        if event.get('recovered'):
            message += ' · Recovered completed-close event'
        _card(Notice(event['id'], event['name'], message, event['condition'], Destination('rule',event['rule_id']), 'View rule', event['observed_at']), on_navigate)
        st.button(tr('Acknowledge'), key='notice_ack_'+event['id'],
                  on_click=acknowledge_event, args=(directory, event['id']))
    # Explicitly clear provider status when the last progress message or card goes away.
    provider_status = st.empty()
    if refresh_messages or etfs_pending or settlement_messages:
        with provider_status.container():
            for i, message in enumerate(refresh_messages):
                _card(Notice('etf_'+str(i), 'ETF data', message, 'warning',
                    Destination('sources'), 'Review ETF sources'), on_navigate)
            if etfs_pending:
                st.caption(REFRESH_PROGRESS)
            for i, message in enumerate(settlement_messages):
                _card(Notice('settlement_'+str(i), 'Futures data', message, 'warning',
                    Destination('settlements'), 'Review settlement history'), on_navigate)
    if prices_pending:
        st.caption(tr('Updating market prices…'))
    manual = int(_manual_prices(valued).sum())
    if manual:
        _card(Notice('manual', 'Manually maintained prices', f'{manual} dated manual/snapshot prices · Update these manually or connect live prices.',
                    'information', Destination('pricing'), 'Connect live prices'), on_navigate)
    if cache_warning:
        _card(Notice('cache', 'Price cache needs attention', cache_warning, 'warning', Destination('pricing'), 'Review pricing'), on_navigate)
    if status.estimated_costs:
        _card(Notice('estimated', 'Estimated acquisition FX', f'{status.estimated_costs} positions use estimated FX costs. Performance can change when acquisition conversions are completed.',
                    'information', Destination('costs'), 'Review acquisition costs'), on_navigate)
    for i,issue in enumerate(dict.fromkeys(exposure_issues)):
        _card(Notice('exposure_'+str(i), 'Exposure data needs attention', issue, 'warning', Destination('exposure'), 'Review exposure sources'), on_navigate)
    if status.missing_costs or status.missing_prices or status.stale_quotes:
        st.markdown(tr('**Prices & performance**'))
        problems = status.problems
        if status.stale_quotes and 'valuation_note' in problems:
            from portfolio_app.interface.shared.quote_sources import display_valuation_note
            problems = problems.assign(valuation_note=problems.valuation_note.map(display_valuation_note))
        st.dataframe(problems, hide_index=True, width='stretch')
        st.button(tr('Complete buy-ins') if status.missing_costs else tr('Review pricing'),
            on_click=on_navigate, args=(Destination('costs' if status.missing_costs else 'pricing'),))
