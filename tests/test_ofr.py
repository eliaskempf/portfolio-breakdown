"""Synthetic publication metadata, transport failures and shared attempt receipts."""
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from multiprocessing import get_context
from unittest.mock import Mock
from urllib.parse import parse_qs, urlparse

import pytest

from portfolio_app.market import feeds, ofr, rate_feeds
from portfolio_app.market.acquisition import Capability, Failure, Gateway, Unavailable, fresh_request
from portfolio_app.market.official_feeds import sofr_ofr
from portfolio_app.market.us_publications import publication_dates, sofr_due
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.settings import state_path
from test_official_feeds import ofr as publication

FIRST, END = date(2024, 3, 1), date(2024, 3, 4)
NOW = datetime(2024, 3, 8, 21, tzinfo=timezone.utc)


def published_through(day):
    return [(str(d), {FIRST: 2.5, END: 2}.get(d, 1)) for y in range(2018, day.year + 1)
            for d in sorted(publication_dates(y, repo=True)) if d <= day]


POINTS = published_through(date(2024, 3, 5))


@pytest.mark.parametrize('section,key,value', [
    ('unit', 'name', 'Basis points'), ('unit', 'magnitude', 2), ('unit', 'magnitude', False),
    ('schedule', 'observation_frequency', 'Monthly'), ('schedule', 'observation_period', 'Month'),
    ('schedule', 'start_date', '2020-01-02'), ('description', 'name', 'SOFR averages'),
    ('description', 'vintage_approach', 'Preliminary'), ('release', 'long_name', 'Synthetic source')])
def test_ofr_requires_daily_percent_and_matching_publisher(section, key, value):
    body = json.loads(publication([(str(FIRST), 1)]))
    body['FNYR-SOFR-A']['metadata'][section][key] = value
    with pytest.raises(DataError):
        sofr_ofr(FIRST, END, lambda _: json.dumps(body).encode())


def test_unconfirmed_disclosure_edits_fail_closed():
    body = json.loads(publication([(str(FIRST), 1)]))
    body['FNYR-SOFR-A']['timeseries']['disclosure_edits'] = [[str(FIRST), 1]]
    with pytest.raises(DataError):
        sofr_ofr(FIRST, END, lambda _: json.dumps(body).encode())


@pytest.mark.parametrize('points', [POINTS[1:], POINTS[:-2] + [POINTS[-1]], [POINTS[0], POINTS[-1]]])
def test_incomplete_or_unclosed_ofr_history_is_not_a_rate(points):
    with pytest.raises(Unavailable):
        ofr.historical_sofr(FIRST, END, lambda _: publication(points), now=NOW)


def test_current_and_pre_inception_requests_do_not_consume_a_download():
    wire = Mock(side_effect=TimeoutError)
    for start, end in ((FIRST, NOW.date()), (FIRST, NOW.date() - timedelta(days=1)),
                       (date(2018, 4, 1), END)):
        with pytest.raises(Unavailable, match=Failure.UNSUPPORTED):
            ofr.historical_sofr(start, end, wire, now=NOW)
    wire.assert_not_called()
    with pytest.raises(TimeoutError):
        ofr.historical_sofr(FIRST, END, wire, now=NOW)
    wire.assert_called_once()


def test_timeout_and_clock_rollback_keep_the_same_series_blocked():
    wire = Mock(side_effect=TimeoutError)
    with pytest.raises(TimeoutError):
        ofr.historical_sofr(FIRST, END, wire, now=NOW)
    for clock in (NOW, NOW - timedelta(days=1), NOW + timedelta(hours=23, minutes=59)):
        with pytest.raises(Unavailable, match=Failure.LIMITED):
            ofr.historical_sofr(END, END, wire, now=clock)
    wire.assert_called_once()
    with pytest.raises(TimeoutError):
        ofr.historical_sofr(END, END, wire, now=NOW + timedelta(days=1))
    assert wire.call_count == 2


def test_new_york_long_calendar_day_still_permits_only_one_attempt():
    clock = datetime(2024, 11, 3, 4, 30, tzinfo=timezone.utc)
    wire = Mock(side_effect=TimeoutError)
    with pytest.raises(TimeoutError):
        ofr.historical_sofr(FIRST, END, wire, now=clock)
    with pytest.raises(Unavailable, match=Failure.LIMITED):
        ofr.historical_sofr(FIRST, END, wire, now=clock + timedelta(hours=24))
    wire.assert_called_once()


