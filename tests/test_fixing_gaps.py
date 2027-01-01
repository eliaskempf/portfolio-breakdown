"""Only an authoritative ECB archive can establish unpublished days."""
from datetime import date, datetime, timezone
from decimal import Decimal
import json

import pytest

from portfolio_app.market import feeds, fixings
from portfolio_app.market.acquisition import Capability, Failure, Gateway, fresh_request


FX = Capability.FIXING, 'EUR'
MIRROR = feeds.FRANKFURTER_BASKET
EARLY, INTERIOR, LATE = '2026-01-02', '2026-01-05', '2026-01-06'
TODAY = date.fromisoformat(LATE)


def values(*days):
    return {d: {'AUD': Decimal('1.50')} for d in days}


@pytest.fixture
def publications(monkeypatch):
    entries = {
        feeds.ECB_XML: values(EARLY, LATE), feeds.ECB_EXR: values(EARLY, INTERIOR, LATE),
        MIRROR: values(EARLY, LATE),
    }
    registry = feeds.Feeds(Gateway(now=lambda: datetime(2026, 1, 6, 18, tzinfo=timezone.utc), entries=1),
                           {FX: feeds.Policy(tuple(entries))})
    monkeypatch.setattr(fixings, '_bulk_xml', lambda: entries[feeds.ECB_XML])
    monkeypatch.setattr(fixings, 'ecb_exr', lambda _: entries[feeds.ECB_EXR])

    def basket(url, **opts):
        assert opts['hosts'] == {'api.frankfurter.dev'} and not opts['redirects']
        return json.dumps([dict(date=d, base='EUR', quote='AUD', rate=float(r['AUD']))
                           for d, r in entries[MIRROR].items()]).encode()

    monkeypatch.setattr(fixings, 'get_bytes', basket)

    def use(src, *required):
        with fresh_request():
            return fixings.dated_fixings('AUD', 2026, TODAY, required, feeds=registry, pin=src.id)

    return entries, use


@pytest.mark.parametrize('first,second', [(MIRROR, feeds.ECB_EXR), (feeds.ECB_EXR, MIRROR), (MIRROR, MIRROR)])
@pytest.mark.parametrize('initial', [(EARLY, LATE), (LATE,)])
def test_missing_unused_cell_on_a_mirror_does_not_veto_a_later_consistent_publication(
        publications, first, second, initial):
    entries, use = publications
    entries[first] = values(*initial)
    assert use(first, *initial).require() == values(*initial)
    entries[second] = values(EARLY, INTERIOR, LATE)
    assert use(second, INTERIOR).require() == values(EARLY, INTERIOR, LATE)


@pytest.mark.parametrize('order', [(feeds.ECB_XML, MIRROR), (MIRROR, feeds.ECB_XML)])
def test_agreeing_mirror_cannot_remove_an_official_gap_or_prevent_its_later_correction(publications, order):
    entries, use = publications
    for route in order:
        assert use(route, EARLY, LATE).require() == values(EARLY, LATE)
    refused = use(feeds.ECB_EXR, INTERIOR)
    assert refused.value is None and refused.failures[-1].reason == Failure.CONFLICT
    entries[feeds.ECB_XML] = values(EARLY, INTERIOR, LATE)
    assert use(feeds.ECB_XML, INTERIOR).require() == entries[feeds.ECB_XML]
    assert use(feeds.ECB_EXR, INTERIOR).require() == entries[feeds.ECB_EXR]


@pytest.mark.parametrize('change,reason', [
    ('omit', Failure.INCOMPLETE), ('revise', Failure.CONFLICT),
])
def test_mirrors_still_bind_every_observation_they_supplied(publications, change, reason):
    entries, use = publications
    assert use(MIRROR, EARLY).require() == values(EARLY, LATE)
    if change == 'omit':
        entries[feeds.ECB_EXR].pop(LATE)
    else:
        entries[feeds.ECB_EXR][LATE]['AUD'] = Decimal('1.50000000000001')
    refused = use(feeds.ECB_EXR, INTERIOR)
    assert refused.value is None and refused.failures[-1].reason == reason
