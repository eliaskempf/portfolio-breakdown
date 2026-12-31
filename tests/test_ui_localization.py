"""Language switches exercise ordinary controls against invented portfolios."""
from datetime import date
from decimal import Decimal

import pytest
from streamlit.testing.v1 import AppTest

from portfolio_app.demo_data.demo import create_demo_data
from portfolio_app.localization import catalog, load_presentation, save_choice
from test_startup import launch_workspaces
from test_ui import by_label


def contents(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob('*') if p.is_file()}


def test_language_switch_only_writes_app_preferences(tmp_path):
    portfolio = tmp_path / 'invented'
    demo = create_demo_data(tmp_path / 'demo')
    initial = contents(demo)
    app = launch_workspaces(portfolio, demo)
    app.selectbox(key='app_language_welcome').set_value('de').run()
    assert not app.exception
    assert load_presentation().language == 'de'
    by_label(app.button, 'Bisheriges Format beibehalten').click().run()
    assert load_presentation().region == 'current'
    assert by_label(app.button, 'Eigenes Portfolio anlegen')
    app.selectbox(key='app_language_welcome').set_value('en').run()
    assert by_label(app.button, 'Start my portfolio')
    app.selectbox(key='app_language_welcome').set_value('de').run()
    by_label(app.button, 'Deutsches Format verwenden').click().run()
    assert load_presentation().region == 'de-DE'
    restarted = launch_workspaces(portfolio, demo)
    assert by_label(restarted.button, 'Eigenes Portfolio anlegen')
    assert contents(portfolio) == {}
    assert contents(demo) == initial


def test_new_language_uses_registered_guide_and_preserves_format(tmp_path, monkeypatch):
    from portfolio_app import localization
    from portfolio_app.runtime.documentation import guide_url

    monkeypatch.setenv('PORTFOLIO_DOCS_URL', 'http://localhost/manual/')
    monkeypatch.setitem(localization.LANGUAGES, 'fr', localization.InterfaceLanguage('Français', guide_directory='fr/'))
    messages = tmp_path / 'portfolio.po'
    messages.write_text('msgid "Language"\nmsgstr "Langue"\n', encoding='utf-8')
    monkeypatch.setattr(localization, 'package_path', lambda *args: messages)
    localization.catalog.cache_clear()
    try:
        save_choice('region', 'de-DE')
        app = AppTest.from_string(
            "from portfolio_app.interface.shared.language import language_controls, format_prompt\n"
            "language_controls('menu')\nformat_prompt()"
        ).run()
        next(field for field in app.get('button_group') if field.key == 'app_language_menu').set_value('fr').run()
        assert not app.exception
        assert next(field for field in app.get('button_group') if field.key == 'app_language_menu').label == 'Langue'
        assert load_presentation() == localization.PresentationPreferences('fr', 'de-DE')
        assert 'suggested_region' not in app.session_state
        assert guide_url('import/#transactions', language='fr') == 'http://localhost/manual/fr/import/#transactions'
    finally:
        localization.catalog.cache_clear()


def test_catalog_is_complete_for_marked_literal_messages():
    from portfolio_app.localization_audit import inspect_catalog, source_issues
    assert inspect_catalog() == []
    assert list(source_issues()) == []
    assert catalog('de').gettext('Market exposure') == 'Marktexposure'
    assert catalog('de').gettext('Portfolio equity') == 'Netto Portfoliowert'


@pytest.mark.parametrize('language', ['en', 'de', 'qps-ploc'])
@pytest.mark.parametrize('drafts', [False, True])
def test_absent_secondary_labels_do_not_display_translation_metadata(language, drafts):
    messages = catalog(language, drafts=drafts)
    assert messages.gettext('') == messages.pgettext('Status', '') == ''
    if language == 'de':
        assert messages.info()['language'] == 'de'
        assert messages.gettext('Accumulating') == 'Thesaurierend'