def test_corrupt_or_unwritable_receipt_never_permits_a_request(monkeypatch):
    folder = state_path() / 'market'
    folder.mkdir(parents=True)
    (folder/'ofr-fnyr-sofr-a.attempt').write_bytes(b'corrupted')
    wire = Mock(side_effect=TimeoutError)
    with pytest.raises(Unavailable, match=Failure.BUSY):
        ofr.historical_sofr(FIRST, END, wire, now=NOW)
    monkeypatch.setattr(ofr, 'state_path', Mock(side_effect=PermissionError))
    with pytest.raises(Unavailable, match=Failure.BUSY):
        ofr.historical_sofr(FIRST, END, wire, now=NOW)
    wire.assert_not_called()


def _attempt(day):
    try:
        ofr.historical_sofr(day, END, Mock(side_effect=TimeoutError), now=NOW)
    except TimeoutError:
        return 'sent'
    except Unavailable as exc:
        return exc.reason


def test_processes_using_different_windows_share_one_attempt():
    with ProcessPoolExecutor(max_workers=2, mp_context=get_context('spawn')) as pool:
        outcomes = list(pool.map(_attempt, (FIRST, END)))
    assert outcomes.count('sent') == 1
    assert _attempt(FIRST) == Failure.LIMITED


@pytest.fixture
def admitted(monkeypatch):
    registry = feeds.Feeds(Gateway(pause=lambda _: None))
    key = Capability.BENCHMARK, 'USD'
    assert registry.policies[key].active == (feeds.NY_FED, feeds.OFR) and not registry.policies[key].candidates
    wire = Mock(side_effect=AssertionError('Unexpected public request'))
    monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: registry)
    monkeypatch.setattr(rate_feeds, 'get_bytes', wire)
    return registry, wire


def test_a_denied_local_reservation_does_not_restart_the_full_archive_interval(admitted):
    registry, wire = admitted
    registry.policies[Capability.BENCHMARK, 'USD'] = feeds.Policy((feeds.OFR,))
    wall = [NOW]
    registry.gateway.now = lambda: wall[0]
    registry.gateway.clock = lambda: wall[0].timestamp()
    ofr._reserve(NOW - timedelta(hours=23, minutes=59, seconds=59))
    limited = rate_feeds.overnight('USD', FIRST, END)
    assert limited.value is None and limited.failures[-1].reason == Failure.LIMITED
    wire.assert_not_called()
    wall[0] += timedelta(seconds=1)
    wire.side_effect = [publication(POINTS)]
    assert rate_feeds.overnight('USD', FIRST, END).require()[FIRST] == Decimal('2.5')
    wire.assert_called_once()


def test_one_identified_history_is_projected_without_leaking_other_dates(admitted):
    _, wire = admitted
    wire.side_effect = [b'{}', publication(POINTS), b'{}']
    first = rate_feeds.overnight('USD', FIRST, FIRST)
    assert first.require() == {FIRST: Decimal('2.5')}
    assert first.source.provider == 'ofr' and first.source.origin == 'New York Fed'
    assert first.source.coverage.first == first.source.coverage.last == str(FIRST)
    assert first.source.fallback == Failure.INVALID
    request = wire.call_args_list[1]
    url = urlparse(request.args[0])
    assert url.netloc == 'data.financialresearch.gov' and url.path == '/v1/series/full'
    assert parse_qs(url.query)['mnemonic'] == ['FNYR-SOFR-A']
    assert parse_qs(url.query)['start_date'] == ['2018-04-02']
    assert request.kwargs['redirects'] is False
    second = rate_feeds.overnight('USD', END, END)
    assert second.cached and second.source.retrieved == first.source.retrieved
    assert second.require() == {END: Decimal(2)}
    assert second.source.coverage.first == second.source.coverage.last == str(END)
    assert wire.call_count == 3


