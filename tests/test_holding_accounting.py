"""Synthetic end-of-day confirmations and reconstructed trades, with injected prices."""
from dataclasses import replace
from decimal import Decimal as D

import pandas as pd
import pytest

from portfolio_app.ingestion.imports import ImportOptions, combine_drafts, normalize_table, save_import
from portfolio_app.ledger.account_journal import load_journal
from portfolio_app.ledger.holding_commands import convert_summaries
from portfolio_app.ledger.security_history import replay_securities, selected_events
from portfolio_app.performance.history_observations import HistoryScope, Observation, ObservationStore
from portfolio_app.performance.history_scope import can_start_history_chart
from portfolio_app.performance.personal_performance import calculate_history
from portfolio_app.portfolio.balances import patch_holdings, preview_replacement
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.positions import read_snapshot, save_position
from test_trade_commands import save, state, trade

FIRST, SECOND, THIRD = '2024-04-02', '2024-04-03', '2024-04-04'


def confirm(directory, **kw):
    fields = dict(name='Invented sample', shares='50', acquisition_price='150', acquisition_currency='EUR',
                  holdings_confirmed_on=FIRST, account='Synthetic', target_allocation='0.2')
    save_position(directory/'holdings.csv', {**fields, **kw}, expected_revision=None, expected_journal_revision=None)
    return load_journal(directory)[0].securities[0].position_id


def prices(key):
    return ObservationStore(tuple(Observation('price'+stamp, 'price', key, stamp, D(value), 'EUR')
                            for stamp, value in [(FIRST, 180), (SECOND, 190), (THIRD, 200)]))


@pytest.mark.parametrize('purchase', [False, True])
def test_first_day_cash_cost_gain_and_fifo_after_reload(tmp_path, purchase):
    if purchase:
        key = save(tmp_path, trade('first', stamp=FIRST, quantity='50', price='150', fee='0'),
                   fields={'name':'Invented sample'})
    else:
        key = confirm(tmp_path)
    scope = HistoryScope((key,))
    start = '2024-04-01' if purchase else FIRST
    for extra in (0, 1):
        if extra:
            save(tmp_path, trade('second', stamp=SECOND, quantity='1', price='190', fee='0'), position_id=key)
        frame, journal = state(tmp_path)
        assert can_start_history_chart(journal, scope)
        assert frame.shares.tolist() == [50 + extra]
        result = calculate_history(journal, scope, prices(key), start, SECOND)
        assert result.ending_value == 9500 + extra * 190
        assert result.total_gain == 2000
        assert result.opening_known_gain == (0 if purchase else 1500)
        assert result.net_contributions == (7500 if purchase else 0) + extra * 190
        assert result.gain == (2000 if purchase else 500)
        day_one = calculate_history(journal, scope, prices(key), start, FIRST)
        assert day_one.ending_value == 9000
        assert day_one.total_gain == 1500
    save(tmp_path, trade('sale', 'sell', THIRD, '2', '200', '0'), position_id=key)
    row = state(tmp_path)[0].iloc[0]
    assert row.shares == 49
    if purchase:
        assert row.acquisition_price == pytest.approx((48*150+190)/49)
    else:
        assert pd.isna(row.acquisition_price)


def test_dated_foreign_holding_does_not_infer_cost_fx_or_missing_close(tmp_path):
    key = confirm(tmp_path, acquisition_currency='USD')
    journal = load_journal(tmp_path)[0]
    scope = HistoryScope((key,))
    result = calculate_history(journal, scope, prices(key), FIRST, SECOND)
    assert result.gain == 500 and result.total_gain is None
    store = replace(prices(key), observations=prices(key).observations[1:])
    result = calculate_history(journal, scope, store, FIRST, SECOND)
    assert result.gain is None and result.opening_value is None


def test_replacement_is_a_later_boundary_without_cash_or_duplicate(tmp_path):
    key = confirm(tmp_path)
    path = tmp_path/'holdings.csv'
    snapshot = read_snapshot(path)
    edits = {key:dict(shares='45', acquisition_price='160', holdings_confirmed_on=SECOND)}
    kwargs = dict(expected_revision=snapshot.revision, expected_journal_revision=load_journal(tmp_path)[1])
    assert preview_replacement(path, edits, **kwargs)
    patch_holdings(path, edits, replacement=True, **kwargs)
    frame, journal = state(tmp_path)
    assert frame.shares.tolist() == [45] and frame.target_allocation.tolist() == [.2]
    assert frame.holdings_confirmed_on.tolist() == [SECOND]
    assert not replay_securities(journal.securities).cash
    assert [e.kind for e in selected_events(journal.securities[0])] == ['opening', 'checkpoint']
    scope = HistoryScope((key,))
    assert calculate_history(journal, scope, prices(key), FIRST, THIRD).gain is None
    assert calculate_history(journal, scope, prices(key), SECOND, THIRD).gain == 450
    with pytest.raises(DataError, match='changed'):
        patch_holdings(path, edits, replacement=True, **kwargs)
    patch_holdings(path, edits, replacement=True, expected_revision=snapshot.revision)
    assert load_journal(tmp_path)[0] == journal
    with pytest.raises(DataError, match='after the latest'):
        preview_replacement(path, {key:dict(shares='44')}, expected_revision=snapshot.revision)


