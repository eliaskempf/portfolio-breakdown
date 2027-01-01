"""Synthetic persistence tests for evidence, atomic activation and recovery."""
from dataclasses import replace
from pathlib import Path
import pytest

from portfolio_app.ledger.account_journal import load_journal
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.ledger.transaction_import_commands import prepare_positions, save_transaction_import
from portfolio_app.ledger.security_history import replay_securities, effective_holdings
from test_csv_transaction_imports import scenario, MAPPING


def setup(directory):
    additions=[dict(position_key=pos,id=asset.lower(),name=asset,account=account,instrument_type='crypto') for (account,asset),pos in MAPPING.items()]
    snapshot=prepare_positions(directory,additions,expected_holdings_revision=None)
    return snapshot


def save(directory,snapshot,**kw):
    rows=scenario()
    return save_transaction_import(directory,rows,MAPPING,expected_journal_revision=None,
        expected_holdings_revision=snapshot.revision,selected_ids=[r.identity for r in rows],starts_at_zero=True,
        accept_reconciliation=True,comparison_date='2024-04-08',**kw)


def test_evidence_then_activation_and_reimport_no_write(tmp_path):
    snapshot=setup(tmp_path)
    evidence=save_transaction_import(tmp_path,scenario(),{},expected_journal_revision=None,expected_holdings_revision=snapshot.revision)
    assert len(evidence.journal.transaction_imports)==7 and not evidence.journal.securities
    journal,revision=load_journal(tmp_path)
    result=save_transaction_import(tmp_path,scenario(),MAPPING,expected_journal_revision=revision,expected_holdings_revision=snapshot.revision,
        selected_ids=[r.identity for r in scenario()],starts_at_zero=True,accept_reconciliation=True,comparison_date='2024-04-08')
    assert all(r.positions for r in result.journal.transaction_imports)
    assert read_snapshot(tmp_path/'holdings.csv').holdings.shares.sum()==0
    assert effective_holdings(read_snapshot(tmp_path/'holdings.csv').holdings,result.journal.securities).shares.sum()>0
    journal,revision=load_journal(tmp_path)
    again=save_transaction_import(tmp_path,scenario(),MAPPING,expected_journal_revision=revision,expected_holdings_revision=snapshot.revision,
        selected_ids=[r.identity for r in scenario()],accept_reconciliation=True,comparison_date='2024-04-08')
    assert load_journal(tmp_path)[1]==revision and again.applied==0


def test_failed_publish_preserves_balances_and_stale_revision(tmp_path,monkeypatch):
    snapshot=setup(tmp_path)
    original=Path.replace
    def fail(self,destination):
        if Path(destination).name=='account-journal.json':
            raise OSError('Invented disk failure')
        return original(self,destination)
    monkeypatch.setattr(Path,'replace',fail)
    with pytest.raises(OSError,match='Invented'):
        save(tmp_path,snapshot)
    assert not load_journal(tmp_path)[0].securities
    assert read_snapshot(tmp_path/'holdings.csv').holdings.shares.sum()==0
    with pytest.raises(DataError,match='changed'):
        save(tmp_path,replace(snapshot,revision='stale'))


def test_backup_restore_v3(tmp_path):
    from portfolio_app.workspace.backup import create_backup,inspect_backup,commit_restore
    source=tmp_path/'source';source.mkdir()
    snapshot=setup(source);save(source,snapshot)
    draft=inspect_backup(create_backup(source))
    destination=tmp_path/'restored'
    commit_restore(draft,destination,source)
    assert load_journal(source)==load_journal(destination)
    assert replay_securities(load_journal(destination)[0].securities).positions['vault'].quantity==0


def test_changed_valuation_evidence_requires_review(tmp_path):
    from portfolio_app.performance.history_observations import save_observations,ObservationStore,Observation
    snapshot=setup(tmp_path)
    save_observations(tmp_path,ObservationStore((Observation('fx','fx','USD/EUR','2024-04-01',1,'USD',target='EUR'),)),None)
    with pytest.raises(DataError,match='Valuation evidence'):
        save(tmp_path,snapshot,expected_observations_revision=None)
    assert not load_journal(tmp_path)[0].securities


def test_manual_followup_preserves_imported_movements(tmp_path):
    from portfolio_app.ledger.history_commands import save_history
    from portfolio_app.ledger.security_history import append_evidence,SecurityEvent
    from decimal import Decimal
    snapshot=setup(tmp_path);save(tmp_path,snapshot)
    journal,revision=load_journal(tmp_path)
    book=next(b for b in journal.securities if b.position_id=='desk')
    event=SecurityEvent('manual-followup','buy','2024-04-09',quantity=Decimal(1),amount=Decimal(18),currency='EUR',charges_known=True)
    candidate=replace(append_evidence(book,(event,)),active_ids=(*book.active_ids,event.id))
    result=save_history(tmp_path,candidate,expected_journal_revision=revision,
        expected_holdings_revision=read_snapshot(tmp_path/'holdings.csv').revision,activate=True,accept_balance_change=True)
    assert result.version==5 and result.transaction_imports==journal.transaction_imports
    assert replay_securities(result.securities).positions['desk'].quantity==3


