"""Session transition contracts, with synthetic state and no mounted UI."""
import pytest
from datetime import date

from portfolio_app.interface.shared.state_lifecycle import FEATURES, capture_tour, retained_inputs, transition


def state():
    return dict(main_tabs='Overview', strategic_category='invented', exposure_market_basis='Equity only',
        planning_amount=100., planning_minimum=25., planning_calculate=False,
        rebalance_result=('invented-signature', 'invented-plan'),
        position_edit_fields_name='Invented draft', position_edit_dialog=False,
        import_files=[('invented.csv', b'id,name,shares\n')], import_uploads='widget-only',
        import_controls={'invented': 'review choice'}, futures_input_contracts=2,
        futures_funding_result_context=('invented-result', 'original assumptions'),
        analytics_context_overview_years=3, analytics_context_overview_risk_calculate=False,
        view_editor_drafts={'balance_old': 'old monetary rows', 'targets_old': 'percentage rows'},
        view_editor_bases={'balance_old': 'baseline', 'targets_old': 'baseline'},
        performance_preferences={'invented-workspace': 'money'})


def test_navigation_retains_inputs_but_not_triggers_uploads_or_editor_patches():
    saved = state()
    saved['targets_example_rows'] = {'edited_rows': {0: {'Name': 'Invented'}}}
    saved['strategic_crumb_example'] = False
    retained = set(retained_inputs(saved))
    assert {'exposure_market_basis', 'planning_amount', 'position_edit_fields_name', 'futures_input_contracts'} <= retained
    assert not {'planning_calculate', 'import_uploads', 'targets_example_rows',
                'strategic_crumb_example', 'analytics_context_overview_risk_calculate'} & retained
    saved['main_tabs'] = 'Exposure'
    assert 'exposure_market_basis' not in set(retained_inputs(saved))
    assert 'exposure_market_basis' in set(retained_inputs(saved, returning=retained))
    assert 'planning_calculate' not in set(retained_inputs(saved, returning=['planning_calculate']))


def test_journal_inputs_reassign_only_when_unmounted_or_returning():
    saved = {'main_tabs': 'Futures', 'accounts_example_view': 'Positions & transactions', 'accounts_example_journal_panel': True,
             'accounts_example_journal_selected': 'fee', 'accounts_example_journal_edit_fee_action': 'Correct entry',
             'accounts_example_journal_edit_fee_amount': '3', 'accounts_example_journal_edit_fee_save': False}
    assert not set(retained_inputs(saved))
    saved['main_tabs'] = 'Exposure'
    unmounted = set(retained_inputs(saved))
    assert 'accounts_example_journal_edit_fee_amount' in unmounted
    assert 'accounts_example_journal_edit_fee_save' not in unmounted
    assert 'accounts_example_journal_panel' in unmounted
    saved['main_tabs'] = 'Futures'
    assert set(retained_inputs(saved, returning=unmounted)) == unmounted
    assert not set(retained_inputs(saved))


def test_remount_tracking_clears_on_workspace_and_tour_transitions():
    for event in ('workspace', 'tour'):
        saved = {'view_unmounted_inputs': ['exposure_market_basis']}
        assert capture_tour(saved) == {}
        transition(saved, event)
        assert saved == {}


def test_monitoring_navigation_retains_drafts_without_reassigning_buttons():
    saved = dict(main_tabs='Positions', monitoring_browse_symbol='INVENTED',
                 monitoring_browse_save=False, monitoring_account_save=False,
                 monitoring_edit_invented_1_save=False, monitoring_browse_refresh=False)
    assert set(retained_inputs(saved, returning=tuple(saved))) == {'main_tabs', 'monitoring_browse_symbol'}


