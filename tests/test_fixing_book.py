"""Production-sized *invented* calendars exercise the document cache and its clock."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import Mock

import pytest

from portfolio_app.market import fixings
from portfolio_app.market.acquisition import Capability, Failure, Gateway, fresh_request
from portfolio_app.market.feeds import ECB_EXR, ECB_XML, Feeds, Policy

TODAY = date(2026, 1, 2)
NOW = datetime(2026, 1, 2, 18, tzinfo=timezone.utc)
DAY = TODAY.isoformat()
BEFORE = '2025-12-30'
RATE = Decimal('1.2345678901234567890123456789000')


def broad():
    first = date(1999, 1, 4)
    row = {code: Decimal(index + 1) for index, code in enumerate(sorted(fixings._EXR_CODES))}
    observations = {(first + timedelta(days=i)).isoformat(): row for i in range(6800)}
    observations[BEFORE] = {'USD': Decimal('2.300'), 'GBP': Decimal('1.00E-10')}
    observations[DAY] = {'USD': RATE, 'JPY': Decimal('1E+3')}
    return observations


def request(reader, year=2026, currency='USD'):
    return fixings.dated_fixings(currency, year, TODAY, [DAY if year == 2026 else BEFORE], feeds=reader)


def test_two_annual_release_keys_share_the_bounded_process_cache(monkeypatch):
    xml = Mock(return_value=broad())
    monkeypatch.setattr(fixings, '_bulk_xml', xml)
    gateway = Gateway(now=lambda: NOW, entries=64, max_bytes=64 * 1024**2)
    reader = Feeds(gateway, {(Capability.FIXING, 'EUR'): Policy((ECB_XML,))})
    first, second, earlier, later = (request(reader, year) for year in (2025, 2026, 2025, 2026))
    assert xml.call_count == 2 and earlier.cached and later.cached
    assert first.sequence != second.sequence and (first.sequence, second.sequence) == (earlier.sequence, later.sequence)
    assert later.require()[DAY]['USD'].as_tuple() == RATE.as_tuple()
    assert earlier.require()[BEFORE]['USD'].as_tuple() == Decimal('2.300').as_tuple()
    assert 0 < gateway._size < 12 * 1024**2


def test_partial_bulk_and_complete_mirror_reuse_separate_evidence(monkeypatch):
    complete = broad()
    incomplete = {stamp: row for stamp, row in complete.items() if stamp != DAY}
    xml, exr = Mock(return_value=incomplete), Mock(return_value=complete)
    monkeypatch.setattr(fixings, '_bulk_xml', xml)
    monkeypatch.setattr(fixings, 'ecb_exr', exr)
    gateway = Gateway(now=lambda: NOW, entries=64, max_bytes=64 * 1024**2)
    reader = Feeds(gateway, {(Capability.FIXING, 'EUR'): Policy((ECB_XML, ECB_EXR))})
    for code in ('USD', 'JPY', 'USD'):
        reply = request(reader, currency=code)
        assert reply.source.provider == ECB_EXR.id and reply.source.fallback == Failure.INCOMPLETE
        assert reply.require()[DAY][code].as_tuple() == complete[DAY][code].as_tuple()
        reply.require().clear()
    assert (xml.call_count, exr.call_count) == (1, 1)
    assert 0 < gateway._size < 12 * 1024**2


@pytest.mark.parametrize('wall,tick', [(3600, 0), (0, 3600), (-1, 0), (0, -1)])
def test_running_refresh_batch_expires_on_suspend_time_or_clock_reversal(monkeypatch, wall, tick):
    ticks = [123.]
    current = [NOW]
    xml = Mock(return_value={DAY: {'USD': RATE}})
    monkeypatch.setattr(fixings, '_bulk_xml', xml)
    gateway = Gateway(now=lambda: current[0], clock=lambda: ticks[0])
    registry = Feeds(gateway, {(Capability.FIXING, 'EUR'): Policy((ECB_XML,))})
    monkeypatch.setattr(fixings, 'public_feeds', lambda: registry)
    batch = fixings.FixingBatch()
    with fresh_request():
        assert request(batch).require()[DAY]['USD'] == RATE
        assert request(batch).cached and xml.call_count == 1
        ticks[0] += tick
        current[0] += timedelta(seconds=wall)
        later = request(batch)
    if wall < 0:
        assert xml.call_count == 1 and later.failures[-1].suppressed
        assert later.value is None and later.failures[-1].reason == Failure.CONFLICT
    else:
        assert xml.call_count == 2
        assert not later.cached and later.require()[DAY]['USD'] == RATE

def test_batch_joining_a_warm_document_cannot_restart_its_lifetime(monkeypatch):
    ticks = [123.]
    current = [NOW]
    xml = Mock(return_value={DAY: {'USD': RATE}})
    monkeypatch.setattr(fixings, '_bulk_xml', xml)
    gateway = Gateway(now=lambda: current[0], clock=lambda: ticks[0])
    registry = Feeds(gateway, {(Capability.FIXING, 'EUR'): Policy((ECB_XML,))})
    monkeypatch.setattr(fixings, 'public_feeds', lambda: registry)
    first = request(registry)
    ticks[0] += 3599
    current[0] += timedelta(seconds=3599)
    batch = fixings.FixingBatch()
    warm = request(batch)
    assert warm.sequence == first.sequence and warm.cached
    # The wall clock now lags. The original monotonic lifetime still expires.
    ticks[0] += 1
    later = request(batch)
    assert not later.cached and later.sequence > warm.sequence and xml.call_count == 2
