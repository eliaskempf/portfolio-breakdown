"""Synthetic public bulletins and a private calculation using invented symbols."""
from datetime import date
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from portfolio_app.market.acquisition import Capability, Failure, Gateway, Unavailable, fresh_request
from portfolio_app.market.feeds import BUNDESBANK, ECB_ESTR, ECB_EXR, ECB_SNAPSHOT, ECB_XML, FRANKFURTER, Feeds, Policy
from portfolio_app.market.fixings import FixingBatch, dated_fixings, parse_ecb
from portfolio_app.taxes import firds
from portfolio_app.taxes.tax_evidence import download_market, market_download_batch, request_market, read_market
from test_tax_evidence import Jobs, frame
from test_tax_firds import archive, Queue, DAY, ISIN

TODAY = date(2026, 1, 2)
XML = (b'<Envelope><Cube time="2025-01-02"><Cube currency="USD" rate="2"/>'
       b'<Cube currency="GBP" rate="3"/></Cube><Cube time="2025-12-30">'
       b'<Cube currency="USD" rate="4"/></Cube></Envelope>')


def choose(*providers):
    return Feeds(Gateway(), {(Capability.FIXING, 'EUR'): Policy(providers)})


@pytest.fixture
def single_archive(monkeypatch):
    """Keep the original seven-day carry behavior for the two-row XML fixture."""
    registry = choose(ECB_XML)
    monkeypatch.setattr('portfolio_app.market.fixings.public_feeds', lambda: registry)


@pytest.mark.parametrize('rate', [2, 3])
def test_intermediate_overdue_fixing_still_constrains_final_delivery(monkeypatch, rate):
    from portfolio_app.market import fixings

    before, end = '2025-12-30', '2025-12-31'
    common = {before: {'USD': Decimal(2)}}
    complete = {before: {'USD': Decimal(rate)}, end: {'USD': Decimal(4)}}
    monkeypatch.setattr(fixings, '_bulk_xml', lambda: {})
    monkeypatch.setattr(fixings, 'ecb_exr', lambda _: common)
    monkeypatch.setattr(fixings, 'bundesbank', lambda *_: complete)
    answer = dated_fixings('USD', 2025, TODAY, [before, end], feeds=choose(ECB_XML, ECB_EXR, BUNDESBANK))
    if rate == 2:
        assert answer.require() == complete and answer.source.provider == BUNDESBANK.id
    else:
        assert answer.value is None and answer.failures[-1].reason == Failure.CONFLICT


@pytest.mark.parametrize('day', [
    b'', b'<Cube currency="USD" rate="2"/><Cube currency="USD" rate="2"/>',
    b'<Cube currency="US" rate="3"/>', b'<Cube currency="USD" rate="-1"/>',
    b'<Cube currency="USD" rate="NaN"/>', b'<Cube currency="EUR" rate="1"/>',
])
def test_bad_publication_is_rejected(day):
    with pytest.raises(ValueError):
        parse_ecb(b'<Cube time="2024-01-02">' + day + b'</Cube>')


def test_archive_reused_for_other_currencies_without_sharing_local_selection(monkeypatch, single_archive):
    reloads = []
    def fetch(req, **kw):
        reloads.append(req.full_url)
        return BytesIO(XML)
    monkeypatch.setattr('portfolio_app.market.transport._open', fetch)
    usd = dated_fixings('USD', 2025, TODAY, ['2025-01-03'])
    assert usd.require()['2025-01-02'] == {'USD': Decimal(2)}
    usd.value.clear()
    with pytest.raises(Unavailable, match='incomplete'):
        dated_fixings('GBP', 2025, TODAY, ['2025-01-01']).require()
    gbp = dated_fixings('GBP', 2025, TODAY, ['2025-01-02'])
    assert gbp.cached and gbp.require() == {'2025-01-02': {'GBP': Decimal(3)}}
    assert reloads == ['https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.xml']
    with fresh_request():
        assert not dated_fixings('GBP', 2025, TODAY, ['2025-01-02']).cached
    assert len(reloads) == 2


def test_partial_deliveries_are_never_mixed_and_pins_are_absolute(monkeypatch):
    policy = choose(ECB_XML, ECB_EXR, FRANKFURTER)
    supplied = []
    dates = ['2025-01-02', '2025-06-02']
    def fetch(req, **kw):
        supplied.append(req.host)
        if req.host == 'www.ecb.europa.eu':
            return BytesIO(XML)
        if req.host == 'data-api.ecb.europa.eu':
            return BytesIO(b'KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE\n'
                           b'EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2025-06-02,4\n')
        assert req.host == 'api.frankfurter.dev' and 'providers=ecb' in req.full_url
        return BytesIO(b'[{"date":"2025-01-02","base":"EUR","quote":"USD","rate":2.0},'
                       b'{"date":"2025-06-02","base":"EUR","quote":"USD","rate":4.0}]')
    monkeypatch.setattr('portfolio_app.market.transport._open', fetch)
    for pin in ('ecb-xml', 'ecb-exr'):
        assert dated_fixings('USD', 2025, TODAY, dates, feeds=policy, pin=pin).value is None
    outcome = dated_fixings('USD', 2025, TODAY, dates, feeds=policy)
    assert len(supplied) == 3 and outcome.source.provider == 'frankfurter-ecb'
    assert outcome.source.origin == 'ECB' and outcome.source.fallback == Failure.INCOMPLETE
    assert set(outcome.require()) == {'2025-01-02', '2025-06-02'}


