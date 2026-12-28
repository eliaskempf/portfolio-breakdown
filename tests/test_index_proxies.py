"""Public product identities with invented positions, weights and prices."""
from dataclasses import replace
from decimal import Decimal

import pytest

from portfolio_app.derivatives.derivative_market import make_contract
from portfolio_app.derivatives.derivative_types import PriceObservation
from portfolio_app.derivatives.index_proxies import DEFAULT_PROXIES, listed_product, proxy_isins
from portfolio_app.exposure.exposure_workspace import analysis_contributions, analysis_sources
from portfolio_app.exposure.portfolio_exposure import calculate_portfolio_exposure
from portfolio_app.funds.etf_discovery import Discovery
from portfolio_app.funds.etf_refresh import discovery_candidates
from portfolio_app.funds.leverage_settings import LeverageSettings, load_leverage_settings, save_leverage_settings
from portfolio_app.portfolio.actual_portfolio import journal_positions
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.portfolio import prepare_portfolio
from portfolio_app.portfolio.positions import read_snapshot
from test_actual_portfolio import invented
from test_future_proxy_exposure import fixture


def projected(tmp_path, product='FXXP', **options):
    service, journal, _ = invented(tmp_path)
    contract = make_contract(product, '2027-03-19')
    journal = replace(journal, contracts=(contract,), positions=(replace(journal.positions[0], contract_id=contract.id),))
    valued = prepare_portfolio(read_snapshot(tmp_path/'holdings.csv').holdings, service)
    mark = PriceObservation(contract.id, '2026-01-03', Decimal('1010'))
    return journal_positions(valued, journal, service, marks={'p': mark}, **options)


@pytest.mark.parametrize('product,isin', DEFAULT_PROXIES.items())
def test_automatic_sources_are_exact_listed_products_and_resolve_offline(product, isin):
    contract = make_contract(product, '2027-03-19')
    assert listed_product(contract) == product
    assert not listed_product(replace(contract, multiplier=contract.multiplier * 2))
    assert not listed_product(replace(contract, exchange='OTHER'))
    key, source = Discovery(lambda _: pytest.fail('unexpected request')).resolve({'isin': isin})
    assert key == isin and source.replication == 'physical' and source.asset_class == 'equity'


@pytest.mark.parametrize('product,isin,multiplier', [
    ('FXXP', 'DE0002635307', 50),
    ('FMEU', 'IE00B4K48X80', 100),
])
@pytest.mark.parametrize('direction', [1, -1])
def test_unowned_fund_expands_only_market_exposure_and_preserves_residual(tmp_path, product, isin, multiplier, direction):
    valued = projected(tmp_path, product)
    assert proxy_isins(valued) == {isin}
    assert discovery_candidates(valued, [], proxy_isins={isin}) == {isin: {'isin': isin}}
    assert not valued.instrument_type.eq('etf').any()
    fund = replace(fixture()[1], isin=isin, replication='physical')
    assert not discovery_candidates(valued, [fund], proxy_isins={isin})
    valued['contracts'] *= direction
    valued['signed_notional_reporting'] *= direction
    result = calculate_portfolio_exposure(valued, [fund])
    sources = analysis_sources(valued, result)
    notional = 2 * 1010 * multiplier
    gain = 2 * (1010 - 1000) * multiplier
    assert result.net_equity == 20000 - 8 + gain
    assert result.gross_exposure == pytest.approx(notional)
    assert result.net_exposure == pytest.approx(direction * notional)
    def contributions(measure='Market exposure', expanded=(fund,)):
        return analysis_contributions(result, sources, [fund], ['p'], measure=measure, expanded_funds=expanded)
    rows = contributions()
    assert rows.value.tolist() == pytest.approx([direction * notional * weight for weight in (.4, .4, .2)])
    assert set(rows.source_channel) == {'Futures proxy'}
    assert rows.status.str.contains('residual').sum() == 1
    assert contributions(expanded=()).value.item() == pytest.approx(direction * notional)
    assert contributions('Funded value').value.item() == gain


def test_product_choices_and_unavailable_links_never_fall_back_to_another_index(tmp_path):
    product = 'FMGM'
    assert product not in DEFAULT_PROXIES
    settings = LeverageSettings(index_proxies=((product, 'IE00BJ0KDQ92'),))
    save_leverage_settings(tmp_path, settings, None)
    saved, _ = load_leverage_settings(tmp_path)
    assert saved == settings
    with pytest.raises(DataError):
        replace(settings, index_proxies=((product, 'BAD'),))
    valued = projected(tmp_path, product, index_proxies=saved.index_proxies)
    fund = replace(fixture()[1], isin='IE00BJ0KDQ92')
    assert proxy_isins(valued) == {fund.isin}
    def resolved(f):
        return calculate_portfolio_exposure(valued, [f]).exposures.method.str.startswith('ETF holdings proxy').any()
    assert resolved(fund)
    assert not resolved(replace(fund, replication='synthetic'))
    assert not resolved(replace(fund, breakdown_basis='proxy'))
    valued.loc[valued.position_id.eq('p'), 'proxy_position_id'] = 'missing'
    assert not resolved(fund)


@pytest.mark.parametrize('claim,notional,visible', [
    (0., 0., False), (10., 0., True), (float('nan'), 0., True), (0., float('nan'), True), (0., 5., True)])
def test_keep_history_and_outstanding_claims_after_closing(tmp_path, claim, notional, visible):
    valued = projected(tmp_path)
    valued.loc[valued.position_id.eq('p'), ['contracts', 'current_value_reporting', 'signed_notional_reporting']] = [0, claim, notional]
    result = calculate_portfolio_exposure(valued)
    sources = analysis_sources(valued, result)
    assert 'p' in set(valued.position_id)
    assert ('p' in set(sources.position_id)) == visible
    assert ('p' in set(result.exposures.source_position_id)) == visible