def test_combined_application_records_reconciliation_audit(tmp_path):
    from portfolio_app.ingestion.csv_transaction_imports import prepare_import
    from portfolio_app.ledger.security_history import security_history_fingerprint
    snapshot = setup(tmp_path)
    rows = scenario()
    preview = prepare_import(load_journal(tmp_path)[0], snapshot.holdings, rows, MAPPING,
                             selected_ids=[r.identity for r in rows], starts_at_zero=True)
    result = save(tmp_path, snapshot)
    for book in result.journal.securities:
        review = book.reviews[-1]
        assert not review.complete_from and not review.complete_through
        assert review.facts_fingerprint == security_history_fingerprint(result.journal, book.position_id)
    # The audit fingerprint still records the connected financial facts.
    companion = next(b for b in result.journal.securities if b.position_id == 'orb')
    changed = replace(companion, records=(*companion.records, replace(companion.records[0], id='invented-correction', source='manual', replaces=companion.records[0].id)))
    journal = replace(result.journal, securities=tuple(changed if b.position_id == 'orb' else b for b in result.journal.securities))
    assert security_history_fingerprint(journal, 'desk') != security_history_fingerprint(result.journal, 'desk')


def test_application_needs_no_completeness_metadata(tmp_path):
    result = save(tmp_path, setup(tmp_path))
    assert all(b.reviews and not b.reviews[-1].complete_from for b in result.journal.securities)


def test_imported_economic_event_removal_includes_every_leg(tmp_path):
    from portfolio_app.ledger.history_commands import remove_transactions
    snapshot = setup(tmp_path)
    result = save(tmp_path, snapshot)
    book = next(b for b in result.journal.securities if b.position_id == 'vault')
    swap = next(e for e in book.records if e.kind == 'swap')
    from portfolio_app.ledger.history_commands import changed_positions
    candidate = remove_transactions(book, [swap.id])
    assert changed_positions(result.journal, (candidate,)) == {'vault', 'orb'}


def test_listing_connection_is_staged_and_applies_with_history(tmp_path):
    from portfolio_app.market.instruments import Instrument
    from portfolio_app.ledger.transaction_import_commands import positions_content
    snapshot = setup(tmp_path)
    before = (tmp_path/'holdings.csv').read_bytes()
    listing = Instrument('AUR-EUR', 'Invented Aurora', kind='CRYPTOCURRENCY', currency='EUR')
    changes = {'aur': listing}
    content = positions_content(before.decode(), snapshot, (), listing_changes=changes)
    assert 'AUR-EUR' in content
    assert (tmp_path/'holdings.csv').read_bytes() == before
    save(tmp_path, snapshot, listing_changes=changes)
    saved = read_snapshot(tmp_path/'holdings.csv').holdings
    assert saved.loc[saved.id.eq('aur'), 'ticker'].eq('AUR-EUR').all()
    assert load_journal(tmp_path)[0].securities


def test_failed_history_publication_rolls_back_staged_listing(tmp_path, monkeypatch):
    from portfolio_app.market.instruments import Instrument
    snapshot = setup(tmp_path)
    before = (tmp_path/'holdings.csv').read_bytes()
    original = Path.replace
    def fail(self, destination):
        if Path(destination).name == 'account-journal.json':
            raise OSError('Invented failure')
        return original(self, destination)
    monkeypatch.setattr(Path, 'replace', fail)
    with pytest.raises(OSError, match='Invented'):
        save(tmp_path, snapshot, listing_changes={'aur': Instrument('AUR-EUR', 'Invented Aurora', kind='CRYPTOCURRENCY')})
    assert (tmp_path/'holdings.csv').read_bytes() == before
    assert not load_journal(tmp_path)[0].securities


def test_reviewed_import_applies_all_legs_without_separate_confirmations(tmp_path):
    from portfolio_app.ingestion.csv_transaction_imports import prepare_import
    snapshot = setup(tmp_path)
    rows = scenario()
    preview = prepare_import(load_journal(tmp_path)[0], snapshot.holdings, rows, MAPPING,
                             selected_ids=[r.identity for r in rows], starts_at_zero=True)
    result = save(tmp_path, snapshot)
    assert all(b.reviews and not b.reviews[-1].complete_from for b in result.journal.securities)
    assert replay_securities(result.journal.securities).positions == replay_securities(preview.journal.securities).positions


