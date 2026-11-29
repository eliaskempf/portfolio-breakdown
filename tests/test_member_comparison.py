"""Within-category display checks for an invented allocation."""
from dataclasses import replace

import pandas as pd

from portfolio_app.interface.views.portfolio.member_comparison import member_comparisons
from portfolio_app.portfolio.allocation import Allocation, Bucket
from portfolio_app.portfolio.strategic import bucket_paths


def test_local_mix_is_independent_of_parent_target_and_other_holdings():
    config = Allocation((Bucket('parent', 'Parent'), Bucket('mix', 'Sample mix', 'parent'),
                         Bucket('child', 'Child', 'mix')))
    positions = pd.DataFrame({
        'position_id': ['a', 'b', 'c', 'other'], 'bucket_id': ['mix', 'mix', 'child', 'parent'],
        'within_bucket_target': [.3, .4, None, None], 'current_value_reporting': [25., 35., 40., 300.],
    })
    def notes(scope='', policy=None):
        return member_comparisons(positions, config, scope, bucket_paths(config), policy_members=policy)

    baseline = notes()
    assert set(baseline) == {'a', 'b'}
    assert baseline['a'] == ('mix', 'Within Sample mix · 25.00% current · 30.00% target · -5.00 pp')
    positions.loc[3, 'current_value_reporting'] = -100.
    assert notes('parent') == baseline and notes('mix') == {}
    assert notes(policy={}) == {}
    assert '20.00% target · +5.00 pp' in notes(policy={'a': .2})['a'][1]
    positions.loc[2, 'current_value_reporting'] = float('nan')
    assert '— current · 30.00% target · —' in notes()['a'][1]
    positions.loc[2, 'current_value_reporting'] = -60.
    assert '— current' in notes()['a'][1]
    config = replace(config, buckets=(config.buckets[0], replace(config.buckets[1], allocation_mode='flexible')))
    positions = positions.loc[positions.bucket_id.ne('child')]
    assert notes() == {}
