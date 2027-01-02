"""Historical option identity is rechecked on exact dates and during exchange closures."""
from dataclasses import replace
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from portfolio_app.ledger.account_journal import record_options, replay
from portfolio_app.market import option_market as market
from portfolio_app.performance.history_observations import (
    HistoryScope, Observation, ObservationStore, load_observations, save_observations,
)
from portfolio_app.performance.option_performance import OptionHistory
from portfolio_app.performance.personal_performance import HistoryCalculation, value_at
from portfolio_app.portfolio.holdings import DataError
from test_option_identity import CALL, OTHER
from test_option_market import NOW, SERIES
from test_options import DAY, ENTRY, SPREAD, account


SCOPE = HistoryScope(accounts=('broker',))


def book(contracts):
    return record_options(account(), (ENTRY,), series=contracts, strategies=(SPREAD,))


def closes(tmp_path, contracts):
    market.save_closes(tmp_path, [(contracts[0], DAY, 40), (contracts[1], DAY, 10)])
    return load_observations(tmp_path)


def check_both(journal, store, day, *, missing):
    calculation = HistoryCalculation(journal, store)
    result = OptionHistory(journal, store, SPREAD.id, 'USD', calculation=calculation).report(day).points[-1]
    direct = value_at(journal, SCOPE, store, day, 'USD')
    cached = value_at(journal, SCOPE, store, day, 'USD', calculation=calculation)
    assert direct == cached
    if missing:
        assert result.mark is None and result.missing
        assert direct.amount is None and direct.reasons
    else:
        assert result.mark == 3000 and not result.missing
        assert direct.amount == 11000 and not direct.reasons


@pytest.mark.parametrize('bad', ['put', 'shared', 'reassigned', 'removed'])
def test_saved_prices_require_unambiguous_current_mapping_on_both_history_paths(tmp_path, bad):
    first, other = SERIES
    store, original = closes(tmp_path, SERIES)
    contracts = {
        'put': (replace(first, provider_symbol='SYN251219P00400000'), other),
        'shared': (first, replace(other, provider_symbol=first.provider_symbol)),
        'reassigned': (replace(first, provider_symbol='SYN-X'), other),
        'removed': (replace(first, provider_symbol=''), other),
    }[bad]
    for day in (DAY, '2025-01-04'):
        check_both(book(SERIES), store, day, missing=False)
        check_both(book(contracts), store, day, missing=True)
    assert load_observations(tmp_path)[1] == original


def wrong_listing(tmp_path, symbol):
    store, rev = closes(tmp_path, (CALL, OTHER))
    old, valid = store.observations
    save_observations(tmp_path, ObservationStore((replace(old, listing=symbol), valid)), rev)
    return load_observations(tmp_path)


@pytest.mark.parametrize('symbol', ['SYN251219P00400000', 'SYN251219C00450000', '', 'other'])
def test_unusable_stored_listing_is_a_gap_and_can_be_repaired_without_losing_the_original(tmp_path, symbol):
    journal = book((CALL, OTHER))
    store, rev = wrong_listing(tmp_path, symbol)
    check_both(journal, store, DAY, missing=True)
    check_both(journal, store, '2025-01-04', missing=True)
    fail = Mock(side_effect=ValueError('missing'))
    n, errors, gap = market._backfill(tmp_path, journal, SimpleNamespace(history=fail), date.fromisoformat(DAY))
    assert n == 0 and errors and gap and load_observations(tmp_path)[1] == rev
    provider = SimpleNamespace(history=Mock(return_value=[(DAY, 40)]))
    assert market._backfill(tmp_path, journal, provider, date.fromisoformat(DAY)) == (1, [], False)
    provider.history.assert_called_once_with(CALL, DAY, '2025-01-04')
    corrected, current = load_observations(tmp_path)
    assert corrected.observations[:-1] == store.observations and corrected.observations[-1].replaces == store.active[0].id
    assert corrected.observations[-1].listing == CALL.provider_symbol
    check_both(journal, corrected, DAY, missing=False)
    check_both(journal, corrected, '2025-01-04', missing=False)
    assert market._backfill(tmp_path, journal, provider, date.fromisoformat(DAY)) == (0, [], False)
    assert provider.history.call_count == 1 and load_observations(tmp_path)[1] == current