def test_conversion_freezes_keys_keeps_exact_values_and_skips_undated(tmp_path):
    path = tmp_path/'holdings.csv'
    original = (b'id,name,shares,account,acquisition_price,acquisition_currency,holdings_confirmed_on\r\n'
                b'a,Invented,1.000000000000000001,One,2.1,EUR,2024-04-02\r\n'
                b'a,Invented,10,Two,,,\r\n')
    path.write_bytes(original)
    snapshot = read_snapshot(path)
    one, two = snapshot.holdings.position_id
    def convert(keys):
        convert_summaries(path, keys, expected_revision=read_snapshot(path).revision,
                          expected_journal_revision=load_journal(tmp_path)[1])
    with pytest.raises(DataError):
        convert([one,two])
    assert path.read_bytes() == original and load_journal(tmp_path)[1] is None
    convert([one])
    assert original in [p.read_bytes() for p in (tmp_path/'.backups').glob('*.csv')]
    after = load_journal(tmp_path)
    convert([one])
    assert load_journal(tmp_path) == after
    book, = after[0].securities
    assert book.position_id == one and book.records[0].quantity == D('1.000000000000000001')
    assert D(book.records[0].costs[0]['amount']) == D('2.1000000000000000021')
    assert read_snapshot(path).holdings.position_id.tolist() == [one,two]


def test_import_requires_independent_confirmation_and_keeps_real_total(tmp_path):
    path = tmp_path/'holdings.csv'
    fields = ['name','shares','price','price_currency','price_date','total_cost','acquisition_currency','holdings_confirmed_on']
    table = pd.DataFrame([['Invented A','3','42','EUR',SECOND,'100','EUR',FIRST],
                          ['Invented B','2','45','EUR',SECOND,'50','EUR','']], columns=fields)
    draft = combine_drafts([normalize_table(table, ImportOptions({f:f for f in fields}, use_prices=True, quantity_unit='units'))])
    save_import(path, draft, expected_revision=None)
    journal, revision = load_journal(tmp_path)
    book, = journal.securities
    event, = selected_events(book)
    assert event.date == FIRST and event.costs[0]['amount'] == '100'
    with pytest.raises(DataError):
        save_import(path, draft, expected_revision=None)
    assert load_journal(tmp_path)[1] == revision


def test_csv_replaces_overlap_only_when_reviewed_and_reimport_is_inert(tmp_path):
    from portfolio_app.ledger.transaction_import_commands import save_transaction_import
    from test_csv_transaction_imports import scenario
    key = confirm(tmp_path, shares='15')
    rows = scenario()[:2]
    snapshot = read_snapshot(tmp_path/'holdings.csv')
    original, revision = load_journal(tmp_path)
    opening, = selected_events(original.securities[0])
    def apply(rev, **options):
        save_transaction_import(tmp_path, rows, {('Desk','AUR'):key}, expected_holdings_revision=snapshot.revision,
            expected_journal_revision=rev, accept_reconciliation=True, comparison_date=SECOND,
            selected_ids=[r.identity for r in rows], starts_at_zero=True, **options)
    with pytest.raises(DataError, match='replacement'):
        apply(revision)
    assert load_journal(tmp_path)[0] == original
    apply(revision, replace_openings=(opening.id,))
    frame, journal = state(tmp_path)
    assert frame.shares.tolist() == [15]
    assert frame.acquisition_price.tolist() == [pytest.approx(202/15)]
    book, = journal.securities
    assert opening in book.records and opening.id not in book.active_ids
    assert [e.kind for e in selected_events(book)] == ['opening','buy','buy']
    assert not frame.iloc[0].holdings_confirmed_on
    apply(load_journal(tmp_path)[1])
    assert load_journal(tmp_path)[0] == journal


