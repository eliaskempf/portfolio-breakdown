"""Invented Treasury files with real publication schedules. No live access."""
from datetime import date, datetime
from decimal import Decimal
import json
from unittest.mock import Mock
from urllib.error import HTTPError

import pytest

from portfolio_app.market import feeds, rate_feeds
from portfolio_app.market.acquisition import Capability, Failure, Gateway, Unavailable, fresh_request
from portfolio_app.market.curve_mirror import yieldwatch
from portfolio_app.market.official_feeds import treasury_terms
from portfolio_app.market.us_publications import check_curve_dates, publication_dates
from portfolio_app.portfolio.holdings import DataError

FIRST = date(2026, 1, 2)
SECOND = date(2026, 1, 5)
TERMS = ('4WK', '6WK', '2MO', '3MO', '4MO', '6MO', '1YR', '2YR', '3YR', '5YR', '7YR', '10YR', '20YR', '30YR')
CSV = (b'Date,1 Mo,1.5 Month,2 Mo,3 Mo,4 Mo,6 Mo,1 Yr,2 Yr,3 Yr,5 Yr,7 Yr,10 Yr,20 Yr,30 Yr\n'
       b'01/02/2026,1,1.5,2,3,4,6,1,2,3,5,7,10,20,30\n')


def snapshot(*days):
    rows = []
    for day in days:
        terms = list(TERMS)
        if day < date(2025, 2, 18):
            terms.remove('6WK')
        values = [1, 1.5, 2, 3, 4, 6, 1, 2, 3, 5, 7, 10, 20, 30]
        rates = [dict(maturity=k, rate=v) for k, v in zip(TERMS, values) if k in terms]
        rows.append(dict(date=str(day), rates=rates))
    return dict(success=True, data=rows, meta={'from': str(days[0]), 'to': str(days[-1]),
                                               'count': len(days), 'hasMore': False})


def blob(*days):
    return json.dumps(snapshot(*days)).encode()


def setup(monkeypatch, *sources):
    current = [datetime.fromisoformat('2026-01-05T16:59:59Z')]
    readers = feeds.Feeds(Gateway(now=lambda: current[0], pause=lambda _: None),
                          {(Capability.CURVE, 'USD'): feeds.Policy(sources)})
    wire = Mock(side_effect=AssertionError('Unexpected Treasury request'))
    monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: readers)
    monkeypatch.setattr(rate_feeds, 'get_bytes', wire)
    return current, wire


@pytest.mark.parametrize('omitted', [False, True])
def test_xml_requires_all_due_dates_even_without_third_delivery(monkeypatch, omitted):
    from test_rate_feeds import xml_curve

    _, wire = setup(monkeypatch, feeds.TREASURY_CSV, feeds.TREASURY_XML)
    year = 2024
    expected = publication_dates(year)
    dates = expected - {date(year, 3, 5)} if omitted else expected
    wire.side_effect = [b'', xml_curve(*sorted(dates))]
    result = rate_feeds.treasury(year)
    if omitted:
        assert result.value is None and result.failures[-1].reason == Failure.INCOMPLETE
    else:
        assert result.require().keys() == expected and result.source.provider == feeds.TREASURY_XML.id
    assert wire.call_count == 2


@pytest.mark.parametrize('bad', [
    lambda d: d.update(success=1), lambda d: d.update(currency='EUR'), lambda d: d.update(unit='fraction'),
    lambda d: d['meta'].update(count=1), lambda d: d['meta'].update(hasMore=True),
    lambda d: d['meta'].update(offset=1), lambda d: d['meta'].update(maturity='4WK'),
    lambda d: d['meta'].update(to='2026-01-03'), lambda d: d['data'][0].update(dayOfWeek='SUNDAY'),
    lambda d: d['data'][0].update(currency='GBP'), lambda d: d['data'][0]['rates'].pop(),
    lambda d: d['data'][0]['rates'][0].update(rate=False),
    lambda d: d['data'][0]['rates'][0].update(rate='1.25'),
    lambda d: d['data'][0]['rates'][0].update(rate=float('nan')),
    lambda d: d['data'][0]['rates'][0].update(maturity='6WK'),
    lambda d: d['data'][0]['rates'][0].update(maturity='4MOX'),
    lambda d: d['data'][0]['rates'][0].update(currency='CAD'),
    lambda d: d['data'].reverse(),
])
def test_unverified_treasury_snapshots_never_supply_an_observation(bad):
    data = snapshot(FIRST, SECOND)
    bad(data)
    with pytest.raises(DataError):
        yieldwatch(json.dumps(data).encode(), SECOND)


