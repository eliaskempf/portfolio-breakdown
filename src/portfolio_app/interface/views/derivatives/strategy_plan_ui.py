"""Read-only combined previews. Accepting persists only product quantities."""
from datetime import date
from hashlib import sha256

import streamlit as st

from portfolio_app.derivatives.strategy_cash import cents, snapshot
from portfolio_app.derivatives.strategy_planning import Planner, next_change
from portfolio_app.derivatives.strategy_policy import load_policy, save_policy
from portfolio_app.exposure.exposure_targets import load_exposure_targets
from portfolio_app.interface.shared.language import tr
from portfolio_app.interface.shared.list_ui import ListColumn, render_list
from portfolio_app.interface.shared.money import format_money
from portfolio_app.interface.shared.planning_ui import plan_preview, planning_inputs
from portfolio_app.ledger.bank_accounts import bank_position_ids
from portfolio_app.portfolio.actual_portfolio import capital_plan_positions
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.reserve_planning import Ordinary
from portfolio_app.workspace.storage import revision


def _contracts(pools, saved, proposed, key):
    rows = []
    for pool in pools:
        for leg in pool.legs:
            i = leg.spec.id
            rows.append(dict(name=leg.name, pool=pool.name, held=leg.quantity, saved=saved.quantities[i],
                             remaining=saved.quantities[i]-leg.quantity, suggested=proposed.quantities[i] if proposed else None))
    columns = [ListColumn('name', tr('Product'), secondary='pool'),
               ListColumn('held', tr('Held'), numeric=True, decimals=0),
               ListColumn('saved', tr('Target'), numeric=True, decimals=0),
               ListColumn('remaining', tr('Remaining trades'), numeric=True, decimals=0, signed=True)]
    if proposed:
        columns.append(ListColumn('suggested', tr('Recommended'), numeric=True, decimals=0))
    render_list(rows, columns, key=key+'positions', context=key, title=tr('Futures targets'))


def _budget(plan, pools, names, unit, amount, source, key):
    metrics = st.columns(3)
    metrics[0].metric(tr('Final leverage'), f'{plan.multiple:.3f}×')
    metrics[1].metric(tr('Target reserve'), format_money(plan.reserve/100, unit))
    metrics[2].metric(tr('To assign'), format_money(plan.remainder/100, unit))
    rows = [dict(name=tr('Internal funding') if source else tr('Outside contribution'), amount=amount/100)]
    for pool in pools:
        i = pool.reserve.id
        c = plan.levels[i]
        rows.append(dict(name=pool.name, amount=(plan.released[i]-plan.additions[i])/100,
                         minimum=c.to_minimum/100, target=c.to_target/100, fees=c.fees/100))
        if i in plan.rejected:
            st.caption(pool.name+' · '+tr('Partial funding threshold unmet'))
    for i, value in plan.purchases.amounts.items():
        rows.append(dict(name=names[i], amount=-value/100))
    columns = [ListColumn('name', tr('Destination')), ListColumn('amount', unit, numeric=True, signed=True),
               ListColumn('minimum', tr('To minimum'), numeric=True),
               ListColumn('target', tr('To target'), numeric=True),
               ListColumn('fees', tr('Fees from pool'), numeric=True)]
    render_list(rows, columns, key=key+'budget', context=key, title=tr('Cash plan'))
    for reason in (*plan.issues, *plan.purchases.issues):
        st.caption(tr(str(reason)))
    if plan.issues:
        st.warning(tr('Funding estimate only. Resolve the constraints before trading.'))


def _compare(result, pools, unit, key):
    rows = []
    for name, plan in ((tr('Saved target'), result.saved), (tr('Recommended'), result.recommendation),
                       (tr('Closest alternative'), result.alternative), (tr('Ideal before funding'), result.ideal)):
        if not plan or name == tr('Ideal before funding') and plan == result.recommendation:
            continue
        description = ' · '.join(f'{l.name} {plan.quantities[l.spec.id]:+d}' for p in pools for l in p.legs)
        rows.append(dict(name=name, quantities=description, multiple=plan.multiple, fees=plan.fees/100,
                         topup=sum(c.to_target for c in plan.levels.values())/100,
                         buys=sum(plan.purchases.amounts.values())/100, remainder=plan.remainder/100))
    columns = [ListColumn('name', unit, secondary='quantities'), ListColumn('multiple', tr('Leverage'), numeric=True, decimals=3),
               ListColumn('topup', tr('To target'), numeric=True), ListColumn('fees', tr('Fees'), numeric=True),
               ListColumn('buys', tr('Purchases'), numeric=True), ListColumn('remainder', tr('To assign'), numeric=True)]
    render_list(rows, columns, key=key+'compare', context=key, title=tr('Compare plans'))
    st.caption(tr('Ordinary baseline')+' '+format_money(result.baseline/100, unit)+' · '+
               tr('Desired futures notional')+' '+format_money(result.trigger/100, unit),
               help=tr('Rules use the positive exposure gap before rounding. Within the band a feasible saved target wins. Otherwise distance to preferred leverage, composition, capital gaps and turnover decide.'))


