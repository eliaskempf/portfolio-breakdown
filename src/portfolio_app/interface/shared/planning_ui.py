"""Common planning controls; saved targets are never changed here."""
from portfolio_app.interface.shared.language import format_message, tr
import streamlit as st

from portfolio_app.portfolio.allocation import analysis_targets, ignore_empty_by_bucket
from portfolio_app.portfolio.rebalancing import fixed_cash, ignore_empty_positions, TargetSplitError


def show_plan_error(error, allocation, *, informational=False):
    message = st.info if informational else st.error
    if isinstance(error, TargetSplitError) and error.scope is not None:
        from portfolio_app.portfolio.strategic import category_labels
        label = category_labels(allocation)[error.scope] if error.scope else 'Portfolio'
        message(f'{label} · {error}')
        st.button(tr('Review targets'), on_click=st.session_state.update, kwargs={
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


def planning_positions(valued, allocation=None):
    redistribute = st.toggle(tr('Exclude empty positions and redistribute targets'), key='ignore_empty_positions',
                             help=tr('Temporarily redistribute targets among held positions within each category. Saved targets stay unchanged.'))
    if not redistribute:
        return valued
    return analysis_targets(ignore_empty_by_bucket(valued, allocation), allocation) if allocation else ignore_empty_positions(valued)


def cash_plan_summary(positions, *, portfolio_value=None):
    fixed = fixed_cash(positions)
    if not fixed.any():
        return False
    from portfolio_app.interface.shared.currency_display import money
    values = positions.loc[fixed, 'current_value_reporting']
    balance = values.sum(skipna=False)
    amount = money(balance, missing=tr('Unknown'))
    summary = tr('Held at current balances in this plan')
    if values.notna().all() and portfolio_value is not None and portfolio_value > 0:
        summary += ' · ' + format_message('{balance:.1%} of portfolio', balance=balance / portfolio_value)
    st.metric(tr('Cash held in accounts'), amount)
    st.caption(summary)
    return fixed.all()


def restriction_summary(*, no_new, caps, selected=None, maximum=None):
    parts = []
    if st.session_state.get('ignore_empty_positions'):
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
    return tr('Read-only preview; no orders are placed and saved holdings stay unchanged. '
              'Plans allow fractional quantities and exclude fees, taxes, spreads and lot-size rules. '
              'Overview and Exposure filters do not affect the planning scope.')