def test_correction_replays_transfer_and_split_without_rewriting_original(tmp_path):
    from portfolio_app.ledger.history_commands import correct_transaction, preview_history_changes, save_history
    from portfolio_app.ledger.security_history import SecurityEvent, append_evidence
    key = confirm(tmp_path)
    path = tmp_path/'holdings.csv'
    save_position(path, dict(name='Invented sample', id='invented-sample', shares='0', account='Second',
                             holdings_confirmed_on=FIRST), expected_revision=read_snapshot(path).revision)
    journal, revision = load_journal(tmp_path)
    original, destination = journal.securities
    entry, = selected_events(original)
    split = SecurityEvent('split', 'split', SECOND, quantity=2)
    sent = SecurityEvent('move', 'transfer', THIRD, quantity=10, other_position_id=destination.position_id)
    candidate = replace(append_evidence(original, (split, sent)), active_ids=(entry.id, split.id, sent.id))
    snapshot = read_snapshot(path)
    save_history(tmp_path, candidate, activate=True, accept_balance_change=True,
                 expected_holdings_revision=snapshot.revision, expected_journal_revision=revision)
    journal, revision = load_journal(tmp_path)
    proposed = correct_transaction(candidate, entry.id, quantity=D(55))
    proposed = replace(proposed, active_ids=(proposed.records[-1].id, split.id, sent.id))
    _, comparisons, _ = preview_history_changes(journal, (proposed,), snapshot.holdings, target='EUR', historical=None)
    assert {item['position_id'] for item in comparisons} == {key, destination.position_id}
    assert state(tmp_path)[0].shares.tolist() == [90, 10]
    save_history(tmp_path, proposed, activate=True, accept_balance_change=True,
                 expected_holdings_revision=snapshot.revision, expected_journal_revision=revision)
    assert state(tmp_path)[0].shares.tolist() == [100, 10]


def test_interrupted_conversion_and_full_archive_restore(tmp_path, monkeypatch):
    from portfolio_app.ledger import account_journal
    from portfolio_app.workspace.backup import create_backup, inspect_backup, commit_restore
    root = tmp_path/'source'
    root.mkdir()
    path = root/'holdings.csv'
    original = b'id,name,shares,holdings_confirmed_on\r\na,Invented,5,2024-04-02\r\n'
    path.write_bytes(original)
    legacy = create_backup(root)
    def convert():
        convert_summaries(path, ['position-0'], expected_revision=read_snapshot(path).revision, expected_journal_revision=None)
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError('Interrupted save')
        patch.setattr(account_journal, 'save_journal', fail)
        with pytest.raises(OSError):
            convert()
    assert path.read_bytes() == original and load_journal(root)[1] is None
    convert()
    for name, archive in [('before', legacy), ('after', create_backup(root))]:
        draft = inspect_backup(archive)
        try:
            restored = commit_restore(draft, tmp_path/name, root)
            if name == 'before':
                assert (restored/'holdings.csv').read_bytes() == original and load_journal(restored)[1] is None
            else:
                assert load_journal(restored) == load_journal(root)
                assert state(restored)[0].shares.tolist() == [5]
        finally:
            draft.close()


@pytest.mark.parametrize('purchase', [True, False])
def test_linked_cash_first_entry_and_follow_up(tmp_path, purchase):
    from portfolio_app.ledger.account_journal import Account, Event, Journal, replay, save_journal
    account = Account('broker', 'Synthetic broker')
    opening = Event('cash','2024-04-01','cash_open', account_id=account.id, currency='USD', amount=1000)
    save_journal(tmp_path, Journal(accounts=(account,), events=(opening,)), None)
    if purchase:
        event = replace(trade('initial', stamp=FIRST, quantity='3', price='20', fee='0'), currency='USD', charges=())
        key = save(tmp_path, event, fields=dict(name='Invented sample'), cash_account_id=account.id)
    else:
        save_position(tmp_path/'holdings.csv', dict(name='Invented sample', shares='3', holdings_confirmed_on=FIRST),
                      cash_account_id=account.id, expected_revision=None, expected_journal_revision=load_journal(tmp_path)[1])
        key = load_journal(tmp_path)[0].securities[0].position_id
    event = replace(trade('more', stamp=SECOND, quantity='1', price='22'), currency='USD')
    with pytest.raises(DataError, match='EUR'):
        save(tmp_path, event, position_id=key)
    save(tmp_path, replace(event, charges=(replace(event.charges[0], currency='USD'),)), position_id=key)
    frame, journal = state(tmp_path)
    assert frame.shares.tolist() == [4]
    assert replay(journal).cash[account.id,'USD'] == (915 if purchase else 975)
    assert journal.events == (opening,)


def test_bulk_conversion_does_not_replay_for_each_holding(tmp_path, monkeypatch):
    from portfolio_app.ledger import security_history
    path = tmp_path/'holdings.csv'
    path.write_text('id,name,shares,holdings_confirmed_on\n'+''.join(
        f'a{i},Invented {i},1,{FIRST}\n' for i in range(64)))
    snapshot = read_snapshot(path)
    original = security_history._SecurityReplay.__init__
    calls = []
    def count(instance, books):
        calls.append(True)
        original(instance, books)
    monkeypatch.setattr(security_history._SecurityReplay, '__init__', count)
    convert_summaries(path, snapshot.holdings.position_id, expected_revision=snapshot.revision, expected_journal_revision=None)
    assert len(calls) < 12
    assert len(load_journal(tmp_path)[0].securities) == 64


