"""An incomplete delivery or mirror never displaces a confirmed correction."""
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock

import pytest

from portfolio_app.market import feeds, rate_feeds
from portfolio_app.market.acquisition import Capability, Failure, Gateway, Unavailable, fresh_request
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.studies import futures_reference
from portfolio_app.studies.study_market import BENCHMARKS
from test_agent_data_hub import END, NOW, START, content, registry


MIDDLE = START + timedelta(days=1)


def ecb(rows):
    return ('KEY,TIME_PERIOD,OBS_VALUE\n' + ''.join(
        f'EST.B.EU000A2X2A25.WT,{day},{value}\n' for day, value in rows.items())).encode()


@pytest.mark.parametrize('currency,instant', [('EUR', '2026-01-05T06:59:59Z'), ('USD', '2026-01-05T12:59:59Z')])
@pytest.mark.parametrize('delivered_after_release', [False, True])
def test_overnight_response_must_wait_for_first_publication_before_delivery(
        monkeypatch, currency, instant, delivered_after_release):
    day = date(2026, 1, 2)
    now = datetime.fromisoformat(instant)
    routes = (feeds.ECB_ESTR, feeds.ADH_EUR) if currency == 'EUR' else (feeds.NY_FED, feeds.OFR)
    reg = feeds.Feeds(Gateway(now=lambda: now), {(Capability.BENCHMARK, currency): feeds.Policy(routes)})
    original = reg.read

    def request(url, **kwargs):
        nonlocal now
        if delivered_after_release:
            now += timedelta(seconds=2)
        if currency == 'EUR':
            return ecb({day: 2})
        return b'{"refRates":[{"type":"SOFR","effectiveDate":"2026-01-02","percentRate":2}]}'

    def delayed(*args, **kwargs):
        nonlocal now
        document = original(*args, **kwargs)
        if not delivered_after_release:
            now += timedelta(seconds=2)
        return document

    monkeypatch.setattr(reg, 'read', delayed)
    monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: reg)
    monkeypatch.setattr(rate_feeds, 'get_bytes', request)
    monkeypatch.setattr(rate_feeds, 'estr_history', lambda *_: {day: Decimal('3')})
    result = rate_feeds.overnight(currency, day, now.date())
    if delivered_after_release:
        assert result.require() == {day: Decimal('2')} and result.source.provider == routes[0].id
    elif currency == 'EUR':
        assert result.require() == {day: Decimal('3')} and result.source.provider == routes[1].id
        assert result.source.fallback == Failure.CONFLICT
    else:
        assert result.value is None and result.failures[0].reason == Failure.CONFLICT


@pytest.mark.parametrize('include_early', [False, True])
def test_overnight_alternative_cannot_omit_a_published_but_calendar_optional_rate(monkeypatch, include_early):
    from test_rate_feeds import sonia_xml

    now = datetime.fromisoformat('2026-01-01T12:00:00Z')
    reg = feeds.Feeds(Gateway(now=lambda: now), {
        (Capability.BENCHMARK, 'GBP'): feeds.Policy((feeds.BOE_CSV, feeds.BOE_XML))})
    days = ['2025-12-29', '2025-12-30']
    first, last = map(date.fromisoformat, days)
    wire = Mock(side_effect=[b'DATE,IUDSOIA\n30 Dec 2025,1.25\n', sonia_xml(*days[:1+include_early])])
    monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: reg)
    monkeypatch.setattr(rate_feeds, 'get_bytes', wire)
    result = rate_feeds.overnight('GBP', first, now.date())
    assert result.failures[0].reason == Failure.INCOMPLETE and wire.call_count == 2
    if include_early:
        assert max(result.require()) == last
    else:
        assert result.value is None and result.failures[-1].reason == Failure.INCOMPLETE


def test_snapshot_cannot_use_an_archive_received_before_the_release(monkeypatch):
    now = datetime.fromisoformat('2026-01-05T06:59:59Z')
    day = date(2026, 1, 2)
    reg = feeds.Feeds(Gateway(now=lambda: now), {
        (Capability.BENCHMARK, 'snapshot'): feeds.Policy((feeds.ADH_EUR,))})
    original = reg.read

    def delayed(*args, **kwargs):
        nonlocal now
        document = original(*args, **kwargs)
        now += timedelta(seconds=2)
        return document

    monkeypatch.setattr(reg, 'read', delayed)
    monkeypatch.setattr(rate_feeds, 'estr_history', lambda *_: {day: Decimal('3')})
    result = rate_feeds.estr_publication(reg, now.date(), pytest.fail)
    assert result.value is None and result.failures[-1].reason == Failure.CONFLICT
    result = rate_feeds.estr_publication(reg, now.date(), pytest.fail)
    assert result.require() == {day: Decimal('3')} and result.source.retrieved.endswith('07:00:01+00:00')