def categorized_import(directory):
    from portfolio_app.workspace.storage import revision
    from portfolio_app.ingestion.transaction_csv import read_csv
    (directory/'allocation.yaml').write_text('version: 2\nbuckets:\n'
        '  - {id: root, name: Invented root, target: 1}\n'
        '  - {id: leaf, name: Invented category, parent: root, target: 1}\n')
    (directory/'holdings.csv').write_text('id,name,shares,position_key,account,bucket_id,within_bucket_target\n'
        'existing,Invented existing,1,existing,Portfolio,leaf,0.4\n')
    rows = read_csv('reference,date,type,asset,quantity,amount,currency\n'
        'buy,2024-01-01,buy,AUR,2,20,EUR\nsell,2024-01-02,sell,AUR,2,30,EUR\n')
    options = dict(expected_journal_revision=None, expected_holdings_revision=revision(directory/'holdings.csv'),
        expected_allocation_revision=revision(directory/'allocation.yaml'),
        additions=[dict(position_key='closed',id='aur',name='Invented closed',account='Portfolio',bucket_id='leaf',instrument_type='equity')],
        selected_ids=[r.identity for r in rows], starts_at_zero=True,
        accept_reconciliation=True, comparison_date='2024-01-03')
    return rows, options


@pytest.mark.parametrize('owner', ['leaf', 'root'])
def test_new_closed_import_retains_category_and_existing_targets(tmp_path, owner):
    rows, options = categorized_import(tmp_path)
    options['additions'][0]['bucket_id'] = owner
    before = read_snapshot(tmp_path/'holdings.csv').holdings.iloc[0]
    result = save_transaction_import(tmp_path, rows, {('Portfolio','AUR'):'closed'}, **options)
    holdings = effective_holdings(read_snapshot(tmp_path/'holdings.csv').holdings, result.journal.securities).set_index('position_id')
    assert holdings.loc['closed', 'shares'] == 0
    assert holdings.loc['closed', 'bucket_id'] == owner
    assert holdings.loc['closed', 'instrument_type'] == 'equity'
    assert holdings.loc['existing', 'bucket_id'] == before.bucket_id
    assert holdings.loc['existing', 'within_bucket_target'] == before.within_bucket_target
    assert holdings.loc['existing', 'shares'] == before.shares


@pytest.mark.parametrize('change', ['revision', 'removed'])
def test_changed_or_missing_category_blocks_atomic_application(tmp_path, change):
    from portfolio_app.workspace.storage import revision
    rows, options = categorized_import(tmp_path)
    before = (tmp_path/'holdings.csv').read_bytes()
    if change == 'revision':
        path = tmp_path/'allocation.yaml'
        path.write_text(path.read_text().replace('Invented category', 'Renamed category'))
    else:
        options['expected_allocation_revision'] = revision(tmp_path/'allocation.yaml')
        options['additions'][0]['bucket_id'] = 'missing'
    with pytest.raises(DataError, match='Categories or targets changed|existing categories'):
        save_transaction_import(tmp_path, rows, {('Portfolio','AUR'):'closed'}, **options)
    assert (tmp_path/'holdings.csv').read_bytes() == before
    assert not (tmp_path/'account-journal.json').exists()


def test_new_import_rejects_category_when_allocation_was_removed(tmp_path):
    rows, options = categorized_import(tmp_path)
    (tmp_path/'allocation.yaml').unlink()
    options.pop('expected_allocation_revision')  # Even non-UI callers must validate the category.
    before = (tmp_path/'holdings.csv').read_bytes()
    with pytest.raises(DataError, match='Categories are unavailable'):
        save_transaction_import(tmp_path, rows, {('Portfolio','AUR'):'closed'}, **options)
    assert (tmp_path/'holdings.csv').read_bytes() == before
    assert not (tmp_path/'account-journal.json').exists()


