"""Ambiguous public responses must fail before a price or FX rate is published."""
from datetime import date
from decimal import Decimal
from unittest.mock import Mock

import pytest

from portfolio_app.market import metal_prices
from portfolio_app.market.acquisition import Capability, Failure, Gateway, Unavailable
from portfolio_app.market.feeds import Feeds, GOLD_API, METALCHARTS, Policy
from portfolio_app.market.fixing_mirrors import frankfurter
from portfolio_app.market.metal_alternatives import goldprice_quote, metalcharts_quote
from portfolio_app.market.openfigi import verify_listing
from portfolio_app.market.provider_json import decode_json
from portfolio_app.portfolio.holdings import DataError
from test_market_alternatives import HIT, LISTING, NOW, delayed, encode, metalcharts


def _gold(extra):
    return ('{' + extra + '"symbol":"XAU","currency":"USD","unit":"toz","price":1500.25,'
            '"updatedAt":"' + NOW.isoformat() + '"}').encode()


@pytest.mark.parametrize('extra', [
    '"symbol":"XAG",', '"currency":"EUR",', '"unit":"gram",', '"price":1,',
    '"updatedAt":"2020-01-01T10:00:00Z",', r'"\u0070rice":1,', '"price":1500.25,',
])
def test_gold_api_ambiguous_document_fails_before_caching(monkeypatch, extra):
    get = Mock(return_value=_gold(extra))
    monkeypatch.setattr(metal_prices, 'get_bytes', get)
    feeds = Feeds(Gateway(now=lambda: NOW))
    for _ in range(2):
        with pytest.raises(Unavailable) as error:
            metal_prices.fetch_spot_quote('XAU', feeds=feeds, now=lambda: NOW)
        assert error.value.reason == Failure.INVALID
    assert not feeds.gateway._cache
    get.assert_called_once()


def test_ambiguous_primary_uses_only_an_explicitly_eligible_fallback(monkeypatch):
    get = Mock(side_effect=[_gold('"symbol":"XAG",'), encode(metalcharts())])
    monkeypatch.setattr(metal_prices, 'get_bytes', get)
    policy = {(Capability.METAL, 'XAU'): Policy((GOLD_API, METALCHARTS))}
    feeds = Feeds(Gateway(now=lambda: NOW), policy)
    quote = metal_prices.fetch_spot_quote('XAU', feeds=feeds, now=lambda: NOW)
    assert quote.price == 1800.5 and quote.source.provider == METALCHARTS.id
    assert quote.source.fallback == Failure.INVALID
    assert get.call_count == 2


def test_candidate_metals_check_nested_source_fields_and_repeated_status():
    live = encode(metalcharts()).replace(b'"stale"', b'"stale":true,"stale"')
    with pytest.raises(ValueError):
        metalcharts_quote('XAU', fetch=lambda _: live, now=NOW)
    delayed_feed = encode(dict(delayed_minutes=15, symbols=[delayed('XAU')]))
    conflicting = delayed_feed.replace(b'"source_timestamp"', b'"source_timestamp":null,"source_timestamp"')
    with pytest.raises(ValueError):
        goldprice_quote('XAU', fetch=lambda _: conflicting, now=NOW)


def test_fixing_preserves_decimal_precision_and_rejects_escaped_duplicate_keys():
    day = date(2024, 3, 1)
    raw = b'[{"base":"EUR","quote":"USD","date":"2024-03-01","rate":1.00000000000000001234}]'
    expected = {str(day): {'USD': Decimal('1.00000000000000001234')}}
    assert frankfurter('USD', day, day, lambda _: raw) == expected
    conflict = raw.replace(b'"rate"', rb'"r\u0061te":2,"rate"')
    with pytest.raises(DataError):
        frankfurter('USD', day, day, lambda _: conflict)


@pytest.mark.parametrize(('field', 'conflict'), [
    (b'"figi"', b'"figi":"BBG000000025","figi"'),
    (b'"ticker"', b'"ticker":"OTHER","ticker"'),
    (b'"data"', b'"data":[],"data"'),
])
def test_openfigi_ambiguous_evidence_cannot_confirm_a_listing(field, conflict):
    payload = encode([HIT, HIT]).replace(field, conflict, 1)
    with pytest.raises(ValueError):
        verify_listing(*LISTING, security_type='Common Stock', post=lambda *_: payload)


@pytest.mark.parametrize('bad', [b'NaN', b'Infinity', b'-Infinity', b'{', b'\xff', b'[' * 5000])
def test_invalid_json_values_are_rejected_even_in_unused_metadata(bad):
    with pytest.raises(ValueError):
        decode_json(b'{"metadata":' + bad + b'}')
