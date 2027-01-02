"""Acquisition order is independent of observed dates and the append-only audit chain."""
from dataclasses import replace
from decimal import Decimal
import json
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.market.acquisition import Coverage, Provenance
from portfolio_app.market.contracts import DailyBars
from portfolio_app.performance import personal_market
from portfolio_app.performance.history_observations import (
    FILE, Observation, ObservationStore, active_observations, add_observation, load_observations, save_observations,
)
from portfolio_app.performance.personal_market import fetch_fx, fetch_security_prices, merge_download
from portfolio_app.portfolio.holdings import DataError
from test_history_download import setup

DAY = '2026-03-04'


def download(monkeypatch, kind, minute, value, *, received=55, ticker='SYN'):
    def daily(request):
        zone, venue = ('UTC', '') if kind == 'fx' else ('America/New_York', 'NYQ')
        coverage = Coverage(DAY, 'EUR', DAY, DAY, True, venue=venue, zone=zone, confirmed_through=DAY)
        source = Provenance('yahoo', 'Yahoo Finance', request.basis, f'2026-03-05T09:{received:02d}:00Z',
                            coverage, started=f'2026-03-05T09:{minute:02d}:00Z')
        frame = pd.DataFrame({'Close': [value], 'Stock Splits': [0.]}, index=pd.to_datetime([DAY]))
        return DailyBars(frame, 'EUR', zone=zone, venue=venue, source=source)
    monkeypatch.setattr(personal_market, 'current_market', lambda *_: SimpleNamespace(daily=daily))
    if kind == 'fx':
        return fetch_fx('USD', 'EUR', DAY, DAY)
    return fetch_security_prices(ticker, 'position-0', DAY, DAY)


def publish(directory, observations):
    store, revision = load_observations(directory)
    updated = merge_download(store, observations)
    if updated is not store:
        save_observations(directory, updated, revision)
    return load_observations(directory)[0]


@pytest.mark.parametrize('kind', ['price', 'fx'])
@pytest.mark.parametrize('earlier,later', [(20, 0), (0, 20)])
def test_receipt_survives_reload_without_adding_matching_valuations(tmp_path, monkeypatch, kind, earlier, later):
    from portfolio_app.performance import history_observations as history

    initial = publish(tmp_path, download(monkeypatch, kind, earlier, 120., received=48))
    path = tmp_path / FILE
    rows = json.loads(path.read_bytes())['observations']
    latest = publish(tmp_path, download(monkeypatch, kind, later, 120., received=49))
    assert json.loads(path.read_bytes())['observations'] == rows
    assert len(latest.observations) == 1 and latest.active[0].id == initial.active[0].id
    original = path.read_bytes()
    monkeypatch.setattr(history, '_parsed_stores', history.OrderedDict())
    with pytest.raises(DataError, match='conflicts'):
        publish(tmp_path, download(monkeypatch, kind, 10, 105., received=53))
    assert path.read_bytes() == original
    current = publish(tmp_path, download(monkeypatch, kind, 40, 105.))
    assert len(current.observations) == 2 and current.active[0].amount == 105
    assert current.active[0].replaces == initial.active[0].id
    assert json.loads(path.read_bytes())['observations'][0] == rows[0]


@pytest.mark.parametrize('kind', ['price', 'fx'])
def test_manual_row_and_its_audit_trail_survive_newer_downloads(tmp_path, monkeypatch, kind):
    current = publish(tmp_path, download(monkeypatch, kind, 20, 120.))
    old, = current.active
    manual = Observation('manual', kind, old.subject, DAY, Decimal('77'), old.currency,
                         target=old.target, source='manual: verified', replaces=old.id)
    save_observations(tmp_path, add_observation(current, manual), load_observations(tmp_path)[1])
    before = (tmp_path / FILE).read_bytes()
    after = publish(tmp_path, download(monkeypatch, kind, 40, 105.))
    assert active_observations(after) == (manual,) and after.observations[0] == old
    assert (tmp_path / FILE).read_bytes() == before


