"""One private set of comparable ECB facts across independent listing histories."""
from datetime import datetime
from decimal import Decimal
import json
from types import SimpleNamespace

import pytest

from portfolio_app.market import fixings
from portfolio_app.market.acquisition import Capability, Gateway
from portfolio_app.market.contracts import DailyBars
from portfolio_app.market.feeds import BUNDESBANK, ECB_XML, Feeds, Policy
from portfolio_app.taxes import tax_evidence as tax
from test_tax_chronology import converted
from test_tax_evidence import Jobs, clock, frame  # noqa: F401


def run(directory, ticker, download, *, year=2025, force=True):
    jobs = Jobs()
    args = directory, year, 'invented', ticker
    assert tax.request_market(*args, force=force, jobs=jobs, download=download)
    jobs.queued.pop(tax.market_key(*args[1:]))()
    return tax.read_market(*args)


def save(directory, ticker, data, **kwargs):
    return run(directory, ticker, lambda *_: dict(data, ticker=ticker), **kwargs)


def delivery(monkeypatch, provider, minute, units):
    calls = []
    def load(route):
        calls.append(route)
        if route != provider:
            return {}
        return {'2025-01-02': {'USD': Decimal(units)}, '2025-07-07': {'USD': Decimal(2)},
                '2025-12-30': {'USD': Decimal(2)}}

    dates = frame([('2025-01-02', 100, 0, 0), ('2025-07-07', 102, 2, 0), ('2025-12-30', 300, 0, 0)])
    reader = SimpleNamespace(daily=lambda _: DailyBars(dates, 'USD'))
    now = datetime.fromisoformat(f'2026-01-02T10:{minute:02d}:00+00:00')
    policy = Feeds(Gateway(now=lambda: now), {(Capability.FIXING, 'EUR'): Policy((ECB_XML, BUNDESBANK))})
    monkeypatch.setattr(tax, 'current_market', lambda *_: reader)
    monkeypatch.setattr(fixings, 'public_feeds', lambda: policy)
    monkeypatch.setattr(fixings, '_bulk_xml', lambda: load(ECB_XML))
    monkeypatch.setattr(fixings, 'bundesbank', lambda *_: load(BUNDESBANK))
    return tax.market_download_batch(), calls


@pytest.mark.parametrize('reverse', (True, False))
@pytest.mark.parametrize('route,minute,units,rejected', [
    (BUNDESBANK, 30, '1', True), (ECB_XML, 10, '1', True),
    (BUNDESBANK, 30, '2', False), (ECB_XML, 40, '1', False),
])
def test_shared_refresh_compares_retained_listings_in_either_order(
        tmp_path, clock, monkeypatch, reverse, route, minute, units, rejected):
    initial, _ = delivery(monkeypatch, ECB_XML, 20, '2')
    previous = run(tmp_path, 'SYN-A', initial)
    assert Decimal(previous['start_price']) == 50
    batch, calls = delivery(monkeypatch, route, minute, units)
    symbols = ('SYN-B', 'SYN-A') if reverse else ('SYN-A', 'SYN-B')
    outcomes = {ticker: run(tmp_path, ticker, batch) for ticker in symbols}
    assert calls.count(route) == 1
    if rejected:
        assert outcomes['SYN-A']['error'] and outcomes['SYN-A']['fixings'] == previous['fixings']
        assert outcomes['SYN-B']['error'] and 'start_price' not in outcomes['SYN-B']
    else:
        for record in outcomes.values():
            assert 'error' not in record and Decimal(record['start_price']) == 100 / Decimal(units)
            assert record['fixing_source']['provider'] == route.id


@pytest.mark.parametrize('reverse', [False, True])
def test_matching_mirror_keeps_an_earlier_ecb_correction_after_restart(tmp_path, clock, monkeypatch, reverse):
    def acquire(ticker, route, minute, value):
        batch, _ = delivery(monkeypatch, route, minute, value)
        return run(tmp_path, ticker, batch)

    older = acquire('SYN-A', ECB_XML, 10, '2')
    corrected = acquire('SYN-B', ECB_XML, 20, '1')
    assert Decimal(older['start_price']) == 50 and Decimal(corrected['start_price']) == 100
    for minute in (30, 40):
        latest = acquire('SYN-B', BUNDESBANK, minute, '1.00')
        assert latest['fixing_source']['provider'] == BUNDESBANK.id
        assert latest['fixing_source']['started'].startswith(f'{clock.day}T10:{minute}')
        retained = [('a', older), ('b', latest)]
        result = tax.consistent_conversions(dict(reversed(retained) if reverse else retained))
        assert result['a']['start_price'] is None
        assert result['b'] == latest
    # A new workspace scan must establish the same authority as the UI.
    accepted = acquire('SYN-C', BUNDESBANK, 45, '1')
    assert 'error' not in accepted and Decimal(accepted['start_price']) == 100
    assert acquire('SYN-D', BUNDESBANK, 50, '2')['error']
    assert acquire('SYN-B', ECB_XML, 35, '2')['error']
    assert 'error' not in acquire('SYN-B', ECB_XML, 55, '2')


