"""Only automatic observations with matching financial meaning can survive a restart."""
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.analytics.risk_data import AdjustedHistory, RiskHistoryService
from portfolio_app.exposure.contribution_market import ContributionMarket
from portfolio_app.market.acquisition import Coverage, Provenance
from portfolio_app.market.contracts import Basis
from portfolio_app.market.history import HistoryResult, HistoryService
from portfolio_app.market.prices import PriceService, Quote

NOW = datetime(2026, 9, 8, 18, tzinfo=timezone.utc)
DAYS = ('2026-09-01', '2026-09-02', '2026-09-03')
OLD = (123., 124., 125.)
NEW = (101., 102., 103.)
FX = 'USDEUR=X'


def source(basis, currency='EUR'):
    return Provenance('alternate', 'Synthetic delivery', basis, NOW.isoformat(),
                      Coverage(currency=currency, confirmed_through=DAYS[-1]))


def unavailable(*args, **kwargs):
    raise OSError('Synthetic outage')


@pytest.mark.parametrize('unit,accepted', [('GBX', True), ('GBp', True), ('GBP', False)])
def test_risk_pence_update_after_restart_keeps_raw_units_and_price_scale(tmp_path, unit, accepted):
    def read(currency, values, refresh=False):
        response = AdjustedHistory(pd.Series(values, index=pd.to_datetime(DAYS)), currency,
                                   source=source(Basis.ADJUSTED, currency))
        reader = RiskHistoryService(SimpleNamespace(fetch=lambda *_: response), tmp_path, now=lambda: NOW)
        return reader.get('SYN', refresh=refresh)

    assert tuple(read('GBp', OLD).prices) == OLD
    latest = read(unit, NEW, refresh=True)
    assert tuple(latest.prices) == (NEW if accepted else OLD)
    assert latest.currency == latest.source.coverage.currency == (unit if accepted else 'GBp')
    assert latest.status == ('fresh' if accepted else 'stale')


@pytest.mark.parametrize('ticker,valid,wrong,currency,monitoring', [
    ('SYN', Basis.CLOSE, Basis.ADJUSTED, 'EUR', False),
    ('SYN', Basis.CLOSE, Basis.ACTIONS, 'EUR', False),
    ('SYN', Basis.ACTIONS, Basis.CLOSE, 'EUR', True),
    (FX, Basis.FX, Basis.CLOSE, 'EUR', False),
    (FX, Basis.FX, Basis.FX_ADJUSTED, 'EUR', True),
    ('spot:gold:USD:troy_oz', 'USD per troy ounce', Basis.CLOSE, 'USD', False),
    ('spot:gold:USD:troy_oz', 'USD per troy ounce', Basis.ACTIONS, 'USD', True),
])
def test_saved_quote_cannot_change_basis_or_block_a_valid_repair(tmp_path, ticker, valid, wrong, currency, monitoring):
    path = tmp_path / 'prices.json'
    key = 'fx:USD' if ticker == FX else 'price:' + ticker
    quote = dict(price=123., currency=currency, observed_at=NOW.isoformat(), source=asdict(source(wrong, currency)))
    path.write_text(json.dumps({key: dict(quote=quote, attempted_at=NOW.isoformat(), error='')}))
    before = path.read_bytes()

    def reader(fetch):
        options = dict(price_basis=Basis.ACTIONS) if monitoring else {}
        return PriceService(SimpleNamespace(price=fetch, fx=fetch), path, now=lambda: NOW, **options)

    def get(fetch, refresh=False):
        prices = reader(fetch)
        return prices.fx('USD', refresh=refresh) if ticker == FX else prices.price(ticker, refresh=refresh)

    saved, due = reader(unavailable).cached(key)
    assert not saved.quote and due
    assert get(unavailable, True).quote is None
    assert path.read_bytes() == before
    fixed = Quote(101., currency, NOW, source(valid, currency))
    assert get(lambda _: fixed, True).quote == fixed
    assert get(unavailable).quote == fixed
    wrong_refresh = get(lambda _: replace(fixed, price=125., source=source(wrong, currency)), True)
    assert wrong_refresh.status == 'cached fallback' and wrong_refresh.quote == fixed