def test_a_mixed_download_is_atomic_and_unattributed_corrections_are_rejected(tmp_path, monkeypatch):
    prices = download(monkeypatch, 'price', 30, 120.)
    store = publish(tmp_path, prices)
    stale, = download(monkeypatch, 'price', 20, 105.)
    unverified = Observation('new', 'price', stale.subject, DAY, 105, 'EUR', source=stale.source,
                             listing=stale.listing, calendar=stale.calendar, exchange_timezone=stale.exchange_timezone)
    batch = personal_market._DownloadMerge(store)
    for conflict in (stale, unverified):
        with pytest.raises(DataError, match='conflicts'):
            batch.add((replace(stale, subject='position-1', id='independent'), conflict))
        assert batch.result() is store
    batch.add(download(monkeypatch, 'fx', 40, 1.2))
    assert [row.amount for row in batch.result().active] == [120, Decimal('1.2')]


def test_legacy_value_gains_comparison_evidence_without_replacing_its_original_id(tmp_path, monkeypatch):
    fresh, = download(monkeypatch, 'price', 20, 120.)
    original = Observation('legacy', 'price', fresh.subject, DAY, 120., 'EUR', source=fresh.source,
                           listing=fresh.listing, calendar=fresh.calendar, exchange_timezone=fresh.exchange_timezone)
    save_observations(tmp_path, ObservationStore((original,)), None)
    old = json.loads((tmp_path / FILE).read_bytes())['observations']
    publish(tmp_path, (fresh,))
    with pytest.raises(DataError, match='conflicts'):
        publish(tmp_path, download(monkeypatch, 'price', 10, 105.))
    assert json.loads((tmp_path / FILE).read_bytes())['observations'] == old


def test_background_recheck_tracks_agreement_without_undoing_concurrent_manual_edits(tmp_path, monkeypatch):
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.performance.personal_history_refresh import HistoryRefresher
    from portfolio_app.portfolio.positions import read_snapshot

    journal, scope = setup(tmp_path)
    publish(tmp_path, download(monkeypatch, 'price', 0, 120.))
    revision = read_snapshot(tmp_path/'holdings.csv').revision

    def refresh(*args):
        return merge_download(args[3], download(monkeypatch, 'price', 20, 120.)), []

    worker = HistoryRefresher(download=refresh)
    inputs = tmp_path, journal, scope, DAY, DAY, 'EUR', revision, load_journal(tmp_path)[1]
    assert not worker._run(*inputs)
    with pytest.raises(DataError, match='conflicts'):
        publish(tmp_path, download(monkeypatch, 'price', 10, 105.))

    def edit(*args):
        before, revision = load_observations(tmp_path)
        manual = Observation('manual', 'price', 'position-0', DAY, 88, 'EUR',
                             source='manual', replaces=before.active[0].id)
        save_observations(tmp_path, add_observation(before, manual), revision)
        return merge_download(args[3], download(monkeypatch, 'price', 30, 120.)), []

    assert not HistoryRefresher(download=edit)._run(*inputs)
    assert load_observations(tmp_path)[0].active[0].id == 'manual'

