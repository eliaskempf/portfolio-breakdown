"""Synthetic issuer and Eurex responses with otherwise valid last field values."""
from datetime import date
import json
from unittest.mock import MagicMock, Mock

import pytest

from portfolio_app.derivatives import derivative_market as exchange, eurex_quotes as delayed
from portfolio_app.funds.etf_discovery import Discovery, ISHARES_CATALOG, ISHARES_GERMAN_CATALOG
from portfolio_app.funds.etf_sources import install_snapshot, refresh_snapshot
from portfolio_app.funds.providers import amundi, dws, ishares, spdr, vanguard
from portfolio_app.market.acquisition import Gateway
from portfolio_app.market.feeds import Feeds
from portfolio_app.market.provider_json import DuplicateField
from portfolio_app.portfolio.holdings import DataError
from test_derivative_market import synthetic_statistics
from test_etf_discovery import FUND as ISHARES_FUND, Provider
from test_etf_providers import FUND, VG_URL, StateStreetProvider, VanguardProvider, amundi_document
from test_etf_release_fixes import amundi_payload, bond_payload
from test_etf_sources import dws_export
from test_eurex_quotes import NOW, invented_response


def duplicate(content, key):
    token = json.dumps(key).encode() + b':'
    assert token in content
    return content.replace(token, token + b'null,' + token, 1)


@pytest.mark.parametrize('bad_url', [
    ISHARES_CATALOG, ISHARES_GERMAN_CATALOG, spdr.CATALOG, vanguard.API_URL, amundi.API_URL,
])
def test_conflicting_catalogue_stops_discovery_before_other_providers(bad_url):
    calls = []

    def fetch(url, **options):
        calls.append(url)
        if url == bad_url:
            return b'{"data": {}, "data": {}}'
        if url == vanguard.SITEMAP:
            return VanguardProvider()(url)
        raise OSError('Invented provider outage')

    identifier = {'ticker': 'SYNTHETIC.DE'} if bad_url == ISHARES_GERMAN_CATALOG else {'isin': FUND}
    discovery = Discovery(fetch, identity_lookup=lambda _: pytest.fail('Unexpected identity search'))
    with pytest.raises(DuplicateField):
        discovery.resolve(identifier)
    assert calls[-1] == bad_url


def test_unavailable_catalogue_still_allows_other_verified_issuers():
    provider = StateStreetProvider()
    isin, source = Discovery(provider).resolve({'isin': FUND})
    assert isin == FUND and source.provider == 'State Street/SPDR'


def test_conflicting_suggested_product_cannot_leave_one_apparently_unique_match():
    # The first issuer needs no catalogue. A second otherwise valid candidate
    # must never win merely because the first delivered conflicting identity.
    calls = []

    def fetch(url, **options):
        calls.append(url)
        if url == ISHARES_CATALOG:
            return b'{}'
        if url == amundi.API_URL:
            return duplicate(json.dumps(amundi_payload()).encode(), 'productId')
        pytest.fail('Discovery continued after a conflicting candidate')

    discovery = Discovery(fetch, identity_lookup=lambda _: [amundi.ISIN, FUND])
    with pytest.raises(DuplicateField):
        discovery.resolve({'wkn': '000901'})
    assert calls == [ISHARES_CATALOG, amundi.API_URL]


@pytest.mark.parametrize('part', ['metadata', 'holdings'])
def test_ishares_conflict_keeps_previous_manifest_and_weights(tmp_path, part):
    issuer = Provider()
    fund = install_snapshot(tmp_path, ISHARES_FUND, fetch=issuer)
    before = {path: path.read_bytes() for path in tmp_path.iterdir()}
    if part == 'metadata':
        issuer.facts = duplicate(issuer.facts, 'isin')
    else:
        issuer.holdings = duplicate(issuer.holdings, 'marketValue')
    with pytest.raises(ValueError, match='Duplicate'):
        refresh_snapshot(fund, fetch=issuer)
    assert before == {path: path.read_bytes() for path in tmp_path.iterdir()}


def test_partial_portfolios_still_reject_ambiguous_units_and_weights():
    with pytest.raises(DataError, match='Duplicate'):
        ishares.parse_holdings_json(duplicate(bond_payload(), 'holdingPercent'), allow_partial_bonds=True)
    with pytest.raises(DataError, match='Duplicate'):
        dws.parse_holdings(duplicate(dws_export(), 'sortValue'), allow_signed=True)
    with pytest.raises(DataError, match='Duplicate'):
        amundi.parse_holdings(duplicate(json.dumps(amundi_document()).encode(), 'weight'), expected_isin=FUND)


