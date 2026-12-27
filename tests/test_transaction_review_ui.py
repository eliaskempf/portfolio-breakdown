"""Synthetic review decisions, with no live data or private portfolio access."""
import pytest
from streamlit.testing.v1 import AppTest

from portfolio_app.ledger.account_journal import load_journal
from portfolio_app.ledger.security_history import replay_securities
from portfolio_app.ingestion.transaction_csv import read_csv
from test_transaction_mapping_ui import set_listing


def launch(directory, content):
    def script(directory, content):
        from pathlib import Path
        import streamlit as st
        from portfolio_app.interface.views.ingestion.csv_transaction_import_ui import render_transaction_import
        st.session_state['import_tx_content'] = ('invented.csv', content)
        render_transaction_import(Path(directory), demo=True)
    return AppTest.from_function(script, args=(str(directory), content)).run()


def button(app, label):
    return next(item for item in app.button if item.label == label)


def purchase_cells(app, index=0):
    import json
    from xml.etree import ElementTree
    widget = [item for item in app.get('bidi_component') if item.proto.component_name == 'purchase_review_table'][index]
    table = ElementTree.fromstring(json.loads(widget.proto.json)['table'])
    return [''.join(cell.itertext()) for cell in table.findall('.//tbody/tr/td')]



def checklist_html(app):
    import json
    widget = next(item for item in app.get('bidi_component') if item.proto.component_name == 'csv_transaction_checklist')
    return json.loads(widget.proto.json)['html']


def exclude_duplicates(app, indices):
    button(app, 'Edit selection').click().run()
    draft = app.session_state['import_tx_parked_review']
    identities = {draft['rows'][i].identity for i in indices}
    assert identities <= draft['similar_rows'].keys()
    draft['excluded_duplicates'] = identities
    button(app, 'Review against portfolio').click().run()


def test_rejected_swaps_reserve_destination_and_reopen_without_placeholders(tmp_path):
    first = b'reference,date,type,asset,quantity,amount,currency\na,2024-01-02,buy,BTC,10,100,EUR\n'
    app = launch(tmp_path,first)
    button(app,'Review against portfolio').click().run()
    button(app,'Apply import').click().run()
    original = (tmp_path/'holdings.csv').read_bytes()
    content = (b'reference,date,type,asset,quantity,amount,currency,received_asset,received_quantity\n'
        b'x,2024-01-03,exchange,BTC,1,10,EUR,ETH,2\ny,2024-01-03,exchange,BTC,1,10,EUR,ETH,2\n')
    app = launch(tmp_path,content)
    button(app,'Review against portfolio').click().run()
    assert not app.exception
    exclude_duplicates(app, [0, 1])
    button(app,'Save exclusions').click().run()
    assert not app.exception and (tmp_path/'holdings.csv').read_bytes() == original
    journal,revision = load_journal(tmp_path)
    assert len(journal.securities) == 2 and not journal.securities[1].active
    reopened = launch(tmp_path,content)
    assert not reopened.exception and not any('missing' in c.value for c in reopened.caption)
    button(reopened,'Review against portfolio').click().run()
    assert not reopened.exception
    assert load_journal(tmp_path) == (journal,revision)
    from portfolio_app.ingestion.csv_transaction_imports import prepare_import
    from portfolio_app.portfolio.positions import read_snapshot
    rows = read_csv(content)
    mapping = {(a,asset):p for r in journal.transaction_imports for a,asset,p in r.positions}
    again = prepare_import(journal,read_snapshot(tmp_path/'holdings.csv').holdings,rows,mapping,
        selected_ids=[r.identity for r in rows])
    assert again.journal == journal and again.applied == 0


