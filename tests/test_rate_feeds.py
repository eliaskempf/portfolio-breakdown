"""Synthetic overnight publications and par curves using the public acquisition boundary."""
from datetime import date
from decimal import Decimal
from unittest.mock import Mock
from urllib.parse import parse_qs, urlparse

import pandas as pd
import pytest

from portfolio_app.analytics.risk_data import AdjustedHistory
from portfolio_app.market import feeds, rate_feeds
from portfolio_app.market.acquisition import Capability, Failure, Gateway, read_source
from portfolio_app.market.option_market import model_rate, treasury_curve
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.studies.futures_history_data import load_history, refresh_history
from portfolio_app.studies.study_market import benchmark_history, parse_benchmark_history


START, END = date(2024, 3, 1), date(2024, 3, 4)
ESTR = b'KEY,TIME_PERIOD,OBS_VALUE\nEST.B.EU000A2X2A25.WT,2024-03-01,-0.5\n'
SONIA = b'DATE,IUDSOIA\n01 Mar 2024,1.25\n'
CURVE = (b'Date,1 Mo,1.5 Month,2 Mo,3 Mo,4 Mo,6 Mo,1 Yr,2 Yr,3 Yr,5 Yr,7 Yr,10 Yr,20 Yr,30 Yr\n'
         b'03/01/2024,2.1,N/A,2.1,2.1,1.5,2.3,2.5,3,3,3,3.1,3.8,4,4.1\n')


def xml_curve(*days, point='<BC_4MONTH>1.5</BC_4MONTH>'):
    fields = ('<BC_1MONTH>2.1</BC_1MONTH><BC_2MONTH>2.1</BC_2MONTH><BC_3MONTH>2.1</BC_3MONTH>'
              f'{point}<BC_6MONTH>2.3</BC_6MONTH><BC_1YEAR>2.5</BC_1YEAR><BC_2YEAR>3</BC_2YEAR>'
              '<BC_3YEAR>3</BC_3YEAR><BC_5YEAR>3</BC_5YEAR><BC_7YEAR>3.1</BC_7YEAR>'
              '<BC_10YEAR>3.8</BC_10YEAR><BC_20YEAR>4</BC_20YEAR><BC_30YEAR>4.1</BC_30YEAR>')
    records = ''.join(f'<entry><content><properties><NEW_DATE>{day}</NEW_DATE>{fields}'
                      '</properties></content></entry>' for day in days)
    return f'<feed>{records}</feed>'.encode()


@pytest.fixture
def routes(monkeypatch):
    # These sparse publications exercise single-reader behavior. Tests
    # requiring an alternate specify its exact place in the order below.
    registry = feeds.Feeds(Gateway(pause=lambda _: None), {
        (Capability.BENCHMARK, 'snapshot'): feeds.Policy((feeds.ECB_SNAPSHOT,)),
        (Capability.BENCHMARK, 'EUR'): feeds.Policy((feeds.ECB_ESTR,)),
        (Capability.BENCHMARK, 'GBP'): feeds.Policy((feeds.BOE_CSV,)),
        (Capability.BENCHMARK, 'USD'): feeds.Policy((feeds.NY_FED,)),
        (Capability.CURVE, 'USD'): feeds.Policy((feeds.TREASURY_CSV,)),
    })
    wire = Mock(side_effect=AssertionError('Unexpected public request'))
    monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: registry)
    monkeypatch.setattr(rate_feeds, 'get_bytes', wire)
    return registry, wire


def test_studies_share_estr_and_provenance_without_persisting_the_public_cache(routes, tmp_path):
    _, wire = routes
    prices = pd.Series(100., index=pd.bdate_range('2023-01-03', '2023-12-29'))
    start = (prices.index[0] - pd.Timedelta(days=10)).date()
    end = prices.index[-1].date()
    service = Mock()
    service.get.return_value = AdjustedHistory(prices, 'EUR')
    wire.side_effect = [('KEY,TIME_PERIOD,OBS_VALUE\n' + ''.join(
        f'EST.B.EU000A2X2A25.WT,{day:%Y-%m-%d},2.5\n' for day in prices.index)).encode()]
    history = benchmark_history('EUR', start, end)
    history.values.iloc[0] = 9
    raw = refresh_history(tmp_path, end.isoformat(), service=service)
    assert raw['rates'] == [.025] * len(prices)
    assert read_source(load_history(tmp_path)['rate_provenance']) == history.provenance
    assert history.provenance.provider == 'ecb-estr'
    assert history.provenance.coverage.first == '2023-01-03'
    subset = benchmark_history('EUR', '2023-01-06', '2023-01-09')
    assert subset.provenance.coverage.last == '2023-01-09'
    assert subset.values.tolist() == [.025, .025]
    assert subset.as_of('2023-01-08') == .025
    wire.assert_called_once()


def test_injected_data_neither_reads_nor_updates_public_cache(routes):
    _, wire = routes
    wire.side_effect = [ESTR]
    published = benchmark_history('EUR', START, END)
    custom = benchmark_history('EUR', START, END, lambda _: ESTR.replace(b'-0.5', b'2.5').decode())
    assert custom.as_of(START) == .025 and custom.provenance is None
    assert benchmark_history('EUR', START, END).as_of(START) == published.as_of(START) == -.005
    wire.assert_called_once()


def test_snapshot_is_a_single_guarded_fetch_excluding_current_day(routes):
    registry, wire = routes
    registry.policies[Capability.BENCHMARK, 'snapshot'] = feeds.Policy((feeds.ECB_ESTR,))
    wire.side_effect = [ESTR + b'EST.B.EU000A2X2A25.WT,2024-03-04,99\n']
    point = rate_feeds.estr_snapshot(registry, END, None)
    assert point.require() == ('2024-03-01', -.005)
    assert point.source.basis == '€STR annual fraction'
    assert wire.call_count == 1
    url = urlparse(wire.call_args.args[0])
    assert url.netloc == 'data-api.ecb.europa.eu'
    assert parse_qs(url.query) == {'startPeriod': ['2024-02-26'], 'endPeriod': ['2024-03-03'], 'format': ['csvdata']}


def test_snapshot_rejects_stale_estr_and_an_empty_lookback(routes):
    registry, wire = routes
    registry.policies[Capability.BENCHMARK, 'snapshot'] = feeds.Policy((feeds.ECB_ESTR,))
    wire.side_effect = [ESTR.replace(b'2024-03-01', b'2024-02-25')]
    assert rate_feeds.estr_snapshot(registry, END, None).value is None