def test_pending_and_unconfirmed_legacy_rows_are_not_converted(tmp_path):
    from portfolio_app.ledger.history_commands import book_for, save_history
    from portfolio_app.ledger.security_history import append_evidence
    path = tmp_path/'holdings.csv'
    path.write_text(f'id,name,shares,holdings_confirmed_on\na,Invented,5,{FIRST}\n')
    snapshot = read_snapshot(path)
    book = book_for(load_journal(tmp_path)[0], snapshot.holdings.iloc[0])
    pending = append_evidence(book, (trade('pending', stamp=SECOND),))
    save_history(tmp_path, pending, expected_holdings_revision=snapshot.revision, expected_journal_revision=None)
    before = load_journal(tmp_path)
    snapshot = read_snapshot(path)
    with pytest.raises(DataError, match='pending'):
        convert_summaries(path, [book.position_id], expected_revision=snapshot.revision, expected_journal_revision=before[1])
    assert load_journal(tmp_path) == before
    assert not before[0].securities[0].active
    save_position(path, {'shares':'7'}, position_id=book.position_id, expected_revision=snapshot.revision)
    assert not read_snapshot(path).holdings.iloc[0].holdings_confirmed_on
    assert load_journal(tmp_path) == before


def test_replacement_blocks_same_day_transfer_and_can_be_removed(tmp_path):
    from portfolio_app.ledger.history_commands import remove_transactions, save_history
    from portfolio_app.ledger.security_history import SecurityEvent, append_evidence
    key = confirm(tmp_path)
    path = tmp_path/'holdings.csv'
    save_position(path, dict(name='Invented sample', id='invented-sample', shares='10', account='Second',
                             holdings_confirmed_on=FIRST), expected_revision=read_snapshot(path).revision)
    snapshot = read_snapshot(path)
    patch_holdings(path, {key: dict(shares='42', holdings_confirmed_on=SECOND)},
                   replacement=True, expected_revision=snapshot.revision)
    journal, revision = load_journal(tmp_path)
    destination, source = journal.securities
    send = SecurityEvent('move', 'transfer', SECOND, quantity=2, other_position_id=key, sequence=2)
    incoming = replace(append_evidence(source, (send,)), active_ids=(*source.active_ids, send.id))
    options = dict(activate=True, expected_holdings_revision=snapshot.revision, expected_journal_revision=revision)
    with pytest.raises(DataError, match='entire day'):
        save_history(tmp_path, incoming, accept_balance_change=True, **options)
    replacement = selected_events(destination)[-1]
    undo = remove_transactions(destination, [replacement.id])
    with pytest.raises(DataError, match='discrepancy'):
        save_history(tmp_path, undo, **options)
    assert load_journal(tmp_path) == (journal, revision)
    save_history(tmp_path, undo, accept_balance_change=True, **options)
    frame, restored = state(tmp_path)
    assert frame.shares.tolist() == [50, 10]
    assert frame.holdings_confirmed_on.tolist() == [FIRST, FIRST]
    assert replacement in restored.securities[0].records
    assert replacement not in selected_events(restored.securities[0])


def test_mixed_portfolio_views_use_the_same_reloaded_quantity_without_writes(tmp_path):
    from portfolio_app.portfolio.holdings import load_holdings
    from portfolio_app.portfolio.target_edit import prepare_target_edit
    key = confirm(tmp_path, acquisition_price='', acquisition_currency='')
    path = tmp_path/'holdings.csv'
    save_position(path, dict(name='Invented undated', shares='7'), expected_revision=read_snapshot(path).revision)
    save(tmp_path, trade('extra', stamp=SECOND, quantity='1', price='190', fee='0'), position_id=key)
    journal, revision = load_journal(tmp_path)
    snapshot = read_snapshot(path)
    assert snapshot.holdings.shares.tolist() == [50, 7]
    assert load_holdings(path).shares.tolist() == [51, 7]
    assert prepare_target_edit(tmp_path, None, '').holdings.shares.tolist() == [51, 7]
    scope = HistoryScope((key,))
    result = calculate_history(journal, scope, prices(key), FIRST, SECOND)
    assert result.gain == 500 and result.total_gain is None
    mixed = HistoryScope(tuple(snapshot.holdings.position_id))
    assert calculate_history(journal, mixed, prices(key), FIRST, SECOND).gain is None
    assert load_journal(tmp_path)[1] == revision
    assert read_snapshot(path).revision == snapshot.revision
