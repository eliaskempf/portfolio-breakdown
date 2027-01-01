"""Enter purchases and existing holdings in the shared position dialog."""

from portfolio_app.interface.shared.language import control_labels, format_message, option_labels, tr
from portfolio_app.interface.shared.currency_display import reporting_currency

from decimal import Decimal
from pathlib import Path

import streamlit as st

from portfolio_app.interface.shared.command_menu import command_menu
from portfolio_app.interface.shared.state_lifecycle import trigger
from portfolio_app.interface.shared.render_sections import render_sections

from portfolio_app.interface.views.positions.position_entry_ui import (holding_amounts, optional_number, physical_pricing,
    manual_price_fields, position_metadata, position_allocation)
from portfolio_app.portfolio.purchases import read_opening
from portfolio_app.interface.shared.display_names import ambiguous_position_labels, instrument_name
from portfolio_app.funds.etf import FundSnapshot, validate_fund_listings
from portfolio_app.portfolio.physical_assets import is_unit_based_physical
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.interface.shared.instrument_ui import held_listing, render_instrument_search, selected_listing
from portfolio_app.interface.views.positions.position_list import list_context, render_position_list
from portfolio_app.ledger.bank_accounts import bank_detail_position, bank_position_ids
from portfolio_app.portfolio.strategic import category_labels
from portfolio_app.portfolio.positions import HoldingsSnapshot, save_position, read_snapshot
from portfolio_app.interface.views.positions.purchase_ui import render_purchase_history


def _clear_editor() -> None:
    for key in list(st.session_state):
        if key.startswith("position_edit_"):
            del st.session_state[key]
    st.session_state.pop('position_draft', None)
    st.session_state.pop('position_draft_origin', None)
    st.session_state.pop('strategic_last_position', None)


def request_position(position_id, *, editing=False, local=True):
    origin = st.session_state.get('position_draft_origin')
    if origin is None and st.session_state.get('position_edit_selected') != position_id:
        _clear_editor()
    action = 'Edit position' if editing else 'Details'
    if editing and origin is not None and origin != ('Edit position', position_id):
        action = 'Unsaved position draft'
    st.session_state.update(position_edit_detail_requested=True, position_edit_selected=position_id,
                            position_edit_action=action, position_edit_dialog=True)
    from portfolio_app.interface.shared.dialog_runtime import route_position_callback
    if local:
        route_position_callback()


def request_option_position(strategy, *, editing=False, period=None):
    """Use the same modal host for a strategy, either leg and closed trades."""
    request_position(strategy.performance_id, local=False)
    view = 'Performance' if period else 'Adjust' if editing else 'History'
    st.session_state.position_edit_option_request = (view, period)
    st.session_state.pop('position_edit_option_review', None)
    from portfolio_app.interface.shared.dialog_runtime import route_position_callback
    route_position_callback()


def _consume_position_event(path, snapshot, journal=None):
    if event := st.session_state.pop('position_edit_open_request', None):
        from portfolio_app.ledger.account_journal import load_journal
        if journal is None:
            journal, _ = load_journal(path.parent)
        identity = event.get('id', '')
        actual = identity in {link.position_id for link in journal.cash_links} or (journal.accounts and str(identity).startswith('account-'))
        current = event.get('context') == list_context(path) and event.get('revision') == snapshot.revision
        future_position = identity in journal.future_ids
        if current and str(identity).startswith('leg:') and journal.option_strategies:
            from portfolio_app.interface.shared.input_cache import current_account_state
            state = current_account_state(path.parent, journal, snapshot.holdings.attrs.get('history_journal_revision'))
            if leg := next((b for b in state.options.values() if b.id == identity), None):
                request_option_position(leg.strategy, editing=event.get('action') == 'edit')
            else:
                st.warning(tr('This position no longer exists.'))
            return
        if current and event.get('history_target') == 'accounts' and not journal.accounts:
            st.session_state['positions_workflow_request'] = 'Accounts & futures'
            st.session_state['position_edit_dialog'] = False
        elif current and (bank_position := bank_detail_position(journal, identity)):
            request_position(bank_position, editing=event.get('action') == 'edit')
        elif current and future_position:
            request_position(identity, editing=event.get('action', 'edit') == 'edit')
        elif current and (actual or event.get('history_target') == 'accounts'):
            st.session_state.update(accounts_open_requested=True, accounts_return_tab='Positions',
                                    accounts_requested_position=identity, position_edit_dialog=False)
            st.rerun()
        elif current and identity in set(snapshot.holdings.position_id):
            request_position(identity, editing=event.get('action', 'edit') == 'edit')
            if event.get('history_target') == 'transactions':
                from portfolio_app.interface.views.history.history_ui import _key
                st.session_state[f'position_edit_detail_view_{identity}'] = 'Transactions'
                st.session_state[_key(path.parent, identity)+'screen'] = event.get('history_screen', 'list')
            elif event.get('history_target') == 'holdings':
                st.session_state[f'position_edit_detail_view_{identity}'] = 'History'
                st.session_state[f'position_edit_history_mode_{identity}'] = 'Holdings'
                preferences = dict(st.session_state.get('position_history_preferences', {}))
                st.session_state['position_history_preferences'] = {**preferences, identity: 'Holdings'}
        else:
            st.warning(tr('The position list changed. Open the position again from the refreshed list.'))


def _has_position_draft():
    return bool(st.session_state.get('position_draft') or
                st.session_state.get('position_edit_action') in {'Edit position', 'Add position'})