def test_future_dates_duplicate_fields_and_real_weekend_are_rejected():
    duplicate = blob(FIRST).replace(b'"rate": 1}', b'"rate": 1, "rate": 1}', 1)
    for value in (blob(FIRST, SECOND), blob(FIRST, FIRST), duplicate):
        with pytest.raises(DataError):
            yieldwatch(value, FIRST)
    with pytest.raises(DataError):
        yieldwatch(blob(date(2026, 1, 3)), SECOND)


def test_us_holidays_are_not_equity_or_federal_office_closures():
    for day in (date(2021, 4, 2), date(2023, 4, 7), date(2026, 4, 3)):
        assert day in publication_dates(day.year) and day not in publication_dates(day.year, repo=True)
    for repo in (True, False):
        assert date(2018, 12, 5) not in publication_dates(2018, repo=repo)
        assert date(2025, 1, 9) in publication_dates(2025, repo=repo)
        assert date(2021, 12, 31) in publication_dates(2021, repo=repo)
        assert date(2022, 6, 20) not in publication_dates(2022, repo=repo)
        assert date(2026, 7, 3) not in publication_dates(2026, repo=repo)
        assert len(publication_dates(2027, repo=repo)) == 249
        with pytest.raises(Unavailable):
            publication_dates(2028, repo=repo)
    assert min(publication_dates(2018, repo=True)) == date(2018, 4, 2)
    assert date(2001, 9, 12) not in publication_dates(2001)
    assert date(2012, 10, 29) in publication_dates(2012)
    assert date(2012, 10, 30) not in publication_dates(2012)


@pytest.mark.parametrize('status', [403, 429])
def test_official_host_stop_skips_xml_and_uses_an_independent_host(monkeypatch, status):
    clock, wire = setup(monkeypatch, feeds.TREASURY_CSV, feeds.TREASURY_XML, feeds.YIELDWATCH)
    wire.side_effect = [HTTPError('https://home.treasury.gov/', status, '', {}, None), blob(FIRST)]
    result = rate_feeds.treasury(2026)
    assert result.source.provider == feeds.YIELDWATCH.id and result.source.origin == 'US Treasury'
    assert [a.suppressed for a in result.failures] == [False, True]
    assert result.source.fallback == (Failure.LIMITED if status == 429 else Failure.DENIED)
    row = result.require()[FIRST]
    assert len(treasury_terms(row)) == 14 and row['1 Mo'] == '1' and row['1.5 Month'] == '1.5'
    row['1 Mo'] = '51'
    assert rate_feeds.treasury(2026).require()[FIRST]['1 Mo'] == '1'
    assert wire.call_count == 2
    assert wire.call_args.args[0] == 'https://yieldwatch.io/api/rates/2y.json'
    assert all(call.kwargs['redirects'] is False for call in wire.call_args_list)


@pytest.mark.parametrize('bad', [[], [SECOND], [FIRST], [date(2026, 1, 1), FIRST, SECOND]])
def test_first_mirror_must_cover_the_scheduled_window(monkeypatch, bad):
    clock, wire = setup(monkeypatch, feeds.YIELDWATCH)
    clock[0] = datetime.fromisoformat('2026-01-06T11:30:00Z')
    wire.side_effect = [blob(*bad) if bad else b'{}']
    result = rate_feeds.treasury(2026)
    expected = Failure.CONFLICT if len(bad) == 3 else Failure.INCOMPLETE if bad else Failure.INVALID
    assert result.value is None and result.failures[-1].reason == expected