def test_ofr_has_no_retry_even_when_the_first_attempt_times_out(admitted):
    _, wire = admitted
    wire.side_effect = [b'{}', TimeoutError]
    result = rate_feeds.overnight('USD', FIRST, END)
    assert [(a.provider, a.reason) for a in result.failures] == [('ny-fed', Failure.INVALID), ('ofr', Failure.TEMPORARY)]
    assert wire.call_count == 2


def test_corrected_primary_retires_old_ofr_windows_even_during_an_outage(admitted):
    _, wire = admitted
    wire.side_effect = [b'{}', publication(POINTS),
        b'{"refRates":[{"type":"SOFR","effectiveDate":"2024-03-01","percentRate":3.0}]}', b'{}']
    assert rate_feeds.overnight('USD', FIRST, END).require()[FIRST] == Decimal('2.5')
    with fresh_request():
        assert rate_feeds.overnight('USD', FIRST, FIRST).require()[FIRST] == Decimal(3)
    unavailable = rate_feeds.overnight('USD', FIRST, END)
    assert unavailable.value is None
    assert unavailable.failures[-1].reason == Failure.LIMITED


def test_ofr_must_agree_with_prior_primary_observations(admitted):
    _, wire = admitted
    wire.side_effect = [
        b'{"refRates":[{"type":"SOFR","effectiveDate":"2024-03-01","percentRate":3.0}]}',
        b'{}', publication(POINTS)]
    assert rate_feeds.overnight('USD', FIRST, FIRST).require()[FIRST] == Decimal(3)
    conflicting = rate_feeds.overnight('USD', FIRST, END)
    assert conflicting.value is None and conflicting.failures[-1].reason == Failure.CONFLICT


def test_republished_sofr_explains_possible_revisions_to_a_study(admitted):
    from portfolio_app.studies.study_market import benchmark_history

    _, wire = admitted
    wire.side_effect = [b'{}', publication(POINTS)]
    series = benchmark_history('USD', FIRST, END)
    assert series.provenance.provider == 'ofr' and series.provenance.origin == 'New York Fed'
    assert series.values.iloc[0] == .025
    assert 'may miss subsequent revisions' in series.qualification


@pytest.mark.parametrize('when,effective,revised', [
    ('2026-04-03T15:00:00Z', '2026-04-01', True),
    ('2026-04-06T11:59:59Z', '2026-04-01', True),
    ('2026-04-06T12:00:00Z', '2026-04-02', False),
    ('2026-04-06T18:29:59Z', '2026-04-02', False),
    ('2026-04-06T18:30:00Z', '2026-04-02', True),
    ('2027-01-04T13:00:00Z', '2026-12-31', False),
])
def test_new_york_publication_and_revisions(when, effective, revised):
    assert sofr_due(datetime.fromisoformat(when)) == (date.fromisoformat(effective), revised)


def test_one_confirmed_file_serves_a_holiday_weekend_past_normal_coverage_ttl(admitted):
    registry, wire = admitted
    now = datetime.fromisoformat('2024-04-02T18:31:00Z')
    registry.gateway.now = lambda: now
    wire.side_effect = [b'{}', publication(published_through(date(2024, 4, 1))), b'{}', b'{}']
    first = rate_feeds.overnight('USD', END, date(2024, 3, 28))
    assert max(first.require()) == date(2024, 3, 28)
    now += timedelta(hours=5)
    weekend = rate_feeds.overnight('USD', date(2024, 3, 5), date(2024, 3, 31))
    assert weekend.cached and weekend.source.retrieved == first.source.retrieved
    assert min(weekend.require()) == date(2024, 3, 5)
    assert max(weekend.require()) == date(2024, 3, 28)
    # The confirmation row is never redirected to a later request.
    assert rate_feeds.overnight('USD', END, date(2024, 4, 1)).value is None
    assert sum('financialresearch' in call.args[0] for call in wire.call_args_list) == 1


