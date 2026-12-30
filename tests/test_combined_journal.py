"""Both version 9 writers and mixed strategies on synthetic accounts."""
from dataclasses import replace
import json

from portfolio_app.ledger.account_journal import journal_to_dict, load_journal, replay, save_journal
from portfolio_app.ledger.futures_strategy import combine_investments, investment_strategy, record_strategy
from test_futures_strategies import FIRST, POOL, pair
from test_options import opened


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
