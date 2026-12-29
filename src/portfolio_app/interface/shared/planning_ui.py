"""Common planning controls; saved targets are never changed here."""
from portfolio_app.interface.shared.language import format_message, tr
from html import escape

import streamlit as st

from portfolio_app.portfolio.allocation import analysis_targets, ignore_empty_by_bucket, target_plan_positions
from portfolio_app.portfolio.rebalancing import fixed_cash, ignore_empty_positions, PlanMessage, RebalanceError, TargetSplitError


def planning_inputs(positions):
    """Fingerprint financial inputs and displayed labels, excluding quote-age clocks."""
    fields = ['position_id', 'id', 'name', 'short_name', 'ticker', 'account', 'portfolio', 'shares', 'fixed_cash',
              'instrument_type', 'current_value_reporting', 'target_allocation', 'bucket_id', 'within_bucket_target']
    return positions.filter(items=fields).to_json(double_precision=15)


def minimum_purchase_input(directory, *, step=.01):
    from portfolio_app.interface.shared.currency_display import money_label, reporting_currency
    from portfolio_app.portfolio.holdings import DataError
    from portfolio_app.interface.shared.input_cache import cached_input, file_stamp
    from portfolio_app.workspace.display_preferences import FILE, load_preferences, save_minimum_purchase

    key = 'planning_minimum'
    currency = reporting_currency()
    initial = 25.
    read_error = None
    if directory is not None:
        try:
            preferences = cached_input('planning_preferences', file_stamp(directory / FILE),
                                       lambda: load_preferences(directory), immutable=True)
            initial = preferences.minimum_purchases.get(currency, initial)
        except (DataError, OSError) as exc:
            read_error = str(exc)

    def remember():
        try:
            save_minimum_purchase(directory, currency, st.session_state[key])
            st.session_state.pop('planning_minimum_error', None)
        except (DataError, OSError) as exc:
            st.session_state['planning_minimum_error'] = str(exc)

    if error := read_error or st.session_state.get('planning_minimum_error'):
        st.warning(format_message('Minimum purchase preference unavailable. {error}', error=tr(error)))

    return st.number_input(money_label(tr('Minimum purchase')), min_value=.01, value=initial, step=step, required=True,
                           key=key, on_change=remember if directory is not None else None,
                           help=tr('Smallest suggested purchase. Remembered for this portfolio and currency.'))


def plan_activity(label):
    return f'<div class="plan-progress" role="status">{escape(label)}</div>'


def contribution_submit(root, key, *, current=False, disabled=False, auto_request=False, help_text=None, status=None):
    calculating = tr('Calculating plan…')
    ready = f'<span class="plan-progress" data-plan-ready hidden role="status">{escape(calculating)}</span>'
    with st.container(horizontal=True, vertical_alignment='center', key='contribution_submit'):
        clicked = st.button(tr('Update plan') if current else tr('Calculate plan'), type='primary', key=key,
                            help=help_text or planning_help(), disabled=disabled, on_click=st.session_state.update,
                            args=({'planning_requested_scope': root},))
        # Callbacks also survive a full rerun to refresh changed valuation inputs.
        queued = st.session_state.pop('planning_requested_scope', None) == root
        requested = not disabled and (clicked or queued or auto_request)
        progress = st.empty()
        progress.html(plan_activity(calculating) if requested else ready)
        if status:
            st.caption(status[0], help=status[1])
    return requested, lambda: progress.html(ready)


def plan_message(value):
    """Translate a planner diagnostic while preserving user names and numerical inputs."""
    if isinstance(value, (RebalanceError, PlanMessage)):
        if value.values:
            fields = {key: plan_message(arg) if isinstance(arg, PlanMessage) else arg
                      for key, arg in value.values.items()}
            return format_message(value.template, **fields)
        return tr(value.template)
    return tr(str(value))


def open_category_targets(scope, *, settings=False):
    st.session_state.update(main_tabs='Rebalance', rebalance_tabs='Targets', exposure_target_mode='Category targets',
                            targets_allocation_scope=scope, targets_structure_open=False, targets_settings_open=settings)