def test_forced_tax_batch_reads_one_new_publication_only_when_needed(monkeypatch, tmp_path, single_archive):
    urls, tickers = [], []
    archive = XML.replace(b'</Cube></Envelope>', b'<Cube currency="GBP" rate="5"/></Cube></Envelope>')
    def fetch(req, **kw):
        urls.append(req.full_url)
        if len(urls) > 2:
            raise HTTPError('https://invented.invalid', 429, 'delayed', {'Retry-After': '60'}, None)
        return BytesIO(archive if len(urls) == 1 else archive.replace(b'rate="2"', b'rate="3"'))
    def ticker(self, symbol):
        tickers.append(symbol)
        bars = frame([('2025-01-03', 120, 0, 0), ('2025-12-31', 400, 0, 0)])
        return SimpleNamespace(history=lambda **kw: bars, history_metadata={'currency': symbol[-3:], 'symbol': symbol})
    monkeypatch.setattr('portfolio_app.market.transport._open', fetch)
    monkeypatch.setattr('portfolio_app.market.yahoo.YahooAdapter._ticker', ticker)
    jobs = Jobs()
    def run(*symbols):
        download = market_download_batch()
        for symbol in symbols:
            assert request_market(tmp_path, 2025, 'invented', symbol, force=True, jobs=jobs, download=download)
        for symbol in symbols:
            jobs.run(symbol)
        return [read_market(tmp_path, 2025, 'invented', symbol) for symbol in symbols]

    domestic, = run('SYN-EUR')
    assert not urls and 'fixing_source' not in domestic
    domestic, unknown, usd, gbp = run('SYN-EUR', 'SYN-CHF', 'SYN-USD', 'SYN-GBP')
    assert len(urls) == 1 and 'error' in unknown
    assert Decimal(usd['start_price']) == 60 and Decimal(gbp['start_price']) == 40
    assert usd['fixing_source']['retrieved'] == gbp['fixing_source']['retrieved']
    assert usd['fixing_source']['coverage']['currency'] == 'USD'
    assert gbp['fixing_source']['coverage']['currency'] == 'GBP'
    again, = run('SYN-USD')
    assert len(urls) == 2 and Decimal(again['start_price']) == 40
    assert tickers == ['SYN-EUR', 'SYN-EUR', 'SYN-CHF', 'SYN-USD', 'SYN-GBP', 'SYN-USD']
    failed, other = run('SYN-USD', 'SYN-GBP')
    assert len(urls) == 3 and failed['error'] and other['error']
    assert failed['fixing_source'] == again['fixing_source'] and other['fixing_source'] == gbp['fixing_source']


def test_parallel_fixing_batch_checks_coverage_and_pins_per_selection(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    policy = choose(ECB_XML, ECB_EXR)
    monkeypatch.setattr('portfolio_app.market.fixings.public_feeds', lambda: policy)
    requests = []
    def fetch(req, **kw):
        requests.append(req.host)
        if req.host == 'www.ecb.europa.eu':
            return BytesIO(XML)
        return BytesIO(b'KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE\n'
                       b'EXR.D.GBP.EUR.SP00.A,D,GBP,EUR,SP00,A,2025-12-31,4\n')
    monkeypatch.setattr('portfolio_app.market.transport._open', fetch)
    batch = FixingBatch()
    ready = Barrier(4, timeout=5)
    def lookup(currency):
        ready.wait()
        with fresh_request():
            day = '2025-12-31' if currency == 'GBP' else '2025-12-30'
            return dated_fixings(currency, 2025, TODAY, [day], feeds=batch)
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lookup, ('GBP', 'USD', 'USD', 'GBP')))
    assert requests == ['www.ecb.europa.eu', 'data-api.ecb.europa.eu']
    assert [r.source.provider for r in results] == ['ecb-exr', 'ecb-xml', 'ecb-xml', 'ecb-exr']
    assert results[0].source.fallback == Failure.INCOMPLETE
    results[0].require().clear()
    assert results[-1].require() == {'2025-12-31': {'GBP': Decimal(4)}}
    with fresh_request():
        denied = dated_fixings('GBP', 2025, TODAY, ['2025-12-31'], feeds=batch, pin='ecb-xml')
    assert denied.value is None and len(requests) == 2


def test_select_limits_total_attempts_and_never_charges_missing_coverage_to_other_consumers(monkeypatch):
    policy = choose(ECB_XML, ECB_EXR, BUNDESBANK, FRANKFURTER)
    requests = []
    def fetch(req, **kwargs):
        requests.append(req.host)
        raise TimeoutError
    monkeypatch.setattr('portfolio_app.market.transport._open', fetch)
    result = dated_fixings('USD', 2025, TODAY, ['2025-12-30'], feeds=policy)
    assert result.failures[-1].reason == Failure.BUDGET and len(requests) == 3
    assert len(set(requests)) == 3


@pytest.mark.parametrize('code,year', [('ARS', 2025), ('RUB', 2017), ('HRK', 2017), ('BGN', 2017), ('RUB', 2022),
                                       ('RUB', 2023), ('HRK', 2023), ('BGN', 2026), ('ISK', 2018), ('USD', 2017)])
def test_exr_does_not_extend_unqualified_histories(monkeypatch, code, year):
    monkeypatch.setattr('portfolio_app.market.transport._open', lambda *a, **k: pytest.fail('Unqualified'))
    result = dated_fixings(code, year, TODAY, [], feeds=choose(ECB_EXR))
    assert result.failures[0].reason == Failure.UNSUPPORTED


@pytest.mark.parametrize('code,year,day', [('RUB', 2021, 5), ('HRK', 2021, 5), ('BGN', 2025, 7), ('CZK', 2025, 7)])
def test_exr_can_complete_an_eligible_closed_year_for_an_exact_event(monkeypatch, code, year, day):
    from portfolio_app.market import fixings

    required = date(year, 1, day).isoformat()
    xml = {date(year, 1, day-1).isoformat(): {code: Decimal('2')}}
    other = {**xml, required: {code: Decimal('3')}}
    calls = []

    def alternate(_):
        calls.append(code)
        return other

    monkeypatch.setattr(fixings, '_bulk_xml', lambda: xml)
    monkeypatch.setattr(fixings, 'ecb_exr', alternate)
    result = dated_fixings(code, year, TODAY, [required], feeds=choose(ECB_XML, ECB_EXR))
    assert calls == [code] and result.require() == other
    assert result.source.provider == ECB_EXR.id and result.source.fallback == Failure.INCOMPLETE


