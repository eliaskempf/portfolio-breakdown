"""Synthetic workspaces exercise migration, review, crash safety and authority."""
from dataclasses import replace
from decimal import Decimal as D
import json
import pytest

from portfolio_app.ledger.account_journal import load_journal, journal_to_dict
from portfolio_app.ledger.history_commands import book_for, save_history
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.positions import read_snapshot, save_position
from portfolio_app.ledger.security_history import SecurityEvent as E, append_evidence, effective_holdings


def setup(tmp_path):
    path=tmp_path/'holdings.csv'
    path.write_text('id,name,shares,acquisition_price,acquisition_currency\ninvented,Invented,12,10,EUR\n')
    snapshot=read_snapshot(path)
    journal,revision=load_journal(tmp_path)
    book=book_for(journal,snapshot.holdings.iloc[0])
    events=(E('open','opening','2024-01-01',quantity=D(10),amount=D(100),currency='EUR'),
            E('buy','buy','2024-02-01',quantity=D(2),price=D(10),currency='EUR',charges_known=True))
    book=append_evidence(book,events)
    return path,snapshot,replace(book,active_ids=('open','buy'))


@pytest.mark.parametrize('quantity, expected_cost', [(D(10), None), (D(0), 0)])
def test_history_comparison_without_cost_evidence_only_reports_zero_for_empty_position(tmp_path, quantity, expected_cost):
    from portfolio_app.ledger.account_journal import Journal
    from portfolio_app.ledger.history_commands import history_comparisons
    from portfolio_app.ledger.security_history import SecurityLot
    _, snapshot, book = setup(tmp_path)
    opening = E('unknown-opening', 'opening', '2024-03-01', quantity=quantity,
                lots=(SecurityLot('unknown-lot', quantity, (), date='2024-01-01'),) if quantity else ())
    proposed = replace(book, records=(opening,), active_ids=(opening.id,))
    comparison, = history_comparisons(Journal(), Journal(version=2, securities=(proposed,)),
                                     snapshot.holdings, {book.position_id})
    assert comparison['before_cost'] == D(120)
    assert comparison['after_cost'] == expected_cost


def test_pending_removal_preserves_accepted_partial_fills_but_new_fills_need_review(tmp_path):
    from portfolio_app.ledger.history_commands import remove_transactions
    path, snapshot, book = setup(tmp_path)
    fill = replace(book.records[-1], id='second-fill', sequence=1)
    pending = E('pending-fee', 'fee', '2024-03-01', amount=1, currency='EUR')
    book = append_evidence(book, (fill, pending))
    book = replace(book, active_ids=(*book.active_ids, fill.id))
    save_history(tmp_path, book, expected_journal_revision=None, expected_holdings_revision=snapshot.revision,
                 activate=True, accept_balance_change=True, accept_duplicates=True)
    journal, revision = load_journal(tmp_path)
    candidate = remove_transactions(journal.securities[0], [pending.id])
    saved = save_history(tmp_path, candidate, expected_journal_revision=revision,
                         expected_holdings_revision=read_snapshot(path).revision, activate=True)
    assert effective_holdings(read_snapshot(path).holdings, saved.securities).iloc[0].shares == 14
    third = replace(fill, id='third-fill', sequence=2)
    candidate = append_evidence(saved.securities[0], (third,))
    candidate = replace(candidate, active_ids=(*candidate.active_ids, third.id))
    with pytest.raises(DataError, match='Matching transactions'):
        save_history(tmp_path, candidate, expected_journal_revision=load_journal(tmp_path)[1],
            expected_holdings_revision=read_snapshot(path).revision, activate=True, accept_balance_change=True)