def test_equal_manual_confirmation_and_racing_automatic_recovery(tmp_path):
    journal = book((CALL, OTHER))
    store, rev = wrong_listing(tmp_path, 'SYN251219P00400000')

    def recover(*args):
        assert market.save_closes(tmp_path, [(CALL, DAY, 40)], manual=True, expected_revision=rev) == 1
        return [(DAY, 75)]

    assert market._backfill(tmp_path, journal, SimpleNamespace(history=recover), date.fromisoformat(DAY)) == (0, [], False)
    saved, revision = load_observations(tmp_path)
    row = saved.observations[-1]
    assert row.replaces == store.active[0].id and row.source == 'Manual option close' and row.manual
    assert market.save_closes(tmp_path, [(CALL, DAY, 40)], manual=True, expected_revision=revision) == 0
    assert load_observations(tmp_path)[1] == revision
    check_both(journal, saved, DAY, missing=False)
    check_both(book((replace(CALL, provider_symbol='other'), OTHER)), saved, '2025-01-04', missing=False)


def test_ambiguous_code_never_fetches_and_manual_history_remains_usable(tmp_path):
    first, other = SERIES
    other = replace(other, provider_symbol=first.provider_symbol)
    journal = book((first, other))
    provider = SimpleNamespace(history=Mock(), chain=Mock())
    _, check = market.update_market(tmp_path, journal, replay(journal), history=True, now=NOW, provider=provider)
    assert check.history_incomplete and all(item.premium_failed for item in check.marks)
    assert not provider.history.called and not provider.chain.called
    with pytest.raises(DataError):
        market.save_closes(tmp_path, [(first, DAY, 40), (other, DAY, 10)])
    store = ObservationStore((Observation('a', 'price', first.id, DAY, 40, 'USD', source='manual: broker'),
                              Observation('b', 'price', other.id, DAY, 10, 'USD', source='Manual option close')))
    save_observations(tmp_path, store, None)
    check_both(journal, store, DAY, missing=False)
    assert market._backfill(tmp_path, journal, provider, date.fromisoformat(DAY)) == (0, [], False)
    assert not provider.history.called

def test_outdated_backfill_does_not_replace_a_later_automatic_repair(tmp_path):
    journal = book((CALL, OTHER))
    store, rev = wrong_listing(tmp_path, 'SYN251219P00400000')
    renamed = replace(CALL, provider_symbol='new-code')

    def recover(*args):
        assert market.save_closes(tmp_path, [(renamed, DAY, 41)], expected_revision=rev) == 1
        return [(DAY, 75)]

    n, errors, gap = market._backfill(tmp_path, journal, SimpleNamespace(history=recover), date.fromisoformat(DAY))
    assert n == 0 and gap and errors
    corrected, _ = load_observations(tmp_path)
    assert corrected.observations[:-1] == store.observations
    saved = corrected.observations[-1]
    assert saved.replaces == store.active[0].id and saved.listing == 'new-code' and saved.amount == 41


@pytest.mark.parametrize('bad', ['manual currency', 'competing'])
def test_competing_or_wrong_unit_manual_history_is_never_an_automatic_correction(tmp_path, bad):
    journal = book((CALL, OTHER))
    store, rev = closes(tmp_path, (CALL, OTHER))
    first = store.active[0]
    rows = (first,) if bad == 'competing' else ()
    extra = replace(first, id='other-unit', currency='GBP', source='manual: outside')
    save_observations(tmp_path, ObservationStore(rows + (store.active[1], extra)), rev)
    store, revision = load_observations(tmp_path)
    provider = SimpleNamespace(history=Mock())
    check_both(journal, store, DAY, missing=True)
    n, errors, gap = market._backfill(tmp_path, journal, provider, date.fromisoformat(DAY))
    assert n == 0 and gap and errors and not provider.history.called
    if bad == 'competing':
        with pytest.raises(DataError):
            market.save_closes(tmp_path, [(CALL, DAY, 40)], manual=True, expected_revision=revision)
    assert load_observations(tmp_path)[1] == revision

def test_foreign_calendar_cannot_carry_an_automatic_us_option_on_a_trading_day():
    from portfolio_app.market.option_symbols import automatic_listings
    from portfolio_app.performance.history_valuation import option_price_at

    listings = automatic_listings((CALL,))
    previous = Observation('invented', 'price', CALL.id, '2025-04-30', 40, 'USD', source='Synthetic venue',
                           listing=CALL.provider_symbol, calendar='XETR', exchange_timezone='America/New_York')
    store = ObservationStore((previous,))
    assert option_price_at(store, CALL, '2025-04-30', listings) == previous
    assert option_price_at(store, CALL, '2025-05-01', listings) is None