def test_kept_decision_and_new_holding_rollback_together(tmp_path, monkeypatch):
    import portfolio_app.ledger.account_journal as storage
    from portfolio_app.ingestion.transaction_csv import read_csv
    header = 'reference,date,type,asset,quantity,amount,currency'
    def rows(*lines):
        return read_csv('\n'.join((header, *lines)))
    first = rows('a,2024-02-02,buy,AUR,1,10,EUR')
    save_transaction_import(tmp_path, first, {}, expected_journal_revision=None, expected_holdings_revision=None)
    before, stamp = load_journal(tmp_path)
    batch = rows('a,2024-02-02,buy,AUR,1,11,EUR', 'b,2024-03-01,buy,ORB,3,30,EUR')
    options = dict(keep_ids=[batch[0].identity], selected_ids=[batch[1].identity], starts_at_zero=True,
        additions=[dict(position_key='orb', id='orb', name='Invented Orb', account='Portfolio')],
        accept_reconciliation=True, comparison_date='2024-03-02', expected_holdings_revision=None)
    mapping = {('Portfolio','ORB'): 'orb'}
    def fail(*args):
        raise OSError('invented interruption')
    with monkeypatch.context() as patch:
        patch.setattr(storage, 'save_journal', fail)
        with pytest.raises(OSError, match='invented interruption'):
            save_transaction_import(tmp_path, batch, mapping, expected_journal_revision=stamp, **options)
    assert load_journal(tmp_path) == (before, stamp)
    assert not (tmp_path/'holdings.csv').exists()
    result = save_transaction_import(tmp_path, batch, mapping, expected_journal_revision=stamp, **options)
    assert result.applied == 1 and len(result.journal.kept_imports) == 1
    assert set(read_snapshot(tmp_path/'holdings.csv').holdings.position_id) == {'orb'}
    with pytest.raises(DataError, match='changed'):
        save_transaction_import(tmp_path, batch, mapping, expected_journal_revision=stamp, **options)


def test_import_freezes_legacy_position_identity_and_rolls_back_failure(tmp_path, monkeypatch):
    import portfolio_app.ledger.account_journal as storage
    from portfolio_app.ingestion.transaction_csv import read_csv
    path = tmp_path/'holdings.csv'
    original = b'id,name,shares\naur,Invented Aurora,3\n'
    path.write_bytes(original)
    snapshot = read_snapshot(path)
    assert 'position_key' not in snapshot.holdings
    position = snapshot.holdings.position_id.item()
    rows = read_csv('reference,date,type,asset,quantity,amount,currency\na,2024-02-02,buy,AUR,1,10,EUR\n')
    mapping = {('Portfolio', 'AUR'): position}
    options = dict(expected_journal_revision=None, expected_holdings_revision=snapshot.revision)
    def interrupted(*args):
        raise OSError('invented write failure')
    with monkeypatch.context() as patch:
        patch.setattr(storage, 'save_journal', interrupted)
        with pytest.raises(OSError, match='invented write failure'):
            save_transaction_import(tmp_path, rows, mapping, **options)
    assert path.read_bytes() == original and load_journal(tmp_path)[1] is None
    result = save_transaction_import(tmp_path, rows, mapping, **options)
    frozen = read_snapshot(path).holdings
    assert frozen.position_id.tolist() == frozen.position_key.tolist() == [position]
    assert path.read_text().splitlines()[0] == 'id,name,shares,position_key'
    assert frozen.shares.tolist() == [3]
    assert result.journal.transaction_imports[0].positions == (('Portfolio', 'AUR', position),)


@pytest.mark.parametrize('save_draft_first', [False, True])
def test_applying_import_captures_the_reviewed_csv_and_uses_transaction_balances(tmp_path, save_draft_first):
    from portfolio_app.ingestion.transaction_csv import read_csv

    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,position_key,account,shares,acquisition_price,acquisition_currency\n'
                    'invented,Invented,synthetic,Portfolio,5,8.00000000000000001,EUR\n')
    rows = read_csv('reference,date,type,asset,quantity,amount,currency\na,2024-01-12,buy,A,2,16,EUR\n')
    mapping = {('Portfolio', 'A'): 'synthetic'}
    if save_draft_first:
        save_transaction_import(tmp_path, rows, mapping, expected_journal_revision=None,
                                expected_holdings_revision=read_snapshot(path).revision)
        path.write_text(path.read_text().replace('8.00000000000000001', '8.00000000000000002'))
    snapshot = read_snapshot(path)
    result = save_transaction_import(tmp_path, rows, mapping,
                                     expected_journal_revision=load_journal(tmp_path)[1],
                                     expected_holdings_revision=snapshot.revision, selected_ids=[rows[0].identity],
                                     starts_at_zero=True, accept_reconciliation=True, comparison_date='2024-01-13')
    book, = result.journal.securities
    price = '8.00000000000000002' if save_draft_first else '8.00000000000000001'
    assert book.source_exact and book.source_summary == ('5', price, 'EUR')
    assert effective_holdings(snapshot.holdings, (book,)).iloc[0].shares == 2

def test_a_listing_cannot_change_the_product_type_while_importing(tmp_path):
    from portfolio_app.market.instruments import Instrument

    snapshot = setup(tmp_path)
    before = (tmp_path/'holdings.csv').read_bytes()
    with pytest.raises(DataError, match='instrument type'):
        save(tmp_path, snapshot, listing_changes={'aur': Instrument('AUR', 'Synthetic stock', kind='EQUITY')})
    assert (tmp_path/'holdings.csv').read_bytes() == before
    assert not load_journal(tmp_path)[0].securities