def test_final_sonia_keeps_the_release_gap_and_delay_label(routes):
    _, wire = routes
    wire.side_effect = [SONIA]
    observed = benchmark_history('GBP', START, END)
    assert observed.day_count == 'ACT/365F' and 'delayed' in observed.qualification
    assert observed.as_of(END) == .0125 and len(observed.values) == 1
    assert observed.provenance.coverage.last == '2024-03-01'
    query = parse_qs(urlparse(wire.call_args.args[0]).query)
    assert query['VPD'] == ['N'] and query['SeriesCodes'] == ['IUDSOIA']
    assert query['Datefrom'] == ['01/Mar/2024'] and query['Dateto'] == ['04/Mar/2024']
    assert wire.call_args.kwargs['redirects'] is False


@pytest.mark.parametrize('currency,content', [
    ('EUR', ESTR.replace(b'OBS_VALUE', b'OBS_VALUE,OBS_STATUS').replace(b'-0.5', b'-0.5,P')),
    ('EUR', ESTR.replace(b'OBS_VALUE', b'OBS_VALUE,UNIT_MULT').replace(b'-0.5', b'-0.5,3')),
    ('EUR', ESTR.replace(b'03-01', b'02-31')),
    *(('EUR', ESTR.replace(b'OBS_VALUE', b'OBS_VALUE,' + key).replace(b'-0.5', b'-0.5,' + value))
      for key, value in [(b'FREQ', b'M'), (b'CURRENCY', b'USD'), (b'BENCHMARK_ITEM', b'OTHER'),
                         (b'DATA_TYPE_EST', b'OTHER'), (b'UNIT', b'Index'), (b'UNIT_MEASURE', b'Index')]),
    *(('GBP', SONIA.replace(b'IUDSOIA', b'IUDSOIA,' + key).replace(b'1.25', b'1.25,' + value))
      for key, value in [(b'PROV_VALUE', b'1.23'), (b'OBS_CONF', b'Y'), (b'SCODE', b'OTHER'), (b'CURRENCY', b'EUR'),
                         (b'FREQ_CODE', b'M'), (b'FREQ_NAME', b'Weekly'), (b'UNIT_MULT', b'2'), (b'OBS_CONF', b'U')]),
    ('GBP', SONIA.replace(b'IUDSOIA', b'IUDSOIA,IUDSOIA').replace(b'1.25', b'1.25,2.5')),
    ('USD', b'{"refRates":[{"effectiveDate":"2024-03-01","type":"SOFR","percentRate":1,"percentRate":2}]}'),
])
def test_invalid_or_provisional_evidence_is_rejected(currency, content):
    with pytest.raises(DataError):
        parse_benchmark_history(currency, content)


@pytest.mark.parametrize('currency,first,premature,valid', [
    ('USD', date(2018, 4, 2),
     b'{"refRates":[{"effectiveDate":"2018-03-29","type":"SOFR","percentRate":2}]}',
     b'{"refRates":[{"effectiveDate":"2018-04-02","type":"SOFR","percentRate":1}]}'),
    ('EUR', date(2019, 10, 1),
     b'KEY,TIME_PERIOD,OBS_VALUE\nEST.B.EU000A2X2A25.WT,2019-09-30,2\n',
     b'KEY,TIME_PERIOD,OBS_VALUE\nEST.B.EU000A2X2A25.WT,2019-10-01,1\n'),
    ('GBP', date(1997, 1, 2), b'DATE,IUDSOIA\n31 Dec 1996,2\n', b'DATE,IUDSOIA\n02 Jan 1997,1\n'),
], ids=['sofr', 'estr', 'sonia'])
@pytest.mark.parametrize('primary_only', [True, False])
def test_benchmark_inception_applies_even_without_a_calendar(routes, currency, first, premature, valid, primary_only):
    from datetime import timedelta

    registry, wire = routes
    if not primary_only:
        registry.policies = feeds.POLICIES.copy()
    start, end = first - timedelta(days=8), first - timedelta(days=1)
    wire.side_effect = [premature]
    result = rate_feeds.overnight(currency, start, end)
    assert result.value is None and result.failures[0].reason == Failure.UNSUPPORTED
    wire.assert_not_called()
    if currency == 'EUR':
        page = Mock(return_value={end: Decimal('2')})
        with pytest.raises(DataError, match="Invalid overnight benchmark date range"):
            rate_feeds.estr_publication(registry, first, page)
        page.assert_not_called()
    with pytest.raises(DataError):
        parse_benchmark_history(currency, premature)
    with pytest.raises(DataError):
        benchmark_history(currency, start, first, fetch=lambda _: premature)
    # A study may start its lookback earlier than the first actual fixing.
    wire.side_effect = [valid]
    assert rate_feeds.overnight(currency, start, first).require() == {first: Decimal('1')}
    wire.assert_called_once()


def test_primary_only_lookback_rejects_an_impossible_fixing_before_caching(routes):
    _, wire = routes
    wire.side_effect = [b'KEY,TIME_PERIOD,OBS_VALUE\nEST.B.EU000A2X2A25.WT,2019-09-30,2\n'
                        b'EST.B.EU000A2X2A25.WT,2019-10-01,1\n']
    result = rate_feeds.overnight('EUR', date(2019, 9, 30), date(2019, 10, 1))
    assert result.value is None and result.failures[0].reason == Failure.CONFLICT
    wire.assert_called_once()


def test_sofr_outage_is_bounded_and_never_uses_ofr(routes):
    _, wire = routes
    wire.side_effect = TimeoutError
    for _ in range(2):
        with pytest.raises(DataError, match='manual'):
            benchmark_history('USD', START, END)
    assert wire.call_count == 2
    assert all(urlparse(call.args[0]).netloc == 'markets.newyorkfed.org' for call in wire.call_args_list)


def test_only_requested_effective_days_can_enter_a_cached_sofr_window(routes):
    _, wire = routes
    wire.side_effect = [
        b'{"refRates":[{"effectiveDate":"2024-03-01","type":"SOFR","percentRate":2.5},'
        b'{"effectiveDate":"2024-03-05","type":"SOFR","percentRate":3.5}]}',
        b'{"refRates":[{"effectiveDate":"2024-03-04","type":"SOFR","percentRate":4.5}]}']
    first = rate_feeds.overnight('USD', START, END)
    assert first.require() == {START: Decimal('2.5')}
    # The first response stopped before the narrower requested interval.
    assert rate_feeds.overnight('USD', END, END).require() == {END: Decimal('4.5')}
    assert wire.call_count == 2