@pytest.mark.parametrize('source', ['manual', 'consors_pdf:invented'])
def test_rejecting_pending_correction_keeps_predecessor_visible_and_editable(tmp_path, source):
    from portfolio_app.ledger.history_commands import correct_transaction, exclude_transactions
    from portfolio_app.ledger.security_history import current_records
    path, snapshot, book = setup(tmp_path)
    book = replace(book, records=tuple(replace(e, source=source) for e in book.records))
    saved = save_history(tmp_path, book, expected_journal_revision=None, expected_holdings_revision=snapshot.revision,
                         activate=True, accept_balance_change=True)
    accepted = saved.securities[0]
    candidate = correct_transaction(accepted, 'buy', quantity=D(3))
    correction = candidate.records[-1].id
    candidate = replace(candidate, active_ids=('open', correction))
    rejected = exclude_transactions(candidate, [correction], accepted_ids=accepted.active_ids)
    assert rejected == exclude_transactions(candidate, [correction], accepted_ids=accepted.active_ids)
    result = save_history(tmp_path, rejected, expected_journal_revision=load_journal(tmp_path)[1],
                          expected_holdings_revision=read_snapshot(path).revision, activate=True)
    assert effective_holdings(read_snapshot(path).holdings, result.securities).iloc[0].shares == 12
    assert [e.id for e in current_records(result.securities[0])] == ['open', 'buy']
    assert correct_transaction(result.securities[0], 'buy', quantity=D(4)).records[-1].quantity == 4
    with pytest.raises(DataError, match='Remove applied'):
        exclude_transactions(accepted, ['buy'], accepted_ids=accepted.active_ids)


def test_activation_reconstructs_without_adding_shares_twice_and_raw_snapshot_remains(tmp_path):
    path,snapshot,book=setup(tmp_path)
    journal=save_history(tmp_path,book,expected_journal_revision=None,expected_holdings_revision=snapshot.revision,
        activate=True,accept_balance_change=True)
    current=read_snapshot(path)
    assert effective_holdings(current.holdings,journal.securities).iloc[0].shares==12
    assert current.holdings.iloc[0].shares==12
    assert len(journal.securities[0].records)==2
    assert 'position_key' in current.holdings
    assert load_journal(tmp_path)[0]==journal
    with pytest.raises(DataError,match='changed'):
        save_history(tmp_path,book,expected_journal_revision=None,expected_holdings_revision=snapshot.revision,activate=True)


def test_incomplete_evidence_persists_and_summary_user_can_still_edit(tmp_path):
    path,snapshot,book=setup(tmp_path)
    book=append_evidence(book,(E('missing','buy',quantity=D(1)),))
    save_history(tmp_path,book,expected_journal_revision=None,expected_holdings_revision=snapshot.revision)
    current=read_snapshot(path)
    assert not load_journal(tmp_path)[0].securities[0].active
    save_position(path,{'shares':'13'},expected_revision=current.revision,position_id='position-0')
    assert effective_holdings(read_snapshot(path).holdings,load_journal(tmp_path)[0].securities).iloc[0].shares==13


def test_discrepancy_requires_explicit_acceptance_and_managed_edits_are_guarded(tmp_path):
    path,snapshot,book=setup(tmp_path)
    book=replace(book,active_ids=('open',))
    with pytest.raises(DataError,match='Resolve'):
        save_history(tmp_path,book,expected_journal_revision=None,expected_holdings_revision=snapshot.revision,activate=True)
    assert not (tmp_path/'account-journal.json').exists()
    save_history(tmp_path,book,expected_journal_revision=None,expected_holdings_revision=snapshot.revision,activate=True,accept_balance_change=True)
    with pytest.raises(DataError,match='History'):
        save_position(path,{'shares':'99'},expected_revision=read_snapshot(path).revision,position_id='position-0')