def priority_action(issue):
    from portfolio_app.portfolio.category_rebalancing import MISSING_PRIORITY
    template = getattr(issue, 'template', None)
    if template == MISSING_PRIORITY['buy']:
        return tr('Set buy priority')
    if template == MISSING_PRIORITY['sell']:
        return tr('Set sell priority')


def priority_shortcut(issue, key):
    label = priority_action(issue)
    if not label or not (scope := issue.values.get('scope')):
        return
    # The same group can have separate buy and sell notices.
    button_key = f'targets_priority_link_{key}_{issue.template}_{scope}'
    if st.button(label, key=button_key, on_click=open_category_targets, args=(scope,)):
        st.rerun()


def show_plan_error(error, allocation, *, informational=False, budget_key=None):
    message = st.info if informational else st.error
    if isinstance(error, TargetSplitError) and error.scope is not None:
        from portfolio_app.interface.shared.planning_labels import planning_category_labels
        label = planning_category_labels(allocation)[error.scope] if error.scope else tr('Portfolio')
        message(f'{label} · {plan_message(error)}')
        if budget_key:
            st.button(tr('Allocate a category budget'), on_click=st.session_state.update, kwargs={budget_key: True})
        st.button(tr('Review targets'), on_click=open_category_targets, args=(error.scope,))
    else:
        message(plan_message(error))
        priority_shortcut(error, 'planning_error')


def plan_preview(key, signature, requested, calculate):
    """Retain a calculated preview while its evidence and inputs still match."""
    saved = st.session_state.get(key)
    if requested:
        st.session_state.pop(key, None)
        plan = calculate()
        st.session_state[key] = (signature, plan)
        return plan
    if saved is not None:
        if saved[0] == signature:
            return saved[1]
        del st.session_state[key]
    return None


def planning_positions(valued, allocation=None, *, purchase_ids=None):
    redistribute = st.toggle(tr('Exclude empty positions and redistribute targets'), key='ignore_empty_positions',
                             help=tr('Temporarily redistribute targets among held positions within each category. Saved targets stay unchanged.'))
    return positions_for_options(valued, allocation, purchase_ids=purchase_ids, redistribute=redistribute)


def positions_for_options(valued, allocation, *, purchase_ids, redistribute):
    valued = target_plan_positions(valued, allocation)
    if not redistribute:
        return valued
    if purchase_ids is not None:
        from portfolio_app.portfolio.category_rebalancing import covered_members
        covered = covered_members(valued, purchase_ids)
        if not covered.all():
            import pandas as pd
            kept = ignore_empty_by_bucket(valued.loc[covered], allocation)
            return analysis_targets(pd.concat([kept, valued.loc[~covered]]), allocation)
    return analysis_targets(ignore_empty_by_bucket(valued, allocation), allocation) if allocation else ignore_empty_positions(valued)


def cash_plan_summary(positions, *, portfolio_value=None):
    fixed = fixed_cash(positions)
    if not fixed.any():
        return False
    from portfolio_app.interface.shared.currency_display import money
    values = positions.loc[fixed, 'current_value_reporting']
    balance = values.sum(skipna=False)
    amount = money(balance, missing=tr('Unknown'))
    st.metric(tr('Cash held in accounts'), amount, help=tr('Fixed balance in this plan.'))
    if values.notna().all() and portfolio_value is not None and portfolio_value > 0:
        st.caption(format_message('{balance:.1%} of portfolio', balance=balance / portfolio_value))
    return fixed.all()


def restriction_summary(*, no_new, caps, selected=None, maximum=None, redistribute=None):
    parts = []
    if redistribute is None:
        redistribute = st.session_state.get('ignore_empty_positions')
    if redistribute:
        parts.append(tr('Empty positions excluded · targets redistributed'))
    if no_new:
        parts.append(tr('Existing positions only'))
    if selected is not None:
        parts.append(format_message('{count} positions selected', count=selected))
    if maximum is not None:
        parts.append(format_message('Up to {count} trades', count=maximum))
    if caps:
        parts.append(format_message('{count} allocation caps', count=len(caps)))
    if parts:
        st.caption(' · '.join(parts))


def planning_help():
    return tr('Read-only estimate using fractional quantities. Excludes fees, taxes, spreads and lot-size rules.')
