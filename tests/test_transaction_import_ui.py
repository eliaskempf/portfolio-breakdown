"""Synthetic history presentation keeps non-cash evidence visible."""
from streamlit.testing.v1 import AppTest
from test_transaction_import_commands import setup,save
from test_transaction_mapping_ui import listing_value


def test_saved_source_labels_use_explicit_names_and_keep_separate_identifiers():
    from types import SimpleNamespace
    from portfolio_app.interface.views.ingestion.csv_transaction_import_ui import _saved_source_labels
    def receipt(source, explicit=True, day='2026-03-10'):
        return SimpleNamespace(raw={'source_id': source} if explicit else {},
                               facts={'source_id': source, 'effective_date': day})

    labels = _saved_source_labels([receipt('Érable Statement'), receipt('Birch Q2 2026'),
        receipt('transactions', False), receipt('deadbeef'), receipt('ACCT-123456'),
        receipt('Legacy', False), receipt('Érable Statement', day='2026-01-15'),
        receipt('Saved transactions 3'), receipt('Broker 2')])
    assert labels['Érable Statement'] == 'Érable Statement · 2026-01-15 – 2026-03-10'
    assert labels['Birch Q2 2026'] == 'Birch Q2 2026 · 2026-03-10 – 2026-03-10'
    assert labels['Broker 2'] == 'Broker 2 · 2026-03-10 – 2026-03-10'
    assert labels['Saved transactions 3'].startswith('Saved transactions 3 (CSV source) ·')
    assert len(set(labels.values())) == len(labels)
    for number, source in enumerate(('transactions', 'deadbeef', 'ACCT-123456', 'Legacy'), 3):
        assert labels[source].startswith(f'Saved transactions {number} ·')


def category_import_app(directory):
    from pathlib import Path
    import streamlit as st
    from portfolio_app.interface.views.ingestion.csv_transaction_import_ui import render_transaction_import
    from portfolio_app.interface.views.ingestion.import_ui import finish_import
    finish_import()
    st.session_state['import_tx_content'] = ('invented.csv',
        b'reference,date,type,asset,quantity,amount,currency\n'
        b'b,2024-01-01,buy,AUR,2,20,EUR\ns,2024-01-02,sell,AUR,2,30,EUR\n')
    render_transaction_import(Path(directory), demo=True)


def test_rejected_apply_keeps_the_review_available_for_retry(tmp_path, monkeypatch):
    from portfolio_app.interface.views.ingestion import csv_transaction_import_ui
    from portfolio_app.portfolio.holdings import DataError
    from portfolio_app.ledger.account_journal import load_journal

    def reject_save(*args, **kwargs):
        raise DataError('Invented write failure')

    app = AppTest.from_function(category_import_app, args=(str(tmp_path),)).run()
    next(b for b in app.button if b.label == 'Review against portfolio').click().run()
    with monkeypatch.context() as patch:
        patch.setattr(csv_transaction_import_ui, 'save_transaction_import', reject_save)
        next(b for b in app.button if b.label == 'Apply import').click().run()
    assert not app.exception and any(w.value == 'Invented write failure' for w in app.warning)
    app.run()
    assert not load_journal(tmp_path)[0].transaction_imports
    assert 'portfolio_save_notice' not in app.session_state
    next(b for b in app.button if b.label == 'Apply import').click().run()
    assert not app.exception and len(load_journal(tmp_path)[0].transaction_imports) == 2
    assert app.session_state['portfolio_save_notice'] == 'Reviewed transactions applied.'


def test_new_import_category_is_optional_persistent_and_independent_of_type(tmp_path):
    from portfolio_app.portfolio.positions import read_snapshot
    (tmp_path/'allocation.yaml').write_text('version: 2\nbuckets:\n'
        '  - {id: leaf, name: Invented category, target: 1}\n')
    app = AppTest.from_function(category_import_app, args=(str(tmp_path),)).run()
    category = next(s for s in app.selectbox if s.label == 'Category · AUR')
    assert category.value == '' and category.options == ['Unassigned', 'Invented category']
    category.set_value('leaf').run()
    next(s for s in app.selectbox if s.label == 'Type · AUR').set_value('etf').run()
    assert next(s for s in app.selectbox if s.label == 'Category · AUR').value == 'leaf'
    next(b for b in app.button if b.label == 'Review against portfolio').click().run()
    next(b for b in app.button if b.label == 'Edit selection').click().run()
    assert next(s for s in app.selectbox if s.label == 'Category · AUR').value == 'leaf'
    next(b for b in app.button if b.label == 'Review against portfolio').click().run()
    next(b for b in app.button if b.label == 'Apply import').click().run()
    assert not app.exception
    saved = read_snapshot(tmp_path/'holdings.csv').holdings.iloc[0]
    assert saved.bucket_id == 'leaf' and saved.instrument_type == 'etf'


