"""Edit one futures rule without committing the rest of the targets page."""
from uuid import uuid4

import streamlit as st

from portfolio_app.derivatives.strategy_policy import Rule
from portfolio_app.interface.shared.language import format_message, localized_dialog, tr
from portfolio_app.interface.shared.list_ui import ListColumn, render_list
from portfolio_app.interface.shared.money import format_money
from portfolio_app.portfolio.holdings import DataError


def _directions():
    return {'long': tr('Long'), 'short': tr('Short'), 'gross': tr('Absolute')}


def _row(index, rule, labels, currency):
    products = [labels[k] for k in rule.products]
    condition = tr('Always') if rule.condition == 'always' else (
        ('≥ ' if rule.condition == '>=' else '> ') + format_money(rule.threshold, currency))
    if rule.kind == 'quantity':
        requirement = f'{_directions()[rule.direction]} ≥ {rule.minimum}'
    elif rule.kind == 'share':
        requirement = format_message('{product} ≥ {share:g}% of long exposure',
                                     product=products[0], share=rule.minimum)
    elif rule.kind == 'max_share':
        requirement = format_message('{product} ≤ {share:g}% of long exposure',
                                     product=products[0], share=rule.maximum)
    elif rule.kind == 'turnover':
        requirement = format_message('Contracts traded ≤ {count}', count=rule.maximum)
    elif rule.kind == 'improvement':
        requirement = format_message('Leverage improvement ≥ {points:g} pp', points=rule.minimum)
    else:
        requirement = format_message('{product} ≥ {count} × other long contracts',
                                     product=products[0], count=rule.minimum)
    return dict(id=str(index), requirement=requirement, products=', '.join(products) or tr('All managed futures'),
                condition=condition)


def _products(rule, labels, kind, key):
    if kind in ('turnover', 'improvement'):
        return ()
    primary = None
    if kind != 'quantity':
        index = list(labels).index(rule.products[0]) if rule.required_products == 2 else 0
        primary = st.selectbox(tr('Primary product'), list(labels), format_func=labels.get,
                               index=index, key=key+'primary')
    selected = rule.products[1:] if rule.required_products == 2 else rule.products
    options = [i for i in labels if i != primary]
    products = st.multiselect(tr('Other products') if primary else tr('Products'), options,
                              default=[i for i in selected if i != primary],
                              format_func=labels.get, key=key+'products')
    return (primary, *products) if primary else tuple(products)


def _fields(rule, labels, currency, key):
    kinds = {'quantity': tr('Minimum contracts'), 'share': tr('Minimum exposure share'),
             'max_share': tr('Maximum exposure share'), 'ratio': tr('Contract ratio'),
             'turnover': tr('Maximum turnover'), 'improvement': tr('Minimum improvement')}
    kind = st.segmented_control(tr('Rule type'), list(kinds), format_func=kinds.get,
                                default=rule.kind, required=True, key=key+'kind')
    direction = 'long'
    products = _products(rule, labels, kind, key)
    minimum = maximum = None
    if kind == 'quantity':
        directions = _directions()
        direction = st.segmented_control(tr('Count'), list(directions), format_func=directions.get,
                                         default=rule.direction, required=True, key=key+'direction')
        minimum = st.number_input(tr('Required contracts'), min_value=1,
                                  value=rule.minimum if rule.kind == kind else 1, key=key+'quantity')
    elif kind == 'share':
        minimum = st.number_input(tr('Minimum share (%)'), min_value=.01, max_value=100.,
                                  value=float(rule.minimum) if rule.kind == kind else 50., key=key+'share')
        st.caption(tr('Requires a long position in the primary product. Its share uses the combined long notional of the selected products.'))
    elif kind == 'max_share':
        maximum = st.number_input(tr('Maximum share (%)'), min_value=0., max_value=100.,
                                  value=float(rule.maximum) if rule.kind == kind else 50., key=key+'max_share')
        st.caption(tr('Caps the primary product’s share of combined long notional. The group may be empty.'))
    elif kind == 'turnover':
        maximum = st.number_input(tr('Maximum contracts traded'), min_value=0,
                                  value=rule.maximum if rule.kind == kind else 1, key=key+'turnover')
        st.caption(tr('Counts buys and sells across all managed futures. Selling one and buying three counts as four.'))
    elif kind == 'improvement':
        minimum = st.number_input(
            tr('Minimum improvement (percentage points)'), min_value=.01,
            value=float(rule.minimum) if rule.kind == kind else 1., key=key+'improvement',
            help=tr('A change from 1.24× to 1.25× towards a 1.30× target improves the gap by one point. '
                    'If keeping the contracts violates another hard constraint, corrective trades are allowed.'))
        st.caption(tr('Compares final leverage with keeping current contracts after the same contribution.'))
    else:
        minimum = st.number_input(tr('Primary contracts per other long contract'), min_value=1,
                                  value=rule.minimum if rule.kind == kind else 2, key=key+'ratio')
    when = {'always': tr('Always'), '>': '>', '>=': '≥'}
    condition = st.segmented_control(tr('Desired futures notional'), list(when), format_func=when.get,
                                     default=rule.condition, required=True, key=key+'when',
                                     help=tr('The positive exposure gap after estimated purchases and fixed futures, before rounding.'))
    threshold = 0.
    if condition != 'always':
        threshold = st.number_input(tr('Threshold')+f' ({currency})', min_value=0.,
                                    value=float(rule.threshold), key=key+'threshold')
    return Rule(products, minimum, condition, threshold, direction, kind, maximum)


