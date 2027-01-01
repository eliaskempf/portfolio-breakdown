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