def test_treasury_cache_isolated_and_model_uses_existing_terms(routes):
    from datetime import datetime
    from portfolio_app.market.us_publications import publication_dates

    registry, wire = routes
    # Monday morning before the close. The file is complete through Friday.
    registry.gateway.now = lambda: datetime.fromisoformat('2024-03-04T15:00:00Z')
    header, row = CURVE.splitlines(keepends=True)
    wire.side_effect = [header + b''.join(
        row.replace(b'03/01/2024', day.strftime('%m/%d/%Y').encode())
        for day in sorted(publication_dates(2024)) if day <= START)]
    curve = treasury_curve(2024)
    rate, label = model_rate(curve, END, date(2024, 3, 15))
    assert rate == pytest.approx(0.0208905, abs=1e-6)
    assert label == 'USD Treasury par proxy 2024-03-01 (flat extrapolation)'
    curve[START]['3 Mo'] = '99'
    assert treasury_curve(2024)[START]['3 Mo'] == '2.1'
    with pytest.raises(DataError, match='dated'):
        model_rate(curve, date(2024, 3, 9), date(2024, 5, 1))
    wire.assert_called_once()


@pytest.mark.parametrize('bad', [
    CURVE.replace(b'2024', b'2023'), CURVE + CURVE.splitlines()[1], CURVE.replace(b'3.8', b'NaN'),
    CURVE.replace(b'3 Mo', b'3 Yr'), CURVE.replace(b'1 Mo', b'3 Mo'), CURVE.replace(b'3.8', b'N/A'),
    CURVE.replace(b'Date,', b'CURRENCY,Date,').replace(b'03/01/', b'EUR,03/01/'),
    CURVE.splitlines()[0], b'<html>Access blocked</html>'])
def test_incomplete_par_curve_does_not_activate_xml(routes, bad):
    _, wire = routes
    wire.side_effect = [bad]
    with pytest.raises(DataError):
        treasury_curve(2024)
    wire.assert_called_once()


@pytest.mark.usefixtures("sparse_curve")
def test_xml_loaders_require_explicit_registry_admission(routes):
    registry, wire = routes
    registry.policies[Capability.BENCHMARK, 'GBP'] = feeds.Policy((feeds.BOE_CSV, feeds.BOE_XML))
    registry.policies[Capability.CURVE, 'USD'] = feeds.Policy((feeds.TREASURY_CSV, feeds.TREASURY_XML))
    wire.side_effect = [
        b'', b'<root><series SCODE="IUDSOIA"><obs TIME="2024-03-01" OBS_VALUE="1.25"/></series></root>',
        b'', xml_curve(START)]
    result = rate_feeds.overnight('GBP', START, date(2024, 3, 3))
    assert result.require() == {START: Decimal('1.25')}
    assert all(call.kwargs['redirects'] is False for call in wire.call_args_list)
    assert result.source.provider == 'boe-xml' and result.source.fallback == Failure.INVALID
    curve = rate_feeds.treasury(2024)
    assert curve.require()[START]['3 Mo'] == '2.1'
    assert curve.source.provider == 'treasury-xml' and curve.source.fallback == Failure.INVALID
    assert wire.call_count == 4


def test_primary_revision_retires_old_overlaps_and_preserves_numeric_zeros(routes):
    _, wire = routes
    wide = ESTR + b'EST.B.EU000A2X2A25.WT,2024-03-04,1\n'
    later = b'KEY,TIME_PERIOD,OBS_VALUE\nEST.B.EU000A2X2A25.WT,2024-03-04,0\n'
    wire.side_effect = [wide, later, wide.replace(b'03-04,1', b'03-04,0')]
    assert rate_feeds.overnight('EUR', START, END).require()[END] == 1
    assert rate_feeds.overnight('EUR', END, date(2024, 3, 5)).require()[END] == 0
    assert rate_feeds.overnight('EUR', START, END).require()[END] == 0
    assert wire.call_count == 3


def test_new_publication_fills_previous_lag_without_leaving_a_stale_wide_window(routes):
    _, wire = routes
    update = b'EST.B.EU000A2X2A25.WT,2024-03-04,1\n'
    wire.side_effect = [ESTR, b'KEY,TIME_PERIOD,OBS_VALUE\n' + update, ESTR + update]
    assert len(rate_feeds.overnight('EUR', START, END).require()) == 1
    assert rate_feeds.overnight('EUR', END, END).require()[END] == 1
    assert len(rate_feeds.overnight('EUR', START, END).require()) == 2


def test_a_partial_response_cannot_remove_a_known_rate_inside_its_window(routes):
    _, wire = routes
    wire.side_effect = [ESTR, b'KEY,TIME_PERIOD,OBS_VALUE\nEST.B.EU000A2X2A25.WT,2024-03-04,1\n']
    rate_feeds.overnight('EUR', START, START).require()
    invalid = rate_feeds.overnight('EUR', START, END)
    assert invalid.value is None and invalid.failures[-1].reason == Failure.INCOMPLETE
    assert rate_feeds.overnight('EUR', START, START).require()[START] == Decimal('-.5')


@pytest.mark.parametrize('tied', [True, False])
def test_slower_earlier_request_cannot_undo_a_correction(routes, tied):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import UTC, datetime
    from threading import Event

    registry, wire = routes
    if tied:
        registry.gateway.now = lambda: datetime(2024, 3, 5, 11, tzinfo=UTC)
    blocked, resume = Event(), Event()

    def respond(url, **kwargs):
        if parse_qs(urlparse(url).query)['endPeriod'] == [str(END)]:
            blocked.set()
            assert resume.wait(10)
            return ESTR
        return ESTR.replace(b'-0.5', b'1.5')

    wire.side_effect = respond
    with ThreadPoolExecutor(max_workers=1) as pool:
        earlier = pool.submit(rate_feeds.overnight, 'EUR', START, END)
        try:
            assert blocked.wait(10)
            assert rate_feeds.overnight('EUR', START, START).require()[START] == Decimal('1.5')
        finally:
            resume.set()
        result = earlier.result(timeout=10)
        assert result.value is None and result.failures[-1].reason == Failure.CONFLICT
    assert rate_feeds.overnight('EUR', START, START).require()[START] == Decimal('1.5')