def render_position_editor(path, snapshot, funds, *, demo=False, embedded=False, allocation=None,
                           valued=None, account_valued=None, percent=False, defer_dialog=False, has_accounts=False, journal=None, account_state=None, hide_empty=False, exposure_result=None):
    dialog_baseline = position_dialog_sources(path.parent) if not defer_dialog else None
    account_valued = account_valued if account_valued is not None else valued
    _consume_position_event(path, snapshot, journal)
    if warning := st.session_state.pop('position_stale_notice', None):
        st.warning(warning)
    if message := st.session_state.pop('position_saved_notice', None):
        st.success(message)
    if requested := st.session_state.pop('positions_workflow_request', None):
        st.session_state['positions_workflow'] = requested
    workflow = st.session_state.setdefault('positions_workflow', 'Positions')
    if workflow != 'Positions':
        st.button(tr('Back to positions'), icon=':material/arrow_back:', type='tertiary',
                  on_click=_open_position_task, args=('Positions',))
    if workflow == 'Import':
        st.subheader(workflow)
    if workflow == 'Options':
        from portfolio_app.interface.views.derivatives.options_ui import render_options
        render_options(path.parent, snapshot, allocation, account_valued, demo=demo, exposure=exposure_result, funds=funds)
    elif workflow == 'Accounts & futures':
        if has_accounts:
            st.session_state.update(accounts_open_requested=True, accounts_return_tab='Positions',
                                    accounts_requested_position='', positions_workflow_request='Positions')
            st.rerun()
        from portfolio_app.interface.views.derivatives.accounts_ui import render_accounts
        render_accounts(path.parent, snapshot, account_valued if account_valued is not None else snapshot.holdings, allocation=allocation)
    elif workflow == 'Import':
        from portfolio_app.interface.views.ingestion.import_ui import render_import
        render_import(path, snapshot, funds, demo=demo)
    elif workflow == 'Connect live prices':
        from portfolio_app.interface.views.ingestion.import_ui import render_listing_link
        render_listing_link(path, snapshot, funds, demo=demo)
    elif workflow == 'Update balances':
        from portfolio_app.interface.views.portfolio.allocation_ui import render_balances
        render_balances(path, snapshot)
    else:
        draft_waiting = _has_position_draft() and not st.session_state.get('position_edit_dialog')
        statement_request = st.session_state.pop('positions_existing_holding_requested', False)
        add_requested = st.session_state.pop('empty_overview_add_requested', False) or statement_request
        if add_requested and draft_waiting:
            st.info(tr('An unsaved position draft is available. Resume it or discard it to start another.'))
        with st.container(horizontal=True, key='position_list_actions'):
            if draft_waiting and st.button(tr('Resume unsaved edit'), type='primary', help=tr('Reopen the position draft kept in this session.')):
                # Reattach detached widget values even when their state keys remain.
                for key, value in st.session_state.get('position_draft', {}).items():
                    st.session_state[key] = value
                if origin := st.session_state.get('position_draft_origin'):
                    st.session_state['position_edit_action'], st.session_state['position_edit_selected'] = origin
                st.session_state['position_edit_dialog'] = True
            add_label = 'Discard draft & add position' if draft_waiting else 'Add position'
            add = st.button(tr(add_label), type='secondary' if draft_waiting else 'primary', icon=':material/add:',
                            help=tr('Record a new purchase or add an existing holding.'), key='tour_add_position')
            if add or (add_requested and not draft_waiting):
                _clear_editor()
                if statement_request:
                    st.session_state['position_edit_fields_without_history'] = True
                st.session_state.update(position_edit_action='Add position', position_edit_dialog=True)
            st.button(tr('Import'), on_click=_open_position_task, args=('Import',),
                      help=tr('Transaction CSV, statement PDFs or holdings snapshot.'))
            with command_menu(tr('More actions'), key='positions_actions'):
                if not snapshot.holdings.empty:
                    for task in ('Update balances', 'Connect live prices'):
                        st.button(tr(task), on_click=_open_position_task, args=(task,), width='stretch')
                    st.divider()
                st.button(tr('Accounts & futures'), on_click=_open_position_task, args=('Accounts & futures',), width='stretch')
                st.button(tr('Option strategies'), on_click=_open_position_task, args=('Options',), width='stretch')
        if snapshot.holdings.empty and (valued is None or valued.empty):
            st.caption(tr('No positions'))
        else:
            with st.container(key='tour_position_list'):
                render_position_list(path, snapshot, allocation, valued=valued, account_valued=account_valued, percent=percent, demo=demo, hide_empty=hide_empty)
    if workflow == 'Positions':
        from portfolio_app.ledger.account_journal import load_journal
        from portfolio_app.interface.views.derivatives.accounts_ui import render_actual_positions
        if journal is None:
            journal, _ = load_journal(path.parent)
        render_actual_positions(path.parent, journal, valued=account_valued, state=account_state)
    if not defer_dialog:
        render_position_dialog(path, snapshot, funds, demo=demo, allocation=allocation, valued=account_valued,
                               journal=journal, baseline=dialog_baseline)


def open_option_entry():
    # Keep the same draft and dismissal lifecycle as the other position types.
    if _has_position_draft():
        if st.session_state.get('position_draft', {}).get('position_edit_fields_entry_kind') != 'Option':
            return
        st.session_state.update(st.session_state.position_draft)
    else:
        _clear_editor()
        st.session_state.position_edit_fields_entry_kind = 'Option'
    st.session_state.update(position_edit_action='Add position', position_edit_dialog=True)


def _remember_draft():
    if st.session_state.get('position_edit_action') in {'Edit position', 'Add position'}:
        fields = {k: v for k, v in st.session_state.items()
                  if (k.startswith('position_edit_fields_') or k == 'position_edit_instrument') and not trigger(k)}
        if fields:
            if st.session_state.get('onboarding_step') == 'position':
                st.session_state.setdefault('position_edit_setup_defaults', fields)
            st.session_state['position_draft'] = fields
            st.session_state['position_draft_origin'] = (st.session_state['position_edit_action'],
                                                         st.session_state.get('position_edit_selected'))


def _dismiss():
    # The form saves each completed render. Native dismissal can send stale
    # widget values, including both costs from before a linked buy-in edit.
    st.session_state.pop('position_dialog_instance', None)
    st.session_state.pop('position_edit_option_review', None)
    st.session_state.pop('position_edit_option_request', None)
    st.session_state['position_edit_dialog'] = False


def _open_position_task(task):
    _dismiss()
    st.session_state['positions_workflow'] = task


