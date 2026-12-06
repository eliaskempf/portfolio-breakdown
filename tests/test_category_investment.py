"""Invented stock groups and cash accounts for read-only capital planning."""
from dataclasses import replace

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from list_helpers import list_frame
from portfolio_app.interface.views.portfolio import investment_ui
from portfolio_app.portfolio.allocation import Allocation, Bucket
from portfolio_app.portfolio.category_rebalancing import category_plan
from test_bank_accounts import bank
from test_ui import by_label


def example():
    config = Allocation((Bucket('stocks', 'Stocks', target=.25), Bucket('other', 'Other', target=.70),
                         Bucket('cash', 'Cash', target=.05)))
    rows = pd.DataFrame([
        dict(position_id=key, id=key, name=key, account='Invented account', bucket_id=category,
             shares=1., current_value_reporting=value, fixed_cash=key == 'savings',
             within_bucket_target=target, target_allocation=target)
        for key, category, value, target in [
            ('A', 'stocks', 13000., .6), ('B', 'stocks', 7000., .4),
            ('other', 'other', 75000., 1.), ('savings', 'cash', 5000., float('nan'))]])
    return rows, config


def test_budget_caps_and_internal_funding():
    rows, config = example()
    options = dict(amount=5000., investment_preview=True, cap_scope='portfolio',
                   max_allocations={'A': .14, 'B': .08}, portfolio_value=100000.)
    outside = category_plan(rows, config, 'stocks', **options)
    tracked = category_plan(rows, config, 'stocks', funding_position='savings', **options)
    assert outside.table.Trade.tolist() == [1700., 1400.]
    assert tracked.table.Trade.tolist() == [1000., 1000.]
    assert (outside.unallocated_cash, tracked.unallocated_cash) == (1900., 3000.)
    rows.loc[rows.position_id.eq('savings'), 'bucket_id'] = 'stocks'
    inside = category_plan(rows, config, 'stocks', funding_position='savings', **options)
    assert inside.table.After.tolist() == [14000., 8000., 3000.]
    assert inside.table['After %'].tolist() == [56., 32., 12.]
    assert inside.table.Trade.tolist() == [1000., 1000., 0.]


@pytest.mark.parametrize('backing', [200., 1000.])
def test_separately_managed_future_keeps_capital_and_excludes_it_from_member_targets(backing):
    rows, config = example()
    rows = rows.iloc[:3].copy()
    rows['bucket_id'] = 'stocks'
    rows['current_value_reporting'] = [500., 300., backing]
    rows['within_bucket_target'] = [.6, .4, float('nan')]
    options = dict(amount=100., investment_preview=True, purchase_ids=['A', 'B'], position_tolerance=0.)
    plan = category_plan(rows, config, 'stocks', **options)
    assert plan.table.Trade.tolist() == [40., 60., 0.]
    assert plan.table.After.sum() == 900. + backing
    assert plan.table['After %'].iloc[:2].tolist() == [60., 40.]
    assert plan.table['Gap (pp)'].iloc[:2].tolist() == [0., 0.]
    assert pd.isna(plan.table['After %'].iloc[2])
    assert plan.target_rms == pytest.approx(0.)
    flexible = replace(config, buckets=(replace(config.buckets[0], allocation_mode='flexible',
                                                 buy_priority=('B', 'A')), *config.buckets[1:]))
    assert category_plan(rows, flexible, 'stocks', **options).table.Trade.tolist() == [0., 100., 0.]
    capped = category_plan(rows, config, 'stocks', eligible_ids=['A'], cap_scope='bucket',
                           max_allocations={'A': .5}, **options)
    assert capped.table.Trade.iloc[0] == (0. if backing == 200. else 100.)


def test_in_scope_funding_changes_target_mix_and_preserves_group_priorities():
    rows, config = example()
    rows.loc[rows.position_id.eq('savings'), 'bucket_id'] = 'stocks'
    neutral = category_plan(rows, config, 'stocks', amount=5000, investment_preview=True)
    funded = category_plan(rows, config, 'stocks', amount=5000, investment_preview=True, funding_position='savings')
    assert neutral.table.Trade.tolist() != funded.table.Trade.tolist()
    assert funded.table.Trade.tolist() == [2000., 3000., 0.]
    assert funded.table.After.tolist() == [15000., 10000., 0.]
    cfg = Allocation((replace(config.buckets[0], allocation_mode='flexible', buy_priority=('B','A'),
                              sell_priority=('A','B')), *config.buckets[1:]))
    plan = category_plan(rows, cfg, 'stocks', amount=5000, investment_preview=True, funding_position='savings')
    assert plan.table.Trade.tolist() == [0., 5000., 0.]
    assert plan.table['Target %'].isna().all()


def launch_investment(rows, config, accounts):
    app = AppTest.from_string(
        "import streamlit as st\n"
        "from portfolio_app.interface.views.portfolio.investment_ui import render_category_investment\n"
        "rows, config, accounts = st.session_state['fixture']\n"
        "render_category_investment(rows, config, purchase_ids=['A','B','other'], accounts=accounts)"
    )
    app.session_state['fixture'] = (rows, config, accounts)
    app.run()
    by_label(app.selectbox, 'Category').set_value('stocks').run()
    by_label(app.number_input, 'Amount to invest (EUR)').set_value(5000.).run()
    return app


