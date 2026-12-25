"""One futures allocation decision, with inspectable cash and portfolio effects."""
from collections import defaultdict

import streamlit as st

from portfolio_app.derivatives.strategy_planning import CollateralShortfall
from portfolio_app.interface.shared.planning_ui import plan_message
from portfolio_app.interface.shared.display_names import ambiguous_position_labels, instrument_name
from portfolio_app.interface.shared.language import format_message, localized_dialog, tr
from portfolio_app.interface.shared.list_ui import ListColumn, render_list
from portfolio_app.interface.shared.money import format_money
from portfolio_app.portfolio.reserve_planning import projected_capital
from portfolio_app.portfolio.holdings import DataError


def contracts(pools, plan, key, *, saved=None):
    rows = []
    for pool in pools:
        for leg in pool.legs:
            i = leg.spec.id
            q = plan.quantities[i]
            if saved is None and q == leg.quantity:
                continue
            rows.append(dict(id=i, name=leg.name, pool=pool.name, held=leg.quantity, plan=q,
                             saved=saved.quantities[i] if saved else None, change=q-leg.quantity))
    if not rows:
        return
    st.markdown('**'+tr('Futures trades' if saved is None else 'Contracts')+'**')
    columns = [ListColumn('name', tr('Product'), secondary='pool'),
               ListColumn('held', tr('Current quantity'), numeric=True, decimals=0)]
    if saved is not None:
        columns.append(ListColumn('saved', tr('Saved'), numeric=True, decimals=0))
    columns.extend([ListColumn('plan', tr('Planned'), numeric=True, decimals=0),
                    ListColumn('change', tr('Trade'), numeric=True, decimals=0, signed=True)])
    render_list(rows, columns, key=key+'positions', context=key, title=tr('Futures trades'))


def plan_notices(plan, pools, unit, *, excluded=False):
    """Explain a skipped transfer once, alongside any resulting funding gap."""
    show = st.caption if excluded else st.warning
    shortfalls = {issue.strategy_id: issue for issue in plan.issues if isinstance(issue, CollateralShortfall)}
    for pool in pools:
        key = pool.reserve.id
        skipped = plan.rejected.get(key)
        gap = shortfalls.get(key)
        if not (skipped or gap):
            continue
        if skipped:
            rule = tr('Require minimum') if pool.reserve.partial == 'minimum' else tr('Require target')
            share = format_money(skipped.share/100, unit)
        if gap:
            amount = format_money(gap.amount/100, unit)
            message = (format_message('Allocate {amount} more to {strategy} to cover initial margin.',
                                      amount=amount, strategy=pool.name) if gap.initial_margin else
                       format_message('Allocate {amount} more to {strategy} to meet its collateral minimum.',
                                      amount=amount, strategy=pool.name))
            if skipped and skipped.share:
                message += ' ' + format_message('{share} was skipped under “{rule}”.', share=share, rule=rule)
            show(message)
        elif skipped and not excluded:
            required = format_money(skipped.required/100, unit)
            st.caption(pool.name + ' · ' + tr('Collateral skipped'),
                       help=rule + ' · ' + format_message('{share} proposed · {required} required',
                                                         share=share, required=required))
    reasons = plan.issues if excluded else (*plan.issues, *plan.purchases.issues)
    for reason in dict.fromkeys(reasons):
        if not isinstance(reason, CollateralShortfall):
            show(plan_message(reason))


