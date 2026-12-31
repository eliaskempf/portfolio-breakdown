"""Option discovery, marks and history use the same synthetic series identity."""
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.ledger.account_journal import record_options, replay
from portfolio_app.market.acquisition import Capability, Failure, Gateway, Source, fresh_request, refresh_requested
from portfolio_app.market.contracts import Basis, DailyBars, OptionChain
from portfolio_app.market.option_market import (
    OptionCheck, OptionReader, Quote, backfill, chain_series, csv_closes, current_marks, load_observations, read_quotes,
    refresh_quotes, save_closes, select_quote, write_quotes,
)
from portfolio_app.market.option_symbols import matches_symbol
from portfolio_app.market.service import Market
from portfolio_app.portfolio.holdings import DataError
from test_option_market import NOW, SERIES, quote
from test_options import ENTRY, EXIT, HIGH, LOW, SPREAD, account


SYMBOL = 'SYN251219C00400000'
CALL = replace(LOW, provider_symbol=SYMBOL)
OTHER = replace(HIGH, provider_symbol='SYN251219C00450000')
GOOD = Source('second', 'Synthetic Exchange')
BAD = Source('first', 'Invented Vendor')


def chain(*symbols, **spot):
    rows = [dict(quote(CALL), contractSymbol=symbol) for symbol in symbols]
    reference = dict(symbol='SYN', currency='USD', regularMarketPrice=430, regularMarketTime=NOW.timestamp())
    return OptionChain(pd.DataFrame(rows), None, reference | spot, CALL.expiry)


def positions(*contracts):
    return SimpleNamespace(options={c.id: SimpleNamespace(contract=c, quantity=1) for c in contracts})


@pytest.mark.parametrize('bad', [
    'SYN260116C00400000', 'SYN251219P00400000', 'SYN251219C00400001', 'SYN251219X00400000',
    'SYN251332C00400000', 'OTHER251219C00400000', 'SYN1251219C00400000', '251219C00400000',
])
def test_recognizable_symbol_disagreements_never_price_the_ordinary_series(bad):
    contract = replace(CALL, provider_symbol=bad)
    with pytest.raises(DataError):
        select_quote(contract, quote(contract), 430, NOW)
    mixed = chain(SYMBOL, bad)
    assert chain_series(mixed, 'SYN', LOW.underlying_id, CALL.expiry, 'call') == [CALL]
    with pytest.raises(ValueError):
        chain_series(chain(bad), 'SYN', LOW.underlying_id, CALL.expiry, 'call')


def test_strike_is_exact_and_root_padding_does_not_change_series():
    padded = 'SYN   251219P00400001'
    assert matches_symbol(padded, 'SYN', CALL.expiry, 'put', Decimal('400.001'))
    assert not matches_symbol(padded, 'SYN', CALL.expiry, 'put', Decimal('400.0010000000000001'))
    assert matches_symbol('SYN-A', 'SYN', CALL.expiry, 'put', 400)
    assert not matches_symbol('SYN-A', 'SYN', CALL.expiry, 'put', 'NaN')


def test_chain_rejects_mismatched_metadata_and_duplicate_provider_ids():
    for bad in (chain(SYMBOL, symbol='OTHER'), chain(SYMBOL, SYMBOL), replace(chain(SYMBOL), expiry='2026-01-16')):
        with pytest.raises(ValueError):
            chain_series(bad, 'SYN', LOW.underlying_id, CALL.expiry, 'call')


def test_chain_filters_before_cache_and_uses_verified_fallback_provenance(tmp_path):
    calls = []

    def good(ticker, day):
        calls.append((ticker, day))
        return chain(SYMBOL, 'SYN1251219C00400000')

    clock = [0.]
    market = Market(gateway=Gateway(now=lambda: NOW, clock=lambda: clock[0]), adapters={
        BAD.id: SimpleNamespace(chain=lambda *_: chain('SYN260116C00400000')),
        GOOD.id: SimpleNamespace(chain=good),
    }, priorities={Capability.CHAIN: (BAD, GOOD)})
    reader = OptionReader(market)
    first = reader.chain('SYN', LOW.expiry)
    assert first.calls.contractSymbol.tolist() == [SYMBOL]
    assert first.source.fallback == Failure.CONFLICT
    assert not refresh_quotes(tmp_path, positions(CALL), reader, NOW)
    saved = read_quotes(tmp_path)[0][CALL.id]
    assert saved.source == 'Synthetic Exchange (second) last trade'
    assert saved.retrieved == first.source.retrieved
    assert len(calls) == 1
    clock[0] += 30
    reader.chain('SYN', LOW.expiry)
    with fresh_request():
        reader.chain('SYN', LOW.expiry)
    assert len(calls) == 3


