"""Read-only combined previews. Accepting persists only product quantities."""
from datetime import date
from hashlib import sha256

import streamlit as st

from portfolio_app.derivatives.strategy_cash import cents, snapshot
from portfolio_app.derivatives.strategy_planning import Planner, next_change
from portfolio_app.derivatives.strategy_policy import load_policy, save_policy
from portfolio_app.exposure.exposure_targets import load_exposure_targets
from portfolio_app.interface.shared.language import tr
from portfolio_app.interface.views.derivatives.strategy_review_ui import (
    breakdown, contracts, impact_dialog, release_summary, review,
)
from portfolio_app.interface.shared.money import format_money
from portfolio_app.interface.shared.planning_ui import contribution_submit, plan_preview, planning_inputs
from portfolio_app.ledger.bank_accounts import bank_position_ids
from portfolio_app.portfolio.actual_portfolio import capital_plan_positions
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.reserve_planning import Ordinary
from portfolio_app.workspace.storage import revision


def _render(directory, journal, state, allocation, valued, result, signature, policy, rev, journal_revision, display):
    from portfolio_app.interface.views.portfolio.scoped_ui import _purchase_options
    key = 'planning_futures_'+sha256(str(directory).encode()).hexdigest()[:12]+'_'
    targets, target_revision = load_exposure_targets(directory, allocation)
    pools, accounts = snapshot(journal, state, valued, policy, date.today().isoformat())
    unit = policy.currency
    from portfolio_app.derivatives.futures_valuation import summarize_freshness
    label, detail, qualified = summarize_freshness(valued)
    left, right = st.columns([3, 1], vertical_alignment='bottom')
    amount = cents(left.number_input(tr('Contribution')+f' ({unit})', min_value=0., value=500., step=50., key=key+'amount'))
    banks = {i: a for i, a in bank_position_ids(journal).items() if a.denomination == unit}
    labels = {'': tr('Outside contribution'), **{i: a.name for i, a in banks.items()}}
    source = st.selectbox(tr('Funding source'), list(labels), format_func=labels.get, key=key+'source') if banks else ''
    rows = capital_plan_positions(valued)
    options = dict(eligible_ids=())
    if not rows.empty and allocation and allocation.buckets:
        with right.popover(tr('Trade rules'), width='stretch'):
            rows, draft = _purchase_options(rows, allocation, False, tuple(rows.position_id), directory, key)
            options = dict(draft.solver, relative=draft.relative, max_trades=draft.max_trades)
    elif not rows.empty:
        st.caption(tr('Save category targets to include ordinary purchases.'))
    if source and any(p.account_id == banks[source].id and p.amount < 0 for p in state.pending.values()):
        raise DataError('Settle pending account payments before using internal funding.')
    def engine(value):
        ordinary = Ordinary(rows, allocation, options, source=source, amount=value)
        return Planner(policy, pools, accounts, result, ordinary, value, targets)
    def calculate(value):
        return engine(value).compare()
    from portfolio_app.interface.shared.input_cache import file_stamp
    def sources():
        return tuple(file_stamp(directory/name) for name in ('holdings.csv', 'allocation.yaml',
                     'account-observations.json', 'futures-quotes.json', 'leverage-settings.json'))
    stamps = sources()
    evidence = (signature, rev, journal_revision, target_revision, pools, accounts, amount, source,
                options, planning_inputs(rows), allocation, stamps)
    requested, finish = contribution_submit('', key+'calculate',
        help_text=tr('Preview purchases, collateral and whole futures contracts.'),
        status=(label, detail) if qualified else None)
    accepted = st.session_state.pop(key+'accepted', False)
    try:
        comparison = plan_preview(key+'preview', evidence, requested or accepted, lambda: calculate(amount))
    finally:
        finish()
    decision = st.session_state.pop(key+'decision', None)
    if not comparison:
        if decision:
            st.warning(tr('The plan changed. Calculate it again.'))
        return
    proposed = comparison.recommendation
    saved = comparison.saved
    changed = proposed and proposed.quantities != saved.quantities
    # Keep decisions and purchase edits scoped to exactly this preview.
    scope = key + sha256(repr((evidence, saved.quantities, proposed.quantities if proposed else None)).encode()).hexdigest()[:16]+'_'
    dismissed = st.session_state.get(key+'dismissal') == scope
    dynamic = policy.sizing == 'dynamic' and proposed and not dismissed
    active = proposed if dynamic else saved
    preferred = targets.multiple if targets else policy.multiple
    current = result.net_multiple if targets and targets.universe == 'equity' else result.net_market_multiple
    impact_args = display, allocation, amount, source, current, unit
    if not comparison.complete:
        st.warning(tr('Search incomplete. Reduce the range or narrow the contract limits.'))
    elif policy.sizing != 'manual' and not proposed:
        st.caption(tr('No fundable combination meets the current constraints.'))

    if decision:
        reviewed_scope, selection = decision
        if scope != reviewed_scope:
            raise DataError('The plan changed. Review the current allocation before saving.')
        if selection == 'keep':
            st.session_state[key+'dismissal'] = scope
        else:
            plan = {'Recommended': proposed, 'Alternative': comparison.alternative}.get(selection)
            if (not plan or plan.issues or sources() != stamps or
                    revision(directory/'account-journal.json') != journal_revision or
                    revision(directory/'exposure-targets.json') != target_revision):
                raise DataError('Account records changed. Reopen this review.')
            choices = {p.id: plan.quantities[p.id] for r in policy.reserves for p in r.products
                       if p.eligible and p.id in plan.quantities}
            save_policy(directory, policy.accept(choices), rev)
            st.session_state[key+'accepted'] = True
        st.session_state.pop(key+'editing', None)
        st.rerun()

    editing = st.session_state.get(key+'editing') == scope
    if editing and options['eligible_ids']:
        from portfolio_app.interface.shared.planning_labels import planning_position_labels
        names = planning_position_labels(rows[rows.position_id.isin(options['eligible_ids'])])
        with st.expander(tr('Purchase amounts'), expanded=True):
            manual = {i: cents(st.number_input(names[i]+f' ({unit})', min_value=0.,
                      value=active.purchases.amounts.get(i, 0)/100, key=scope+'edit'+i))
                      for i in options['eligible_ids']}
            st.button(tr('Reset purchases'), key=key+'reset', on_click=st.session_state.pop,
                      args=(key+'editing', None))
            reviewed = engine(amount)
            reviewed.trigger = comparison.trigger
            active = reviewed.evaluate(active.quantities, manual=manual)

    allocated, unallocated, leverage = st.columns(3)
    allocated.metric(tr('Allocated'), format_money(active.allocated/100, unit),
                     help=tr('Purchases and collateral additions, including any amounts funded by released collateral.'))
    unallocated.metric(tr('Unallocated'), format_money(active.remainder/100, unit))
    release_summary(allocated, active, pools, amount, unit)
    leverage.metric(tr('Final leverage'), f'{active.multiple:.3f}×',
                    help=tr('Current')+f' {current:.3f}× · '+tr('Preferred leverage')+f' {preferred:.3f}×')
    st.subheader(tr('Contribution breakdown'))
    with st.container(horizontal=True, vertical_alignment='center'):
        show_impact = st.button(tr('View impact'), key=key+'impact')
        if options['eligible_ids'] and not editing:
            st.button(tr('Edit purchases'), key=key+'edit', on_click=st.session_state.__setitem__,
                      args=(key+'editing', scope))
        inspect = proposed and st.button(tr('Review futures allocation'), key=key+'compare')
        if dynamic:
            st.caption(tr('Dynamic preview'))
    breakdown(active, pools, rows, allocation, unit, scope)
    contracts(pools, active, scope)
    if show_impact:
        impact_dialog(active, *impact_args, scope)
    elif inspect or (requested and changed and policy.sizing == 'advisory' and not dismissed):
        review(comparison, pools, rows, allocation, unit, scope, key+'decision', impact_args, preferred)
    if proposed:
        with st.expander(tr('When does the recommendation change?')):
            _contribution_scan(calculate, proposed, amount, pools, unit, key)