def test_identical_delivery_updates_only_a_private_confirmation_cache(tmp_path, monkeypatch):
    from portfolio_app.performance import history_observations as history

    initial = publish(tmp_path, download(monkeypatch, 'price', 5, 120.))
    path = tmp_path / FILE
    baseline = path.read_bytes()
    copy = tmp_path / 'different-workspace'
    copy.mkdir()
    (copy / FILE).write_bytes(baseline)
    old_revision = load_observations(tmp_path)[1]
    stale = merge_download(initial, download(monkeypatch, 'price', 10, 105.))
    matched = merge_download(initial, download(monkeypatch, 'price', 15, 120.))
    fresh = publish(tmp_path, download(monkeypatch, 'price', 20, 120.))
    assert fresh.active[0].confirmed > initial.active[0].confirmed
    assert path.read_bytes() == baseline and not (tmp_path / '.backups').exists()
    save_observations(tmp_path, matched, old_revision)
    assert load_observations(tmp_path) == (fresh, old_revision)
    with pytest.raises(DataError):
        save_observations(tmp_path, stale, old_revision)
    assert path.read_bytes() == baseline and not (tmp_path / '.backups').exists()
    monkeypatch.setattr(history, '_parsed_stores', history.OrderedDict())
    assert load_observations(tmp_path) == (fresh, old_revision)
    assert load_observations(copy) == (initial, old_revision)
    assert publish(copy, download(monkeypatch, 'price', 10, 105.)).active[0].amount == 105

    # A user edit to another holding keeps the latest market check and ordinary backup.
    added = Observation('manual', 'price', 'other', DAY, 10, 'EUR')
    save_observations(tmp_path, add_observation(initial, added), old_revision)
    updated, new_revision = load_observations(tmp_path)
    assert new_revision != old_revision and updated.active == (*fresh.active, added)
    assert next((tmp_path/'.backups').glob('*.json')).read_bytes() == baseline
    assert json.loads(path.read_bytes())['market_confirmations'][0][2] == fresh.active[0].confirmed.isoformat()


def test_refresh_of_one_listing_preserves_other_confirmations_and_boundaries(tmp_path, monkeypatch):
    price = download(monkeypatch, 'price', 5, 120.)
    fx = download(monkeypatch, 'fx', 5, 1.2)
    manual = Observation('manual', 'price', 'other', DAY, 10, 'EUR')
    initial = publish(tmp_path, (*price, manual, *fx))
    earlier = merge_download(initial, download(monkeypatch, 'fx', 15, 1.2))
    revision = load_observations(tmp_path)[1]
    publish(tmp_path, download(monkeypatch, 'price', 20, 120.))
    save_observations(tmp_path, earlier, revision)
    current, _ = load_observations(tmp_path)
    assert [r.confirmed.minute if hasattr(r, 'confirmed') else None for r in current.active] == [20, None, 15]
    assert not (tmp_path / '.backups').exists()
    with pytest.raises(DataError):
        publish(tmp_path, download(monkeypatch, 'fx', 13, 1.19))
    assert publish(tmp_path, download(monkeypatch, 'fx', 16, 1.19)).active[-1].amount == Decimal('1.19')

def test_manual_and_more_recent_rows_cannot_be_retired_by_a_changed_key(monkeypatch):
    prior, = download(monkeypatch, 'price', 30, 120.)
    old = ObservationStore((prior,))
    moved, = download(monkeypatch, 'price', 10, 105.)
    moved = replace(moved, subject='moved', replaces=prior.id)
    with pytest.raises(DataError, match='conflicts'):
        merge_download(old, (moved,))
    manual = ObservationStore((Observation(prior.id, 'price', 'manual', DAY, 120., 'GBP',
                                           source='manual: reviewed'),))
    assert merge_download(manual, (moved,)) is manual


def test_background_agreement_keeps_later_request_across_a_second_writer(tmp_path, monkeypatch):
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.performance.personal_history_refresh import HistoryRefresher
    from portfolio_app.portfolio.positions import read_snapshot

    journal, scope = setup(tmp_path)
    publish(tmp_path, download(monkeypatch, 'price', 0, 120.))
    revision = read_snapshot(tmp_path/'holdings.csv').revision

    def refresh(*args):
        later = merge_download(args[3], download(monkeypatch, 'price', 20, 120.))
        publish(tmp_path, download(monkeypatch, 'price', 10, 120.))
        return later, []

    worker = HistoryRefresher(download=refresh)
    inputs = tmp_path, journal, scope, DAY, DAY, 'EUR', revision, load_journal(tmp_path)[1]
    assert not worker._run(*inputs)
    assert load_observations(tmp_path)[0].active[0].confirmed.minute == 20
    with pytest.raises(DataError, match='conflicts'):
        publish(tmp_path, download(monkeypatch, 'price', 15, 105.))


