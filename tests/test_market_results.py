"""One interface exposes lineage without changing legacy view call shapes."""
from dataclasses import asdict, replace
from datetime import datetime
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from portfolio_app.analytics.fundamentals import FundamentalsService, MetricsReader, normalize_info
from portfolio_app.market.acquisition import Capability, Failure, Source, Unavailable, fresh_request
from portfolio_app.market.contracts import ListingDetails, OptionChain
from portfolio_app.market.instruments import Instrument
from portfolio_app.market.service import Market
from test_yahoo_info import adapter, equity


ORIGIN = Source('test', 'Synthetic issuer')
OTHER = Source('second', 'Synthetic directory')


def source_pair():
    expiry = '2026-03-20'
    option = dict(contractSymbol='SYN260320C00010000', strike=10., currency='USD', contractSize='REGULAR')
    calls = pd.DataFrame([option])
    profile = ListingDetails('USD', kind='equity')
    stats = replace(normalize_info('SYN', equity(), source='Synthetic issuer'), listing=profile)
    ready = SimpleNamespace(
        search=Mock(return_value=[Instrument('SYN', 'Invented')]), details=Mock(return_value=profile),
        fundamentals=Mock(return_value=stats), expiries=Mock(return_value=(expiry,)),
        chain=Mock(return_value=OptionChain(calls, None, {'symbol': 'SYN'}, expiry)))
    missing = SimpleNamespace(**{key: Mock(side_effect=Unavailable(Failure.MISSING)) for key in vars(ready)})
    market = Market(adapters={'test': missing, 'second': ready},
                    priorities={cap: (ORIGIN, OTHER) for cap in Capability})
    return market, missing, ready


@pytest.mark.parametrize('method,args', [
    ('search', ('syn', 10)), ('details', ('SYN',)), ('fundamentals', ('SYN',)),
    ('expiries', ('SYN',)), ('chain', ('SYN', '2026-03-20')),
])
def test_every_reader_preserves_pin_failure_and_provider_on_cached_fallback(method, args):
    market, first, second = source_pair()
    read = getattr(market, method + '_result')
    answer = read(*args)
    assert answer.value is not None and answer.source.provider == 'second'
    assert answer.source.fallback == Failure.MISSING and answer.source.origin == OTHER.origin
    assert answer.failures[0].reason == Failure.MISSING
    assert datetime.fromisoformat(answer.source.retrieved).tzinfo is not None
    if method in {'fundamentals', 'chain'}:
        assert answer.require().source == answer.source
    cached = read(*args)
    assert cached.cached and cached.source.retrieved == answer.source.retrieved
    assert read(*args, pin='test').value is None
    assert read(*args, pin='absent').failures[0].reason == Failure.UNSUPPORTED
    assert getattr(market, method)(*args) is not None
    assert getattr(first, method).call_count == getattr(second, method).call_count == 1


@pytest.mark.parametrize('before,after', [
    ('details', 'fundamentals'), ('fundamentals', 'details'), ('details', 'details'),
    ('fundamentals', 'fundamentals'),
])
@pytest.mark.parametrize('changed', [dict(currency='EUR'), dict(quoteType='ETF'),
                                     dict(isin='US0378331005'), dict(currency='GBp')])
def test_changed_listing_cannot_mix_across_capabilities_even_on_forced_refresh(before, after, changed):
    info = equity(isin='US67066G1040')
    market = Market(adapters={'yahoo': adapter(lambda symbol: info)})
    getattr(market, before)('SYN')
    info.update(changed)
    with fresh_request():
        result = getattr(market, after + '_result')('SYN')
    assert result.value is None and result.failures[-1].reason == Failure.CONFLICT
    assert market.details_result('OTHER').value is None  # The fake loader still declares SYN.


def test_shared_profile_retains_first_delivery_and_distinguishes_fund_currency(tmp_path):
    info = equity(currency='GBp', quoteType='ETF', fundCurrency='EUR', totalAssets=200.)
    market = Market(adapters={'yahoo': adapter(lambda symbol: info)})
    detail = market.details_result('SYN')
    service = FundamentalsService(MetricsReader(market), tmp_path)
    stats = service.get('SYN')
    assert stats.listing.profile_retrieved and stats.listing.profile_retrieved == detail.value.profile_retrieved
    assert stats.listing.kind == 'etf' and stats.listing.currency == 'GBp'
    assert stats.source.coverage.currency == 'GBp' and stats.metrics['fund_assets'].unit == 'EUR'
    assert stats.source.provider == 'yahoo'
    assert FundamentalsService(None, tmp_path).cached('SYN')[0] == replace(stats, status='cached')
    with fresh_request():
        info['currency'] = 'GBX'
        assert market.details('SYN').currency == 'GBX'  # Equivalent hundredths of GBP.
    info['currency'] = 'GBP'
    with fresh_request():
        assert market.details_result('SYN').failures[-1].reason == Failure.CONFLICT