@pytest.mark.parametrize('code,first,last,outside', [
    ('ISK', '2018-02-01', '2018-12-31', '2018-01-31'),
    ('RUB', '2022-01-03', '2022-03-01', '2022-03-02'),
])
def test_partial_history_requires_all_events_inside_verified_range_and_one_complete_file(
        monkeypatch, code, first, last, outside):
    from portfolio_app.market import fixings
    from portfolio_app.market.feeds import BUNDESBANK_BASKET, FRANKFURTER_BASKET

    def request(days):
        routes = choose(ECB_EXR, BUNDESBANK_BASKET, FRANKFURTER_BASKET)
        return dated_fixings(code, int(last[:4]), TODAY, days, feeds=routes)

    monkeypatch.setattr(fixings, 'get_bytes', lambda *a, **k: pytest.fail('Unqualified route'))
    monkeypatch.setattr(fixings, 'ecb_exr', lambda _: pytest.fail('Unqualified dates'))
    for days in ([], [outside], [first, outside], [last, outside]):
        assert request(days).failures[0].reason == Failure.UNSUPPORTED
    publication = {first: {code: Decimal('13')}}
    monkeypatch.setattr(fixings, 'ecb_exr', lambda _: publication)
    assert request([first, last]).failures[-1].reason == Failure.INCOMPLETE
    publication[last] = {code: Decimal('14')}
    result = request([first, last])
    assert result.require() == publication and result.source.provider == ECB_EXR.id


@pytest.mark.parametrize('code,year,first,through', [
    ('HRK', 2022, '2022-12-30', '2022-12-31'), ('BGN', 2025, '2025-12-31', '2025-12-31'),
    ('RUB', 2022, '2021-12-31', '2022-01-01'), ('RUB', 2021, '2021-12-31', '2021-12-31'),
])
def test_historical_exr_respects_calendar_and_original_only_pin(monkeypatch, code, year, first, through):
    from portfolio_app.market import fixings

    publication = {first: {code: Decimal('13')}}
    monkeypatch.setattr(fixings, 'ecb_exr', lambda _: publication)
    monkeypatch.setattr(fixings, '_bulk_xml', lambda: {})
    feeds = choose(ECB_XML, ECB_EXR)
    query = code, year, TODAY, [through]
    assert dated_fixings(*query, feeds=feeds, pin=ECB_XML.id).value is None
    result = dated_fixings(*query, feeds=feeds)
    assert result.require() == publication and result.source.coverage.complete
    assert result.source.provider == ECB_EXR.id


def test_tax_calculation_retains_prices_and_actual_fixing_dates_and_units(monkeypatch, single_archive):
    monkeypatch.setattr('portfolio_app.market.transport._open', lambda *a, **k: BytesIO(XML))
    bars = frame([('2025-01-03', 100, 2, 0), ('2025-12-31', 400, 0, 0)])
    def provider(symbol):
        return SimpleNamespace(history=lambda **kw: bars, history_metadata={'currency': 'USD', 'symbol': symbol})
    record = download_market('INVENTED', 2025, today=TODAY, factory=provider)
    assert Decimal(record['end_price']) == 100
    assert Decimal(record['distributions']) == 1
    assert record['fixings']['2025-01-03'] == {'effective': '2025-01-02', 'units_per_eur': '2'}
    assert record['fixings']['2025-12-31']['effective'] == '2025-12-30'
    assert record['price_source']['provider'] == 'yahoo'
    assert record['fixing_source']['provider'] == 'ecb-xml'


def test_firds_download_is_public_dated_and_retains_prior_evidence_when_denied(monkeypatch, tmp_path):
    queue = Queue()
    urls = []
    def fetch(req, **kw):
        urls.append(req.full_url)
        if len(urls) > 1:
            raise HTTPError('https://invented.invalid', 403, 'denied', {}, None)
        return BytesIO(archive([(ISIN, 'CEOGES')]))
    monkeypatch.setattr('portfolio_app.market.transport._open', fetch)
    for force in (False, True):
        previous = firds.read_snapshot(tmp_path, 2025)
        assert firds.request_snapshot(tmp_path, 2025, previous, jobs=queue, today=TODAY, force=force)
        queue.finish()
        saved = firds.read_snapshot(tmp_path, 2025)
        assert saved.as_of == DAY and saved.policies == {ISIN: 'Accumulating'}
        assert saved.source.provider == 'firds' and saved.source.coverage.published == DAY.isoformat()
        assert bool(saved.failed_on) == force
        if not force:
            firds.download(DAY).clear()
    assert urls == [firds.archive_url(DAY)] * 2


@pytest.mark.parametrize('fixing,benchmark', [(ECB_XML, ECB_SNAPSHOT), (ECB_EXR, ECB_ESTR)])
@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize('blocked', [Failure.LIMITED, Failure.DENIED])
def test_ecb_host_cooldown_shared_by_fixings_and_benchmark(monkeypatch, blocked, reverse, fixing, benchmark):
    from portfolio_app.market import rate_feeds
    from portfolio_app.studies import futures_reference

    feeds = choose(fixing)
    feeds.policies[Capability.BENCHMARK, 'snapshot'] = Policy((benchmark,))
    feeds.policies[Capability.BENCHMARK, 'EUR'] = Policy((benchmark,))
    sent = []

    def denied(url, **kw):
        sent.append(url)
        raise Unavailable(blocked, 600)

    monkeypatch.setattr(futures_reference, 'public_feeds', lambda: feeds)
    monkeypatch.setattr(futures_reference, 'get_bytes', denied)
    monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: feeds)
    monkeypatch.setattr(rate_feeds, 'get_bytes', denied)
    monkeypatch.setattr('portfolio_app.market.fixings.get_bytes', denied)
    first = lambda: dated_fixings('USD', 2025, TODAY, ['2025-01-02'], feeds=feeds)
    second = lambda: (futures_reference._snapshot(TODAY) if benchmark == ECB_SNAPSHOT
                      else rate_feeds.overnight('EUR', date(2025, 1, 2), date(2025, 1, 3)))
    if reverse:
        first, second = second, first
    assert first().failures[0].reason == blocked
    failure = second().failures[0]
    assert failure.reason == blocked and failure.suppressed and len(sent) == 1