@pytest.mark.parametrize('ticker,valid,wrong', [
    ('SYN', Basis.CLOSE, Basis.ADJUSTED), ('SYN', Basis.CLOSE, Basis.ACTIONS),
    (FX, Basis.FX, Basis.FX_ADJUSTED), (FX, Basis.FX, Basis.CLOSE),
])
def test_chart_basis_checked_before_display_and_replacement(tmp_path, ticker, valid, wrong):
    def reader(fetch):
        return HistoryService(SimpleNamespace(history=fetch), tmp_path, now=lambda: NOW)

    path = reader(unavailable)._path(ticker, '1Y')
    bad = HistoryResult(DAYS, OLD, 'EUR', 'fresh', NOW.isoformat(), source=source(wrong))
    path.write_text(json.dumps(asdict(bad)))
    before = path.read_bytes()
    cached, due = reader(unavailable).cached(ticker)
    assert due and not cached.prices
    outage = reader(unavailable)
    for _ in range(2):
        assert not outage.get(ticker, refresh=True).prices
        empty, due = outage.cached(ticker)
        assert not empty.prices and not due
    assert path.read_bytes() == before
    good = replace(bad, prices=NEW, source=source(valid))
    assert reader(lambda *_: good).get(ticker, refresh=True).prices == NEW
    assert reader(unavailable).get(ticker).prices == NEW
    result = reader(lambda *_: bad).get(ticker, refresh=True)
    assert result.prices == NEW and result.status == 'stale'


def test_failed_reread_cannot_revive_a_chart_with_unusable_acquisition_time(tmp_path):
    reader = HistoryService(SimpleNamespace(history=unavailable), tmp_path, now=lambda: NOW)
    old = HistoryResult(DAYS, OLD, 'EUR', 'fresh', 'not-an-instant')
    path = reader._path('SYN', '1Y')
    path.write_text(json.dumps(asdict(old)))
    before = path.read_bytes()
    assert not reader.cached('SYN')[0].prices
    assert not reader.get('SYN').prices
    assert path.read_bytes() == before


def test_failed_chart_without_any_prices_keeps_its_normal_restart_cooldown(tmp_path):
    calls = []

    def fail(*args):
        calls.append(args)
        raise OSError('Synthetic outage')

    for offset in (0, 5, 65, 70):
        reader = HistoryService(SimpleNamespace(history=fail), tmp_path,
                                now=lambda: NOW + timedelta(seconds=offset))
        assert not reader.get('SYN').prices
    assert len(calls) == 2


@pytest.mark.parametrize('ticker,valid,wrong', [
    ('SYN', Basis.ADJUSTED, Basis.CLOSE), ('SYN', Basis.ADJUSTED, Basis.ACTIONS),
    (FX, Basis.FX_ADJUSTED, Basis.FX), (FX, Basis.FX_ADJUSTED, Basis.ADJUSTED),
])
def test_risk_basis_checked_before_display_and_replacement(tmp_path, ticker, valid, wrong):
    def reader(fetch):
        return RiskHistoryService(SimpleNamespace(fetch=fetch), tmp_path, now=lambda: NOW)

    key = f'adjusted-daily-v1:{ticker}:3'
    reader(unavailable).cache.get(key, lambda: dict(
        currency='EUR', dates=DAYS, prices=OLD, source=asdict(source(wrong))))
    for refresh in (False, True):
        assert reader(unavailable).get(ticker, refresh=refresh).prices.empty
    retained, _ = reader(unavailable).cache.cached(key)
    assert tuple(retained.data['prices']) == OLD

    def valid_rows(*_):
        return AdjustedHistory(pd.Series(NEW, index=pd.to_datetime(DAYS)), 'EUR', source=source(valid))

    assert tuple(reader(valid_rows).get(ticker, refresh=True).prices) == NEW
    assert tuple(reader(unavailable).get(ticker).prices) == NEW
    result = reader(lambda *_: replace(valid_rows(), source=source(wrong))).get(ticker, refresh=True)
    assert tuple(result.prices) == NEW and result.status == 'stale'