def test_new_source_after_rejected_correction_shows_surviving_manual_edit(tmp_path):
    from dataclasses import replace
    from decimal import Decimal
    from portfolio_app.ledger.history_commands import correct_transaction, save_history
    from portfolio_app.portfolio.positions import read_snapshot
    from portfolio_app.ledger.transaction_import_commands import save_transaction_import
    header = 'reference,date,type,asset,quantity,amount,currency\n'
    original = header+'a,2024-01-02,buy,BTC,10,100,EUR\n'
    app = launch(tmp_path,original.encode())
    button(app,'Review against portfolio').click().run()
    button(app,'Apply import').click().run()
    journal,revision = load_journal(tmp_path)
    source = journal.transaction_imports[0]
    candidate = correct_transaction(journal.securities[0],source.id,quantity=Decimal(11))
    edited = candidate.records[-1]
    candidate = replace(candidate,active_ids=tuple(i for i in candidate.active_ids if i!=source.id)+(edited.id,))
    save_history(tmp_path,candidate,expected_journal_revision=revision,
        expected_holdings_revision=read_snapshot(tmp_path/'holdings.csv').revision,activate=True,accept_balance_change=True)
    journal,revision = load_journal(tmp_path)
    pending = read_csv(header+'a,2024-01-02,buy,BTC,10,102,EUR\n')
    mapping = {(a,asset):p for a,asset,p in source.positions}
    save_transaction_import(tmp_path,pending,mapping,expected_journal_revision=revision,
        expected_holdings_revision=read_snapshot(tmp_path/'holdings.csv').revision,
        correction_ids=[pending[0].identity],excluded_ids=[pending[0].identity],
        accept_reconciliation=True,comparison_date='2024-01-03')
    app = launch(tmp_path,(header+'a,2024-01-02,buy,BTC,10,103,EUR\n').encode())
    assert not app.exception
    assert any('replaces your later edit' in item.value for item in app.warning)
    assert not any('restores a transaction' in item.value for item in app.warning)
    assert any('11' in table.value.to_string() for table in app.table)


def test_full_export_with_only_kept_and_already_applied_rows_finishes_review(tmp_path):
    header = 'reference,date,type,asset,quantity,amount,currency\n'
    original = header + 'a,2024-01-02,buy,BTC,1,10,EUR\nb,2024-01-03,buy,BTC,2,20,EUR\n'
    app = launch(tmp_path, original.encode())
    button(app, 'Review against portfolio').click().run()
    button(app, 'Apply import').click().run()
    before, revision = load_journal(tmp_path)
    app = launch(tmp_path, original.replace(',10,', ',11,').encode())
    next(w for w in app.radio if w.label == 'Source decision').set_value('Keep current').run()
    button(app, 'Review against portfolio').click().run()
    assert not app.exception
    assert button(app, 'Save decisions')
    button(app, 'Edit selection').click().run()
    assert (before, revision) == load_journal(tmp_path)
    button(app, 'Review against portfolio').click().run()
    button(app, 'Save decisions').click().run()
    saved, after = load_journal(tmp_path)
    assert after != revision and saved.securities == before.securities
    assert len(saved.kept_imports) == 1


def test_reloading_changed_portfolio_requires_fresh_source_choice(tmp_path):
    from portfolio_app.ledger.transaction_import_commands import save_transaction_import
    from portfolio_app.portfolio.positions import read_snapshot
    header = 'reference,date,type,asset,quantity,amount,currency\n'
    original = header + 'a,2024-01-02,buy,BTC,1,10,EUR\n'
    save_transaction_import(tmp_path, read_csv(original), {}, expected_journal_revision=None,
                            expected_holdings_revision=None)
    app = launch(tmp_path, original.replace(',10,', ',11,').encode())
    next(w for w in app.radio if w.label == 'Source decision').set_value('Keep current').run()
    assert button(app, 'Save decisions')
    baseline, stamp = load_journal(tmp_path)
    revised = read_csv(original.replace(',10,', ',12,'))
    save_transaction_import(tmp_path, revised, {}, expected_journal_revision=stamp,
                            expected_holdings_revision=read_snapshot(tmp_path/'holdings.csv').revision,
                            correction_ids=[revised[0].identity])
    app.run()
    button(app, 'Reload transaction review').click().run()
    assert not app.exception
    assert next(w for w in app.radio if w.label == 'Source decision').value is None
    assert button(app, 'Save upload for later').disabled
    assert load_journal(tmp_path)[0].kept_imports == baseline.kept_imports == ()