def test_sonia_xml_value_cannot_revive_a_superseded_csv_rate(routes):
    registry, wire = routes
    registry.policies[Capability.BENCHMARK, 'GBP'] = feeds.Policy((feeds.BOE_CSV, feeds.BOE_XML))
    wire.side_effect = [SONIA, b'', b'<root><series SCODE="IUDSOIA"><obs TIME="2024-03-01" '
                                 b'OBS_VALUE="1.26"/><obs TIME="2024-03-04" OBS_VALUE="1.30"/></series></root>']
    rate_feeds.overnight('GBP', START, START).require()
    conflict = rate_feeds.overnight('GBP', START, END)
    assert conflict.value is None and conflict.failures[-1].reason == Failure.CONFLICT


@pytest.mark.parametrize('point,expected', [
    ('<BC_4MONTH>1.50</BC_4MONTH>', None),
    ('<BC_4MONTH>1.51</BC_4MONTH>', Failure.CONFLICT), ('', Failure.INVALID)])
@pytest.mark.usefixtures("sparse_curve")
def test_treasury_xml_must_preserve_all_previous_published_terms(routes, point, expected):
    from portfolio_app.market.acquisition import fresh_request

    registry, wire = routes
    registry.policies[Capability.CURVE, 'USD'] = feeds.Policy((feeds.TREASURY_CSV, feeds.TREASURY_XML))
    wire.side_effect = [CURVE, b'', xml_curve(START, point=point)]
    rate_feeds.treasury(2024).require()
    with fresh_request():
        next_curve = rate_feeds.treasury(2024)
    if expected is None:
        assert next_curve.require()[START]['4 Mo'] == '1.50'
    else:
        assert next_curve.value is None and next_curve.failures[-1].reason == expected


@pytest.mark.usefixtures("sparse_curve")
def test_qualified_alternate_can_extend_a_matching_history_by_a_publication(routes):
    from portfolio_app.market.acquisition import fresh_request

    from datetime import UTC, datetime

    registry, wire = routes
    # The final requested day is published, but not yet due on the free database.
    registry.gateway.now = lambda: datetime(2024, 3, 5, 11, tzinfo=UTC)
    registry.policies[Capability.BENCHMARK, 'GBP'] = feeds.Policy((feeds.BOE_CSV, feeds.BOE_XML))
    registry.policies[Capability.CURVE, 'USD'] = feeds.Policy((feeds.TREASURY_CSV, feeds.TREASURY_XML))
    wire.side_effect = [SONIA, CURVE, b'', b'<root><series SCODE="IUDSOIA">'
                        b'<obs TIME="2024-03-01" OBS_VALUE="1.25"/><obs TIME="2024-03-04" OBS_VALUE="1.30"/>'
                        b'</series></root>', b'', xml_curve(START, END)]
    assert len(rate_feeds.overnight('GBP', START, END).require()) == 1
    assert len(rate_feeds.treasury(2024).require()) == 1
    with fresh_request():
        bank = rate_feeds.overnight('GBP', START, END)
        curve = rate_feeds.treasury(2024)
    assert bank.require()[END] == Decimal('1.30') and bank.source.provider == 'boe-xml'
    assert curve.require()[END]['3 Mo'] == '2.1' and curve.source.provider == 'treasury-xml'
    assert bank.source.fallback == curve.source.fallback == Failure.INVALID


def old_curve(rows, source):
    """Invented yields on the publisher's documented historical layouts."""
    fields = {code: name for code, name in rate_feeds._TENORS.items()
              if name not in {'1.5 Month', '2 Mo', '4 Mo'}}
    if source == feeds.TREASURY_XML:
        entries = ''
        for day, term in rows:
            values = ''.join(f'<{code}>{term}</{code}>' for code, label in fields.items()
                             if term and label != '3 Mo')
            entries += f'<entry><content><properties><NEW_DATE>{day}</NEW_DATE>{values}</properties></content></entry>'
        return f'<feed>{entries}</feed>'.encode()
    records = [','.join(['Date', *fields.values()])]
    for day, term in rows:
        records.append(','.join([day.strftime('%m/%d/%Y'), *(term if label != '3 Mo' else '' for label in fields.values())]))
    return '\n'.join(records).encode()


@pytest.mark.parametrize('day', [10, 18, 24])
@pytest.mark.parametrize('source', [feeds.TREASURY_CSV, feeds.TREASURY_XML])
@pytest.mark.usefixtures("sparse_curve")
def test_three_unpublished_terms_do_not_erase_a_year_or_create_a_yield(routes, day, source):
    registry, wire = routes
    registry.policies[Capability.CURVE, 'USD'] = feeds.Policy((source,))
    stamp = date(2008, 12, day)
    wire.side_effect = [old_curve([(stamp, '2')], source)]
    result = rate_feeds.treasury(2008)
    curve = result.require()
    assert result.source.coverage.complete is False
    assert not curve[stamp].get('3 Mo')
    assert model_rate(curve, stamp, date(2009, 3, 10))[0] == pytest.approx(.01990066)


@pytest.mark.parametrize('source', [feeds.TREASURY_CSV, feeds.TREASURY_XML])
@pytest.mark.usefixtures("sparse_curve")
def test_dated_empty_placeholder_does_not_authorize_an_earlier_curve(routes, source):
    registry, wire = routes
    registry.policies[Capability.CURVE, 'USD'] = feeds.Policy((source,))
    before, gap = date(2010, 10, 8), date(2010, 10, 11)
    raw = old_curve([(before, '2'), (gap, '')], source)
    if source == feeds.TREASURY_XML:
        raw = raw.replace(b'</NEW_DATE>', b'</NEW_DATE><BC_3MONTH>2</BC_3MONTH>', 1)
    else:
        raw = raw.replace(b'2,,2', b'2,2,2', 1)
    wire.side_effect = [raw]
    answer = rate_feeds.treasury(2010)
    assert answer.source.coverage.complete is False
    assert answer.source.coverage.observed == before.isoformat()
    assert model_rate(answer.require(), before, gap)[0] == pytest.approx(.01990066)
    with pytest.raises(DataError, match='Missing Treasury maturities'):
        model_rate(answer.require(), gap, date(2010, 12, 31))


@pytest.mark.parametrize('day', [date(2008, 12, 12), date(2010, 10, 11)])
@pytest.mark.parametrize('source', [feeds.TREASURY_CSV, feeds.TREASURY_XML])
def test_unrecognized_partial_date_or_an_entirely_empty_curve_still_fails(routes, source, day):
    registry, wire = routes
    registry.policies[Capability.CURVE, 'USD'] = feeds.Policy((source,))
    wire.side_effect = [old_curve([(day, '' if day.year == 2010 else '2')], source)]
    assert rate_feeds.treasury(day.year).value is None