def test_no_mirror_can_erase_a_prior_tenor_or_insert_a_holiday(monkeypatch):
    clock, wire = setup(monkeypatch, feeds.TREASURY_CSV, feeds.TREASURY_XML, feeds.YIELDWATCH)
    changed = snapshot(FIRST)
    changed['data'][0]['rates'][1]['rate'] = 1.6
    wire.side_effect = [CSV, b'', b'', json.dumps(changed).encode()]
    assert dict(treasury_terms(rate_feeds.treasury(2026).require()[FIRST]))['1.5 Month'] == Decimal('1.5')
    wire.assert_called_once()
    with fresh_request():
        result = rate_feeds.treasury(2026)
    assert result.value is None and result.failures[-1].reason == Failure.CONFLICT
    assert wire.call_count == 4
    jan1 = date(2026, 1, 1)
    with pytest.raises(Unavailable) as error:
        check_curve_dates({jan1, FIRST}, 2026, clock[0])
    assert error.value.reason == Failure.CONFLICT


def test_separate_projections_share_one_snapshot_and_roll_at_new_york_deadline(monkeypatch):
    clock, wire = setup(monkeypatch, feeds.YIELDWATCH)
    previous = sorted(publication_dates(2025))
    wire.side_effect = [blob(*previous, FIRST), blob(*previous, FIRST, SECOND)]
    assert list(rate_feeds.treasury(2026).require()) == [FIRST]
    earlier = rate_feeds.treasury(2025)
    assert earlier.cached and sorted(earlier.require()) == previous
    assert earlier.source.coverage.last == '2025-12-31'
    wire.assert_called_once()
    clock[0] = datetime.fromisoformat('2026-01-05T23:00:00Z')
    assert rate_feeds.treasury(2026).value is None
    wire.assert_called_once()
    clock[0] = datetime.fromisoformat('2026-01-06T11:30:00Z')
    assert list(rate_feeds.treasury(2026).require()) == [FIRST, SECOND]
    assert wire.call_count == 2


@pytest.mark.parametrize('utc,year', [
    ('2011-06-01T22:00:00Z', 2010),  # The mirror omitted a published empty row.
    ('2026-01-05T16:00:00Z', 2024),  # A separate, unqualified full archive.
    ('2027-01-01T05:00:00Z', 2025),  # The older year just left the New York window.
    ('2027-01-01T04:59:59Z', 2027),  # Still the previous year in New York.
    ('2028-01-01T05:00:00Z', 2027),  # Next publication year not checked.
])
def test_snapshot_ineligible_outside_the_verified_annual_window(monkeypatch, utc, year):
    clock, wire = setup(monkeypatch, feeds.YIELDWATCH)
    clock[0] = datetime.fromisoformat(utc)
    assert rate_feeds.treasury(year).failures[-1].reason == Failure.UNSUPPORTED
    wire.assert_not_called()


@pytest.mark.parametrize('utc,through', [
    ('2026-01-02T23:15:00Z', None),                 # 18:15 New York
    ('2026-01-03T03:14:59Z', None),
    ('2026-01-03T03:15:00Z', None),                 # Friday 22:15
    ('2026-01-03T11:29:59Z', None),
    ('2026-01-03T11:30:00Z', FIRST),                # Saturday 06:30
    ('2026-01-03T22:00:00Z', FIRST),                # Saturday afternoon
    ('2026-01-05T16:59:59Z', FIRST),
    ('2026-01-05T17:00:00Z', None),                 # Monday noon
    ('2026-01-05T23:00:00Z', None),
    ('2026-01-06T11:29:59Z', None),
    ('2026-01-06T11:30:00Z', SECOND),
    ('2026-01-19T23:00:00Z', date(2026, 1, 16)),  # Monday holiday
    ('2026-07-07T01:15:00Z', None),                 # Daylight saving
    ('2026-07-07T10:29:59Z', None),
    ('2026-07-07T10:30:00Z', date(2026, 7, 6)),
    ('2026-07-07T16:00:00Z', None),
])
def test_snapshot_uses_only_the_late_new_york_publication_window(monkeypatch, utc, through):
    clock, wire = setup(monkeypatch, feeds.YIELDWATCH)
    clock[0] = datetime.fromisoformat(utc)
    if through:
        days = sorted(d for d in publication_dates(2026) if d <= through)
        wire.side_effect = [blob(*days)]
        assert sorted(rate_feeds.treasury(2026).require()) == days
        wire.assert_called_once()
    else:
        assert rate_feeds.treasury(2026).failures[-1].reason == Failure.UNSUPPORTED
        wire.assert_not_called()


