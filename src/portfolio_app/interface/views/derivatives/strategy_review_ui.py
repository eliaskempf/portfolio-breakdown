"""One futures allocation decision, with inspectable cash and portfolio effects."""
import streamlit as st

from portfolio_app.derivatives.strategy_planning import CollateralShortfall
from portfolio_app.interface.shared.planning_ui import plan_message, priority_shortcut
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
            detail = pool.name
            if leg.settlement_day:
                detail += ' · ' + tr('Eurex settlement') + ' ' + leg.settlement_day
            rows.append(dict(id=i, name=leg.name, pool=detail, held=leg.quantity, plan=q,
                             saved=saved.quantities[i] if saved else None, change=q-leg.quantity))
    if not rows:
        return
    if saved is None:
        st.subheader(tr('Futures trades'))
    elif not inline:
        st.markdown('**'+tr('Contracts')+'**')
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


def plan_notices(plan, pools, unit, *, excluded=False, overrides=()):
    shortfalls = {issue.strategy_id: issue for issue in plan.issues if isinstance(issue, CollateralShortfall)}
    for pool in pools:
        key = pool.reserve.id
        if key in shortfalls and key in overrides:
            gap = shortfalls[key]
            messages = []
            if gap.margin_gap:
                messages.append(format_message('The plan leaves {strategy} {amount} short of initial margin.',
                                               strategy=pool.name, amount=format_money(gap.margin_gap/100, unit)))
            if gap.minimum_gap:
                messages.append(format_message('{strategy} is {amount} below its collateral minimum.',
                                               strategy=pool.name, amount=format_money(gap.minimum_gap/100, unit)))
            st.warning(' '.join(messages + [tr('Edit collateral to adjust this contribution.')]))
        elif key in shortfalls or (key in plan.rejected and not excluded):
            _funding_notice(pool, plan.rejected.get(key), shortfalls.get(key), unit, excluded=excluded)
    reasons = plan.issues if excluded else (*plan.issues, *plan.purchases.issues)
    # Identically named categories can need separate actions.
    notices = {(reason, getattr(reason, 'values', {}).get('scope')): reason for reason in reasons}
    for reason in notices.values():
        if isinstance(reason, CollateralShortfall):
            continue
        if excluded:
            st.caption(plan_message(reason))
        else:
            st.warning(plan_message(reason))
            priority_shortcut(reason, 'planning_futures')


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


def funding_notes(plan, pools, unit, overrides):
    for p in pools:
        level = plan.levels[p.reserve.id]
        if level.fees:
            st.caption(p.name+' · '+tr('Fees from pool')+' '+format_money(level.fees/100, unit))
    plan_notices(plan, pools, unit, overrides=overrides)


def _collateral_help():
    return tr('Includes collateral already held. Each strategy uses the higher of its target collateral and initial margin.')


def impact(plan, display, allocation, amount, source, current, unit, key):
    from portfolio_app.interface.views.portfolio.rebalance_results_ui import impact_body
    left, right = st.columns(2)
    left.metric(tr('Leverage'), f'{current:.3f}× → {plan.multiple:.3f}×')
    right.metric(tr('Total target collateral'), format_money(plan.reserve/100, unit), help=_collateral_help())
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


def _save_target(scope, decision, selected, plan, *, in_dialog=False, primary=True):
    return st.button(tr('Save as target'), key=scope+('review_accept' if in_dialog else 'accept'),
                     type='primary' if primary else 'secondary',
                     disabled=selected == 'Saved target' or bool(plan.issues),
                     on_click=st.session_state.__setitem__, args=(decision, (scope, 'save', selected)),
                     help=tr('Save contract quantities only. No trades are posted. Purchase and collateral edits will reset.'))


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


def _choice_caption(plan):
    count = plan.trades
    trades = (tr('No trades') if count == 0 else tr('1 trade') if count == 1
              else format_message('{count} trades', count=count))
    return f'{plan.multiple:.3f}× · {trades}'


def _use_saved(scope, decision, *, in_dialog=False, disabled=False):
    return st.button(tr('Keep target') if in_dialog else tr('Use saved target'),
                     key=scope+('review_keep' if in_dialog else 'keep'), disabled=disabled,
                     on_click=st.session_state.__setitem__, args=(decision, (scope, 'apply', 'Saved target')))


def dynamic_trades(pools, active, saved, selected, key, scope, just_saved):
    """Show the applied choice and the everyday actions without opening a review."""
    with st.container(horizontal=True, vertical_alignment='center'):
        st.subheader(tr('Futures trades'), width='content')
        st.caption(tr('Futures target saved') if just_saved else tr(selected))
    if not active.trades:
        st.caption(tr('No futures trades. The plan keeps your current contract quantities.'))
    else:
        contracts(pools, active, scope, saved=saved, inline=True)
    with st.container(horizontal=True):
        _save_target(scope, key+'decision', selected, active)
        _use_saved(scope, key+'decision', disabled=selected == 'Saved target')
        return st.button(tr('Compare alternatives'), key=key+'compare')


@localized_dialog('Review futures allocation', width='large')
def review(candidates, saved, pools, unit, key, decision, preferred, *, applied=None, editing=False,
           alternatives_complete=True):
    """Only explicit actions propagate a dialog choice to the full plan."""
    if not alternatives_complete:
        st.caption(tr('Alternative allocations timed out. The recommendation was verified.'))
    dynamic = applied is not None
    choices = {**candidates, 'Saved target': saved} if dynamic else candidates
    selected = applied if dynamic else next(iter(choices))
    if len(choices) > 1:
        selected = st.radio(tr('Futures allocation'), list(choices), horizontal=True, key=key+'allocation',
            format_func=lambda name: tr('Closest leverage') if not dynamic and name == 'Recommended' else tr(name),
            captions=[_choice_caption(p) for p in choices.values()],
            help=(tr('Each option shows final leverage and the number of futures positions changed from current holdings.')
                  if dynamic else tr('Advisory ranks leverage using estimated purchases. Alternatives must finish within the range after funding.')))
    elif selected != 'Recommended':
        st.markdown('**'+tr(selected)+'**')
    plan = choices[selected]
    contracts(pools, plan, key+'review', saved=saved)
    if not plan.trades:
        st.caption(tr('No futures trades. The plan keeps your current contract quantities.'))
    if len(choices) > 1 or selected != 'Recommended':
        st.caption(tr('Total target collateral')+' · '+format_money(plan.reserve/100, unit), help=_collateral_help())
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
    if editing:
        st.caption(tr('Applying or saving an allocation resets temporary purchase and collateral edits.'))
    with st.container(horizontal=True):
        apply = dynamic and st.button(tr('Apply to plan'), key=key+'apply', type='primary',
            on_click=st.session_state.__setitem__, args=(decision, (key, 'apply', selected)),
            help=tr('Preview this allocation without changing your saved target.'))
        accept = _save_target(key, decision, selected, plan, in_dialog=True, primary=not dynamic)
        close = (st.button(tr('Cancel'), key=key+'cancel') if dynamic else
                 _use_saved(key, decision, in_dialog=True))
    if apply or accept or close:
        st.rerun()


def excluded_allocation(ideal, plan, saved, pools, unit, key):
    if ideal and ideal.issues and ideal.quantities != plan.quantities:
        with st.expander(tr('Excluded allocation'), key=key+'excluded', on_change='rerun') as panel:
            if panel.open:
                contracts(pools, ideal, key+'ideal', saved=saved)
                plan_notices(ideal, pools, unit, excluded=True)
