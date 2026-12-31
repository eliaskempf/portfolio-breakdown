"""Invented observations in the NBB.Stat SDMX contract, no downloaded files."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from threading import Event
from unittest.mock import Mock

import pytest

from portfolio_app.market import fixings, nbb
from portfolio_app.market.acquisition import Capability, Failure, Gateway, Unavailable, fresh_request
from portfolio_app.market.feeds import ECB_XML, NBB_STAT, POLICIES, Feeds, Policy
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.taxes.tax_evidence import market_download_batch

FIRST = date(2024, 12, 25)
DAY = date(2025, 1, 2)
NOW = datetime(2025, 1, 2, 19, tzinfo=timezone.utc)
SERIES = Capability.FIXING, 'EUR'
STRUCTURE = '<Ref agencyID="BE2" id="DSD_EXR" version="1.0" class="DataStructure"/>'
HEADER = f"""<m:Header>
    <m:Test>false</m:Test><m:Sender id="disseminate_-_DotStat_v8"/>
    <m:Structure structureID="STR1" dimensionAtObservation="TIME_PERIOD">
        <c:Structure>{STRUCTURE}</c:Structure>
    </m:Structure>
</m:Header>"""
DATA = '<m:DataSet structureRef="STR1">'
KEY = '<g:Value id="FREQ" value="D"/>'
STATUS = '<g:Value id="OBS_STATUS" value="A"/>'
VALUE = '<g:ObsValue value="1.23450"/>'
OBS = f"""<g:Obs>
    <g:ObsDimension value="2025-01-02"/>{VALUE}
    <g:Attributes>{STATUS}<g:Value id="DECIMALS" value="4"/></g:Attributes>