def test_monitoring_browse_draft_survives_sibling_views_and_clears_on_workspace_switch():
    saved = dict(main_tabs='Monitoring', monitoring_view='Browse', monitoring_browse_holding='INVENTED',
                 monitoring_browse_threshold=-3., monitoring_browse_save=False, monitoring_browse_refresh=False)
    assert not list(retained_inputs(saved))
    fields = {'monitoring_browse_holding', 'monitoring_browse_threshold'}
    for view in ('Tracked rules', 'Account alerts', 'History'):
        saved['monitoring_view'] = view
        assert set(retained_inputs(saved)) == fields
    saved['monitoring_view'] = 'Browse'
    assert set(retained_inputs(saved, returning=fields)) == fields
    transition(saved, 'workspace')
    assert not saved


def test_remount_is_restored_until_view_dispatch_completes(monkeypatch):
    from types import SimpleNamespace
    from portfolio_app.interface.shared import view_state
    class RecordedState(dict):
        def __setitem__(self, key, value):
            writes.append(key)
            super().__setitem__(key, value)
    writes = []
    saved = RecordedState(main_tabs='Positions', exposure_market_basis='Equity only')
    monkeypatch.setattr(view_state, 'st', SimpleNamespace(session_state=saved))
    view_state.preserve_view_inputs()
    view_state.finish_view_inputs()
    saved['main_tabs'] = 'Exposure'
    for _ in range(2):
        writes.clear()
        # Simulate a dialog returning before view dispatch on the first attempt.
        view_state.preserve_view_inputs()
        assert 'exposure_market_basis' in writes
    view_state.finish_view_inputs()
    writes.clear()
    view_state.preserve_view_inputs()
    assert 'exposure_market_basis' not in writes


def test_import_review_remount_restores_current_values_once(monkeypatch):
    from types import SimpleNamespace
    from portfolio_app.interface.shared import view_state

    class RecordedState(dict):
        def __setitem__(self, key, value):
            writes.append(key)
            super().__setitem__(key, value)

    writes = []
    saved = RecordedState(main_tabs='Positions', positions_workflow='Import',
        import_kind='Holdings snapshot', import_example_shares='Adjusted',
        import_controls={'import_kind': 'Holdings snapshot', 'import_example_shares': 'Original'},
        import_uploads='upload handle', import_example_rows={'edited_rows': {}},
        import_tx_save=object())
    monkeypatch.setattr(view_state, 'st', SimpleNamespace(session_state=saved))
    review = {'import_kind', 'import_example_shares'}
    view_state.preserve_view_inputs()
    assert not review.intersection(writes)
    saved['main_tabs'] = 'Overview'
    assert review <= set(retained_inputs(saved))
    assert not {'import_uploads', 'import_example_rows', 'import_tx_save'} & set(retained_inputs(saved))
    view_state.preserve_view_inputs()
    view_state.finish_view_inputs()
    saved['main_tabs'] = 'Positions'
    writes.clear()
    view_state.preserve_view_inputs()
    assert review <= set(writes)
    # The incoming widget value wins over the older retained draft snapshot.
    assert saved['import_example_shares'] == 'Adjusted'
    view_state.finish_view_inputs()
    writes.clear()
    view_state.preserve_view_inputs()
    assert not review.intersection(writes)
    # Cancellation/completion can remove all import state without old remount
    # bookkeeping reviving any cleared control.
    saved['view_unmounted_inputs'] = list(review)
    for key in list(saved):
        if key.startswith('import_'):
            del saved[key]
    view_state.preserve_view_inputs()
    assert not review.intersection(saved)


def test_etf_editor_is_transient_but_fund_selection_survives_tour():
    selection = {'etf_excluded_sample': ['ZZ1000000000']}
    saved = dict(selection, etf_setup_open_editor=False, etf_setup_close_editor=False,
                 etf_setup_open='example', etf_setup_task='Individual ETFs', etf_setup_csv_sample=b'example')
    assert capture_tour(saved) == selection
    transition(saved, 'tour')
    assert saved == {}


def test_workspace_clears_owned_drafts_results_and_keeps_scoped_preferences():
    saved = state()
    transition(saved, 'workspace')
    assert saved == {'analytics_context_overview_years': 3,
                     'analytics_context_overview_risk_calculate': False,
                     'performance_preferences': {'invented-workspace': 'money'}}