def test_mirror_time_cannot_extend_the_authority_of_an_earlier_confirmation(tmp_path, clock):
    save(tmp_path, 'SYN-A', converted(clock.day, minute=20))
    latest = save(tmp_path, 'SYN-A', converted(clock.day, provider=BUNDESBANK, minute=40))
    conflict = converted(clock.day, provider=BUNDESBANK, minute=30, units='1')
    result = tax.consistent_conversions({'a': latest, 'b': conflict})
    assert all(row['start_price'] is None for row in result.values())


@pytest.mark.parametrize('bad', [
    lambda p: p['source'].update(provider=BUNDESBANK.id),
    lambda p: p['source'].update(origin='Unrelated publisher'),
    lambda p: p['source'].update(basis='EUR per unit'),
    lambda p: p['source']['coverage'].update(currency='GBP'),
    lambda p: p['source']['coverage'].update(last='not a date'),
    lambda p: p['source'].update(started='2026-01-02T10:42:00Z'),
    lambda p: p['source'].update(retrieved='2026-01-02T10:01:00Z'),
    lambda p: p['dates']['2025-01-02'].update(units_per_eur='3'),
    lambda p: p['dates']['2025-01-02'].update(through='2025-01-03'),
    lambda p: p['dates'].update({'2025-01-03': {'units_per_eur': '2', 'through': '2025-01-03'}}),
    lambda p: p.update(dates=[]),
])
def test_invalid_confirmation_does_not_authorize_a_revision_or_hide_comparisons(tmp_path, clock, bad):
    earlier = save(tmp_path, 'SYN-A', converted(clock.day, minute=10, units='1'))
    save(tmp_path, 'SYN-B', converted(clock.day, minute=20))
    latest = save(tmp_path, 'SYN-B', converted(clock.day, provider=BUNDESBANK, minute=40))
    bad(latest['fixing_confirmation'])
    result = tax.consistent_conversions({'a': earlier, 'b': latest})
    assert all(row['start_price'] is None for row in result.values())
    path = tax.cache_path(tmp_path, 2025, 'invented', 'SYN-B')
    path.write_text(json.dumps(latest))
    assert save(tmp_path, 'SYN-C', converted(clock.day, provider=BUNDESBANK, minute=50))['error']
    assert tax.read_market(tmp_path, 2025, 'invented', 'SYN-B')['fixings'] == latest['fixings']


def test_downloaded_mirror_cannot_provide_its_own_official_confirmation(tmp_path, clock):
    mirror = converted(clock.day, provider=BUNDESBANK, minute=40)
    mirror['fixing_confirmation'] = {
        'source': converted(clock.day, minute=30)['fixing_source'],
        'dates': {'2025-01-02': {'through': '2025-01-02', 'units_per_eur': '2'}},
    }
    fresh = save(tmp_path, 'SYN-A', mirror)
    assert 'error' not in fresh and 'fixing_confirmation' not in fresh
    saved = save(tmp_path, 'SYN-B', converted(clock.day, minute=20))
    copy = save(tmp_path, 'SYN-B', mirror)
    assert copy['fixing_confirmation']['source'] == saved['fixing_source']
    assert copy['fixing_source']['provider'] == BUNDESBANK.id


def test_confirmation_never_attaches_to_an_open_day_or_a_new_mirror_rate(tmp_path, clock):
    previous = converted(clock.day)
    previous['fixings']['2025-12-30']['effective'] = '2025-12-29'
    previous['fixing_source']['coverage']['last'] = '2025-12-29'
    assert 'error' not in save(tmp_path, 'SYN-A', previous)
    mirror = converted(clock.day, provider=BUNDESBANK, minute=30)
    mirror['fixing_source']['coverage']['last'] = '2025-12-30'
    newer = save(tmp_path, 'SYN-A', mirror)
    assert 'error' not in newer
    assert set(newer['fixing_confirmation']['dates']) == {'2025-01-02', '2025-07-07'}
    stale = converted(clock.day, provider=BUNDESBANK, minute=10, units='1')
    result = tax.consistent_conversions({'a': newer, 'b': stale})
    assert result['a']['end_price'] is None and result['a']['start_price'] is not None