@pytest.mark.parametrize('bad', [
    None, [], [[True, 1, '2026-03-05T09:00:00Z']], [[0, 2, '2026-03-05T09:00:00Z']],
    [[0, 1, '2026-03-05T09:00:00']], [[0, 1, '2026-03-05T09:00:00Z']] * 2,
])
def test_corrupt_checks_withhold_automatic_changes_and_preserve_manual_edits(tmp_path, monkeypatch, bad):
    from portfolio_app.performance import history_confirmations as confirmations

    original = publish(tmp_path, download(monkeypatch, 'price', 0, 120.))
    publish(tmp_path, download(monkeypatch, 'price', 20, 120.))
    path = tmp_path / confirmations.FILE
    corrupt = dict(json.loads(path.read_bytes()), market_confirmations=bad)
    path.write_text(json.dumps(corrupt))
    baseline = (tmp_path / FILE).read_bytes()
    restored, revision = load_observations(tmp_path)
    assert restored == original
    with pytest.raises(DataError):
        publish(tmp_path, download(monkeypatch, 'price', 15, 105.))
    assert (tmp_path / FILE).read_bytes() == baseline
    manual = Observation('manual', 'price', 'position-0', DAY, 77, 'EUR', replaces=original.active[0].id)
    save_observations(tmp_path, add_observation(restored, manual), revision)
    assert load_observations(tmp_path)[0].active == (manual,)


def test_confirmations_are_compact_and_prior_readers_can_still_decode_rows(tmp_path, monkeypatch):
    class Ticker(str):
        pass
    first, = download(monkeypatch, 'price', 20, 120.)
    rows = tuple(replace(first, subject=f'SYN-{index}', id=f'row-{index}', listing=Ticker('SYN'))
                 for index in range(500))
    result = publish(tmp_path, rows)
    saved = json.loads((tmp_path / FILE).read_bytes())
    assert len(saved['market_confirmations']) == 1
    assert saved['market_confirmations'][0][:2] == [0, len(rows)]
    assert len(json.dumps(saved['market_confirmations'])) < 100
    legacy = ObservationStore(tuple(Observation(**row) for row in saved['observations']))
    assert all(o.amount == 120 for o in legacy.active)
    assert result.active[0].confirmed == first.confirmed


def test_cash_and_manual_values_cannot_acquire_a_download_confirmation(tmp_path):
    from portfolio_app.performance import history_observations as history

    row = Observation('manual', 'price', 'position-0', DAY, 120, 'EUR')
    save_observations(tmp_path, ObservationStore((row,)), None)
    data = json.loads((tmp_path / FILE).read_bytes())
    data['market_confirmations'] = [[0, 1, '2026-03-05T09:20:00Z']]
    with pytest.raises(DataError):
        history.from_dict(data)
    data['observations'][0].update(source='Synthetic', kind='value')
    with pytest.raises(DataError):
        history.from_dict(data)


def test_a_manual_edit_of_a_downloaded_row_drops_the_automatic_confirmation(tmp_path, monkeypatch):
    saved = publish(tmp_path, download(monkeypatch, 'fx', 5, 1.2))
    first, = saved.active
    change = replace(first, id='manual', source='manual: checked', amount=Decimal('1.17'), replaces=first.id)
    save_observations(tmp_path, add_observation(saved, change), load_observations(tmp_path)[1])
    reopened = load_observations(tmp_path)[0]
    assert type(reopened.active[0]) is Observation and reopened.active[0].manual
    assert reopened.active[0].amount == Decimal('1.17')
    assert publish(tmp_path, download(monkeypatch, 'fx', 30, 1.2)) == reopened
