"""Dated conversions must be independent of saved row order and flow boundaries."""
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

import pytest

from portfolio_app.market.fx import DatedRate
from portfolio_app.performance.cost_basis import component, freeze_historical, resolve_cost
from portfolio_app.performance.history_observations import (
    Observation, ObservationFX, ObservationStore, index_observations, rate,
)
from portfolio_app.portfolio.holdings import DataError


DAY = '2025-01-03'
CLOSE = Observation('daily', 'fx', 'USD/EUR', DAY, '.8', 'USD', target='EUR', source='Yahoo historical FX')
INVERSE = Observation('inverse', 'fx', 'EUR/USD', DAY, '1.25', 'EUR', target='USD')


@pytest.mark.parametrize('side', ['before', 'after'])
@pytest.mark.parametrize('first', [True, False])
def test_boundary_does_not_change_frozen_purchase_cost(side, first):
    boundary = replace(CLOSE, id='flow', amount=Decimal('.7'), side=side, boundary='movement', source='manual')
    store = ObservationStore((boundary, CLOSE) if first else (CLOSE, boundary))
    assert rate(store, 'USD', 'EUR', DAY) == Decimal('.8')
    assert rate(store, 'USD', 'EUR', DAY, side=side) == Decimal('.7')
    parts = [component(1, 100, 'USD', DAY)]
    saved = freeze_historical(parts, 'EUR', ObservationFX(store))[0]['conversions']['EUR']
    assert Decimal(saved['amount']) == 80 and saved['source'] == 'Saved USD/EUR close · Yahoo historical FX'
    assert not parts[0]['conversions']


def test_only_boundary_uses_dated_fallback():
    store = ObservationStore((replace(INVERSE, side='before', boundary='movement'),))
    assert ObservationFX(store).get('USD', 'EUR', DAY).rate is None
    expected = DatedRate(.91, DAY, 'Synthetic rate')
    reader = ObservationFX(store, SimpleNamespace(get=lambda *args: expected))
    assert reader.get('USD', 'EUR', DAY) is expected


@pytest.mark.parametrize('rows', [
    (CLOSE, replace(INVERSE, amount=Decimal('1.5'))),
    (CLOSE, replace(CLOSE, id='other', subject='legacy', amount=Decimal('.75'))),
    (INVERSE, replace(INVERSE, id='other', subject='legacy', amount=Decimal('1.5'))),
    (CLOSE, INVERSE, replace(INVERSE, id='other', subject='legacy', amount=Decimal('1.5'))),
])
@pytest.mark.parametrize('reverse', [False, True])
def test_conflicting_closes_do_not_select_a_winner_or_call_another_provider(rows, reverse):
    store = ObservationStore(rows[::-1] if reverse else rows)
    index = index_observations(store)
    assert index.reciprocal_closing_pairs == {('USD', 'EUR'), ('EUR', 'USD')}
    for source, target in (('USD', 'EUR'), ('EUR', 'USD')):
        with pytest.raises(DataError, match='Conflicting'):
            rate(index, source, target, DAY)
        lookup = ObservationFX(store, SimpleNamespace(get=lambda *args: pytest.fail('Unexpected fallback')))
        with pytest.raises(DataError, match='Conflicting'):
            freeze_historical([component(1, 100, source, DAY)], target, lookup)


def test_manual_inverse_source_is_distinct_from_its_free_text():
    row = replace(INVERSE, source='manual: Yahoo historical FX')
    lookup = ObservationFX(ObservationStore((row,)))
    result = lookup.get('USD', 'EUR', DAY)
    assert result.rate == .8 and result.source == 'Inverse of saved EUR/USD close · Manual'
    parts = [component(1, 100, 'USD', DAY)]
    assert resolve_cost(parts, 'EUR', lookup).note == 'Historical FX (2025-01-03)'
    assert row.source == 'manual: Yahoo historical FX'


def test_matching_direct_duplicate_and_inverse_and_existing_conversions_are_stable():
    rows = (CLOSE, replace(CLOSE, id='duplicate', subject='legacy', source='manual'), INVERSE)
    parts = [component(1, 100, 'USD', DAY)]
    saved = freeze_historical(parts, 'EUR', ObservationFX(ObservationStore(rows)))
    assert saved[0]['conversions']['EUR']['source'] == 'Saved USD/EUR close'
    correction = replace(CLOSE, id='corrected', amount=Decimal('.9'), replaces=CLOSE.id)
    lookup = ObservationFX(ObservationStore((CLOSE, correction)))
    assert lookup.get('USD', 'EUR', DAY).rate == .9
    assert freeze_historical(saved, 'EUR', lookup) == saved


def test_reused_observations_recognize_declared_providers_only(tmp_path):
    import pandas as pd
    from portfolio_app.market.acquisition import Capability, Source
    from portfolio_app.market.contracts import DailyBars
    from portfolio_app.market.service import Market, using_market
    from portfolio_app.performance.history_observations import save_observations, load_observations
    from portfolio_app.performance.personal_market import fetch_fx
    from portfolio_app.taxes.tax_service import observation_market

    calls = []

    def daily(request):
        calls.append(request)
        return DailyBars(pd.DataFrame({'Close': [.8]}, index=pd.to_datetime([DAY])), 'EUR', zone='UTC',
                         instrument=request.instrument, basis=request.basis)

    def market():
        registered = (Source('alternate', 'Synthetic exchange'),)
        return Market(adapters={'alternate': SimpleNamespace(daily=daily)},
                      priorities={Capability.FX: registered, Capability.ACTIONS: registered})

    with using_market(market()):
        fx, = fetch_fx('USD', 'EUR', DAY, DAY)
    assert fx.source == 'Synthetic exchange (alternate) historical FX'
    price = Observation('close', 'price', 'one', DAY, 25, 'EUR', listing='SYN',
                        source='Synthetic exchange (alternate) Close, split normalization reversed')
    save_observations(tmp_path, ObservationStore((fx, price)), None)
    saved, _ = load_observations(tmp_path)
    candidate = SimpleNamespace(holding=SimpleNamespace(positions=('one', 'two'), splits=()), ticker='SYN')

    def evidence(rows):
        return observation_market(candidate, rows, 2025, '2025-12-31')['recorded_sources']['start_price']

    with using_market(market()):
        for source, target in (('USD', 'EUR'), ('EUR', 'USD')):
            frozen = ObservationFX(saved).get(source, target, DAY)
            assert 'Synthetic exchange (alternate) historical FX' in frozen.source
        assert evidence(saved)['origin'] == 'Synthetic exchange (alternate)'
        for unknown in ('manual: ', 'Private note ', ''):
            item = replace(fx, source=unknown + 'Other (alternate) historical FX')
            assert 'Other' not in ObservationFX(ObservationStore((item,))).get('USD', 'EUR', DAY).source
            other = replace(price, id='manual', subject='two', source=unknown + 'Other (alternate) Close, split normalization reversed')
            assert not evidence(ObservationStore((other,)))['origin']
            for rows in ((price, other), (other, price)):
                assert not evidence(ObservationStore(rows))['origin']
    assert len(calls) == 1
    # After removing a delivery, preserve its full original record but
    # never copy unrecognized text to a new export.
    assert 'alternate' not in ObservationFX(saved).get('USD', 'EUR', DAY).source
    assert not evidence(saved)['origin']
