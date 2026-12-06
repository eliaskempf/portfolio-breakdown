"""Common planning controls; saved targets are never changed here."""
from html import escape

import streamlit as st

from portfolio_app.portfolio.allocation import analysis_targets, ignore_empty_by_bucket, target_plan_positions
from portfolio_app.portfolio.rebalancing import fixed_cash, ignore_empty_positions, TargetSplitError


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
        st.warning(f'Minimum purchase preference unavailable. {error}')

    return st.number_input(money_label('Minimum purchase'), min_value=.01, value=initial, step=step, required=True,
                           key=key, on_change=remember if directory is not None else None,
                           help='Smallest suggested purchase. Remembered for this portfolio and currency.')


def plan_activity(label):
    return f'<div class="plan-progress" role="status">{escape(label)}</div>'


def contribution_submit(root, key, *, current=False, disabled=False, auto_request=False):
    ready = '<span class="plan-progress" data-plan-ready hidden role="status">Calculating plan…</span>'
    with st.container(horizontal=True, vertical_alignment='center', key='contribution_submit'):
        clicked = st.button('Update plan' if current else 'Calculate plan', type='primary', key=key,
                            help=PLANNING_HELP, disabled=disabled, on_click=st.session_state.update,
                            args=({'planning_requested_scope': root},))
        # Callbacks also survive a full rerun to refresh changed valuation inputs.
        queued = st.session_state.pop('planning_requested_scope', None) == root
        requested = not disabled and (clicked or queued or auto_request)
        progress = st.empty()
        progress.html(plan_activity('Calculating plan…') if requested else ready)
    return requested, lambda: progress.html(ready)


def show_plan_error(error, allocation, *, informational=False, budget_key=None):
    message = st.info if informational else st.error
    if isinstance(error, TargetSplitError) and error.scope is not None:
        from portfolio_app.portfolio.strategic import category_labels
        label = category_labels(allocation)[error.scope] if error.scope else 'Portfolio'
        message(f'{label} · {error}')
        if budget_key:
            st.button('Allocate a category budget', on_click=st.session_state.update, kwargs={budget_key: True})
        st.button('Review targets', on_click=st.session_state.update, kwargs={
            'main_tabs': 'Rebalance', 'rebalance_tabs': 'Targets', 'exposure_target_mode': 'Category targets',
            'targets_allocation_scope': error.scope})
    else:
        message(str(error))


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
    redistribute = st.toggle('Exclude empty positions and redistribute targets', key='ignore_empty_positions',
                             help='Temporarily redistribute targets among held positions within each category. Saved targets stay unchanged.')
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
    amount = money(balance, missing='Unknown')
    st.metric('Cash held in accounts', amount, help='Fixed balance in this plan.')
    if values.notna().all() and portfolio_value is not None and portfolio_value > 0:
        st.caption(f'{balance / portfolio_value:.1%} of portfolio')
    return fixed.all()


def restriction_summary(*, no_new, caps, selected=None, maximum=None, redistribute=None):
    parts = []
    if redistribute is None:
        redistribute = st.session_state.get('ignore_empty_positions')
    if redistribute:
        parts.append('Empty positions excluded · targets redistributed')
    if no_new:
        parts.append('Existing positions only')
    if selected is not None:
        parts.append(f'{selected} positions selected')
    if maximum is not None:
        parts.append(f'Up to {maximum} trades')
    if caps:
        parts.append(f'{len(caps)} allocation caps')
    if parts:
        st.caption(' · '.join(parts))


PLANNING_HELP = 'Read-only estimate using fractional quantities. Excludes fees, taxes, spreads and lot-size rules.'
