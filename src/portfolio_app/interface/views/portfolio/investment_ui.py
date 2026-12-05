"""Read-only investment previews using a saved category's capital targets."""
from hashlib import sha256
import math

import streamlit as st

from portfolio_app.interface.shared.currency_display import money, money_label, reporting_currency
from portfolio_app.interface.shared.input_cache import cached_input
from portfolio_app.interface.shared.planning_ui import show_plan_error
from portfolio_app.interface.views.portfolio.category_plan_ui import category_plan_options
from portfolio_app.interface.views.portfolio.rebalance_results_ui import render_trades, show_table
from portfolio_app.portfolio.category_rebalancing import category_plan, covered_members
from portfolio_app.portfolio.rebalance_tables import portfolio_impact
from portfolio_app.portfolio.rebalancing import RebalanceError, TargetSplitError, fixed_cash
from portfolio_app.portfolio.strategic import bucket_positions, category_labels


def funding_choice(accounts):
    labels = {'': 'Outside contribution', **{key: f'{a.name} · {a.denomination}' for key, a in accounts.items()}}
    key = 'planning_invest_source'
    if st.session_state.get(key) not in labels:
        st.session_state.pop(key, None)
    return st.radio('Funding source', list(labels), format_func=labels.get, index=None,
                    key=key, horizontal=True)