def test_matching_holdings_preview_then_confirm_without_blanket_checkboxes(tmp_path):
    (tmp_path/'holdings.csv').write_text('id,name,ticker,instrument_type,shares,acquisition_price,acquisition_currency\n'
        'invented-btc,Bitcoin,BTC-EUR,crypto,2,50,EUR\n')
    original = (tmp_path/'holdings.csv').read_bytes()
    app = launch(tmp_path, b'reference,date,type,asset,quantity,amount,currency\nb,2024-01-02,buy,BTC,2,100,EUR\n')
    assert not app.exception
    assert not app.checkbox
    assert not any(b.label.startswith('Apply') for b in app.button)
    button(app, 'Review against portfolio').click().run()
    assert not app.exception
    assert purchase_cells(app) == ['2', '€100.00', '€50.00']
    assert any(message.value == 'Units and cost match' for message in app.success)
    assert not any(s.label.startswith('Holding ·') for s in app.get('dialog')[0].selectbox)
    assert not button(app, 'Apply import').disabled
    assert (tmp_path/'holdings.csv').read_bytes() == original
    assert not load_journal(tmp_path)[0].securities
    button(app, 'Apply import').click().run()
    assert not app.exception
    journal = load_journal(tmp_path)[0]
    assert sum(s.quantity for s in replay_securities(journal.securities).positions.values()) == 2
    assert not journal.securities[0].reviews[-1].complete_from


def test_earlier_holdings_require_explicit_starting_inventory(tmp_path):
    app = launch(tmp_path, b'reference,date,type,asset,quantity,amount,currency\nb,2024-01-02,buy,BTC,2,100,EUR\n')
    next(s for s in app.radio if s.label.startswith('Starting balance ·')).set_value('Earlier holdings').run()
    assert not app.exception
    assert not any(b.label.startswith('Apply') for b in app.button)
    assert any('Record the earlier starting balance' in message.value for message in app.caption)
    assert button(app, 'Review against portfolio').disabled
    assert not (tmp_path/'holdings.csv').exists()


@pytest.mark.parametrize('decision,quantity', [('keep',2), ('exclude',1)])
def test_similar_rows_default_to_keep_and_can_be_excluded(tmp_path, decision, quantity):
    content = (b'reference,date,type,asset,quantity,amount,currency\n'
        b'a,2024-01-02,buy,BTC,1,100,EUR\nb,2024-01-02,buy,BTC,1,100,EUR\n')
    app = launch(tmp_path, content)
    assert not app.exception
    button(app, 'Review against portfolio').click().run()
    assert not app.exception
    assert not button(app, 'Apply import').disabled
    if decision == 'exclude':
        exclude_duplicates(app, [1])
    assert not app.exception
    assert not button(app, 'Apply import').disabled
    button(app, 'Apply import').click().run()
    assert not app.exception
    journal = load_journal(tmp_path)[0]
    assert len(journal.transaction_imports) == 2
    assert sum(s.quantity for s in replay_securities(journal.securities).positions.values()) == quantity
    from portfolio_app.performance.history_observations import HistoryScope, Observation, ObservationStore
    from portfolio_app.performance.personal_performance import calculate_history
    identity = journal.securities[0].position_id
    obs = ObservationStore((Observation('invented-close', 'price', identity, '2025-01-02', 110, 'EUR'),))
    result = calculate_history(journal, HistoryScope((identity,)), obs, '2024-01-01', '2025-01-02')
    assert result.total_gain == 10*quantity and result.time_weighted == pytest.approx(.1)


def test_all_excluded_new_asset_retains_decision_without_creating_a_holding(tmp_path):
    content = (b'reference,date,type,asset,quantity,amount,currency\n'
        b'a,2024-01-02,buy,BTC,1,100,EUR\nb,2024-01-02,buy,BTC,1,100,EUR\n')
    app = launch(tmp_path, content)
    button(app, 'Review against portfolio').click().run()
    exclude_duplicates(app, [0, 1])
    assert not app.exception
    button(app, 'Save exclusions').click().run()
    assert not app.exception
    assert not (tmp_path/'holdings.csv').exists()
    journal, revision = load_journal(tmp_path)
    assert len(journal.transaction_imports) == 2 and not journal.securities[0].active
    assert len(journal.securities[0].active_ids) == 2
    reopened = launch(tmp_path, content)
    assert not reopened.exception
    button(reopened, 'Review against portfolio').click().run()
    assert not reopened.exception
    assert any(c.value == 'No new transactions selected' for c in reopened.caption)
    assert load_journal(tmp_path)[1] == revision