def test_category_revision_invalidates_pending_review(tmp_path):
    path = tmp_path/'allocation.yaml'
    path.write_text('version: 2\nbuckets:\n  - {id: leaf, name: Invented category, target: 1}\n')
    app = AppTest.from_function(category_import_app, args=(str(tmp_path),)).run()
    next(s for s in app.selectbox if s.label == 'Category · AUR').set_value('leaf').run()
    next(b for b in app.button if b.label == 'Review against portfolio').click().run()
    path.write_text('version: 2\nbuckets: []\n')
    app.run()
    assert not app.exception
    assert any('Portfolio changed' in w.value for w in app.warning)
    assert not any(b.label == 'Apply history' for b in app.button)
    next(b for b in app.button if b.label == 'Reload transaction review').click().run()
    category = next(s for s in app.selectbox if s.label == 'Category · AUR')
    assert category.value == 'leaf' and 'Unavailable category' in category.options
    category.set_value('').run()
    assert not app.exception and not app.warning
    assert not (tmp_path/'holdings.csv').exists()


def test_received_swap_income_fee_and_valuation_are_visible(tmp_path):
    snapshot=setup(tmp_path);save(tmp_path,snapshot)
    def script(directory):
        from pathlib import Path
        from portfolio_app.portfolio.positions import read_snapshot
        from portfolio_app.interface.views.history.history_ui import render_position_history
        root=Path(directory)
        row=read_snapshot(root/'holdings.csv').holdings.query("position_id == 'orb'").iloc[0]
        render_position_history(root,row)
    app=AppTest.from_function(script,args=(str(tmp_path),)).run()
    assert not app.exception
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.interface.views.history.history_ui import _transaction_table
    journal, _ = load_journal(tmp_path)
    book = next(b for b in journal.securities if b.position_id == 'orb')
    table = _transaction_table([e for e in book.records if e.kind != 'opening'], book)
    income = table[table.Transaction == 'Income in units'].iloc[0]
    assert income['Trade value'] == '—' and '25' in income['Monetary valuation']
    owner = next(b for b in journal.securities if b.position_id == 'vault')
    exchange = _transaction_table([e for e in owner.records if e.kind == 'swap'], owner)
    assert exchange.iloc[0]['Transaction'] == 'Exchange'
    assert exchange.iloc[0]['Monetary valuation'] == '80.00 EUR'
    next(b for b in app.button if b.label == 'Review against portfolio').click().run()
    assert not app.exception
    assert any(b.label == 'Apply history' for b in app.button)


def test_checkpoint_history_shows_estimates_and_unknown_observation(tmp_path):
    from test_inventory_imports import row, estimate
    from portfolio_app.ledger.transaction_import_commands import prepare_positions, save_transaction_import
    snapshot=prepare_positions(tmp_path,[dict(position_key='desk',id='aur',name='Aurora',account='Desk')],expected_holdings_revision=None)
    r=row('balance',**estimate())
    save_transaction_import(tmp_path,[r],{('Desk','AUR'):'desk'},expected_journal_revision=None,
        expected_holdings_revision=snapshot.revision,selected_ids=[r.identity],accept_reconciliation=True,
        comparison_date='2024-04-01',accept_checkpoints=True)
    def script(directory):
        from pathlib import Path
        from portfolio_app.portfolio.positions import read_snapshot
        from portfolio_app.interface.views.history.history_ui import render_position_history
        root=Path(directory)
        render_position_history(root,read_snapshot(root/'holdings.csv').holdings.iloc[0])
    app=AppTest.from_function(script,args=(str(tmp_path),)).run()
    assert not app.exception
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.interface.views.history.history_ui import _transaction_table
    book = load_journal(tmp_path)[0].securities[0]
    table = _transaction_table(list(book.records), book)
    assert table.iloc[0]['Transaction']=='Balance checkpoint'
    assert table.iloc[0]['Trade value']=='—'
    from test_history_ui import open_transaction_editor
    open_transaction_editor(app, tmp_path)
    assert not app.exception
    details = ' '.join(item.value for item in app.text)
    assert 'Estimated amounts' in details
    assert 'Observation date · Unknown' in details
    assert 'Acquisition cost · 80.00 EUR' in details
    assert not any('imported movements' in c.value for c in app.caption)


def test_legacy_timestamp_order_is_editable_without_rounding(tmp_path):
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.interface.views.history.history_ui import _key
    snapshot=setup(tmp_path);save(tmp_path,snapshot)
    journal,_=load_journal(tmp_path)
    book=next(b for b in journal.securities if b.position_id=='vault')
    event=next(e for e in book.records if e.kind=='swap')
    assert event.sequence>2**53
    def script(directory,identity):
        from pathlib import Path
        import streamlit as st
        from portfolio_app.interface.views.history.history_ui import render_position_history,_key
        from portfolio_app.portfolio.positions import read_snapshot
        root=Path(directory);key=_key(root,'vault')
        st.session_state.setdefault(key+'screen','edit')
        st.session_state.setdefault(key+'edit_record',identity)
        render_position_history(root,read_snapshot(root/'holdings.csv').holdings.query("position_id == 'vault'").iloc[0])
    app=AppTest.from_function(script,args=(str(tmp_path),event.id)).run()
    assert not app.exception
    order=next(t for t in app.text_input if t.label=='Order within date')
    assert order.value==str(event.sequence)
    next(t for t in app.text_input if t.label=='Received quantity').set_value('4').run()
    next(b for b in app.button if b.label=='Save changes').click().run()
    assert not app.exception
    saved=next(b for b in load_journal(tmp_path)[0].securities if b.position_id=='vault')
    assert saved.records[-1].sequence==event.sequence
    assert saved.records[-1].replaces==event.id