@pytest.mark.parametrize('crossing', ['official', 'mirror', 'cached'])
def test_snapshot_does_not_cross_noon_during_fallback_or_cache_reuse(monkeypatch, crossing):
    routes = (feeds.TREASURY_CSV, feeds.YIELDWATCH) if crossing == 'official' else (feeds.YIELDWATCH,)
    clock, wire = setup(monkeypatch, *routes)
    clock[0] = datetime.fromisoformat('2026-01-05T16:59:59Z')
    noon = datetime.fromisoformat('2026-01-05T17:00:00Z')

    def respond(url, **settings):
        if crossing != 'cached':
            clock[0] = noon
        if 'treasury.gov' in url:
            raise Unavailable(Failure.MISSING)
        return blob(FIRST)

    wire.side_effect = respond
    if crossing == 'cached':
        assert rate_feeds.treasury(2026).require()
        clock[0] = noon
    assert rate_feeds.treasury(2026).value is None
    wire.assert_called_once()


def test_year_rollover_rechecks_the_year_even_with_a_warm_two_year_file(monkeypatch):
    clock, wire = setup(monkeypatch, feeds.YIELDWATCH)
    clock[0] = datetime.fromisoformat('2027-01-01T04:59:59Z')
    earlier = sorted(publication_dates(2025))
    later = sorted(publication_dates(2026))
    wire.return_value = blob(*earlier, *later)
    wire.side_effect = None
    assert sorted(rate_feeds.treasury(2025).require()) == earlier
    clock[0] = datetime.fromisoformat('2027-01-01T05:00:00Z')
    assert rate_feeds.treasury(2025).failures[-1].reason == Failure.UNSUPPORTED
    assert sorted(rate_feeds.treasury(2026).require()) == later
    # The rolling file has changed its pair of years.
    assert wire.call_count == 2


def test_year_rollover_limits_only_the_mirror_even_when_the_official_host_refuses(monkeypatch):
    clock, wire = setup(monkeypatch, feeds.TREASURY_CSV, feeds.TREASURY_XML, feeds.YIELDWATCH)
    clock[0] = datetime.fromisoformat('2027-01-01T05:00:00Z')
    wire.side_effect = Unavailable(Failure.DENIED)
    result = rate_feeds.treasury(2025)
    assert not result.value and [f.provider for f in result.failures] == ['treasury-csv', 'treasury-xml']
    wire.assert_called_once()
    assert wire.call_args.kwargs['hosts'] == {'home.treasury.gov'}


@pytest.mark.parametrize('changed', [True, False])
def test_incomplete_official_file_still_protects_overlapping_terms(monkeypatch, changed):
    clock, wire = setup(monkeypatch, feeds.TREASURY_CSV, feeds.TREASURY_XML, feeds.YIELDWATCH)
    clock[0] = datetime.fromisoformat('2026-01-06T11:30:00Z')
    other = snapshot(FIRST, SECOND)
    if changed:
        other['data'][0]['rates'][1]['rate'] = 1.50001
    wire.side_effect = [CSV, b'', json.dumps(other).encode()]
    response = rate_feeds.treasury(2026)
    if changed:
        assert response.value is None and response.failures[-1].reason == Failure.CONFLICT
    else:
        assert set(response.require()) == {FIRST, SECOND}
        assert response.source.provider == 'yieldwatch'
    assert wire.call_count == 3


