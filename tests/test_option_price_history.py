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


def test_entry_comparison_uses_full_size_and_dated_fx_before_entry_only():
    from portfolio_app.derivatives.option_price_history import before_entry

    class Source:
        def snapshot(self, symbol, period):
            requests.append((symbol, period))
            return snapshots[symbol], False

    fx = HistoryResult(("2025-01-03", "2025-01-07"), (.9, .8), "EUR", "fresh")
    snapshots = {"SYNLOW": A, "SYNHIGH": B, "USDEUR=X": fx}
    requests = []
    args = (Source(), LEGS, "EUR", "3M")
    series, pending = before_entry(*args, "2024-12-01", "2025-01-07")
    assert not pending and series.dates == ("2025-01-03",)
    assert series.prices == (3600,) and series.currency == "EUR"
    assert requests == [(symbol, "6M") for symbol in snapshots]
    series, _ = before_entry(*args, "2025-01-04", "2025-01-08")
    assert series.dates == ("2025-01-07",) and series.prices == (3200,)
    snapshots["USDEUR=X"] = replace(fx, dates=("2025-01-07",), prices=(.8,))
    series, _ = before_entry(*args, "2025-01-01", "2025-01-08")
    assert series.dates == ("2025-01-07",) and series.note
    snapshots["SYNHIGH"] = HistoryResult()
    assert not before_entry(*args, "2025-01-01", "2025-01-08")[0].prices


def test_pre_entry_credit_uses_original_multipliers_and_no_unnecessary_fx():
    from portfolio_app.derivatives.option_price_history import before_entry

    class Source:
        def snapshot(self, symbol, period):
            assert period == "Max"
            return {"SYNLOW": A, "SYNHIGH": B}[symbol], False

    legs = ((LEGS[0][0], -2), (replace(LEGS[1][0], multiplier=10), 1))
    result, _ = before_entry(Source(), legs, "USD", "All", "2024-01-01", "2025-01-08")
    assert result.prices == (-6850, -6090)


def test_pre_entry_fx_preserves_credit_and_zero_but_rejects_bad_rates():
    from portfolio_app.derivatives.option_price_history import before_entry

    class Source:
        def snapshot(self, symbol, period):
            return snapshots[symbol], False

    dates = ('2025-01-03', '2025-01-07', '2025-01-08', '2025-01-09', '2025-01-10')
    snapshots = {
        'SYNLOW': HistoryResult(dates, (35., 15., 30., 30., 30.), 'USD', 'fresh'),
        'SYNHIGH': HistoryResult(dates, (15.,) * 5, 'USD', 'fresh'),
        'USDEUR=X': HistoryResult(dates, (.9, .8, -1., 0., .9), 'EUR', 'fresh'),
        'GBPEUR=X': HistoryResult(dates, (1.2, 1.2, 1.2, 1.2, float('inf')), 'EUR', 'fresh'),
    }
    legs = tuple((c, -quantity) for c, quantity in LEGS)
    result, pending = before_entry(Source(), legs, 'GBP', '1Y', '2024-01-01', '2025-01-11')
    assert not pending and result.dates == dates[:2]
    assert result.prices == pytest.approx((-3000., 0.))
    assert result.currency == 'GBP' and 'omitted' in result.note
