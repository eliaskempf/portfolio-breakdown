"""Synthetic reference refreshes through the same shared feeds as the app."""
from datetime import date
import json
from unittest.mock import Mock

import pytest

from portfolio_app.derivatives import contract_margin as margins, derivative_market as exchange
from portfolio_app.market.acquisition import Capability, Failure, Gateway, Unavailable
from portfolio_app.market.feeds import ECB_ESTR, ECB_SNAPSHOT, Feeds, Policy
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.studies import futures_market, futures_reference
from test_derivative_market import synthetic_statistics
from test_futures_comparison import synthetic_reference_html


def test_explicit_study_refresh_rechecks_same_business_day_and_respects_cooldown(tmp_path, monkeypatch):
    gateway = Feeds(Gateway(pause=lambda _: None))
    product = exchange.CATALOG['FMWN']
    day = date(2001, 1, 3)
    url = exchange._url(product, day)
    reports = synthetic_statistics()
    first = json.dumps(reports)
    reports['dataRows'][1]['dSettle'] = 411
    stats = Mock(side_effect=[first, json.dumps(reports), Unavailable(Failure.LIMITED, 600)])

    def get(target, *, redirects=True):
        if target == product.source:
            return '<script data-product="33934">{"busDate":"20010103","productId":"33934"}</script>'
        assert target == url and not redirects
        return stats()

    monkeypatch.setattr(exchange, 'public_feeds', lambda: gateway)
    monkeypatch.setattr(exchange, '_get', get)
    assert futures_market.refresh_quote(tmp_path)['price'] == 410
    updated = futures_market.refresh_quote(tmp_path)
    assert updated['price'] == 411 and updated['source'] == url
    # Ordinary readers share the correction, including its original retrieval time.
    saved = exchange.fetch_settlement(exchange.make_contract('FMWN', '2001-03-16'), day)
    assert saved.price == 411 and saved.observed_at == updated['requested_at'] <= updated['fetched_at']
    assert stats.call_count == 2
    for _ in range(2):
        with pytest.raises(DataError):
            futures_market.refresh_quote(tmp_path)
    assert stats.call_count == 3
    assert futures_market.load_observation(tmp_path, futures_market.QUOTE_FILE) == updated


def test_partial_margin_refresh_keeps_a_separate_stale_book_and_rechecks_after_backoff(monkeypatch):
    now = [0.]
    clock = lambda: now[0]
    feed = Feeds(Gateway(clock=clock, pause=lambda _: None))
    reader = margins.PublicMargins(clock=clock)
    table = synthetic_reference_html()[1].encode()
    partial = table.replace(b'1800', b'-').replace(b'2000', b'2100')
    wire = Mock(side_effect=[table, partial, table.replace(b'2000', b'2200')])
    monkeypatch.setattr(margins, 'public_feeds', lambda: feed)
    monkeypatch.setattr(margins, 'get_bytes', wire)
    monkeypatch.setattr(margins, 'public_margins', reader)
    try:
        initial = margins.download_overnight()
        current = margins.download_overnight(refresh=True)
        assert current.rates['FMWN', 1].initial == 2100 and ('FMWN', -1) not in current.rates
        with pytest.raises(DataError, match='IBKR'):
            futures_reference._reference(('2001-01-03', .03), current)
        assert reader.read() == (initial, False, True)
        now[0] = 299
        assert reader.read() == (initial, False, True)
        assert wire.call_count == 2
        now[0] = 300
        assert reader.read() == (initial, True, True)
        reader._task.result(timeout=3)
        latest, pending, stale = reader.read()
        assert latest.rates['FMWN', 1].initial == 2200 and latest.rates['FMWN', -1].initial == 1800
        assert not pending and not stale
        assert wire.call_count == 3
        assert all(not call.kwargs['redirects'] for call in wire.call_args_list)
    finally:
        reader._pool.shutdown()


def test_without_a_prior_book_missing_directions_stay_unknown():
    table = synthetic_reference_html()[1]
    incoming = margins.parse_overnight(table.replace('1800', '-'))
    reader = margins.PublicMargins(fetch=lambda: incoming)
    try:
        current = reader.download()
        assert reader.read() == (current, False, False)
        assert ('FMWN', -1) not in current.rates
        assert current.rates['FMWN', 1].initial == 2000
    finally:
        reader._pool.shutdown()


