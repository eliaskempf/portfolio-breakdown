"""Streamlit controls and presentation; calculations live in pure modules."""

from portfolio_app.interface.shared.language import format_message, tr, translated_tabs
import argparse
from hashlib import sha256
from pathlib import Path

import streamlit as st
from portfolio_app.interface.shared.background_ui import refresh_allowed

from portfolio_app.demo_data.demo import initialize_live_demo, live_demo_pending
from portfolio_app.funds.etf import validate_fund_listings
from portfolio_app.interface.views.exposure.exposure_ui import render_analysis
from portfolio_app.funds.etf_refresh import coordinator
from portfolio_app.interface.views.funds.etf_refresh_ui import refresh_revision
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.interface.views.positions.position_ui import (position_dialog_sources, render_position_editor,
    render_position_dialog, request_position)
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.portfolio.rebalancing import RebalanceError
from portfolio_app.interface.views.portfolio.rebalance_ui import render_rebalancing
from portfolio_app.market.prices import PriceService, StaticProvider
from portfolio_app.interface.shared.presentation import apply_style, empty_overview, mark_view_ready
from portfolio_app.portfolio.allocation import migration_preview
from portfolio_app.interface.views.portfolio.strategic_ui import render_strategic_overview
from portfolio_app.interface.views.portfolio.scoped_ui import render_scoped_rebalancing
from portfolio_app.interface.shared.input_cache import load_inputs, cached_input, loaded_fund_sources
from portfolio_app.exposure.exposure_workspace import analytical_signature
from portfolio_app.market.market_data import BackgroundPrices, coordinator as market_coordinator, prices_for
from portfolio_app.interface.shared.view_state import preserve_view_inputs, finish_view_inputs
from portfolio_app.application import (historical_for, load_leverage_context, prepare_application,
    prepare_exposure, select_price_service, valuation_requests)


def _session_workspace():
    from streamlit.runtime.scriptrunner import get_script_run_ctx
    if get_script_run_ctx(suppress_warning=True):
        return st.session_state.get('active_workspace_selection')
    return None


