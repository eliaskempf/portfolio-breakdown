from types import SimpleNamespace

import pytest

from portfolio_app.market.instruments import Instrument, InstrumentSearch, catalog_search, merge_search_results, normalize_results, parse_isin_candidates, result_groups, valid_isin


@pytest.mark.parametrize("value,expected", [
    (" us67066g1040 ", "US67066G1040"), ("DE000ENER6Y0", "DE000ENER6Y0"),
    ("IE00BMC38736", "IE00BMC38736"), ("US67066G1041", ""),
    ("-", ""), (None, ""), ("not an isin", ""),
])
def test_isin_validation(value, expected):
    assert valid_isin(value) == expected


def test_search_retains_distinct_listings_and_excludes_other_asset_types():
    results = normalize_results([
        {"symbol": " nvda ", "longname": "NVIDIA", "quoteType": "EQUITY", "exchDisp": "NASDAQ"},
        {"symbol": "NVDA", "shortname": "Duplicate", "quoteType": "EQUITY"},
        {"symbol": "NVD.DE", "shortname": "NVIDIA", "quoteType": "EQUITY"},
        {"symbol": "VVSM.DE", "quoteType": "ETF"},
        {"symbol": "BTC-USD", "quoteType": "CRYPTOCURRENCY"},
        {"symbol": "NVDA-option", "quoteType": "OPTION"},
        {"quoteType": "EQUITY"}, None,
    ])
    assert [item.ticker for item in results] == ["NVDA", "NVD.DE", "VVSM.DE", "BTC-USD"]
    assert "NASDAQ" in results[0].label


def test_search_blank_skips_network_and_isin_query_preserves_catalog_identifier(monkeypatch, tmp_path):
    calls = []

    def search(query, **kwargs):
        calls.append(query)
        assert kwargs["news_count"] == 0
        assert kwargs["timeout"] == 10
        return SimpleNamespace(quotes=[{"symbol": "ENR.DE", "shortname": "Siemens Energy", "quoteType": "EQUITY"}])

    monkeypatch.setattr("portfolio_app.market.instruments.yf.Search", search)
    provider = InstrumentSearch(tmp_path)
    assert provider.search("  ") == []
    assert calls == []
    assert provider.search("DE000ENER6Y0")[0].isin == "DE000ENER6Y0"


@pytest.mark.parametrize("reverse_symbol,expected", [("NVDA", "US67066G1040"), ("NVD.DE", "")])
def test_details_require_exact_listing_reverse_isin_match(monkeypatch, tmp_path, reverse_symbol, expected):
    ticker = SimpleNamespace(get_info=lambda: {"currency": "USD"}, get_isin=lambda: "US67066G1040")
    monkeypatch.setattr("portfolio_app.market.instruments.yf.Ticker", lambda symbol: ticker)
    monkeypatch.setattr("portfolio_app.market.instruments.lookup_isin_candidates", lambda query: ["US67066G1040"])
    provider = InstrumentSearch(tmp_path)
    monkeypatch.setattr(provider, "search", lambda query: [Instrument(reverse_symbol, "NVIDIA")])
    result = provider.details(Instrument("NVDA", "NVIDIA"))
    assert result.isin == expected
    assert result.currency == "USD"


def test_optional_metadata_failure_keeps_search_result(monkeypatch, tmp_path):
    def fail(*args):
        raise ConnectionError("offline")

    monkeypatch.setattr("portfolio_app.market.instruments.yf.Ticker", lambda symbol: SimpleNamespace(get_info=fail, get_isin=fail))
    monkeypatch.setattr("portfolio_app.market.instruments.lookup_isin_candidates", fail)
    listing = Instrument("ENR.DE", "Siemens Energy")
    assert InstrumentSearch(tmp_path).details(listing) == listing


def test_search_failure_is_not_silently_an_empty_result(monkeypatch, tmp_path):
    def fail(*args, **kwargs):
        raise ConnectionError("offline")

    monkeypatch.setattr("portfolio_app.market.instruments.yf.Search", fail)
    with pytest.raises(ConnectionError):
        InstrumentSearch(tmp_path).search("Example")


def test_isin_suggestions_ignore_bonds_invalid_identifiers_and_duplicates():
    payload = ('mmSuggestDeliver(0, new Array("Name", "Category", "Keywords"), '
               'new Array(new Array("Example", "Stocks", "NVDA|US67066G1040|NVDA"),'
               'new Array("Duplicate", "Stocks", "|US67066G1040|"),'
               'new Array("Example bond", "Bonds", "US8740391003"),'
               'new Array("Malformed", "Stocks", "invalid"),'
               'new Array("Example ETF", "ETFs", "IE00BMC38736")))')
    assert parse_isin_candidates(payload) == ["US67066G1040", "IE00BMC38736"]
    assert parse_isin_candidates("unexpected response") == []