def test_failed_journal_publish_leaves_source_balance_intact(tmp_path,monkeypatch):
    path,snapshot,book=setup(tmp_path)
    from pathlib import Path
    original=Path.replace
    def fail(self,destination):
        if Path(destination).name=='account-journal.json':
            raise OSError('Synthetic publish failure')
        return original(self,destination)
    monkeypatch.setattr(Path,'replace',fail)
    with pytest.raises(OSError):
        save_history(tmp_path,book,expected_journal_revision=None,expected_holdings_revision=snapshot.revision,activate=True,accept_balance_change=True)
    assert read_snapshot(path).holdings.iloc[0].shares==12
    assert not load_journal(tmp_path)[0].securities


def test_version_one_roundtrip_does_not_claim_migration():
    from portfolio_app.ledger.account_journal import Journal,journal_from_dict
    raw=journal_to_dict(Journal())
    assert 'securities' not in raw and 'capital_history' not in raw
    assert journal_from_dict(raw).version==1


def test_history_backup_restore_preserves_evidence_and_observations(tmp_path):
    directory=tmp_path/'synthetic-source';directory.mkdir()
    path,snapshot,book=setup(directory)
    save_history(directory,book,expected_journal_revision=None,expected_holdings_revision=snapshot.revision,
                 activate=True,accept_balance_change=True)
    from portfolio_app.performance.history_observations import Observation,ObservationStore,save_observations,load_observations
    observations=ObservationStore((Observation('price','price',book.position_id,'2024-01-01',D(10),'EUR'),))
    save_observations(directory,observations,None)
    from portfolio_app.workspace.backup import create_backup,inspect_backup,commit_restore
    archive=create_backup(directory)
    draft=inspect_backup(archive)
    destination=tmp_path/'synthetic-restored'
    commit_restore(draft,destination,directory)
    assert load_journal(destination)[0]==load_journal(directory)[0]
    assert load_observations(destination)[0]==observations


def test_unknown_opening_fifo_cost_can_be_manually_reconciled_without_inventing_lots(tmp_path):
    path,snapshot,book=setup(tmp_path)
    sell=E('sale','sell','2024-03-01',quantity=D(1),price=D(12),currency='EUR',charges_known=True)
    cost=E('cost','cost','2024-03-02',amount=D(110),currency='EUR')
    book=append_evidence(book,(sell,cost))
    book=replace(book,active_ids=(*book.active_ids,'sale','cost'))
    journal=save_history(tmp_path,book,expected_journal_revision=None,expected_holdings_revision=snapshot.revision,
        activate=True,accept_balance_change=True)
    row=effective_holdings(read_snapshot(path).holdings,journal.securities).iloc[0]
    assert row.shares==11 and row.acquisition_price==10
    from portfolio_app.ledger.security_history import replay_securities
    assert not replay_securities(journal.securities).positions[book.position_id].lots[0].exact


def test_applied_position_remains_usable_when_unapplied_evidence_is_added(tmp_path):
    from portfolio_app.performance.personal_performance import coverage_reasons
    from portfolio_app.performance.history_observations import HistoryScope, ObservationStore
    path,snapshot,book=setup(tmp_path)
    journal=save_history(tmp_path,book,expected_journal_revision=None,expected_holdings_revision=snapshot.revision,
        activate=True,accept_balance_change=True)
    scope=HistoryScope((book.position_id,))
    assert not coverage_reasons(journal,scope,ObservationStore(),'2024-01-01','2025-01-01')
    changed=append_evidence(journal.securities[0],(E('draft','note',note='Unapplied synthetic evidence'),))
    assert not coverage_reasons(replace(journal,securities=(changed,)),scope,ObservationStore(),'2024-01-01','2025-01-01')


def test_zero_start_requires_confirmation_and_is_not_a_purchase(tmp_path):
    from portfolio_app.ledger.history_commands import reconstruction_candidate
    path,snapshot,book=setup(tmp_path)
    draft=replace(book,records=(book.records[1],),active_ids=())
    with pytest.raises(DataError,match='Starting holding unknown'):
        reconstruction_candidate(draft,('buy',))
    candidate=reconstruction_candidate(draft,('buy',),starts_at_zero=True)
    opening=candidate.records[-1]
    assert opening.kind=='opening' and opening.quantity==0 and opening.date=='2024-01-31'
    assert opening.source=='confirmed_zero_start'
    assert reconstruction_candidate(candidate,('buy',),starts_at_zero=True)==candidate
    assert not draft.active and not (tmp_path/'account-journal.json').exists()
    with pytest.raises(DataError,match='not both'):
        reconstruction_candidate(book,('open','buy'),starts_at_zero=True)


