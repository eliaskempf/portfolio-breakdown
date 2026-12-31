"""Synthetic €STR bulletins with public metadata and no external I/O."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
import json
from threading import Event
from unittest.mock import Mock
from urllib.parse import parse_qs, urlparse

import pytest

from portfolio_app.interface.views.studies.benchmark_notices import source_detail
from portfolio_app.market import agent_data_hub as hub, feeds, rate_feeds, transport
from portfolio_app.market.acquisition import Capability, Failure, Gateway, Unavailable, fresh_request
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.settings import state_path
from portfolio_app.studies.study_market import benchmark_history


NOW = datetime(2019, 10, 4, 10, tzinfo=timezone.utc)
START, END = date(2019, 10, 1), date(2019, 10, 3)
TITLE = 'Euro area, euro short-term rate €STR (European Central Bank, EST.B.EU000A2X2A25.WT)'
ORIGIN = 'https://data.ecb.europa.eu/data/datasets/EST/EST.B.EU000A2X2A25.WT'
PUBLISHER = 'European Central Bank Data Portal'


def document(*values):
    rows = [dict(period=str(START + timedelta(days=i)), value=v) for i, v in enumerate(values or (-.25, 0, 1.125))]
    last = rows[-1]['period']
    return dict(status='ok', apiId='overnight-reference-rates', trust='checked', data_freshness='live',
                licence_status='green', source_url=ORIGIN, answered_with=dict(place_code='EA', period=last,
                    unit='% per year', series='overnight-reference-rates:EA', source=PUBLISHER),
                data=dict(source=dict(publisher=PUBLISHER, source_url=ORIGIN), country='EA', series=TITLE,
                    frequency='D', unit='% per year', history=rows, latest=rows[-1].copy(),
                    available={'from': str(START), 'to': last, 'points': len(rows)},
                    verification=dict(checks=[dict(rows[0], field='value', ok=True, expected=rows[0]['value'])])))


def content(*values):
    return json.dumps(document(*values)).encode()


def registry(monkeypatch, *providers, variant='EUR'):
    at = [NOW]
    reg = feeds.Feeds(Gateway(now=lambda: at[0], clock=lambda: at[0].timestamp(), pause=lambda _: None),
                      {(Capability.BENCHMARK, variant): feeds.Policy(providers)})
    wire = Mock(side_effect=AssertionError('Unplanned transport'))
    monkeypatch.setattr(rate_feeds, 'get_bytes', wire)
    monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: reg)
    return reg, wire, at


@pytest.mark.parametrize('bad', [
    lambda d: d.update(status='failed'), lambda d: d.update(apiId='us-overnight-reference-rates'),
    lambda d: d.update(trust='unknown'), lambda d: d.update(licence_status='restricted'),
    lambda d: d.update(data_freshness='stale_cache'), lambda d: d.update(data_freshness='cached'),
    lambda d: d.update(source_url='other'), lambda d: d.update(truncated=True),
    lambda d: d['data'].update(country='GB'), lambda d: d['data'].update(frequency='M'),
    lambda d: d['data'].update(unit='annual fraction'), lambda d: d['data'].update(series='index'),
    lambda d: d['data'].update(truncated=True), lambda d: d['data']['source'].update(source_url='other'),
    lambda d: d['data']['source'].update(publisher='Other'), lambda d: d['answered_with'].update(place_code='US'),
    lambda d: d['answered_with'].update(period='2019-10-04'), lambda d: d['answered_with'].update(unit='EUR'),
    lambda d: d['data']['history'][1].update(value='2.5'), lambda d: d['data']['history'][1].update(value=False),
    lambda d: d['data']['history'][1].update(value=.0001), lambda d: d['data']['history'][1].update(value=101),
    lambda d: d['data']['history'][1].update(period='2019-10-01'),
    lambda d: d['data']['history'][1].update(period='2019-10-04'),
    lambda d: d['data']['history'][1].update(provisional=True), lambda d: d['data']['latest'].update(value=1.12),
    lambda d: d['data']['available'].update(points=4), lambda d: d['data']['verification'].update(checks=[]),
    lambda d: d['data']['verification']['checks'][0].update(ok=False),
    lambda d: d['data']['verification']['checks'][0].update(expected=2.5),
])
def test_unqualified_euro_publication_rejected(bad):
    doc = document()
    bad(doc)
    with pytest.raises(DataError):
        hub.parse_estr(json.dumps(doc).encode(), NOW)


def test_missing_interior_day_lag_or_duplicate_field_never_supplies_a_partial_rate():
    doc = document()
    doc['data']['history'].pop(1)
    doc['data']['available']['points'] = 2
    for payload in [json.dumps(doc).encode(), content(-.25, 0)]:
        with pytest.raises(Unavailable, match=Failure.INCOMPLETE):
            hub.parse_estr(payload, NOW)
    with pytest.raises(DataError):
        hub.parse_estr(content().replace(b'"status":', b'"status":"ok","status":'), NOW)


@pytest.mark.parametrize('history_first', [False, True])
def test_snapshot_and_history_share_the_live_archive_but_project_independently(monkeypatch, history_first):
    reg, wire, _ = registry(monkeypatch, feeds.ADH_EUR)
    reg.policies[Capability.BENCHMARK, 'snapshot'] = feeds.Policy((feeds.ADH_EUR,))
    started, joined, release = Event(), Event(), Event()
    record = reg.gateway._record

    def observe(capability, provider, event):
        record(capability, provider, event)
        if event == 'coalesced':
            joined.set()

    def fetch(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return content()

    def history():
        return rate_feeds.overnight('EUR', START, END)

    def snapshot():
        return rate_feeds.estr_publication(reg, NOW.date(), pytest.fail)

    monkeypatch.setattr(reg.gateway, '_record', observe)
    wire.side_effect = fetch
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(history if history_first else snapshot)
        assert started.wait(5)
        try:
            second = pool.submit(snapshot if history_first else history)
            assert joined.wait(2)
        finally:
            release.set()
        full, latest = (first.result(), second.result()) if history_first else (second.result(), first.result())
    assert len(full.require()) == 3 and latest.require() == {END: Decimal('1.125')}
    assert full.source.coverage.first == str(START) and latest.source.coverage.first == str(END)
    assert full.source.started == latest.source.started and full.sequence == latest.sequence
    assert history().cached
    wire.assert_called_once()
    # The explicit snapshot still requires a new read after delivery completes.
    assert not snapshot().cached and wire.call_count == 2


def test_shared_archive_does_not_grant_an_unenrolled_variant(monkeypatch):
    reg, wire, _ = registry(monkeypatch, feeds.ADH_EUR, variant='snapshot')
    wire.side_effect = [content()]
    assert rate_feeds.estr_publication(reg, NOW.date(), pytest.fail).require() == {END: Decimal('1.125')}
    denied = rate_feeds.overnight('EUR', START, END)
    assert denied.value is None and denied.failures[-1].reason == Failure.UNSUPPORTED
    wire.assert_called_once()


def test_whole_public_document_projects_narrow_dates_and_credits_the_delivery(monkeypatch):
    reg, wire, _ = registry(monkeypatch, feeds.ECB_ESTR, feeds.ADH_EUR)
    wire.side_effect = [b'', content(), b'']
    first = benchmark_history('EUR', str(START), '2019-10-02')
    assert first.benchmark == 'ESTR' and first.values.to_list() == [-.0025, 0.]
    assert first.provenance.provider == 'agent-data-hub-estr' and first.provenance.origin == 'ECB'
    assert first.provenance.fallback == Failure.INVALID
    assert 'ECB · Agent Data Hub' in source_detail(asdict(first.provenance))
    initial = wire.call_args_list[1]
    url = urlparse(initial.args[0])
    assert url.netloc == 'api.agentdatahub.de' and url.path.endswith('/overnight-reference-rates')
    assert parse_qs(url.query) == {'from': [str(START)], 'to': [str(NOW.date())], 'country': ['EA'], 'full': ['1']}
    assert initial.kwargs['redirects'] is False
    second = rate_feeds.overnight('EUR', END, NOW.date())
    assert second.cached and second.source.retrieved == first.provenance.retrieved
    assert second.require() == {END: Decimal('1.125')}
    assert second.source.coverage.first == second.source.coverage.last == str(END)
    assert wire.call_count == 3


@pytest.mark.parametrize('other', [-.25, -1.25])
def test_missing_primary_days_and_partial_evidence(monkeypatch, other):
    _, wire, _ = registry(monkeypatch, feeds.ECB_ESTR, feeds.ADH_EUR)
    wire.side_effect = [b'KEY,TIME_PERIOD,OBS_VALUE\nEST.B.EU000A2X2A25.WT,2019-10-01,-0.25\n'
                        b'EST.B.EU000A2X2A25.WT,2019-10-03,1.125\n', content(other, 0, 1.125)]
    result = rate_feeds.overnight('EUR', START, END)
    assert result.failures[0].reason == Failure.INCOMPLETE
    if other == -.25:
        assert len(result.require()) == 3
    else:
        assert result.value is None and result.failures[-1].reason == Failure.CONFLICT


def test_newer_official_correction_prevents_reuse_of_superseded_public_facts(monkeypatch):
    _, wire, at = registry(monkeypatch, feeds.ECB_ESTR, feeds.ADH_EUR)
    wire.side_effect = [b'', content(), b'KEY,TIME_PERIOD,OBS_VALUE\nEST.B.EU000A2X2A25.WT,2019-10-03,1.126\n',
                        b'', content()]
    assert len(rate_feeds.overnight('EUR', START, END).require()) == 3
    at[0] += timedelta(seconds=3)
    with fresh_request():
        assert rate_feeds.overnight('EUR', END, END).require() == {END: Decimal('1.126')}
    at[0] += timedelta(minutes=2)
    result = rate_feeds.overnight('EUR', START, END)
    assert result.value is None and result.failures[-1].reason == Failure.CONFLICT


def test_snapshot_and_history_respect_correction_cutoff_and_new_target_date(monkeypatch):
    reg, wire, at = registry(monkeypatch, feeds.ADH_EUR)
    reg.policies[Capability.BENCHMARK, 'snapshot'] = feeds.Policy((feeds.ADH_EUR,))
    at[0] = NOW.replace(hour=5, minute=59, second=59)
    wire.side_effect = [content(-.25, 0), content(), content(), content()]
    assert len(rate_feeds.overnight('EUR', START, NOW.date()).require()) == 2
    at[0] += timedelta(seconds=1)
    assert len(rate_feeds.overnight('EUR', START, NOW.date()).require()) == 3
    at[0] += timedelta(hours=1)
    assert len(rate_feeds.overnight('EUR', START, NOW.date()).require()) == 3
    snapshot = rate_feeds.estr_publication(reg, NOW.date(), pytest.fail)
    assert snapshot.require() == {END: Decimal('1.125')} and snapshot.source.provider == feeds.ADH_EUR.id
    assert wire.call_count == 4


def test_0900_boundary_uses_start_of_each_attempt(monkeypatch):
    reg, wire, at = registry(monkeypatch, feeds.ECB_SNAPSHOT, feeds.ADH_EUR, variant='snapshot')
    at[0] = NOW.replace(hour=6, minute=59, second=59)

    def prior_edition():
        at[0] += timedelta(seconds=1)
        return {END: Decimal('1.15')}

    wire.side_effect = [content()]
    snapshot = rate_feeds.estr_publication(reg, NOW.date(), prior_edition)
    assert snapshot.require() == {END: Decimal('1.125')}
    assert snapshot.source.fallback == Failure.INCOMPLETE
    wire.assert_called_once()


def test_mirror_failure_is_charged_once_and_counts_across_restarts(monkeypatch):
    _, wire, _ = registry(monkeypatch, feeds.ADH_EUR)
    wire.side_effect = TimeoutError
    answer = rate_feeds.overnight('EUR', START, END)
    assert answer.value is None and answer.failures[-1].reason == Failure.TEMPORARY
    wire.assert_called_once()
    for offset in range(1, 40):
        with pytest.raises(TimeoutError):
            hub.estr_history(wire, lambda: NOW + timedelta(seconds=offset))
    with pytest.raises(Unavailable, match=Failure.LIMITED):
        hub.estr_history(wire, lambda: NOW + timedelta(hours=23, minutes=59))
    with pytest.raises(Unavailable, match=Failure.LIMITED):
        hub.estr_history(wire, lambda: NOW - timedelta(seconds=1))
    with pytest.raises(TimeoutError):
        hub.estr_history(wire, lambda: NOW + timedelta(days=1))
    assert wire.call_count == 41


@pytest.mark.parametrize('bad', [
    {'X-Free-Tier-Remaining': '0'}, {'X-Credit-Cost': '2'}, {'X-Free-Tier-Remaining': 'unknown'},
])
def test_quota_headers_survive_process_restart_and_contain_no_input(monkeypatch, bad):
    response = BytesIO(content())
    response.headers = {**bad, 'X-Free-Tier-Reset': '2019-11-02T00:00:00Z', 'Other': 'unused-metadata'}
    opened = Mock(return_value=response)
    monkeypatch.setattr(transport, '_open', opened)
    assert len(hub.estr_history(transport.get_bytes, lambda: NOW)) == 3
    receipt = state_path() / 'market' / 'agent-data-hub.json'
    assert json.loads(receipt.read_bytes()) == {'attempts_us': [int(NOW.timestamp()) * 1_000_000],
        'until': int(datetime(2019, 11, 2, tzinfo=timezone.utc).timestamp())}
    with pytest.raises(Unavailable, match=Failure.LIMITED):
        hub.estr_history(transport.get_bytes, lambda: NOW.replace(month=11, day=1))
    opened.assert_called_once()


def _read_with_fresh_client(instant):
    try:
        hub.estr_history(Mock(return_value=content()), lambda: instant)
    except Unavailable as exc:
        return exc.reason
    return 'sent'


def test_rolling_second_is_shared_across_readers_and_processes():
    from concurrent.futures import ProcessPoolExecutor
    from multiprocessing import get_context

    start = NOW.replace(microsecond=950000)
    assert _read_with_fresh_client(start) == 'sent'
    with ProcessPoolExecutor(max_workers=1, mp_context=get_context('spawn')) as process:
        assert process.submit(_read_with_fresh_client, start + timedelta(milliseconds=100)).result() == 'sent'
        assert _read_with_fresh_client(start + timedelta(microseconds=999999)) == Failure.LIMITED
        assert process.submit(_read_with_fresh_client, start + timedelta(seconds=1)).result() == 'sent'


def test_upgrade_preserves_earlier_whole_second_reservations():
    path = state_path() / 'market' / 'agent-data-hub.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'attempts': [int(NOW.timestamp())] * 2, 'until': 0}))
    # The old file does not establish when within the second they were made.
    assert _read_with_fresh_client(NOW + timedelta(milliseconds=1200)) == Failure.LIMITED
    assert _read_with_fresh_client(NOW + timedelta(seconds=2)) == 'sent'


def test_retry_delay_starts_at_receipt_not_at_dispatch():
    at = [NOW]

    def throttled(*args, **kwargs):
        at[0] += timedelta(seconds=9)
        raise Unavailable(Failure.LIMITED, 10)

    with pytest.raises(Unavailable, match=Failure.LIMITED):
        hub.estr_history(throttled, lambda: at[0])
    assert _read_with_fresh_client(NOW + timedelta(seconds=18)) == Failure.LIMITED
    assert _read_with_fresh_client(NOW + timedelta(seconds=19)) == 'sent'


def test_explicit_cooldown_survives_restart():
    wire = Mock(side_effect=Unavailable(Failure.LIMITED, 500))
    with pytest.raises(Unavailable):
        hub.estr_history(wire, lambda: NOW)
    with pytest.raises(Unavailable):
        hub.estr_history(wire, lambda: NOW + timedelta(seconds=470))
    wire.assert_called_once()


def test_simultaneous_readers_use_one_host_allowance():
    started, release = Event(), Event()

    def wire(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return content()

    with ThreadPoolExecutor(max_workers=1) as pool:
        a = pool.submit(hub.estr_history, wire, lambda: NOW)
        assert started.wait(5)
        try:
            with pytest.raises(Unavailable, match=Failure.BUSY):
                hub.estr_history(pytest.fail, lambda: NOW)
        finally:
            release.set()
        assert len(a.result()) == 3


@pytest.mark.parametrize('bad', [b'corrupt', b'{"attempts":[true],"until":0}', b'0' * 2100])
def test_corrupt_state_refuses_before_contact(bad):
    path = state_path() / 'market' / 'agent-data-hub.json'
    path.parent.mkdir(parents=True)
    path.write_bytes(bad)
    with pytest.raises(Unavailable, match=Failure.BUSY):
        hub.estr_history(pytest.fail, lambda: NOW)


@pytest.mark.parametrize('limited,seconds', [
    ('2019-11-01T00:00:00Z', 0), ('2019-11-02T00:00:00Z', 200), ('2019-11-01T00:00:00Z', 35 * 86400),
])
@pytest.mark.parametrize('via_error', [True, False])
def test_shared_monthly_stop_and_retry_after_survive_rejected_headers(monkeypatch, limited, seconds, via_error):
    from urllib.error import HTTPError

    headers = {'X-Free-Tier-Remaining': '0', 'X-Free-Tier-Reset': limited, 'Retry-After': str(seconds)}
    opener = Mock()
    if via_error:
        opener.open.side_effect = HTTPError('https://api.agentdatahub.de/', 429, '', headers, BytesIO())
    else:
        response = BytesIO(b'No credits')
        response.headers = headers
        response.status = 429
        opener.open.return_value = response
    monkeypatch.setattr(transport, 'build_opener', lambda *args: opener)
    with pytest.raises(Unavailable, match=Failure.LIMITED):
        hub.estr_history(transport.get_bytes, lambda: NOW)
    with pytest.raises(Unavailable, match=Failure.LIMITED):
        hub.estr_history(transport.get_bytes, lambda: NOW + timedelta(days=2))
    stop = max(datetime.fromisoformat(limited).timestamp(), NOW.timestamp() + seconds)
    state = state_path() / 'market' / 'agent-data-hub.json'
    assert json.loads(state.read_bytes())['until'] == stop
    opener.open.assert_called_once()

def _assert_read_permitted(instant):
    wire = Mock(side_effect=TimeoutError)
    with pytest.raises(TimeoutError):
        hub.estr_history(wire, lambda: instant)
    wire.assert_called_once()


@pytest.mark.parametrize('via_error', [True, False])
@pytest.mark.parametrize('signals', [
    [],
    [('X-Free-Tier-Remaining', '23')],
    [('X-Credit-Cost', '1'), ('X-Free-Tier-Remaining', '1992'), ('x-free-tier-remaining', '0')],
    [('X-Credit-Cost', '1'), ('x-credit-cost', '2'), ('X-Free-Tier-Remaining', '1')],
])
def test_incomplete_or_conflicting_limits_retain_the_longest_reset(monkeypatch, via_error, signals):
    from email.message import Message
    from urllib.error import HTTPError

    headers = Message()
    for key, value in [*signals, ('Retry-After', '60'),
                        ('x-free-tier-reset', '2019-11-01T00:00:00Z'),
                        ('X-Free-Tier-Reset', '2019-11-03T02:00:00+02:00')]:
        headers[key] = value
    response = BytesIO(b'No credits')
    response.status, response.headers = 429, headers
    opened = Mock(return_value=response)
    if via_error:
        opened.side_effect = HTTPError('https://api.agentdatahub.de/', 429, '', headers, response)
    monkeypatch.setattr(transport, '_open', opened)
    with pytest.raises(Unavailable, match=Failure.LIMITED):
        hub.estr_history(transport.get_bytes, lambda: NOW)
    reset = datetime(2019, 11, 3, tzinfo=timezone.utc)
    assert _read_with_fresh_client(reset - timedelta(microseconds=1)) == Failure.LIMITED
    _assert_read_permitted(reset)
    opened.assert_called_once()


@pytest.mark.parametrize('headers', [{}, {'X-Credit-Cost': '1'}, {'X-Free-Tier-Remaining': '17'}])
def test_missing_success_quota_proof_preserves_the_observation_and_pauses_new_calls(monkeypatch, headers):
    response = BytesIO(content())
    response.headers = headers
    opened = Mock(return_value=response)
    monkeypatch.setattr(transport, '_open', opened)
    assert len(hub.estr_history(transport.get_bytes, lambda: NOW)) == 3
    assert _read_with_fresh_client(NOW + timedelta(days=2)) == Failure.LIMITED
    _assert_read_permitted(datetime(2019, 11, 1, tzinfo=timezone.utc))
    opened.assert_called_once()


@pytest.mark.parametrize('quota', [{}, {'x-Credit-Cost': '1', 'x-free-tier-remaining': '17',
                                         'x-free-tier-reset': '2019-11-01T00:00:00Z'}])
def test_short_throttle_without_monthly_exhaustion_can_recover(monkeypatch, quota):
    response = BytesIO(b'Please wait')
    response.headers = {'Retry-After': '60', **quota}
    response.status = 429
    opened = Mock(return_value=response)
    monkeypatch.setattr(transport, '_open', opened)
    with pytest.raises(Unavailable, match=Failure.LIMITED):
        hub.estr_history(transport.get_bytes, lambda: NOW)
    assert _read_with_fresh_client(NOW + timedelta(seconds=59)) == Failure.LIMITED
    assert _read_with_fresh_client(NOW + timedelta(seconds=60)) == 'sent'
    opened.assert_called_once()


def test_combined_reset_and_duplicate_values_are_conservative():
    headers = {'x-free-tier-remaining': '20, 0', 'X-Credit-Cost': '1',
               'X-Free-Tier-Reset': 'invalid, 2019-11-03T00:00:00Z, 2019-11-01T00:00:00Z'}
    assert hub._credit_stop(headers, NOW) == datetime(2019, 11, 3, tzinfo=timezone.utc).timestamp()
    assert hub._credit_stop({**headers, 'x-free-tier-remaining': '33'}, NOW) == 0