def edit_rules(rules, labels, currency, key, commit):
    selection = key+'rule_selection'
    if rules:
        rows = [_row(i, rule, labels, currency) for i, rule in enumerate(rules)]
        columns = [ListColumn('requirement', tr('Requirement')), ListColumn('products', tr('Products')),
                   ListColumn('condition', tr('Desired futures notional'))]
        render_list(rows, columns, key=key+'rules', context=key, title=tr('Advanced rules'),
                    on_open=lambda event: st.session_state.__setitem__(selection, int(event['id'])))
    st.button(tr('Add rule'), key=key+'add_rule', icon=':material/add:',
              on_click=st.session_state.__setitem__, args=(selection, None))
    if selection not in st.session_state:
        return
    index = st.session_state[selection]
    adding = index is None
    rule = Rule((), 1) if adding else rules[index]
    draft = st.session_state.setdefault(selection+'_draft', uuid4().hex)
    confirm = draft+'confirm'

    def close():
        for field in (selection, selection+'_draft', confirm):
            st.session_state.pop(field, None)

    def show():
        changed = _fields(rule, labels, currency, draft)
        if st.session_state.get(confirm):
            st.warning(tr('Delete this rule from futures targets?'))
            st.write(rows[index]['requirement'], '·', rows[index]['products'], '·', rows[index]['condition'])
            with st.container(horizontal=True):
                st.button(tr('Back'), key=draft+'back', on_click=st.session_state.pop, args=(confirm, None))
                if not st.button(tr('Delete rule'), key=draft+'delete', type='primary'):
                    return
            updated = rules[:index] + rules[index+1:]
        else:
            feedback = st.empty()
            with st.container(horizontal=True):
                save = st.button(tr('Save rule'), type='primary', key=draft+'save')
                if st.button(tr('Cancel'), key=draft+'cancel'):
                    close()
                    st.rerun()
                if not adding:
                    st.button(tr('Delete rule'), key=draft+'ask', icon=':material/delete:',
                              on_click=st.session_state.__setitem__, args=(confirm, True))
            if not save:
                return
            if len(changed.products) < changed.required_products:
                feedback.warning(tr('Select at least one product.') if changed.kind == 'quantity'
                                 else tr('Select at least one other product.'))
                return
            updated = (*rules, changed) if adding else (*rules[:index], changed, *rules[index+1:])
        try:
            commit(updated)
        except DataError as error:
            st.warning(tr(str(error)))
            return
        close()
        st.rerun()

    localized_dialog('Add rule' if adding else 'Edit rule', width='large', on_dismiss=close)(show)()
