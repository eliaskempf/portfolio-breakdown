"""One futures allocation decision, with inspectable cash and portfolio effects."""
from collections import defaultdict

import streamlit as st

from portfolio_app.derivatives.strategy_planning import CollateralShortfall
from portfolio_app.interface.shared.planning_ui import plan_message, priority_help
from portfolio_app.interface.shared.display_names import ambiguous_position_labels, instrument_name
from portfolio_app.interface.shared.language import format_message, localized_dialog, tr
from portfolio_app.interface.shared.list_ui import ListColumn, render_list
from portfolio_app.interface.shared.money import format_money
from portfolio_app.portfolio.reserve_planning import projected_capital
from portfolio_app.portfolio.holdings import DataError


def contracts(pools, plan, key, *, saved=None, inline=False):
    rows = []
    for pool in pools:
        for leg in pool.legs:
            i = leg.spec.id
            q = plan.quantities[i]
            if q == leg.quantity and (saved is None or (inline and q == saved.quantities[i])):
                continue
            rows.append(dict(id=i, name=leg.name, pool=pool.name, held=leg.quantity, plan=q,
                             saved=saved.quantities[i] if saved else None, change=q-leg.quantity))
    if not rows:
        if inline:
            st.caption(tr('No futures trades'))
        return
    st.markdown('**'+tr('Futures trades' if inline or saved is None else 'Contracts')+'**')
    columns = [ListColumn('name', tr('Product'), secondary='pool'),
               ListColumn('held', tr('Current quantity'), numeric=True, decimals=0)]
    if saved is not None:
        columns.append(ListColumn('saved', tr('Saved'), numeric=True, decimals=0))
    columns.extend([ListColumn('plan', tr('Planned'), numeric=True, decimals=0),
                    ListColumn('change', tr('Trade'), numeric=True, decimals=0, signed=True)])
    render_list(rows, columns, key=key+'positions', context=key, title=tr('Futures trades'))


def _funding_notice(pool, skipped, gap, unit, *, excluded):
    """Separate an expected allocation choice from an uncovered margin requirement."""
    name = pool.name
    if gap and gap.margin_gap:
        message = format_message('The plan leaves {strategy} {amount} short of initial margin.',
                                 strategy=name, amount=format_money(gap.margin_gap/100, unit))
        if skipped and skipped.share:
            message += ' ' + format_message('The proposed {share} fell below the required top-up of {required}.',
                                            share=format_money(skipped.share/100, unit),
                                            required=format_money(skipped.required/100, unit))
        (st.caption if excluded else st.warning)(message)
        return

    if skipped and skipped.share:
        minimum = pool.reserve.partial == 'minimum'
        share = format_money(skipped.share/100, unit)
        required = format_money(skipped.required/100, unit)
        if minimum:
            message = format_message('No collateral added to {strategy}. The proposed {share} fell short of the {required} needed to reach the minimum.',
                                     strategy=name, share=share, required=required)
        else:
            message = format_message('No collateral added to {strategy}. The proposed {share} fell short of the {required} needed to reach the target.',
                                     strategy=name, share=share, required=required)
        rule = tr('Require minimum') if minimum else tr('Require target')
        help_text = format_message('“{rule}” is active. Smaller top-ups are possible with Targets → Funding → Partial funding → Allow.', rule=rule)
        if gap and not minimum:
            help_text = format_message('{strategy} is {amount} below its collateral minimum.',
                                       strategy=name, amount=format_money(gap.minimum_gap/100, unit)) + ' ' + help_text
    elif gap:
        message = format_message('{strategy} is {amount} below its collateral minimum.',
                                 strategy=name, amount=format_money(gap.minimum_gap/100, unit))
        help_text = tr('Targets → Funding → Contribution priority → Minimum first gives collateral priority over purchases when cash is available.')
    else:
        return
    if excluded:
        st.caption(message, help=help_text)
    else:
        st.warning(f'{message} {help_text}')


def plan_notices(plan, pools, unit, *, excluded=False):
    shortfalls = {issue.strategy_id: issue for issue in plan.issues if isinstance(issue, CollateralShortfall)}
    for pool in pools:
        key = pool.reserve.id
        if key in shortfalls or (key in plan.rejected and not excluded):
            _funding_notice(pool, plan.rejected.get(key), shortfalls.get(key), unit, excluded=excluded)
    reasons = plan.issues if excluded else (*plan.issues, *plan.purchases.issues)
    for reason in dict.fromkeys(reasons):
        if isinstance(reason, CollateralShortfall):
            continue
        if excluded:
            st.caption(plan_message(reason))
        else:
            message = plan_message(reason)
            help_text = priority_help(reason)
            st.warning(f'{message} {help_text}' if help_text else message)


def release_summary(column, plan, pools, contribution, unit):
    """Keep release funding distinct from the amount actually invested."""
    released = sum(plan.released.values())
    if not released:
        return
    sources = [f'{p.name} · {format_money(value/100, unit)}' for p in pools
               if (value := plan.released[p.reserve.id])]
    sources.insert(0, tr('Contribution')+' · '+format_money(contribution/100, unit))
    sources.append(tr('Available to allocate')+' · '+format_money((contribution+released)/100, unit))
    column.caption(tr('Released collateral')+' · **'+format_money(released/100, unit)+'**',
                   help='  \n'.join(sources))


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
                    context=key, children=dict(children), default_sort='amount', sort_children_only=True,
                    title=tr('Contribution breakdown'))
    elif not plan.issues:
        st.caption(tr('No purchases or collateral additions.'))
    for p in pools:
        level = plan.levels[p.reserve.id]
        if level.fees:
            st.caption(p.name+' · '+tr('Fees from pool')+' '+format_money(level.fees/100, unit))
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