@pytest.mark.parametrize('source', [feeds.TREASURY_CSV, feeds.TREASURY_XML])
@pytest.mark.parametrize('missing', ['4 Mo', '1 Mo', '3 Yr', '30 Yr'])
def test_first_annual_read_must_include_intermediate_and_tail_maturities(routes, source, missing):
    registry, wire = routes
    registry.policies[Capability.CURVE, 'USD'] = feeds.Policy((source,))
    if source == feeds.TREASURY_CSV:
        header, row = CURVE.splitlines()
        values = row.split(b',')
        values[header.split(b',').index(missing.encode())] = b''
        bad = header + b'\n' + b','.join(values)
    else:
        field = next(code for code, name in rate_feeds._TENORS.items() if name == missing)
        bad = xml_curve(START).replace(field.encode(), b'WRONG_TERM')
    wire.side_effect = [bad]
    assert rate_feeds.treasury(2024).value is None


@pytest.mark.parametrize('source', [feeds.TREASURY_CSV, feeds.TREASURY_XML])
@pytest.mark.usefixtures("sparse_curve")
def test_placeholder_may_not_disappear_on_initial_load_or_fallback(routes, source):
    from portfolio_app.market.acquisition import fresh_request

    registry, wire = routes
    gap, before, after = date(2010, 10, 11), date(2010, 10, 8), date(2010, 10, 12)

    def publication(delivery, include):
        rows = [(before, '2'), (after, '2')]
        if include:
            rows.append((gap, ''))
        raw = old_curve(rows, delivery)
        if delivery == feeds.TREASURY_XML:
            return raw.replace(b'</NEW_DATE>', b'</NEW_DATE><BC_3MONTH>2</BC_3MONTH>', 2)
        return raw.replace(b'2,,2', b'2,2,2', 2)

    registry.policies[Capability.CURVE, 'USD'] = feeds.Policy((source,))
    wire.side_effect = [publication(source, False)]
    assert rate_feeds.treasury(2010).value is None
    other = feeds.TREASURY_XML if source == feeds.TREASURY_CSV else feeds.TREASURY_CSV
    registry = feeds.Feeds(Gateway(), {(Capability.CURVE, 'USD'): feeds.Policy((other, source))})
    from unittest.mock import patch
    with patch.object(rate_feeds, 'public_feeds', lambda: registry):
        wire.side_effect = [publication(other, True), b'', publication(source, False)]
        curve = rate_feeds.treasury(2010).require()
        with pytest.raises(DataError, match='Missing Treasury maturities'):
            model_rate(curve, gap, after)
        with fresh_request():
            assert rate_feeds.treasury(2010).value is None


@pytest.mark.parametrize('bad', ['changed', 'missing', 'none'])
@pytest.mark.parametrize('narrow', ['extension', 'revision'])
def test_narrow_publication_keeps_the_rest_of_the_window_protected(routes, bad, narrow):
    from portfolio_app.market.acquisition import fresh_request

    from datetime import UTC, datetime

    registry, wire = routes
    # The final requested day is published, but not yet due on the free database.
    registry.gateway.now = lambda: datetime(2024, 3, 6, 11, tzinfo=UTC)
    registry.policies[Capability.BENCHMARK, 'GBP'] = feeds.Policy((feeds.BOE_CSV, feeds.BOE_XML))
    fifth = date(2024, 3, 5)
    stamp = fifth if narrow == 'extension' else END
    old = SONIA + b'04 Mar 2024,1.40\n'
    update = f'DATE,IUDSOIA\n{stamp.day:02} Mar 2024,1.30\n'.encode()
    points = {START: '1.25', END: '1.40', stamp: '1.30'}
    if bad == 'changed':
        points[START] = '9.25'
    if bad == 'missing':
        points.pop(START)
    observations = ''.join(f'<obs TIME="{day}" OBS_VALUE="{value}"/>' for day, value in points.items())
    alternate = f'<root><series SCODE="IUDSOIA">{observations}</series></root>'.encode()
    wire.side_effect = [old, update, b'', alternate]
    assert len(rate_feeds.overnight('GBP', START, fifth).require()) == 2
    with fresh_request():
        assert rate_feeds.overnight('GBP', stamp, stamp).require() == {stamp: Decimal('1.30')}
    result = rate_feeds.overnight('GBP', START, fifth)
    assert wire.call_count == 4
    if bad == 'none':
        assert result.source.provider == feeds.BOE_XML.id
        assert result.require() == {day: Decimal(price) for day, price in points.items()}
    else:
        assert result.value is None
        assert result.failures[-1].reason == (Failure.INCOMPLETE if bad == 'missing' else Failure.CONFLICT)


def test_snapshot_may_not_overrule_the_historical_series_even_after_cache_eviction(routes):
    registry, wire = routes
    registry.gateway.entries = 1
    wire.side_effect = [ESTR, SONIA]
    original = rate_feeds.overnight('EUR', START, START)
    assert original.require()[START] == Decimal('-.5')
    rate_feeds.overnight('GBP', START, START).require()
    result = rate_feeds.estr_snapshot(registry, END, lambda: {START: Decimal('-.50000000000000000001')})
    assert result.value is None and result.failures[-1].reason == Failure.CONFLICT


@pytest.mark.parametrize('snapshot_first', [False, True])
def test_newer_matching_feed_revision_retires_each_stale_view_without_cross_projection(routes, snapshot_first):
    registry, wire = routes
    registry.policies[Capability.BENCHMARK, 'snapshot'] = feeds.Policy((feeds.ECB_ESTR,))
    snapshot = lambda: rate_feeds.estr_snapshot(registry, END, None)
    history = lambda: rate_feeds.overnight('EUR', START, START)
    corrected = ESTR.replace(b'-0.5', b'1.25')
    wire.side_effect = [ESTR, corrected, corrected]
    if snapshot_first:
        assert snapshot().require() == (str(START), -.005)
        assert history().require() == {START: Decimal('1.25')}
        assert snapshot().require() == (str(START), .0125)
    else:
        assert history().require() == {START: Decimal('-.5')}
        assert snapshot().require() == (str(START), .0125)
        assert history().require() == {START: Decimal('1.25')}
    assert history().source.basis == 'overnight percent'
    assert wire.call_count == 3