@pytest.mark.parametrize('blocked', [Failure.LIMITED, Failure.DENIED])
@pytest.mark.parametrize('mirror', [BUNDESBANK, FRANKFURTER])
def test_stopped_ecb_hosts_allow_only_the_enrolled_eligible_mirror(monkeypatch, blocked, mirror):
    from portfolio_app.studies import futures_reference
    from test_fixing_mirrors import HEADER, PREAMBLE

    feeds = choose(ECB_XML, ECB_EXR, mirror)
    feeds.policies[Capability.BENCHMARK, 'snapshot'] = Policy((ECB_SNAPSHOT, ECB_ESTR))
    sent = []

    def fetch(req, **kw):
        sent.append(req.host)
        if req.host in {'www.ecb.europa.eu', 'data-api.ecb.europa.eu'}:
            status = 403 if blocked == Failure.DENIED else 429
            raise HTTPError(req.full_url, status, '', {}, BytesIO())
        if mirror == BUNDESBANK:
            assert req.host == 'api.statistiken.bundesbank.de'
            return BytesIO((HEADER + PREAMBLE + '2025-01-02;1,2345;\n').encode())
        assert req.host == 'api.frankfurter.dev' and 'providers=ecb' in req.full_url
        return BytesIO(b'[{"date":"2025-01-02","base":"EUR","quote":"USD","rate":1.2345}]')

    monkeypatch.setattr(futures_reference, 'public_feeds', lambda: feeds)
    monkeypatch.setattr('portfolio_app.market.transport._open', fetch)
    assert [f.reason for f in futures_reference._snapshot(TODAY).failures] == [blocked, blocked]
    assert sent == ['www.ecb.europa.eu', 'data-api.ecb.europa.eu']
    with fresh_request():
        assert dated_fixings('RUB', 2025, TODAY, ['2025-01-02'], feeds=feeds).value is None
        quote = dated_fixings('USD', 2025, TODAY, ['2025-01-02'], feeds=feeds)
    assert quote.source.provider == mirror.id
    assert [f.suppressed for f in quote.failures] == [True, True]
    assert quote.require()['2025-01-02']['USD'] == Decimal('1.2345')
    assert len(sent) == 3


def test_mirror_provider_parameter_cannot_be_removed_by_redirect(monkeypatch):
    def read(req, **options):
        assert 'providers=ecb' in req.full_url
        assert options['hosts'] == ()
        raise Unavailable(Failure.DENIED)

    monkeypatch.setattr('portfolio_app.market.transport._open', read)
    result = dated_fixings('USD', 2025, TODAY, ['2025-01-02'], feeds=choose(FRANKFURTER))
    assert result.failures[0].reason == Failure.DENIED


@pytest.mark.parametrize('bad', ['value', 'omitted', 'older', 'agree'])
@pytest.mark.parametrize('prior', ['partial', 'saved'])
def test_secondary_cannot_lose_or_revise_known_fixing_even_with_a_usable_lookback(monkeypatch, bad, prior):
    policy = choose(ECB_XML, ECB_EXR)
    primary = {'2025-01-02': {'USD': Decimal(2)}, '2025-01-03': {'USD': Decimal(3)}}
    alternative = {**primary, '2025-06-02': {'USD': Decimal(4)}}
    if bad == 'value':
        alternative['2025-01-03'] = {'USD': Decimal('3.00000000000000001')}
    if bad in {'omitted', 'older'}:
        alternative.pop('2025-01-03')
    if bad == 'omitted':
        alternative.pop('2025-01-02')
    loader = lambda: primary
    monkeypatch.setattr('portfolio_app.market.fixings._bulk_xml', loader)
    monkeypatch.setattr('portfolio_app.market.fixings.ecb_exr', lambda _: alternative)
    if prior == 'saved':
        published = dated_fixings('USD', 2025, TODAY, ['2025-01-03'], feeds=policy).require()
        published['2025-01-03']['USD'] = Decimal(99)
        # Simulate the original route now being unavailable across views.
        policy.policies[Capability.FIXING, 'EUR'] = Policy((ECB_EXR,))
    answer = dated_fixings('USD', 2025, TODAY, ['2025-01-03', '2025-06-02'], feeds=policy)
    if bad == 'agree':
        assert answer.require() == alternative and answer.source.provider == ECB_EXR.id
        assert answer.source.fallback == (Failure.INCOMPLETE if prior == 'partial' else None)
    else:
        assert answer.value is None
        assert answer.failures[-1].reason == (Failure.CONFLICT if bad == 'value' else Failure.INCOMPLETE)


def test_later_primary_can_correct_but_an_older_mirror_cannot_undo_that_correction(monkeypatch):
    policy = choose(ECB_XML, ECB_EXR)
    day = '2025-01-03'
    first = {day: {'USD': Decimal(2)}}
    newer = {day: {'USD': Decimal('2.01')}}
    monkeypatch.setattr('portfolio_app.market.fixings._bulk_xml', lambda: first)
    monkeypatch.setattr('portfolio_app.market.fixings.ecb_exr', lambda _: first)
    lookup = lambda pin: dated_fixings('USD', 2025, TODAY, [day], feeds=policy, pin=pin)
    assert lookup(ECB_XML.id).require() == lookup(ECB_EXR.id).require() == first
    monkeypatch.setattr('portfolio_app.market.fixings._bulk_xml', lambda: newer)
    with fresh_request():
        assert lookup(ECB_XML.id).require() == newer
    assert lookup(ECB_EXR.id).failures[-1].reason == Failure.CONFLICT
    assert lookup(ECB_XML.id).require() == newer


