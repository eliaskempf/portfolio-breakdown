"""A three-candidate request budget may never imply a unique listing."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from portfolio_app.funds.etf_discovery import Discovery
from portfolio_app.market import instruments
from portfolio_app.market.acquisition import Failure, Unavailable
from portfolio_app.market.contracts import ListingDetails, SearchResults
from portfolio_app.market.instruments import Instrument, InstrumentSearch
from portfolio_app.market.service import Market
from portfolio_app.portfolio.holdings import DataError
from test_etf_discovery import invented_isin


A, B, C, D = [invented_isin(i) for i in range(941, 945)]
LISTING = Instrument('SYN.DE', 'Invented', 'Xetra', 'ETF', currency='EUR')
TICKER = {'ticker': LISTING.ticker}
WKN = {'wkn': '000999'}


def listing_search(tmp_path, monkeypatch, candidates, reverse):
    search = InstrumentSearch(tmp_path, market=Market(adapters={}))
    hints = Mock(side_effect=lambda query: candidates if query == LISTING.ticker else [A])
    monkeypatch.setattr(instruments, 'lookup_isin_candidates', hints)
    monkeypatch.setattr(search.market, 'details', lambda ticker: ListingDetails('EUR'))
    wire = Mock(side_effect=reverse)
    monkeypatch.setattr(search.market, 'search', wire)
    return search, hints, wire


@pytest.mark.parametrize('candidates', [(A, B, C, D), (D, C, A, B), (B, C, A, D)])
def test_over_budget_alias_cannot_select_an_isin_or_start_name_search(tmp_path, monkeypatch, candidates):
    def reverse(isin, limit):
        return [LISTING] if isin in (A, D) else []

    search, hints, wire = listing_search(tmp_path, monkeypatch, candidates, reverse)
    assert search.details(LISTING) == LISTING
    hints.assert_called_once_with(LISTING.ticker)
    assert not wire.called


@pytest.mark.parametrize('venue,expected', [('XETRA', A), ('London', ''), ('', A)])
def test_reverse_listing_needs_compatible_venue_within_distinct_request_limit(tmp_path, monkeypatch, venue, expected):
    def reverse(isin, limit):
        return [replace(LISTING, exchange=venue)] if isin == A else []

    search, _, wire = listing_search(tmp_path, monkeypatch, [B, B.lower(), ' ' + C, A, A], reverse)
    assert search.details(LISTING).isin == expected
    assert [call.args[0] for call in wire.call_args_list] == [B, C, A]


def test_hidden_reverse_contradiction_prevents_attributing_the_remaining_candidate(tmp_path, monkeypatch):
    def reverse(isin, limit):
        return [LISTING] if isin == A else SearchResults([], conflicts={LISTING.ticker})

    search, hints, _ = listing_search(tmp_path, monkeypatch, [A, D], reverse)
    assert search.details(LISTING) == LISTING
    hints.assert_called_once_with(LISTING.ticker)


def discovery(hints):
    d = Discovery(lambda _: b'{}', identity_lookup=lambda _: hints)
    d._catalog = d._german_catalog = {}
    return d


def confirmed(isin, *, required_ticker):
    ok = isin in (A, D)
    return isin, SimpleNamespace(provider='Invented', tickers=(LISTING.ticker,) if ok else (),
                                 wkn=WKN['wkn'] if ok else '')


@pytest.mark.parametrize('identifier', [TICKER, WKN])
@pytest.mark.parametrize('hints', [(A, B, C, D), (D, C, B, A)])
def test_issuer_confirmation_never_uses_a_truncated_set(identifier, hints):
    d = discovery(hints)
    d._resolve_source = Mock(side_effect=confirmed)
    with pytest.raises(DataError, match='No unique'):
        d._resolve_identifier(identifier)
    assert not d._resolve_source.called


def test_repeated_hints_are_counted_once_and_catalogue_suggestions_use_same_budget():
    d = discovery([B, B.lower(), ' ' + C, A])
    d._resolve_source = Mock(side_effect=confirmed)
    assert d._resolve_identifier(TICKER)[0] == A
    assert d._resolve_source.call_count == 3
    d._resolve_source.reset_mock()
    d._german_catalog = {key: {'localExchangeTicker': 'SYN', 'isin': key} for key in [A, B, C, D]}
    with pytest.raises(DataError, match='No unique'):
        d._resolve_identifier(TICKER)
    assert not d._resolve_source.called


@pytest.mark.parametrize('failure', [Unavailable(Failure.CONFLICT), DataError('unresolved'), OSError('failed')])
@pytest.mark.parametrize('hints', [(A, D), (D, A)])
def test_unresolved_issuer_verification_does_not_confirm_the_other_candidate(hints, failure):
    d = discovery(hints)

    def verify(isin, *, required_ticker):
        if isin == D:
            raise failure
        return confirmed(isin, required_ticker=required_ticker)

    d._resolve_source = verify
    with pytest.raises((Unavailable, DataError)):
        d._resolve_identifier(TICKER)