@pytest.mark.parametrize('ticker,valid,wrong', [
    ('SYN', Basis.ACTIONS, Basis.CLOSE), (FX, Basis.FX, Basis.ADJUSTED),
])
def test_contribution_does_not_use_or_preserve_an_incompatible_basis_as_authority(tmp_path, ticker, valid, wrong):
    def reader(fetch):
        current = ContributionMarket(tmp_path, 'EUR')
        current.cache.now = lambda: NOW
        current._fetch = fetch
        return current

    key = 'prices-units-v5:' + ticker
    old = dict(currency='EUR', calendar='', prices={d: [p, p] for d, p in zip(DAYS, OLD)},
               source=asdict(source(wrong)))
    if ticker != FX:
        old['splits'] = {}
    reader(unavailable).cache.get(key, lambda: old)
    end = date.fromisoformat(DAYS[-1])
    assert reader(unavailable).price(ticker, end) is None
    good = dict(old, prices={d: [p, p] for d, p in zip(DAYS, NEW)}, source=asdict(source(valid)))
    current = reader(lambda *_: good)
    current.cache.now = lambda: NOW.replace(day=10)
    assert current.price(ticker, end) == NEW[-1]
    result = reader(unavailable)
    result.cache.now = current.cache.now
    assert result.price(ticker, end) == NEW[-1]


@pytest.mark.parametrize('currency,unit', [('GBP', 'GBp'), ('GBP', 'GBX'), ('ZAR', 'ZAc'), ('ILS', 'ILA')])
def test_saved_fx_cannot_inherit_the_major_unit_rule_for_equity_prices(tmp_path, currency, unit):
    pair = 'USD' + currency + '=X'
    reader = HistoryService(SimpleNamespace(history=unavailable), tmp_path, now=lambda: NOW)
    bad = HistoryResult(DAYS, OLD, currency, 'fresh', NOW.isoformat(), source=source(Basis.FX, unit))
    path = reader._path(pair, '1Y')
    path.write_text(json.dumps(asdict(bad)))
    cached, due = reader.cached(pair)
    assert due and not cached.prices
    valid = replace(bad, prices=NEW, source=source(Basis.FX, currency))
    reader.provider.history = lambda *_: valid
    assert reader.get(pair).prices == NEW


@pytest.mark.parametrize('unit', ['GBX', 'ILA'])
def test_old_subunit_pair_keys_are_held_back_even_without_lineage(tmp_path, unit):
    path = tmp_path / 'prices.json'
    key = 'fx:' + unit
    quote = dict(price=123., currency='EUR', observed_at=NOW.isoformat())
    path.write_text(json.dumps({key: dict(quote=quote, attempted_at=NOW.isoformat(), error='')}))
    before = path.read_bytes()
    reader = PriceService(SimpleNamespace(fx=lambda _: pytest.fail('A subunit is not an FX pair')), path,
                          now=lambda: NOW)
    assert reader.cached(key)[0].quote is None
    assert reader.fx(unit, refresh=True).quote is None
    assert path.read_bytes() == before

    chart = HistoryService(None, tmp_path, now=lambda: NOW)
    for pair, currency in [(unit + 'EUR=X', 'EUR'), ('USD' + unit + '=X', unit)]:
        legacy = HistoryResult(DAYS, OLD, currency, 'fresh', NOW.isoformat())
        chart._path(pair, '1Y').write_text(json.dumps(asdict(legacy)))
        assert not chart.cached(pair)[0].prices
