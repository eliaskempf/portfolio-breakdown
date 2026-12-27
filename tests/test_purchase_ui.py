"""Retiring batch entry must leave existing purchase records untouched."""
from legacy_purchase_fixtures import seed_legacy_batch
from portfolio_app.ledger.account_journal import load_journal
from portfolio_app.performance.cost_basis import active_components
from portfolio_app.portfolio.positions import read_snapshot
from test_instrument_ui import launch_editor
from test_ui import by_label


def test_saved_purchase_batches_remain_readable_after_metadata_edit(tmp_path):
    path = tmp_path / 'holdings.csv'
    rows = [dict(date='2024-01-02', shares='2', price='100', fees='1'),
            dict(date='', shares='3', price='120', fees='2')]
    seed_legacy_batch(path, dict(name='Invented older holding'), rows, currency='EUR', expected_revision=None)
    before = read_snapshot(path).holdings.iloc[0]
    app = launch_editor(path, action='Edit position')
    assert not app.exception
    assert any(item.label == 'Saved purchase batches' for item in app.expander)
    assert app.dataframe[0].value.to_dict('records') == rows
    assert not any(item.label == 'Calculate from purchases' for item in app.checkbox)
    assert not any(item.label == 'Save purchase batch' for item in app.button)
    by_label(app.text_input, 'Instrument name').set_value('Renamed older holding').run()
    by_label(app.button, 'Save position').click().run()
    assert not app.exception and not app.error
    row = read_snapshot(path).holdings.iloc[0]
    assert row['name'] == 'Renamed older holding'
    assert row.purchase_history == before.purchase_history
    assert active_components(row) == active_components(before)
    assert row.shares == 5 and row.acquisition_price == 112.6
    assert not load_journal(tmp_path)[0].securities
