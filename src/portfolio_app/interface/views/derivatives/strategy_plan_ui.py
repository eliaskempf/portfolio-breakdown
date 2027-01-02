"""Read-only combined previews. Accepting persists only product quantities."""
from dataclasses import replace
from datetime import date
from functools import cache
from hashlib import sha256

import streamlit as st

from portfolio_app.derivatives.planning_contracts import bind_recorded
from portfolio_app.derivatives.strategy_cash import cents, snapshot, strategy_members
from portfolio_app.interface.views.derivatives.planning_listing_ui import planning_data
from portfolio_app.derivatives.strategy_planning import Planner
from portfolio_app.derivatives.strategy_policy import load_policy, save_policy
from portfolio_app.exposure.exposure_targets import load_exposure_targets
from portfolio_app.interface.shared.language import format_message, tr
from portfolio_app.interface.views.derivatives.collateral_edit_ui import collateral_rows, review_collateral
from portfolio_app.interface.views.derivatives.strategy_review_ui import (
    allocation_choices, contracts, dynamic_trades, excluded_allocation, funding_notes, impact_dialog, release_summary, review,
)
from portfolio_app.interface.shared.money import format_money
from portfolio_app.interface.shared.planning_ui import contribution_submit, plan_message, plan_preview, planning_inputs
from portfolio_app.interface.shared.input_cache import cached_input
from portfolio_app.interface.views.portfolio.level_plan_ui import (
    apply_split_submission, level_actions, level_breakdown, render_contribution_table,
)
from portfolio_app.ledger.bank_accounts import bank_position_ids
from portfolio_app.portfolio.actual_portfolio import capital_plan_positions
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.reserve_planning import Ordinary, missing_targets, ordinary_allocation
from portfolio_app.workspace.storage import revision


def _review_scope(key, evidence, comparison):
    plans = comparison.recommendation, comparison.fewest_trades, comparison.lowest_collateral
    identity = (evidence, comparison.saved.quantities, tuple(p.quantities if p else None for p in plans))
    return key + sha256(repr(identity).encode()).hexdigest()[:16] + '_'


def _review_purchases(active, ordinary, engine, trigger, split_key, split_signature, requested, event, submission):
    """Retain the funded split, including unresolved budgets, for just this allocation."""
    draft = active.purchases.draft
    if draft is None:
        return active, None, None, False
    planner = cached_input('futures_purchase_planner', split_signature,
                           lambda: ordinary().level_planner(draft.cents, active.equity), immutable=True)
    previous = st.session_state.get(split_key+'_result')
    if not previous or previous[0] != split_signature or (requested and previous[1] == planner.empty):
        st.session_state[split_key+'_result'] = (split_signature, draft)
        st.session_state[split_key+'_issues'] = active.purchases.problems
        st.session_state.pop(split_key+'_skip_history', None)
        st.session_state.pop(split_key+'_edit_error', None)
        event = None
    else:
        draft = previous[1]
    if submission and submission[0] != split_signature:
        st.warning(tr('Portfolio inputs changed. Reopen the split to review the updated plan.'))
        submission = None
    draft, event = apply_split_submission(planner, draft, split_signature, split_key, event, submission)
    editing = draft != active.purchases.draft
    if editing:
        def reprice():
            reviewed = engine()
            reviewed.trigger = trigger
            return reviewed.with_purchase_draft(active, draft, st.session_state[split_key+'_issues'])
        active = cached_input('futures_purchase_preview', (split_signature, draft), reprice, immutable=True)
    return active, planner, event, editing