def test_position_history_choice_survives_currency_but_is_scoped_to_workspace_and_tour():
    saved = {'position_history_preferences': {'invented': 'Price'}}
    transition(saved, 'currency')
    assert saved == {'position_history_preferences': {'invented': 'Price'}}
    captured = capture_tour(saved)
    captured['position_history_preferences']['invented'] = 'Holdings'
    assert saved['position_history_preferences']['invented'] == 'Price'
    for event in ('workspace', 'tour'):
        state = dict(saved)
        transition(state, event)
        assert state == {}


def test_futures_date_drafts_survive_unmounts():
    saved = {'main_tabs': 'Overview', 'futures_input_start_date': date(2024, 1, 2),
             'futures_input_end_date': date(2025, 1, 2)}
    assert set(retained_inputs(saved)) == {'futures_input_start_date', 'futures_input_end_date'}
    transition(saved, 'workspace')
    assert saved == {}


def test_currency_clears_amounts_and_plans_but_keeps_scope_percentages_and_import_bytes():
    saved = state()
    transition(saved, 'currency')
    assert not {'planning_amount', 'planning_minimum', 'rebalance_result', 'position_edit_fields_name'} & saved.keys()
    assert saved['strategic_category'] == 'invented'
    assert saved['exposure_market_basis'] == 'Equity only'
    assert saved['import_files'][0][1] == b'id,name,shares\n'
    assert saved['view_editor_drafts'] == {'targets_old': 'percentage rows'}
    # This result retains its source assumptions; it is not silently recalculated.
    assert saved['futures_funding_result_context'] == ('invented-result', 'original assumptions')


def test_tour_capture_copies_editor_state_and_excludes_transient_widgets():
    saved = state()
    captured = capture_tour(saved)
    assert not {'planning_calculate', 'import_uploads', 'analytics_context_overview_risk_calculate'} & captured.keys()
    captured['view_editor_drafts']['targets_old'] = 'Changed tour copy'
    assert saved['view_editor_drafts']['targets_old'] == 'percentage rows'
    transition(saved, 'tour')
    assert saved == {'performance_preferences': {'invented-workspace': 'money'}}


def test_policy_ownership_is_unambiguous_for_declared_names_and_representative_prefixes():
    keys = {name for feature in FEATURES for name in feature.owned.names}
    keys |= {prefix + 'invented' for feature in FEATURES for prefix in feature.owned.prefixes}
    for key in keys:
        assert sum(feature.owned.matches(key) for feature in FEATURES) == 1, key
    with pytest.raises(ValueError):
        transition({}, 'unknown')


def test_reopening_transaction_history_retains_form_inputs_without_replaying_commands():
    prefix = 'personal_history_invented_'
    inputs = {prefix + 'quantity': '4', prefix + 'estimated': True}
    commands = {prefix + action: False for action in ('buy', 'sell', 'import_pdf', 'add', 'review_buy', 'review_sell', 'review_list', 'choose', 'preview_selection',
        'replace', 'replace_review', 'replace_keep', 'fix_review', 'fix_keep')}
    saved = dict(main_tabs='Positions', position_edit_dialog=False, **inputs, **commands)
    unmounted = set(retained_inputs(saved))
    assert unmounted == set(inputs)
    saved['position_edit_dialog'] = True
    assert set(retained_inputs(saved, returning=unmounted | commands.keys())) == set(inputs)


def test_trade_preview_switches_are_never_restored_as_inputs():
    from portfolio_app.interface.shared.state_lifecycle import retained_inputs
    for prefix in ('personal_history_invented_trade_buy_', 'position_edit_fields_trade_invented_'):
        fields = {prefix + 'trade_quantity': '1000'}
        actions = {prefix + 'buy_' + suffix: False for suffix in (
            'switch_to_trade', 'switch_to_review', 'save_trade', 'save_review', 'save_another')}
        actions.update({prefix + suffix: False for suffix in ('set_opening', 'save_opening', 'back_to_trade')})
        assert set(retained_inputs({**fields, **actions})) == set(fields)
