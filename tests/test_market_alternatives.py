"""Offline qualification checks using invented listings and spot observations."""

from datetime import UTC, datetime, timedelta
import json

import pytest

from portfolio_app.market.metal_alternatives import goldprice_quote, metalcharts_quote
from portfolio_app.market.openfigi import verify_listing
from portfolio_app.market.prices import Quote


LISTING = ('ZZSYNTHETIC4', 'SYN', 'XZZZ', 'EUR')
FIGI = {'figi': 'BBG000000016', 'ticker': 'SYN', 'exchCode': 'ZZ'}
HIT = {'data': [FIGI]}
NOW = datetime(2026, 2, 4, 12, 0, tzinfo=UTC)


def encode(data):
    return json.dumps(data).encode()


@pytest.mark.parametrize('kind', ['Common Stock', 'Depositary Receipt', 'Mutual Fund'])
def test_openfigi_uses_one_post_with_two_venue_and_currency_constrained_jobs(kind):
    calls = []

    def post(url, jobs):
        calls.append((url, jobs))
        return encode([HIT, {'data': [dict(FIGI, securityType2=kind)]}])

    assert verify_listing(*LISTING, security_type=kind, post=post)
    assert calls == [('https://api.openfigi.com/v3/mapping', [
        {'idType': 'ID_ISIN', 'idValue': 'ZZSYNTHETIC4', 'micCode': 'XZZZ', 'currency': 'EUR'},
        {'idType': 'ID_EXCH_SYMBOL', 'idValue': 'SYN', 'micCode': 'XZZZ', 'currency': 'EUR',
         'securityType2': kind},
    ])]


@pytest.mark.parametrize('kind', [None, '', 'ETF', 'Equity', 'Certificate', 'common stock', 'Common Stock '])
def test_openfigi_requires_an_explicit_supported_type_before_transport(kind):
    with pytest.raises(ValueError):
        verify_listing(*LISTING, security_type=kind, post=lambda *_: pytest.fail('unexpected request'))


def test_openfigi_type_is_mandatory_even_if_omitted_from_the_response():
    with pytest.raises(TypeError):
        verify_listing(*LISTING, post=lambda *_: pytest.fail('unexpected request'))
    assert verify_listing(*LISTING, security_type='Common Stock', post=lambda *_: encode([HIT, HIT]))


@pytest.mark.parametrize('job', [
    {'data': []}, {'warning': 'No identifier found.'}, {'data': [FIGI, FIGI]},
    {'data': [FIGI, dict(FIGI, figi='BBG000000025')]},
    {'data': [dict(FIGI, figi='BBG000000025', compositeFIGI=FIGI['figi'])]},
    {'data': [dict(FIGI, currency='USD')]}, {'data': [dict(FIGI, micCode='XYZZ')]},
    {'data': [dict(FIGI, securityType2='Depositary Receipt')]},
    {'data': [dict(FIGI, securityType2=None)]},
    {'data': [dict(FIGI, ticker='OTHER')]}, {'data': [dict(FIGI, exchCode='ZY')]},
])
def test_unresolved_or_conflicting_listing_is_never_verified(job):
    assert not verify_listing(*LISTING, security_type='Common Stock', post=lambda *_: encode([HIT, job]))
    assert not verify_listing(*LISTING, security_type='Common Stock', post=lambda *_: encode([job, HIT]))


@pytest.mark.parametrize('reply', [
    b'bad json', encode([HIT]), encode([HIT, HIT, HIT]), encode({'data': [HIT, HIT]}),
    encode([{'data': []}, {'error': 'Temporary provider issue'}]),
    encode([{'warning': 'unexpected'}, HIT]), encode([dict(HIT, error='failed'), HIT]),
    encode([HIT, {}]), encode([HIT, {'data': [None]}]), encode([HIT, {'data': [{}]}]),
    encode([HIT, {'data': [dict(FIGI, figi='BBG000000017')]}]),
    encode([HIT, {'data': [dict(FIGI, ticker=False)]}]),
    encode([{'data': [dict(FIGI, securityType2=False)]}, HIT]),
])
def test_mapping_error_or_malformed_job_is_distinct_from_no_match(reply):
    with pytest.raises(ValueError):
        verify_listing(*LISTING, security_type='Common Stock', post=lambda *_: reply)


@pytest.mark.parametrize('index,invalid', [(0, 'ZZSYNTHETIC5'), (1, ''), (1, 'SYN.DE'), (2, ''), (3, 'GBp')])
def test_incomplete_listing_or_vendor_symbol_stops_before_transport(index, invalid):
    listing = list(LISTING)
    listing[index] = invalid
    with pytest.raises(ValueError):
        verify_listing(*listing, security_type='Common Stock', post=lambda *_: pytest.fail('unexpected request'))


def stamp(seconds):
    return (NOW - timedelta(seconds=seconds)).isoformat()


def metalcharts():
    return dict(symbol='XAU', currency='USD', unit='toz', stale=False, price=1800.5,
                timestamp='2026-02-04T12:59:30+01:00')