def test_restart_validates_listing_identity_and_retains_previous_provenance(tmp_path):
    market, _, _ = source_pair()
    previous = FundamentalsService(MetricsReader(market), tmp_path).get('SYN')
    assert previous.source.provider == OTHER.id and previous.source.fallback == Failure.MISSING
    service = FundamentalsService(MetricsReader(Market(adapters={'yahoo': adapter(lambda _: equity(currency='EUR'))})),
                                  tmp_path)
    stale = service.get('SYN', refresh=True)
    assert stale.status == 'stale' and stale.metrics == previous.metrics and stale.source == previous.source
    assert stale.fetched_at == previous.fetched_at
    path, = tmp_path.glob('*.json')
    raw = json.loads(path.read_text())
    assert raw['data']['listing'] == asdict(previous.listing)
    raw['data']['ticker'] = 'OTHER'
    path.write_text(json.dumps(raw))
    assert service.cached('SYN')[0].status == 'unavailable'


def test_legacy_statistics_reopen_without_invented_source(tmp_path):
    service = FundamentalsService(None, tmp_path)
    entry = asdict(normalize_info('SYN', equity()))
    del entry['source'], entry['listing']
    service.cache.get('fundamentals-v1:SYN', lambda: entry)
    saved, due = service.cached('SYN')
    assert not due and saved.ticker == 'SYN' and saved.metrics['trailing_pe'].value == 11.
    assert saved.source is None and saved.listing is None


def test_sources_table_keeps_saved_issuer_facts_separate_from_delivered_statistics(monkeypatch):
    from portfolio_app.analytics.fundamentals import FundFee, apply_fund_metadata, fee_key
    from portfolio_app.interface.views.analytics import analytics_ui

    market, _, _ = source_pair()
    snapshot = market.fundamentals('SYN')
    listing = replace(snapshot.listing, kind='etf', profile_retrieved='2025-03-20T14:00:00+00:00')
    snapshot = replace(snapshot, kind='etf', listing=listing, status='stale',
                       metrics={'fund_assets': snapshot.metrics['market_cap']})
    holding = dict(instrument_type='etf', ticker='SYN', isin='')
    override = FundFee(.003, 'Manual issuer note', '2024-12-01')
    verified = apply_fund_metadata(snapshot, holding, {fee_key(holding): override})
    frames = []
    monkeypatch.setattr(analytics_ui.st, 'dataframe', lambda frame, **kw: frames.append(frame))
    monkeypatch.setattr(analytics_ui.st, 'caption', lambda message: None)
    analytics_ui.render_sources({'SYN': verified})
    market_row, manual_row = frames[0].to_dict('records')
    assert market_row['Retrieved'] == listing.profile_retrieved
    assert market_row['Delivery'] == 'Synthetic directory · second'
    assert market_row['Alternative'] == Failure.MISSING
    assert pd.isna(manual_row['Delivery']) and manual_row['Source'] == 'Manual issuer note'
    assert manual_row['Status'] == 'Saved' and manual_row['Retrieved'] == 'Dated metadata'


@pytest.mark.parametrize('missing', [('currency',), ('isin',), ('currency', 'isin')])
@pytest.mark.parametrize('method', ['details', 'fundamentals'])
def test_sparse_refresh_cannot_erase_an_existing_identity_guard(missing, method):
    info = equity(isin='US67066G1040')
    market = Market(adapters={'yahoo': adapter(lambda _: info)})
    read = getattr(market, method + '_result')
    assert read('SYN').require()
    for field in missing:
        info.pop(field)
    with fresh_request():
        result = read('SYN')
    assert result.value is None and result.failures[-1].reason in (Failure.INCOMPLETE, Failure.MISSING)


@pytest.mark.parametrize('missing', [('currency',), ('isin',), ('currency', 'isin')])
def test_statistics_identity_survives_two_cold_restarts_and_a_sparse_delivery(tmp_path, missing):
    info = equity(isin='US67066G1040')

    def service():
        market = Market(adapters={'yahoo': adapter(lambda _: info)})
        return FundamentalsService(MetricsReader(market), tmp_path)

    original = service().get('SYN')
    for field in missing:
        info.pop(field)
    info['trailingPE'] = 12.
    sparse = service().get('SYN', refresh=True)
    assert sparse.status == 'stale' and sparse.listing == original.listing
    info.update(currency='EUR', isin='DE000ENER6Y0', trailingPE=14.)
    replacement = service().get('SYN', refresh=True)
    assert replacement.status == 'stale' and replacement.metrics == original.metrics
    assert replacement.listing == original.listing and replacement.source == original.source