@pytest.mark.parametrize('reverse', [True, False])
@pytest.mark.parametrize('bad', ['changed', 'missing', 'none'])
def test_effective_day_is_consistent_across_annual_lookbacks_and_archive_evictions(monkeypatch, reverse, bad):
    policy = choose(ECB_XML, ECB_EXR)
    policy.gateway.entries = 1
    old = {'2024-01-03': {'USD': Decimal(1)}, '2024-12-30': {'USD': Decimal(2)},
           '2024-12-31': {'USD': Decimal(3)}, '2025-01-02': {'USD': Decimal(4)}}
    later = old.copy()
    if bad == 'changed':
        later['2024-12-31'] = {'USD': Decimal('3.00001')}
    if bad == 'missing':
        later.pop('2024-12-31')
    monkeypatch.setattr('portfolio_app.market.fixings._bulk_xml', lambda: old)
    monkeypatch.setattr('portfolio_app.market.fixings.ecb_exr', lambda _: later)
    first, second = (2025, 2024) if reverse else (2024, 2025)
    days = {2024: ['2024-12-31'], 2025: ['2025-01-01']}
    dated_fixings('USD', first, TODAY, days[first], feeds=policy, pin=ECB_XML.id).require()
    result = dated_fixings('USD', second, TODAY, days[second], feeds=policy, pin=ECB_EXR.id)
    if bad == 'none':
        assert result.require()['2024-12-31']['USD'] == 3
    else:
        assert result.value is None
        assert result.failures[-1].reason == (Failure.INCOMPLETE if bad == 'missing' else Failure.CONFLICT)


def test_later_official_correction_of_overlap_keeps_earlier_year_protected(monkeypatch):
    policy = choose(ECB_XML, ECB_EXR)
    body = {'2024-01-03': {'USD': Decimal(1)}, '2024-12-31': {'USD': Decimal(2)}}
    monkeypatch.setattr('portfolio_app.market.fixings._bulk_xml', lambda: body.copy())
    dated_fixings('USD', 2024, TODAY, ['2024-01-03'], feeds=policy, pin=ECB_XML.id).require()
    body['2024-12-31'] = {'USD': Decimal(3)}
    with fresh_request():
        assert dated_fixings('USD', 2025, TODAY, ['2025-01-01'], feeds=policy,
                             pin=ECB_XML.id).require()['2024-12-31']['USD'] == 3
    monkeypatch.setattr('portfolio_app.market.fixings.ecb_exr',
                        lambda _: {**body, '2024-01-03': {'USD': Decimal(5)}})
    result = dated_fixings('USD', 2024, TODAY, ['2024-01-03'], feeds=policy, pin=ECB_EXR.id)
    assert result.value is None and result.failures[-1].reason == Failure.CONFLICT


@pytest.mark.parametrize('partial', [True, False])
def test_mirror_may_not_move_a_known_effective_fixing_by_inserting_an_interior_day(monkeypatch, partial):
    policy = choose(ECB_XML, ECB_EXR)
    policy.gateway.entries = 1
    primary = {'2025-01-02': {'USD': Decimal(2)}, '2025-01-06': {'USD': Decimal(3)}}
    alternative = {**primary, '2025-01-03': {'USD': Decimal(4)}, '2025-06-02': {'USD': Decimal(5)}}
    monkeypatch.setattr('portfolio_app.market.fixings._bulk_xml', lambda: primary)
    monkeypatch.setattr('portfolio_app.market.fixings.ecb_exr', lambda _: alternative)
    if not partial:
        dated_fixings('USD', 2025, TODAY, ['2025-01-03'], feeds=policy, pin=ECB_XML.id).require()
        policy.policies[Capability.FIXING, 'EUR'] = Policy((ECB_EXR,))
    answer = dated_fixings('USD', 2025, TODAY, ['2025-01-03', '2025-06-02'], feeds=policy)
    assert answer.value is None and answer.failures[-1].reason == Failure.CONFLICT


@pytest.mark.parametrize('bad', ['inserted', 'changed', 'regressed', 'missing', 'incomplete', 'agree'])
@pytest.mark.parametrize('batch', [True, False])
def test_tax_selection_after_restart_checks_saved_dates_before_using_a_mirror(monkeypatch, tmp_path, bad, batch):
    from portfolio_app.market import fixings
    from portfolio_app.market.contracts import DailyBars

    # New Year's Day uses the prior TARGET close. A newly inserted
    # holiday rate would revise the saved seven-day lookback.
    prices = frame([('2025-01-01', 100, 0, 0), ('2025-12-31', 300, 0, 0)])
    reader = SimpleNamespace(daily=lambda _: DailyBars(prices, 'USD'))
    monkeypatch.setattr('portfolio_app.taxes.tax_evidence.current_market', lambda *_: reader)
    first = {'2024-12-31': {'USD': Decimal(2)}, '2025-12-31': {'USD': Decimal(3)}}
    wires = []
    args = (tmp_path, 2025, 'invented', 'SYN')
    jobs = Jobs()

    def update(*sources):
        policy = choose(*sources)
        monkeypatch.setattr(fixings, 'public_feeds', lambda: policy)
        download = market_download_batch() if batch else download_market
        assert request_market(*args, force=True, jobs=jobs, download=download)
        jobs.run()
        return read_market(*args)

    monkeypatch.setattr(fixings, '_bulk_xml', lambda: first)
    previous = update(ECB_XML)
    assert Decimal(previous['start_price']) == 50 and Decimal(previous['end_price']) == 100
    changed = dict(first)
    if bad == 'inserted':
        changed['2025-01-01'] = {'USD': Decimal(4)}
    elif bad == 'changed':
        changed['2025-12-31'] = {'USD': Decimal('3.00000000000000001')}
    elif bad == 'regressed':
        changed['2025-12-30'] = changed.pop('2025-12-31')
    elif bad == 'missing':
        del changed['2024-12-31']
        changed['2025-01-01'] = {'USD': Decimal(4)}
    elif bad == 'incomplete':
        changed['2025-01-01'] = {'USD': Decimal(4)}
        del changed['2025-12-31']

    def unavailable():
        wires.append('primary')
        raise Unavailable(Failure.MISSING)

    monkeypatch.setattr(fixings, '_bulk_xml', unavailable)
    monkeypatch.setattr(fixings, 'ecb_exr', lambda _: wires.append('second') or changed)
    monkeypatch.setattr(fixings, 'bundesbank', lambda *_: wires.append('third') or first)
    outcome = update(ECB_XML, ECB_EXR, BUNDESBANK)
    assert Decimal(outcome['start_price']) == 50 and outcome['fixings'] == previous['fixings']
    assert wires == ['primary', 'second'] + ([] if bad == 'agree' else ['third'])
    if bad == 'changed':
        # A conflicting official value on a valid date is material, even
        # when only its last decimal differs and the mirror repeats the old one.
        assert outcome['error'] and outcome['fixing_source'] == previous['fixing_source']
    else:
        assert 'error' not in outcome
        assert outcome['fixing_source']['provider'] == (ECB_EXR if bad == 'agree' else BUNDESBANK).id


