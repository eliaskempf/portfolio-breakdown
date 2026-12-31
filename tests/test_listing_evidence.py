"""Synthetic directory failures, agreement and provider admission."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from portfolio_app.exposure.contribution_market import ContributionMarket
from portfolio_app.market import instruments, openfigi, transport
from portfolio_app.market.acquisition import Capability, Failure, Gateway, Unavailable
from portfolio_app.market.contracts import ListingDetails
from portfolio_app.market.feeds import Feeds, OPENFIGI, Policy
from portfolio_app.market.instruments import Instrument, InstrumentSearch, lookup_isin_candidates
from portfolio_app.market.service import Market, market_for, market_scope
from test_market_alternatives import LISTING, HIT


ISIN = LISTING[0]
ALTERNATE = 'US0378331005'  # Public instrument metadata, deliberately unrelated to SYN.
ITEM = Instrument('SYN', 'Synthetic')
SUGGEST = f'new Array("Synthetic", "Stocks", "SYN|{ISIN}")'.encode()


@pytest.mark.parametrize('first', ['', 'OTHER', 'SYN'])
def test_identifier_hints_share_a_query_and_filter_per_consumer(monkeypatch, tmp_path, first):
    requests = []
    def serve(request, **options):
        requests.append(request)
        assert options['hosts'] == {'markets.businessinsider.com'}
        assert options['timeout'] <= 10
        return BytesIO(SUGGEST + f'new Array("Other", "Funds", "SYN|{ALTERNATE}")'.encode())

    monkeypatch.setattr(transport, '_open', serve)
    for folder in ('first', 'second'):
        with market_scope(tmp_path / folder):
            expected = {'': [ISIN, ALTERNATE], 'OTHER': [], 'SYN': [ISIN]}
            assert lookup_isin_candidates('SYN', exact_stock_symbol=first) == expected[first]
            lookup_isin_candidates('SYN').clear()
            assert lookup_isin_candidates('SYN') == [ISIN, ALTERNATE]
            assert lookup_isin_candidates('SYN', exact_stock_symbol='syn') == [ISIN]
            assert lookup_isin_candidates('SYN', exact_stock_symbol='OTHER') == []
            assert lookup_isin_candidates(' ' * 2) == lookup_isin_candidates('X' * 161) == []
    assert len(requests) == 2


@pytest.mark.parametrize('failure', ['empty', 'error'])
def test_directory_cooldown_shared_by_projections_and_kept_local_to_the_query(monkeypatch, tmp_path, failure):
    sent = []

    def serve(url, **options):
        sent.append(url)
        if failure == 'error':
            raise Unavailable(Failure.MISSING)
        return b'no valid rows'

    monkeypatch.setattr(instruments, 'get_bytes', serve)
    with market_scope(tmp_path):
        assert lookup_isin_candidates('SYN', exact_stock_symbol='SYN') == []
        assert lookup_isin_candidates('SYN') == []
        assert len(sent) == 1
        assert lookup_isin_candidates('OTHER') == []
        assert len(sent) == 2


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
    monkeypatch.setattr(search.market, 'search', lambda query, limit: [reverse])
    assert search.details(ITEM).isin == ''


def test_conflicting_currency_cannot_attach_suggested_identifier(monkeypatch, tmp_path):
    search = InstrumentSearch(tmp_path, market=Market(adapters={}))
    monkeypatch.setattr(search.market, 'details', lambda ticker: ListingDetails('GBP', ISIN))
    listing = Instrument('SYN', 'Synthetic', currency='EUR')
    assert search.details(listing) == listing


@pytest.mark.parametrize('reply', ['outage', 'unrelated', 'different currency', 'different ISIN', 'mixed', 'verified'])
def test_reverse_confirmation_never_uses_a_local_hit_in_place_of_provider_evidence(monkeypatch, tmp_path, reply):
    local = Instrument('SYN', 'Synthetic', currency='USD', isin=ISIN)
    monkeypatch.setattr(instruments, 'CATALOG', (local,))
    monkeypatch.setattr(instruments, 'lookup_isin_candidates', lambda query: [ISIN])
    opposite = Instrument('SYN', 'Synthetic', currency='GBP', isin=ISIN)
    unrelated = Instrument('SYN.DE', 'Synthetic alternative', currency='USD', isin=ISIN)

    def search(query, limit):
        assert query == ISIN and limit == 20
        if reply == 'outage':
            raise OSError('Synthetic outage')
        return {
            'unrelated': [unrelated],
            'different currency': [opposite, unrelated],
            'different ISIN': [Instrument('SYN', 'Synthetic', currency='USD', isin=ALTERNATE)],
            'mixed': [local, opposite],
            'verified': [local, unrelated],
        }[reply]

    market = SimpleNamespace(details=lambda _: ListingDetails('USD'), search=search)
    directory = InstrumentSearch(tmp_path, market=market)
    assert local in directory.search(ISIN)  # Still available for an explicit catalogue choice.
    result = directory.details(ITEM)
    assert result.currency == 'USD' and result.isin == (ISIN if reply == 'verified' else '')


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
def test_optional_personal_header_does_not_enable_mapping_or_enter_cache(tmp_path, monkeypatch, key):
    path = tmp_path / 'invented-local-only'
    environment = {'PORTFOLIO_OPENFIGI_KEY_FILE': str(path)} if key else {}
    monkeypatch.setattr(openfigi, 'os', SimpleNamespace(environ=environment))
    requests = []
    def serve(request, **options):
        requests.append(request)
        assert request.full_url == 'https://api.openfigi.com/v3/mapping'
        assert not options['hosts']  # Never follow a redirect with credentials.
        assert request.get_header('X-openfigi-apikey') == (key or None)
        assert len(json.loads(request.data)) == 2
        return BytesIO(json.dumps([HIT, HIT]).encode())

    monkeypatch.setattr(transport, '_open', serve)
    registry = Feeds(Gateway())
    def match():
        return openfigi.listing_evidence(*LISTING, security_type='Common Stock', registry=registry)
    assert match().failures[0].reason == Failure.UNSUPPORTED and not requests
    if key:
        path.write_bytes(key.encode()+b'\r\n')
    registry.policies[Capability.IDENTIFIERS, 'verify'] = Policy((OPENFIGI,))
    assert match().require() is True and match().cached
    assert len(requests) == 1 and 'invented-placeholder' not in repr(registry.gateway._cache)
    assert str(path) not in repr(registry.gateway._cache)
    assert 'invented-placeholder' not in environment.values()


@pytest.mark.parametrize('content', [b'invalid\nvalue', b'a\0b', b' ', b'', b'A'*257, b'a\n\n', None])
def test_disallowed_key_stops_before_transport(tmp_path, monkeypatch, content):
    path = tmp_path / 'unavailable-local-file'
    if content is not None:
        path.write_bytes(content)
    monkeypatch.setenv('PORTFOLIO_OPENFIGI_KEY_FILE', str(path))
    monkeypatch.setattr(transport, '_open', lambda *a, **k: pytest.fail('unexpected transport'))
    registry = Feeds(Gateway(), {(Capability.IDENTIFIERS, 'verify'): Policy((OPENFIGI,))})
    result = openfigi.listing_evidence(*LISTING, security_type='Common Stock', registry=registry)
    assert result.failures[-1].reason == Failure.UNSUPPORTED
    assert str(path) not in repr(result)


def test_relative_key_file_and_other_service_rejected_before_opening(monkeypatch):
    monkeypatch.setenv('PORTFOLIO_OPENFIGI_KEY_FILE', 'relative')
    with pytest.raises(Unavailable, match='unsupported'):
        openfigi._personal_key()
    monkeypatch.setattr(openfigi, '_personal_key', lambda: pytest.fail('unexpected credential read'))
    with pytest.raises(Unavailable, match='unsupported'):
        openfigi._post('https://api.openfigi.com/v3/unknown', [])