def render_app(data_dir: Path, *, demo: bool = False, demo_dir: Path | None = None, demo_seed: str | None = None, price_service: PriceService | None = None, intro: bool = False, ignore_selection: bool = False, managed: bool = False) -> None:
    from portfolio_app.settings import ensure_app_theme
    ensure_app_theme()
    st.session_state['position_dialog_host_ready'] = False
    st.session_state['exposure_asset_dialog_host_ready'] = False
    from portfolio_app.settings import icon_path
    from portfolio_app.interface.views.workspace.workspace_ui import app_header, workspace_error, render_app_dialog
    persistent_data_dir = data_dir
    from portfolio_app.workspace.workspace_selection import selection, Selection
    from portfolio_app.workspace.workspace_lock import write_context, bind_workspace
    write_context.set(None)
    try:
        chosen = Selection(data_dir.resolve()) if ignore_selection else selection(data_dir)
    except DataError as exc:
        st.error(str(exc))
        return
    context = (persistent_data_dir.resolve(), chosen)
    if st.session_state.get('active_workspace_selection', context) != context:
        from portfolio_app.interface.shared.view_state import reset_workspace
        from portfolio_app.interface.views.workspace.backup_ui import clear_backup
        clear_backup()
        reset_workspace()
        if owner := st.session_state.pop('tour_directory', None):
            owner.cleanup()
        for key in ('portfolio_dialog', 'portfolio_switch', 'tour_return', 'tour_step', 'tour_request', 'tour_welcome'):
            st.session_state.pop(key, None)
        st.session_state['active_portfolio'] = chosen.active.key if chosen.active else None
        st.session_state['active_workspace_selection'] = context
        st.rerun()
    st.session_state['active_workspace_selection'] = context
    data_dir = chosen.directory
    icon = icon_path('favicon.svg')
    st.set_page_config(page_title="Portfolio Breakdown", layout="wide", page_icon=str(icon) if icon else None)
    apply_style()
    from portfolio_app.interface.shared.chart_inspection import install_chart_inspection
    install_chart_inspection()
    from portfolio_app.interface.shared.widget_language import configure_widget_language
    configure_widget_language()
    if intro:
        from portfolio_app.interface.views.onboarding.intro import render_startup_intro
        if not render_startup_intro():
            return
    if st.session_state.get('portfolio_cleanup_pending'):
        st.warning(tr('Portfolio removed. Restart the app to finish deleting its files.'))
    if not chosen.active:
        if managed:
            from portfolio_app.interface.views.workspace.portfolio_ui import render_management
            render_management(persistent_data_dir, chosen)
        else:
            st.info(tr('Use the app launcher to create or unarchive a portfolio.'))
        mark_view_ready()
        return
    preserve_view_inputs()
    data_dir, demo, refresh, notifications_slot = app_header(
        data_dir, demo_dir, chosen=chosen, demo=demo, demo_seed=demo_seed, launcher_directory=persistent_data_dir if managed else None, recovery=ignore_selection)
    if managed and not ignore_selection and 'portfolio_dialog' in st.session_state:
        from portfolio_app.interface.views.workspace.portfolio_ui import render_management
        render_management(persistent_data_dir, chosen)
        mark_view_ready()
        return
    launcher_directory = persistent_data_dir if managed and not demo else None
    can_restore = managed and not demo and not ignore_selection
    if not demo and chosen.portfolios is not None and (not data_dir.is_dir() or data_dir.resolve() != data_dir):
        st.error(tr('Portfolio folder unavailable. Check its location.'))
        mark_view_ready()
        return
    from portfolio_app.interface.shared.overview_navigation import render_panel, ViewSources
    from portfolio_app.interface.views.onboarding.tour import active as tour_active
    view_sources = None
    if st.session_state.get('main_tabs', 'Overview') in ('Overview', 'Exposure', 'Rebalance') and not tour_active():
        try:
            view_sources = ViewSources(data_dir, defer_funds=True)
        except (DataError, OSError):
            pass  # Normal workspace loading owns recovery and validation messages.
    from portfolio_app.interface.shared.calendar_ui import configure_calendar
    from portfolio_app.interface.shared.language import format_prompt
    prompting_format = format_prompt()
    calendar = configure_calendar(data_dir, None)
    from portfolio_app.interface.views.workspace.backup_ui import render_backup_dialog
    if not demo and not ignore_selection:
        bind_workspace(persistent_data_dir, chosen, session_context=_session_workspace)
    offline_demo = demo and not (data_dir / '.live-demo').exists()
    app_dialog = not prompting_format and render_app_dialog(persistent_data_dir, demo=demo, offline=offline_demo, managed=managed)
    if not prompting_format and not demo and render_backup_dialog(data_dir, persistent_data_dir, chosen.generation):
        mark_view_ready()
        return
    if tour_active():
        write_context.set(None)
        # Always value the isolated tour with its own synthetic quotes.
        price_service = PriceService(StaticProvider(data_dir / 'demo_prices.json'))
    from portfolio_app.portfolio.portfolio_settings import load_settings
    from portfolio_app.interface.views.workspace.currency_ui import render_currency_dialog
    context_key = sha256(str(data_dir.resolve()).encode()).hexdigest()[:12]
    try:
        currency_settings = load_settings(data_dir)
    except DataError as exc:
        if not prompting_format and st.session_state.get('app_menu_dialog') == 'settings':
            from portfolio_app.interface.views.workspace.settings_ui import render_settings
            render_settings(data_dir, demo=demo, calendar=calendar, currency=None, context=context_key)
        workspace_error(exc, data_dir, can_restore=can_restore)
        mark_view_ready()
        return
    currency_context = (str(data_dir.resolve()), currency_settings.revision)
    initial_setup = st.session_state.get('onboarding_step') in {'position', 'done'} and st.session_state.get('onboarding_started') and st.session_state.get('currency_context', (None, None))[1] is None
    if st.session_state.get('currency_context', currency_context) != currency_context:
        # Setup can save a currency after Settings already mounted its selector.
        # Recreate that widget from the saved preference on the next render.
        st.session_state.pop('currency_setting_choice', None)
        if not initial_setup:
            from portfolio_app.interface.views.workspace.currency_ui import reset_currency_views
            reset_currency_views()
    st.session_state['currency_context'] = currency_context
    reporting_currency = currency_settings.reporting_currency
    st.session_state['reporting_currency'] = reporting_currency
    def showing_percent():
        return st.session_state.get('performance_preferences', {}).get(context_key) == '%'

    def toggle_unit():
        st.session_state.setdefault('performance_preferences', {})[context_key] = 'money' if showing_percent() else '%'

    percent, hide_empty = showing_percent(), not st.session_state.get('show_sold_positions', False)
    if not prompting_format and st.session_state.get('app_menu_dialog') == 'settings':
        from portfolio_app.interface.views.workspace.settings_ui import render_settings
        render_settings(data_dir, demo=demo, calendar=calendar, currency=reporting_currency, context=context_key)
        app_dialog = True
    historical = historical_for(data_dir, demo=demo and not (data_dir / '.live-demo').exists())
    observation_snapshot = None
    if (data_dir / 'history-observations.json').exists():
        from portfolio_app.performance.history_observations import ObservationFX
        from portfolio_app.interface.shared.input_cache import observation_snapshot as load_historical_observations
        try:
            observation_snapshot = load_historical_observations(data_dir)
            historical = ObservationFX(observation_snapshot[0], historical)
        except DataError as exc:
            workspace_error(exc, data_dir, can_restore=can_restore)
            mark_view_ready()
            return
    demo_pending = demo and live_demo_pending(data_dir)
    from portfolio_app.interface.views.ingestion.import_ui import finish_import, apply_import_destination, render_import_next_steps
    finish_import()
    for notice_key in ('portfolio_save_notice', 'position_saved_notice'):
        if notice := st.session_state.pop(notice_key, None):
            st.success(tr(notice))
    if demo and (data_dir / '.market-history-demo').exists():
        st.caption(tr('History demo · Invented holdings and transactions · Downloaded market prices'))
    elif demo and (data_dir / '.history-demo').exists():
        st.caption(tr('History demo · All holdings, transactions and prices are invented · Edits stay in this playground'))
    elif demo and not demo_pending:
        st.caption(tr("Offline demo · Invented holdings, transactions and market data · Resets on restart") if offline_demo else
                   tr("Demo · Invented holdings and transactions · Public market data · Resets on restart"))
    from portfolio_app.interface.views.exposure.portfolio_exposure_ui import render_exposure_targets, render_leverage_editor
    # Fragment comparisons must start before the reads that produced the displayed values.
    dialog_baseline = position_dialog_sources(data_dir)
    try:
        from portfolio_app.interface.shared.input_cache import current_account_state
        leverage_context = load_leverage_context(data_dir, reporting_currency)
        journal = leverage_context.journal
        account_state = current_account_state(data_dir, journal, leverage_context.journal_revision) if journal and journal.accounts else None
    except DataError as exc:
        workspace_error(exc, data_dir, can_restore=can_restore)
        mark_view_ready()
        return
    sandbox, leverage = leverage_context.sandbox, leverage_context.settings
    actual_active = bool(journal and journal.accounts)
    broker_workspace = journal.has_broker_workspace if journal else False
    security_active = bool(journal and any(b.active for b in journal.securities))
    from portfolio_app.interface.views.derivatives.settlement_archive_ui import watch_settlements
    watch_settlements(data_dir, journal, demo=demo, force=refresh, state=account_state)
    actual_future = leverage_context.future
    leverage_supported, feature_active = leverage_context.supported, leverage_context.active
    unsupported_records = leverage_context.unsupported_records
    if unsupported_records:
        st.warning(tr('Saved leverage records are in EUR. Switch reporting currency to EUR to see complete portfolio totals, exposure, risk and plans. Your saved records are unchanged.'))
        from dataclasses import asdict
        with st.expander(tr('Saved EUR leverage records')):
            if sandbox:
                st.json(asdict(sandbox[0]))
            st.json(asdict(leverage))
    etf_revision = None if offline_demo else refresh_revision(data_dir)
    try:
        inputs = load_inputs(data_dir)
        snapshot, allocation, classifications, funds = inputs
        fund_revision = loaded_fund_sources()
        if view_sources is not None:
            view_sources.fund_revision = fund_revision
        if snapshot.holdings.attrs.get('history_journal_revision') != leverage_context.journal_revision:
            st.rerun()
        holdings = snapshot.holdings
        validate_fund_listings(holdings, funds)
    except DataError as exc:
        workspace_error(exc, data_dir, can_restore=can_restore)
        mark_view_ready()
        return
    if not prompting_format and holdings.empty and st.session_state.get('currency_change_requested'):
        if render_currency_dialog(data_dir, snapshot, currency_settings, price_service or prices_for(data_dir), historical):
            mark_view_ready()
            return
    if holdings.empty and not demo and not feature_active and not security_active:
        from portfolio_app.interface.views.onboarding.onboarding_ui import render_welcome, render_guided_setup
        if (app_dialog or prompting_format) and not st.session_state.get("onboarding_started"):
            mark_view_ready()
            return
        from portfolio_app.localization import show_demo
        if chosen.portfolios is None and render_welcome(demo_available=demo_dir is not None and show_demo()):
            mark_view_ready()
            return
        if render_guided_setup(data_dir, snapshot, allocation):
            mark_view_ready()
            return
    supplied_prices = price_service is not None
    background_prices = not supplied_prices and not offline_demo
    st.session_state['live_margin_data'] = background_prices
    market_workspace = str(data_dir.resolve())
    price_service = select_price_service(data_dir, offline_demo=offline_demo, supplied=price_service, live_prices=prices_for)
    background_reader = price_service if isinstance(price_service, BackgroundPrices) else None
    market_revision = (background_reader.display_revision if background_reader else
                       market_coordinator.channel_state(market_workspace, 'valuation')[0])

    def current_market_prices():
        if background_reader:
            return background_reader.still_current()
        return market_coordinator.channel_state(market_workspace, 'valuation')[0] == market_revision

    from portfolio_app.performance.performance import ValuationCostCache
    cost_cache = cached_input('valuation_cost_evidence',
        (market_workspace, snapshot.revision, leverage_context.journal_revision),
        ValuationCostCache, immutable=True)
    with valuation_requests(price_service, historical) as valuation_history:
        accounts = None
        option_notice = ''
        try:
            if actual_active:
                from portfolio_app.application import AccountInputs
                from portfolio_app.portfolio.actual_portfolio import capital_plan_positions
                from portfolio_app.derivatives.futures_valuation import load_valuations
                valuations, manual_fx = load_valuations(data_dir, journal, state=account_state)
                option_marks = {}
                if journal.option_series:
                    from portfolio_app.interface.views.derivatives.option_refresh import portfolio_snapshot
                    option_marks, option_notice = portfolio_snapshot(
                        data_dir, journal, account_state, online=background_prices, force=refresh)
                accounts = AccountInputs(journal, account_state, valuations, manual_fx, option_marks, leverage.index_proxies)
            with st.spinner(tr('Valuing portfolio…')):
                prepared = prepare_application(inputs, price_service, refresh=refresh, accounts=accounts,
                    reporting_currency=reporting_currency, historical=valuation_history, cost_cache=cost_cache)
            valued, status = prepared.valued, prepared.status
        except DataError as exc:
            workspace_error(exc, data_dir, can_restore=can_restore)
            mark_view_ready()
            return
    from portfolio_app.derivatives.index_proxies import proxy_isins
    coordinator.schedule(data_dir, holdings, funds, demo=offline_demo, proxy_isins=proxy_isins(valued))
    if notice := st.session_state.pop('currency_notice', None):
        st.info(tr(notice))
    if not prompting_format and render_currency_dialog(data_dir, snapshot, currency_settings, price_service, historical):
        mark_view_ready()
        return
    if demo_pending:
        if background_prices:
            render_market_status(market_workspace, market_revision, reader=background_reader, show_caption=False)
        if initialize_live_demo(data_dir, valued):
            st.rerun()
        with st.container(key='demo_loading'):
            if market_coordinator.pending(market_workspace):
                # Keep the status running across renders; a context manager would
                # mark it complete as soon as this non-blocking render returns.
                demo_status = st.status(tr('Preparing your demo…'), state='running', expanded=True)
                demo_status.write(tr('Fetching current market prices. Your demo will open automatically.'))
            else:
                st.warning(tr('Some prices could not be loaded. Choose Refresh prices to try again.'))
                st.dataframe(valued.loc[valued.current_value_reporting.isna(), ['name', 'valuation_note']], hide_index=True)
                st.caption(tr('You can also explore an offline example with App menu → Take the tour, or switch portfolios in the header.'))
                mark_view_ready()
        return
    exposure_signature = exposure_result = None
    if feature_active:
        exposure_signature = analytical_signature(valued, funds, str(data_dir.resolve()), reporting_currency,
            allocation, leverage_context.exposure_options(valued), fund_revision=fund_revision)
        exposure_result = cached_input(
            'portfolio_exposure', exposure_signature,
            lambda: prepare_exposure(valued, funds, allocation, leverage_context))
    display_valued = valued
    if actual_active:
        from portfolio_app.derivatives.futures_investments import investment_positions
        from portfolio_app.derivatives.investment_presentation import investment_exposure, investment_risk_positions
        display_valued = investment_positions(valued, journal, state=account_state)
    from portfolio_app.interface.views.monitoring.monitoring_ui import apply_monitoring_route
    apply_monitoring_route()
    if st.session_state.pop('option_return_to_positions',False):
        st.session_state.update(main_tabs='Positions', main_tab_navigation=('Overview',None))
    if actual_active and st.session_state.pop('accounts_open_requested', False):
        st.session_state['main_tabs'] = 'Futures'
    if st.session_state.get('main_tabs') != 'Futures':
        st.session_state.pop('accounts_return_tab', None)
    if 'main_tabs' not in st.session_state:
        st.session_state['main_tabs'] = 'Positions' if holdings.empty and not feature_active and not security_active else 'Overview'
    from portfolio_app.interface.views.onboarding.tour import prepare_tour, render_tour
    prepare_tour()
    apply_import_destination()
    tab_names = ['Overview', 'Exposure', 'Positions', 'Rebalance'] + (['Futures'] if sandbox or broker_workspace else []) + ['Monitoring', 'Taxes']
    if st.session_state['main_tabs'] not in tab_names:
        st.session_state['main_tabs'] = 'Overview'
    selected_tab = st.session_state['main_tabs']
    previous_tab, default_tab = st.session_state.get('main_tab_navigation', (selected_tab, 'Overview'))
    if previous_tab != selected_tab:
        # Streamlit 1.66 can consume a backend selection before its tab label
        # arrives. Remount only for programmatic moves. Both defaults select
        # the first tab but give the native widget different identities.
        default_tab = None if default_tab == 'Overview' else 'Overview'
        st.session_state['main_tabs'] = selected_tab
    st.session_state['main_tab_navigation'] = (selected_tab, default_tab)

    def remember_tab_click():
        # A main tab becomes clickable as soon as the browser dismisses the
        # modal. Its full rerun can overtake the server's dismissal callback.
        if st.session_state.get('position_edit_dialog') and st.session_state.get('position_edit_action') == 'Details':
            st.session_state['position_edit_dialog'] = False
        st.session_state['main_tab_navigation'] = (st.session_state['main_tabs'], default_tab)

    tabs = translated_tabs(tab_names, default=default_tab, key='main_tabs', on_change=remember_tab_click)
    overview, exposure, positions, rebalance = tabs[:4]
    if option_notice:
        for affected in (overview, exposure, positions):
            if affected.open:
                affected.caption(option_notice)
    if not overview.open:
        st.session_state.pop('import_complete', None)
    from portfolio_app.interface.views.monitoring.monitoring_ui import watch_monitoring, render_monitoring, render_alert_dialog
    monitoring_revision, _ = market_coordinator.channel_state(market_workspace, 'monitoring')
    if tabs[-2].open:
        with tabs[-2]:
            render_monitoring(data_dir, holdings, journal, demo=offline_demo)
    watch_monitoring(data_dir, demo=offline_demo, evaluate_rules=not tour_active(), visible=tabs[-2].open,
                     starting_revision=monitoring_revision)
    if tabs[-1].open:
        with tabs[-1]:
            from portfolio_app.interface.views.taxes.tax_ui import render_taxes
            render_taxes(data_dir, holdings, journal, funds, valued, demo=offline_demo)
    from portfolio_app.interface.shared.notifications_ui import notification_bell
    current_etf_notices = notification_bell(notifications_slot, data_dir, funds, valued, status, etf_revision=etf_revision,
        demo=offline_demo, cache_warning=price_service.cache_warning,
        exposure_issues=exposure_result.issues if exposure_result else (), disabled=tour_active(), journal=journal,
        background_prices=background_prices, launcher_directory=launcher_directory,
        on_notices_recorded=view_sources.notices_recorded if view_sources else None)
    def current_view(tab):
        try:
            return (st.session_state.get('main_tabs', 'Overview') == tab
                    and showing_percent() == percent
                    and refresh_allowed() and (ignore_selection or selection(persistent_data_dir) == chosen)
                    and current_market_prices() and current_etf_notices() and view_sources.current())
        except (DataError, OSError):
            return False

    if (sandbox or broker_workspace) and tabs[4].open:
        with tabs[4]:
            if broker_workspace:
                from portfolio_app.interface.views.derivatives.accounts_ui import render_accounts
                render_accounts(data_dir, snapshot, valued, allocation=allocation)
            elif leverage_supported:
                from portfolio_app.interface.views.studies.futures_ui import render_futures
                render_futures(valued, data_dir, *sandbox, allocation=allocation, funds=funds, leverage=leverage)
    visible = valued.loc[valued.shares.ne(0)].copy() if hide_empty else valued
    if positions.open:
        with positions:
            if (chosen.portfolios is not None and not demo and holdings.empty and allocation is None
                    and not feature_active and not security_active):
                from portfolio_app.interface.views.onboarding.onboarding_ui import start_setup
                st.button(tr('Set up your portfolio'), on_click=start_setup, type='tertiary')
            render_position_editor(data_dir / 'holdings.csv', snapshot, funds, demo=offline_demo, embedded=True,
                                   allocation=allocation, valued=display_valued, hide_empty=hide_empty,
                                   account_valued=valued, percent=percent, defer_dialog=True, journal=journal, has_accounts=broker_workspace, account_state=account_state, exposure_result=exposure_result)
    def open_valued_position(position_id, *, editing=False):
        from portfolio_app.ledger.bank_accounts import bank_detail_position
        if actual_active and str(position_id).startswith('leg:'):
            leg = next((b for b in account_state.options.values() if b.id == position_id), None)
            if leg:
                st.session_state.update(main_tabs='Positions', positions_workflow_request='Options',
                                        option_requested=leg.strategy.id)
                return
        if actual_active and (bank_position := bank_detail_position(journal, position_id)):
            request_position(bank_position, editing=editing)
            return
        if actual_active and position_id in journal.future_ids:
            request_position(position_id, editing=editing)
            return
        if actual_active and (position_id in {link.position_id for link in journal.cash_links} or str(position_id).startswith('account-')):
            st.session_state.update(main_tabs='Futures', accounts_return_tab='Overview', accounts_requested_position=position_id)
            return
        if read_snapshot(data_dir / 'holdings.csv').revision != snapshot.revision:
            st.session_state['position_stale_notice'] = 'The portfolio changed. Select the position again from the refreshed view.'
            return
        request_position(position_id, editing=editing)
    if overview.open and not unsupported_records:
        with overview:
            # Mount the tab and its contents before offering shortcuts. A fast click
            # must submit the new tab's widget state after an import navigates here.
            import_tips = st.empty() if st.session_state.get('import_complete') else None
            if valued.empty and not feature_active and not security_active:
                empty_overview()
            else:
                if allocation:
                    overview_config, overview_values = allocation, display_valued
                else:
                    overview_config, overview_values = migration_preview(display_valued)
                    # Legacy targets are percentages of the whole portfolio; don't
                    # reinterpret them as within-category targets in this overview.
                    overview_values['within_bucket_target'] = float('nan')
                if actual_active and not allocation:
                    # Apply preview categories to exact contracts before projecting
                    # their exposure; grouped capital rows are never pricing inputs.
                    raw_overview = valued.copy()
                    owners = overview_values.attrs.get('investment_source_map', {})
                    categories = overview_values.set_index('position_id').bucket_id.to_dict()
                    raw_overview['bucket_id'] = raw_overview.position_id.map(
                        lambda identity: categories.get(owners.get(identity, identity), ''))
                    overview_exposure = investment_exposure(
                        prepare_exposure(raw_overview, funds, overview_config, leverage_context), overview_values)
                elif actual_active:
                    overview_exposure = investment_exposure(exposure_result, display_valued)
                else:
                    overview_exposure = exposure_result if allocation or not feature_active else prepare_exposure(
                        overview_values, funds, overview_config, leverage_context)
                from portfolio_app.interface.views.analytics.portfolio_analytics_ui import render_portfolio_analytics
                if leverage.active_basis == 'exposure':
                    st.session_state.setdefault('strategic_allocation_measure', 'Market exposure')
                def open_exposure_targets():
                    st.session_state.update(main_tabs='Rebalance', rebalance_tabs='Targets', exposure_target_mode='Exposure targets')
                def open_capital_targets():
                    st.session_state.update(main_tabs='Rebalance', rebalance_tabs='Targets', exposure_target_mode='Category targets', targets_structure_open=False)
                def invest_in_category(bucket):
                    st.session_state.update(main_tabs='Rebalance', rebalance_tabs='Plan',
                                            planning_destination=bucket, planning_objective='Contribution')

                def current_analytics():
                    return st.session_state.get('strategic_view') == 'Analytics' and current_view('Overview')

                def draw_overview():
                    render_strategic_overview(overview_values, overview_config, data_dir=data_dir, open_capital_targets=open_capital_targets, open_exposure_targets=open_exposure_targets, invest_in_category=invest_in_category if allocation else None, exposure_result=overview_exposure, future=actual_future, open_position=open_valued_position,
                                              current_valued=valued, history_holdings=holdings, journal=journal, observation_snapshot=observation_snapshot,
                                              input_revisions=(snapshot.revision, leverage_context.journal_revision), automatic_history=not offline_demo, show_sold_positions=not hide_empty,
                                              leverage_enabled=(leverage.enabled or broker_workspace) and leverage_supported,
                                              percent=percent, on_toggle_gain=toggle_unit, position_context=context_key,
                                              edit_position=lambda position_id: open_valued_position(position_id, editing=True),
                                              analytics=lambda selected, scope, scoped_future, scoped: render_portfolio_analytics(
                                                  investment_risk_positions(selected, valued) if actual_active else selected, data_dir, funds, demo=offline_demo, scope=scope, future=scoped_future,
                                                  journal=journal, allocation=overview_config, portfolio_result=overview_exposure if actual_active or sandbox or leverage.liabilities else None,
                                                  portfolio_net_equity=(overview_exposure.net_equity if overview_exposure is not None else
                                                      valued.loc[valued.shares.gt(0), 'current_value_reporting'].sum(skipna=False)), scoped=scoped,
                                                  current_view=current_analytics if view_sources and not supplied_prices else None))

                def current_overview():
                    return st.session_state.get('strategic_view') != 'Analytics' and current_view('Overview')

                if view_sources is None or supplied_prices or st.session_state.get('strategic_view') == 'Analytics':
                    draw_overview()
                else:
                    render_panel(draw_overview, current_overview)
            if import_tips is not None:
                with import_tips.container():
                    render_import_next_steps()
    if exposure.open and not unsupported_records:
        with exposure:
            if visible.empty and exposure_result is None:
                st.info(tr('No open positions'), icon=':material/info:')
            else:
                render_analysis(data_dir, holdings, classifications, funds, demo=offline_demo,
                    price_service=price_service, source_valued=visible, performance_percent=percent,
                    allocation=allocation, fund_revision=fund_revision, on_toggle_gain=toggle_unit,
                    exposure_result=exposure_result, leverage_context=leverage_context,
                    current_view=(lambda: current_view('Exposure')) if view_sources and not supplied_prices else None)
    if not rebalance.open and not unsupported_records:
        from portfolio_app.interface.shared.planning_ui import plan_activity
        rebalance.html(plan_activity(tr('Opening Rebalance…')))
    if rebalance.open and not unsupported_records:
        with rebalance:
            views = ['Plan', 'Targets']
            if st.session_state.get('rebalance_tabs') == 'Invest in a category':
                st.session_state.update(rebalance_tabs='Plan', planning_destination=st.session_state.get('planning_invest_category', ''))
            if st.session_state.get('rebalance_tabs', 'Plan') not in views:
                st.session_state['rebalance_tabs'] = 'Plan'
            plan_tab, targets_tab = translated_tabs(views, key='rebalance_tabs', on_change='rerun')
            if targets_tab.open:
                with targets_tab:
                    from portfolio_app.interface.views.portfolio.allocation_ui import render_allocation_editor
                    from portfolio_app.interface.views.exposure.portfolio_exposure_ui import render_policy_settings, target_policy_labels
                    policies = target_policy_labels(allocation)
                    active_targets = policies[leverage.active_basis if leverage_supported else 'capital']
                    with st.container(horizontal=True, vertical_alignment='center'):
                        st.caption(format_message('Your plan uses {active_targets}.', active_targets=tr(active_targets.lower())))
                        if leverage_supported:
                            render_policy_settings(data_dir, allocation, leverage, broker_workspace, future=actual_future)
                    if st.session_state.get('exposure_target_mode') == 'Capital targets':
                        st.session_state['exposure_target_mode'] = 'Category targets'
                    target_mode = 'Category targets'
                    if (leverage.enabled or broker_workspace) and leverage_supported:
                        managed = broker_workspace and journal.investments
                        choices = ['Category targets']
                        if managed:
                            choices.append('Portfolio leverage')
                        choices.append('Exposure targets')
                        if managed:
                            choices.extend(['Futures targets', 'Funding'])
                        labels = {'Category targets': tr(policies['capital']), 'Exposure targets': tr('Exposure mix'),
                                  'Portfolio leverage': tr('Portfolio leverage'), 'Futures targets': tr('Futures targets'),
                                  'Funding': tr('Funding')}
                        if st.session_state.get('exposure_target_mode') not in choices:
                            st.session_state['exposure_target_mode'] = (
                                'Exposure targets' if leverage.active_basis == 'exposure' else 'Category targets')
                        target_mode = st.segmented_control(tr('Targets to edit'), choices,
                            format_func=labels.__getitem__, required=True, key='exposure_target_mode',
                            help=tr('Viewing another set of targets leaves the active plan unchanged.'))
                    if target_mode in ('Portfolio leverage', 'Futures targets', 'Funding'):
                        from portfolio_app.interface.views.derivatives.strategy_policy_ui import render_editor
                        render_editor(data_dir, journal, account_state, allocation, leverage_context.journal_revision,
                                      section=target_mode)
                    elif target_mode == 'Exposure targets':
                        render_exposure_targets(data_dir, allocation, exposure_result, holdings=holdings, active_basis=leverage.active_basis)
                    else:
                        render_allocation_editor(data_dir / 'holdings.csv', snapshot, allocation)
                    if target_mode in ('Exposure targets', 'Portfolio leverage') and leverage_supported:
                        render_leverage_editor(data_dir, valued, future=actual_future,
                            include_liabilities=not broker_workspace and reporting_currency == 'EUR')
            if plan_tab.open:
                with plan_tab:
                    try:
                        destination = ''
                        exposure_policy = leverage_supported and (leverage.enabled or broker_workspace) and leverage.active_basis == 'exposure'
                        has_categories = allocation is not None and bool(allocation.buckets)
                        managed = broker_workspace and journal.investments
                        destination_control = strategy_control = st
                        if has_categories and managed:
                            from portfolio_app.derivatives.strategy_policy import FILE
                            if (data_dir / FILE).exists() and not st.session_state.get('planning_destination'):
                                destination_control, strategy_control = st.columns([3, 1])
                        if has_categories:
                            from portfolio_app.interface.views.portfolio.scoped_ui import contribution_destination
                            with destination_control.container():
                                destination = contribution_destination(allocation, exposure_policy=exposure_policy)
                        combined = False
                        if broker_workspace and journal.investments and not destination:
                            from portfolio_app.interface.views.derivatives.strategy_plan_ui import render_strategy_plan
                            combined = render_strategy_plan(data_dir, journal, account_state, allocation, valued,
                                                            exposure_result, exposure_signature, leverage_context.journal_revision,
                                                            display_valued, strategy_control)
                        if not combined and exposure_policy and not destination:
                            from portfolio_app.interface.views.exposure.exposure_plan_ui import render_exposure_plan
                            if broker_workspace:
                                from portfolio_app.interface.views.derivatives.account_plan_ui import render_account_plan
                                render_account_plan(data_dir, exposure_result, allocation, valued, journal,
                                    exposure_signature=(exposure_signature, leverage_context.journal_revision), state=account_state)
                            else:
                                render_exposure_plan(data_dir, exposure_result, allocation, valued, future=actual_future, exposure_signature=exposure_signature)
                        elif not combined and has_categories:
                            from portfolio_app.ledger.bank_accounts import bank_position_ids
                            from portfolio_app.studies.futures import funded_strategy_positions
                            purchases = capital_plan_positions(valued) if actual_active else valued
                            capital = funded_strategy_positions(display_valued, actual_future, allocation)
                            def current_plan():
                                return (st.session_state.get('rebalance_tabs', 'Plan') == 'Plan'
                                        and st.session_state.get('planning_destination', '') == destination
                                        and (not destination or st.session_state.get('planning_objective') == 'Contribution')
                                        and current_view('Rebalance'))

                            render_scoped_rebalancing(capital, allocation, destination, purchases=purchases, directory=data_dir,
                                                      current_view=current_plan if view_sources and not supplied_prices else None,
                                                      accounts=bank_position_ids(journal) if journal else {})
                        elif not combined:
                            render_rebalancing(capital_plan_positions(valued) if actual_active else valued, target_scope='', directory=data_dir)
                    except RebalanceError as exc:
                        from portfolio_app.interface.shared.planning_ui import plan_message
                        st.error(plan_message(exc))
    if background_prices or market_coordinator.channel_state(market_workspace, 'valuation') != (market_revision, False):
        render_market_status(market_workspace, market_revision, reader=background_reader, show_caption=False)
    if prompting_format or app_dialog:
        finish_view_inputs()
        mark_view_ready()
        return
    if not tour_active():
        render_alert_dialog(data_dir)
    render_position_dialog(data_dir / 'holdings.csv', snapshot, funds, demo=offline_demo, allocation=allocation, valued=valued, prices=price_service,
                           journal=journal, baseline=dialog_baseline)
    render_tour(empty=holdings.empty)
    if not offline_demo and not tour_active() and not st.session_state.get('workspace_notifications', False):
        from portfolio_app.interface.shared.update_ui import render_update_dialog
        render_update_dialog(launcher_directory=launcher_directory)
    finish_view_inputs()
    mark_view_ready()