def _save_target(key, decision, selected, plan):
    return st.button(tr('Save as target'), key=key+'accept', type='primary',
                     disabled=selected == 'Saved target' or bool(plan.issues),
                     on_click=st.session_state.__setitem__, args=(decision, (key, selected)),
                     help=tr('Save contract quantities only. No trades are posted. Purchase edits will reset.'))


def allocation_choices(comparison):
    """Offer only strict improvements, with one action per distinct allocation."""
    best = comparison.recommendation
    if not best:
        return {}
    choices = {'Recommended': best}
    fewest, lowest = comparison.fewest_trades, comparison.lowest_collateral
    if fewest and fewest.trades < best.trades:
        choices['Fewest trades'] = fewest
    if lowest and lowest.reserve < best.reserve:
        if 'Fewest trades' in choices and lowest.quantities == fewest.quantities:
            del choices['Fewest trades']
            choices['Fewest trades & lowest collateral'] = lowest
        else:
            choices['Lowest collateral'] = lowest
    return {name: p for name, p in choices.items() if p.quantities != comparison.saved.quantities}


def _objective_summary(plan, unit):
    return format_message('Trades · {count}   |   Target reserve · {reserve}',
                          count=plan.trades, reserve=format_money(plan.reserve/100, unit))


def _choice_caption(plan):
    count = plan.trades
    trades = (tr('No trades') if count == 0 else tr('1 trade') if count == 1
              else format_message('{count} trades', count=count))
    return f'{plan.multiple:.3f}× · {trades}'


def dynamic_trades(pools, active, saved, selected, candidates, key, scope, just_saved, unit):
    """Keep the selector and save action fixed above the variable-length trades."""
    widget = scope+'allocation'
    choices = {**candidates, 'Saved target': saved}
    choices[selected] = active

    def use():
        st.session_state[key+'selection'] = (scope, st.session_state[widget])
        st.session_state.pop(key+'editing', None)

    selector, action = st.columns([5, 1], vertical_alignment='center')
    selector.radio(tr('Futures allocation'), list(choices), horizontal=True, key=widget,
                   index=list(choices).index(selected), format_func=tr, on_change=use,
                   captions=[_choice_caption(p) for p in choices.values()],
                   help=tr('Each option shows final leverage and the number of futures positions changed from current holdings. Switching resets temporary purchase edits.'))
    with action:
        _save_target(scope, key+'decision', selected, active)
    if just_saved:
        st.caption(tr('Futures target saved'))
    if not active.trades:
        st.caption(tr('No futures trades. The plan keeps your current contract quantities.'))
    else:
        contracts(pools, active, scope, saved=saved, inline=True)
    st.caption(tr('Target reserve')+' · '+format_money(active.reserve/100, unit))


@localized_dialog('Review futures allocation', width='large')
def review(candidates, saved, pools, unit, key, decision, preferred):
    selected = next(iter(candidates))
    if len(candidates) > 1:
        selected = st.segmented_control(tr('Allocation'), list(candidates), required=True,
            format_func=lambda name: tr('Closest leverage') if name == 'Recommended' else tr(name),
            default=selected, key=key+'choice',
            help=tr('Advisory ranks leverage using estimated purchases. Alternatives must finish within the range after funding.'))
    elif selected != 'Recommended':
        st.markdown('**'+tr(selected)+'**')
    plan = candidates[selected]
    contracts(pools, plan, key+'review', saved=saved)
    if len(candidates) > 1 or selected != 'Recommended':
        st.caption(_objective_summary(plan, unit))
    metrics = st.columns(3)
    for column, label, value in zip(metrics, ('Leverage', 'Collateral transfer', 'Purchase budget'),
                                   (lambda p: p.multiple,
                                    lambda p: (sum(p.additions.values())-sum(p.released.values()))/100,
                                    lambda p: (sum(p.purchases.amounts.values()) + p.remainder)/100)):
        multiple = label == 'Leverage'
        def show(p):
            return f'{value(p):.3f}×' if multiple else format_money(value(p), unit)
        column.metric(tr(label), show(plan), help=(tr('Preferred leverage')+f' {preferred:.3f}×' if multiple else None))
        column.caption(tr('Saved target')+' · '+show(saved))
    with st.container(horizontal=True):
        accept = _save_target(key, decision, selected, plan)
        stay = st.button(tr('Keep target'), key=key+'keep', on_click=st.session_state.__setitem__,
                         args=(decision, (key, 'keep')))
    if accept or stay:
        st.rerun()


def excluded_allocation(ideal, plan, saved, pools, unit, key):
    if ideal and ideal.issues and ideal.quantities != plan.quantities:
        with st.expander(tr('Excluded allocation'), key=key+'excluded', on_change='rerun') as panel:
            if panel.open:
                contracts(pools, ideal, key+'ideal', saved=saved)
                plan_notices(ideal, pools, unit, excluded=True)