@pytest.mark.parametrize("query", ["vaneck", "Van Eck", "semiconductors", "semiconductor", "van eck semiconductor ucits", "VVSM", "IE00BMC38736", "chips", "semi"])
def test_supported_ucits_fund_is_discoverable_by_keywords(query):
    results = catalog_search(query)
    assert any(item.ticker == "VVSM.DE" and item.isin == "IE00BMC38736" for item in results)
    groups = result_groups(results)
    fund = next(group for group in groups if group["isin"] == "IE00BMC38736")
    assert fund["ucits"]
    assert len([group for group in groups if group["isin"] == "IE00BMC38736"]) == 1


def test_exact_us_ticker_remains_distinct_from_ucits_listings():
    us = Instrument("SMH", "VanEck Semiconductor ETF", "NASDAQ", "ETF")
    results = merge_search_results("SMH", catalog_search("smh"), [us, Instrument("VVSM.DE", "Abbreviated name", "XETRA", "ETF")])
    assert results[0] == us
    fund = next(item for item in results if item.ticker == "VVSM.DE")
    assert fund.isin == "IE00BMC38736"
    assert fund.currency == "EUR"
    assert sum(item.ticker == "VVSM.DE" for item in results) == 1


def test_catalog_survives_provider_failure(monkeypatch, tmp_path):
    def fail(*args, **kwargs):
        raise ConnectionError("offline")

    monkeypatch.setattr("portfolio_app.market.instruments.yf.Search", fail)
    provider = InstrumentSearch(tmp_path)
    assert provider.search("vaneck")[0].ticker == "VVSM.DE"
    assert "unavailable" in provider.last_error


def test_punctuation_and_short_queries_do_not_match_every_listing():
    assert catalog_search("...") == []
    assert catalog_search("v") == []


@pytest.mark.parametrize("query", ["DE000EWG2LD7", "EWG2LD", "EWG2.SG", "Euwax Gold II", "Euwax Gold 2"])
def test_gold_etc_catalog_identifiers_and_alias_survive_outage(monkeypatch, tmp_path, query):
    def fail(*args, **kwargs):
        raise ConnectionError("offline")

    monkeypatch.setattr("portfolio_app.market.instruments.yf.Search", fail)
    results = InstrumentSearch(tmp_path).search(query)
    assert len(results) == 1
    listing = results[0]
    assert (listing.ticker, listing.isin, listing.currency, listing.kind) == ("EWG2.SG", "DE000EWG2LD7", "EUR", "ETC")
    assert result_groups(results)[0]["kind"] == "ETC"


def test_verified_gold_etc_overrides_provider_mutualfund_category(monkeypatch, tmp_path):
    quotes = [
        {"symbol": "EWG2.SG", "shortname": "EUWAX Gold II", "quoteType": "MUTUALFUND"},
        {"symbol": "INVENTED-FUND", "shortname": "EUWAX Gold II", "quoteType": "MUTUALFUND"},
        {"symbol": "INVENTED-OPTION", "quoteType": "OPTION"},
    ]
    monkeypatch.setattr("portfolio_app.market.instruments.yf.Search", lambda *args, **kwargs: SimpleNamespace(quotes=quotes))
    # No catalog keyword match: normalization must recognize the exact listing
    # without treating arbitrary funds or similarly named securities as gold.
    results = InstrumentSearch(tmp_path).search("precious metals")
    assert [item.ticker for item in results] == ["EWG2.SG"]
    assert results[0].kind == "ETC"


@pytest.mark.parametrize("symbol,name", [("ETH", "Ethereum"), ("BTC", "Bitcoin"), ("SOL", "Solana")])
@pytest.mark.parametrize("by_name", [False, True])
def test_crypto_search_includes_eur_when_provider_only_returns_usd(monkeypatch, tmp_path, symbol, name, by_name):
    quotes = [{"symbol": f"{symbol}-USD", "shortname": f"{name} USD", "quoteType": "CRYPTOCURRENCY"}]
    monkeypatch.setattr("portfolio_app.market.instruments.yf.Search", lambda *args, **kwargs: SimpleNamespace(quotes=quotes))
    results = InstrumentSearch(tmp_path).search(name if by_name else symbol)
    assert [item.ticker for item in results] == [f"{symbol}-EUR", f"{symbol}-USD"]
    assert all(item.kind == "CRYPTOCURRENCY" and not item.isin for item in results)
    assert [item.currency for item in results] == ["EUR", "USD"]


def test_explicit_crypto_currency_and_token_identity_are_preserved():
    assert [item.ticker for item in catalog_search("ETH-USD")] == ["ETH-USD"]
    assert catalog_search("Ethereum Classic") == []
    groups = result_groups(catalog_search("ETH"))
    assert len(groups) == 2
    assert [group["listings"][0]["currency"] for group in groups] == ["EUR", "USD"]