@pytest.mark.parametrize('through,provider,accepted', [
    ('2025-01-02', ECB_EXR, True), ('2025-12-31', ECB_XML, True), ('2025-12-31', ECB_EXR, False),
])
def test_final_guard_distinguishes_new_trailing_release_from_filling_an_old_gap(
        tmp_path, through, provider, accepted):
    from dataclasses import asdict
    from portfolio_app.market.acquisition import Coverage, Provenance
    from portfolio_app.taxes.tax_evidence import market_from_frame

    args = tmp_path, 2025, 'invented', 'SYN'
    prices = frame([('2025-01-03', 100, 0, 0), ('2025-12-31', 300, 0, 0)])
    jobs = Jobs()

    def publish(route, observed, last, hour):
        rates = {observed: {'USD': Decimal(2 if hour == 11 else 4)}}
        end = '2025-01-03' if last == '2025-01-02' else '2025-12-31'
        if end == '2025-12-31':
            rates[end] = {'USD': Decimal(3)}
        data = market_from_frame(prices.loc[:end], 'USD', 2025, date.today().isoformat(), rates)
        data.update(ticker='SYN', fetched_on=date.today().isoformat(),
                    fixing_source=asdict(Provenance(route.id, route.origin, 'ECB daily reference, foreign units per EUR',
                        f'2026-01-03T{hour}:00:00Z', Coverage(currency='USD', last=last))),
                    fixings={event: dict(effective=(observed if event == '2025-01-03' else event),
                                        units_per_eur=str(rates[observed]['USD']) if event == '2025-01-03' else '3')
                             for event in {'2025-01-03', end}})
        assert request_market(*args, jobs=jobs, force=True, download=lambda *_: data)
        jobs.run()
        return read_market(*args)

    old = publish(ECB_XML, '2025-01-02', through, 11)
    assert Decimal(old['start_price']) == 50
    new = publish(provider, '2025-01-03', '2025-12-31', 12)
    assert ('error' not in new) == accepted
    assert Decimal(new['start_price']) == (25 if accepted else 50)


def test_prior_filing_choices_are_local_to_each_selection(monkeypatch):
    from portfolio_app.market.acquisition import Coverage, Provenance
    from portfolio_app.market.fixings import SavedFixings

    calls = []
    delivery = {'2025-01-02': {'USD': Decimal(2)}}
    monkeypatch.setattr('portfolio_app.market.fixings.ecb_exr', lambda _: calls.append(1) or delivery)
    policy = choose(ECB_EXR)
    source = Provenance(ECB_XML.id, 'ECB', 'units per EUR', '2025-01-03T11:00:00Z',
                        Coverage(currency='USD', last='2025-01-02'))

    def select(known):
        prior = SavedFixings(source, (('2025-01-02', '2025-01-02', Decimal(known)),))
        return dated_fixings('USD', 2025, TODAY, ['2025-01-02'], feeds=policy, saved=prior)

    assert select(3).value is None
    assert select(2).require() == delivery
    assert select(3).value is None
    assert calls == [1]


@pytest.mark.parametrize(('event', 'effective', 'bad', 'reason'), [
    ('2025-12-26', '2025-12-24', '2025-12-26', Failure.CONFLICT),
    ('2025-04-21', '2025-04-17', '2025-04-18', Failure.CONFLICT),
    ('2025-05-01', '2025-04-30', '2025-05-01', Failure.CONFLICT),
    ('2025-12-31', '2025-12-31', '2025-12-30', Failure.INCOMPLETE),
    ('2025-03-30', '2025-03-28', '2025-03-27', Failure.INCOMPLETE),
])
def test_cold_alternate_cannot_move_a_conversion_onto_a_holiday_or_lose_the_due_date(
        monkeypatch, event, effective, bad, reason):
    from portfolio_app.market import fixings
    from portfolio_app.taxes.tax_evidence import to_eur

    correct = {effective: {'USD': Decimal(2)}}
    missing = {bad: {'USD': Decimal(4)}}
    if bad > effective:
        missing.update(correct)
    monkeypatch.setattr(fixings, '_bulk_xml', lambda: {})
    monkeypatch.setattr(fixings, 'ecb_exr', lambda _: missing)
    monkeypatch.setattr(fixings, 'bundesbank', lambda *_: correct)
    result = dated_fixings('USD', 2025, TODAY, [event], feeds=choose(ECB_XML, ECB_EXR, BUNDESBANK))
    assert to_eur(Decimal(100), 'USD', event, result.require()) == 50
    assert result.source.provider == BUNDESBANK.id and result.failures[-1].reason == reason
    assert result.source.coverage.last == effective


