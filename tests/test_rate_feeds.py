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
CURVE = b'Date,1 Mo,1.5 Month,3 Mo,10 Yr\n03/01/2024,N/A,1.5,2.1,3.8\n'


@pytest.fixture
def routes(monkeypatch):
    registry = feeds.Feeds(Gateway(pause=lambda _: None))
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


def test_snapshot_is_a_single_raw_fetch_excluding_current_day(routes):
    registry, wire = routes
    wire.side_effect = [ESTR + b'EST.B.EU000A2X2A25.WT,2024-03-04,99\n']
    assert rate_feeds.estr_snapshot(END) == ('2024-03-01', -.005)
    assert registry.gateway.counts() == {}
    url = urlparse(wire.call_args.args[0])
    assert url.netloc == 'data-api.ecb.europa.eu'
    assert parse_qs(url.query) == {'startPeriod': ['2024-02-26'], 'endPeriod': ['2024-03-03'], 'format': ['csvdata']}


def test_snapshot_rejects_stale_estr_and_an_empty_lookback(routes):
    _, wire = routes
    wire.side_effect = [ESTR.replace(b'2024-03-01', b'2024-02-25')]
    with pytest.raises(DataError):
        rate_feeds.estr_snapshot(END)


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


@pytest.mark.parametrize('currency,content', [
    ('EUR', ESTR.replace(b'OBS_VALUE', b'OBS_VALUE,OBS_STATUS').replace(b'-0.5', b'-0.5,P')),
    ('EUR', ESTR.replace(b'OBS_VALUE', b'OBS_VALUE,UNIT_MULT').replace(b'-0.5', b'-0.5,3')),
    ('EUR', ESTR.replace(b'03-01', b'02-31')),
    ('GBP', SONIA.replace(b'IUDSOIA', b'IUDSOIA,IUDSOIA').replace(b'1.25', b'1.25,2.5')),
    ('USD', b'{"refRates":[{"effectiveDate":"2024-03-01","type":"SOFR","percentRate":1,"percentRate":2}]}'),
])
def test_invalid_or_provisional_evidence_is_rejected(currency, content):
    with pytest.raises(DataError):
        parse_benchmark_history(currency, content)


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
    _, wire = routes
    wire.side_effect = [CURVE]
    curve = treasury_curve(2024)
    rate, label = model_rate(curve, END, date(2024, 4, 15))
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


def test_xml_loaders_require_explicit_registry_admission(routes):
    registry, wire = routes
    for policy in [(Capability.BENCHMARK, 'GBP'), (Capability.CURVE, 'USD')]:
        existing = registry.policies[policy]
        assert len(existing.active) == 1 and len(existing.candidates) == 1
        registry.policies[policy] = feeds.Policy(existing.active + existing.candidates)
    wire.side_effect = [
        b'', b'<root><series SCODE="IUDSOIA"><obs TIME="2024-03-01" OBS_VALUE="1.25"/></series></root>',
        b'', b'<feed><entry><content><properties><NEW_DATE>2024-03-01</NEW_DATE>'
        b'<BC_3MONTH>2.1</BC_3MONTH><BC_10YEAR>3.8</BC_10YEAR></properties></content></entry></feed>']
    result = rate_feeds.overnight('GBP', START, END)
    assert result.require() == {START: Decimal('1.25')}
    assert result.source.provider == 'boe-xml' and result.source.fallback == Failure.INVALID
    curve = rate_feeds.treasury(2024)
    assert curve.require()[START]['3 Mo'] == '2.1'
    assert curve.source.provider == 'treasury-xml' and curve.source.fallback == Failure.INVALID
    assert wire.call_count == 4