def test_fixed_cash_and_future_have_independent_denominators():
    rows, config = example()
    rows['bucket_id'] = 'stocks'
    rows['current_value_reporting'] = [500., 300., 200., 200.]
    rows['within_bucket_target'] = [.5, .3, float('nan'), float('nan')]
    plan = category_plan(rows, config, 'stocks', amount=100., investment_preview=True,
                         purchase_ids=['A','B'], eligible_ids=['A','B'], position_tolerance=0.)
    assert plan.table.After.sum() == 1300.
    assert plan.table['After %'].iloc[3] == pytest.approx(100*200/1100)
    assert pd.isna(plan.table['After %'].iloc[2])
    assert plan.table['After %'].sum() == pytest.approx(100.)


def test_funding_projection_reuses_stock_plan_and_explains_shortfall(monkeypatch):
    calls = []
    def counted(*args, **kwargs):
        calls.append(kwargs.get('funding_position'))
        return category_plan(*args, **kwargs)
    monkeypatch.setattr(investment_ui, 'category_plan', counted)
    rows, config = example()
    app = launch_investment(rows, config, {'savings': bank('savings')})
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception and not app.error
    assert sorted(list_frame(app, 'Suggested trades').Trade) == [2000., 3000.]
    app.session_state['planning_invest_impact'] = True
    app.run()
    by_label(app.radio, 'Funding source').set_value('').run()
    assert by_label(app.metric, 'Planned portfolio capital').value == '€105,000.00'
    by_label(app.radio, 'Funding source').set_value('savings').run()
    assert by_label(app.metric, 'Planned portfolio capital').value == '€100,000.00'
    assert any('€0.00' in x.value for x in app.caption)
    for balance, message in [(4000., '€1,000.00'), (float('nan'), 'known posted balance')]:
        changed = rows.copy()
        changed.loc[changed.position_id.eq('savings'), 'current_value_reporting'] = balance
        app.session_state['fixture'] = (changed, config, {'savings': bank('savings')})
        app.run()
        assert not app.exception and any(message in x.value for x in app.warning)
        assert not app.metric
        assert len(list_frame(app, 'Suggested trades')) == 2
    assert calls == [None]
    assert rows.current_value_reporting.tolist() == [13000., 7000., 75000., 5000.]


@pytest.mark.parametrize('tracked', [False, True])
def test_portfolio_cap_requests_funding_only_with_tracked_accounts(tracked):
    rows, config = example()
    accounts = {'savings': bank('savings')} if tracked else {}
    app = launch_investment(rows, config, accounts)
    by_label(app.toggle, 'Temporary allocation caps').set_value(True).run()
    by_label(app.selectbox, 'Cap denominator').set_value('portfolio').run()
    key = next(k for k in app.session_state.to_dict() if k.startswith('rebalance_category_cap_rows_'))
    app.session_state[key] = {'edited_rows': {0: {'Maximum %': 14.}, 1: {'Maximum %': 8.}},
                              'added_rows': [], 'deleted_rows': []}
    app.run()
    assert not app.exception
    assert by_label(app.button, 'Calculate plan').disabled == tracked
    if tracked:
        by_label(app.radio, 'Funding source').set_value('savings').run()
    else:
        assert not app.radio
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception and not app.error
    app.session_state['planning_invest_impact'] = True
    app.run()
    trades = list_frame(app, 'Suggested trades').set_index('Investment')
    assert trades.Trade.to_dict() == ({'A':1000., 'B':1000.} if tracked else {'A':1700., 'B':1400.})
    assert by_label(app.metric, 'Planned portfolio capital').value == ('€100,000.00' if tracked else '€105,000.00')
    if tracked:
        assert any('after purchases · €3,000.00' in item.value for item in app.caption)


def test_partial_split_with_fixed_cash_explains_the_actual_limit_once():
    rows, config = example()
    rows.loc[rows.position_id == 'savings', 'bucket_id'] = 'stocks'
    rows.loc[rows.position_id == 'A', 'within_bucket_target'] = float('nan')
    accounts = {'savings': bank('savings')}
    app = launch_investment(rows, config, accounts)
    by_label(app.button, 'Calculate plan').click().run()
    app.session_state['planning_invest_impact'] = True
    app.run()
    by_label(app.radio, 'Funding source').set_value('savings').run()
    assert any('Stocks' in item.value and 'up to 100%' in item.value for item in app.info)
    assert not app.warning and not app.exception
    assert by_label(app.button, 'Review targets')

    rows.loc[rows.position_id == 'A', 'within_bucket_target'] = .4
    app.session_state['fixture'] = rows, config, accounts
    app.run()
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.error and not app.exception
    assert any('Purchases' in caption.value for caption in app.caption)


def test_funded_split_explanation_uses_actual_before_balances():
    from portfolio_app.portfolio.level_planning import LevelPlanner, LevelRules
    from test_level_planning import example as level_example

    rows, cfg = level_example()
    rows['current_value_reporting'] = [0.,1000.,500.,500.]
    rows['fixed_cash'] = [False, True, False, False]
    planner = LevelPlanner(rows, cfg, '', 500., eligible_ids=['a1','b1','b2'], investment_preview=True, funding='a2')
    draft = planner.distribute(planner.empty, '', LevelRules())
    app = AppTest.from_string(
        "import streamlit as st\nfrom portfolio_app.interface.views.portfolio.level_plan_ui import _allocation_details\n"
        "_allocation_details(*st.session_state['split'], key='details_open')")
    app.session_state['details_open'] = True
    app.session_state['split'] = (planner, draft)
    app.run()
    assert not app.exception
    values = app.dataframe[0].value
    assert values['Before (%)'].tolist() == [50.,50.]
    assert values['If allocated (%)'].tolist() == [50.,50.]
