"""Feature-owned session lifetimes, independent of Streamlit.

Policies describe ordinary inputs separately from owned drafts/results/triggers.
Unmounted and newly remounted ordinary inputs may be reassigned. Uploads and editor patches keep
specialized adapters; source fingerprints remain owned by each calculator.
"""
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date
from typing import Callable


@dataclass(frozen=True)
class Keys:
    names: tuple[str, ...] = ()
    prefixes: tuple[str, ...] = ()
    predicate: Callable[[str], bool] | None = None

    def matches(self, key):
        return key in self.names or key.startswith(self.prefixes) or bool(self.predicate and self.predicate(key))


def scalar(value):
    return value is None or isinstance(value, (str, bool, int, float, list, tuple))


def trigger(key):
    if key.startswith(('personal_history_', 'position_edit_fields_trade_')) and key.endswith(
            ('_switch_to_trade', '_switch_to_review', '_save_trade', '_save_review', '_save_another',
             '_set_opening', '_save_opening', '_back_to_trade')):
        return True
    if key.startswith('planning_futures_') and key.endswith(('_calculate', '_accept', '_keep', '_reopen', '_check', '_preview', '_dismissal',
            '_edit', '_impact', '_compare', '_reset', '_decision')):
        return True
    if key.startswith(('planning_level_', 'planning_invest_level_')) and key.endswith((
            '_apply', '_calculate', '_review', '_clear', '_skip_cash', '_skip_move', '_undo_skip', '_preview', '_details', '_edit')):
        return True
    if key.endswith('_preview') and key.startswith(('rebalance_', 'planning_impact')):
        return True
    return key in {'planning_calculate', 'rebalance_calculate', 'planning_invest_calculate', 'rebalance_category_calculate', 'strategic_invest_category'} or key.startswith('strategic_crumb_') or key.endswith(('_refresh', '_risk_calculate'))


def tab(name, subkey=None, subview=None):
    return lambda key, state: state.get('main_tabs', 'Overview') == name and (
        subkey is None or state.get(subkey, 'Plan' if subkey == 'rebalance_tabs' else 'Positions') == subview)


def planning_mounted(key, state):
    if state.get('main_tabs') != 'Rebalance':
        return False
    view = state.get('rebalance_tabs', 'Plan')
    if key == 'rebalance_tabs':
        return True
    return view == 'Plan'


@dataclass(frozen=True)
class FeatureState:
    owner: str
    owned: Keys
    inputs: Keys = field(default_factory=Keys)
    mounted: Callable = lambda key, state: False
    workspace: bool = True
    currency: Keys = field(default_factory=Keys)
    tour: Keys = field(default_factory=Keys)
    tour_objects: Keys = field(default_factory=Keys)


def analytics_mounted(key, state):
    if '_positions_' not in key:
        return tab('Overview')(key, state) and state.get('strategic_view') == 'Analytics'
    prefix, control = key.split('_positions_', 1)
    view = state.get(prefix + '_positions_view', 'Holdings')
    mounted = tab('Positions', 'positions_workflow', 'Positions')(key, state)
    if control.startswith('columns_'):
        return mounted and view == control.removeprefix('columns_')
    return mounted and (control not in {'benchmark', 'years'} or view == 'Risk')


def monitoring_mounted(key, state):
    return state.get('main_tabs') == 'Monitoring' and (
        not key.startswith('monitoring_browse_') or state.get('monitoring_view', 'Browse') == 'Browse')


def targets_mounted(key, state):
    if not tab('Rebalance', 'rebalance_tabs', 'Targets')(key, state):
        return False
    if key in {'targets_structure_open', 'targets_allocation_scope'}:
        return True
    if not state.get('targets_structure_open'):
        return False
    task = state.get('targets_manage_task', 'Edit categories')
    if key.startswith('targets_create_category_'):
        return task == 'Edit categories'
    if key.startswith('targets_category_mode_'):
        return task == 'Allocation method'
    if key.startswith(('bulk_bucket_positions_', 'targets_positions_')):
        return task == 'Move positions'
    return True


def exposure_mounted(key, state):
    if not tab('Exposure')(key, state):
        return False
    assets = state.get('exposure_view', 'Assets') == 'Assets'
    if key == 'exposure_companies_only':
        return assets
    if key == 'exposure_stock_excluded':
        return assets and state.get('exposure_companies_only', False)
    if key in {'exposure_market_basis', 'exposure_measure'} and assets and state.get('exposure_companies_only'):
        return False
    if key == 'exposure_show_price_details':
        return state.get('exposure_sources_open', False)
    return True