</g:Obs>"""


def series(code):
    return (f'<g:Series><g:SeriesKey>{KEY}<g:Value id="EXR_CURRENCY" value="{code}"/></g:SeriesKey>'
            + OBS.replace('1.23450', '1.23459' if code == 'GBP' else '1.23450') + '</g:Series>')


def sample():
    return (f'<m:GenericData xmlns:m="{nbb._BASE}message" xmlns:c="{nbb._BASE}common" '
            f'xmlns:g="{nbb._BASE}data/generic" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            + HEADER + DATA + ''.join(series(code) for code in nbb.CODES) + '</m:DataSet></m:GenericData>')


def test_pinned_public_basket_keeps_unrounded_observations_and_exponents():
    fetch = Mock(return_value=sample().encode())
    rows = nbb.annual(FIRST, DAY, fetch)
    fetch.assert_called_once_with('https://nsidisseminate-stat.nbb.be/rest/data/BE2,DF_EXR,1.0/D.'
                                  + '+'.join(nbb.CODES) + '?startPeriod=2024-12-25&endPeriod=2025-01-02')
    assert set(rows) == {'2025-01-02'}
    assert set(rows[str(DAY)]) == fixings._EXR_CODES - fixings._END.keys()
    assert str(rows[str(DAY)]['USD']) == '1.23450'
    assert str(rows[str(DAY)]['GBP']) == '1.23459'
    with pytest.raises(DataError):
        nbb.annual(FIRST + timedelta(days=1), DAY, fetch)
    assert fetch.call_count == 1


@pytest.mark.parametrize('before, after', [
    (nbb._BASE+'message', 'unknown'), ('data/generic', 'data/wrong'),
    (HEADER, HEADER+HEADER), (DATA, DATA+'</m:DataSet>'+DATA),
    ('false', 'true'), ('</m:Test>', '</m:Test><m:Test>false</m:Test>'),
    ('disseminate_-_DotStat_v8', 'anonymous'), ('structureRef="STR1"', 'structureRef="STR2"'),
    ('TIME_PERIOD', 'EXR_CURRENCY'), (DATA, '<m:DataSet action="Delete" structureRef="STR1">'),
    ('DSD_EXR', 'OTHER'), ('BE2', 'OTHER'), ('version="1.0"', 'version="2.0"'),
    (STRUCTURE, STRUCTURE+STRUCTURE), ('DataStructure', 'Dataflow'),
    (series('USD'), ''), (series('USD'), series('USD')*2),
    (KEY, KEY*2), (KEY, KEY.replace('"D"', '"M"')), ('"AUD"', '"EUR"'),
    (OBS, OBS+OBS), ('2025-01-02', '20250102'), ('2025-01-02', '2024-12-24'),
    ('2025-01-02', '2025-01-03'), (VALUE, VALUE*2), (VALUE, ''),
    (STATUS, ''), (STATUS, STATUS+STATUS), ('OBS_STATUS', 'ASSUMED'),
    ('"A"', '"P"'), ('"A"', '"E"'), ('"A"', '"O"'), ('"A"', '"Q"'),
    ('DECIMALS', 'UNIT_MULT'), ('"4"', '"3"'), ('1.23450', 'NaN'), ('1.23450', '1E100'),
    ('1.23450', '0'), ('1.23450', '-1'), ('1.23450', ''), ('1.23450', '1_23'),
    ('<g:ObsValue', '<g:ObsValue xsi:nil="true"'),
    ('<m:GenericData', '<!DOCTYPE m:GenericData><m:GenericData'),
    (OBS, '<g:Obs>'*15 + '</g:Obs>'*15),
])
def test_bad_structure_day_unit_status_and_value_cannot_enter_the_book(before, after):
    raw = sample()
    assert before in raw
    with pytest.raises(DataError):
        nbb.parse(raw.replace(before, after, 1).encode(), FIRST, DAY)


@pytest.mark.parametrize('absent', ['', '<g:ObsValue/>', '<g:ObsValue value=""/>', '<g:ObsValue xsi:nil="true"/>'])
def test_reported_gap_stays_missing(absent):
    raw = sample().replace(VALUE, absent, 1).replace('"A"', '"O"', 1)
    assert 'AUD' not in nbb.parse(raw.encode(), FIRST, DAY)[str(DAY)]


@pytest.mark.parametrize('actions', [('Append',), ('Delete',), ('Replace', 'Replace'), ('Replace', 'Delete')])
def test_withdrawals_partial_and_duplicate_header_actions_cannot_publish(actions):
    flags = ''.join(f'<m:DataSetAction>{value}</m:DataSetAction>' for value in actions)
    with pytest.raises(DataError):
        nbb.parse(sample().replace('</m:Header>', flags + '</m:Header>').encode(), FIRST, DAY)


def test_unambiguous_replacement_is_supported():
    raw = sample().replace('</m:Header>', '<m:DataSetAction>Replace</m:DataSetAction></m:Header>')
    assert nbb.parse(raw.encode(), FIRST, DAY)[str(DAY)]['USD'] == Decimal('1.23450')


@pytest.mark.parametrize('tag', ['m:GenericData', 'm:Header', 'm:Test', 'm:DataSet', 'g:Series', 'g:SeriesKey',
                                 'g:Attributes', 'g:ObsDimension', 'g:Obs', 'g:Value'])
def test_nil_containers_cannot_publish_observations(tag):
    raw = sample().replace('<'+tag, '<'+tag+' xsi:nil="true"', 1)
    with pytest.raises(DataError):
        nbb.parse(raw.encode(), FIRST, DAY)


def registry(monkeypatch, *routes, now=lambda: NOW):
    reg = Feeds(Gateway(now=now, clock=lambda: (now() - NOW).total_seconds()),
                {SERIES: Policy(routes or (NBB_STAT,))})
    get = Mock(return_value=sample().encode())
    monkeypatch.setattr(fixings, 'public_feeds', lambda: reg)
    monkeypatch.setattr(fixings, 'get_bytes', get)
    monkeypatch.setenv('PORTFOLIO_NBB_NONCOMMERCIAL', '1')
    return reg, get


def read(reader, code='USD', day=DAY, **kwargs):
    return fixings.dated_fixings(code, day.year, day, [str(day)], feeds=reader, **kwargs)


def test_scope_and_noncommercial_confirmation_never_override_enrollment(monkeypatch):
    reg, get = registry(monkeypatch)
    assert NBB_STAT in POLICIES[SERIES].candidates and NBB_STAT not in POLICIES[SERIES].active
    for code, day in [('BGN', DAY), ('ISK', date(2018, 8, 10)), ('USD', date(2017, 8, 10)), ('TWD', DAY)]:
        assert read(reg, code, day).failures[-1].reason == Failure.UNSUPPORTED
    monkeypatch.delenv('PORTFOLIO_NBB_NONCOMMERCIAL')
    assert read(reg, pin=NBB_STAT.id).failures[-1].reason == Failure.UNSUPPORTED
    get.assert_not_called()


@pytest.mark.parametrize('refresh', [True, False])
def test_share_only_with_this_action_including_first_load(monkeypatch, refresh):
    reg, get = registry(monkeypatch)
    batch = market_download_batch(refresh=refresh).feeds
    first = read(batch)
    assert first.require()[str(DAY)]['USD'] == Decimal('1.2345')
    assert first.source.origin == 'ECB' and not first.cached
    other = read(batch, 'GBP')
    assert other.require()[str(DAY)]['GBP'] == Decimal('1.23459')
    assert other.cached and other.source.coverage.currency == 'GBP'
    assert other.source.retrieved == first.source.retrieved
    with fresh_request():
        joined = read(batch, 'CHF')
        assert joined.cached and joined.source.retrieved == first.source.retrieved
    assert get.call_count == 1
    assert get.call_args.kwargs == dict(hosts={nbb.HOST}, headers={'Accept': nbb.ACCEPT},
                                        limit=4 * 1024**2, timeout=16, redirects=False)
    assert not reg.gateway._cache
    assert all(isinstance(point.value, bytes) for values, _ in reg.gateway._projections.values()
               for point in values.values())
    assert not read(market_download_batch(refresh=refresh).feeds).cached
    assert get.call_count == 2


def test_concurrent_jobs_get_the_document_and_suspended_batch_must_refetch(monkeypatch):
    now = [NOW]
    reg, get = registry(monkeypatch, now=lambda: now[0])
    started, release = Event(), Event()

    def delayed(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return sample().encode()

    get.side_effect = delayed
    batch = fixings.FixingBatch()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(read, batch)
        assert started.wait(5)
        second = pool.submit(read, batch, 'GBP')
        release.set()
        assert first.result().require() and second.result().require()
    assert get.call_count == 1
    now[0] += timedelta(seconds=60)
    assert read(batch).require() and get.call_count == 2


def test_failed_nbb_delivery_is_shared_but_never_retried_inside_the_action(monkeypatch):
    _, get = registry(monkeypatch)
    get.side_effect = Unavailable(Failure.TEMPORARY)
    batch = fixings.FixingBatch()
    first, other = read(batch), read(batch, 'JPY')
    assert first.value is other.value is None
    assert first.failures[-1].reason == Failure.TEMPORARY and other.failures[-1].suppressed
    assert get.call_count == 1


def test_finished_batch_releases_its_publication_and_keeps_selected_values(monkeypatch):
    import gc
    import weakref

    reg, get = registry(monkeypatch)
    batch = market_download_batch()
    answer = read(batch.feeds)
    pending = weakref.ref(next(iter(batch.feeds._documents.values())))
    del batch
    gc.collect()
    assert pending() is None and not reg.gateway._cache
    assert answer.require() == {str(DAY): {'USD': Decimal('1.23450')}}
    assert read(market_download_batch().feeds).require() and get.call_count == 2


def test_comparison_matches_exact_value_without_retaining_a_reusable_rate(monkeypatch):
    with localcontext() as ctx:
        ctx.prec = 3
        assert fixings._identity(Decimal('1.23450')) == fixings._identity(Decimal('1.2345'))
        assert fixings._identity(Decimal('1.23450')) != fixings._identity(Decimal('1.23459'))
        assert fixings._identity(Decimal('1.23450')) != fixings._identity(Decimal('12.3450'))
    reg, get = registry(monkeypatch, ECB_XML, NBB_STAT)
    monkeypatch.setattr(fixings, '_bulk_xml', lambda: {str(DAY): {'USD': Decimal('1.234500')}})
    assert read(reg).source.provider == 'ecb-xml'
    assert read(reg, pin=NBB_STAT.id).require()
    get.return_value = sample().replace('1.23450', '1.23451').encode()
    assert read(reg, pin=NBB_STAT.id).failures[-1].reason == Failure.CONFLICT
    assert get.call_count == 2

def test_delay_does_not_replace_due_day_or_turn_carry_into_an_observation(monkeypatch):
    reg, get = registry(monkeypatch)
    get.return_value = sample().replace(str(DAY), '2024-12-31').encode()
    assert read(reg).failures[-1].reason == Failure.INCOMPLETE
    previous = fixings.dated_fixings('USD', DAY.year, DAY, ['2025-01-01'], feeds=reg)
    assert previous.require() == {'2024-12-31': {'USD': Decimal('1.23450')}}
    assert previous.source.coverage.last == '2024-12-31'


def test_xml_can_resume_and_correct_a_mirror_but_the_mirror_cannot_undo_it(monkeypatch):
    now = [NOW]
    reg, get = registry(monkeypatch, ECB_XML, NBB_STAT, now=lambda: now[0])
    xml = Mock(side_effect=[Unavailable(Failure.MISSING), {str(DAY): {'USD': Decimal('1.2400')}}])
    monkeypatch.setattr(fixings, '_bulk_xml', xml)
    mirror = read(reg)
    assert mirror.source.provider == 'nbb-stat' and mirror.source.fallback == Failure.MISSING
    # The simulation clock advances past both the negative cache and the publication lifetime.
    now[0] += timedelta(seconds=3700)
    official = read(reg)
    assert official.source.provider == 'ecb-xml'
    assert str(official.require()[str(DAY)]['USD']) == '1.2400'
    assert read(reg, pin=NBB_STAT.id).failures[-1].reason == Failure.CONFLICT
    assert get.call_count == 2
