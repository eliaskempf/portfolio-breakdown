"""Closing FX selection for an invented foreign stock across closed sessions."""
from datetime import date, timedelta

import pytest

from portfolio_app.exposure.contribution_market import ContributionMarket
from portfolio_app.performance.history_observations import Observation, ObservationStore
from portfolio_app.portfolio.holdings import DataError


FRIDAY = date(2025, 2, 7)


def saved(day, source, target, amount):
    pair = f'{source}/{target}'
    return Observation(f'invented-{source}-{target}', 'fx', pair, str(day), amount, source, target=target)


def market_with_saved(tmp_path, *quotes):
    market = ContributionMarket(tmp_path, 'EUR', observations=ObservationStore(observations=quotes))
    stamp = str(FRIDAY)
    market.series['FAKE'] = ({'currency': 'USD', 'calendar': 'XNYS', 'prices': {stamp: [100., 100.]}}, [stamp])
    market.series['USDEUR=X'] = ({'currency': 'EUR', 'calendar': '', 'prices': {stamp: [.95, .95]}}, [stamp])
    market.series['EURUSD=X'] = (None, [])
    return market


@pytest.mark.parametrize('quote', [saved(FRIDAY, 'USD', 'EUR', '.9'), saved(FRIDAY, 'EUR', 'USD', '1.11111111111111')])
def test_same_saved_rate_converts_foreign_stock_before_and_during_weekend(tmp_path, quote):
    market = market_with_saved(tmp_path, quote)
    saturday, sunday, monday = [FRIDAY + timedelta(days=n) for n in (1, 2, 3)]
    assert market.price('FAKE', FRIDAY) == pytest.approx(90)
    for day in (saturday, sunday):
        assert market.price('FAKE', day) == pytest.approx(90)
        assert market.change('FAKE', FRIDAY, day) == pytest.approx(0)
    assert market.fx('USD', monday) is None
    market.series['EURUSD=X'] = ({'currency': 'USD', 'calendar': '', 'prices': {str(monday): [1.25, 1.25]}}, [str(monday)])
    assert market.fx('USD', monday) == pytest.approx(.8)


def test_missing_scheduled_saved_close_does_not_skip_backwards_on_sunday(tmp_path):
    thursday = FRIDAY - timedelta(days=1)
    market = market_with_saved(tmp_path, saved(thursday, 'USD', 'EUR', '.9'))
    sunday = FRIDAY + timedelta(days=2)
    assert market.fx('USD', sunday) == pytest.approx(.95)
    market.series['USDEUR=X'] = (None, [])
    assert market.fx('USD', sunday) is None


def test_conflicting_saved_conversion_during_closure_is_reported(tmp_path):
    market = market_with_saved(tmp_path, saved(FRIDAY, 'USD', 'EUR', '.9'), saved(FRIDAY, 'EUR', 'USD', '2'))
    with pytest.raises(DataError, match='Conflicting direct and inverse'):
        market.fx('USD', FRIDAY + timedelta(days=1))