@pytest.mark.parametrize('spot', [
    {'currency': 'EUR'}, {'regularMarketTime': NOW.timestamp() + 1}, {'regularMarketTime': 'invalid'},
])
def test_unverified_spot_never_certifies_greeks_or_invalidates_premium(tmp_path, spot):
    provider = SimpleNamespace(chain=lambda *_: chain(SYMBOL, **spot))
    errors = refresh_quotes(tmp_path, positions(CALL), provider, NOW, enrich=lambda *_: pytest.fail('Model called'))
    assert not errors
    mark = read_quotes(tmp_path)[0][CALL.id]
    assert mark.premium == 18 and mark.spot is mark.iv is mark.delta is None
    assert 'Yahoo' not in mark.source


@pytest.mark.parametrize('adapter', [True, False])
def test_missing_underlying_unit_cannot_borrow_the_option_currency(tmp_path, adapter):
    from portfolio_app.market.yahoo import YahooAdapter

    raw = chain(SYMBOL)
    del raw.underlying['currency']
    if adapter:
        reader = YahooAdapter(lambda _: SimpleNamespace(option_chain=lambda _: raw))
        provider = OptionReader(Market(gateway=Gateway(now=lambda: NOW), adapters={'yahoo': reader}))
        assert 'regularMarketPrice' not in provider.chain('SYN', CALL.expiry).underlying
    else:
        provider = SimpleNamespace(chain=lambda *_: raw)
    assert not refresh_quotes(tmp_path, positions(CALL), provider, NOW, enrich=lambda *_: pytest.fail('Model called'))
    mark = read_quotes(tmp_path)[0][CALL.id]
    assert mark.premium == 18 and mark.spot is mark.iv is mark.delta is None


def test_saved_mismatch_preserves_manual_evidence_and_never_fetches_bad_symbols(tmp_path):
    bad = replace(CALL, provider_symbol='SYN251219P00400000')
    journal = record_options(account(), (ENTRY, EXIT), series=(bad, OTHER), strategies=(SPREAD,))
    manual = Quote(bad.id, '2025-01-07', 25, 430, 'Manual', NOW.isoformat())
    write_quotes(tmp_path, {bad.id: manual}, None)
    before = (tmp_path / 'option-marks.json').read_bytes()
    unexpected = lambda *_: pytest.fail('Conflicting series fetched')
    provider = SimpleNamespace(chain=unexpected, history=lambda c, *_: [] if c == OTHER else unexpected())
    assert refresh_quotes(tmp_path, positions(bad), provider, NOW)
    assert current_marks(tmp_path, journal, NOW.date())[bad.id].premium == 25
    assert (tmp_path / 'option-marks.json').read_bytes() == before
    with pytest.raises(DataError):
        OptionReader(SimpleNamespace(daily=unexpected)).history(bad, '2025-01-03', '2025-01-04')
    count, errors = backfill(tmp_path, journal, provider, NOW.date())
    assert count == 0 and errors
    with pytest.raises(DataError):
        csv_closes(f'contract,date,close,currency\n{bad.provider_symbol},2025-01-03,20,USD', [bad])
    rows = csv_closes(f'contract,date,close,currency\n{bad.id},2025-01-03,20,USD', [bad])
    assert save_closes(tmp_path, rows, manual=True) == 1
    assert current_marks(tmp_path, journal, NOW.date())[bad.id].premium == 25
    automatic = replace(manual, source='Yahoo last trade')
    write_quotes(tmp_path, {bad.id: automatic}, read_quotes(tmp_path)[1])
    assert not current_marks(tmp_path, journal, NOW.date())
    assert read_quotes(tmp_path)[0][bad.id] == automatic


def test_premium_history_retains_actual_provider_and_manual_close(tmp_path):
    journal = record_options(account(), (ENTRY, EXIT), series=(CALL, OTHER), strategies=(SPREAD,))
    save_closes(tmp_path, [(CALL, '2025-01-03', 33)], manual=True)
    calls = []

    def daily(request):
        calls.append(request)
        assert request.basis == Basis.PREMIUM
        frame = pd.DataFrame({'Close': [20.]}, index=[pd.Timestamp('2025-01-06')])
        return DailyBars(frame, 'USD', instrument=request.instrument, basis=request.basis)

    market = Market(gateway=Gateway(now=lambda: NOW), adapters={GOOD.id: SimpleNamespace(daily=daily)},
                    priorities={Capability.PREMIUM: (GOOD,)})
    assert backfill(tmp_path, journal, OptionReader(market), NOW.date()) == (2, [])
    assert len(calls) == 2
    records = load_observations(tmp_path)[0].active
    assert records[0].amount == 33 and records[0].source == 'Manual option close'
    assert all(r.source == f'Synthetic Exchange (second) option close {NOW.isoformat()}' for r in records[1:])


def test_opaque_symbol_cannot_pin_multiple_contracts(tmp_path):
    ambiguous = (SERIES[0], replace(SERIES[1], provider_symbol=SERIES[0].provider_symbol))
    journal = record_options(account(), (ENTRY,), series=ambiguous, strategies=(SPREAD,))
    provider = SimpleNamespace(chain=lambda *_: pytest.fail('Ambiguous symbol fetched'))
    assert refresh_quotes(tmp_path, replay(journal), provider, NOW)
    with pytest.raises(DataError):
        csv_closes('contract,date,close,currency\nSYN-A,2025-01-03,21,USD', ambiguous)


