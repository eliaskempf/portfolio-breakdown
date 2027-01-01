"""Allocation display of invented strategies, independent of their source legs."""

import pandas as pd
import pytest

from portfolio_app.derivatives.option_presentation import option_combinations
from portfolio_app.exposure.exposure_target_presentation import market_target_hierarchy
from portfolio_app.exposure.exposure_targets import ExposureTargets
from portfolio_app.exposure.portfolio_exposure import PortfolioExposure
from portfolio_app.portfolio.allocation import Allocation, Bucket
from portfolio_app.portfolio.strategic import allocation_positions, strategic_summary, strategic_tree

CONFIG = Allocation((Bucket('options', 'Options', target=1.),))


def spread(amounts=(500., -300.), strategy='spread'):
    return pd.DataFrame([
        dict(position_id=f'{strategy}-{i}', instrument_type='option', strategy_id=strategy,
             option_strategy_name='Synthetic spread', name=f'Synthetic contract {i}', bucket_id='options',
             current_value_reporting=value, shares=1., within_bucket_target=target)
        for i, (value, target) in enumerate(zip(amounts, (.6, .4)))
    ])


@pytest.mark.parametrize('amounts', [(500., -300.), (1750., -1000.), (-500., 300.)])
def test_one_signed_strategy_in_chart_and_allocation_views(amounts):
    source = spread(amounts)
    original = source.copy()
    grouped = allocation_positions(source, option_combinations(source))
    total = sum(amounts)
    chart = strategic_tree(grouped, CONFIG, 'options')
    assert chart.loc[chart.kind.eq('holding'), 'label'].tolist() == ['Synthetic spread']
    assert chart.iloc[0].value == total
    for scope, flat in [('', False), ('', True), ('options', False), ('options', True)]:
        table = strategic_summary(grouped, CONFIG, scope, flat=flat, hierarchy=not flat, identities=True)
        members = table.loc[table.position_id.ne('')]
        assert members.position_id.tolist() == ['spread-0']
        assert members.Category.item() == 'Synthetic spread'
        assert members.Value.item() == total
        assert members['Target (%)'].item() == 100
        if total > 0:
            assert members['Current (%)'].item() == 100
        else:
            assert pd.isna(members['Current (%)'].item())
    pd.testing.assert_frame_equal(source, original)


def test_separate_same_named_strategies_single_contract_and_unknown_exposure():
    source = pd.concat([spread((500., None)), spread(strategy='other'),
                        spread(strategy='single').iloc[:1]], ignore_index=True)
    groups = option_combinations(source)
    grouped = allocation_positions(source, groups)
    assert grouped.position_id.tolist() == ['spread-0', 'other-0', 'single-0']
    assert grouped.name.iloc[-1] == 'Synthetic contract 0'
    known = allocation_positions(source, groups, known_only=True).set_index('position_id')
    table = strategic_summary(grouped, CONFIG, flat=True, identities=True,
                              known_exposure=known.current_value_reporting).set_index('position_id')
    assert table['Current (%)'].isna().all()
    assert pd.isna(table.at['spread-0', 'Value'])
    assert table.at['spread-0', 'Known exposure'] == 500
    assert table.at['other-0', 'Value'] == 200
    assert table.Category.nunique() == 3


def test_strategy_exposure_target_includes_both_source_positions():
    source = spread()
    groups = option_combinations(source)
    rows = source.rename(columns={'position_id': 'source_position_id',
                                  'current_value_reporting': 'market_exposure_reporting'}).assign(status='', asset_name='Synthetic stock')
    result = PortfolioExposure(pd.DataFrame(), rows, 200., 0., 0., 200., (), True)
    targets = ExposureTargets(1., 'composition', {'options': 1.}, version=3, universe='market',
                              weights='mixed', members={'options': {'spread-0': .7, 'spread-1': .3}})
    composition = strategic_summary(allocation_positions(source, groups), CONFIG, hierarchy=True).rename(
        columns={'Value': 'Exposure', 'Current (%)': '% of exposure'})
    table = market_target_hierarchy(result, targets, CONFIG, composition, combinations=groups)
    position = table.loc[table.position_id.ne('')].iloc[0]
    assert position['Target exposure'] == 200
    assert position['Target (%)'] == 100
    assert position['Gap (pp)'] == 0


def test_strategy_filter_funded_asset_and_preview_preserve_signed_details():
    from portfolio_app.derivatives.option_presentation import option_filter_members, strategy_positions, strategy_sources
    from portfolio_app.exposure.exposure_tables import asset_exposure_table, asset_source_values

    positions = spread().assign(id=['long', 'short'])
    assert option_filter_members(positions) == {'long': ('long', 'short')}
    assert strategy_positions(positions).current_value_reporting.tolist() == [200]
    rows = pd.DataFrame(dict(asset_id=['long', 'short'], asset_name=positions.name,
                            value=[500., -300.], ticker='', direct_or_indirect='option',
                            source_position_id=positions.position_id))
    funded = strategy_sources(rows, positions, funded=True)
    assert funded.asset_id.nunique() == 1
    assert funded.asset_name.unique().tolist() == ['Synthetic spread']
    assert funded.source_position_id.tolist() == positions.position_id.tolist()
    preview = strategy_sources(funded, positions)
    assert asset_exposure_table(preview).Sources.tolist() == ['1 position']
    assert asset_source_values(preview).Value.tolist() == [200]
    assert rows.asset_id.tolist() == ['long', 'short']


def test_strategy_comparison_keeps_both_legs_in_history_scope():
    from types import SimpleNamespace
    from portfolio_app.portfolio.strategic import strategic_performance
    calls = []

    def evaluate(rows, category):
        calls.append(tuple(rows.position_id))
        return SimpleNamespace(capital=200, amount=20, coverage=1, status='Complete'), .1

    table = strategic_performance(spread(), CONFIG, 'options', evaluate=evaluate)
    assert calls == [('spread-0', 'spread-1')]
    assert table.Category.tolist() == ['Synthetic spread']


@pytest.mark.parametrize('market', [False, True])
@pytest.mark.parametrize('flat', [False, True])
def test_expandable_allocation_legs_share_the_scope_denominator(market, flat):
    from portfolio_app.interface.views.portfolio.strategic_ui import _allocation_legs

    source = spread().assign(contracts=[1, -1])
    other = spread((800., 0.), strategy='other').assign(instrument_type='equity')
    scope = pd.concat([source, other], ignore_index=True)
    rows = _allocation_legs(scope, option_combinations(scope), market=market, flat=flat)['spread-0']
    assert [r['position_id'] for r in rows] == ['spread-0', 'spread-1']
    assert [r['Exposure' if market else 'Value'] for r in rows] == [500, -300]
    assert [r['% of exposure' if market else 'Current (%)'] for r in rows] == [50, -30]
    assert '-1' in rows[1]['Assigned category' if flat else 'Account']
    assert not any('Target (%)' in row for row in rows)
    scope.loc[0, 'current_value_reporting'] = float('nan')
    rows = _allocation_legs(scope, option_combinations(scope), market=market, flat=flat)['spread-0']
    assert rows[0]['Exposure' if market else 'Value'] is None
    assert rows[1]['% of exposure' if market else 'Current (%)'] is None
