"""Synthetic public bulletins and a private calculation using invented symbols."""
from datetime import date
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from portfolio_app.market.acquisition import Capability, Failure, Gateway, Unavailable, fresh_request
from portfolio_app.market.feeds import BUNDESBANK, ECB_EXR, ECB_XML, FRANKFURTER, Feeds, Policy
from portfolio_app.market.fixings import dated_fixings, parse_ecb
from portfolio_app.taxes import firds
from portfolio_app.taxes.tax_evidence import download_market
from test_tax_evidence import frame
from test_tax_firds import archive, Queue, DAY, ISIN

TODAY = date(2026, 1, 2)
XML = (b'<Envelope><Cube time="2025-01-02"><Cube currency="USD" rate="2"/>'
       b'<Cube currency="GBP" rate="3"/></Cube><Cube time="2025-12-30">'
       b'<Cube currency="USD" rate="4"/></Cube></Envelope>')


def choose(*providers):
    return Feeds(Gateway(), {(Capability.FIXING, 'EUR'): Policy(providers)})


@pytest.mark.parametrize('day', [
    b'', b'<Cube currency="USD" rate="2"/><Cube currency="USD" rate="2"/>',
    b'<Cube currency="US" rate="3"/>', b'<Cube currency="USD" rate="-1"/>',
    b'<Cube currency="USD" rate="NaN"/>', b'<Cube currency="EUR" rate="1"/>',
])
def test_bad_publication_is_rejected(day):
    with pytest.raises(ValueError):
        parse_ecb(b'<Cube time="2024-01-02">' + day + b'</Cube>')


def test_archive_reused_for_other_currencies_without_sharing_local_selection(monkeypatch):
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
    dates = ['2025-01-03', '2025-06-02']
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


@pytest.mark.parametrize('code,year', [('ARS', 2025), ('RUB', 2023), ('HRK', 2023),
                                       ('BGN', 2026), ('ISK', 2018), ('USD', 2017)])
def test_exr_does_not_extend_unqualified_histories(monkeypatch, code, year):
    monkeypatch.setattr('portfolio_app.market.transport._open', lambda *a, **k: pytest.fail('Unqualified'))
    result = dated_fixings(code, year, TODAY, [], feeds=choose(ECB_EXR))
    assert result.failures[0].reason == Failure.UNSUPPORTED


def test_tax_calculation_retains_prices_and_actual_fixing_dates_and_units(monkeypatch):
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