def accounts_mounted(key, state):
    if '_journal_' not in key or not tab('Futures')(key, state):
        return False
    base, field = key.split('journal_', 1)
    if state.get(base+'view', 'Positions & transactions') != 'Positions & transactions':
        return False
    if field == 'panel':
        return True
    if not state.get(base+'journal_panel', False):
        return False
    selected = state.get(base+'journal_selected', '')
    if field in {'accounts', 'positions', 'actions', 'since', 'until'}:
        return not selected
    if field.startswith('edit_'):
        prefix = 'edit_'+selected+'_'
        return field.startswith(prefix) and (field == prefix+'action' or
            state.get(base+'journal_'+prefix+'action') == 'Correct entry')
    return True


# Each declaration owns all its transitions. New widget keys belong beside their
# feature here, rather than in separate navigation/workspace/currency/tour lists.
MONITORING_INPUTS = Keys(names=('monitoring_view', 'monitoring_selected'),
            predicate=lambda key: key.startswith(('monitoring_browse_', 'monitoring_account_', 'monitoring_edit_', 'monitoring_chart_')) and not key.endswith(('_save', '_refresh')))


# Transaction commands are button triggers. Restoring even their inactive False
# value prevents Streamlit from mounting the button when the history reopens.
_HISTORY_COMMANDS = {
    'buy', 'sell', 'import_pdf', 'add', 'review_buy', 'review_sell', 'review_list', 'replace',
    'replace_review', 'replace_keep', 'fix_review', 'fix_keep',
    'back', 'back_review', 'advanced', 'review_start', 'keep', 'keep_pending', 'remove_pending', 'legacy_copy',
    'review', 'review_record_removal', 'choose', 'preview_selection', 'new_cancel',
}


def history_input(key):
    if not key.startswith('personal_history_'):
        return False
    field = key.removeprefix('personal_history_').partition('_')[2]
    return field not in _HISTORY_COMMANDS and not field.endswith('_cancel') and not any(
        token in field for token in ('save', 'reviewed', 'evidence', 'lots_', 'fetch', 'coverage'))