def test_newer_history_invalidates_old_page_but_cannot_be_substituted_for_a_fresh_snapshot(routes):
    registry, wire = routes
    page = lambda: {START: Decimal('1.25')}
    assert rate_feeds.estr_snapshot(registry, END, page).require() == (str(START), .0125)
    wire.side_effect = [ESTR]
    assert rate_feeds.overnight('EUR', START, START).require()[START] == Decimal('-.5')
    conflict = rate_feeds.estr_snapshot(registry, END, page)
    assert conflict.value is None and conflict.failures[-1].reason == Failure.CONFLICT
    assert rate_feeds.overnight('EUR', START, START).cached
    wire.assert_called_once()


def test_stale_snapshot_misses_a_newer_publication_in_the_history(routes):
    registry, wire = routes
    wire.side_effect = [ESTR + b'EST.B.EU000A2X2A25.WT,2024-03-04,1\n']
    rate_feeds.overnight('EUR', START, END).require()
    stale = rate_feeds.estr_snapshot(registry, date(2024, 3, 5), lambda: {START: Decimal('-.5')})
    assert stale.value is None and stale.failures[-1].reason == Failure.INCOMPLETE


def test_estr_date_guard_uses_berlin_day_and_still_withholds_future_readings(routes):
    from datetime import datetime, timedelta, timezone

    registry, wire = routes
    today = date(2026, 1, 4)
    registry.gateway.now = lambda: datetime.combine(today, datetime.min.time(), timezone.utc) + timedelta(hours=23)
    tomorrow = today + timedelta(days=1)
    # Berlin has reached Monday, before publication. Friday's published
    # reference day was Wednesday, because January 1 was closed.
    result = rate_feeds.estr_snapshot(registry, tomorrow, lambda: {date(2025, 12, 31): Decimal('1.5')})
    assert result.require() == ('2025-12-31', .015)
    with pytest.raises(DataError, match='date range'):
        rate_feeds.estr_snapshot(registry, tomorrow + timedelta(days=1), pytest.fail)
    registry.gateway.now = lambda: datetime.combine(today, datetime.min.time(), timezone.utc)
    with pytest.raises(DataError, match='date range'):
        rate_feeds.estr_snapshot(registry, tomorrow, pytest.fail)
    wire.assert_not_called()


@pytest.mark.parametrize('day, expected', [
    ('2024-02-29', None), ('2024-03-02', Failure.CONFLICT), ('2024-03-05', None),
])
def test_mirrors_respect_historical_gaps_after_documents_leave_the_cache(routes, day, expected):
    registry, wire = routes
    registry.gateway.entries = 1
    registry.policies[Capability.BENCHMARK, 'GBP'] = feeds.Policy((feeds.BOE_CSV, feeds.BOE_XML))
    wire.side_effect = [SONIA + b'04 Mar 2024,1.40\n', ESTR, b'',
                        f'<root><series SCODE="IUDSOIA"><obs TIME="{day}" OBS_VALUE="1.30"/>'
                        '</series></root>'.encode()]
    rate_feeds.overnight('GBP', START, END).require()
    rate_feeds.overnight('EUR', START, END).require()
    stamp = date.fromisoformat(day)
    result = rate_feeds.overnight('GBP', stamp, stamp)
    if expected is None:
        assert result.require() == {stamp: Decimal('1.30')}
    else:
        assert result.value is None and result.failures[-1].reason == expected


def test_new_authoritative_point_inside_an_earlier_gap_preserves_the_rest_of_the_gap(routes):
    from portfolio_app.market.acquisition import fresh_request

    # Exercise retained coverage independently of calendar screening.
    registry, wire = routes
    registry.gateway.entries = 1
    registry.policies[Capability.BENCHMARK, 'USD'] = feeds.Policy((feeds.NY_FED, feeds.OFR))
    second, third = date(2024, 3, 5), date(2024, 3, 6)
    fourth = date(2024, 3, 7)
    primary = Mock(side_effect=[{END: Decimal('1.25'), fourth: Decimal('1.40')},
                                {third: Decimal('1.30')}, DataError('Unavailable')])
    loaders = {feeds.NY_FED: primary, feeds.OFR: lambda: {second: Decimal('1.30')}}
    rate_feeds._read_rates(registry, 'USD', END, fourth, loaders).require()
    with fresh_request():
        assert rate_feeds._read_rates(registry, 'USD', third, third, loaders).require() == {third: Decimal('1.30')}
    result = rate_feeds._read_rates(registry, 'USD', second, second, loaders)
    assert result.value is None and result.failures[-1].reason == Failure.CONFLICT
    wire.assert_not_called()


@pytest.mark.parametrize('delivery,expected', [
    (xml_curve(START, END, point='<BC_4MONTH>1.50</BC_4MONTH>'), None),
    (xml_curve(START, END, point='<BC_4MONTH>1.501</BC_4MONTH>'), Failure.CONFLICT),
    (xml_curve(START), Failure.INCOMPLETE),
    (xml_curve(END), Failure.INCOMPLETE),
    (xml_curve(START, date(2024, 3, 2), END), Failure.CONFLICT),
    (xml_curve(START, END, date(2024, 3, 5)), None),
])
@pytest.mark.usefixtures("sparse_curve")
def test_treasury_comparison_survives_response_eviction(routes, delivery, expected):
    registry, wire = routes
    registry.gateway.entries = 1
    registry.policies[Capability.CURVE, 'USD'] = feeds.Policy((feeds.TREASURY_CSV, feeds.TREASURY_XML))
    prior = CURVE + CURVE.splitlines(keepends=True)[1].replace(b'03/01', b'03/04')
    wire.side_effect = [prior, ESTR, b'', delivery]
    assert len(rate_feeds.treasury(2024).require()) == 2
    rate_feeds.overnight('EUR', START, END).require()
    result = rate_feeds.treasury(2024)
    if expected is None:
        assert result.require()[START]['3 Mo'] == '2.1'
        assert result.source.provider == feeds.TREASURY_XML.id
    else:
        assert result.value is None and result.failures[-1].reason == expected