@pytest.mark.parametrize('earlier_match', [False, True])
def test_mirror_after_revision_only_ignores_the_disqualified_rate(monkeypatch, earlier_match):
    _, wire, at = registry(monkeypatch, feeds.ECB_ESTR, feeds.ADH_EUR)
    at[0] = NOW.replace(hour=6, minute=59, second=59)

    def get(url, **kwargs):
        if wire.call_count == 1:
            at[0] += timedelta(seconds=1)
            return ecb({START: -.25 if earlier_match else -.5, MIDDLE: 0, END: 1.15})
        return content()

    wire.side_effect = get
    result = rate_feeds.overnight('EUR', START, END)
    assert result.failures[0].reason == Failure.INCOMPLETE
    if earlier_match:
        assert result.require()[END] == Decimal('1.125') and result.source.provider == feeds.ADH_EUR.id
    else:
        assert result.value is None and result.failures[-1].reason == Failure.CONFLICT
    assert wire.call_count == 2


def test_incomplete_response_cannot_withdraw_an_accepted_narrower_date(monkeypatch):
    _, wire, at = registry(monkeypatch, feeds.ECB_ESTR, feeds.ADH_EUR)
    wire.side_effect = [ecb({MIDDLE: 1}), ecb({START: 2, END: 2}), Unavailable(Failure.DENIED)]
    first = rate_feeds.overnight('EUR', MIDDLE, MIDDLE)
    assert first.require() == {MIDDLE: Decimal(1)}
    at[0] += timedelta(seconds=1)
    assert rate_feeds.overnight('EUR', START, END).value is None
    again = rate_feeds.overnight('EUR', MIDDLE, MIDDLE)
    assert again.cached and again.require() == first.value
    assert again.source == first.source and wire.call_count == 3


def test_a_partial_projection_can_only_answer_a_fully_covered_subrange(monkeypatch):
    _, wire, at = registry(monkeypatch, feeds.ECB_ESTR, feeds.ADH_EUR)
    wire.side_effect = [ecb({START: 2, END: 2}), Unavailable(Failure.DENIED), ecb({START: 2, MIDDLE: 3})]
    assert rate_feeds.overnight('EUR', START, END).value is None
    at[0] += timedelta(seconds=1)
    assert rate_feeds.overnight('EUR', START, START).cached
    result = rate_feeds.overnight('EUR', START, MIDDLE)
    assert result.require() == {START: Decimal(2), MIDDLE: Decimal(3)}
    assert not result.cached and wire.call_count == 3


@pytest.mark.parametrize('first_page', [True, False])
@pytest.mark.parametrize('authority', [feeds.ECB_ESTR, feeds.ECB_SNAPSHOT])
def test_matching_history_mirror_never_revokes_an_official_correction(monkeypatch, first_page, authority):
    reg, wire, at = registry(monkeypatch, feeds.ECB_ESTR, feeds.ADH_EUR)
    reg.policies[Capability.BENCHMARK, 'snapshot'] = feeds.Policy((authority, feeds.ADH_EUR))
    original = Decimal('1.125')
    revised = Decimal('2.126')
    at[0] = NOW.replace(hour=6, minute=35)
    updates = [ecb({END: original})] if first_page and authority == feeds.ECB_ESTR else []
    updates += [b'', content()]
    if authority == feeds.ECB_ESTR:
        updates.append(ecb({END: revised}))
    wire.side_effect = [*updates, content()]
    if first_page:
        assert rate_feeds.estr_publication(reg, NOW.date(), lambda: {END: original}).require()[END] == original
    at[0] += timedelta(minutes=5)
    assert rate_feeds.overnight('EUR', START, END).require()[END] == original
    at[0] = NOW.replace(hour=7, minute=5)
    result = rate_feeds.estr_publication(reg, NOW.date(), lambda: {END: revised})
    assert result.require() == {END: revised}
    assert result.source.provider == authority.id and wire.call_count == len(updates)


def test_disagreement_between_official_and_saved_rate_cannot_be_masked_by_matching_mirror(monkeypatch):
    reg, wire, _ = registry(monkeypatch, feeds.ECB_SNAPSHOT, feeds.ECB_ESTR, feeds.ADH_EUR, variant='snapshot')
    newer = Decimal('2.126')
    wire.side_effect = [ecb({END: newer}), content()]

    def accept(day, rate, source):
        if rate != Decimal('1.125'):
            raise Unavailable(Failure.CONFLICT)

    result = rate_feeds.estr_publication(reg, NOW.date(), lambda: {END: newer}, accept=accept)
    assert result.value is None and result.failures[-1].reason == Failure.CONFLICT