def test_upload_checklist_displays_both_exchange_legs(tmp_path):
    app = launch(tmp_path, b'reference,date,type,asset,quantity,amount,currency,received_asset,received_quantity\n'
        b'b,2024-01-01,buy,AUR,10,100,EUR,,\nx,2024-01-02,exchange,AUR,2,25,EUR,ORB,4\n')
    assert not any(s.label == 'Show transactions for' for s in app.selectbox)
    assert not app.exception
    assert '<td>AUR</td>' in checklist_html(app) and '<td>AUR → ORB</td>' in checklist_html(app)
    button(app, 'Review against portfolio').click().run()
    assert not app.exception
    assert len(purchase_cells(app)) == 6
    assert not any(s.label == 'Holding to review' for s in app.selectbox)
    assert not load_journal(tmp_path)[0].securities
    assert not button(app, 'Apply import').disabled


def test_similar_entries_are_one_group_and_exclusions_recompute_balances(tmp_path):
    content = (b'reference,date,type,asset,quantity,amount,currency\n'
        b'a,2024-01-02,buy,BTC,1,100,EUR\nb,2024-01-02,buy,BTC,1,100,EUR\nc,2024-01-02,buy,BTC,1,100,EUR\n')
    app = launch(tmp_path, content)
    button(app, 'Review against portfolio').click().run()
    assert not app.exception
    assert any('Possible duplicate.' in c.value for c in app.caption)
    assert purchase_cells(app)[0] == '— → 3'
    exclude_duplicates(app, [1])
    assert not app.exception
    assert purchase_cells(app)[0] == '— → 2'
    assert not button(app, 'Apply import').disabled
    button(app, 'Apply import').click().run()
    assert not app.exception
    positions = replay_securities(load_journal(tmp_path)[0].securities).positions
    assert sum(s.quantity for s in positions.values()) == 2


def test_internal_references_never_appear_in_review_tables_or_choices(tmp_path):
    first, second = 'a1'*32, 'b2'*32
    content = ('reference,date,type,asset,quantity,amount,currency\n'
        f'{first},2024-01-02,buy,BTC,1,100,EUR\n{second},2024-01-02,buy,BTC,1,100,EUR\n').encode()
    app = launch(tmp_path, content)
    button(app, 'Review against portfolio').click().run()
    assert not app.exception
    visible = []
    for frame in app.dataframe:
        assert 'Reference' not in frame.value.columns
        assert 'position_id' not in frame.value.columns
        visible.append(frame.value.to_string())
    for field in [*app.selectbox, *app.multiselect]:
        visible.extend(field.options)
    assert not any(first in text or second in text for text in visible)
    button(app, 'Edit selection').click().run()
    html = checklist_html(app)
    assert first not in html and second not in html and 'Possible duplicate.' in html


def test_name_edit_survives_listing_change_and_destination_switch(tmp_path):
    (tmp_path/'holdings.csv').write_text('id,name,ticker,instrument_type,shares\ninvented-existing,Bitcoin,BTC-EUR,crypto,2\n')
    app = launch(tmp_path, b'reference,date,type,asset,quantity,amount,currency\nb,2024-01-02,buy,ETH,1,100,EUR\n')
    next(t for t in app.text_input if t.label == 'Name · ETH').set_value('Invented coin holding').run()
    set_listing(app, 'ETH', 'ETH-USD')
    assert next(t for t in app.text_input if t.label == 'Name · ETH').value == 'Invented coin holding'
    holding = next(s for s in app.selectbox if s.label == 'Holding · ETH')
    assert holding.options[0] == 'New position'
    assert not any(s.label.startswith('Destination ·') for s in app.selectbox)
    from portfolio_app.portfolio.positions import read_snapshot
    existing = read_snapshot(tmp_path/'holdings.csv').holdings.position_id.iloc[0]
    holding.set_value(existing).run()
    assert not app.exception
    assert not any(t.label == 'Name · ETH' for t in app.text_input)
    next(s for s in app.selectbox if s.label == 'Holding · ETH').set_value('').run()
    assert not app.exception
    assert next(t for t in app.text_input if t.label == 'Name · ETH').value == 'Invented coin holding'