@pytest.mark.parametrize('utc,expected', [
    ('2026-01-01T10:00:00Z', '2025-12-30'),
    ('2026-01-02T06:59:59Z', '2025-12-30'),
    ('2026-01-02T07:00:00Z', '2025-12-31'),
    ('2026-04-06T15:00:00Z', '2026-04-01'),
    ('2026-04-07T05:59:59Z', '2026-04-01'),
    ('2026-04-07T06:00:00Z', '2026-04-02'),
    ('2026-05-01T09:00:00Z', '2026-04-29'),
    ('2026-05-04T06:00:00Z', '2026-04-30'),
    ('2026-12-27T23:15:00Z', '2026-12-23'),
    ('2026-12-28T07:00:00Z', '2026-12-24'),
    ('2027-01-01T11:00:00Z', '2026-12-30'),
    ('2027-01-04T07:00:00Z', '2026-12-31'),
    ('2027-03-30T06:00:00Z', '2027-03-25'),
])
def test_estr_release_boundary_follows_target_days_and_local_clock(utc, expected):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    now = datetime.fromisoformat(utc)
    requested = now.astimezone(ZoneInfo('Europe/Berlin')).date()
    stamp = date.fromisoformat(expected)
    for offset in (0, -1, 1):
        for delivery in (feeds.ECB_SNAPSHOT, feeds.ECB_ESTR):
            candidate = stamp + timedelta(days=offset)
            policy = {(Capability.BENCHMARK, 'snapshot'): feeds.Policy((delivery,))}
            registry = feeds.Feeds(Gateway(now=lambda: now), policy)
            point = {candidate: Decimal('1.50')}
            with pytest.MonkeyPatch.context() as m:
                m.setattr(rate_feeds, '_load_overnight', lambda *args: point)
                answer = rate_feeds.estr_snapshot(registry, requested, lambda: point)
            assert (answer.value is not None) == (offset == 0)
            if offset == 0:
                assert answer.require() == (expected, .015)


@pytest.mark.parametrize('point', ['2025-12-30', '2025-12-31'])
@pytest.mark.parametrize('fallback', [False, True])
def test_estr_release_crossed_during_a_slow_read(routes, point, fallback):
    from datetime import datetime

    registry, wire = routes
    morning = datetime.fromisoformat('2026-01-02T06:59:58Z')
    registry.gateway.now = lambda: morning
    routes = (feeds.ECB_SNAPSHOT, feeds.ECB_ESTR) if fallback else (feeds.ECB_SNAPSHOT,)
    registry.policies[Capability.BENCHMARK, 'snapshot'] = feeds.Policy(routes)
    wire.side_effect = [ESTR.replace(b'2024-03-01', point.encode())]

    def page():
        registry.gateway.now = lambda: datetime.fromisoformat('2026-01-02T07:00:02Z')
        if fallback:
            raise DataError('No page available')
        return {date.fromisoformat(point): Decimal('-0.5')}

    accept = Mock()
    result = rate_feeds.estr_publication(registry, morning.date(), page, accept=accept)
    assert wire.call_count == int(fallback)
    if point.endswith('31'):
        assert result.require() == {date.fromisoformat(point): Decimal('-0.5')}
        assert result.source.provider == routes[-1].id
        accept.assert_called_once()
        stamp, rate, source = accept.call_args.args
        assert (stamp, rate, source.provider) == (date.fromisoformat(point), Decimal('-0.5'), routes[-1].id)
    else:
        accept.assert_not_called()
        assert result.value is None and result.failures[-1].reason == Failure.INCOMPLETE