def delayed(symbol):
    source = dict(source=f'oracle.{symbol.lower()}_usd', unit='troy_ounce', price='1800.50',
                  is_stale=False, fetched_at=stamp(992), source_timestamp=stamp(995))
    return dict(symbol=symbol, quote_currency='USD', contract_type='spot', unit='troy_ounce',
                price='1800.50', is_stale=False, computed_at=stamp(944), sources=[source])


def test_live_preserves_quote_time_with_offset():
    def fetch(url):
        assert url == 'https://api.metalcharts.org/v1/gold'
        return encode(metalcharts())

    assert metalcharts_quote('XAU', fetch=fetch, now=NOW) == Quote(1800.5, 'USD', NOW - timedelta(seconds=30))


@pytest.mark.parametrize('change', [
    dict(stale=True), dict(stale=0), dict(unit='oz'), dict(symbol='XAG'), dict(currency='EUR'),
    dict(timestamp=stamp(-1)), dict(timestamp=stamp(121)), dict(timestamp='2026-02-04T11:59:30'),
    dict(timestamp=None), dict(price=True), dict(price=0), dict(price='NaN'), dict(price=-5),
])
def test_live_rejects_bad_identity_time_unit_or_value(change):
    with pytest.raises(ValueError):
        metalcharts_quote('XAU', fetch=lambda _: encode(metalcharts() | change), now=NOW)


@pytest.mark.parametrize('symbol', ['XAU', 'XAG', 'XPT', 'XPD'])
def test_delayed_selects_usd_spot_and_preserves_source_time(symbol):
    def fetch(url):
        assert url == 'https://api.goldprice.dev/v1/prices?include=sources'
        rows = [dict(delayed(symbol), quote_currency='EUR'), dict(delayed(symbol), contract_type='future')]
        return encode(dict(delayed_minutes=15, symbols=rows + [delayed(symbol)]))

    assert goldprice_quote(symbol, fetch=fetch, now=NOW) == Quote(1800.5, 'USD', NOW - timedelta(seconds=995))


@pytest.mark.parametrize('change', [
    dict(quote_currency='GBP'), dict(contract_type='future'), dict(unit='gram'), dict(symbol='XAG'),
    dict(is_stale=True), dict(is_stale='false'), dict(sources=[]), dict(sources=None), dict(sources=[{}]),
    dict(price='1000'), dict(price=True), dict(price='inf'), dict(computed_at=stamp(899)),
    dict(computed_at=stamp(995)), dict(computed_at=stamp(-1)),
])
def test_delayed_rejects_wrong_contract_or_conflicting_quote(change):
    data = dict(delayed_minutes=15, symbols=[delayed('XAU') | change])
    with pytest.raises(ValueError):
        goldprice_quote('XAU', fetch=lambda _: encode(data), now=NOW)


@pytest.mark.parametrize('change', [
    dict(is_stale=True), dict(unit='gram'), dict(price='NaN'), dict(source_timestamp=None),
    dict(source_timestamp=stamp(1201)), dict(source_timestamp=stamp(-1)), dict(fetched_at=stamp(999)),
    dict(fetched_at='2026-02-04T11:43:28'), dict(source=''),
])
def test_delayed_rejects_source_inconsistency_even_with_recent_computation(change):
    row = delayed('XAG')
    row['sources'][0].update(change)
    data = dict(delayed_minutes=15, symbols=[row])
    with pytest.raises(ValueError):
        goldprice_quote('XAG', fetch=lambda _: encode(data), now=NOW)


@pytest.mark.parametrize('delay,count', [(15, 2), (0, 1), ('15', 1), (None, 1)])
def test_delayed_rejects_duplicates_or_unverified_delay(delay, count):
    data = dict(delayed_minutes=delay, symbols=[delayed('XPT')] * count)
    with pytest.raises(ValueError):
        goldprice_quote('XPT', fetch=lambda _: encode(data), now=NOW)


@pytest.mark.parametrize('adapter,unsupported', [(metalcharts_quote, 'XAG'), (goldprice_quote, 'BTC')])
def test_validate_inputs_before_calling_transport(adapter, unsupported):
    def unexpected(_):
        pytest.fail('unexpected request')

    with pytest.raises(ValueError):
        adapter(unsupported, fetch=unexpected, now=NOW)
    with pytest.raises(ValueError):
        adapter('XAU', fetch=unexpected, now=NOW.replace(tzinfo=None))
    for payload in (b'{', b'null', b'[]', b' ' * 65_537):
        with pytest.raises(ValueError):
            adapter('XAU', fetch=lambda _: payload, now=NOW)


def test_transport_errors_propagate_without_an_adapter_retry():
    calls = []

    def unavailable(url, *args):
        calls.append(url)
        raise TimeoutError('Synthetic timeout')

    with pytest.raises(TimeoutError):
        verify_listing(*LISTING, security_type='Common Stock', post=unavailable)
    for adapter in (metalcharts_quote, goldprice_quote):
        with pytest.raises(TimeoutError):
            adapter('XAU', fetch=unavailable, now=NOW)
    assert len(calls) == 3
