"""Partial stock attribution keeps dates and source coverage visible."""
from streamlit.testing.v1 import AppTest


SETUP = """
from datetime import date
import pandas as pd
from portfolio_app.exposure.stock_contribution import Contribution, Estimate, Source
from portfolio_app.exposure.contribution_lifetime import Lifetime
from portfolio_app.interface.views.exposure.stock_contribution_ui import _render_lifetime, _render_period
start, middle, end = date(2025, 1, 2), date(2025, 1, 15), date(2025, 1, 29)
sources = [Source('a', 'FIRST', {}), Source('b', 'SECOND', {}), Source('c', 'THIRD', {})]
selected = pd.DataFrame({'position_id': ['a','b','c'], 'name': ['First fund','Second fund','Third fund']})
"""


def test_period_covered_subtotal_keeps_missing_fund_visible():
    app = AppTest.from_string(SETUP + """
values = {'a': Estimate(20., start, end), 'b': Estimate(-7., start, end), 'c': None}
_render_period(Contribution(None, None, None, None, values), sources, selected, {'c'}, start, end, set())
""").run()
    assert not app.exception
    assert app.metric[0].label == 'Contribution from covered sources'
    assert app.metric[0].value == '+€13.00'
    assert app.caption[0].value.startswith('2 of 3 sources')
    assert app.dataframe[0].value['Estimate'].tolist() == ['+€20.00', '-€7.00', 'Unavailable']
    assert app.dataframe[0].value['Covered period'].tolist()[-1] == 'Missing dated quantity history'


def test_period_differing_source_dates_stay_separate():
    app = AppTest.from_string(SETUP + """
values = {'a': Estimate(20., start, middle), 'b': Estimate(-7., middle, end), 'c': None}
_render_period(Contribution(None, None, None, None, values), sources, selected, {'c'}, start, end, set())
""").run()
    assert not app.exception
    assert app.metric[0].value == 'Unavailable'
    assert app.dataframe[0].value['Covered period'].tolist()[:2] == ['02 Jan – 15 Jan 2025', '15 Jan – 29 Jan 2025']


def test_lifetime_covered_source_uses_its_own_purchase_cost():
    app = AppTest.from_string(SETUP + """
values = {'a': Lifetime(Estimate(20., start, end), 100.), 'b': Lifetime(None, None, 'Missing price history'),
          'c': Lifetime(None, None, 'Missing purchases')}
_render_lifetime(values, sources, selected, end)
""").run()
    assert not app.exception
    assert [(m.label, m.value) for m in app.metric] == [('Lifetime gain from covered sources', '+€20.00'),
                                                        ('Return on covered purchase cost', '+20.00%')]
    assert app.caption[0].value.startswith('1 of 3 sources')
    assert app.dataframe[0].value['Gain'].tolist() == ['+€20.00', 'Unavailable', 'Unavailable']
