"""Synthetic directory failures, agreement and provider admission."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from portfolio_app.exposure.contribution_market import ContributionMarket
from portfolio_app.market import instruments, openfigi, transport
from portfolio_app.market.acquisition import Capability, Failure, Gateway
from portfolio_app.market.contracts import ListingDetails
from portfolio_app.market.feeds import Feeds, OPENFIGI, Policy
from portfolio_app.market.instruments import Instrument, InstrumentSearch, lookup_isin_candidates
from portfolio_app.market.service import Market, market_for, market_scope
from test_market_alternatives import LISTING, HIT


ISIN = LISTING[0]
ALTERNATE = 'US0378331005'  # Public instrument metadata, deliberately unrelated to SYN.
ITEM = Instrument('SYN', 'Synthetic')
SUGGEST = f'new Array("Synthetic", "Stocks", "SYN|{ISIN}")'.encode()


def test_identifier_hint_is_shared_only_for_the_same_rule_and_workspace(monkeypatch, tmp_path):
    requests = []
    def serve(request, **options):
        requests.append(request)
        assert options['hosts'] == {'markets.businessinsider.com'}
        assert options['timeout'] <= 10
        return BytesIO(SUGGEST)

    monkeypatch.setattr(transport, '_open', serve)
    for folder in ('first', 'second'):
        with market_scope(tmp_path / folder):
            assert lookup_isin_candidates('SYN') == [ISIN]
            lookup_isin_candidates('SYN').clear()
            assert lookup_isin_candidates('SYN') == [ISIN]
            assert lookup_isin_candidates('SYN', exact_stock_symbol='OTHER') == []
            assert lookup_isin_candidates(' ' * 2) == lookup_isin_candidates('X' * 161) == []
    assert len(requests) == 4


def test_directory_denial_blocks_related_requests_and_keeps_optional_details(monkeypatch, tmp_path):
    calls = []
    def deny(request, **options):
        calls.append(request)
        raise HTTPError(request.full_url, 429, 'invented', {'Retry-After': '60'}, None)

    monkeypatch.setattr(transport, '_open', deny)
    market = market_for(tmp_path)
    monkeypatch.setattr(market, 'details', lambda ticker: ListingDetails())
    search = InstrumentSearch(tmp_path, market=market)
    for _ in range(2):
        assert search.details(ITEM) == ITEM
    with market_scope(tmp_path / 'different'):
        assert lookup_isin_candidates('different') == []
    assert len(calls) == 1


@pytest.mark.parametrize('reverse', [
    Instrument('SYN', 'Synthetic', kind='ETF'), Instrument('SYN', 'Synthetic', currency='USD'),
    Instrument('SYN', 'Synthetic'), Instrument('SYN.X', 'Synthetic'),
])
def test_conflicting_or_ambiguous_reverse_evidence_leaves_isin_unresolved(monkeypatch, tmp_path, reverse):
    search = InstrumentSearch(tmp_path, market=Market(adapters={}))
    monkeypatch.setattr(search.market, 'details', lambda ticker: ListingDetails('EUR'))
    monkeypatch.setattr(instruments, 'lookup_isin_candidates', lambda value: [ISIN, ALTERNATE])
    monkeypatch.setattr(search, 'search', lambda query: [reverse])
    assert search.details(ITEM).isin == ''


def test_conflicting_currency_cannot_attach_suggested_identifier(monkeypatch, tmp_path):
    search = InstrumentSearch(tmp_path, market=Market(adapters={}))
    monkeypatch.setattr(search.market, 'details', lambda ticker: ListingDetails('GBP', ISIN))
    listing = Instrument('SYN', 'Synthetic', currency='EUR')
    assert search.details(listing) == listing


@pytest.mark.parametrize('kind,profile,compatible', [
    ('EQUITY', 'etf', False), ('ETF', 'equity', False), ('CRYPTOCURRENCY', 'equity', False),
    ('ETF', 'etf', True), ('EQUITY', '', True), ('CRYPTOCURRENCY', 'crypto', True),
])
def test_listing_enrichment_requires_compatible_type(tmp_path, kind, profile, compatible):
    reader = SimpleNamespace(details=lambda _: ListingDetails('EUR', ISIN, profile))
    listing = Instrument('SYN', 'Synthetic', kind=kind)
    result = InstrumentSearch(tmp_path, market=reader).details(listing)
    if compatible:
        assert result.currency == 'EUR' and result.isin == ('' if kind == 'CRYPTOCURRENCY' else ISIN)
    else:
        assert result == listing


def test_failed_identity_refresh_preserves_mapping_but_does_not_value_constituent(tmp_path, monkeypatch):
    market = ContributionMarket(tmp_path, 'EUR')
    now = datetime.now(timezone.utc)
    market.cache.now = lambda: now - timedelta(days=2)
    name = 'verified-listing:' + ISIN
    market.cache.get(name, lambda: {'ticker': 'SYN'})
    market.cache.now = lambda: now
    monkeypatch.setattr(market, 'market', SimpleNamespace(search=lambda *args: []))
    monkeypatch.setattr(market, '_fetch', lambda *_: pytest.fail('unconfirmed listing'))
    assert market._series('isin:' + ISIN) == (None, [])
    saved, _ = market.cache.cached(name)
    assert saved.status == 'stale' and saved.data == {'ticker': 'SYN'}


@pytest.mark.parametrize('key', ['', 'invented-placeholder'])
def test_optional_personal_header_does_not_enable_mapping_or_enter_cache(monkeypatch, key):
    monkeypatch.setenv('PORTFOLIO_OPENFIGI_KEY', key)
    requests = []
    def serve(request, **options):
        requests.append(request)
        assert request.full_url == 'https://api.openfigi.com/v3/mapping'
        assert options['hosts'] == {'api.openfigi.com'}
        assert request.get_header('X-openfigi-apikey') == (key or None)
        assert len(json.loads(request.data)) == 2
        return BytesIO(json.dumps([HIT, HIT]).encode())

    monkeypatch.setattr(transport, '_open', serve)
    registry = Feeds(Gateway())
    def match():
        return openfigi.listing_evidence(*LISTING, security_type='Common Stock', registry=registry)
    assert match().failures[0].reason == Failure.UNSUPPORTED and not requests
    registry.policies[Capability.IDENTIFIERS, 'verify'] = Policy((OPENFIGI,))
    assert match().require() is True and match().cached
    assert len(requests) == 1 and 'invented-placeholder' not in repr(registry.gateway._cache)


def test_disallowed_key_stops_before_transport(monkeypatch):
    monkeypatch.setenv('PORTFOLIO_OPENFIGI_KEY', 'invalid\nvalue')
    monkeypatch.setattr(transport, '_open', lambda *a, **k: pytest.fail('unexpected transport'))
    registry = Feeds(Gateway(), {(Capability.IDENTIFIERS, 'verify'): Policy((OPENFIGI,))})
    result = openfigi.listing_evidence(*LISTING, security_type='Common Stock', registry=registry)
    assert result.failures[-1].reason == Failure.DENIED