FEATURES = (
    FeatureState('taxes', Keys(prefixes=('tax_',)),
        inputs=Keys(names=('tax_year', 'tax_include_other', 'tax_allowance', 'tax_church'),
                    prefixes=('tax_accounts_', 'tax_funds_', 'tax_review_selected_')),
        mounted=tab('Taxes'), tour=Keys(prefixes=('tax_',))),
    FeatureState('personal history', Keys(prefixes=('personal_history_',)),
        inputs=Keys(predicate=history_input),
        mounted=lambda key, state: state.get('position_edit_dialog', False) or (state.get('main_tabs') == 'Overview'
            and state.get('strategic_view') == 'Performance' and not state.get('strategic_historical_open')),
        currency=Keys(prefixes=('personal_history_',)),
        tour=Keys(predicate=lambda key: key.startswith('personal_history_') and key.endswith('_period'))),
    FeatureState('monitoring', Keys(prefixes=('monitoring_',)),
        inputs=MONITORING_INPUTS,
        mounted=monitoring_mounted,
        tour=MONITORING_INPUTS,
        tour_objects=Keys(names=('monitoring_presented', 'monitoring_editing'))),
    FeatureState('updates', Keys(prefixes=('updates_',)), workspace=False),
    FeatureState('notifications', Keys(names=('notification_seen',)), workspace=False),
    FeatureState('overview', Keys(prefixes=('strategic_',)),
        inputs=Keys(names=('strategic_category', 'strategic_view', 'strategic_performance_measure', 'strategic_allocation_measure')),
        mounted=lambda key, state: tab('Overview')(key, state) and not state.get('strategic_historical_open'),
        tour=Keys(prefixes=('strategic_',))),
    FeatureState('exposure', Keys(prefixes=('exposure_', 'filter_', 'label_compare_', 'allocation_group_')),
        inputs=Keys(names=('exposure_measure', 'exposure_market_basis', 'exposure_market_scope', 'exposure_market_view',
            'exposure_market_taxonomy', 'exposure_market_depth', 'exposure_scope', 'exposure_search', 'exposure_view',
            'exposure_group', 'exposure_show_chart', 'exposure_sources_open', 'exposure_stock_open', 'exposure_merges_open',
            'exposure_provenance_open', 'exposure_company_open', 'exposure_show_price_details', 'exposure_companies_only', 'exposure_stock_excluded'),
            prefixes=('filter_', 'label_compare_', 'allocation_group_', 'exposure_control_', 'exposure_root_')),
        mounted=exposure_mounted, tour=Keys(prefixes=('exposure_', 'filter_', 'label_compare_', 'allocation_group_'))),
    FeatureState('planning', Keys(prefixes=('rebalance_', 'planning_'), names=('ignore_empty_positions', 'portfolio_contribution_result')),
        inputs=Keys(prefixes=('rebalance_', 'planning_'), names=('ignore_empty_positions',)),
        mounted=planning_mounted,
        currency=Keys(names=('planning_amount', 'planning_minimum', 'planning_minimum_error', 'planning_replace_funding', 'rebalance_cash', 'rebalance_minimum_purchase',
                            'planning_invest_amount', 'planning_invest_request', 'rebalance_category_minimum',
                            'rebalance_result', 'portfolio_contribution_result', 'planning_actual_preview', 'planning_exposure_preview'),
                      prefixes=('planning_applied_options_', 'planning_options_need_funding_', 'planning_futures_')),
        tour=Keys(prefixes=('rebalance_', 'planning_'), names=('ignore_empty_positions',)),
        tour_objects=Keys(names=('portfolio_contribution_result', 'planning_actual_preview', 'planning_exposure_preview'),
                         predicate=lambda key: key.startswith(('planning_level_', 'planning_invest_level_'))
                         and key.endswith(('_result', '_issues', '_edits', '_skip_history')))),
    FeatureState('targets', Keys(prefixes=('targets_', 'bulk_bucket_')),
        inputs=Keys(names=('targets_allocation_scope','targets_structure_open','targets_manage_task'), prefixes=('bulk_bucket_positions_', 'targets_category_mode_', 'targets_create_category_'), predicate=lambda key: key.startswith('targets_') and key.endswith('_filter')),
        mounted=targets_mounted,
        tour=Keys(names=('targets_allocation_scope',), prefixes=('bulk_bucket_positions_',), predicate=lambda key: key.startswith('targets_') and key.endswith('_filter')),
        tour_objects=Keys(names=('targets_drafts',))),
    FeatureState('position editor', Keys(prefixes=('position_edit_', 'position_draft'), names=('position_saved_notice',)),
        inputs=Keys(prefixes=('position_edit_fields_', 'position_edit_history_')),
        mounted=lambda key, state: state.get('position_edit_dialog', False),
        currency=Keys(prefixes=('position_edit_', 'position_draft')),
        tour_objects=Keys(names=('position_draft', 'position_draft_origin', 'position_edit_action', 'position_edit_selected', 'position_edit_context', 'position_edit_revision')),
        tour=Keys(prefixes=('position_edit_fields_', 'position_edit_history_'))),
    FeatureState('position history preferences', Keys(names=('position_history_preferences',)),
        tour_objects=Keys(names=('position_history_preferences',))),
    FeatureState('position dialog host', Keys(names=('position_dialog_host_ready',))),
    FeatureState('positions', Keys(prefixes=('positions_',)), inputs=Keys(names=('positions_workflow', 'positions_history_only_issues')),
        mounted=tab('Positions'), tour=Keys(names=('positions_workflow',))),
    FeatureState('balance review', Keys(names=('balance_pending_review',)), currency=Keys(names=('balance_pending_review',))),
    FeatureState('balances', Keys(prefixes=('balance_buy_in_mode_',)),
        inputs=Keys(prefixes=('balance_buy_in_mode_',)), mounted=tab('Positions'), workspace=False,
        tour=Keys(prefixes=('balance_buy_in_mode_',))),
    FeatureState('analytics', Keys(prefixes=('analytics_',)), workspace=False,
        inputs=Keys(predicate=lambda key: key.endswith(('_view', '_benchmark', '_years', '_accounts')) or '_columns_' in key),
        mounted=analytics_mounted, tour=Keys(prefixes=('analytics_',))),
    FeatureState('actual accounts', Keys(prefixes=('accounts_', 'margin_')),
        inputs=Keys(prefixes=('accounts_input_',), predicate=lambda key: '_journal_' in key and key.endswith(
            ('accounts', 'positions', 'actions', 'since', 'until', 'panel', 'selected', 'action', 'date', 'note',
             'position', 'account', 'currency', 'destination', 'quantity', 'price', 'amount'))),
        mounted=accounts_mounted,
        currency=Keys(prefixes=('accounts_',))),
    FeatureState('leveraged funds', Keys(prefixes=('leveraged_funds_',))),
    FeatureState('generalized studies', Keys(prefixes=('general_study_', 'generalized_', 'study_')),
        currency=Keys(prefixes=('general_study_', 'generalized_', 'study_'))),
    FeatureState('futures', Keys(prefixes=('futures_', 'future_', 'leverage_', 'funding_')),
        inputs=Keys(prefixes=('futures_input_',))),
    FeatureState('currency', Keys(prefixes=('currency_',)), currency=Keys(prefixes=('currency_estimate_',))),
    FeatureState('onboarding', Keys(prefixes=('onboarding_',)), tour=Keys(prefixes=('onboarding_',))),
    FeatureState('imports', Keys(prefixes=('import_',)),
        mounted=tab('Positions', 'positions_workflow', 'Import')),
    FeatureState('fund setup', Keys(prefixes=('etf_setup_',))),
    FeatureState('editors', Keys(names=('view_editor_drafts', 'view_editor_bases')),
        tour_objects=Keys(names=('view_editor_drafts', 'view_editor_bases'))),
    FeatureState('workspace', Keys(names=('main_tabs', 'main_tab_navigation', 'portfolio_save_notice', 'app_menu_dialog', 'empty_overview_add_requested', 'parsed_inputs', 'show_sold_positions', 'hide_empty_positions', 'view_unmounted_inputs')),
        inputs=Keys(names=('main_tabs',)), mounted=lambda key, state: True,
        tour_objects=Keys(names=('main_tabs', 'main_tab_navigation', 'show_sold_positions', 'hide_empty_positions'))),
    FeatureState('view preferences', Keys(prefixes=('depth_', 'geography_', 'etf_lookthrough_', 'etf_excluded_'),
        names=('display_tickers', 'active_portfolio', 'portfolio_workspace_context')), workspace=False,
        inputs=Keys(prefixes=('depth_',), names=('display_tickers', 'geography_level', 'geography_detail')), mounted=tab('Exposure'),
        tour=Keys(prefixes=('depth_', 'geography_', 'etf_lookthrough_', 'etf_excluded_')),
        tour_objects=Keys(names=('display_tickers', 'active_portfolio', 'portfolio_workspace_context'))),
)