def render_market_status(market_workspace, market_revision, *, reader=None, show_caption=True):
    from portfolio_app.interface.shared.background_ui import status_fragment
    @status_fragment()
    def market_status(poll):
        waiting = reader is not None and reader.submit_waiting()
        revision, pending = market_coordinator.channel_state(market_workspace, 'valuation')
        pending = pending or waiting
        if not pending and revision != market_revision and refresh_allowed():
            st.rerun()
        if pending or revision != market_revision:
            poll(.5)
        if show_caption and pending:
            st.caption(tr('Updating prices in the background · Saved quotes remain visible with their original dates'))
    market_status()


def main():
    from streamlit import config
    # Streamlit otherwise scans the complete heap after every fragment, even a
    # display-only switch. Let Python schedule collections unless overridden.
    if not config.is_manually_set('runner.postScriptGC'):
        config.set_option('runner.postScriptGC', False)
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, default=Path.cwd() / "data" / "portfolio")
    parser.add_argument("--demo-dir", type=Path)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--demo-seed", choices=("offline", "live"), help=argparse.SUPPRESS)
    parser.add_argument("--ignore-workspace-selection", action="store_true")
    parser.add_argument("--skip-intro", action="store_true")
    parser.add_argument("--managed", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    render_app(args.data_dir, demo=args.demo, demo_dir=args.demo_dir, demo_seed=args.demo_seed, intro=not args.skip_intro, ignore_selection=args.ignore_workspace_selection, managed=args.managed)


if __name__ == "__main__":
    main()