def test_mirror_retains_only_an_actual_verified_calendar_gap(tmp_path, clock):
    previous = converted(clock.day)
    previous['fixing_source']['coverage']['last'] = '2025-12-30'
    previous['fixings']['2025-01-02']['effective'] = '2024-12-31'
    assert 'error' not in save(tmp_path, 'SYN-A', previous)
    mirror = converted(clock.day, provider=BUNDESBANK, minute=30)
    mirror['fixings']['2025-01-02']['effective'] = '2024-12-31'
    assert 'error' not in save(tmp_path, 'SYN-A', mirror)
    inserted = converted(clock.day, provider=BUNDESBANK, minute=40)
    assert save(tmp_path, 'SYN-B', inserted)['error']
    assert 'error' not in save(tmp_path, 'SYN-C', converted(clock.day, minute=50))


def test_comparison_is_local_and_never_part_of_a_shared_public_answer(tmp_path, clock, monkeypatch):
    save(tmp_path, 'SYN-A', converted(clock.day))
    batch, calls = delivery(monkeypatch, BUNDESBANK, 30, '1')
    assert run(tmp_path, 'SYN-B', batch)['error']
    assert Decimal(run(tmp_path/'other', 'SYN-B', batch)['start_price']) == 100
    assert run(tmp_path, 'SYN-C', batch)['error']
    assert calls.count(BUNDESBANK) == 1


def test_concurrent_newer_correction_is_seen_before_publication(tmp_path, clock):
    previous = save(tmp_path, 'SYN-A', converted(clock.day))
    def refresh(*_):
        corrected = save(tmp_path, 'SYN-C', converted(clock.day, minute=40, units='1'))
        assert 'error' not in corrected
        return dict(converted(clock.day, provider=BUNDESBANK, minute=30), ticker='SYN-B')

    result = run(tmp_path, 'SYN-B', refresh)
    assert result['error'] and not result.get('fixings')
    assert tax.read_market(tmp_path, 2025, 'invented', 'SYN-A') == previous
    # An obsolete listing cannot veto a matching copy of the newer official delivery forever.
    latest = converted(clock.day, provider=BUNDESBANK, minute=50, units='1')
    assert 'error' not in save(tmp_path, 'SYN-D', latest)


def test_other_currencies_and_nonoverlapping_dates_do_not_interfere(tmp_path, clock):
    save(tmp_path, 'SYN-A', converted(clock.day))
    other = converted(clock.day, provider=BUNDESBANK, minute=30, units='1')
    other['fixing_source']['coverage']['currency'] = other['original_currency'] = 'GBP'
    assert 'error' not in save(tmp_path, 'SYN-B', other)
    later = converted(clock.day, provider=BUNDESBANK, minute=30, units='1')
    later.update(start_price=None, end_date='2025-12-31', distribution_count=0, distribution_dates=[])
    later['fixings'] = {'2025-12-31': dict(effective='2025-12-31', units_per_eur='1')}
    assert 'error' not in save(tmp_path, 'SYN-C', later)


@pytest.mark.parametrize('legacy', [False, True])
def test_only_valid_named_cache_records_are_used(tmp_path, clock, legacy):
    retained = save(tmp_path, 'SYN-A', converted(clock.day))
    path = tax.cache_path(tmp_path, 2025, 'invented', 'SYN-A')
    if legacy:
        path = path.rename(tax.cache_path(tmp_path, 2025, 'invented'))
    original = path.read_bytes()
    path.with_name('f'*64 + '.json').write_text(json.dumps(dict(retained, ticker='SYN-D')))
    candidate = converted(clock.day, provider=BUNDESBANK, minute=30, units='1')
    assert save(tmp_path, 'SYN-B', candidate)['error']
    assert path.read_bytes() == original
    path.write_text('{invalid')
    assert 'error' not in save(tmp_path, 'SYN-B', candidate)


@pytest.mark.parametrize('day,field', [
    ('2025-01-02', 'start_price'), ('2025-07-07', 'distributions'), ('2025-12-30', 'end_price'),
])
def test_subtotal_never_combines_different_dates_or_amounts_during_a_correction(tmp_path, clock, day, field):
    previous = save(tmp_path, 'SYN-A', converted(clock.day))
    revised = converted(clock.day, minute=50)
    revised['fixings'][day]['units_per_eur'] = '1'
    latest = save(tmp_path, 'SYN-B', revised)
    raw = {'a': previous, 'b': latest}
    for selected in (raw, dict(reversed(raw.items()))):
        presented = tax.consistent_conversions(selected)
        assert presented['b'] == latest
        assert presented['a']['error'] and presented['a'][field] is None
        for other in {'start_price', 'end_price', 'distributions'} - {field}:
            assert presented['a'][other] == previous[other]
        inputs = tax.prepare_inputs(2025, {field: '77', 'distribution_mode': 'Manual total',
                                          **({'distributions': '33'} if field != 'distributions' else {})},
                                    presented['a'])
        assert getattr(inputs, field) == Decimal(77)
        assert previous.get(field) is not None
    assert tax.read_market(tmp_path, 2025, 'invented', 'SYN-A') == previous