def test_grouping_deduplicates_tickers_without_merging_names_or_invalid_isins():
    # Invented listings with a public ISIN used only as instrument metadata.
    listings = [Instrument('SYN-A', 'Invented fund', 'Exchange A', 'ETF', 'IE00BMC38736'),
                Instrument('SYN-A', 'Duplicate', 'Exchange A', 'ETF', 'IE00BMC38736'),
                Instrument('SYN-B', 'Invented fund', 'Exchange B', 'ETF', 'IE00BMC38736'),
                Instrument('SYN-C', 'Invented fund', 'Exchange A', 'ETF', 'invalid'),
                Instrument('SYN-D', 'Invented fund', 'Exchange B', 'ETF', 'invalid')]
    groups = result_groups(listings)
    assert len(groups) == 3
    assert [item['ticker'] for item in groups[0]['listings']] == ['SYN-A', 'SYN-B']


@pytest.mark.parametrize('identifier,expected', [('US0378331005', 'US0378331005'), ('US0378331006', ''), (None, '')])
def test_details_use_valid_exact_ticker_metadata_before_optional_isin_lookup(monkeypatch, tmp_path, identifier, expected):
    monkeypatch.setattr('portfolio_app.market.instruments.yf.Ticker', lambda symbol:
        SimpleNamespace(get_info=lambda: {'currency': 'USD', 'isin': identifier}))
    queries = []
    def lookup(query):
        queries.append(query)
        return []
    monkeypatch.setattr('portfolio_app.market.instruments.lookup_isin_candidates', lookup)
    result = InstrumentSearch(tmp_path).details(Instrument('AAPL', 'Apple Inc.'))
    assert result.isin == expected
    assert result.currency == 'USD'
    assert bool(queries) == (not expected)


def test_suggested_price_source_respects_ticker_held_listing_and_reporting_currency():
    choices = catalog_search('IE00BMC38736')
    def suggested(**kwargs):
        return result_groups(list(reversed(choices)), **kwargs)[0]['suggested_ticker']

    assert suggested(selected_ticker='SMH.L', held_tickers=['SMH.MI'], currency='EUR') == 'SMH.L'
    assert suggested(query=' vvsm.de ', selected_ticker='SMH.L', currency='USD') == 'VVSM.DE'
    assert suggested(query=' smh.l ', held_tickers=['SMH.MI'], currency='EUR') == 'SMH.L'
    assert suggested(held_tickers=['smh.mi', 'SMH.MI'], currency='USD') == 'SMH.MI'
    assert suggested(held_tickers=['SMH.MI', 'SMH.L'], currency='GBP') == 'SMGB.L'
    assert suggested(currency='EUR') == 'VVSM.DE'
    assert suggested(currency='USD') == 'SMH.L'


def test_remote_stock_defaults_are_stable_across_order_and_preserve_quote_subunits():
    listings = [Instrument(ticker, 'Invented equity', isin='US67066G1040', currency=unit)
                for ticker, unit in [('SYN-GBP', 'GBp'), ('SYN-USD', 'USD'),
                                     ('SYN-EMPTY', ''), ('SYN-EUR', 'EUR'), ('ALT-EUR', 'EUR')]]
    for order in (listings, list(reversed(listings))):
        group = result_groups(order, currency='GBP')[0]
        assert group['suggested_ticker'] == 'SYN-GBP'
        assert next(row for row in group['listings'] if row['ticker'] == 'SYN-GBP')['currency'] == 'GBp'
        assert result_groups(order, currency='CHF')[0]['suggested_ticker'] == 'SYN-USD'
        assert result_groups(order, currency='EUR')[0]['suggested_ticker'] == 'ALT-EUR'


def test_isin_query_never_assigns_its_identifier_to_unverified_yahoo_hits(monkeypatch, tmp_path):
    isin, other = 'US67066G1040', 'US8740391003'
    quotes = [
        dict(symbol='SYN-NONE', shortname='Invented result', quoteType='EQUITY'),
        dict(symbol='SYN-OTHER', shortname='Invented result', quoteType='EQUITY', isin=other),
        dict(symbol='SYN-MATCH', shortname='Invented result', quoteType='EQUITY', isin=isin),
    ]
    monkeypatch.setattr('portfolio_app.market.instruments.yf.Search',
                        lambda *args, **kwargs: SimpleNamespace(quotes=quotes))
    result = InstrumentSearch(tmp_path).search(isin)
    assert [(item.ticker, item.isin) for item in result] == [
        ('NVDA', isin), ('SYN-MATCH', isin), ('SYN-NONE', '')]
    groups = result_groups(result, query=isin)
    assert [[v['ticker'] for v in group['listings']] for group in groups] == [
        ['NVDA', 'SYN-MATCH'], ['SYN-NONE']]


def test_conflicting_product_types_and_unknown_identifiers_get_separate_defaults():
    listings = [Instrument(ticker, 'Invented asset', kind=kind, isin=isin) for ticker, kind, isin in [
        ('SYN-A', 'EQUITY', 'US67066G1040'), ('SYN-B', 'ETF', 'US67066G1040'),
        ('SYN-C', 'EQUITY', ''), ('US67066G1040', 'EQUITY', '')]]
    groups = result_groups(listings)
    assert [g['suggested_ticker'] for g in groups] == [item.ticker for item in listings]
    assert all(len(g['listings']) == 1 for g in groups)
