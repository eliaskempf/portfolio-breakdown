"""Offline fabricated quotes and daily closes."""

from dataclasses import replace
from datetime import datetime, date, timezone, timedelta
from types import SimpleNamespace
import pandas as pd
import pytest

from test_options import LOW, HIGH, SPREAD, ENTRY, EXIT, account
from portfolio_app.ledger.account_journal import record_options, replay
from portfolio_app.market.option_market import (
    Quote,
    select_quote,
    refresh_quotes,
    read_quotes,
    write_quotes,
    chain_series,
    current_marks,
    csv_closes,
    save_closes,
    backfill,
    load_observations,
)
from portfolio_app.portfolio.holdings import DataError

NOW = datetime(2025, 1, 7, 17, tzinfo=timezone.utc)
SERIES = (replace(LOW, provider_symbol='SYN-A'), replace(HIGH, provider_symbol='SYN-B'))


def quote(c):
    return dict(
        contractSymbol=c.provider_symbol,
        currency='USD',
        strike=float(c.strike),
        contractSize='REGULAR',
        bid=19,
        ask=21,
        lastTradeDate=NOW,
        lastPrice=18,
        impliedVolatility=0.25,
    )


class Provider:
    def __init__(self):
        self.calls = []

    def chain(self, symbol, expiry):
        self.calls.append((symbol, expiry))
        return SimpleNamespace(
            underlying={'regularMarketPrice': 430, 'regularMarketTime': NOW.timestamp()},
            calls=pd.DataFrame([quote(c) for c in SERIES]),
            puts=None,
        )

    def history(self, contract, start, end):
        self.calls.append((contract.id, start, end))
        return [('2025-01-03', 19), ('2025-01-06', 21), ('2025-03-05', 22)]


def test_freshness_and_exact_series():
    c = SERIES[0]
    row = quote(c)
    assert select_quote(c, row, 430, NOW).premium == 18
    assert select_quote(c, row, 430, NOW, quote_time=NOW).premium == 20
    for changes in (dict(bid=0), dict(bid=25), dict(ask=45)):
        assert select_quote(c, row | changes, 430, NOW, quote_time=NOW).premium == 18
    assert select_quote(c, row, 430, NOW, quote_time=NOW - timedelta(hours=2)).premium == 18
    assert select_quote(c, row, 430, NOW + timedelta(days=6)) is None
    assert select_quote(c, row, 430, NOW).spot is None
    with pytest.raises(DataError):
        select_quote(SERIES[1], row, 430, NOW)


def test_one_lookup_and_dated_manual_precedence(tmp_path):
    p = Provider()
    journal = record_options(account(), (ENTRY,), series=SERIES, strategies=(SPREAD,))
    state = replay(journal)
    manual = Quote(LOW.id, '2025-01-07', 25, 430, 'Manual', NOW.isoformat(), delta='.6')
    write_quotes(tmp_path, {LOW.id: manual}, None)
    assert not refresh_quotes(tmp_path, state, p, NOW)
    assert p.calls == [('SYN', LOW.expiry)]
    assert read_quotes(tmp_path)[0][LOW.id] == manual
    assert current_marks(tmp_path, journal, NOW.date())[HIGH.id].premium == 18
    assert not current_marks(tmp_path, journal, date(2025, 1, 15))
    assert chain_series(p.chain('SYN', LOW.expiry), 'SYN', LOW.underlying_id, LOW.expiry, 'call') == list(SERIES)

    def failed(*args):
        raise ValueError('offline')

    p.chain = failed
    assert refresh_quotes(tmp_path, state, p, NOW)
    assert replay(journal) == state
    assert read_quotes(tmp_path)[0][LOW.id] == manual


def test_partial_history_import_revision_and_collection(tmp_path):
    journal = record_options(account(), (ENTRY, EXIT), series=SERIES, strategies=(SPREAD,))
    rows = csv_closes('contract,date,close,currency\nSYN-A,2025-01-03,33,USD', SERIES)
    assert save_closes(tmp_path, rows, manual=True) == 1
    provider = Provider()
    assert backfill(tmp_path, journal, provider, date(2025, 3, 10)) == (3, [])
    assert len(provider.calls) == 2 and max(c[2] for c in provider.calls) == '2025-03-05'
    store, rev = load_observations(tmp_path)
    assert len(store.active) == 4 and store.active[0].amount == 33
    assert save_closes(tmp_path, [(LOW, '2025-01-03', 32)], manual=True, expected_revision=rev) == 1
    store, _ = load_observations(tmp_path)
    assert len(store.observations) == 5 and len(store.active) == 4
    with pytest.raises(DataError):
        save_closes(tmp_path, rows, manual=True, expected_revision=rev)


def test_estimated_greeks_use_dated_inputs_once_per_batch():
    from portfolio_app.market.option_market import ModelInputs

    calls = []

    def curve(year):
        calls.append(year)
        return {date(2025, 1, 6): {'1 Mo': '3', '1 Yr': '4'}} if year == 2025 else {}

    def history(**kwargs):
        calls.append('dividends')
        return pd.DataFrame({'Dividends': 0.0}, index=pd.bdate_range('2023-01-03', '2025-01-07'))

    from portfolio_app.market.contracts import DailyBars
    inputs = ModelInputs(
        SimpleNamespace(dividends=lambda s: DailyBars(history(), 'USD')),
        curve,
    )
    for c in SERIES:
        q = select_quote(c, quote(c), 400, NOW, spot_time=NOW)
        result = inputs(c, q)
        assert 0 < result.delta < 1 and '2025-01-06' in result.assumptions
        assert 0.03 < float(result.rate) < 0.04 and result.dividend == 0
    assert calls.count(2025) == calls.count('dividends') == 1


def test_restored_options_keep_reviewed_marks_and_closes(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal, save_journal
    from portfolio_app.workspace.backup import create_backup, inspect_backup, commit_restore

    source = tmp_path / 'invented'
    source.mkdir()
    journal = record_options(account(), (ENTRY, EXIT), series=SERIES, strategies=(SPREAD,))
    save_journal(source, journal, None)
    manual = Quote(LOW.id, '2025-01-07', 25, 430, 'Manual', NOW.isoformat(), delta='.6', gamma='.02')
    write_quotes(source, {LOW.id: manual}, None)
    save_closes(source, [(LOW, '2025-01-07', 26)], manual=True)
    backup = inspect_backup(create_backup(source))
    try:
        restored = commit_restore(backup, tmp_path / 'restored', source)
        assert load_journal(restored)[0] == journal
        assert read_quotes(restored)[0] == {LOW.id: manual}
        assert load_observations(restored)[0].active == load_observations(source)[0].active
    finally:
        backup.close()