def breakdown(plan, pools, positions, allocation, unit, key):
    """Keep sources out of destinations and collapse the funded category tree."""
    rows = []
    children = defaultdict(list)
    for p in pools:
        added = plan.additions[p.reserve.id]
        if added:
            rows.append(dict(id=p.reserve.id, name=p.name, detail=tr('Collateral'), amount=added/100))
    groups = defaultdict(list)
    labels = defaultdict(list)
    for row in positions.itertuples():
        purchase = plan.purchases.amounts.get(row.position_id, 0)
        if purchase:
            account = getattr(row, 'account', '')
            name = instrument_name(row)
            labels[row.bucket_id, account].append((row.position_id, name, row.name, ''))
            groups[row.bucket_id].append(dict(id=row.position_id, name=name, detail=account, amount=purchase/100))
    # Category and account are already visible. Distinguish share classes within each.
    qualified = {i: name for group in labels.values() for i, name in ambiguous_position_labels(group).items()}
    for group in groups.values():
        for item in group:
            item['name'] = qualified.get(item['id'], item['name'])

    def branch(parent):
        entries = list(groups[parent])
        for child in allocation.children(parent) if allocation else ():
            items = branch(child.id)
            if items:
                identity = 'category:'+child.id
                children[identity] = items
                entries.append(dict(id=identity, name=child.name, amount=sum(i['amount'] for i in items)))
        return entries

    rows.extend(branch(''))
    if rows:
        render_list(rows, [ListColumn('name', tr('Destination'), secondary='detail'),
                           ListColumn('amount', unit, numeric=True)], key=key+'breakdown',
                    context=key, children=dict(children), title=tr('Contribution breakdown'))
    elif not plan.issues:
        st.caption(tr('No purchases or collateral additions.'))
    for p in pools:
        level = plan.levels[p.reserve.id]
        if plan.released[p.reserve.id] or level.fees:
            st.caption(' · '.join([p.name, *[tr(label)+' '+format_money(value/100, unit)
                       for label, value in [('Released collateral', plan.released[p.reserve.id]),
                                             ('Fees from pool', level.fees)] if value]]))
    plan_notices(plan, pools, unit)


def impact(plan, display, allocation, amount, source, current, unit, key):
    from portfolio_app.interface.views.portfolio.rebalance_results_ui import impact_body
    left, right = st.columns(2)
    left.metric(tr('Leverage'), f'{current:.3f}× → {plan.multiple:.3f}×')
    right.metric(tr('Target reserve'), format_money(plan.reserve/100, unit))
    if allocation and allocation.buckets:
        try:
            after, cash = projected_capital(display, plan, amount, source)
        except DataError as error:
            st.warning(tr(str(error)))
            return
        impact_body(display, after, allocation, cash=cash, key=key, funding=source)


@localized_dialog('Portfolio impact', width='large')
def impact_dialog(*args):
    impact(*args)


@localized_dialog('Review futures allocation', width='large')
def review(comparison, pools, positions, allocation, unit, key, decision, impact_args, preferred):
    saved = comparison.saved
    candidates = {}
    for label, plan in [('Recommended', comparison.recommendation), ('Alternative', comparison.alternative)]:
        if plan and plan.quantities != saved.quantities:
            candidates[label] = plan
    candidates['Saved target'] = saved
    selected = st.segmented_control(tr('Allocation'), list(candidates), required=True, format_func=tr,
                                    default=next(iter(candidates)), key=key+'choice')
    plan = candidates[selected]
    contracts(pools, plan, key+'review', saved=saved)
    metrics = st.columns(3)
    for column, label, value in zip(metrics, ('Leverage', 'Collateral transfer', 'Purchases'),
                                   (lambda p: p.multiple,
                                    lambda p: (sum(p.additions.values())-sum(p.released.values()))/100,
                                    lambda p: sum(p.purchases.amounts.values())/100)):
        multiple = label == 'Leverage'
        def show(p):
            return f'{value(p):.3f}×' if multiple else format_money(value(p), unit)
        column.metric(tr(label), show(plan), help=(tr('Preferred leverage')+f' {preferred:.3f}×' if multiple else None))
        column.caption(tr('Saved target')+' · '+show(saved))
    with st.container(horizontal=True):
        accept = st.button(tr('Save as target'), key=key+'accept', type='primary',
                           disabled=plan is saved or bool(plan.issues),
                           on_click=st.session_state.__setitem__, args=(decision, (key, selected)),
                           help=tr('Save contract quantities only. No trades are posted. Purchase edits will reset.'))
        stay = st.button(tr('Keep target'), key=key+'keep', on_click=st.session_state.__setitem__,
                         args=(decision, (key, 'keep')))
    if accept or stay:
        st.rerun()
    view = st.segmented_control(tr('Allocation details'), ['Contribution breakdown', 'Portfolio impact'],
                                format_func=tr, required=True, default='Contribution breakdown', key=key+'detail')
    if view == 'Portfolio impact':
        impact(plan, *impact_args, key+'review')
        plan_notices(plan, pools, unit)
    else:
        breakdown(plan, pools, positions, allocation, unit, key+'review')
    ideal = comparison.ideal
    if ideal and ideal.issues and ideal.quantities != plan.quantities:
        with st.expander(tr('Excluded allocation')):
            contracts(pools, ideal, key+'ideal', saved=saved)
            plan_notices(ideal, pools, unit, excluded=True)