def _official_xml(*days):
    from portfolio_app.market.official_feeds import _TENORS

    header, data = CSV.decode().splitlines()
    row = dict(zip(header.split(','), data.split(','), strict=True))
    fields = ''.join(f'<{tag}>{row[term]}</{tag}>' for tag, term in _TENORS.items())
    records = ''.join(f'<entry><content><properties><NEW_DATE>{day}</NEW_DATE>{fields}'
                      '</properties></content></entry>' for day in days)
    return f'<feed>{records}</feed>'.encode()


@pytest.mark.parametrize('early', [False, True])
@pytest.mark.parametrize('include_early', [False, True])
def test_curve_alternative_cannot_drop_an_early_publication_from_a_partial_official_file(
        monkeypatch, include_early, early):
    clock, wire = setup(monkeypatch, feeds.TREASURY_CSV, feeds.TREASURY_XML, feeds.YIELDWATCH)
    clock[0] = datetime.fromisoformat('2026-01-05T22:59:59Z' if early else '2026-01-06T11:30:00Z')
    incomplete = CSV.replace(b'01/02/', b'01/05/')
    days = (FIRST, SECOND) if include_early else (FIRST,)
    wire.side_effect = [incomplete, _official_xml(*days)] if early else [incomplete, b'', blob(*days)]
    result = rate_feeds.treasury(2026)
    assert result.failures[0].reason == Failure.INCOMPLETE and wire.call_count == (2 if early else 3)
    if include_early:
        assert set(result.require()) == {FIRST, SECOND}
    else:
        assert result.value is None and result.failures[-1].reason == Failure.INCOMPLETE


@pytest.mark.parametrize('delivery', [feeds.TREASURY_CSV, feeds.TREASURY_XML])
@pytest.mark.parametrize('missing', ['2 Mo', '10 Yr'])
@pytest.mark.parametrize('changed', [True, False])
def test_missing_maturity_cannot_hide_a_conflict_in_another_term(monkeypatch, delivery, missing, changed):
    from portfolio_app.market.official_feeds import _TENORS

    _, wire = setup(monkeypatch, delivery, feeds.YIELDWATCH)
    header, data = CSV.decode().splitlines()
    row = dict(zip(header.split(','), data.split(','), strict=True))
    row[missing] = ''
    if changed:
        row['3 Mo'] = '8'
    if delivery == feeds.TREASURY_CSV:
        partial = (header + '\n' + ','.join(row.values()) + '\n').encode()
    else:
        fields = ''.join(f'<{tag}>{row[term]}</{tag}>' for tag, term in _TENORS.items() if row[term])
        partial = (f'<feed><entry><content><properties><NEW_DATE>{FIRST}</NEW_DATE>{fields}'
                   '</properties></content></entry></feed>').encode()
    wire.side_effect = [partial, blob(FIRST)]
    result = rate_feeds.treasury(2026)
    assert wire.call_count == 2 and result.failures[0].reason == Failure.INVALID
    if changed:
        assert result.value is None and result.failures[-1].reason == Failure.CONFLICT
    else:
        assert result.require()[FIRST]['3 Mo'] == '3'
        assert result.source.provider == feeds.YIELDWATCH.id
        assert result.require()[FIRST][missing] == missing.split()[0]