def test_undated_evidence_cannot_be_reconstructed_from_an_assumed_date(tmp_path):
    from portfolio_app.ledger.history_commands import reconstruction_candidate
    path,snapshot,book=setup(tmp_path)
    draft=replace(book,records=(E('undated','buy',quantity=D(1)),),active_ids=())
    with pytest.raises(DataError,match='Supply dates'):
        reconstruction_candidate(draft,('undated',),starts_at_zero=True)


def test_correction_preserves_authority_precision_and_other_fees(tmp_path):
    from portfolio_app.ledger.history_commands import correct_transaction
    from portfolio_app.ledger.security_history import Charge
    path,snapshot,book=setup(tmp_path)
    original=replace(book.records[1],amount=D('20'),price=D(10),charges=(Charge(D('1.123456'),'USD','2024-02-02'),Charge(D('2.987654'),'EUR',kind='tax')),charges_known=True)
    book=replace(book,records=(book.records[0],original))
    edited=correct_transaction(book,original.id,amount=D('21.000001'),price=None)
    assert edited.active_ids==book.active_ids
    assert edited.records[:len(book.records)]==book.records
    new=edited.records[-1]
    assert new.amount==D('21.000001') and new.charges==original.charges
    assert new.replaces==original.id
    assert correct_transaction(book,original.id,amount=original.amount)==book
    with pytest.raises(DataError,match='latest version'):
        correct_transaction(edited,original.id,note='An obsolete edit')


def test_bulk_removal_retains_evidence_and_does_not_apply_pending_entries(tmp_path):
    from portfolio_app.ledger.history_commands import remove_transactions
    from portfolio_app.ledger.security_history import current_records
    path, snapshot, book = setup(tmp_path)
    journal = save_history(tmp_path, book, expected_journal_revision=None,
        expected_holdings_revision=snapshot.revision)
    pending = journal.securities[0]
    candidate = remove_transactions(pending, ['buy'])
    assert candidate.records[:len(pending.records)] == pending.records
    _, revision = load_journal(tmp_path)
    snapshot = read_snapshot(path)
    saved = save_history(tmp_path, candidate, expected_journal_revision=revision,
        expected_holdings_revision=snapshot.revision)
    assert [e.id for e in current_records(saved.securities[0])] == ['open']
    assert effective_holdings(snapshot.holdings, saved.securities).iloc[0].shares == 12
    with pytest.raises(DataError, match='current transactions'):
        remove_transactions(saved.securities[0], ['buy'])
    with pytest.raises(DataError, match='starting balance'):
        remove_transactions(saved.securities[0], ['open'])


