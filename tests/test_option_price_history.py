"""Price history for the current ratio is independent from personal trading history."""
from dataclasses import replace

import pytest

from test_options import LOW, HIGH
from portfolio_app.derivatives.option_price_history import OptionPriceHistory, premium_history
from portfolio_app.market.history import HistoryResult


LEGS = ((replace(LOW, provider_symbol='SYNLOW'), 2), (replace(HIGH, provider_symbol='SYNHIGH'), -2))
A = HistoryResult(('2025-01-03T00:00:00+01:00', '2025-01-06', '2025-01-07'), (35., 34., 31.), 'USD', 'fresh')
B = HistoryResult(('2025-01-03', '2025-01-07', '2025-01-08'), (15., 11., 10.), 'USD', 'fresh')


@pytest.mark.parametrize('lots,expected', [((2, -2), (20., 20.)), ((-3, 3), (-20., -20.)), ((2, -4), (5., 9.))])
def test_local_close_intersection_and_signed_ratio(lots, expected):
    legs = tuple((c, n) for (c, _), n in zip(LEGS, lots))
    series = premium_history(legs, [A, B])
    assert series.dates == ('2025-01-03', '2025-01-07')
    assert series.prices == expected
    assert series.currency == 'USD' and series.status == 'fresh'


def test_unavailable_mixed_stale_and_nonoverlapping_contracts():
    for other in (HistoryResult(), replace(B, currency='GBP'), replace(B, dates=('2025-01-08',), prices=(10.,))):
        series = premium_history(LEGS, [A, other])
        assert not series.prices and series.status == 'unavailable' and series.note
    assert premium_history(LEGS, [A, replace(B, status='stale')]).status == 'stale'
    assert premium_history(((HIGH, 1),), [B]).prices == B.prices
    with pytest.raises(ValueError):
        premium_history(((LOW, 1), (replace(HIGH, multiplier=10), -1)), [A, B])


def test_first_visit_schedules_each_contract_and_waits_for_both():
    class Source:
        waiting = True

        def snapshot(self, symbol, period, **options):
            requests.append((symbol, period))
            if symbol == 'SYNLOW' and self.waiting:
                return HistoryResult(), True
            return (A if symbol == 'SYNLOW' else B), False

    requests = []
    source = Source()
    service = OptionPriceHistory(source, LEGS)
    series, pending = service.snapshot('spread', '1Y')
    assert pending and not series.prices
    assert requests == [('SYNLOW', '1Y'), ('SYNHIGH', '1Y')]
    source.waiting = False
    series, pending = service.snapshot('spread', '1Y')
    assert not pending and series.prices == (20., 20.)