def test_automatic_name_follows_listing_until_user_edits_it(tmp_path):
    app = launch(tmp_path, b'reference,date,type,asset,quantity,amount,currency\nb,2024-01-02,buy,BTC,1,100,EUR\n')
    set_listing(app, 'BTC', '')
    assert next(t for t in app.text_input if t.label == 'Name · BTC').value == 'BTC'
    set_listing(app, 'BTC', 'BTC-EUR')
    assert next(t for t in app.text_input if t.label == 'Name · BTC').value == 'Bitcoin'


def test_pdf_provenance_is_a_readable_source_label():
    from portfolio_app.interface.views.history.history_ui import _source_label
    assert _source_label('consors_pdf:'+'a1'*32) == 'PDF import'
    assert _source_label('legacy:'+'b2'*16) == 'Imported purchase history'
    assert _source_label('c3'*32) == 'Recorded history'


def test_saved_import_selector_hides_ledger_identifiers(tmp_path):
    from test_csv_transaction_imports import row
    from portfolio_app.ingestion.transaction_csv import normalize
    from portfolio_app.ledger.transaction_import_commands import save_transaction_import
    secret = 'a1'*32
    original = row(1, gross_amount='10', currency='EUR')
    item = normalize({**original.raw, 'source_id':secret})
    save_transaction_import(tmp_path, [item], {}, expected_journal_revision=None, expected_holdings_revision=None)
    def script(directory):
        from pathlib import Path
        from portfolio_app.interface.views.ingestion.csv_transaction_import_ui import render_transaction_import
        render_transaction_import(Path(directory), demo=True)
    app = AppTest.from_function(script, args=(str(tmp_path),)).run()
    next(r for r in app.radio if r.label == 'Transactions').set_value('Saved imports').run()
    assert not app.exception
    selector = next(s for s in app.selectbox if s.label == 'Import')
    assert selector.options == ['Saved transactions 1 · 2024-04-01 – 2024-04-01']
    assert all(secret not in frame.value.to_string() for frame in app.dataframe)


def test_checkpoint_review_hides_internal_position_keys(tmp_path):
    import csv
    from io import StringIO
    from test_inventory_imports import row, estimate
    from portfolio_app.ingestion.transaction_csv import FIELDS_V2
    stream = StringIO()
    writer = csv.DictWriter(stream, fieldnames=FIELDS_V2)
    writer.writeheader(); writer.writerow(row('balance', **estimate()).facts)
    app = launch(tmp_path, stream.getvalue().encode())
    button(app, 'Review against portfolio').click().run()
    assert not app.exception
    assert any('checkpoint_units' in frame.value for frame in app.dataframe)
    for frame in app.dataframe:
        assert 'position_id' not in frame.value.columns and 'Reference' not in frame.value.columns
        assert 'csv-position-' not in frame.value.to_string()


def test_reload_preserves_deferred_rows_and_resets_balance_acceptance(tmp_path):
    import csv
    from io import StringIO
    from test_inventory_imports import row, estimate
    from portfolio_app.ingestion.transaction_csv import FIELDS_V2

    from portfolio_app.portfolio.positions import read_snapshot

    holdings = tmp_path/'holdings.csv'
    holdings.write_text('id,name,shares\nother,Invented holding,0\n')
    stream = StringIO()
    writer = csv.DictWriter(stream, fieldnames=FIELDS_V2)
    writer.writeheader()
    writer.writerows([row('balance', **estimate()).facts, row('later', asset_id='BRN', **estimate()).facts])
    app = launch(tmp_path, stream.getvalue().encode())
    draft = app.session_state['import_tx_parked_review']
    deferred = {draft['rows'][1].identity}
    draft['skipped_transactions'] = deferred
    button(app, 'Review against portfolio').click().run()
    confirm = next(c for c in app.checkbox if c.label == 'Accept the displayed replacement balances')
    confirm.check().run()
    assert not button(app, 'Apply import').disabled
    (tmp_path/'allocation.yaml').write_text('version: 2\nbuckets: []\n')
    app.run()
    button(app, 'Reload transaction review').click().run()
    button(app, 'Review against portfolio').click().run()
    assert not app.exception
    assert app.session_state['import_tx_review']['skipped_transactions'] == deferred
    assert button(app, 'Apply import').disabled
    next(c for c in app.checkbox if c.label == 'Accept the displayed replacement balances').check().run()
    button(app, 'Edit selection').click().run()
    asset = draft['rows'][0].facts['asset_id']
    next(s for s in app.selectbox if s.label == f'Holding · {asset}').set_value(
        read_snapshot(holdings).holdings.position_id.iloc[0]).run()
    button(app, 'Review against portfolio').click().run()
    assert not app.exception
    assert app.session_state['import_tx_review']['skipped_transactions'] == deferred
    assert button(app, 'Apply import').disabled