@pytest.mark.parametrize('kind', ['missing', 'disagree', 'agree'])
def test_publications_cannot_omit_a_repo_day_or_contradict_partial_primary(admitted, kind):
    _, wire = admitted
    skip, last = date(2024, 3, 5), date(2024, 3, 6)
    points = published_through(date(2024, 3, 7))
    if kind == 'missing':
        points = [(stamp, rate) for stamp, rate in points if stamp != str(skip)]
    primary = [{'type': 'SOFR', 'effectiveDate': str(d), 'percentRate': rate}
               for d, rate in [(END, 3 if kind == 'disagree' else 2), (last, 1)]]
    wire.side_effect = [json.dumps({'refRates': primary}).encode(), publication(points)]
    answer = rate_feeds.overnight('USD', END, last)
    assert answer.failures[0].reason == Failure.INCOMPLETE and wire.call_count == 2
    if kind == 'agree':
        assert answer.require() == {END: Decimal(2), skip: Decimal(1), last: Decimal(1)}
    else:
        expected = Failure.CONFLICT if kind == 'disagree' else Failure.INCOMPLETE
        assert answer.value is None and answer.failures[-1].reason == expected


def test_first_primary_crossing_the_revision_boundary_cannot_serve_a_new_edition(admitted):
    registry, wire = admitted
    now = datetime.fromisoformat('2024-03-05T19:29:59Z')
    registry.gateway.now = lambda: now

    def request(url, **kwargs):
        nonlocal now
        now += timedelta(seconds=1)
        return b'{"refRates":[{"type":"SOFR","effectiveDate":"2024-03-04","percentRate":2.5}]}'

    wire.side_effect = request
    old = rate_feeds.overnight('USD', END, END)
    assert old.value is None and old.failures[-1].reason == Failure.INCOMPLETE
    assert rate_feeds.overnight('USD', END, END).require() == {END: Decimal('2.5')}
    assert wire.call_count == 2


def test_a_current_window_never_spends_the_archive_attempt(admitted):
    registry, wire = admitted
    registry.gateway.now = lambda: datetime.fromisoformat('2024-03-05T21:00:00Z')
    wire.side_effect = [b'{}']
    assert rate_feeds.overnight('USD', FIRST, END).value is None
    wire.assert_called_once()
    assert not (state_path() / 'market' / 'ofr-fnyr-sofr-a.attempt').exists()


def test_simultaneous_different_windows_share_one_archive_before_date_selection(admitted):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    registry, wire = admitted
    registry.policies[Capability.BENCHMARK, 'USD'] = feeds.Policy((feeds.OFR,))
    started, joined = Event(), Event()
    record = registry.gateway._record

    def note(capability, provider, event):
        if event == 'coalesced':
            joined.set()
        record(capability, provider, event)

    def serve(url, **kwargs):
        started.set()
        assert joined.wait(4)
        return publication(POINTS)

    registry.gateway._record = note
    wire.side_effect = serve
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(rate_feeds.overnight, 'USD', FIRST, FIRST)
        assert started.wait(4)
        b = pool.submit(rate_feeds.overnight, 'USD', END, END)
        assert a.result().require() == {FIRST: Decimal('2.5')}
        assert b.result().require() == {END: Decimal(2)}
    wire.assert_called_once()


@pytest.mark.parametrize('bad', ['gap', 'premature', None])
def test_pre_inception_study_lookback_checks_later_sofr_without_ofr(monkeypatch, bad):
    from portfolio_app.studies.bank_rates import benchmark_start

    first, end = date(2018, 4, 2), date(2018, 4, 6)
    start = benchmark_start('USD', first, end)
    assert start < first
    dates = [first + timedelta(days=i) for i in range(5)]
    if bad == 'gap':
        dates.pop(2)
    if bad == 'premature':
        dates.insert(0, date(2018, 3, 29))
    payload = {'refRates': [dict(type='SOFR', effectiveDate=str(d), percentRate=3) for d in dates]}
    get = Mock(return_value=json.dumps(payload).encode())
    registry = feeds.Feeds(Gateway(now=lambda: NOW))
    monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: registry)
    monkeypatch.setattr(rate_feeds, 'get_bytes', get)
    monkeypatch.setattr(rate_feeds, 'historical_sofr', lambda *a, **k: pytest.fail('Ineligible OFR'))
    result = rate_feeds.overnight('USD', start, end)
    if bad:
        assert result.value is None
        assert [f.reason for f in result.failures] == [Failure.INCOMPLETE if bad == 'gap' else Failure.CONFLICT]
    else:
        assert result.require() == dict.fromkeys(dates, Decimal('3'))
    get.assert_called_once()