def test_removing_pending_correction_reviews_applied_ancestor_and_keeps_other_pending(tmp_path):
    from portfolio_app.ledger.history_commands import correct_transaction, remove_transactions
    from portfolio_app.ledger.security_history import current_records
    path, snapshot, book = setup(tmp_path)
    save_history(tmp_path, book, expected_journal_revision=None,
        expected_holdings_revision=snapshot.revision, activate=True)
    journal, revision = load_journal(tmp_path)
    snapshot = read_snapshot(path)
    candidate = correct_transaction(journal.securities[0], 'buy', quantity=D(3))
    correction = candidate.records[-1]
    candidate = append_evidence(candidate, (E('pending', 'buy', '2024-04-01', quantity=5, price=10, currency='EUR'),))
    save_history(tmp_path, candidate, expected_journal_revision=revision, expected_holdings_revision=snapshot.revision)
    journal, revision = load_journal(tmp_path)
    candidate = remove_transactions(journal.securities[0], [correction.id])
    assert candidate.active_ids == ('open', candidate.records[-1].id)
    assert candidate.records[-1].kind == 'void'
    with pytest.raises(DataError, match='Resolve'):
        save_history(tmp_path, candidate, expected_journal_revision=revision,
            expected_holdings_revision=snapshot.revision, activate=True)
    assert load_journal(tmp_path)[1] == revision
    saved = save_history(tmp_path, candidate, expected_journal_revision=revision,
        expected_holdings_revision=snapshot.revision, activate=True, accept_balance_change=True)
    assert effective_holdings(snapshot.holdings, saved.securities).iloc[0].shares == 10
    assert [e.id for e in current_records(saved.securities[0])] == ['open', 'pending']
    assert 'pending' not in saved.securities[0].active_ids


def test_bulk_removing_all_trades_keeps_zero_boundary_and_invalid_subset_is_rejected(tmp_path):
    from portfolio_app.ledger.history_commands import reconstruction_candidate, remove_transactions
    path, snapshot, book = setup(tmp_path)
    events = (E('b', 'buy', '2024-02-01', quantity=3, price=10, currency='EUR', charges_known=True),
              E('s', 'sell', '2024-03-01', quantity=1, price=12, currency='EUR', charges_known=True))
    book = replace(book, records=events, active_ids=())
    candidate = reconstruction_candidate(book, ['b', 's'], starts_at_zero=True)
    save_history(tmp_path, candidate, expected_journal_revision=None,
        expected_holdings_revision=snapshot.revision, activate=True, accept_balance_change=True)
    journal, revision = load_journal(tmp_path)
    snapshot = read_snapshot(path)
    candidate = remove_transactions(journal.securities[0], ['b'])
    with pytest.raises(DataError):
        save_history(tmp_path, candidate, expected_journal_revision=revision,
            expected_holdings_revision=snapshot.revision, activate=True, accept_balance_change=True)
    assert load_journal(tmp_path)[1] == revision
    candidate = remove_transactions(journal.securities[0], ['b', 's'])
    assert remove_transactions(journal.securities[0], ['s', 'b']) == candidate
    saved = save_history(tmp_path, candidate, expected_journal_revision=revision,
        expected_holdings_revision=snapshot.revision, activate=True, accept_balance_change=True)
    assert saved.securities[0].active
    assert effective_holdings(snapshot.holdings, saved.securities).iloc[0].shares == 0


def test_removal_requires_accepting_linked_cash_changes(tmp_path):
    from portfolio_app.ledger.account_journal import Account, Event, Journal, save_journal, replay
    from portfolio_app.ledger.history_commands import remove_transactions
    path, snapshot, book = setup(tmp_path)
    journal = Journal(version=2, accounts=(Account('a', 'Invented account'),),
        events=(Event('cash', '2024-01-01', 'cash_open', 'a', 'EUR', D(100)),))
    save_journal(tmp_path, journal, None)
    _, revision = load_journal(tmp_path)
    book = replace(book, account_id='a')
    save_history(tmp_path, book, expected_journal_revision=revision,
        expected_holdings_revision=snapshot.revision, activate=True, accept_cash_change=True)
    journal, revision = load_journal(tmp_path)
    snapshot = read_snapshot(path)
    assert replay(journal).cash[('a', 'EUR')] == 80
    candidate = remove_transactions(journal.securities[0], ['buy'])
    with pytest.raises(DataError, match='linked cash'):
        save_history(tmp_path, candidate, expected_journal_revision=revision,
            expected_holdings_revision=snapshot.revision, activate=True, accept_balance_change=True)
    assert load_journal(tmp_path)[1] == revision
    saved = save_history(tmp_path, candidate, expected_journal_revision=revision,
        expected_holdings_revision=snapshot.revision, activate=True,
        accept_balance_change=True, accept_cash_change=True)
    assert replay(saved).cash[('a', 'EUR')] == 100