@pytest.mark.parametrize('source', ['manual', 'consors_pdf:invented', 'transaction_csv_v3'])
def test_partial_fills_use_same_review_for_every_source(tmp_path, source):
    from dataclasses import replace
    from portfolio_app.ledger.account_journal import Journal, save_journal
    from portfolio_app.ingestion.csv_transaction_imports import event_for
    from portfolio_app.ledger.history_commands import book_for
    from portfolio_app.portfolio.positions import read_snapshot
    from test_history_ui import launch as history_app
    content = (b'reference,date,type,asset,quantity,amount,currency\n'
        b'buy,2024-01-01,buy,AUR,6,60,EUR\n'
        b's1,2024-01-02,sell,AUR,2,30,EUR\ns2,2024-01-02,sell,AUR,2,30,EUR\ns3,2024-01-02,sell,AUR,2,30,EUR\n')
    csv_dir, history_dir = tmp_path/'csv', tmp_path/'history'
    for directory in (csv_dir, history_dir):
        directory.mkdir()
        (directory/'holdings.csv').write_text('id,name,ticker,shares\naur,Aurora,AUR,0\n')
    imported = launch(csv_dir, content)
    button(imported, 'Review against portfolio').click().run()
    assert not imported.exception
    row = read_snapshot(history_dir/'holdings.csv').holdings.iloc[0]
    entries = read_csv(content)
    mapping = {pair:row.position_id for entry in entries for pair in entry.pairs}
    records = tuple(replace(event_for(entry, mapping), source=source) for entry in entries)
    book = replace(book_for(Journal(), row), records=records)
    from portfolio_app.ingestion.transaction_csv import ImportReceipt
    receipts = tuple(ImportReceipt(entry.identity, entry.raw, entry.facts,
        positions=tuple((a, asset, row.position_id) for a,asset in entry.pairs)) for entry in entries) if source.startswith('transaction_csv_v') else ()
    save_journal(history_dir, Journal(version=5, securities=(book,), transaction_imports=receipts), None)
    ordinary = history_app(history_dir)
    button(ordinary, 'Review against portfolio').click().run()
    assert not ordinary.exception
    assert purchase_cells(imported) == purchase_cells(ordinary)
    for app in (imported, ordinary):
        assert not any(s.label.startswith('Resolve match') for s in app.selectbox)
        choices = [m for m in app.multiselect if m.label.startswith('Keep transactions')]
        if app is imported:
            assert not choices and any('Possible duplicate.' in c.value for c in app.caption)
        else:
            assert not choices and any('3 similar transactions' in c.value for c in app.caption)
        assert not button(app, 'Apply import' if app is imported else 'Apply history').disabled
        review = app.get('dialog')[0] if app is imported else app
        assert not review.radio
    button(ordinary, 'Apply history').click().run()
    assert not ordinary.exception
    assert next(iter(replay_securities(load_journal(history_dir)[0].securities).positions.values())).quantity == 0


def test_new_holding_zero_is_not_reconciliation_evidence(tmp_path):
    content = (b'reference,date,type,asset,quantity,amount,currency\n'
        b'buy,2024-01-01,buy,AUR,4,40,EUR\n'
        b's1,2024-01-02,sell,AUR,2,30,EUR\ns2,2024-01-02,sell,AUR,2,30,EUR\n')
    app = launch(tmp_path, content)
    button(app, 'Review against portfolio').click().run()
    assert not app.exception
    assert purchase_cells(app) == ['— → 0', '— → €0.00', '—']
    assert not any(message.value == 'Quantities match' for message in app.info)
    assert any('Possible duplicate' in c.value for c in app.caption)