def test_equal_time_conflict_has_no_arbitrary_winner(clock):
    first = converted(clock.day)
    second = converted(clock.day, provider=BUNDESBANK, units='1')
    snapshots = {'a': first, 'b': second}
    held = tax.consistent_conversions(snapshots)
    for row in held.values():
        assert row['error'] and row['start_price'] is row['end_price'] is row['distributions'] is None
    assert tax.consistent_conversions({'a': first}) == {'a': first}


def test_cross_year_weekend_uses_effective_date_across_tax_files(tmp_path, clock):
    previous = converted(clock.day)
    previous['start_date'] = '2025-01-01'
    previous['fixings']['2025-01-01'] = dict(effective='2024-12-31', units_per_eur='2')
    previous['fixings'].pop('2025-01-02')
    assert 'error' not in save(tmp_path, 'SYN-A', previous)
    earlier = converted(clock.day, provider=BUNDESBANK, minute=30, units='1')
    earlier.update(start_price=None, start_date='2024-12-31', end_date='2024-12-31',
                   distribution_dates=[], distribution_count=0,
                   fixings={'2024-12-31': dict(effective='2024-12-31', units_per_eur='1')})
    assert save(tmp_path, 'SYN-B', earlier, year=2024)['error']
    earlier['fixings']['2024-12-31']['units_per_eur'] = '2'
    assert 'error' not in save(tmp_path, 'SYN-B', earlier, year=2024)


def test_late_lookback_cannot_omit_a_known_more_recent_observation(tmp_path, clock):
    previous = save(tmp_path, 'SYN-A', converted(clock.day))
    earlier = converted(clock.day, provider=BUNDESBANK, minute=30)
    earlier['fixings']['2025-01-02']['effective'] = '2024-12-31'
    assert save(tmp_path, 'SYN-B', earlier)['error']
    present = tax.consistent_conversions({'a': previous, 'b': earlier})
    assert present['a'] == previous and present['b']['start_price'] is None


def test_gap_before_a_later_filed_fixing_cannot_be_filled_by_a_mirror(tmp_path, clock):
    previous = converted(clock.day)
    previous['fixing_source']['coverage']['last'] = '2025-12-30'
    previous['fixings']['2025-01-02']['effective'] = '2024-12-31'
    assert 'error' not in save(tmp_path, 'SYN-A', previous)
    inserted = converted(clock.day, provider=BUNDESBANK, minute=30)
    assert save(tmp_path, 'SYN-B', inserted)['error']
    changed = converted(clock.day, minute=40)
    assert 'error' not in save(tmp_path, 'SYN-C', changed)


def test_revision_checked_after_selection_before_writing_and_on_another_listing(tmp_path, clock, monkeypatch, freeze_stat):
    save(tmp_path, 'SYN-A', converted(clock.day))
    freeze_stat(tmp_path / '.cache' / 'tax')
    revised = converted(clock.day, minute=40, units='1')
    original = tax.market_from_frame
    def raced(*args, **kwargs):
        result = original(*args, **kwargs)
        assert 'error' not in save(tmp_path, 'SYN-C', revised)
        return result

    batch, _ = delivery(monkeypatch, BUNDESBANK, 30, '2')
    monkeypatch.setattr(tax, 'market_from_frame', raced)
    assert run(tmp_path, 'SYN-B', batch)['error']
    monkeypatch.setattr(tax, 'market_from_frame', original)
    assert run(tmp_path, 'SYN-D', batch)['error']


@pytest.mark.parametrize('explicit', [True, False])
def test_batch_reads_retained_records_once_and_keeps_comparisons_local(tmp_path, clock, monkeypatch, explicit):
    for n in range(10):
        save(tmp_path, f'SYN-A{n}', converted(clock.day))
    scans = []
    original = tax._retained_fixings
    def retained(directory):
        scans.append(directory)
        yield from original(directory)

    monkeypatch.setattr(tax, '_retained_fixings', retained)
    _, calls = delivery(monkeypatch, BUNDESBANK, 30, '2')
    batch = tax.market_download_batch(refresh=explicit)
    for n in range(12):
        assert 'error' not in run(tmp_path, f'SYN-B{n}', batch, force=explicit)
    assert scans == [tmp_path]
    assert calls.count(BUNDESBANK) == 1