def _dismiss_dialog():
    _dismiss()
    editing = st.session_state.get('position_edit_action') in {'Add position', 'Edit position'}
    page_rendered_dialog = st.session_state.pop('position_dialog_open_in_page_render', False)
    # A queued full render can reopen the native modal after the browser
    # closes it. A fragment rerun leaves that page's dialog block mounted.
    # The parent also owns the resume action for a newly saved session draft.
    if page_rendered_dialog or (editing and st.session_state.get('position_draft')):
        st.rerun()
    from portfolio_app.interface.shared.dialog_runtime import route_position_callback
    route_position_callback()


def position_dialog_sources(directory):
    from portfolio_app.interface.shared.input_cache import file_stamp
    return tuple(file_stamp(directory/name) for name in
        ('holdings.csv', 'account-journal.json', 'history-observations.json', 'allocation.yaml', 'portfolio.yaml', 'option-marks.json'))


def _reload_dialog_values(directory, *, demo, prices=None, inputs=None, journal_snapshot=None):
    """Use the normal valuation pipeline after a child workflow changes facts."""
    from portfolio_app.interface.shared.input_cache import load_inputs
    from portfolio_app.application import prepare_application, select_price_service, historical_for
    from portfolio_app.performance.history_observations import ObservationFX, load_observations
    from portfolio_app.ledger.account_journal import load_journal
    inputs = inputs or load_inputs(directory)
    prices = select_price_service(directory, offline_demo=demo, supplied=prices)
    historical = ObservationFX(load_observations(directory)[0], historical_for(directory, demo=demo))
    valued = prepare_application(inputs, prices, reporting_currency=reporting_currency(), historical=historical).valued
    journal, revision = journal_snapshot if journal_snapshot is not None else load_journal(directory)
    if journal.has_account_positions:
        from portfolio_app.portfolio.actual_portfolio import journal_positions
        from portfolio_app.derivatives.futures_valuation import load_valuations
        from portfolio_app.interface.shared.input_cache import current_account_state
        state = current_account_state(directory, journal, revision)
        valuations, rates = load_valuations(directory, journal, state=state)
        from portfolio_app.interface.views.derivatives.option_refresh import portfolio_marks
        valued = journal_positions(valued, journal, prices, reporting_currency=reporting_currency(),
                                  option_marks=portfolio_marks(directory, journal, state), historical=historical,
                                  valuations=valuations, fx_rates=rates, state=state)
    return inputs.snapshot, inputs.allocation, valued


def render_position_dialog(path, snapshot, funds, *, demo=False, allocation=None, valued=None, prices=None,
                           journal=None, baseline=None):
    from portfolio_app.interface.shared.dialog_runtime import HOST
    verify_supplied = baseline is None or journal is None or 'history_journal_revision' not in snapshot.holdings.attrs
    if baseline is None:
        baseline = position_dialog_sources(path.parent)
    draft_visible = _has_position_draft()
    last_sources = baseline
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.ledger.security_history import selected_events
    from dataclasses import replace

    def valuation_facts(journal):
        # Pending evidence and review receipts do not change prices, costs or cash.
        active = tuple((b.position_id, b.account_id, b.cash_from, selected_events(b))
                       for b in journal.securities if b.active)
        return replace(journal, securities=()), active

    journal_snapshot = (load_journal(path.parent) if journal is None else
                        (journal, snapshot.holdings.attrs.get('history_journal_revision')))

    def refresh_values(signature):
        nonlocal last_sources, snapshot, allocation, valued, journal_snapshot
        from portfolio_app.interface.shared.input_cache import load_effective_snapshot, load_inputs
        # A standalone unvalued reader only needs effective holdings on its first visit.
        unvalued = signature == last_sources and valued is None
        inputs = None if unvalued else load_inputs(path.parent)
        refreshed_snapshot = load_effective_snapshot(path) if unvalued else inputs.snapshot
        revision = refreshed_snapshot.holdings.attrs['history_journal_revision']
        current = journal_snapshot if journal_snapshot[1] == revision else load_journal(path.parent)
        if current[1] != revision:
            st.rerun()
        if inputs is not None:
            before = snapshot.holdings.drop(columns=['position_key'], errors='ignore')
            after = refreshed_snapshot.holdings.drop(columns=['position_key'], errors='ignore')
            previous_revision = snapshot.holdings.attrs.get('history_journal_revision')
            same_valuation = (signature[2:] == last_sources[2:] and before.equals(after)
                              and previous_revision == journal_snapshot[1]
                              and (current is journal_snapshot or valuation_facts(current[0]) == valuation_facts(journal_snapshot[0])))
            if same_valuation:
                allocation = inputs.allocation
            else:
                refreshed_snapshot, allocation, valued = _reload_dialog_values(
                    path.parent, demo=demo, prices=prices, inputs=inputs, journal_snapshot=current)
        last_sources, snapshot, journal_snapshot = signature, refreshed_snapshot, current

    def values(*, read_only):
        nonlocal verify_supplied
        signature = position_dialog_sources(path.parent)
        if signature != last_sources or (read_only and verify_supplied):
            try:
                refresh_values(signature)
            except (DataError, OSError):
                if (not read_only or 'history_journal_revision' not in snapshot.holdings.attrs
                        or journal_snapshot[1] != snapshot.holdings.attrs['history_journal_revision']):
                    raise
                # Keep the last complete valuation and its journal together until
                # the next publication, including when an external file is partial.
                return signature, snapshot, allocation, valued, journal_snapshot, True
            verify_supplied = False
        return signature, snapshot, allocation, valued, journal_snapshot, False

    mounted = False

    @st.fragment(key=HOST)
    def host():
        nonlocal mounted
        revisiting = mounted
        mounted = True
        st.session_state['position_dialog_host_ready'] = True
        if not st.session_state.get('position_edit_dialog') and not st.session_state.get('position_edit_open_request'):
            st.session_state.pop('position_dialog_open_in_page_render', None)
            st.session_state.pop('position_dialog_instance', None)
            # Ordinary read-only open/close stays local. Persisted changes
            # get one parent refresh once the dialog has actually closed.
            # Refresh the parent toolbar when a draft is created or discarded,
            # while keeping ordinary read-only dismissal local.
            # On initial mount the parent may already be showing a save conflict.
            # A later fragment dismissal owns the refresh after a dialog edit.
            if revisiting and (position_dialog_sources(path.parent) != baseline or _has_position_draft() != draft_visible):
                st.rerun()
            return
        if not revisiting and st.session_state.get('position_edit_dialog'):
            st.session_state['position_dialog_open_in_page_render'] = True
        values(read_only=True)
        _render_position_dialog(path, snapshot, funds, demo=demo, journal=journal_snapshot[0], values=values,
                                displayed=valued)
    host()