def test_scanner_joining_an_older_request_cannot_undo_a_later_revision(monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from dataclasses import replace
    from datetime import datetime, timedelta, timezone
    from threading import Event

    from portfolio_app.derivatives.settlement_archive import SettlementArchive
    from portfolio_app.derivatives.settlement_collection import scan_dates

    now = datetime(2026, 1, 5, 21, tzinfo=timezone.utc)
    clock = [now]
    registry = Feeds(Gateway(now=lambda: clock[0]))
    started, joined, release = Event(), Event(), Event()
    record = registry.gateway._record

    def track(*args):
        if args[-1] == 'coalesced':
            joined.set()
        record(*args)

    def deferred(url, **options):
        started.set()
        assert release.wait(5)
        return json.dumps(synthetic_statistics())

    monkeypatch.setattr(exchange, 'public_feeds', lambda: registry)
    monkeypatch.setattr(exchange, '_get', deferred)
    monkeypatch.setattr(registry.gateway, '_record', track)
    contract = exchange.make_contract('FMWN', '2001-03-16')
    day = '2001-01-02'
    source = exchange._url(exchange.CATALOG['FMWN'], date.fromisoformat(day))
    archive = SettlementArchive(tmp_path)
    original = exchange.parse_settlement(synthetic_statistics(), contract, day, source=source,
        observed_at=(now - timedelta(minutes=1)).isoformat())
    archive.record(contract, original)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(exchange.fetch_settlement, contract, day)
        try:
            assert started.wait(5)
            revision = replace(original, price=412, observed_at=(now+timedelta(seconds=5)).isoformat())
            archive.record(contract, revision)
            second = pool.submit(scan_dates, tmp_path, contract, [day],
                                 now=now+timedelta(seconds=10), refresh=False)
            assert joined.wait(5)
            clock[0] += timedelta(seconds=15)
        finally:
            release.set()
        assert first.result().observed_at == now.isoformat()
        assert second.result()[day]['status'] == 'checked'
    assert archive.latest(contract, day) == revision and archive.load(contract, day) == original


@pytest.mark.parametrize('restart', [True, False])
@pytest.mark.parametrize('bad', ['older rate', 'older margins', 'conflicting margins', 'contradictory alternative',
                                 'unrelated date'])
def test_whole_saved_reference_survives_conflicting_refresh(monkeypatch, tmp_path, restart, bad):
    from dataclasses import replace
    from datetime import datetime, timedelta, timezone
    from portfolio_app.market.target_calendar import FRANKFURT, estr_expected

    def registry():
        return Feeds(Gateway(pause=lambda _: None), {(Capability.BENCHMARK, 'snapshot'): Policy((ECB_SNAPSHOT,))})

    feeds = registry()
    now = datetime.now(timezone.utc)
    effective = estr_expected(now.astimezone(FRANKFURT).date(), now)
    ecb, ibkr = synthetic_reference_html()
    point = [effective, '1.25']
    book = [margins.parse_overnight(ibkr, observed=now)]

    def read_page(url, **options):
        assert url == futures_reference.ECB_URL and not options['redirects']
        return ecb.replace('02-01-2025', point[0].strftime('%d-%m-%Y')).replace('1.25', point[1]).encode()

    monkeypatch.setattr(futures_reference, 'get_bytes', read_page)
    monkeypatch.setattr(futures_reference, 'download_overnight', lambda **kwargs: book[0])
    monkeypatch.setattr(futures_reference, 'public_feeds', lambda: feeds)
    before = futures_reference.refresh_references(tmp_path)
    path = tmp_path / futures_reference.REFERENCE_FILE
    saved = path.read_bytes()
    if restart:
        feeds = registry()
    if bad == 'older rate':
        point[0] -= timedelta(days=1)
    elif bad == 'unrelated date':
        ecb = ecb.replace('</tr><tr>', '</tr></table><table><tr>')
        point[1] = '2.75'
    elif bad == 'older margins':
        book[0] = replace(book[0], observed=now - timedelta(minutes=5))
    elif bad == 'conflicting margins':
        book[0] = margins.parse_overnight(ibkr.replace('2000', '1900'), observed=now)
    else:
        feeds.policies[Capability.BENCHMARK, 'snapshot'] = Policy((ECB_SNAPSHOT, ECB_ESTR))
        monkeypatch.setattr(futures_reference, 'get_bytes', Mock(side_effect=Unavailable(Failure.DENIED)))
        value = f'KEY,TIME_PERIOD,OBS_VALUE\nEST.B.EU000A2X2A25.WT,{effective},2\n'
        monkeypatch.setattr('portfolio_app.market.rate_feeds.get_bytes', lambda *a, **k: value.encode())
    with pytest.raises(DataError):
        futures_reference.refresh_references(tmp_path)
    assert path.read_bytes() == saved and futures_reference.load_references(tmp_path) == before


def test_snapshot_rejects_regression_then_accepts_authoritative_correction(monkeypatch):
    clock = [0.]
    feeds = Feeds(Gateway(clock=lambda: clock[0]), {(Capability.BENCHMARK, 'snapshot'): Policy((ECB_SNAPSHOT,))})
    ecb, _ = synthetic_reference_html()
    payloads = [ecb, ecb.replace('02-01', '01-01'), ecb.replace('1.25', '1.26')]
    wire = Mock(side_effect=[html.encode() for html in payloads])
    monkeypatch.setattr(futures_reference, 'public_feeds', lambda: feeds)
    monkeypatch.setattr(futures_reference, 'get_bytes', wire)
    day = date(2025, 1, 3)
    assert futures_reference._snapshot(day).value == ('2025-01-02', .0125)
    assert futures_reference._snapshot(day).failures[-1].reason == Failure.CONFLICT
    assert futures_reference._snapshot(day).failures[-1].suppressed
    clock[0] += 86400
    assert futures_reference._snapshot(day).value == ('2025-01-02', .0126)
    assert wire.call_count == 3


@pytest.mark.parametrize('bad', ['2.50', '1.2500000000000000001'])
def test_rejected_snapshot_after_restart_cannot_block_recovery(monkeypatch, tmp_path, bad):
    from datetime import datetime, timezone
    from portfolio_app.market.target_calendar import FRANKFURT, estr_expected

    tick = [0.]
    now = datetime.now(timezone.utc)
    effective = estr_expected(now.astimezone(FRANKFURT).date(), now)
    ecb, ibkr = synthetic_reference_html()
    ecb = ecb.replace('02-01-2025', effective.strftime('%d-%m-%Y')).encode()
    point = f'KEY,TIME_PERIOD,OBS_VALUE\nEST.B.EU000A2X2A25.WT,{effective},{bad}\n'.encode()
    page = Mock(side_effect=[ecb, Unavailable(Failure.MISSING), ecb])
    alternate = Mock(side_effect=[point, Unavailable(Failure.MISSING)])
    margin = Mock(return_value=margins.parse_overnight(ibkr, observed=now))
    policy = {(Capability.BENCHMARK, 'snapshot'): Policy((ECB_SNAPSHOT, ECB_ESTR))}
    registry = Feeds(Gateway(now=lambda: now, clock=lambda: tick[0]), policy)
    monkeypatch.setattr(futures_reference, 'download_overnight', margin)
    monkeypatch.setattr(futures_reference, 'get_bytes', page)
    monkeypatch.setattr('portfolio_app.market.rate_feeds.get_bytes', alternate)
    monkeypatch.setattr(futures_reference, 'public_feeds', lambda: registry)
    initial = futures_reference.refresh_references(tmp_path)
    registry = Feeds(Gateway(now=lambda: now, clock=lambda: tick[0]), policy)
    path = tmp_path / futures_reference.REFERENCE_FILE
    saved = path.read_bytes()
    with pytest.raises(DataError):
        futures_reference.refresh_references(tmp_path)
    assert path.read_bytes() == saved
    tick[0] += 3600.
    restored = futures_reference.refresh_references(tmp_path)
    assert restored['estr_rate'] == initial['estr_rate'] == .0125
    assert margin.call_count == 2 and alternate.call_count == 1 and page.call_count == 3


def test_saved_consumer_can_reject_page_and_select_matching_data_portal(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    from portfolio_app.market.target_calendar import FRANKFURT, estr_expected

    now = datetime.now(timezone.utc)
    effective = estr_expected(now.astimezone(FRANKFURT).date(), now)
    ecb, ibkr = synthetic_reference_html()
    ecb = ecb.replace('02-01-2025', effective.strftime('%d-%m-%Y')).replace('1.25', '2.5').encode()
    point = f'KEY,TIME_PERIOD,OBS_VALUE\nEST.B.EU000A2X2A25.WT,{effective},1.25\n'.encode()
    policy = {(Capability.BENCHMARK, 'snapshot'): Policy((ECB_SNAPSHOT, ECB_ESTR))}
    page = Mock(side_effect=[Unavailable(Failure.MISSING), ecb])
    alternate = Mock(return_value=point)
    monkeypatch.setattr(futures_reference, 'download_overnight', lambda **_: margins.parse_overnight(ibkr, observed=now))
    monkeypatch.setattr(futures_reference, 'get_bytes', page)
    monkeypatch.setattr('portfolio_app.market.rate_feeds.get_bytes', alternate)
    for reason in (Failure.MISSING, Failure.CONFLICT):
        registry = Feeds(Gateway(now=lambda: now), policy)
        monkeypatch.setattr(futures_reference, 'public_feeds', lambda: registry)
        reference = futures_reference.refresh_references(tmp_path)
        assert reference['rate_provenance']['provider'] == ECB_ESTR.id
        assert reference['rate_provenance']['fallback'] == reason
        assert reference['estr_percent'] == '1.25'
    assert page.call_count == alternate.call_count == 2


@pytest.mark.parametrize('reject_first', [False, True])
def test_shared_snapshot_download_respects_each_saved_constraint(monkeypatch, reject_first):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime, timezone
    from decimal import Decimal
    from threading import Event

    from portfolio_app.market import rate_feeds

    joined = Event()
    started = Event()
    day = date(2026, 12, 31)
    expected = date(2026, 12, 30)
    gateway = Gateway(now=lambda: datetime(2026, 12, 31, 12, tzinfo=timezone.utc))
    reader = Feeds(gateway, {(Capability.BENCHMARK, 'snapshot'): Policy((ECB_SNAPSHOT,))})
    record = gateway._record
    calls = []

    def track(capability, provider, event):
        if event == 'coalesced':
            joined.set()
        record(capability, provider, event)

    def page():
        calls.append(1)
        started.set()
        assert joined.wait(4)
        return {expected: Decimal('1.25')}

    def fresh(reject):
        def check(stamp, rate, source):
            assert stamp == expected and rate == Decimal('1.25') and source.provider == ECB_SNAPSHOT.id
            if reject:
                raise Unavailable(Failure.CONFLICT)

        return rate_feeds.estr_publication(reader, day, page, accept=check)

    monkeypatch.setattr(gateway, '_record', track)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(fresh, reject_first)
        assert started.wait(4)
        second = pool.submit(fresh, not reject_first)
        rejected, accepted = (first, second) if reject_first else (second, first)
        assert rejected.result().failures[-1].reason == Failure.CONFLICT
        assert accepted.result().require() == {expected: Decimal('1.25')}
    assert calls == [1]


@pytest.mark.parametrize('boundary', ['08:00', '09:00', 'rollback'])
@pytest.mark.parametrize('during', ['margin', 'lock'])
@pytest.mark.parametrize('alternate', [False, True])
def test_fresh_snapshot_still_due_when_the_margin_pair_is_saved(
        monkeypatch, tmp_path, boundary, during, alternate):
    from contextlib import contextmanager
    from datetime import datetime, timedelta
    from portfolio_app.market.target_calendar import estr_edition

    start = '07:59:59' if boundary == '08:00' else '08:59:59'
    clock = datetime.fromisoformat('2026-01-06T' + start + '+01:00')
    registry = Feeds(Gateway(now=lambda: clock))
    html, ibkr = synthetic_reference_html()
    lock = futures_reference.workspace_lock
    advance = False

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.astimezone(tz)

    def move(step):
        nonlocal clock
        if advance and step == during:
            clock += timedelta(seconds=-1 if boundary == 'rollback' else 2)

    def portal(*args, **kwargs):
        if alternate:
            raise Unavailable(Failure.DENIED)
        day = estr_edition(clock)[0]
        return f'KEY,TIME_PERIOD,OBS_VALUE\nEST.B.EU000A2X2A25.WT,{day},1.25\n'.encode()

    def page(*args, **kwargs):
        assert alternate
        return html.replace('02-01-2025', estr_edition(clock)[0].strftime('%d-%m-%Y')).encode()

    def margins_at_refresh(*, refresh):
        assert refresh
        move('margin')
        return margins.parse_overnight(ibkr, observed=clock)

    @contextmanager
    def waiting(directory):
        with lock(directory):
            move('lock')
            yield

    monkeypatch.setattr(futures_reference, 'datetime', Clock)
    monkeypatch.setattr(futures_reference, 'public_feeds', lambda: registry)
    monkeypatch.setattr(futures_reference, 'download_overnight', margins_at_refresh)
    monkeypatch.setattr(futures_reference, 'workspace_lock', waiting)
    monkeypatch.setattr(futures_reference, 'get_bytes', page)
    monkeypatch.setattr('portfolio_app.market.rate_feeds.get_bytes', portal)
    clock -= timedelta(seconds=10)
    original = futures_reference.refresh_references(tmp_path)
    clock += timedelta(seconds=10)
    assert original['rate_provenance']['provider'] == (ECB_SNAPSHOT if alternate else ECB_ESTR).id
    path = tmp_path / futures_reference.REFERENCE_FILE
    before = path.read_bytes()
    advance = True
    with pytest.raises(DataError, match='current ECB rate'):
        futures_reference.refresh_references(tmp_path)
    assert path.read_bytes() == before and futures_reference.load_references(tmp_path) == original
    advance = False
    clock += timedelta(seconds=5)
    updated = futures_reference.refresh_references(tmp_path)
    assert updated['estr_reference_date'] == str(estr_edition(clock)[0])
    assert datetime.fromisoformat(updated['rate_provenance']['retrieved']) == clock
