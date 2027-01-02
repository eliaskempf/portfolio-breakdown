"""Issuer field conflicts in invented lists and HTML, independent of record order."""
from copy import deepcopy
import json

import pytest

from portfolio_app.funds.etf_discovery import Discovery, source_from_url
from portfolio_app.funds.etf_sources import install_snapshot, refresh_snapshot
from portfolio_app.funds.providers import vanguard
from portfolio_app.portfolio.holdings import DataError
from test_etf_discovery import PRODUCT, invented_isin, metadata, point
from test_etf_providers import FUND, SS_URL, VG_URL, StateStreetProvider, VanguardProvider, encoded, vg_profile
from test_etf_sources import dws_export


OTHER = invented_isin(909)
DWS_URL = f'https://etf.dws.com/en-gb/{FUND}-invented/'


@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize(('key', 'other'), [('ISIN', OTHER), ('WKN Code', '000909')])
def test_vanguard_conflicting_selected_identifiers_in_either_order(key, other, reverse):
    issuer = VanguardProvider()
    fields = issuer.profile['identifiers']
    fields.insert(0, dict(altId=key, altIdValue=other))
    if reverse:
        fields.reverse()
    with pytest.raises(DataError, match='Conflicting'):
        source_from_url(VG_URL, issuer, expected_isin=FUND)
    with pytest.raises(DataError, match='Conflicting'):
        Discovery(issuer).resolve({'isin': FUND})
    with pytest.raises(DataError, match='Conflicting'):
        Discovery(issuer, identity_lookup=lambda _: [FUND]).resolve({'wkn': '000901'})


def test_vanguard_catalogue_checks_only_the_requested_product_and_keeps_multiple_listings():
    issuer = VanguardProvider()
    issuer.profile['identifiers'] *= 2
    issuer.profile['listings'].append(dict(identifiers=[dict(altId='TIDM', altIdValue='SYNTHETIC')]))

    def fetch(url, **options):
        body = issuer(url, **options)
        if url == vanguard.API_URL and sum(u == url for u, _ in issuer.calls) == 1:
            doc = json.loads(body)
            unrelated = dict(vg_profile(), portId='1234', identifiers=[
                dict(altId='ISIN', altIdValue=OTHER), dict(altId='ISIN', altIdValue=invented_isin(910))])
            doc['data']['funds'].append(dict(profile=unrelated))
            return encoded(doc)
        return body

    _, source = Discovery(fetch).resolve({'isin': FUND})
    assert source.wkn == '000901' and source.tickers == ('INVENTED.DE', 'SYNTHETIC.L')


@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize(('key', 'value'), [
    ('isin', OTHER), ('wkn', '000909'), ('assetClass', 'Equity'), ('productStructure', 'Synthetic'),
])
def test_ishares_nested_product_facts_require_agreement(key, value, reverse):
    doc = json.loads(metadata(FUND))
    facts = doc['componentsByNameMap']['keyFundFacts']
    facts['wkn'] = point('000901', name='wkn')
    fields = [facts, {'other': point(value, name=key)}]
    doc['componentsByNameMap']['keyFundFacts'] = fields[::-1] if reverse else fields
    with pytest.raises(DataError, match='Conflicting'):
        source_from_url(PRODUCT, lambda _: encoded(doc), expected_isin=FUND)


def test_ishares_identical_facts_and_unrelated_display_fields_are_allowed():
    doc = json.loads(metadata(FUND))
    facts = doc['componentsByNameMap']['keyFundFacts']
    facts['other'] = [point(FUND, name='isin'), point('A', name='label'), point('B', name='label')]
    assert source_from_url(PRODUCT, lambda _: encoded(doc), expected_isin=FUND)[1].asset_class == 'fixed_income'


def dws_page(field, extra, reverse=False):
    facts = [dict(key='ISIN', value=FUND), dict(key='WKN', value='000901'),
             dict(key='Investment methodology', value='Direct Replication')]
    classes = [dict(key='Asset class', value=[dict(text='Equity')])]
    if field == 'Asset class':
        classes.append(dict(key=field, value=[dict(text=extra)]))
    else:
        facts.append(dict(key=field, value=extra))
    if reverse:
        classes.reverse()
        facts.reverse()
    header = dict(texts=dict(title='Invented'), tableValues=classes)
    return encoded(dict(pdpResult=dict(pageFrame=dict(productHeader=header), pageSections=dict(keyFacts=facts))))


@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize(('key', 'other'), [
    ('ISIN', OTHER), ('WKN', '000909'), ('Investment methodology', 'Swap'), ('Asset class', 'Fixed Income'),
])
def test_xtrackers_requires_consistent_selected_product_fields(key, other, reverse):
    with pytest.raises(DataError, match='Conflicting'):
        source_from_url(DWS_URL, lambda _: dws_page(key, other, reverse), expected_isin=FUND)


def test_conflicting_local_confirmation_cannot_certify_a_wkn():
    def fetch(url):
        return dws_page('WKN', '000909', reverse=True) if '/de-de/' in url else dws_page('ISIN', FUND)
    with pytest.raises(DataError, match='Conflicting'):
        Discovery(fetch).resolve({'wkn': '000901'}, product_url=DWS_URL)


