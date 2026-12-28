"""Plan-only changes to proposed collateral additions."""
from dataclasses import dataclass

import streamlit as st

from portfolio_app.derivatives.strategy_cash import cents
from portfolio_app.derivatives.strategy_planning import Plan
from portfolio_app.interface.shared.language import localized_dialog, tr
from portfolio_app.interface.shared.money import format_money
from portfolio_app.interface.shared.planning_ui import plan_message
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.level_planning import LevelDraft


@dataclass(frozen=True)
class _Skipped:
    strategy: str
    plan: Plan
    purchases: dict
    protected: LevelDraft | None


def _signature(scope, plan):
    return scope, tuple(plan.additions.items())


def collateral_rows(pools, plan, proposed, undo):
    for pool in pools:
        ident = pool.reserve.id
        if not proposed[ident]:
            continue
        value = plan.additions[ident]
        actions = {'edit': tr('Edit collateral')}
        note = tr('Collateral')
        if value:
            actions['skip'] = tr('Skip and redistribute')
        if value != proposed[ident]:
            note += ' · ' + (tr('Custom') if value else tr('Skipped'))
            actions['undo'] = tr('Undo') if undo == ident else tr('Restore proposed amount')
        yield dict(id=ident, name=pool.name, note=note, cents=value, actions=actions)


@localized_dialog('Edit collateral')
def _editor(name, proposed, available, held, level, unit, key, signature, ident):
    st.subheader(name)
    minimum = max(0, max(level.minimum, level.margin) - level.usable)
    st.caption(tr('Proposed')+' · '+format_money(proposed/100, unit)+'   |   '+
               tr('To minimum')+' · '+format_money(minimum/100, unit),
               help=tr('The minimum includes the initial margin requirement.'))
    value = cents(st.number_input(tr('Collateral contribution')+f' ({unit})', min_value=0.,
                                  max_value=(available-held)/100, key=key+'_collateral_amount', step=.01))
    st.caption(tr('Purchase budget')+' · '+format_money((available-value)/100, unit),
               help=tr('Changing collateral recalculates purchase amounts. Skipped investments and cash set aside stay protected.'))
    if value < minimum:
        st.warning(tr('Below initial margin') if value + level.usable < level.margin
                   else tr('Below minimum collateral'))
    with st.container(horizontal=True):
        if st.button(tr('Apply'), type='primary', key=key+'_collateral_apply'):
            st.session_state[key+'_top_up'] = signature, ident, value
            st.rerun()
        if st.button(tr('Cancel'), key=key+'_collateral_cancel'):
            st.rerun()


def review_collateral(base, pools, unit, scope, key, engine, trigger, event):
    """Keep edits on the same allocation only. A skip can restore its exact prior split."""
    state = st.session_state
    previous, plan, skipped, protected = state.get(key+'_funding', (None, base, None, None))
    if previous != scope:
        plan, skipped, protected = base, None, None
        state.pop(key+'_funding', None)
    signature = _signature(scope, plan)
    result = state.get(key+'_result')
    draft = result[1] if result and result[0] == signature else plan.purchases.draft
    undo = skipped.strategy if skipped and draft == plan.purchases.draft else None
    # A fully funded top-up can temporarily leave no purchase editor to hold exclusions.
    draft = draft or protected
    submission = state.pop(key+'_top_up', None)
    if submission:
        reviewed, ident, value = submission
        action = 'apply_collateral'
    elif event and event[0] in ('edit_collateral', 'skip_collateral', 'undo_collateral'):
        action, ident = event
        event = None
        reviewed = state.get(key+'_funding_context')
        value = 0 if action == 'skip_collateral' else base.additions.get(ident, 0)
    else:
        state[key+'_funding_context'] = signature
        return plan, signature, event, undo

    if reviewed != signature or not base.additions.get(ident):
        st.warning(tr('The plan changed. Calculate it again.'))
    elif action == 'edit_collateral':
        pool = next(p for p in pools if p.reserve.id == ident)
        free = sum(plan.purchases.amounts.values()) + plan.remainder
        held = sum(draft.held_cash.values()) if draft else 0
        state[key+'_collateral_amount'] = plan.additions[ident]/100
        _editor(pool.name, base.additions[ident], plan.additions[ident]+free, held, plan.levels[ident],
                unit, key, signature, ident)
    elif action == 'undo_collateral' and undo == ident:
        plan = skipped.plan
        protected = skipped.protected
        for suffix, old in skipped.purchases.items():
            state[key+suffix] = old
        skipped = None
    elif value != plan.additions[ident]:
        changes = {**plan.additions, ident: value}
        overrides = {k: v for k, v in changes.items() if v != base.additions[k]}
        try:
            planner = engine()
            planner.trigger = trigger
            updated = planner.with_collateral(base, overrides, draft=draft)
        except DataError as error:
            st.warning(plan_message(error))
        else:
            skipped = None
            if action == 'skip_collateral':
                snapshot = {suffix: state.get(key+suffix) for suffix in ('_result', '_issues', '_skip_history')
                            if key+suffix in state}
                skipped = _Skipped(ident, plan, snapshot, protected)
            protected = draft if updated.purchases.draft is None else None
            plan = updated
            state.pop(key+'_result', None)
    state[key+'_funding'] = scope, plan, skipped, protected
    signature = _signature(scope, plan)
    state[key+'_funding_context'] = signature
    return plan, signature, event, skipped.strategy if skipped else None