def _contribution_scan(calculate, proposed, amount, pools, unit, key):
    st.caption(tr('Compare larger contributions with the current recommendation at fixed prices.'))
    left, right, action = st.columns([2, 1, 1], vertical_alignment='bottom')
    step = cents(left.number_input(tr('Contribution step')+f' ({unit})', min_value=.01, value=1000., key=key+'step'))
    count = right.number_input(tr('Steps'), min_value=1, max_value=100, value=10, key=key+'steps',
                               help=tr('Checks fixed increments. Changes between steps may be missed.'))
    st.caption(tr('Contribution')+' · '+format_money(amount/100, unit)+' → '+format_money((amount+step*count)/100, unit))
    if not action.button(tr('Check range'), key=key+'check'):
        return
    try:
        with st.spinner(tr('Checking contributions…')):
            change = next_change(calculate, proposed.quantities, amount, step, count)
    except DataError as error:
        st.info(tr(str(error)))
        return
    if not change:
        st.caption(tr('No different recommendation at the tested amounts.'))
        return
    total, next_plan = change
    st.markdown('**'+tr('First different recommendation')+' · '+format_money(total/100, unit)+'**')
    for pool in pools:
        for leg in pool.legs:
            before, after = proposed.quantities[leg.spec.id], next_plan.quantities[leg.spec.id]
            if before != after:
                st.text(f'{leg.name} · {before} → {after}')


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