def _checked_position_journal(path, stamps, revisions, journal_snapshot, *, retry_on_change=False):
    """Keep a read-only dialog on the files that produced its selected row."""
    from portfolio_app.interface.shared.dialog_runtime import local_dialog_updates
    from portfolio_app.interface.shared.input_cache import file_stamp
    from portfolio_app.ledger.account_journal import FILE
    from portfolio_app.workspace.storage import revision
    files = path, path.parent / FILE
    if not retry_on_change:
        stamps = stamps[:2]

    @local_dialog_updates()
    def current():
        nonlocal stamps
        if retry_on_change:
            if position_dialog_sources(path.parent) != stamps:
                st.rerun()
            return journal_snapshot
        latest = tuple(file_stamp(source) for source in files)
        if latest != stamps:
            for source, old, new, expected in zip(files, stamps, latest, revisions):
                if old == new:
                    continue
                try:
                    actual = revision(source)
                except FileNotFoundError:
                    actual = None
                if actual != expected:
                    # Rebuild the dialog that owns valuation and selection, even
                    # when a nested chart or headline poll discovered the change.
                    st.rerun()
            stamps = latest
        return journal_snapshot
    return current


def _render_position_dialog(path, snapshot, funds, *, demo, journal, values, displayed):
    from portfolio_app.interface.shared.dialog_runtime import (
        close_dialog_button, local_dialog_updates, preserve_position_dismissal, render_position_modal,
    )
    _consume_position_event(path, snapshot, journal)
    if not st.session_state.get('position_edit_dialog'):
        if st.session_state.get('positions_workflow_request'):
            st.rerun()
        return

    from portfolio_app.ledger.account_journal import load_journal
    future_ids = journal.future_ids
    selected_id = st.session_state.get('position_edit_selected')
    actual_future = selected_id in future_ids
    option = next((s for s in journal.option_strategies if s.performance_id == selected_id), None)
    bank = bank_position_ids(journal).get(selected_id)
    title = st.session_state.get('position_edit_action', 'Details')
    if title == 'Details' or (actual_future and title == 'Edit position'):
        title = 'Position details'
    display_title = tr(title)
    qualified_name = None
    if selected_id and not actual_future and not bank and title in ('Position details', 'Edit position'):
        holdings = snapshot.holdings
        selected = holdings.loc[holdings.position_id.eq(selected_id)]
        if not selected.empty:
            # Use all locations even when the opener was filtered to a single account.
            qualified_name = ambiguous_position_labels(
                (r.position_id, instrument_name(r), r.name, r.account) for r in holdings.itertuples()
            ).get(selected_id)
            if title == 'Position details':
                display_title = qualified_name or instrument_name(selected.iloc[0])
            elif qualified_name:
                display_title = f'{tr(title)} · {qualified_name}'
    if bank:
        display_title = bank.name
    if option:
        display_title = option.name
        if displayed is not None and {'option_strategy_name', 'strategy_id'}.issubset(displayed):
            names = displayed.loc[displayed.strategy_id.eq(option.id), 'option_strategy_name'].dropna()
            if not names.empty:
                display_title = names.iloc[0]
    def dialog():
        # Button callbacks run before the dialog body. Never execute its data
        # loaders again when the user has already requested dismissal.
        if not st.session_state.get('position_edit_dialog'):
            st.rerun()
        with local_dialog_updates(), st.container(key='position_dialog_'+str(st.session_state.get('position_edit_selected', 'new'))+'_'+st.session_state.get('position_edit_action', 'Details')):
            preserve_position_dismissal()
            # A queued child from the previous render can still match the same
            # position and view after an external edit removes its history or row.
            st.session_state['position_detail_generation'] = st.session_state.get('position_detail_generation', 0) + 1
            action = st.session_state.get('position_edit_action', 'Details')
            sources, snapshot, allocation, valued, journal_snapshot, input_error = values(read_only=action == 'Details' and not actual_future)
            if input_error:
                st.warning(tr('The updated portfolio could not be read. Showing the last valid position.'))
            # Reattach widget values when returning to a previous dialog step.
            restore = st.session_state.pop('position_edit_restore_draft', False)
            for key, value in st.session_state.get('position_draft', {}).items():
                if restore or key not in st.session_state:
                    st.session_state[key] = value
            if action == 'Unsaved position draft':
                st.write(tr('Editing another position would discard your unsaved draft.'))
                identity = st.session_state['position_edit_selected']
                if st.button(tr('Keep draft and view details')):
                    request_position(identity, local=False)
                    st.rerun()
                if st.button(tr('Discard draft and edit position')):
                    _clear_editor()
                    request_position(identity, editing=True, local=False)
                    st.rerun()
                return
            if option:
                from portfolio_app.interface.views.derivatives.options_ui import render_options
                render_options(path.parent, snapshot, allocation, valued, demo=demo, detail_id=option.id, title=display_title)
                close_dialog_button(tr('Close'), key='position_dialog_close')
            elif bank:
                from portfolio_app.interface.views.positions.bank_account_ui import render_bank_detail
                latest = bank_position_ids(journal_snapshot[0]).get(selected_id)
                if latest:
                    render_bank_detail(path.parent, read_snapshot(path) if action == 'Edit position' else snapshot, allocation, valued, latest, editing=action == 'Edit position')
                else:
                    st.warning(tr('This cash account no longer exists.'))
                if action != 'Edit position':
                    close_dialog_button(tr('Close'), key='position_dialog_close')
            elif actual_future:
                journal, revision = load_journal(path.parent)
                from portfolio_app.interface.views.derivatives.investment_detail_ui import render_investment_detail
                render_investment_detail(path.parent, journal, revision, valued,
                    st.session_state.get('position_edit_selected'), allocation=allocation, editing=action == 'Edit position')
                close_dialog_button(tr('Close'), key='position_dialog_close')
            elif action == 'Details':
                current_holdings = snapshot.holdings
                selected = current_holdings.loc[current_holdings.position_id.eq(st.session_state.get('position_edit_selected'))]
                if selected.empty:
                    st.warning(tr('This position no longer exists.'))
                else:
                    row = selected.iloc[0]
                    if valued is not None:
                        matches = valued.loc[valued.position_id.eq(row.position_id)]
                        if not matches.empty:
                            row = matches.iloc[0]
                    def edit_position():
                        request_position(row.position_id, editing=True, local=False)
                    from portfolio_app.interface.views.positions.position_detail import render_position_detail
                    revisions = snapshot.revision, current_holdings.attrs['history_journal_revision']
                    checked_journal = _checked_position_journal(
                        path, sources, revisions, journal_snapshot, retry_on_change=input_error)
                    render_position_detail(row, path.parent, demo=demo, allocation=allocation, on_edit=edit_position, funds=funds,
                                           input_revisions=revisions, checked_journal=checked_journal, qualified_name=qualified_name)
                close_dialog_button(tr('Close'), key='position_dialog_close')
            else:
                rendered = render_position_form(path, read_snapshot(path), funds, demo=demo, allocation=allocation, action=action, valued=valued)
                _remember_draft()
                if not rendered and st.button(tr('Cancel'), help=tr('Discard this position draft without saving.')):
                    _clear_editor()
                    st.rerun()
    render_position_modal(display_title, dialog, _dismiss_dialog)