def test_removal_does_not_silently_change_other_holding():
    from portfolio_app.ledger.history_commands import remove_transactions, changed_positions
    from portfolio_app.ledger.security_history import SecurityBook
    from portfolio_app.ledger.account_journal import Journal
    opening = E('open', 'opening', '2024-01-01', quantity=1, amount=10, currency='EUR')
    other_open = E('other-open', 'opening', '2024-01-01')
    event = E('transfer', 'transfer', '2024-01-02', quantity=1, other_position_id='other')
    book = SecurityBook('source', 'invented', ('1', '10', 'EUR'), records=(opening,event), active_ids=('open','transfer'))
    destination = SecurityBook('other','invented',('0','',''),records=(other_open,),active_ids=('other-open',))
    journal = Journal(version=2,securities=(book,destination))
    candidate = remove_transactions(book, ['transfer'])
    assert changed_positions(journal, (candidate,)) == {'source', 'other'}


def test_application_records_reconciliation_without_completeness_dates(tmp_path):
    path, snapshot, book = setup(tmp_path)
    journal = save_history(tmp_path, book, expected_journal_revision=None, expected_holdings_revision=snapshot.revision,
        activate=True, accept_balance_change=True)
    review = journal.securities[0].reviews[-1]
    assert review.active_ids == book.active_ids
    assert review.date and not review.complete_from and not review.complete_through


def test_apply_records_the_reviewed_csv_source_and_accepts_the_ledger_discrepancy(tmp_path):
    path, snapshot, book = setup(tmp_path)
    save_history(tmp_path, book, expected_journal_revision=None, expected_holdings_revision=snapshot.revision)
    journal, revision = load_journal(tmp_path)
    draft, = journal.securities
    reviewed = read_snapshot(path)
    path.write_text(path.read_text().replace(',12,10,', ',15,10,'))
    changed = read_snapshot(path)
    candidate = replace(draft, active_ids=book.active_ids)
    with pytest.raises(DataError, match='Reload and review'):
        save_history(tmp_path, candidate, expected_journal_revision=revision,
                     expected_holdings_revision=reviewed.revision, activate=True, accept_balance_change=True)
    assert load_journal(tmp_path)[1] == revision
    accepted = save_history(tmp_path, candidate, expected_journal_revision=revision,
                            expected_holdings_revision=changed.revision, activate=True, accept_balance_change=True)
    assert accepted.securities[0].source_summary == ('15', '10', 'EUR')
    assert effective_holdings(changed.holdings, accepted.securities).iloc[0].shares == 12


@pytest.mark.parametrize('review_context', [
    {'expected_observations_revision': 'superseded'},
    {'expected_reporting_currency': 'USD'},
])
def test_apply_checks_reviewed_conversion_inputs_under_the_workspace_lock(tmp_path, review_context):
    path, snapshot, candidate = setup(tmp_path)
    original = path.read_bytes()
    with pytest.raises(DataError, match='Reload and review'):
        save_history(tmp_path, candidate, expected_journal_revision=None,
                     expected_holdings_revision=snapshot.revision, activate=True, **review_context)
    assert load_journal(tmp_path)[1] is None
    assert path.read_bytes() == original


def test_preview_shares_security_replays_between_costs_and_cash(tmp_path, monkeypatch):
    from portfolio_app.ledger import history_commands
    _, snapshot, book = setup(tmp_path)
    journal, _ = load_journal(tmp_path)
    calls = []
    replay = history_commands.replay_securities

    def counted(books):
        calls.append(books)
        return replay(books)

    monkeypatch.setattr(history_commands, 'replay_securities', counted)
    proposed, (comparison,), changes = history_commands.preview_history_changes(
        journal, (book,), snapshot.holdings, target='EUR', historical=None)
    assert calls == [journal.securities, proposed.securities]
    assert D(comparison['before_quantity']) == D(comparison['after_quantity']) == 12
    assert comparison['before_cost'] == comparison['after_cost'] == 120
    assert not changes