@pytest.mark.parametrize('german', [True, False])
def test_xtrackers_checks_product_and_wkn_confirmation(german):
    url = f'https://etf.dws.com/en-gb/{FUND}-invented/'
    facts = [{'key': 'ISIN', 'value': FUND}, {'key': 'Investment methodology', 'value': 'Direct Replication'},
             {'key': 'WKN', 'value': '000901'}]
    header = dict(texts=dict(title='Invented'), tableValues=[dict(key='Asset class', value=[dict(text='Equity')])])
    page = json.dumps(dict(pdpResult=dict(pageFrame=dict(productHeader=header), pageSections=dict(keyFacts=facts)))).encode()

    def fetch(target):
        return duplicate(page, 'pdpResult') if ('/de-de/' in target) == german else page

    with pytest.raises(DuplicateField):
        Discovery(fetch).resolve({'wkn': '000901'}, product_url=url)


def test_vanguard_checks_later_pages_before_assembling_holdings(tmp_path):
    provider = VanguardProvider()

    def fetch(url, **options):
        raw = provider(url, **options)
        if options['json_body']['variables'].get('cursor') == 'next':
            return duplicate(raw, 'marketValuePercentage')
        return raw

    with pytest.raises(DuplicateField):
        install_snapshot(tmp_path, FUND, product_url=VG_URL, fetch=fetch)
    assert len(provider.calls) == 3 and not list(tmp_path.iterdir())


def test_eurex_conflicting_business_day_cannot_select_statistics():
    html = '<script data-product="33934">{"busDate":"20010101","busDate":"20010102","productId":"33934"}</script>'
    with pytest.raises(DataError):
        exchange.statistics_request(html, exchange.CATALOG['FMWN'])


def test_eurex_conflicting_quote_configuration_stops_before_statistics_or_session():
    contract, _, _ = invented_response()
    script = json.dumps(dict(isin=exchange.CATALOG['FMWN'].product_isin, factsetHostUrl=delayed.HOST,
                             connectionToken='invented-value')).encode()
    html = '<script data-product="33934">' + duplicate(script, 'connectionToken').decode() + '</script>'
    html += '<script data-product="33934">{"busDate":"20010102","productId":"33934"}</script>'
    fetch = Mock(return_value=html)
    with pytest.raises(DataError) as error:
        delayed.fetch_quote(contract, fetch=fetch, session=pytest.fail, now=NOW)
    fetch.assert_called_once()
    assert 'invented-value' not in str(error.value)


def test_eurex_conflicting_statistics_never_enter_the_feed(monkeypatch):
    gateway = Gateway()
    get = Mock(return_value=duplicate(json.dumps(synthetic_statistics()).encode(), 'dSettle').decode())
    monkeypatch.setattr(exchange, '_get', get)
    monkeypatch.setattr(exchange, 'public_feeds', lambda: Feeds(gateway))
    for _ in range(2):
        with pytest.raises(DataError):
            exchange.fetch_settlement(exchange.make_contract('FMWN', '2001-03-16'), date(2001, 1, 2))
    assert not gateway._cache
    get.assert_called_once()


@pytest.mark.parametrize('field', ['Message', 'id_job', 'status_code', 'price'])
def test_quote_session_rejects_conflicting_authentication_envelope_or_embedded_data(monkeypatch, field):
    auth = b'{"Message":"Foundation::AuthenticationByTokenResponse"}'
    body = b'{"data":{"latest":{"price":123}}}'
    if field == 'price':
        body = duplicate(body, field)
    reply = json.dumps(dict(header=dict(id_job=1), status_code=dict(value=200), body=dict(value=body.decode()))).encode()
    if field == 'Message':
        auth = duplicate(auth, field)
    elif field != 'price':
        reply = duplicate(reply, field)
    socket = MagicMock()
    socket.__enter__.return_value.recv.side_effect = [auth, reply]
    monkeypatch.setattr(delayed, '_SingleOrigin', Mock(return_value=socket))
    session = delayed.WebsiteSession('invented-transient-value')
    with pytest.raises(DuplicateField) as error:
        with session as client:
            client.get('customer/prices/get')
    assert session.connection is None and not session.token
    assert 'invented-transient-value' not in str(error.value)
    socket.__exit__.assert_called_once()