def _render(directory, journal, state, allocation, valued, result, signature, policy, rev, journal_revision, display):
    from portfolio_app.interface.views.portfolio.scoped_ui import _purchase_options
    key = 'planning_futures_'+sha256(str(directory).encode()).hexdigest()[:12]+'_'
    targets, target_revision = load_exposure_targets(directory, allocation)
    day = date.today().isoformat()
    policy = bind_recorded(policy, strategy_members(journal), state)
    listings = planning_data(policy, day)
    if listings is None:
        return
    pools, accounts = snapshot(journal, state, valued, policy, day, listings=listings)
    unit = policy.currency
    for pool in pools:
        for leg in pool.legs:
            if leg.unavailable:
                st.warning(leg.name+' · '+tr('Excluded from this plan')+' · '+tr(leg.unavailable))
    from portfolio_app.derivatives.futures_valuation import summarize_freshness
    label, detail, qualified = summarize_freshness(valued)
    left, right = st.columns([3, 1], vertical_alignment='bottom')
    amount = cents(left.number_input(tr('Contribution')+f' ({unit})', min_value=0., value=500., step=50., key=key+'amount'))
    banks = {i: a for i, a in bank_position_ids(journal).items() if a.denomination == unit}
    labels = {'': tr('Outside contribution'), **{i: a.name for i, a in banks.items()}}
    source = st.selectbox(tr('Funding source'), list(labels), format_func=labels.get, key=key+'source') if banks else ''
    rows = capital_plan_positions(valued)
    saved_tree = allocation
    allocation, inferred = ordinary_allocation(saved_tree, rows)
    options = dict(eligible_ids=())
    if not rows.empty and allocation and allocation.buckets:
        with right.popover(tr('Trade rules'), width='stretch'):
            rows, draft = _purchase_options(rows, allocation, False, tuple(rows.position_id), directory, key)
            options = dict(draft.solver, relative=draft.relative, max_trades=draft.max_trades)
    elif not rows.empty:
        st.caption(tr('Save category targets to include ordinary purchases.'))
    if allocation and allocation.buckets:
        from portfolio_app.interface.shared.planning_labels import planning_category_labels
        from portfolio_app.interface.views.portfolio.target_dialog import request_target_edit, render_target_dialog

        missing = missing_targets(allocation, rows, options['eligible_ids'])
        if inferred or missing:
            labels = planning_category_labels(allocation)
        if inferred:
            st.caption(format_message('100% of parent allocation assumed for {categories} in this plan.',
                                      categories=', '.join(labels[i] for i in inferred)))
        if missing:
            for parent, paths in missing.items():
                heading = labels[parent] if parent else tr('Portfolio')
                st.warning(format_message('Missing targets in {parent} · {categories}', parent=heading,
                                          categories=', '.join(labels[i] for i in paths)))
                st.button(format_message('Edit targets in {parent}', parent=heading), key=key+'targets_'+parent,
                          on_click=request_target_edit, args=(directory, saved_tree, parent))
            render_target_dialog(directory)
            return
    if source and any(p.account_id == banks[source].id and p.amount < 0 for p in state.pending.values()):
        raise DataError('Settle pending account payments before using internal funding.')

    @cache
    def ordinary():
        return Ordinary(rows, allocation, options, source=source, amount=amount)

    @cache
    def engine():
        return Planner(policy, pools, accounts, result, ordinary(), amount, targets)
    from portfolio_app.interface.shared.input_cache import file_stamp
    def sources():
        return tuple(file_stamp(directory/name) for name in ('holdings.csv', 'allocation.yaml',
                     'account-observations.json', 'futures-quotes.json', 'leverage-settings.json'))
    stamps = sources()
    inputs = (signature, journal_revision, target_revision, amount, source,
              options, planning_inputs(rows), allocation, stamps)
    evidence = (inputs, rev, pools, accounts)
    requested, finish = contribution_submit('', key+'calculate',
        help_text=tr('Preview purchases, collateral and whole futures contracts.'),
        status=(label, detail) if qualified else None)
    try:
        comparison = plan_preview(key+'preview', evidence, requested, lambda: engine().compare())
    finally:
        finish()
    decision = st.session_state.pop(key+'decision', None)
    split_key = key+'purchases'
    event = st.session_state.pop(split_key+'_action', None)
    submission = st.session_state.pop(split_key+'_split_submission', None)
    if not comparison:
        st.session_state.pop(split_key+'_result', None)
        st.session_state.pop(split_key+'_funding', None)
        st.session_state.pop(split_key+'_funding_context', None)
        top_up = st.session_state.pop(split_key+'_top_up', None)
        if decision or submission or top_up:
            st.warning(tr('The plan changed. Calculate it again.'))
        return
    proposed = comparison.recommendation
    saved = comparison.saved
    changed = proposed and proposed.quantities != saved.quantities
    candidates = allocation_choices(comparison)
    # Keep decisions and purchase edits scoped to exactly this preview.
    scope = _review_scope(key, evidence, comparison)
    prior_scope, choice = st.session_state.get(key+'selection', (None, None))
    dismissed = prior_scope == scope and choice == 'Saved target'
    inline = policy.sizing == 'dynamic' and bool(candidates)
    selected = 'Saved target'
    if inline and not dismissed:
        if prior_scope == scope and choice in candidates:
            selected = choice
        elif changed:
            selected = 'Recommended'
    active = candidates.get(selected, saved)
    preferred = targets.multiple if targets else policy.multiple
    current = result.net_multiple if targets and targets.universe == 'equity' else result.net_market_multiple
    impact_args = display, allocation, amount, source, current, unit
    if not comparison.complete:
        st.warning(tr('Search incomplete. Narrow the contract limits.'))
    elif not comparison.alternatives_complete:
        st.caption(tr('Alternative allocations timed out. The recommendation was verified.'))
    elif policy.sizing != 'manual' and not proposed:
        st.caption(tr('No fundable combination meets the current constraints.'))

    if decision:
        reviewed_scope, action, selection = decision
        if (scope != reviewed_scope or action not in ('apply', 'save') or
                (selection not in candidates and selection != 'Saved target')):
            raise DataError('The plan changed. Review the current allocation before saving.')
        if action == 'apply':
            st.session_state[key+'selection'] = (scope, selection)
        else:
            plan = candidates.get(selection)
            if (not plan or plan.issues or sources() != stamps or
                    revision(directory/'account-journal.json') != journal_revision or
                    revision(directory/'exposure-targets.json') != target_revision):
                raise DataError('Account records changed. Reopen this review.')
            choices = {leg.spec.id: plan.quantities[leg.spec.id] for pool in pools for leg in pool.legs
                       if leg.spec.eligible and leg.spec.id in plan.quantities}
            updated = policy.accept(choices)
            save_policy(directory, updated, rev)
            recorded, version = load_policy(directory)
            if recorded != updated:
                raise DataError('The plan changed. Calculate it again.')
            # Each candidate already includes its own funded purchase plan. Only
            # the saved quantities changed. Bind that result to the new policy
            # while retaining the exact market, account and contribution inputs.
            accepted = replace(comparison, saved=plan)
            updated_evidence = (inputs, version, *snapshot(journal, state, valued, recorded, day, listings=listings))
            st.session_state[key+'preview'] = (updated_evidence, accepted)
            # An explicitly selected alternative wins over the first-ranked
            # preview on subsequent calculations with exactly the same inputs.
            accepted_scope = _review_scope(key, updated_evidence, accepted)
            st.session_state[key+'selection'] = (accepted_scope, 'Saved target')
            st.session_state[key+'accepted'] = accepted_scope
        st.session_state.pop(split_key+'_result', None)
        st.session_state.pop(split_key+'_funding', None)
        st.session_state.pop(split_key+'_funding_context', None)
        st.rerun()

    proposed_additions = active.additions
    active, split_signature, event, undo = review_collateral(
        active, pools, unit, (scope, selected), split_key, engine, comparison.trigger, event)
    active, planner, event, editing = _review_purchases(
        active, ordinary, engine, comparison.trigger, split_key, split_signature, requested, event, submission)
    overrides = {k for k, value in active.additions.items() if value != proposed_additions[k]}
    draft = active.purchases.draft
    pending = planner.pending(draft) if planner else []

    allocated, unallocated, leverage = st.columns(3)
    allocated.metric(tr('Provisionally allocated') if pending else tr('Allocated'), format_money(active.allocated/100, unit),
                     help=tr('Purchases and collateral additions, including any amounts funded by released collateral.'))
    unallocated.metric(tr('Unallocated'), format_money(active.remainder/100, unit))
    release_summary(allocated, active, pools, amount, unit)
    leverage.metric(tr('Final leverage'), f'{active.multiple:.3f}×',
                    help=tr('Current')+f' {current:.3f}× · '+tr('Preferred leverage')+f' {preferred:.3f}×')
    just_saved = st.session_state.pop(key+'accepted', None) == scope
    inspect = False
    if inline:
        inspect = dynamic_trades(pools, active, saved, selected, key, scope, just_saved)
    else:
        contracts(pools, active, scope)
    for reason in pending:
        st.info(plan_message(reason))
    st.subheader(tr('Contribution breakdown'))
    with st.container(horizontal=True, vertical_alignment='center'):
        if draft is not None:
            level_actions(planner, draft, split_signature, split_key, pending)
            show_impact = event == ('impact', '') and not pending
        else:
            show_impact = st.button(tr('View impact'), key=key+'impact')
        if undo and not (draft and st.session_state.get(split_key+'_skip_history')):
            st.button(tr('Undo last skip'), key=split_key+'_collateral_undo_skip',
                      on_click=st.session_state.__setitem__, args=(split_key+'_action', ('undo_collateral', undo)))
        if not inline:
            inspect = policy.sizing == 'advisory' and bool(candidates) and st.button(
                tr('Review futures allocation') if changed else tr('Compare alternatives'), key=key+'compare')
            if just_saved:
                st.caption(tr('Futures target saved'))
            elif proposed:
                st.caption(tr('Using saved target') if changed else tr('No futures change recommended'))
    collateral = list(collateral_rows(pools, active, proposed_additions, undo))
    if draft is not None:
        level_breakdown(planner, draft, split_signature, split_key, event, collateral=collateral)
    elif collateral:
        render_contribution_table([], split_key, collateral, active.allocated + active.remainder)
    elif not active.issues:
        st.caption(tr('No purchases or collateral additions.'))
    funding_notes(active, pools, unit, overrides)
    if changed:
        excluded_allocation(comparison.ideal, active, saved, pools, unit, scope)
    if show_impact:
        impact_dialog(active, *impact_args, scope)
    elif inspect or (requested and changed and policy.sizing == 'advisory' and not dismissed):
        # A previous dialog can have been dismissed with Escape after browsing.
        st.session_state[scope+'allocation'] = selected if inline else next(iter(candidates))
        review(candidates, saved, pools, unit, scope, key+'decision', preferred,
               applied=selected if inline else None, editing=editing or bool(overrides),
               alternatives_complete=comparison.alternatives_complete)


def render_strategy_plan(directory, journal, state, allocation, valued, result, signature, journal_revision,
                         display, controls):
    try:
        policy, rev = load_policy(directory)
        if not policy.reserves:
            return False
        mode = controls.selectbox(tr('Futures'), ['Include futures', 'Exclude futures'],
                                  index=int(policy.priority == 'off'), format_func=tr,
                                  key='planning_include_futures')
        if mode == 'Exclude futures':
            return False
        _render(directory, journal, state, allocation, valued, result, signature, policy, rev, journal_revision, display)
    except DataError as error:
        st.info(tr(str(error)))
    return True