def _render(directory, journal, state, allocation, valued, result, signature, policy, rev, journal_revision):
    from portfolio_app.interface.views.portfolio.scoped_ui import _purchase_options
    key = 'planning_futures_'+sha256(str(directory).encode()).hexdigest()[:12]+'_'
    targets, target_revision = load_exposure_targets(directory, allocation)
    pools, accounts = snapshot(journal, state, valued, policy, date.today().isoformat())
    unit = policy.currency
    from portfolio_app.derivatives.futures_valuation import summarize_freshness
    label, detail, qualified = summarize_freshness(valued)
    if qualified:
        st.caption(label, help=detail)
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
    names = rows.set_index('position_id').name.to_dict()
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
    requested = st.button(tr('Calculate plan'), type='primary', key=key+'calculate')
    comparison = plan_preview(key+'preview', evidence, requested or st.session_state.pop(key+'accepted', False),
                              lambda: calculate(amount))
    if not comparison:
        return
    proposed = comparison.recommendation
    saved = comparison.saved
    changed = proposed and proposed.quantities != saved.quantities
    dismissal = (rev, proposed.quantities, saved.issues) if changed else None
    dismissed = changed and st.session_state.get(key+'dismissal') == dismissal
    dynamic = policy.sizing == 'dynamic' and proposed and not dismissed
    active = proposed if dynamic else saved
    if not comparison.complete:
        st.warning(tr('Search incomplete. Reduce the range or narrow the contract limits.'))
    elif policy.sizing != 'manual' and not proposed:
        st.caption(tr('No fundable combination meets the current constraints.'))
    if all(p.target is None for r in policy.reserves for p in r.products):
        st.caption(tr('Using current positions'))
    st.markdown(tr('Dynamic preview') if dynamic else tr('Saved target'))
    _contracts(pools, saved, None if dismissed else proposed, key)
    if options['eligible_ids'] and st.toggle(tr('Edit purchases'), key=key+'edit'):
        with st.expander(tr('Purchase amounts'), expanded=True):
            fingerprint = sha256(repr((evidence, active.quantities)).encode()).hexdigest()[:12]+'_'
            manual = {i: cents(st.number_input(names[i]+f' ({unit})', min_value=0.,
                      value=active.purchases.amounts.get(i, 0)/100, key=key+fingerprint+i))
                      for i in options['eligible_ids']}
            reviewed = engine(amount)
            reviewed.trigger = comparison.trigger
            active = reviewed.evaluate(active.quantities, manual=manual)
            st.caption(tr('Quantities stay fixed during editing. Saving a target resets these purchase edits.'))
    if proposed and policy.sizing != 'manual':
        preferred = targets.multiple if targets else policy.multiple
        st.caption(tr('Preferred leverage')+f' {preferred:.3f}× · '+tr('Gap')+f' {active.multiple-preferred:+.3f}×')
    _budget(active, pools, names, unit, amount, source, key)
    if policy.sizing == 'manual':
        return
    if dismissed:
        if st.button(tr('Reopen recommendation'), key=key+'reopen'):
            st.session_state.pop(key+'dismissal')
            st.session_state[key+'show'] = True
            st.rerun()
        return
    if st.toggle(tr('Compare plans'), key=key+'show'):
        _compare(comparison, pools, unit, key)
        if changed:
            left, right = st.columns(2)
            if left.button(tr('Save as target'), key=key+'accept'):
                if (sources() != stamps or revision(directory/'account-journal.json') != journal_revision or
                        revision(directory/'exposure-targets.json') != target_revision):
                    raise DataError('Account records changed. Reopen this review.')
                choices = {p.id: proposed.quantities[p.id] for r in policy.reserves for p in r.products
                           if p.eligible and p.id in proposed.quantities}
                save_policy(directory, policy.accept(choices), rev)
                st.session_state[key+'accepted'] = True
                st.rerun()
            if right.button(tr('Keep target'), key=key+'keep'):
                st.session_state[key+'dismissal'] = dismissal
                st.rerun()
        if proposed:
            with st.popover(tr('Next contract threshold')):
                step = cents(st.number_input(tr('Increment')+f' ({unit})', min_value=.01, value=1000., key=key+'step'))
                count = st.number_input(tr('Steps'), min_value=1, max_value=100, value=10, key=key+'steps')
                st.caption(tr('Checks each increment at fixed prices. Smaller changes between steps may be missed.'))
                if st.button(tr('Check range'), key=key+'check'):
                    change = next_change(calculate, proposed.quantities, amount, step, count)
                    if change:
                        st.write(format_money(change[0]/100, unit))
                        _contracts(pools, saved, change[1], key+'next')
                    else:
                        st.caption(tr('No change at the tested amounts.'))


def render_strategy_plan(directory, journal, state, allocation, valued, result, signature, journal_revision):
    try:
        policy, rev = load_policy(directory)
        if not policy.reserves:
            return False
        if not st.toggle(tr('Include futures targets'), value=policy.priority != 'off', key='planning_include_futures'):
            return False
        _render(directory, journal, state, allocation, valued, result, signature, policy, rev, journal_revision)
    except DataError as error:
        st.info(tr(str(error)))
    return True
