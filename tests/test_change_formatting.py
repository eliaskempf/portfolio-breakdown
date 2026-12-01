"""Change presentation retains numeric values, signs, zero and unknowns."""
import pandas as pd
import pytest
from portfolio_app.interface.shared.number_format import annualized_qualifiers, signed_number, return_percent, change_columns


@pytest.mark.parametrize('value,expected', [(12.5,'▲ 12.50%'),(-12.5,'▼ 12.50%'),(0,'0.00%'),(-0.,'0.00%'),(None,'—'),(float('nan'),'—'),(float('inf'),'—')])
def test_return_direction(value,expected):
    assert return_percent(value) == expected


def test_grid_formatting_keeps_numeric_sorting_and_ordinary_percentages():
    frame=pd.DataFrame({'Performance':[10.,-2.,0.], 'Allocation %':[10.,20.,70.], 'Gap (pp)':[-1.,0.,1.]})
    styled=change_columns(frame,percent=['Performance'],points=['Gap (pp)'])
    pd.testing.assert_frame_equal(styled.data,frame)
    assert styled._display_funcs[(1,0)](-2.) == '▼ 2.00%'
    assert styled._display_funcs[(0,2)](-1.) == '-1.00'
    assert styled._display_funcs[(1,2)](0.) == '0.00'
    assert styled._display_funcs[(2,2)](1.) == '+1.00'


@pytest.mark.parametrize('value,expected', [(2, '+2.00 pp'), (-2, '-2.00 pp'), (-0., '0.00 pp'), (float('nan'), '—')])
def test_signed_spread(value, expected):
    assert signed_number(value, suffix=' pp') == expected


@pytest.mark.parametrize('rate,days,estimated,interval,estimate', [
    (None, 0, True, '', False),
    (None, 40, True, '', False),
    (float('nan'), 12, True, '', False),
    (0., 1, False, '1 day.', False),
    (-.1, 364, True, '364 days.', True),
    (.1, 365, True, '', True),
])
def test_annualized_rate_qualifiers(rate, days, estimated, interval, estimate):
    help_text = annualized_qualifiers(rate, days, estimated)
    assert ('short interval' in help_text) == bool(interval)
    if interval:
        assert interval in help_text
    assert ('Estimated return' in help_text) == estimate
