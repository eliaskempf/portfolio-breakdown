"""Both version 9 writers and mixed strategies on synthetic accounts."""
from dataclasses import replace
import json

import pytest

from portfolio_app.derivatives.futures_investments import attributed_cash
from portfolio_app.ledger.account_journal import (
    Event, append_event, journal_to_dict, load_journal, record_options, replay, save_journal,
)
from portfolio_app.ledger.futures_strategy import (
    combine_investments, investment_strategy, record_strategy, split_strategy,
)
from portfolio_app.ledger.options import OptionFill
from portfolio_app.performance.option_performance import fund_strategy
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.backup import commit_restore, create_backup, inspect_backup
from test_futures_strategies import FIRST, POOL, pair
from test_options import LOW, SPREAD, opened, trade


def test_each_v9_extension_is_optional_and_survives_round_trip(tmp_path):
    _, base = pair(tmp_path)
    single = investment_strategy(base, FIRST)
    futures, _ = record_strategy(base, single, 'strategy:single', single.start)
    options = opened()

    def with_options(journal):
        return replace(journal, version=9, accounts=journal.accounts + options.accounts,
                       events=journal.events + options.events, option_series=options.option_series,
                       option_strategies=options.option_strategies)

    for name, journal in [('futures', futures), ('options', with_options(combine_investments(base, POOL))),
                          ('combined', with_options(futures))]:
        folder = tmp_path / name
        folder.mkdir()
        original = journal_to_dict(journal)
        if name == 'futures':
            assert not {'option_series', 'option_strategies'}.intersection(original)
        if name == 'options':
            assert 'plan_id' not in original['strategies'][0]
        if name == 'combined':
            assert original['strategies'][0]['plan_id'] == FIRST
            assert original['option_series']
        path = folder / 'account-journal.json'
        content = json.dumps(original, default=str)
        path.write_text(content)
        actual, revision = load_journal(folder)
        assert actual == journal and path.read_text() == content
        assert replay(actual).cash == replay(journal).cash
        save_journal(folder, actual, revision)
        assert json.loads(path.read_text()) == json.loads(content)
        assert load_journal(folder)[0] == journal


def buy_option(journal, identity):
    strategy = replace(SPREAD, id=identity, account_id='a', currency='EUR')
    series = replace(LOW, currency='EUR', expiry='2026-03-20')
    order = trade('option-buy', OptionFill(series.id, 1, 10, 'open'), strategy=strategy,
                  date='2026-01-05', value_date='2026-01-06')
    return record_options(journal, (order,), series=(series,), strategies=(strategy,))


def test_separated_futures_strategy_still_owns_its_history(tmp_path):
    _, base = pair(tmp_path)
    pooled = combine_investments(base, POOL)
    separated = split_strategy(pooled, POOL.id, '2026-01-04', {FIRST: 10000, 'second': 5000})
    assert POOL.id not in separated.future_ids
    with pytest.raises(DataError, match='distinct ID'):
        buy_option(separated, POOL.id)


def test_shared_broker_funding_receipt_and_mixed_backup(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    _, base = pair(source)
    single = investment_strategy(base, FIRST)
    futures, pool = record_strategy(base, single, 'strategy:single', single.start)
    save_journal(source, futures, None)
    original = (source / 'account-journal.json').read_bytes()
    saved, revision = load_journal(source)
    mixed = buy_option(saved, 'call')
    with pytest.raises(DataError, match='exceeds available'):
        fund_strategy(mixed, 'call', '2026-01-05', 5001)
    funded = fund_strategy(mixed, 'call', '2026-01-05', 5000)
    before = replay(funded)
    assert before.cash['a', 'EUR'] == 19992
    assert before.pending['option-buy'].amount == -1000
    assert attributed_cash(funded, before, 'a', 'EUR') == {pool.id: 9992, 'second': 5000, 'call': 5000}

    received = append_event(funded, Event('posted', '2026-01-06', 'receive', reference='option-buy'))
    save_journal(source, received, revision)
    assert [p.read_bytes() for p in (source / '.backups').glob('account-journal-*.json')] == [original]
    draft = inspect_backup(create_backup(source))
    try:
        restored = commit_restore(draft, tmp_path / 'restored', source)
    finally:
        draft.close()
    actual, _ = load_journal(restored)
    assert actual == received
    after = replay(actual)
    assert not after.pending
    assert after.cash['a', 'EUR'] == 18992
    assert attributed_cash(actual, after, 'a', 'EUR') == {pool.id: 9992, 'second': 5000, 'call': 4000}