def test_review_and_guarded_save_use_exact_csv_then_applied_journal_balance(tmp_path):
    from portfolio_app.ledger.history_commands import history_comparisons, preview_activation, proposed_journal

    path = tmp_path / 'holdings.csv'
    quantity = D('9007199254740993')
    path.write_text(f'position_key,id,name,shares,acquisition_price,acquisition_currency\np,a,Invented,{quantity},1,EUR\n')
    snapshot = read_snapshot(path)
    journal, revision = load_journal(tmp_path)
    book = book_for(journal, snapshot.holdings.iloc[0])
    for active in (False, True):
        if active:
            # Once applied, a different valid CSV snapshot no longer owns this balance.
            path.write_text(path.read_text().replace(str(quantity), '7'))
            snapshot = read_snapshot(path)
        row = snapshot.holdings.iloc[0]
        for units, cost in ((quantity - 1, quantity), (quantity, quantity - 1), (quantity, quantity)):
            event = E('replacement' if active else 'opening', 'opening', '2024-03-01' if active else '2024-02-01',
                      quantity=units, amount=cost, currency='EUR')
            candidate = append_evidence(book, (event,))
            candidate = replace(candidate, active_ids=(*book.active_ids, event.id))
            proposed = proposed_journal(journal, (candidate,))
            _, preview, _ = preview_activation(journal, candidate, candidate.active_ids, row)
            comparison, = history_comparisons(journal, proposed, snapshot.holdings, {'p'})
            assert D(comparison['before_quantity']) == preview.recorded_quantity == quantity
            assert comparison['before_cost'] == preview.recorded_cost == quantity
            assert D(comparison['after_quantity']) == preview.reconstructed_quantity == units
            assert comparison['after_cost'] == preview.reconstructed_cost == cost
            assert preview.quantity_matches == (quantity == units)
            assert preview.cost_matches == (quantity == cost)
            if units != quantity or cost != quantity:
                with pytest.raises(DataError, match='discrepancy'):
                    save_history(tmp_path, candidate, expected_journal_revision=revision,
                                 expected_holdings_revision=snapshot.revision, activate=True)
            else:
                save_history(tmp_path, candidate, expected_journal_revision=revision,
                             expected_holdings_revision=snapshot.revision, activate=True)
        journal, revision = load_journal(tmp_path)
        book = journal.securities[0]


def test_history_opening_for_missing_catalog_row_has_actionable_error(tmp_path):
    from portfolio_app.ledger.account_journal import Journal
    from portfolio_app.ledger.security_history import opening_defaults

    _, snapshot, book = setup(tmp_path)
    with pytest.raises(DataError, match='selected holding no longer exists'):
        opening_defaults(Journal(version=5, securities=(book,)), book, snapshot.holdings.iloc[:0])


def test_purchase_breakdown_reuses_full_holding_conversion(tmp_path):
    from types import SimpleNamespace
    from portfolio_app.ledger.history_commands import preview_history_changes

    _, snapshot, book = setup(tmp_path)
    journal, _ = load_journal(tmp_path)
    opening, buy = book.records
    book = replace(book, records=(replace(opening, quantity=D(0), amount=D(0)),
                                  replace(buy, currency='USD', quantity=D(12))))
    calls = []

    def conversion(source, target, day):
        calls.append((source, target, day))
        return SimpleNamespace(rate=D('0.9'), observed_on=day)

    _, (item,), _ = preview_history_changes(journal, (book,), snapshot.holdings, target='EUR',
                                            historical=SimpleNamespace(get=conversion))
    assert item['after_purchases'].paid == item['after_cost'] == D(108)
    assert calls == [('USD', 'EUR', buy.date)]