def render_category_investment(capital, config, *, purchase_ids, accounts):
    names = category_labels(config)
    key = 'planning_invest_category'
    if st.session_state.get(key) not in names:
        st.session_state.pop(key, None)
    category_col, amount_col, options_col = st.columns([3, 2, 1], vertical_alignment='bottom')
    scope = category_col.selectbox('Category', sorted(names, key=names.get), format_func=names.get,
                                   index=None, placeholder='Choose a category', key=key)
    if scope is None:
        return
    amount = amount_col.number_input(money_label('Amount to invest'), min_value=.01, value=500., step=100.,
                                     key='planning_invest_amount')
    positions = bucket_positions(capital, config, scope)
    if positions.empty:
        st.info('Add positions to this category before planning.')
        return
    if purchase_ids is None:
        purchase_ids = positions.position_id.tolist()
    if not (positions.position_id.isin(purchase_ids) & ~fixed_cash(positions)).any():
        st.info('This category has no investments available to buy.')
        return
    positions, options = category_plan_options(positions, config, scope, 'contribution', amount, options_col,
                                               purchase_ids=purchase_ids)
    if positions.empty:
        return
    options['purchase_ids'] = tuple(sorted(set(purchase_ids).intersection(positions.position_id)))
    covered = covered_members(positions, purchase_ids)
    weight_scope = names[scope] if covered.all() else 'holdings covered by targets'
    whole_cap = bool(options['max_allocations']) and options['cap_scope'] == 'portfolio'
    by_level = st.toggle('Plan by level', key='planning_invest_by_level',
                         help='Review category budgets and choose how to distribute each one.')
    source = None if accounts else ''
    funding_status = None
    if whole_cap:
        total = capital.current_value_reporting.sum(skipna=False)
        if not math.isfinite(total) or total <= 0:
            st.info('Whole-portfolio caps require a complete, positive capital valuation.')
            return
        options['portfolio_value'] = float(total)
        if accounts and not by_level:
            source = funding_choice(accounts)
            funding_status = st.empty()
            if source is None:
                st.caption('Choose funding to calculate the whole-portfolio cap.')
    fields = ['position_id', 'name', 'account', 'bucket_id', 'within_bucket_target', 'shares',
              'current_value_reporting', 'fixed_cash']
    signature = sha256((repr((config, scope, options, reporting_currency()))
                        + positions.filter(items=fields).to_json(double_precision=15)).encode()).hexdigest()
    if by_level:
        from portfolio_app.interface.views.portfolio.level_plan_ui import render_level_plan
        if accounts:
            source = funding_choice(accounts)
            if source is None:
                st.caption('Choose how to fund this contribution.')
                return
        if source and source in set(positions.position_id) and config.children(scope):
            st.caption('Category budgets assume the available funding is used. Portfolio impact uses proposed purchases.')
        if not covered.all():
            separate = positions.loc[~covered, 'current_value_reporting'].sum(skipna=False)
            st.caption(f'Separately managed capital · {money(separate)}')
        level_options = {key: value for key, value in options.items()
                         if key not in {'mode', 'amount', 'category_tolerance', 'portfolio_value'}}
        level_options.update(macro_tolerance=options['category_tolerance'], investment_preview=True, funding=source or None)
        funding_values = capital.loc[capital.position_id.eq(source), 'current_value_reporting'].tolist() if source else []
        render_level_plan(positions, config, scope, amount, level_options, entry='invest', portfolio=capital,
                          signature=(signature, source, tuple(funding_values)))
        return
    if st.button('Calculate plan', key='planning_invest_calculate', type='primary',
                 disabled=whole_cap and source is None):
        st.session_state['planning_invest_request'] = signature
    if st.session_state.get('planning_invest_request') != signature or (whole_cap and source is None):
        return

    results = st.container()
    impact = st.expander('Portfolio impact', key='planning_invest_impact', on_change='rerun')
    with impact:
        if accounts and not whole_cap:
            source = funding_choice(accounts)
        elif not accounts:
            st.caption('Outside contribution')
        if funding_status is None:
            funding_status = st.empty()

    def solve(funding):
        return category_plan(positions, config, scope, **options, investment_preview=True,
                             funding_position=funding)

    # A source outside the scope changes the optimization only for portfolio-relative caps.
    in_scope = source in set(positions.position_id)
    funded = bool(source and (in_scope or whole_cap))
    def preview():
        return cached_input('category_investment_plan', signature, lambda: solve(None), immutable=True)

    try:
        if funded:
            # All out-of-scope accounts have the same portfolio cap denominator.
            basis = source if in_scope else ('tracked',)
            plan = cached_input('funded_category_investment_plan', (signature, basis),
                                lambda: solve(source), immutable=True)
        else:
            plan = preview()
        invested = plan.new_money - plan.unallocated_cash
        if source:
            balances = capital.loc[capital.position_id.eq(source), 'current_value_reporting']
            if len(balances) != 1 or not math.isfinite(balances.iloc[0]):
                raise RebalanceError('The account needs a known posted balance and reporting-currency valuation.')
            remaining = balances.iloc[0] - invested
            if remaining < -.000001:
                raise RebalanceError(f'The account is short by {money(-remaining)}.')
            funding_status.caption(f'{accounts[source].name} after purchases · {money(remaining)}')
    except RebalanceError as exc:
        if not source or isinstance(exc, TargetSplitError):
            with results:
                show_plan_error(exc, config, informational=True, budget_key='planning_invest_by_level')
            return
        funding_status.warning(str(exc))
        source = None
        try:
            plan = preview()
        except RebalanceError as original_error:
            with results:
                show_plan_error(original_error, config, informational=True, budget_key='planning_invest_by_level')
            return
        results.caption('Category preview · outside contribution assumed')
    invested = plan.new_money - plan.unallocated_cash

    with results:
        st.caption(f'Purchases {money(invested)} · Unused budget {money(plan.unallocated_cash)}')
        table = plan.table.rename(columns={'name': 'Investment', 'account': 'Account'})
        render_trades(table[['Investment', 'Account', 'Action', 'Trade', 'Current', 'After']])
        st.markdown('**Category allocation**')
        if config.flexible(scope):
            node = next(category for category in config.buckets if category.id == scope)
            target = f'{node.target:.1%} of {names.get(node.parent, "Portfolio")}' if node.target is not None else 'unspecified'
            st.caption(f'{node.name} · shared target {target}')
        if not covered.all():
            separate = positions.loc[~covered, 'current_value_reporting'].sum(skipna=False)
            st.caption(f'Separately managed capital · {money(separate)}')
        weights = table[['Investment', 'Account', 'Current %', 'After %', 'Target %']]
        if config.children(scope):
            scoped_after = positions.assign(current_value_reporting=positions.position_id.map(
                plan.table.set_index('position_id').After))
            participating = covered | positions.bucket_id.ne(scope)
            allocation = portfolio_impact(positions.loc[participating], scoped_after.loc[participating], config, parent=scope)
            show_table(allocation.rename(columns={'Category': 'Category or investment'}),
                       scope=names[scope] if participating.all() else weight_scope)
            with st.expander('Investment weights'):
                show_table(weights, scope=names[scope] if covered.all() else 'covered holdings in its parent')
        else:
            show_table(weights, scope=weight_scope)
        for note in plan.priority_notes:
            st.caption(note)
    if impact.open and source is not None:
        with impact:
            after = capital.copy()
            after['current_value_reporting'] += after.position_id.map(plan.table.set_index('position_id').Trade).fillna(0.)
            if source:
                after.loc[after.position_id.eq(source), 'current_value_reporting'] -= invested
            extra = plan.unallocated_cash if source == '' else 0.
            total = after.current_value_reporting.sum(skipna=False) + extra
            st.metric('Planned portfolio capital', money(total, missing='Unknown'))
            show_table(portfolio_impact(capital, after, config, extra_cash=extra))