@pytest.mark.parametrize('early', [False, True])
@pytest.mark.parametrize('changed', [True, False])
def test_annual_file_losing_an_early_publication_still_constrains_alternative(monkeypatch, changed, early):
    alternative = feeds.TREASURY_XML if early else feeds.YIELDWATCH
    clock, wire = setup(monkeypatch, feeds.TREASURY_CSV, alternative)
    clock[0] = datetime.fromisoformat('2026-01-05T22:59:59Z' if early else '2026-01-06T11:30:00Z')
    full = CSV + CSV.splitlines(keepends=True)[1].replace(b'01/02/', b'01/05/')
    partial = CSV.replace(b'1,1.5,', b'1,2.5,') if changed else CSV
    wire.side_effect = [full, partial, (_official_xml if early else blob)(FIRST, SECOND)]
    assert set(rate_feeds.treasury(2026).require()) == {FIRST, SECOND}
    with fresh_request():
        second = rate_feeds.treasury(2026)
    if changed:
        assert second.value is None and second.failures[-1].reason == Failure.CONFLICT
    else:
        assert set(second.require()) == {FIRST, SECOND} and second.source.provider == alternative.id
    assert second.failures[0].reason == Failure.INCOMPLETE


def test_rejected_official_curve_cannot_be_hidden_by_a_matching_old_mirror(monkeypatch):
    from portfolio_app.market.official_feeds import _TENORS

    _, wire = setup(monkeypatch, feeds.TREASURY_CSV, feeds.TREASURY_XML, feeds.YIELDWATCH)
    elapsed = [0.]
    rate_feeds.public_feeds().gateway.clock = lambda: elapsed[0]
    header, data = CSV.decode().splitlines()
    row = dict(zip(header.split(','), data.split(','), strict=True))
    row['3 Mo'] = '8'
    fields = ''.join(f'<{tag}>{row[term]}</{tag}>' for tag, term in _TENORS.items())
    xml = (f'<feed><entry><content><properties><NEW_DATE>{FIRST}</NEW_DATE>{fields}'
           '</properties></content></entry></feed>').encode()
    wire.side_effect = [CSV, b'', xml, blob(FIRST)]
    assert rate_feeds.treasury(2026).require()[FIRST]['3 Mo'] == '3'
    with fresh_request():
        conflict = rate_feeds.treasury(2026)
    assert conflict.value is None and conflict.failures[-1].reason == Failure.CONFLICT
    assert [attempt.reason for attempt in conflict.failures[-2:]] == [Failure.CONFLICT] * 2
    elapsed[0] += 3601  # The invalid CSV's cooldown must expire before recovery.
    wire.side_effect = [CSV]
    with fresh_request():
        assert rate_feeds.treasury(2026).require()[FIRST]['3 Mo'] == '3'


@pytest.mark.parametrize('when, reason', [('2026-01-05T13:00:00Z', Failure.CONFLICT),
                                           ('2026-01-05T23:00:00Z', Failure.INCOMPLETE)])
def test_first_annual_csv_alone_checks_publication_schedule(monkeypatch, when, reason):
    clock, wire = setup(monkeypatch, feeds.TREASURY_CSV)
    clock[0] = datetime.fromisoformat(when)
    today = CSV.splitlines(keepends=True)[1].replace(b'01/02/', b'01/05/')
    wire.side_effect = [CSV + today if reason == Failure.CONFLICT else CSV]
    result = rate_feeds.treasury(2026)
    assert result.value is None and result.failures[-1].reason == reason
    assert wire.call_count == 1


def test_slow_download_does_not_legitimize_a_pre_noon_curve(monkeypatch):
    clock, wire = setup(monkeypatch, feeds.TREASURY_CSV)
    clock[0] = datetime.fromisoformat('2026-01-05T16:59:58Z')
    full = CSV + CSV.splitlines(keepends=True)[1].replace(b'01/02/', b'01/05/')

    def response(*args, **kwargs):
        clock[0] = datetime.fromisoformat('2026-01-05T17:00:01Z')
        return full

    wire.side_effect = response
    for _ in range(2):
        attempt = rate_feeds.treasury(2026)
        assert attempt.value is None and attempt.failures[-1].reason == Failure.CONFLICT
    assert wire.call_count == 1
    with fresh_request():
        assert set(rate_feeds.treasury(2026).require()) == {FIRST, SECOND}