def _reload_stale_position(action):
    st.warning(tr("Holdings changed while this form was open. Reload the form to edit the latest data."))
    if st.button(tr("Reload position form"), help=tr('Discard this stale draft and load the latest saved holding.')):
        selected = st.session_state.get('position_edit_selected')
        _clear_editor()
        st.session_state.update(position_edit_selected=selected, position_edit_action=action, position_edit_dialog=True)
        st.rerun()


def _edit_physical_valuation(path, snapshot, row):
    prefix = f"position_edit_fields_valuation_{row.position_id}_"
    expected = st.session_state.setdefault(prefix + 'revision', snapshot.revision)
    if expected != snapshot.revision:
        _reload_stale_position('Edit position')
        return
    source, unit = physical_pricing(prefix, row, unit_locked=True)
    price, currency, observed = (None, '', '') if source else manual_price_fields(
        prefix, row, physical=True, quantity_unit=unit)
    if st.button(tr('Save valuation'), type='primary'):
        try:
            save_position(path, dict(price_source=source, manual_price='' if price is None else str(price),
                          manual_price_currency=currency.upper(), manual_price_date=observed),
                          position_id=row.position_id, expected_revision=expected)
        except (DataError, OSError) as exc:
            st.error(str(exc))
        else:
            _clear_editor()
            st.session_state['position_saved_notice'] = 'Valuation saved.'
            st.rerun()