@pytest.mark.parametrize('day,utc_hour', [('2025-12-31', 15), ('2025-07-08', 14)])
@pytest.mark.parametrize('batch', [True, False])
def test_pending_release_can_advance_without_reloading_unrelated_history(monkeypatch, day, utc_hour, batch):
    from datetime import datetime, timedelta, timezone
    from portfolio_app.market import fixings

    event = date.fromisoformat(day)
    prior = (event - timedelta(days=1)).isoformat()
    clock = [datetime.fromisoformat(day).replace(hour=utc_hour - 1, minute=59, tzinfo=timezone.utc)]
    policy = Feeds(Gateway(now=lambda: clock[0]), {(Capability.FIXING, 'EUR'): Policy((ECB_EXR,))})
    monkeypatch.setattr(fixings, 'public_feeds', lambda: policy)
    feeds = FixingBatch() if batch else policy
    calls = []

    def delivery(_):
        calls.append(1)
        values = {prior: {'USD': Decimal(2)}, '2024-12-30': {'USD': Decimal(2)}}
        if len(calls) > 1:
            values[day] = {'USD': Decimal(4)}
        return values

    monkeypatch.setattr(fixings, 'ecb_exr', delivery)
    assert dated_fixings('USD', 2024, event, ['2024-12-30'], feeds=feeds).source.coverage.last == '2024-12-30'
    assert dated_fixings('USD', 2025, event, [day], feeds=feeds).source.coverage.last == prior
    assert len(calls) == 1
    clock[0] += timedelta(minutes=31)
    assert dated_fixings('USD', 2024, event, ['2024-12-30'], feeds=feeds).cached
    assert dated_fixings('USD', 2025, event, [day], feeds=feeds).source.coverage.last == day
    assert dated_fixings('USD', 2025, event, [day], feeds=feeds).cached
    assert len(calls) == 2


def test_legacy_authority_lookback_is_labelled_and_does_not_authorize_an_incomplete_mirror(monkeypatch):
    from portfolio_app.market import fixings

    data = {'2025-01-02': {'USD': Decimal(2)}}
    monkeypatch.setattr(fixings, '_bulk_xml', lambda: data)
    monkeypatch.setattr(fixings, 'ecb_exr', lambda _: data)
    registry = choose(ECB_XML, ECB_EXR)
    primary = dated_fixings('USD', 2025, TODAY, ['2025-01-03'], feeds=registry, pin=ECB_XML.id)
    assert primary.require() == data and primary.source.coverage.complete is False
    mirror = dated_fixings('USD', 2025, TODAY, ['2025-01-03'], feeds=registry, pin=ECB_EXR.id)
    assert mirror.value is None and mirror.failures[-1].reason == Failure.INCOMPLETE


@pytest.mark.parametrize('conflicting', [True, False])
def test_qualified_alternative_can_complete_a_delayed_xml_release(monkeypatch, conflicting):
    from portfolio_app.market import fixings

    original = {'2025-12-30': {'USD': Decimal(2)}}
    current = {'2025-12-30': {'USD': Decimal(3 if conflicting else 2)}, '2025-12-31': {'USD': Decimal(4)}}
    monkeypatch.setattr(fixings, '_bulk_xml', lambda: original)
    monkeypatch.setattr(fixings, 'ecb_exr', lambda _: current)
    result = dated_fixings('USD', 2025, TODAY, ['2025-12-31'], feeds=choose(ECB_XML, ECB_EXR))
    if conflicting:
        assert result.value is None and result.failures[-1].reason == Failure.CONFLICT
    else:
        assert result.require() == current and result.source.provider == ECB_EXR.id
        assert result.source.coverage.complete and result.source.fallback == Failure.INCOMPLETE


@pytest.mark.parametrize('restart', [True, False])
@pytest.mark.parametrize('same', [True, False])
def test_partial_authority_limits_backup_after_lost_coverage(monkeypatch, restart, same):
    from datetime import datetime, timedelta
    from portfolio_app.market import fixings

    days = ('2025-01-02', '2025-01-03')
    today = date.fromisoformat(days[1])
    complete = {day: {'USD': Decimal(2)} for day in days}
    part = {days[0]: {'USD': Decimal(2 if same else 3)}}
    now = [datetime.fromisoformat('2025-01-03T15:02:00Z')]
    policies = {(Capability.FIXING, 'EUR'): Policy((ECB_XML, ECB_EXR))}
    registry = Feeds(Gateway(now=lambda: now[0]), policies)
    monkeypatch.setattr(fixings, '_bulk_xml', lambda: complete)
    accepted = dated_fixings('USD', 2025, today, days, feeds=registry)
    assert accepted.require() == complete
    saved = None
    if restart:
        saved = fixings.SavedFixings(accepted.source, tuple((d, d, Decimal(2)) for d in days))
        registry = Feeds(Gateway(now=lambda: now[0]), policies)
    now[0] += timedelta(minutes=1)
    monkeypatch.setattr(fixings, '_bulk_xml', lambda: part)
    monkeypatch.setattr(fixings, 'ecb_exr', lambda _: complete)
    with fresh_request():
        result = dated_fixings('USD', 2025, today, days, feeds=registry, saved=saved)
    if same:
        assert result.require() == complete and result.source.provider == ECB_EXR.id
    else:
        assert result.value is None and result.failures[-1].reason == Failure.CONFLICT
    assert result.failures[0].reason == Failure.INCOMPLETE
    # The unaccepted partial is local to this selection, never global evidence.
    recovered = dated_fixings('USD', 2025, today, days, feeds=registry, pin=ECB_EXR.id)
    assert recovered.require() == complete


@pytest.mark.parametrize('restart', [True, False])
def test_official_fixing_disagreement_cannot_be_hidden_by_a_matching_old_mirror(monkeypatch, restart):
    from portfolio_app.market import fixings

    stamp = '2025-01-02'
    original = {stamp: {'USD': Decimal(2)}}
    revised = {stamp: {'USD': Decimal(4)}}
    registry = choose(ECB_XML, ECB_EXR, BUNDESBANK)
    saved = None

    def lookup():
        return dated_fixings('USD', 2025, TODAY, [stamp], feeds=registry, saved=saved)

    monkeypatch.setattr(fixings, '_bulk_xml', lambda: original)
    first = lookup()
    assert first.require() == original
    if restart:
        saved = fixings.SavedFixings(first.source, ((stamp, stamp, Decimal(2)),))
        registry = choose(ECB_XML, ECB_EXR, BUNDESBANK)
    monkeypatch.setattr(fixings, '_bulk_xml', lambda: {})
    monkeypatch.setattr(fixings, 'ecb_exr', lambda _: revised)
    monkeypatch.setattr(fixings, 'bundesbank', lambda *_: original)
    with fresh_request():
        result = lookup()
    assert result.value is None and result.failures[-1].reason == Failure.CONFLICT
    # A later consistent release can still serve the same request.
    monkeypatch.setattr(fixings, 'ecb_exr', lambda _: original)
    with fresh_request():
        assert lookup().require() == original


