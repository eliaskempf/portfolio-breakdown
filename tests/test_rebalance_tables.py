"""Invented plans exercise presentation without personal data or live prices."""
import pandas as pd
import pytest

from portfolio_app.portfolio.allocation import Allocation, Bucket, macro_table
from portfolio_app.portfolio.rebalance_tables import allocation_table, category_budgets, portfolio_impact, position_labels, suggested_trades


@pytest.fixture
def positions():
    return pd.DataFrame([
        dict(position_id='a', name='Invented Asset', account='First', bucket_id='left', current_value_reporting=120., target_allocation=.4),
        dict(position_id='b', name='Invented Asset', account='Second', bucket_id='right', current_value_reporting=80., target_allocation=.4),
        dict(position_id='c', name='Invented Reserve', account='', bucket_id='reserve', current_value_reporting=50., target_allocation=.2),
    ])


@pytest.fixture
def config():
    return Allocation((Bucket('root', 'Growth', target=.8), Bucket('left', 'Left', 'root', .5),
                       Bucket('right', 'Right', 'root', .5), Bucket('reserve', 'Reserve', target=.2),
                       Bucket('empty', 'Future', target=0.)))


def test_trade_table_hides_identities_retains_holds_and_uses_whole_scope(positions, config):
    trades = pd.DataFrame({'position_id': ['b', 'a'], 'Trade': [30., 0.], 'After %': [100., 0.]})
    table = allocation_table(positions, trades, new_money=50., config=config)
    assert not {'position_id', 'id', 'ticker', 'portfolio'} & set(table)
    assert table.Action.tolist() == ['Hold', 'Buy', 'Hold']
    assert table['After'].sum() + 20 == 300
    assert table['After %'].sum() == pytest.approx(100 * 280 / 300)
    assert table['After %'].iloc[1] == pytest.approx(100 * 110 / 300)
    assert table.Category.tolist() == ['Growth › Left', 'Growth › Right', 'Reserve']
    buys = suggested_trades(table)
    assert len(buys) == 1
    assert buys.Account.tolist() == ['Second']
    assert 'Target %' not in buys
    assert position_labels(positions, config)['b'] == 'Invented Asset · Second · Growth › Right'


@pytest.mark.parametrize('with_position_column', [False, True])
def test_budgets_distinguish_reserved_invested_and_cash(positions, config, with_position_column):
    budgets = pd.DataFrame({'Bucket ID': ['left', 'right', 'reserve'], 'Budget': [10., 30., 0.]})
    if with_position_column:
        budgets['Position ID'] = ''  # Flexible routing can return entirely category-level budgets.
    trades = pd.DataFrame({'position_id': ['a', 'b'], 'Trade': [0., 25.]})
    result = category_budgets(budgets, trades, positions, config)
    assert 'Bucket ID' not in result
    assert result['Reserved'].sum() == 40
    assert result['Invested'].sum() == 25
    assert result['Unallocated'].sum() == 15
    empty = category_budgets(budgets, trades.iloc[:0], positions, config)
    assert empty['Invested'].sum() == 0


def test_impact_only_siblings_keeps_planned_capacity_and_cash(positions, config):
    after = positions.copy()
    after.loc[1, 'current_value_reporting'] += 30
    impact = portfolio_impact(positions, after, config, extra_cash=20).set_index('Category')
    assert set(impact.index) == {'Growth', 'Reserve', 'Future', 'Unallocated contribution'}
    assert impact['After %'].sum() == pytest.approx(100)
    assert impact.loc['Growth', 'After %'] == pytest.approx(230 / 300 * 100)
    for name in ('Growth', 'Reserve'):
        assert impact.loc[name, 'Current gap (pp)'] == pytest.approx(impact.loc[name, 'Current %'] - impact.loc[name, 'Target %'])
        assert impact.loc[name, 'Gap (pp)'] == pytest.approx(impact.loc[name, 'After %'] - impact.loc[name, 'Target %'])
    assert pd.isna(impact.loc['Unallocated contribution', 'Current gap (pp)'])
    children = portfolio_impact(positions, after, config, extra_cash=20, parent='root')
    assert children.Category.tolist() == ['Left', 'Right']
    assert children['After %'].sum() == pytest.approx(100)
    assert children['Target %'].tolist() == [50, 50]
    assert 'Unassigned' not in macro_table(positions, config).Bucket.tolist()


@pytest.mark.parametrize('value', [0., float('nan')])
def test_real_unassigned_rows_are_visible_even_with_no_known_value(positions, config, value):
    positions.loc[2, ['bucket_id', 'current_value_reporting']] = ['', value]
    result = portfolio_impact(positions, positions, config)
    assert 'Unassigned' in result.Category.tolist()
    assert 'Unassigned' in macro_table(positions, config).Bucket.tolist()
    if pd.isna(value):
        assert result['After %'].isna().all()


def test_trades_preserve_sells_and_sort_by_amount(positions):
    trades = pd.DataFrame({'position_id': ['a', 'b'], 'Trade': [-40., 40.]})
    table = allocation_table(positions, trades, new_money=0.)
    result = suggested_trades(table)
    assert result.Action.tolist() == ['Sell', 'Buy']
    assert result['Trade'].sum() == 0
    assert table['After %'].sum() == pytest.approx(100)


def test_impact_localizes_only_generated_summary_rows(positions):
    config = Allocation((Bucket('left', 'Unassigned'), Bucket('right', 'Unallocated contribution')))
    positions = positions.assign(bucket_id=['left', 'right', ''])
    translations = {'Unassigned': 'Ohne Zuordnung', 'Unallocated contribution': 'Nicht zugeteilter Anlagebetrag'}
    impact = portfolio_impact(positions, positions, config, extra_cash=5., summary_label=translations.__getitem__)
    assert impact.Category.tolist() == ['Unassigned', 'Unallocated contribution', *translations.values()]
    canonical = portfolio_impact(positions, positions, config, extra_cash=5.)
    pd.testing.assert_frame_equal(impact.drop(columns='Category'), canonical.drop(columns='Category'))