def test_back_from_review_retains_mapping_and_does_not_save(tmp_path):
    app = launch(tmp_path, b'reference,date,type,asset,quantity,amount,currency\nb,2024-01-02,buy,BTC,2,100,EUR\n')
    next(t for t in app.text_input if t.label == 'Name · BTC').set_value('Invented name').run()
    button(app, 'Review against portfolio').click().run()
    button(app, 'Edit selection').click().run()
    assert not app.exception
    assert next(t for t in app.text_input if t.label == 'Name · BTC').value == 'Invented name'
    assert not (tmp_path/'holdings.csv').exists()
    assert not load_journal(tmp_path)[0].transaction_imports


def test_review_rejects_concurrent_portfolio_change(tmp_path):
    app = launch(tmp_path, b'reference,date,type,asset,quantity,amount,currency\nb,2024-01-02,buy,BTC,2,100,EUR\n')
    button(app, 'Review against portfolio').click().run()
    (tmp_path/'holdings.csv').write_text('id,name,shares\ninvented,Invented,1\n')
    app.run()
    assert not app.exception
    assert not any(b.label.startswith('Apply') for b in app.button)
    assert button(app, 'Reload transaction review')
    assert not load_journal(tmp_path)[0].transaction_imports


def test_invalid_reconstruction_can_return_to_import_without_writes(tmp_path):
    app = launch(tmp_path, b'reference,date,type,asset,quantity,amount,currency\ns,2024-01-02,sell,BTC,2,100,EUR\n')
    button(app, 'Review against portfolio').click().run()
    assert not app.exception
    assert app.warning
    assert not any(b.label.startswith('Apply') for b in app.button)
    button(app, 'Edit selection').click().run()
    assert not app.exception
    assert any(s.label == 'Holding · BTC' for s in app.selectbox)
    assert not (tmp_path/'holdings.csv').exists()
    assert not load_journal(tmp_path)[0].transaction_imports


def test_changing_reviewed_entries_updates_batch_and_invalidates_old_apply(tmp_path):
    app = launch(tmp_path, b'reference,date,type,asset,quantity,amount,currency\n'
        b'a,2024-01-01,buy,AUR,1,10,EUR\nb,2024-01-01,buy,AUR,1,10,EUR\nc,2024-01-01,buy,ORB,1,10,EUR\n')
    button(app, 'Review against portfolio').click().run()
    original = purchase_cells(app)
    original_apply = button(app, 'Apply import').proto.id
    exclude_duplicates(app, [1])
    assert not app.exception
    assert purchase_cells(app) != original
    assert button(app, 'Apply import').proto.id != original_apply
    assert not load_journal(tmp_path)[0].securities


def test_save_only_keep_decisions_with_other_rows_deselected(tmp_path):
    from portfolio_app.ledger.transaction_import_commands import save_transaction_import
    header = 'reference,date,type,asset,quantity,amount,currency\n'
    base = header + 'a,2024-01-02,buy,BTC,1,10,EUR\n'
    saved = save_transaction_import(tmp_path, read_csv(base), {}, expected_journal_revision=None,
                                    expected_holdings_revision=None).journal
    incoming = base.replace(',10,', ',11,') + 'b,2024-01-03,buy,BTC,1,20,EUR\n'
    app = launch(tmp_path, incoming.encode())
    next(w for w in app.radio if w.label == 'Source decision').set_value('Keep current').run()
    assert any(c.value == 'Keep on save · 1' for c in app.caption)
    button(app, 'Review against portfolio').click().run()
    draft = app.session_state['import_tx_review']
    draft['skipped_transactions'] = {r.identity for r in draft['rows'] if r.key[1] == 'b'}
    app.run()
    button(app, 'Save decisions').click().run()
    journal, _ = load_journal(tmp_path)
    assert not app.exception and journal.transaction_imports == saved.transaction_imports
    assert len(journal.kept_imports) == 1 and journal.securities == saved.securities
    assert not (tmp_path/'holdings.csv').exists()


def test_versioned_csv_review_displays_the_supplied_event_reference(tmp_path):
    content = (b'schema_version,source_id,event_id,timestamp_utc,event_type,account_id,asset_id,quantity,gross_amount,currency,fee_amount\n'
               b'1,Sample depot,TICKET-8,2024-01-03T10:00:00Z,buy,Demo,TEST,4,50,GBP,0\n')
    app = launch(tmp_path, content)
    assert not app.exception
    assert '<th scope="col">Source</th>' in checklist_html(app)
    assert 'TICKET-8' not in checklist_html(app)
    def details(content):
        from portfolio_app.ingestion.transaction_csv import read_csv
        from portfolio_app.interface.views.ingestion.transaction_review_ui import _source_detail
        _source_detail(read_csv(content)[0])
    detail = AppTest.from_function(details, args=(content,)).run()
    assert detail.code[0].value == 'TICKET-8'