@pytest.mark.parametrize('route', [ECB_XML, ECB_EXR])
@pytest.mark.parametrize('day', ['2025-01-03', '2025-07-08'])
def test_publication_cannot_predate_the_frankfurt_consultation(monkeypatch, route, day):
    from datetime import datetime, time
    from portfolio_app.market import fixings
    from portfolio_app.market.target_calendar import FRANKFURT

    today = date.fromisoformat(day)
    publication = {day: {'USD': Decimal('1.01')}}
    now = [datetime.combine(today, time(2), FRANKFURT)]
    registry = Feeds(Gateway(now=lambda: now[0]), {(Capability.FIXING, 'EUR'): Policy((route,))})
    monkeypatch.setattr(fixings, '_bulk_xml', lambda: publication)
    monkeypatch.setattr(fixings, 'ecb_exr', lambda _: publication)
    early = dated_fixings('USD', 2025, today, [day], feeds=registry)
    assert early.value is None and early.failures[-1].reason == Failure.CONFLICT
    now[0] = datetime.combine(today, time(16, 20), FRANKFURT)
    assert dated_fixings('USD', 2025, today, [day], feeds=registry).require() == publication


def test_cached_early_xml_does_not_become_valid_after_consultation(monkeypatch):
    from datetime import datetime
    from portfolio_app.market import fixings

    today = date(2025, 1, 3)
    now = [datetime.fromisoformat('2025-01-03T13:09:59Z')]
    registry = Feeds(Gateway(now=lambda: now[0]), {(Capability.FIXING, 'EUR'): Policy((ECB_XML,))})
    publication = {str(today): {'USD': Decimal(2)}}
    monkeypatch.setattr(fixings, '_bulk_xml', lambda: publication)
    for _ in range(2):
        attempt = dated_fixings('USD', 2025, today, [str(today)], feeds=registry)
        assert attempt.value is None and attempt.failures[-1].reason == Failure.CONFLICT
        now[0] = datetime.fromisoformat('2025-01-03T13:10:01Z')
    with fresh_request():
        assert dated_fixings('USD', 2025, today, [str(today)], feeds=registry).require() == publication


@pytest.mark.parametrize('received,accepted', [
    ('2026-01-05', False), ('2026-01-06', True),
])
def test_early_positive_observation_on_partial_mirror_prevents_a_later_rollback(monkeypatch, received, accepted):
    from datetime import datetime
    from portfolio_app.market import fixings

    # After the usual concertation, before the scheduled deadline on Jan 6.
    now = datetime.fromisoformat('2026-01-06T15:10:00+01:00')
    first = '2026-01-02'
    last = '2026-01-06'
    missing_start = {last: {'USD': Decimal(3)}}
    later = {first: {'USD': Decimal(2)}, received: {'USD': Decimal(3)}}
    policy = Feeds(Gateway(now=lambda: now), {(Capability.FIXING, 'EUR'): Policy((ECB_XML, ECB_EXR, BUNDESBANK))})
    monkeypatch.setattr(fixings, '_bulk_xml', lambda: {})
    monkeypatch.setattr(fixings, 'ecb_exr', lambda _: missing_start)
    monkeypatch.setattr(fixings, 'bundesbank', lambda *_: later)
    answer = dated_fixings('USD', 2026, now.date(), [first, last], feeds=policy)
    if accepted:
        assert answer.require() == later
    else:
        assert answer.value is None and answer.failures[-1].reason == Failure.INCOMPLETE


def test_partial_mirror_does_not_veto_a_later_publication_in_the_same_window(monkeypatch):
    from portfolio_app.market import fixings

    start, prior, latest = '2025-01-02', '2025-12-29', '2025-12-30'
    complete = {start: {'USD': Decimal(2)}, latest: {'USD': Decimal(3)}}
    monkeypatch.setattr(fixings, '_bulk_xml', lambda: {})
    monkeypatch.setattr(fixings, 'ecb_exr', lambda _: {prior: {'USD': Decimal(4)}})
    monkeypatch.setattr(fixings, 'bundesbank', lambda *_: complete)
    assert dated_fixings('USD', 2025, TODAY, [start, latest],
                         feeds=choose(ECB_XML, ECB_EXR, BUNDESBANK)).require() == complete


@pytest.mark.parametrize('currency,day,extra', [
    ('ISK', '2018-02-01', '2018-01-31'),
    ('RUB', '2022-03-01', '2022-03-02'),
])
def test_exr_does_not_confirm_a_suspended_fixing_or_block_xml_recovery(monkeypatch, currency, day, extra):
    from portfolio_app.market import fixings

    dated = {day: {currency: Decimal('13')}}
    extended = {**dated, extra: {currency: Decimal('14')}}
    tick = 0.
    registry = Feeds(Gateway(clock=lambda: tick))
    monkeypatch.setattr(fixings, '_bulk_xml', lambda: {})
    monkeypatch.setattr(fixings, 'ecb_exr', lambda _: extended)
    query = currency, int(day[:4]), TODAY, [day]
    saved = []
    first = dated_fixings(*query, feeds=registry, compare=saved.append)
    assert first.require() == dated and first.source.provider == ECB_EXR.id
    assert first.source.coverage.first == first.source.coverage.last == day
    assert len(saved) == 1 and saved[0].source.coverage == first.source.coverage
    monkeypatch.setattr(fixings, '_bulk_xml', lambda: dated)
    tick += 3601  # Respect the empty primary's cooldown.
    for feeds in (registry, choose(ECB_XML, ECB_EXR)):
        with fresh_request():
            result = dated_fixings(*query, feeds=feeds, saved=saved[0], pin=ECB_XML.id)
        assert result.require() == dated and result.source.provider == ECB_XML.id