@pytest.mark.parametrize('source', [feeds.ECB_ESTR, feeds.ECB_SNAPSHOT])
def test_saved_mirrored_snapshot_accepts_only_a_later_official_correction(monkeypatch, source):
    reg, wire, _ = registry(monkeypatch, feeds.ADH_EUR, variant='snapshot')
    wire.side_effect = [content()]
    prior = rate_feeds.estr_publication(reg, NOW.date(), pytest.fail).source
    url = BENCHMARKS['EUR'][2]
    saved = dict(estr_rate=.01125, estr_percent='1.125', estr_reference_date=str(END), ecb_source=url,
                 rate_provenance=asdict(prior))
    changed = dict(saved, estr_rate=.01126, estr_percent='1.126')
    with pytest.raises(DataError):
        futures_reference._check_rate(saved, changed)
    now = (NOW + timedelta(minutes=1)).isoformat()
    corrected = replace(prior, provider=source.id, retrieved=now, started=now)
    changed.update(rate_provenance=asdict(corrected), ecb_source=futures_reference._origin(corrected))
    futures_reference._check_rate(saved, changed)
    earlier = replace(corrected, started=(NOW - timedelta(minutes=2)).isoformat())
    with pytest.raises(DataError):
        futures_reference._check_rate(saved, dict(changed, rate_provenance=asdict(earlier)))


@pytest.mark.parametrize('action', ['refresh', 'confirming rate changed'])
def test_closed_ofr_history_survives_refresh_and_changes_to_its_confirming_day(monkeypatch, action):
    from test_ofr import END as last, FIRST as first, POINTS, publication

    reg, wire, at = registry(monkeypatch, feeds.NY_FED, feeds.OFR, variant='USD')
    at[0] = NOW.replace(year=2024, month=3, day=8, hour=21)
    changed = b'{"refRates":[{"type":"SOFR","effectiveDate":"2024-03-05","percentRate":3.0}]}'
    wire.side_effect = [b'{}', publication(POINTS), b'{}' if action == 'refresh' else changed, b'{}']
    quota = Mock(side_effect=[None, Unavailable(Failure.LIMITED)])
    monkeypatch.setattr('portfolio_app.market.ofr._reserve', quota)
    original = rate_feeds.overnight('USD', first, last)
    assert original.require()[first] == Decimal('2.5')
    at[0] += timedelta(minutes=30)
    if action == 'refresh':
        with fresh_request():
            result = rate_feeds.overnight('USD', first, last)
            assert result.cached and result.require() == original.value
    else:
        confirmation = last + timedelta(days=1)
        assert rate_feeds.overnight('USD', confirmation, confirmation).require()[confirmation] == 3
    at[0] += timedelta(minutes=30)
    again = rate_feeds.overnight('USD', first, last)
    assert again.cached and again.source.retrieved == original.source.retrieved
    assert again.require() == original.value
    quota.assert_called_once()


def test_same_clock_older_partial_scope_cannot_overwrite_the_selected_correction(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    reg, wire, _ = registry(monkeypatch, feeds.ECB_ESTR, feeds.ADH_EUR)
    concurrent, release = Event(), Event()

    def reply(url, **kwargs):
        if 'agentdatahub' in url:
            raise Unavailable(Failure.DENIED)
        if 'startPeriod=2019-10-01' in url:
            concurrent.set()
            assert release.wait(5)
            return ecb({START: 1, MIDDLE: 2, END: 3})
        return ecb({END: 4})

    reg.gateway.entries = 1  # Only the validated projection can protect the correction after eviction.
    wire.side_effect = reply
    with ThreadPoolExecutor(max_workers=1) as pool:
        older = pool.submit(rate_feeds.overnight, 'EUR', START, END)
        try:
            assert concurrent.wait(5)
            assert rate_feeds.overnight('EUR', END, END).require() == {END: Decimal(4)}
        finally:
            release.set()
        answer = older.result()
    assert answer.value is None and answer.failures[0].reason == Failure.CONFLICT


def test_an_overlapping_correction_cannot_conceal_another_sonia_disagreement(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from test_rate_feeds import sonia_xml

    first, last = date(2024, 3, 4), date(2024, 3, 5)
    now = datetime.fromisoformat('2024-03-08T12:00:00Z')
    registry = feeds.Feeds(Gateway(now=lambda: now))
    waiting, release = Event(), Event()
    csv = b'DATE,IUDSOIA\n04 Mar 2024,1\n05 Mar 2024,2\n'
    recovery = b'DATE,IUDSOIA\n04 Mar 2024,1.25\n05 Mar 2024,2\n'
    xml = sonia_xml(first, last).replace(b'2024-03-05" OBS_VALUE="1.25', b'2024-03-05" OBS_VALUE="4')

    def request(url, **kwargs):
        if not waiting.is_set():
            waiting.set()
            assert release.wait(5)
            return csv
        if not release.is_set():
            return b'DATE,IUDSOIA\n04 Mar 2024,1.25\n'
        return xml if 'xml' in url.lower() else recovery

    monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: registry)
    monkeypatch.setattr(rate_feeds, 'get_bytes', request)
    with ThreadPoolExecutor(max_workers=1) as pool:
        older = pool.submit(rate_feeds.overnight, 'GBP', first, last)
        try:
            assert waiting.wait(5)
            assert rate_feeds.overnight('GBP', first, first).require() == {first: Decimal('1.25')}
        finally:
            release.set()
        answer = older.result()
    assert answer.value is None and [f.reason for f in answer.failures] == [Failure.CONFLICT] * 2
    with fresh_request():
        assert rate_feeds.overnight('GBP', first, last).require() == {first: Decimal('1.25'), last: Decimal('2')}