@pytest.mark.parametrize('bucket_id', ['', 'named-category'])
def test_saved_bank_account_identical_in_all_display_modes(tmp_path, monkeypatch, bucket_id):
    from portfolio_app.portfolio.allocation import Allocation, Bucket, save_allocation
    from portfolio_app.portfolio.positions import read_snapshot
    from uuid import UUID
    from portfolio_app.interface.views.positions import bank_account_ui
    from portfolio_app.ledger import bank_accounts
    expected = None
    for language in ('en', 'de'):
        for region in ('current', 'de-DE'):
            save_choice('language', language)
            save_choice('region', region)
            serial = iter(range(1, 100))
            fixed_id = lambda: UUID(int=next(serial))
            monkeypatch.setattr(bank_accounts, 'uuid4', fixed_id)
            monkeypatch.setattr(bank_account_ui, 'uuid4', fixed_id)
            folder = tmp_path / f'invented-{language}-{region}'
            folder.mkdir()
            config = Allocation((Bucket('named-category', 'Ohne Zuordnung'), Bucket('other', 'Ohne Zuordnung (Systemoption)')))
            save_allocation(folder/'allocation.yaml', config, read_snapshot(folder/'holdings.csv').holdings, None)
            app = AppTest.from_string(
                'from pathlib import Path\n'
                'from portfolio_app.interface.views.positions.bank_account_ui import render_bank_form\n'
                'from portfolio_app.portfolio.positions import read_snapshot\n'
                f'folder = Path({str(folder)!r})\n'
                'from portfolio_app.portfolio.allocation import load_allocation\n'
                "render_bank_form(folder, read_snapshot(folder / 'holdings.csv'), load_allocation(folder / 'allocation.yaml'), None)\n"
            ).run()
            category = app.selectbox(key='position_edit_fields_bank_new_category')
            assert len(category.options) == len(set(category.options))
            assert 'Ohne Zuordnung' in category.options
            if language == 'de':
                assert 'Ohne Zuordnung (Systemoption 2)' in category.options
            category.set_value(bucket_id)
            app.text_input(key='position_edit_fields_bank_new_name').set_value('Invented Position')
            app.selectbox(key='position_edit_fields_bank_new_type').set_value('Savings')
            app.date_input(key='position_edit_fields_bank_new_day').set_value(date(2026, 1, 2))
            app.number_input(key='position_edit_fields_bank_new_opening').set_value(1234.56)
            by_label(app.button, 'Bankkonto speichern' if language == 'de' else 'Save cash account').click().run()
            assert not app.exception
            from portfolio_app.ledger import account_journal
            journal, _ = account_journal.load_journal(folder)
            assert journal.accounts[0].bucket_id == bucket_id
            assert journal.accounts[0].cash_type == 'Savings'
            assert journal.events[0].amount == Decimal('1234.56')
            files = contents(folder)
            from portfolio_app.workspace.backup import create_backup, inspect_backup
            backup = inspect_backup(create_backup(folder))
            try:
                assert contents(backup.workspace) == {path: value for path, value in files.items()
                                                     if not path.name.endswith('.lock')}
            finally:
                backup.close()
            if expected is None:
                expected = files
            else:
                assert files == expected


@pytest.mark.parametrize('mapped_account', ['', 'Keine Angabe'])
def test_snapshot_import_uses_file_number_format_in_all_display_modes(tmp_path, monkeypatch, mapped_account):
    from uuid import UUID
    from portfolio_app.ingestion import imports
    from portfolio_app.portfolio.positions import read_snapshot
    # Both names deliberately collide with interface terms.
    source = b'Name;Quantity;Keine Angabe\nCash account;1,234;Exposure\n'
    expected = {}
    for language in ('en', 'de'):
        for region in ('current', 'de-DE'):
            save_choice('language', language)
            save_choice('region', region)
            for convention, shares in [('1.234,56 (German)', 1.234), ('1,234.56 (English)', 1234)]:
                folder = tmp_path / f'import-{language}-{region}-{shares}'
                folder.mkdir()
                path = folder / 'holdings.csv'
                serial = iter(range(1, 100))
                monkeypatch.setattr(imports, 'uuid4', lambda: UUID(int=next(serial)))
                app = AppTest.from_string(
                    'import streamlit as st\nfrom pathlib import Path\n'
                    'from portfolio_app.portfolio.positions import read_snapshot\n'
                    'from portfolio_app.interface.views.ingestion.import_ui import render_import, finish_import\n'
                    f'path = Path({str(path)!r})\n'
                    "st.session_state.setdefault('import_files', [('invented.csv', " + repr(source) + ")])\n"
                    "st.session_state.setdefault('import_kind', 'Holdings snapshot')\n"
                    'finish_import()\nrender_import(path, read_snapshot(path), [], demo=True)\n'
                ).run()
                next(field for field in app.selectbox if field.key.endswith('_decimal')).set_value(convention).run()
                mapping = next(field for field in app.selectbox if field.key.endswith('_account'))
                assert len(mapping.options) == len(set(mapping.options))
                assert 'Keine Angabe' in mapping.options
                if language == 'de':
                    assert 'Keine Angabe (Systemoption)' in mapping.options
                mapping.set_value(mapped_account).run()
                next(field for field in app.checkbox if field.key.endswith('_units')).check().run()
                label = catalog(language, drafts=True).gettext('Import reviewed positions')
                by_label(app.button, label).click().run()
                assert not app.exception
                holdings = read_snapshot(path).holdings
                assert holdings.shares.tolist() == [shares]
                assert holdings.name.tolist() == ['Cash account']
                assert holdings.account.fillna('').tolist() == ['Exposure' if mapped_account else '']
                saved = path.read_bytes()
                assert expected.setdefault(convention, saved) == saved