def test_mixed_starting_balance_and_new_exchange_destination_can_be_reviewed(tmp_path):
    def script(directory):
        from pathlib import Path
        import streamlit as st
        from portfolio_app.interface.views.ingestion.csv_transaction_import_ui import render_transaction_import
        st.session_state['import_tx_content']=('invented.csv',
            b'reference,date,type,asset,quantity,amount,currency,received_asset,received_quantity\n'
            b'o,2024-01-01,opening,AUR,10,100,EUR,,\n'
            b'x,2024-01-02,exchange,AUR,2,25,EUR,ORB,4\n')
        render_transaction_import(Path(directory), demo=True)
    app=AppTest.from_function(script,args=(str(tmp_path),)).run()
    assert not app.exception
    assert not any(c.label == 'Holdings were zero before these transactions' for c in app.checkbox)
    assert not app.exception and not app.warning
    next(b for b in app.button if b.label == 'Review against portfolio').click().run()
    assert not app.exception
    assert not any(b.label=='Accept this holding' for b in app.button)
    assert not next(b for b in app.button if b.label=='Apply import').disabled
    from test_history_ui import expand_transactions
    # Both legs belong to one selected transaction. Never sum unlike assets.
    tables = expand_transactions(app, 1)
    assert len(tables) == 4
    assert {t.Shares.iloc[0] for t in tables[::2]} == {'-2', '+4'}
    assert {tuple(t.iloc[0]) for t in tables[1::2]} == {('10', '-2', '8'), ('0', '+4', '4')}
    assert not any(c.value.startswith('Starts at zero') for c in app.caption)
    assert not (tmp_path/'holdings.csv').exists()


def test_crypto_symbol_maps_to_existing_pair_without_creating_duplicate(tmp_path):
    from portfolio_app.ledger.transaction_import_commands import prepare_positions
    prepare_positions(tmp_path, [dict(position_key='invented-position', id='invented-bitcoin',
        name='Bitcoin', account='Invented wallet', instrument_type='crypto', ticker='BTC-EUR')],
        expected_holdings_revision=None)
    original = (tmp_path/'holdings.csv').read_bytes()
    def script(directory):
        from pathlib import Path
        import streamlit as st
        from portfolio_app.interface.views.ingestion.csv_transaction_import_ui import render_transaction_import
        st.session_state['import_tx_content'] = ('invented.csv',
            b'reference,date,type,asset,quantity,amount,currency\nb,2024-01-01,buy,BTC,1,100,EUR\n')
        render_transaction_import(Path(directory), demo=True)
    app = AppTest.from_function(script, args=(str(tmp_path),)).run()
    assert not app.exception
    assert next(c for c in app.selectbox if c.label == 'Holding · BTC').value == 'invented-position'
    assert listing_value(app, 'BTC') == 'BTC-EUR'
    assert (tmp_path/'holdings.csv').read_bytes() == original


def test_new_crypto_uses_verified_live_pair_in_reporting_currency(tmp_path, monkeypatch):
    from portfolio_app.market.instruments import Instrument
    from portfolio_app.ledger.transaction_import_commands import prepare_positions
    import portfolio_app.interface.views.ingestion.transaction_mapping_ui as mapping_ui
    prepare_positions(tmp_path, [dict(position_key='invented-position', id='invented-bitcoin',
        name='Bitcoin', account='Invented wallet', instrument_type='crypto', ticker='BTC-EUR')],
        expected_holdings_revision=None)
    before = (tmp_path/'holdings.csv').read_bytes()
    queries = []
    def fetch(query, cache_dir, demo):
        queries.append(query)
        ticker = 'XYZ-EUR' if query == 'XYZ-EUR' else 'XYZ-USD'
        return [Instrument(ticker, 'Invented token '+ticker[-3:], kind='CRYPTOCURRENCY')], ''
    monkeypatch.setattr(mapping_ui, '_fetch', fetch)
    def script(directory):
        from pathlib import Path
        import streamlit as st
        from portfolio_app.interface.views.ingestion.csv_transaction_import_ui import render_transaction_import
        st.session_state['import_tx_content'] = ('invented.csv',
            b'reference,date,type,asset,quantity,amount,currency\nb,2024-01-01,buy,XYZ,1,100,EUR\n')
        render_transaction_import(Path(directory))
    app = AppTest.from_function(script, args=(str(tmp_path),)).run()
    assert not app.exception
    assert set(queries) == {'XYZ', 'XYZ-EUR'}
    assert listing_value(app, 'XYZ') == 'XYZ-EUR'
    assert next(c for c in app.selectbox if c.label == 'Type · XYZ').value == 'crypto'
    assert next(c for c in app.text_input if c.label == 'Name · XYZ').value == 'Invented token'
    assert (tmp_path/'holdings.csv').read_bytes() == before