def test_upload_table_distinguishes_small_unknown_and_zero_fees(tmp_path):
    content = (b'reference,date,type,asset,quantity,amount,currency,fee,fee_currency\n'
               b'a,2024-01-02,buy,AUR,1,7.123456,EUR,0.0009,EUR\n'
               b'b,2024-01-03,buy,AUR,1,8,EUR,,EUR\n'
               b'c,2024-01-04,buy,AUR,1,9,EUR,0,EUR\n')
    app = launch(tmp_path, content)
    assert not app.exception
    html = checklist_html(app)
    for cells in ('<td>€7.12</td><td>&lt; €0.01</td>', '<td>€8.00</td><td>Unknown</td>',
                  '<td>€9.00</td><td>€0.00</td>'):
        assert cells in html


def test_review_now_and_review_later_apply_the_same_purchase_and_reward(tmp_path):
    """Both cost views must produce the same lots, including estimated purchases."""
    from decimal import Decimal
    from test_history_ui import launch as history_app

    content = (b'reference,date,type,asset,quantity,amount,currency,fee,estimated\n'
               b'b,2024-01-02,buy,AUR,10,100,EUR,0,yes\n'
               b'r,2024-02-02,income,AUR,2,30,EUR,0,no\n')
    results = []
    for route in ('import', 'history'):
        directory = tmp_path / route
        directory.mkdir()
        (directory / 'holdings.csv').write_text(
            'id,name,ticker,shares,acquisition_price,acquisition_currency\n'
            'aur,Aurora,AUR,10,10,EUR\n')
        app = launch(directory, content)
        if route == 'history':
            button(app, 'Save upload for later').click().run()
            assert not app.exception
            app = history_app(directory)
        button(app, 'Review against portfolio').click().run()
        assert not app.exception
        assert purchase_cells(app) == [
            '10 → 12 (+2)', '€100.00 → €130.00 (+€30.00)', '€10.00 → €10.83 (+€0.83)']
        assert any('Purchase cost includes an estimated price. · 2024-01-02' in c.value for c in app.caption)
        section = next(e for e in app.expander if e.label == 'Purchased units only')
        assert not section.proto.expanded
        app.session_state[section.key] = True
        app.run()
        assert not app.exception
        assert purchase_cells(app, 1) == ['Unknown → 10', 'Unknown → €100.00', 'Unknown → €10.00']
        assert any(w.value == 'Quantity mismatch · 10 → 12' for w in app.warning)
        assert not replay_securities(load_journal(directory)[0].securities).positions
        button(app, 'Apply ' + route).click().run()
        assert not app.exception
        state, = replay_securities(load_journal(directory)[0].securities).positions.values()
        assert state.quantity == Decimal(12)
        assert [Decimal(part['amount']) for part in state.costs] == [Decimal(100), Decimal(30)]
        assert state.lots[0].estimated
        results.append(state)
    assert results[0] == results[1]


@pytest.mark.parametrize('later', [False, True])
def test_unpriced_reward_warns_even_when_units_match_and_purchases_are_known(tmp_path, later):
    from test_history_ui import launch as history_app

    (tmp_path/'holdings.csv').write_text(
        'id,name,ticker,shares,acquisition_price,acquisition_currency\naur,Aurora,AUR,12,10,EUR\n')
    app = launch(tmp_path, b'reference,date,type,asset,quantity,amount,currency\n'
                 b'b,2024-01-02,buy,AUR,10,100,EUR\nr,2024-02-02,income,AUR,2,,\n')
    if later:
        button(app, 'Save upload for later').click().run()
        app = history_app(tmp_path)
    button(app, 'Review against portfolio').click().run()
    assert not app.exception
    assert purchase_cells(app) == ['12', '€120.00 → Unknown', '€10.00 → Unknown']
    assert any(w.value == 'Units match · cost becomes unknown' for w in app.warning)
    assert not app.success