def test_regional_formatting_preserves_typed_values_and_opaque_text(monkeypatch):
    from portfolio_app.interface.shared import language
    from portfolio_app.localization import PresentationPreferences
    from datetime import datetime, timezone

    monkeypatch.setattr(language, 'preferences', lambda: PresentationPreferences('en', 'de-DE'))
    message = '{day} · {value:,.2f} · {share:.1%} · {identifier} · {name}'
    assert language.format_message(message, day=date(2026, 12, 31), value=Decimal('-1234.56789'),
                                   share=.0125, identifier='01/02', name='{value} · 1,234') == (
        '31.12.2026 · -1.234,57 · 1,2 % · 01/02 · {value} · 1,234')
    stamp = datetime(2026, 1, 2, 1, 2, 3, 456789, tzinfo=timezone.utc)
    assert language.format_message('{stamp}', stamp=stamp) == '02.01.2026 01:02:03.456789+00:00'


def test_standard_launch_loads_saved_language_and_format(monkeypatch):
    from portfolio_app.localization import PresentationPreferences
    monkeypatch.delenv('PORTFOLIO_LOCALIZATION_REVIEW', raising=False)
    assert load_presentation() == PresentationPreferences()
    save_choice('language', 'de')
    assert load_presentation() == PresentationPreferences('de', 'current')
    save_choice('region', 'de-DE')
    assert load_presentation() == PresentationPreferences('de', 'de-DE')
    pseudo = catalog('qps-ploc')
    text = pseudo.gettext('Explore ETF breakdown with Portfolio Breakdown and {name}.')
    assert all(value in text for value in ('ETF breakdown', 'Portfolio Breakdown', '{name}'))


def test_generated_asset_labels_preserve_colliding_user_names(monkeypatch):
    import pandas as pd
    from portfolio_app.interface.shared import language
    from portfolio_app.interface.views.exposure.exposure_assets_ui import _display_asset_labels
    from portfolio_app.localization import PresentationPreferences

    monkeypatch.setattr(language, 'preferences', lambda: PresentationPreferences('de', 'current'))
    table = pd.DataFrame([
        ('synthetic', 'Invented / Other', '1 position', ['Unclassified']),
        ('etf-other:synthetic', 'Invented / Other', '2 positions', ['Unclassified']),
    ], columns=['asset_id', 'Asset', 'Sources', 'Labels'])
    labels = {'synthetic': {'sector': (('Unclassified',),)}}
    _display_asset_labels(table, {'Unclassified': '#777777'}, labels, 'sector')
    assert table.Asset.tolist() == ['Invented / Other', 'Invented / Sonstige']
    assert table.Labels.tolist() == [['Unclassified'], ['Nicht klassifiziert']]
    assert table.Sources.tolist() == ['1 Position', '2 Positionen']