def test_each_coalesced_estr_reader_checks_the_release_at_selection(routes, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime
    from threading import Event, local

    registry, wire = routes
    registry.policies[Capability.BENCHMARK, 'snapshot'] = feeds.Policy((feeds.ECB_SNAPSHOT, feeds.ECB_ESTR))
    wire.side_effect = [ESTR.replace(b'2024-03-01', b'2025-12-31')]
    before = datetime.fromisoformat('2026-01-02T06:59:58Z')
    local_clock = local()
    registry.gateway.now = lambda: getattr(local_clock, 'now', before)
    gateway = registry.gateway
    record, read = gateway._record, registry.read
    joined, started = Event(), Event()

    def track(capability, provider, event):
        if event == 'coalesced':
            joined.set()
        record(capability, provider, event)

    def receive(*args, **kwargs):
        result = read(*args, **kwargs)
        if getattr(local_clock, 'delayed', False):
            local_clock.now = datetime.fromisoformat('2026-01-02T07:00:01Z')
        return result

    def page():
        started.set()
        assert joined.wait(4)
        return {date(2025, 12, 30): Decimal('1.5')}

    def fresh(delayed):
        local_clock.delayed = delayed
        return rate_feeds.estr_snapshot(registry, before.date(), page)

    monkeypatch.setattr(gateway, '_record', track)
    monkeypatch.setattr(registry, 'read', receive)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(fresh, False)
        assert started.wait(4)
        second = pool.submit(fresh, True)
        assert first.result().require() == ('2025-12-30', .015)
        late = second.result()
        assert late.require() == ('2025-12-31', -.005)
        assert late.source.provider == feeds.ECB_ESTR.id
        assert late.source.fallback == Failure.INCOMPLETE
    wire.assert_called_once()


def sonia_xml(*days):
    points = ''.join(f'<obs TIME="{day}" OBS_VALUE="1.25"/>' for day in days)
    return (f'<root><series SCODE="IUDSOIA" FREQ_CODE="D" OBS_CONF="N">{points}</series></root>').encode()


@pytest.mark.parametrize('in_flight', [False, True])
@pytest.mark.parametrize('gap', [False, True])
def test_sonia_requires_a_new_delivery_after_first_publication(routes, in_flight, gap):
    from datetime import datetime

    registry, wire = routes
    before = datetime.fromisoformat('2025-12-31T08:59:59Z')
    after = datetime.fromisoformat('2025-12-31T09:00:01Z')
    registry.gateway.now = lambda: before
    registry.policies[Capability.BENCHMARK, 'GBP'] = feeds.Policy((feeds.BOE_CSV, feeds.BOE_XML))
    args = 'GBP', date(2025, 12, 29), date(2025, 12, 31)
    csv = b'DATE,IUDSOIA\n29 Dec 2025,1.25\n30 Dec 2025,2\n'
    if gap:
        # Incomplete and premature data cannot veto a later valid release.
        csv = csv.replace(b'29 Dec 2025,1.25\n', b'')
    xml = sonia_xml('2025-12-29', '2025-12-30')

    def deliver(*args, **kwargs):
        if in_flight:
            registry.gateway.now = lambda: after
        return csv if wire.call_count == 1 else xml

    wire.side_effect = deliver
    result = rate_feeds.overnight(*args)
    if in_flight:
        # XML started after the first publication. The older CSV did not.
        assert result.source.provider == feeds.BOE_XML.id
        assert result.require()[date(2025, 12, 30)] == Decimal('1.25')
    else:
        assert result.value is None and result.failures[-1].reason == Failure.CONFLICT
        registry.gateway.now = lambda: after
        wire.side_effect = [b'DATE,IUDSOIA\n29 Dec 2025,1.25\n30 Dec 2025,1.25\n']
        result = rate_feeds.overnight(*args)
        assert not result.cached and wire.call_count == 3
        assert result.require()[date(2025, 12, 30)] == Decimal('1.25')


@pytest.mark.parametrize('rate', ['1.25', '1.50'])
def test_early_sonia_publication_missing_from_a_later_csv_still_constrains_xml(routes, rate):
    from datetime import datetime
    from portfolio_app.market.acquisition import fresh_request

    registry, wire = routes
    registry.gateway.now = lambda: datetime.fromisoformat('2026-01-01T12:00:00Z')
    registry.policies[Capability.BENCHMARK, 'GBP'] = feeds.Policy((feeds.BOE_CSV, feeds.BOE_XML))
    wire.side_effect = [b'DATE,IUDSOIA\n29 Dec 2025,1.25\n30 Dec 2025,1.25\n',
                        f'DATE,IUDSOIA\n29 Dec 2025,{rate}\n'.encode(), sonia_xml('2025-12-29', '2025-12-30')]
    args = 'GBP', date(2025, 12, 29), date(2026, 1, 1)
    original = rate_feeds.overnight(*args).require()
    with fresh_request():
        result = rate_feeds.overnight(*args)
    assert result.failures[0].reason == Failure.INCOMPLETE
    if rate == '1.25':
        assert result.require() == original and result.source.provider == feeds.BOE_XML.id
    else:
        assert result.value is None and result.failures[-1].reason == Failure.CONFLICT


@pytest.mark.parametrize('days,reason', [
    (['2025-12-24', '2025-12-26', '2025-12-29'], Failure.CONFLICT),
    (['2025-12-24', '2025-12-29', '2026-01-01'], Failure.CONFLICT),
    (['2025-12-24', '2025-12-29', '2025-12-31'], Failure.CONFLICT),
    (['2025-12-24'], Failure.INCOMPLETE),
    (['2025-12-29'], Failure.INCOMPLETE),
    (['2025-12-24', '2025-12-30'], Failure.INCOMPLETE),
    (['2025-12-24', '2025-12-29'], None),
    (['2025-12-24', '2025-12-29', '2025-12-30'], None),
])
def test_sonia_cold_alternate_checks_the_whole_attainable_london_window(routes, days, reason):
    from datetime import datetime

    registry, wire = routes
    registry.gateway.now = lambda: datetime.fromisoformat('2026-01-01T12:00:00Z')
    registry.policies[Capability.BENCHMARK, 'GBP'] = feeds.Policy((feeds.BOE_CSV, feeds.BOE_XML))
    wire.side_effect = [b'', sonia_xml(*days)]
    result = rate_feeds.overnight('GBP', date(2025, 12, 24), date(2026, 1, 1))
    if reason is None:
        assert result.source.provider == feeds.BOE_XML.id
        assert list(result.require()) == list(map(date.fromisoformat, days))
    else:
        assert result.value is None and result.failures[-1].reason == reason
    assert wire.call_count == 2


@pytest.mark.parametrize('before,first,last', [
    ('2025-12-31T09:59:59Z', '2025-12-24', '2025-12-29'),
    ('2026-01-02T09:59:59Z', '2025-12-29', '2025-12-30'),
    ('2026-04-08T08:59:59Z', '2026-04-01', '2026-04-02'),
    ('2026-05-06T08:59:59Z', '2026-04-30', '2026-05-01'),
    ('2022-09-21T08:59:59Z', '2022-09-15', '2022-09-16'),
])
def test_sonia_cache_and_holiday_rollover_at_ten_london(routes, before, first, last):
    from datetime import datetime, timedelta

    registry, wire = routes
    at = datetime.fromisoformat(before)
    registry.gateway.now = lambda: at
    registry.policies[Capability.BENCHMARK, 'GBP'] = feeds.Policy((feeds.BOE_XML,))
    wire.side_effect = [sonia_xml(first), sonia_xml(first, last)]
    lo, hi = date.fromisoformat(first), at.date()
    assert list(rate_feeds.overnight('GBP', lo, hi).require()) == [lo]
    assert rate_feeds.overnight('GBP', lo, hi).cached
    at += timedelta(seconds=1)
    result = rate_feeds.overnight('GBP', lo, hi)
    assert list(result.require()) == [lo, date.fromisoformat(last)]
    assert wire.call_count == 2
    assert rate_feeds.overnight('GBP', lo, lo).cached
    assert wire.call_count == 2


def test_sonia_cutoff_inside_csv_attempt_requires_the_new_day_on_both_deliveries(routes):
    from datetime import datetime

    registry, wire = routes
    registry.gateway.now = lambda: datetime.fromisoformat('2025-12-31T09:59:59Z')
    registry.policies[Capability.BENCHMARK, 'GBP'] = feeds.Policy((feeds.BOE_CSV, feeds.BOE_XML))

    def reply(url, **kw):
        if 'csv.x' in url:
            registry.gateway.now = lambda: datetime.fromisoformat('2025-12-31T10:00:01Z')
            return b'DATE,IUDSOIA\n24 Dec 2025,1.25\n'
        return sonia_xml('2025-12-24', '2025-12-29')

    wire.side_effect = reply
    result = rate_feeds.overnight('GBP', date(2025, 12, 24), date(2025, 12, 31))
    assert max(result.require()) == date(2025, 12, 29)
    assert result.source.provider == feeds.BOE_XML.id and result.source.fallback == Failure.INCOMPLETE
    assert wire.call_count == 2


@pytest.mark.parametrize('value', ['1.25', '4.5'])
def test_complete_sonia_must_agree_with_partial_csv_even_when_cached(routes, value):
    registry, wire = routes
    registry.policies[Capability.BENCHMARK, 'GBP'] = feeds.Policy((feeds.BOE_CSV, feeds.BOE_XML))
    days = ('2024-03-04', '2024-03-05', '2024-03-06', '2024-03-07')
    current = f'DATE,IUDSOIA\n04 Mar 2024,{value}\n06 Mar 2024,1.25\n'.encode()
    wire.side_effect = [b'', sonia_xml(*days), current]
    assert len(rate_feeds.overnight('GBP', END, date(2024, 3, 7)).require()) == 4
    result = rate_feeds.overnight('GBP', END, date(2024, 3, 6))
    assert result.failures[0].reason == Failure.INCOMPLETE and wire.call_count == 3
    if value == '1.25':
        assert result.cached and len(result.require()) == 3
    else:
        assert result.value is None and result.failures[-1].reason == Failure.CONFLICT