@pytest.mark.parametrize('change', [dict(multiplier=10), dict(revision='adjusted'),
                                    dict(exercise='european'), dict(settlement='cash')])
def test_nonstandard_terms_require_manual_history(tmp_path, change):
    reader = OptionReader(SimpleNamespace(daily=lambda *_: pytest.fail('Nonstandard series fetched')))
    contract = replace(CALL, **change)
    with pytest.raises(DataError):
        reader.history(contract, '2025-01-03', '2025-01-04')
    with pytest.raises(DataError):
        select_quote(contract, quote(contract), 430, NOW)
    provider = SimpleNamespace(chain=lambda *_: pytest.fail('Nonstandard series fetched'))
    assert refresh_quotes(tmp_path, positions(contract), provider, NOW)
    assert not read_quotes(tmp_path)[0]
    assert save_closes(tmp_path, [(contract, '2025-01-03', 17)], manual=True) == 1


def test_option_editor_shares_only_the_active_workspace_and_clears_failed_selection(tmp_path, monkeypatch):
    from portfolio_app.interface.views.derivatives import options_ui, option_trade_ui
    from portfolio_app.market.service import current_market, market_for

    controls = SimpleNamespace(session_state={}, subheader=lambda *_: None,
                               segmented_control=lambda *args, **kwargs: 'New',
                               selectbox=lambda label, dates: dates[0])
    controls.button = lambda label: label == controls.click
    for module in (options_ui, option_trade_ui):
        monkeypatch.setattr(module, 'st', controls)
        monkeypatch.setattr(module, 'tr', lambda text: text)
    monkeypatch.setattr(options_ui, 'load_journal', lambda directory: (account(), None))
    monkeypatch.setattr(options_ui, 'current_account_state', lambda *_: replay(account()))
    first, second = tmp_path / 'a', tmp_path / 'b'
    reader = market_for(first)
    monkeypatch.setattr(reader, 'expiries', lambda _: (CALL.expiry,))
    monkeypatch.setattr(reader, 'chain', lambda *_: chain(SYMBOL))
    seen = []

    def edit(*args):
        assert current_market() is market_for(directory)
        seen.append(option_trade_ui._chain('SYN', args[-2])[1])
        return None, None

    monkeypatch.setattr(options_ui, 'edit_trade', edit)

    def render(click):
        controls.click = click
        options_ui._render(directory, SimpleNamespace(revision=None), None, False, None, None, ())

    directory = first
    render('Find expiries')
    render('Load strikes')
    assert seen[0] is None and seen[1].calls.contractSymbol.tolist() == [SYMBOL]
    directory = second
    render('')
    assert seen[-1] is None
    directory = first

    def unavailable(*_):
        raise DataError('Synthetic failure')

    monkeypatch.setattr(reader, 'chain', unavailable)
    with pytest.raises(DataError):
        render('Load strikes')
    render('')
    assert seen[-1] is None


def test_forced_marks_propagate_refresh_to_the_background_request(tmp_path, monkeypatch):
    from portfolio_app.interface.views.derivatives import option_refresh

    journal = record_options(account(), (ENTRY,), series=(CALL, OTHER), strategies=(SPREAD,))
    flags = []

    def update(*args, **kwargs):
        flags.append(refresh_requested())
        return True, OptionCheck()

    monkeypatch.setattr(option_refresh, 'update_market', update)
    monkeypatch.setattr(option_refresh, 'st', SimpleNamespace(session_state={}))
    monkeypatch.setattr(option_refresh.coordinator, 'request', lambda directory, key, work, **kwargs: work())
    for force in (False, True):
        option_refresh.portfolio_marks(tmp_path, journal, replay(journal), online=True, force=force)
    assert flags == [False, True] and not refresh_requested()


def test_queued_refresh_of_option_marks_includes_history_once(tmp_path, monkeypatch):
    from datetime import date
    from threading import Event
    from portfolio_app.interface.views.derivatives import option_refresh
    from portfolio_app.market.market_data import RequestCoordinator

    journal = record_options(account(), (ENTRY,), series=(CALL, OTHER), strategies=(SPREAD,))
    series = option_refresh._scope(journal, replay(journal))
    key = str(('option_refresh', str(tmp_path.resolve())))
    flags = []
    def update(*args, history):
        flags.append((refresh_requested(), history))
        return True, OptionCheck()
    jobs = RequestCoordinator(workers=1)
    release = Event()
    monkeypatch.setattr(option_refresh, 'update_market', update)
    monkeypatch.setattr(option_refresh, 'st', SimpleNamespace(session_state={key: (series, date.today(), 0)}))
    monkeypatch.setattr(option_refresh, 'monotonic', lambda: 1000)
    monkeypatch.setattr(option_refresh, 'coordinator', jobs)
    try:
        assert jobs.request('other', 'busy', lambda: release.wait(5))
        for force in (False, True):
            option_refresh.portfolio_marks(tmp_path, journal, replay(journal), online=True, force=force)
        assert not flags
    finally:
        release.set()
        jobs.close()
    assert flags == [(True, True)]