def test_fund_estimate_csv_is_identical_in_all_display_modes(tmp_path, monkeypatch):
    import streamlit as st
    from streamlit.dataframe_util import convert_arrow_bytes_to_pandas_df
    from test_tax_ui import launch

    monkeypatch.chdir(tmp_path)
    downloads = []
    original = st.download_button

    def capture(label, *args, **kwargs):
        if kwargs.get('file_name', '').startswith('fund-tax-estimates-'):
            downloads.append(kwargs['data'])
        return original(label, *args, **kwargs)

    monkeypatch.setattr(st, 'download_button', capture)
    exports = []
    for language in ('en', 'de'):
        for region in ('current', 'de-DE'):
            downloads.clear()
            save_choice('language', language)
            save_choice('region', region)
            app = launch(tmp_path / f'invented-{language}-{region}')
            app.radio(key='tax_year').set_value(2025).run()
            assert not app.exception
            grid = next(item for item in app.dataframe if 'Component' in item.value)
            assert grid.value.iloc[0].tolist() == ['Capital gains tax', '€77.48']
            if language == 'de' or region == 'de-DE':
                display = convert_arrow_bytes_to_pandas_df(grid.proto.arrow_data.styler.display_values)
                assert display.iloc[0].tolist() == [
                    'Kapitalertragsteuer' if language == 'de' else 'Capital gains tax',
                    '77,48 €' if region == 'de-DE' else '€77.48',
                ]
            assert downloads, (language, region)
            exports.append(downloads[-1]().encode('utf-8'))
    assert len(set(exports)) == 1
    assert exports[0].startswith(b'Fund,Account,Vorabpauschale,Tax before allowance,Status')


def test_planning_qualifiers_preserve_literal_names_and_canonical_grid(monkeypatch):
    import pandas as pd
    import pyarrow as pa
    from portfolio_app.interface.shared import language
    from portfolio_app.interface.shared.planning_labels import planning_category_labels, planning_position_labels
    from portfolio_app.localization import PresentationPreferences
    from portfolio_app.portfolio.allocation import Allocation, Bucket
    from portfolio_app.portfolio.rebalance_tables import position_labels

    monkeypatch.setattr(language, 'preferences', lambda: PresentationPreferences('de', 'de-DE'))
    config = Allocation((Bucket('a', 'Unassigned'), Bucket('b', 'Unassigned (Kategorie 1)')))
    assert planning_category_labels(config) == {'a': 'Unassigned (Kategorie 2)', 'b': 'Unassigned (Kategorie 1)'}

    positions = pd.DataFrame({'position_id': ['a', 'b', 'c', 'd'],
                              'name': ['Invented', 'Invented', 'Invented (Position 1)', 'Invented (position 1)']})
    canonical = position_labels(positions)
    display = planning_position_labels(positions)
    assert list(display.values()) == ['Invented (Position 2)', 'Invented (Position 3)',
                                      'Invented (Position 1)', 'Invented (position 1)']
    frame = positions[['position_id']].assign(Investment=positions.position_id.map(canonical))
    app = AppTest.from_string("""
import streamlit as st
from portfolio_app.interface.shared.planning_labels import style_editor_labels
from portfolio_app.interface.shared.view_state import persistent_editor
st.session_state.saved = persistent_editor(st.session_state.frame, key='caps', disabled=['Investment'],
    display_style=lambda data: style_editor_labels(data, 'Investment', st.session_state.display))
""")
    app.session_state.frame, app.session_state.display = frame, display
    app.run()
    assert not app.exception
    grid = app.dataframe[0]
    assert grid.value.equals(frame)
    assert app.session_state.saved.equals(frame)
    visible = pa.ipc.open_stream(grid.proto.arrow_data.styler.display_values).read_all().to_pandas()
    assert visible.Investment.tolist() == list(display.values())


def test_planning_grid_keeps_english_gaps_and_unrelated_numeric_precision():
    import json
    import pyarrow as pa

    app = AppTest.from_string("""
import pandas as pd
from portfolio_app.interface.views.portfolio.rebalance_results_ui import show_table
show_table(pd.DataFrame({'Gap (pp)': [1.25, -2.5, None]}))
show_table(pd.DataFrame({'Category': ['Unassigned'], 'Magnitude': [.00001234]}), category_display={0: 'Ohne Zuordnung'})
""").run()
    assert not app.exception
    gaps, labels = app.dataframe
    display = pa.ipc.open_stream(gaps.proto.arrow_data.styler.display_values).read_all().to_pandas()
    assert display['Gap (pp)'].tolist() == ['+1.25', '-2.50', '—']
    assert json.loads(labels.proto.columns)['Magnitude']['type_config']['format'] == ''
    assert labels.value.to_dict('records') == [{'Category': 'Unassigned', 'Magnitude': .00001234}]