def policy_for(key):
    return next((feature for feature in FEATURES if feature.owned.matches(key)), None)


def retained_inputs(state, *, returning=()):
    """Keys safe to reassign before rendering to survive Streamlit unmounts."""
    # Currency review returns before the navigation tabs or any view can mount.
    views_hidden = bool(state.get('currency_change_requested'))
    for key in list(state):
        policy = policy_for(key)
        safe_input = scalar(state[key]) or isinstance(state[key], date)
        # Import adapters register ordinary review controls separately from
        # uploads/editor patches. Re-emit those inputs once on a view remount,
        # even when a delayed navigation request retained their backend values.
        review_input = policy and policy.owner == 'imports' and key in state.get('import_controls', {})
        if policy and not trigger(key) and (policy.inputs.matches(key) or review_input) and safe_input and (views_hidden or key in returning or not policy.mounted(key, state)):
            yield key


def transition(state, event):
    if event not in {'workspace', 'currency', 'tour'}:
        raise ValueError('Unknown session transition')
    for key in list(state):
        policy = policy_for(key)
        if policy is None:
            continue
        clear = policy.workspace if event == 'workspace' else policy.currency.matches(key) if event == 'currency' else (
            policy.workspace or policy.tour.matches(key) or policy.tour_objects.matches(key))
        if clear:
            del state[key]
    if event == 'currency':
        for bucket in ('view_editor_drafts', 'view_editor_bases'):
            drafts = state.get(bucket, {})
            for key in list(drafts):
                if key.startswith('balance_'):
                    del drafts[key]


def capture_tour(state):
    result = {}
    for key in state:
        policy = policy_for(key)
        if policy and not trigger(key) and (policy.tour_objects.matches(key) or
                policy.tour.matches(key) and scalar(state[key])):
            result[key] = deepcopy(state[key])
    return result