def render_position_form(path, snapshot, funds, *, demo=False, allocation=None, action='Add position', valued=None):
    holdings = snapshot.holdings
    editing = action == "Edit position"
    position_id = None
    purchase = False
    metadata_only = False
    if not editing and st.session_state.get('position_edit_option_contracts'):
        from portfolio_app.interface.views.derivatives.option_entry_ui import option_entry
        return option_entry(path.parent, snapshot, allocation, demo=demo)
    if editing:
        if holdings.empty:
            st.info(tr("Create your first position before editing."))
            return
        position_id = st.session_state.get('position_edit_selected')
        if position_id not in set(holdings.position_id):
            st.warning(tr('This position no longer exists. Close and reopen the list.'))
            return
        row = holdings.loc[holdings.position_id.eq(position_id)].iloc[0]
        from portfolio_app.ledger.account_journal import load_journal
        from portfolio_app.ledger.security_history import effective_holdings
        history_journal, _ = load_journal(path.parent)
        if any(b.position_id == position_id and b.active for b in history_journal.securities):
            physical = is_unit_based_physical(row)
            choices = ['Valuation', 'Transactions', 'Details'] if physical else ['Transactions', 'Details']
            view = st.segmented_control(tr('Edit position'), choices, format_func=option_labels(), default=choices[0],
                required=True, key=f'position_edit_fields_active_view_{position_id}')
            if view == 'Valuation':
                _edit_physical_valuation(path, snapshot, row)
                return True
            if view == 'Transactions':
                from portfolio_app.interface.views.history.history_ui import discard_position_history_draft, render_position_history
                current = effective_holdings(holdings, history_journal.securities)
                render_position_history(path.parent, current.loc[current.position_id == position_id].iloc[0],
                                        editing_position=True)
                if st.button(tr('Close position editor'), help=tr('Close without saving this transaction.'),
                             on_click=discard_position_history_draft, args=(path.parent, position_id)):
                    _clear_editor()
                    st.rerun()
                return True
            metadata_only = True
        from portfolio_app.portfolio.csv_summary import CostRow, source_for
        row = CostRow(row.to_dict(), source_for(row))
        identity = row["id"]
        raw = read_opening(path, snapshot.revision, position_id)
        row.update({key: raw.get(key, "") for key in ("shares", "acquisition_price")})
        if not metadata_only:
            render_purchase_history(row)
        if not metadata_only and row.get('balance_replaced_at') and row.get('purchase_history'):
            st.caption(tr('The current quantity was replaced from a balance snapshot. Retained purchase batches are not a complete ledger.'))
    else:
        from portfolio_app.interface.views.positions.position_type_ui import position_type
        chooser = st.container(horizontal=True, gap='medium', horizontal_alignment='distribute',
                               vertical_alignment='bottom', key='position_identity_chooser')
        entry = position_type(chooser)
        physical = entry == 'Physical asset'
        identity = ''
        if entry == 'Listed investment':
            saved_id = st.session_state.get('position_edit_fields_listed_id')
            if saved_id:
                if not holdings.id.eq(saved_id).any():
                    _reload_stale_position(action)
                    return
                identity = saved_id
        elif physical:
            labels = {r.id: instrument_name(r) for r in holdings.itertuples()
                      if is_unit_based_physical(r._asdict())}
            if labels:
                identity = chooser.selectbox(
                    tr('Saved physical asset'), ['', *labels], key='position_edit_instrument',
                    format_func=lambda value: labels[value] if value else tr('New physical asset'),
                )
        row = holdings.loc[holdings["id"] == identity].iloc[0].to_dict() if identity else {}
        row = {column: row.get(column, "") for column in ("id", "name", "ticker", "isin", "instrument_type", "exposure_kind", "quantity_unit", "short_name", "price_source")}
    if editing:
        physical = is_unit_based_physical(row)
    else:
        if entry == 'Cash account':
            from portfolio_app.interface.views.positions.bank_account_ui import render_bank_form
            render_bank_form(path.parent, snapshot, allocation, valued)
            return True
        if entry == 'Option':
            from portfolio_app.interface.views.derivatives.option_entry_ui import option_entry
            return option_entry(path.parent, snapshot, allocation, demo=demo)
        if entry == 'Future':
            from portfolio_app.interface.views.derivatives.accounts_ui import render_future_entry
            render_future_entry(path.parent, snapshot, valued=valued, allocation=allocation, on_cancel=_clear_editor)
            return True
        entry_controls = st.container(horizontal=True, gap='medium', vertical_alignment='bottom')
        purchase = not st.session_state.get('position_edit_fields_without_history', False)
        # Reserve the same row for both paths so switching cannot move the
        # search and amount widgets while Streamlit reconciles the dialog.
        context_row = st.container(horizontal=True, vertical_alignment='center')
        if not purchase:
            context_row.caption(tr('Performance starts at the closing value on the holding date. Earlier returns are unknown.'))
        elif st.session_state.get('onboarding_step') == 'position':
            context_row.caption(tr('2 of 2 · Use the original trade date to include earlier performance.'), width='content')
            if not physical and context_row.button(tr('Import transaction CSV'), type='tertiary'):
                _remember_draft()
                if st.session_state.get('position_draft') == st.session_state.get('position_edit_setup_defaults'):
                    _clear_editor()
                _open_position_task('Import')
                # A pending first-run tour would redirect the user to Overview.
                st.session_state.pop('tour_request', None)
                st.session_state['onboarding_step'] = 'done'
                st.rerun()
    # Share listed trade inputs across selections. Physical amounts stay tied
    # to the instrument and its quantity unit. Reviews stay with each position.
    prefix = f"position_edit_fields_{action}_{position_id}_{identity}_{physical}_"
    purchase_prefix = prefix if physical else f"position_edit_fields_{action}_{position_id}__False_"

    if not editing:
        def switch_entry():
            st.session_state['position_edit_fields_without_history'] = purchase
            # Reattach only the fields about to remount. A browser can otherwise
            # show blank defaults while the server still holds the previous values.
            if purchase:
                base = prefix
                fields = ('snapshot_date', 'shares', 'buy_in', 'total_buy_in', 'currency')
            else:
                base = purchase_prefix
                fields = ('trade_date', 'trade_quantity', 'trade_price', 'trade_currency', 'trade_fees')
            saved = st.session_state.get('position_draft', {})
            for field in fields:
                if base + field in saved:
                    st.session_state[base + field] = saved[base + field]

        chooser.button(tr('Enter without purchase history') if purchase else tr('Enter a purchase'),
            type='tertiary', on_click=switch_entry,
            help=tr('Use the total units you hold if you cannot reconstruct the purchases.') if purchase else
                 tr('Record the original trade date, quantity, price and fees.'))

    def change_listing():
        st.session_state['position_edit_fields_listed_id'] = ''
        st.session_state[purchase_prefix + 'search_open'] = True
        st.session_state[purchase_prefix + 'manual_entry'] = False

    saved_listing = not editing and bool(identity) and not physical
    if saved_listing:
        listing = held_listing(row['ticker'], row['name'], row['isin'], row['instrument_type'].upper(),
                               st.session_state.get('position_edit_fields_held_listing'))
        selected_listing(listing, tr('Change investment'), change_listing)
    unresolved = False
    if purchase and identity:
        destinations = holdings.loc[holdings.id.eq(identity)]
        bucket_names = category_labels(allocation) if allocation else {}
        destination_labels = {r.position_id: ' · '.join(filter(None, (r.account or 'Unspecified account',
                    r.portfolio, bucket_names.get(r.get('bucket_id', ''), ''))))
                  for _, r in destinations.iterrows()}
        choices = control_labels({'': tr('New account / holding')}, destination_labels)
        destination = entry_controls.selectbox(tr('Purchase destination'), [*destination_labels, ''],
            index=0 if len(destination_labels) == 1 else None, placeholder=tr('Choose a holding or a new account'),
            format_func=choices.__getitem__,
            key='position_edit_fields_destination_'+identity)
        unresolved = destination is None
        if destination:
            from portfolio_app.ledger.account_journal import load_journal
            from portfolio_app.interface.views.positions.trade_entry_ui import render_trade
            journal, revision = load_journal(path.parent)
            trade_prefix = 'position_edit_fields_trade_'+destination+'_'
            st.session_state.pop('position_edit_pending_fields', None)
            def saved_allocation():
                saved = destinations.loc[destinations.position_id.eq(destination)].iloc[0]
                position_allocation(trade_prefix, saved, allocation, physical=physical, locked=True)
            def saved_trade():
                _clear_editor()
                st.session_state['position_saved_notice'] = 'Purchase saved.'
            def review_trade(candidate=None, event=None):
                from portfolio_app.interface.views.history.history_ui import _history_action, _key, _next_trade
                _clear_editor()
                request_position(destination, local=False)
                st.session_state[f'position_edit_detail_view_{destination}'] = 'Transactions'
                history_key = _key(path.parent, destination)
                if event is None:
                    _history_action(history_key, 'review')
                else:
                    _next_trade(history_key, candidate, event)
            def cancel_trade():
                if st.button(tr('Cancel')):
                    _clear_editor()
                    st.rerun()
            render_trade(path.parent, snapshot, journal, revision, destination,
                trade_prefix, on_saved=saved_trade, on_review=review_trade, on_another=review_trade,
                cancel_button=cancel_trade, inputs_prefix=None if physical else purchase_prefix,
                after_inputs=saved_allocation)
            return True
    context = (str(path.resolve()), action, position_id, identity, physical)
    if st.session_state.get("position_edit_context") != context:
        st.session_state["position_edit_context"] = context
        st.session_state["position_edit_revision"] = snapshot.revision
        from portfolio_app.workspace.storage import revision as document_revision
        st.session_state["position_edit_fields_journal_revision"] = document_revision(path.parent / "account-journal.json")
    if st.session_state["position_edit_revision"] != snapshot.revision:
        _reload_stale_position(action)
        return
    if not editing:
        from portfolio_app.ledger.account_journal import load_journal
        from portfolio_app.workspace.storage import revision as file_revision
        trade_journal, trade_revision = load_journal(path.parent)
        trade_expected = st.session_state.setdefault(prefix + 'trade_expected',
            (snapshot.revision, trade_revision, file_revision(path.parent/'allocation.yaml')))
    if not editing:
        for field, value in st.session_state.pop('position_edit_pending_fields', {}).items():
            st.session_state[prefix + field] = value
    sections = render_sections('position_entry_', 'search', 'fields', 'actions')
    with sections['search']:
        searching = False
        chosen = None
        if not editing and not identity and not physical:
            search_open = st.session_state.setdefault(prefix + 'search_open', True)
            manual = st.session_state.get(prefix + 'manual_entry', False)
            searching = search_open and not manual
            if searching:
                render_instrument_search(prefix, holdings, path.parent / '.cache' / 'yahoo',
                                         filters=entry_controls, disabled=demo)
                if entry_controls.button(tr('Manual entry'), type='tertiary',
                             help=tr('Use the name on your statement. You can enter a ticker yourself or leave it blank.')):
                    st.session_state[prefix + 'manual_entry'] = True
                    st.rerun()
            else:
                if not manual and (chosen := st.session_state.get(prefix + 'listing')):
                    def rename():
                        st.session_state[prefix + 'rename'] = True
                    selected_listing(chosen, tr('Change investment'), change_listing,
                                     rename=None if st.session_state.get(prefix + 'rename') else rename)
                else:
                    entry_controls.button(tr('Search investments'), type='tertiary', on_click=change_listing,
                              help=tr('Choose a price listing. Your quantity, costs and category stay in the form.'))
    with sections['fields']:
        price_source = row.get('price_source', '')
        manual_entry = st.session_state.get(prefix + 'manual_entry', False)
        name = ticker = isin = ''
        if saved_listing:
            name, ticker, isin = row['name'], row['ticker'], row['isin']
        elif chosen:
            name, ticker, isin = chosen.name, chosen.ticker, chosen.isin
            if st.session_state.get(prefix + 'rename'):
                name = st.text_input(tr('Instrument name'), value=name, key=prefix + 'name')
        elif not searching:
            name_column, second, third = st.columns([2, 1, 1])
            name = name_column.text_input(tr('Instrument name'), value=row.get('name', ''),
                disabled=bool(identity) and not editing, key=prefix + 'name',
                help=tr('Edit the name shown in your portfolio. Renaming a saved instrument applies to all its account positions.'))
            if not physical:
                isin = third.text_input(tr('ISIN (optional)'), value=row.get('isin', ''),
                    disabled=bool(identity) or not manual_entry, key=prefix + 'isin',
                    help=tr('Optional security identifier retained from search. Prices use the ticker, so a missing ISIN does not prevent live pricing.'))
                ticker = second.text_input(tr('Ticker (optional)') if manual_entry else tr('Ticker'), value=row.get('ticker', ''),
                    disabled=bool(identity) or not manual_entry, key=prefix + 'ticker',
                    help=(tr('Enter a ticker to look up online prices. For a manual value, enter the quantity unit, unit price, currency '
                          'and date under Manual pricing.') if manual_entry else
                          tr('Symbol used for online prices. Choose a search result to use its ticker. '
                          'For saved holdings, use Connect live prices to review a listing change.')))
            else:
                price_source, quantity_unit = physical_pricing(
                    prefix, row, unit_locked=editing or bool(identity), columns=(second, third))
        amounts_slot = st.container()
        account, bucket, target_field, initial_target, target = position_allocation(
            prefix, row, allocation, physical=physical, locked=unresolved)
        snapshot_date = None
        details = {}
        if not searching and not unresolved:
            details = position_metadata(
                prefix, row, holdings, physical=physical, price_source=price_source, editing=editing,
                show_sleeve=bool(row.get('portfolio')) or (not allocation and (editing or holdings.portfolio.any())),
                classification=editing or manual_entry or bool(chosen and st.session_state.get(prefix + 'rename')),
                pricing_box=entry_controls if chosen and not st.session_state.get(prefix + 'rename') else None,
                quantity_unit=quantity_unit if physical else row.get('quantity_unit', ''), ticker=ticker,
            )
        cash_account_id = ''
        with amounts_slot:
            if not editing and trade_journal.accounts and not searching and details.get('instrument_type') != 'cash':
                accounts = {'': tr('Do not change cash balances'), **{a.id:a.name for a in trade_journal.accounts}}
                cash_account_id = st.selectbox(tr('Linked cash account'), list(accounts), format_func=accounts.get,
                    key=prefix+('purchase_cash' if purchase else 'holding_cash'))
            if purchase:
                from portfolio_app.interface.views.positions.trade_entry_ui import trade_inputs
                trade_event, trade_error = trade_inputs(purchase_prefix, trade_journal)
                if trade_event:
                    st.markdown(format_message('**Holding after save** · {before:,f} → {after:,f}',
                                               before=Decimal(0), after=trade_event.quantity))
                shares, buy_in, currency = 0, None, ''
                amount_errors = [trade_error] if trade_error else []
                if trade_error and (st.session_state.get(purchase_prefix+'trade_quantity') or st.session_state.get(purchase_prefix+'trade_price')):
                    st.caption(trade_error)
            elif metadata_only:
                shares, buy_in, currency, amount_errors = None, None, '', []
            else:
                amounts = None
                if not editing:
                    from datetime import date
                    stamp, *amounts = st.columns([1, 2, 1])
                    snapshot_date = stamp.date_input(tr('Holding as of'), value=date.today(), max_value=date.today(), key=prefix+'snapshot_date',
                        help=tr('Date of this total holding; it is not a purchase date.'))
                shares, buy_in, currency, amount_errors = holding_amounts(prefix, row, editing=editing, columns=amounts)
        from portfolio_app.performance.cost_basis import (FIELD, active_components, aggregate_component, decimal, encode_components,
            fingerprint, same_summary)
        from portfolio_app.interface.views.workspace.currency_ui import cost_conversion_controls, ui_prices
        parts, conversion_error = [], None
        unchanged_cost = False
        if not amount_errors and not purchase and not metadata_only:
            try:
                cost_row = dict(shares=shares, acquisition_price=buy_in,
                                acquisition_currency=currency if buy_in is not None else '')
                unchanged_cost = editing and same_summary(fingerprint(row), fingerprint(cost_row))
                parts = active_components(row) if unchanged_cost else [aggregate_component(cost_row)]
                if not unchanged_cost and buy_in is not None and st.session_state.get(prefix+'cost_source') == 'total':
                    from portfolio_app.portfolio.position_entry import decimal_input
                    parts[0]['amount'] = str(decimal_input(st.session_state[prefix+'total_buy_in'], 'Buy-in'))
                if len(parts) > 1:
                    st.caption(tr('Changing quantity or buy-in replaces the cost basis. Record new purchases in Transactions.'))
                with amounts_slot:
                    parts = cost_conversion_controls(parts, reporting_currency(), path.parent, ui_prices(path.parent, demo),
                        key=prefix + reporting_currency() + str(fingerprint(cost_row)) + '_conversion_', demo=demo)
            except DataError as exc:
                conversion_error = str(exc)
                st.warning(conversion_error)
    with sections['actions'].container(horizontal=True):
        submitted = st.button(tr('Save purchase') if purchase else tr('Save position'), type='primary', disabled=searching or unresolved)
        in_setup = st.session_state.get('onboarding_step') == 'position'
        if st.button(tr('Finish later') if in_setup else tr('Cancel'),
                         help=tr('Keep this draft for this session.') if in_setup else tr('Discard this draft without saving.')):
            if in_setup:
                _remember_draft()
                _dismiss()
            else:
                _clear_editor()
            st.session_state['onboarding_step'] = 'done'
            st.rerun()
    if submitted and not searching and not unresolved:
        values = {
            "id": identity, "name": name, "ticker": ticker, "isin": isin,
            "shares": str(shares), "account": account,
            "acquisition_price": "" if buy_in is None else str(buy_in),
            "acquisition_currency": currency if buy_in is not None else "",
            target_field: "" if target is None else str(target / 100),
            **({'bucket_id': bucket} if allocation else {}), **details,
        }
        try:
            if physical and not quantity_unit:
                raise DataError('Enter a quantity unit for this physical asset.')
            if amount_errors:
                raise DataError(amount_errors[0])
            new_buy_in = not editing or buy_in != decimal(row.get('acquisition_price'))
            if buy_in is not None and not currency.strip() and new_buy_in:
                raise DataError("Enter the currency of the buy-in price, for example EUR.")
            if conversion_error:
                raise DataError(conversion_error)
            if snapshot_date:
                values['holdings_confirmed_on'] = snapshot_date.isoformat()
            if purchase:
                from portfolio_app.ledger.trade_commands import save_trade
                asset_id = save_trade(path.parent, trade_event, fields=values, cash_account_id=cash_account_id,
                    expected_holdings_revision=trade_expected[0], expected_journal_revision=trade_expected[1],
                    expected_allocation_revision=trade_expected[2],
                    validate=lambda frame: validate_fund_listings(frame, funds))
            else:
                if editing:
                    if target == (initial_target * 100 if initial_target is not None else None):
                        values.pop(target_field)
                    if optional_number(values['manual_price']) == optional_number(row.get('manual_price')):
                        values.pop('manual_price')
                if metadata_only:
                    for field in ('shares', 'acquisition_price', 'acquisition_currency'):
                        values.pop(field)
                    if details['instrument_type'] == 'cash':
                        raise DataError('Record cash movements in Accounts & futures.')
                elif unchanged_cost:
                    # The form displays normalized decimals. Preserve exact CSV
                    # spellings and the saved cost evidence on metadata edits.
                    for field in ('shares', 'acquisition_price', 'acquisition_currency'):
                        if field in raw:
                            values.pop(field)
                    if parts != active_components(row):
                        values[FIELD] = encode_components(parts, row, csv_values=True)
                else:
                    values[FIELD] = encode_components(parts, values, csv_values=True)
                asset_id = save_position(
                    path, values, expected_revision=st.session_state['position_edit_revision'], position_id=position_id,
                    expected_journal_revision=st.session_state['position_edit_fields_journal_revision'], cash_account_id=cash_account_id,
                    validate=lambda frame: validate_fund_listings(frame, funds),
                )
        except (DataError, OSError, UnicodeError) as exc:
            st.error(format_message('Position was not saved: {exc}', exc=exc))
        else:
            _clear_editor()
            for key in list(st.session_state):
                if key.startswith("filter_"):
                    del st.session_state[key]
            st.session_state["position_saved_notice"] = f"Saved {name}."
            st.session_state["onboarding_step"] = "done"
            st.rerun()
    return True