@pytest.mark.parametrize('bad', ['another table', 'same key', 'same label'])
@pytest.mark.parametrize('reverse', [False, True])
def test_xtrackers_ambiguous_weight_columns_or_tables_cannot_replace_published_data(tmp_path, bad, reverse):
    doc = json.loads(dws_export())
    tables = doc['tables']
    headers = tables[0]['columns']
    headers.append(deepcopy(headers[2]))
    tables.append(dict(id='unrelated'))
    fund = install_snapshot(tmp_path, FUND, product_url=DWS_URL,
                            fetch=lambda url: encoded(doc) if url.endswith('holdings') else dws_page('Asset class', 'Equity'))
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    if bad == 'another table':
        tables.extend(json.loads(dws_export((39, 60, 1)))['tables'])
    elif bad == 'same key':
        headers.append(dict(key='column_1', value='Nominal'))
    else:
        headers.append(dict(key='unrelated_column', value='% Weight'))
    if reverse:
        headers.reverse()
        tables.reverse()
    with pytest.raises(DataError):
        refresh_snapshot(fund, fetch=lambda url: encoded(doc) if url.endswith('holdings') else dws_page('WKN', '000901'))
    assert {p: p.read_bytes() for p in tmp_path.iterdir()} == before


@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize(('name', 'value'), [('ISIN', OTHER), ('assetClass', 'Fixed Income')])
def test_state_street_conflicting_meta_tags_rejected_before_selecting_a_workbook(name, value, reverse):
    issuer = StateStreetProvider()
    original = issuer(SS_URL)
    extra = f'<meta name="{name}" content="{value}">'.encode()
    def fetch(url):
        assert url == SS_URL
        return original + extra if reverse else extra + original
    with pytest.raises(DataError, match='Conflicting'):
        source_from_url(SS_URL, fetch, expected_isin=FUND)


def test_state_street_identical_meta_and_unrelated_repeats_are_allowed():
    issuer = StateStreetProvider()
    def fetch(url):
        body = issuer(url)
        if url != SS_URL:
            return body
        return body + (f'<meta name="ISIN" content="{FUND}"><meta name="assetClass" content="Equity">'
                       '<meta name="other" content="A"><meta name="other" content="B">').encode()
    assert source_from_url(SS_URL, fetch, expected_isin=FUND)[1].asset_class == 'equity'


@pytest.mark.parametrize('reverse', [False, True])
def test_state_street_replication_method_cannot_be_chosen_by_order(reverse):
    issuer = StateStreetProvider()

    def fetch(url):
        body = issuer(url)
        if url != SS_URL:
            return body
        extra = f'<table><tr><th>Replication Method</th><td>{method}</td></tr></table>'.encode()
        return body + extra if reverse else extra + body

    method = 'Swap'
    with pytest.raises(DataError, match='Conflicting'):
        source_from_url(SS_URL, fetch, expected_isin=FUND)
    method = 'Replicated'
    assert source_from_url(SS_URL, fetch, expected_isin=FUND)[1].replication == 'physical'


@pytest.mark.parametrize('suffix', ['#holdings', '?campaign=synthetic', '?cache=1#headline'])
def test_user_link_selectors_never_reach_issuer_or_saved_snapshot(tmp_path, suffix):
    from dataclasses import replace
    from portfolio_app.funds.etf_setup import prepare_draft, save_draft

    issuer = StateStreetProvider()
    draft = prepare_draft(tmp_path, {'isin': FUND}, product_url=SS_URL+suffix, fetch=issuer)
    assert draft.fund.source == draft.source.product_url == SS_URL
    saved = save_draft(tmp_path, draft)
    assert saved.product_url == SS_URL
    before = saved.manifest_path.read_text()
    assert suffix not in before
    legacy = replace(saved, product_url=SS_URL+suffix)
    updated = refresh_snapshot(legacy, fetch=issuer)
    assert updated.product_url == SS_URL and legacy.product_url.endswith(suffix)
    assert SS_URL in issuer.calls
    assert all(suffix not in url for url in issuer.calls)


@pytest.mark.parametrize('url', [PRODUCT, DWS_URL, VG_URL, SS_URL])
def test_supported_pages_keep_public_path_and_only_generated_request_parameters(url):
    calls = []
    def fetch(uri, **options):
        calls.append(uri)
        if url == PRODUCT:
            return metadata(isin=FUND)
        if url == DWS_URL:
            return dws_page('ISIN', FUND)
        return provider(uri, **options)

    provider = VanguardProvider() if url == VG_URL else StateStreetProvider()
    selected = url + '?tracking=synthetic#details'
    isin, source = source_from_url(selected, fetch, expected_isin=FUND)
    assert isin == FUND and source.product_url == url
    assert calls and all('tracking' not in uri and 'details' not in uri for uri in calls)
    if url == PRODUCT:
        assert 'portfolioId=999999' in calls[0] and 'component=keyFundFacts' in calls[0]


@pytest.mark.parametrize('url', [
    SS_URL.replace('.com/', '.com:8080/'),
    SS_URL.replace('www.', '@www.'), SS_URL.replace('www.', 'example.invalid@www.'),
    SS_URL + ';session', SS_URL + '\n', SS_URL.replace('https://', 'http://'),
])
def test_unsafe_issuer_page_is_rejected_before_deriving_a_request(url):
    with pytest.raises(DataError):
        source_from_url(url, lambda *_: pytest.fail('unexpected issuer request'))
