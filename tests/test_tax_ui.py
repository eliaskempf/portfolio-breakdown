"""Synthetic offline calculator navigation and persistence."""
from decimal import Decimal as D
from unittest.mock import patch
from streamlit.testing.v1 import AppTest

from tax_sample import create_tax_sample
from list_helpers import list_data, list_frame
from test_ui import by_label, activate
from portfolio_app.taxes.tax_evidence import load_inputs


def launch(tmp_path):
    create_tax_sample(tmp_path)
    app = AppTest.from_string('from pathlib import Path\nfrom portfolio_app.interface.ui import render_app\n'
        f'render_app(Path({str(tmp_path)!r}), demo=True)', default_timeout=20).run()
    assert not app.exception
    activate(app, 'Taxes')
    assert not app.exception and not app.error
    return app


def review_inputs(app, account='Invented broker A'):
    # AppTest exposes custom component payloads. Chromium exercises the row button.
    table = list_data(app, 'Fund tax estimates')
    row = next(row for row in table['rows'] if row['Fund'] == 'Invented Alpha' and row['Account'] == account)
    app.session_state['tax_edit_target'] = (table['context'], row['id'])
    app.run()


def test_late_price_and_reset_callbacks_cannot_change_a_closed_or_reopened_review(monkeypatch):
    from types import SimpleNamespace
    from portfolio_app.interface.views.taxes import tax_editor

    key = 'tax_review_invented_0_start'
    state = {'tax_edit_prefix': 'tax_review_invented_0_', 'tax_edit_draft': {}, key: '123'}
    monkeypatch.setattr(tax_editor, 'st', SimpleNamespace(session_state=state))
    tax_editor.close_edit()
    tax_editor._remember(key)
    tax_editor._reset(key, '99')
    assert 'tax_edit_draft' not in state and state[key] == '123'
    state.update(tax_edit_prefix='tax_review_invented_1_', tax_edit_draft={})
    tax_editor._remember(key)
    tax_editor._reset(key, '99')
    assert state['tax_edit_draft'] == {} and state[key] == '123'


def test_broker_selection_and_allowance_reset(tmp_path):
    app = launch(tmp_path)
    by_label(app.radio, 'Calculation year').set_value(2025).run()
    assert by_label(app.metric, 'Vorabpauschale').value == '€442.75'
    by_label(app.number_input, 'Available allowance · 2026 (€)').set_value(100.).run()
    assert by_label(app.metric, 'Estimated tax').value == '€55.36'
    by_label(app.pills, 'Broker / account').set_value(['Invented broker A']).run()
    assert any('Allowance reset to €0' in c.value for c in app.caption)
    assert any('2 of 3 fund holdings selected' in c.value for c in app.caption)
    assert by_label(app.number_input, 'Available allowance · 2026 (€)').value == 0
    assert by_label(app.metric, 'Vorabpauschale').value == '€354.20'
    by_label(app.pills, 'ETFs').set_value([by_label(app.pills, 'ETFs').value[0]]).run()
    assert by_label(app.metric, 'Vorabpauschale').value == '€177.10'
    assert not app.exception and not app.error


def test_refresh_requires_a_selected_fund_with_a_ticker(tmp_path, monkeypatch):
    create_tax_sample(tmp_path)
    monkeypatch.setattr('portfolio_app.interface.views.taxes.tax_ui.request_market', lambda *a, **kw: False)
    app = AppTest.from_string(
        'from pathlib import Path\n'
        'from portfolio_app.ledger.account_journal import load_journal\n'
        'from portfolio_app.portfolio.positions import read_snapshot\n'
        'from portfolio_app.interface.views.taxes.tax_ui import render_taxes\n'
        f'root = Path({str(tmp_path)!r})\n'
        "render_taxes(root, read_snapshot(root / 'holdings.csv').holdings, load_journal(root)[0])"
    ).run()
    assert not app.exception
    assert not by_label(app.button, 'Refresh').disabled
    by_label(app.pills, 'ETFs').set_value([]).run()
    assert by_label(app.button, 'Refresh').disabled
    assert 'linked ticker' in by_label(app.button, 'Refresh').help


def test_refresh_and_poll_use_each_listing_across_accounts(tmp_path, monkeypatch):
    from portfolio_app.interface.views.taxes import tax_ui

    create_tax_sample(tmp_path)
    requested, polled, batches = [], set(), set()
    def request(directory, year, instrument, ticker, *, force, cached, download):
        if force:
            batches.add(download)
        requested.append((year, instrument, ticker, cached['ticker']))
        return True
    monkeypatch.setattr(tax_ui, 'request_market', request)
    monkeypatch.setattr(tax_ui, 'read_market', lambda directory, year, instrument, ticker: {'ticker': ticker})
    monkeypatch.setattr(tax_ui, '_poll', lambda directory, selection, jobs: polled.update(jobs))
    monkeypatch.setattr(tax_ui, '_references', lambda *args, **kwargs: ({}, set()))
    app = AppTest.from_string(
        'from pathlib import Path\n'
        'from portfolio_app.ledger.account_journal import load_journal\n'
        'from portfolio_app.portfolio.positions import read_snapshot\n'
        'from portfolio_app.interface.views.taxes.tax_ui import render_taxes\n'
        f'root = Path({str(tmp_path)!r})\n'
        "holdings = read_snapshot(root / 'holdings.csv').holdings\n"
        "holdings.loc[holdings.account == 'Invented broker B', 'ticker'] = 'SYN-C'\n"
        "render_taxes(root, holdings, load_journal(root)[0])"
    ).run()
    by_label(app.radio, 'Calculation year').set_value(2025).run()
    requested.clear()
    polled.clear()
    by_label(app.button, 'Refresh').click().run()
    assert not app.exception
    assert sorted(requested) == [(2025, 'SYNTHETIC001', 'SYN-A', 'SYN-A'),
                                 (2025, 'SYNTHETIC001', 'SYN-C', 'SYN-C'),
                                 (2025, 'SYNTHETIC002', 'SYN-B', 'SYN-B')]
    assert polled == {('tax', y, instrument, ticker) for y, instrument, ticker, _ in requested}
    assert len(batches) == 1
    by_label(app.button, 'Refresh').click().run()
    assert len(batches) == 2


def test_tax_components_distinguish_partial_and_missing_subtotals_from_zero(tmp_path):
    from portfolio_app.taxes.tax_evidence import save_inputs

    app = launch(tmp_path)
    by_label(app.radio, 'Calculation year').set_value(2025).run()

    def breakdown():
        frame = next(item.value for item in app.dataframe if 'Component' in item.value).set_index('Component')
        return frame.iloc[:, 0]

    assert breakdown()['Church tax'] == '€0.00'
    for instrument, calculated in [('SYNTHETIC001', 1), ('SYNTHETIC002', 0)]:
        raw, revision = load_inputs(tmp_path)
        raw['funds']['2025:' + instrument]['distribution_mode'] = 'Unknown'
        save_inputs(tmp_path, raw, revision)
        app.run()
        assert not app.exception
        amounts = breakdown()
        assert amounts.name == f'Amount ({calculated}/3 holdings calculated)'
        rate = 'Basiszins · Source: Deutsche Bundesbank'
        assert amounts[rate] == '2.53%'
        if calculated:
            assert amounts['Church tax'] == '€0.00'
            assert amounts['Capital gains tax'] != '€0.00'
        else:
            assert set(amounts.drop(rate)) == {'Unavailable'}


def test_fund_export_leaves_unknowns_blank_and_keeps_calculated_zero(tmp_path, monkeypatch):
    import csv
    import io
    import streamlit as st
    from portfolio_app.taxes.tax_evidence import save_inputs

    app = launch(tmp_path)
    exports = []
    original = st.download_button
    def capture(label, *args, **kwargs):
        if label == 'Download fund estimates':
            exports.append(kwargs['data'])
        return original(label, *args, **kwargs)
    monkeypatch.setattr(st, 'download_button', capture)
    raw, revision = load_inputs(tmp_path)
    raw['funds']['2025:SYNTHETIC001']['distribution_mode'] = 'Unknown'
    raw['funds']['2025:SYNTHETIC002']['end_price'] = '90'
    save_inputs(tmp_path, raw, revision)
    by_label(app.radio, 'Calculation year').set_value(2025).run()
    by_label(app.pills, 'Broker / account').set_value(['Invented broker A']).run()
    records = list(csv.DictReader(io.StringIO(exports[-1]())))
    assert list(records[0]) == ['Fund', 'Account', 'Vorabpauschale', 'Tax before allowance', 'Status']
    assert [row['Vorabpauschale'] for row in records] == ['', '0.0']
    assert [row['Tax before allowance'] for row in records] == ['', '0.0']
    assert {row['Account'] for row in records} == {'Invented broker A'}


def test_tax_header_reflects_effective_price_bases(tmp_path):
    from portfolio_app.taxes.tax_evidence import save_inputs
    app = launch(tmp_path)
    by_label(app.radio, 'Calculation year').set_value(2025).run()
    inputs, revision = load_inputs(tmp_path)
    inputs['funds']['2025:SYNTHETIC001']['price_basis'] = 'Redemption prices'
    save_inputs(tmp_path, inputs, revision)
    app.run()
    assert any('Mixed price bases' in item.value for item in app.caption)
    inputs, revision = load_inputs(tmp_path)
    inputs['funds']['2025:SYNTHETIC002']['price_basis'] = 'Redemption prices'
    save_inputs(tmp_path, inputs, revision)
    app.run()
    assert any('Historical estimate · Redemption prices' in item.value for item in app.caption)


def test_fund_details_show_the_evidence_used_for_each_input(tmp_path, monkeypatch):
    from portfolio_app.analytics.fundamentals import FundFee
    from portfolio_app.taxes.tax_evidence import save_inputs

    app = launch(tmp_path)
    by_label(app.radio, 'Calculation year').set_value(2025).run()
    policy = FundFee(.001, 'https://example.invalid/invented-policy', '2025-01-02', accumulating=True)
    monkeypatch.setattr('portfolio_app.analytics.fundamentals.PUBLIC_FEES', {'SYNTHETIC001': policy})
    market = {'start_price': '77', 'start_date': '2025-01-03', 'end_price': '75', 'end_date': '2025-12-29',
              'distributions': '0.40', 'distribution_count': 2}
    monkeypatch.setattr('portfolio_app.interface.views.taxes.tax_ui.read_market', lambda *_: market)
    app.session_state['parsed_inputs'].clear()
    raw, revision = load_inputs(tmp_path)
    raw['funds']['2025:SYNTHETIC001'].update(start_price='101', end_price='', distribution_mode='Manual total',
                                           distributions='1.20', source='Invented annual report')
    save_inputs(tmp_path, raw, revision)
    app.run()
    assert not app.exception
    review_inputs(app)
    assert by_label(app.text_input, 'Year-start price').value == '101'
    assert by_label(app.text_input, 'Year-end price').value == '75'
    assert by_label(app.text_input, 'Gross payouts per share (€)').value == '1.20'
    assert any('2025-12-29' in caption.value for caption in app.caption)
    assert any('Saved note · Invented annual report' in caption.value for caption in app.caption)
    assert not any(field.label == 'Evidence / assumption' for field in app.text_input)
    summary = list_frame(app, 'Fund tax estimates')
    assert set(summary.loc[summary.Fund.eq('Invented Alpha'), 'Status']) == {'Calculated'}
    assert not any('Accumulating · payouts €0' in caption.value for caption in app.caption)


def test_save_review_and_forecast(tmp_path):
    app = launch(tmp_path)
    before = (tmp_path/'account-journal.json').read_bytes()
    by_label(app.radio, 'Calculation year').set_value(2026).run()
    assert by_label(app.metric, 'Vorabpauschale').value == '€560.00'
    by_label(app.radio, 'Church tax').set_value(D('.09')).run()
    review_inputs(app)
    by_label(app.text_input, 'Year-start price').set_value('120')
    by_label(app.button, 'Save tax inputs').click().run()
    assert not app.exception and not app.error
    raw, _ = load_inputs(tmp_path)
    assert raw['funds']['2026:SYNTHETIC001']['start_price'] == '120'
    assert raw['settings']['church_rate'] == '.09' or D(raw['settings']['church_rate']) == D('.09')
    assert (tmp_path/'account-journal.json').read_bytes() == before


def test_editing_filtered_fund_discloses_shared_and_account_inputs(tmp_path):
    app = launch(tmp_path)
    by_label(app.radio, 'Calculation year').set_value(2025).run()
    by_label(app.pills, 'Broker / account').set_value(['Invented broker A']).run()
    review_inputs(app)
    assert any('**Invented Alpha** · Invented broker A · 2025' == item.value for item in app.markdown)
    assert any('Fund inputs apply across all accounts' in item.value for item in app.caption)
    assert not any('acquisition history' in field.label for field in app.checkbox)
    by_label(app.text_input, 'Year-start price').set_value('102')
    by_label(app.button, 'Save tax inputs').click().run()
    assert not app.exception and not app.error

    by_label(app.pills, 'Broker / account').set_value(['Invented broker B']).run()
    review_inputs(app, 'Invented broker B')
    assert by_label(app.text_input, 'Year-start price').value == '102'
    assert not any('acquisition history' in field.label for field in app.checkbox)
    by_label(app.button, 'Cancel').click().run()
    raw, _ = load_inputs(tmp_path)
    assert raw['funds']['2026:SYNTHETIC001']['start_price'] == '100'
    assert not raw.get('ownership')


def test_cancel_fund_input_changes_preserves_saved_values(tmp_path):
    app = launch(tmp_path)
    before = load_inputs(tmp_path)
    review_inputs(app)
    by_label(app.text_input, 'Year-start price').set_value('987')
    by_label(app.button, 'Cancel').click().run()
    assert not app.exception and load_inputs(tmp_path) == before
    review_inputs(app)
    assert by_label(app.text_input, 'Year-start price').value != '987'


def test_inactive_tax_view_does_not_fetch_or_calculate(tmp_path):
    create_tax_sample(tmp_path)
    with patch('portfolio_app.interface.views.taxes.tax_ui.render_taxes') as render:
        app = AppTest.from_string('from pathlib import Path\nfrom portfolio_app.interface.ui import render_app\n'
            f'render_app(Path({str(tmp_path)!r}), demo=True)', default_timeout=20).run()
        assert not app.exception and not render.called


def test_inputs_survive_navigation(tmp_path):
    app = launch(tmp_path)
    by_label(app.radio, 'Calculation year').set_value(2025).run()
    by_label(app.number_input, 'Available allowance · 2026 (€)').set_value(50.).run()
    assert all(isinstance(key, str) for key in app.session_state['parsed_inputs'])
    activate(app, 'Overview')
    assert not app.exception
    activate(app, 'Taxes')
    assert by_label(app.radio, 'Calculation year').value == 2025
    assert by_label(app.number_input, 'Available allowance · 2026 (€)').value == 50
    assert not app.exception


def test_default_view_keeps_optional_inputs_out_of_main_form(tmp_path):
    app = launch(tmp_path)
    assert not app.text_input
    assert not app.selectbox and not app.multiselect
    assert not any(w.proto.popover.label in ('Filter', 'Tax settings') for w in app.get('popover'))
    assert [group.label for group in app.pills] == ['Broker / account', 'ETFs']
    assert len(app.metric) == 3


def test_year_without_a_published_rule_never_borrows_a_prior_annual_rate(tmp_path, monkeypatch):
    from datetime import date
    from portfolio_app.interface.views.taxes import tax_ui

    class NewYear(date):
        @classmethod
        def today(cls):
            return date(2027, 1, 1)

    monkeypatch.setattr(tax_ui, 'date', NewYear)
    monkeypatch.setattr(tax_ui, 'RULES', {y: rule for y, rule in tax_ui.RULES.items() if y <= 2026})
    app = launch(tmp_path)
    years = by_label(app.radio, 'Calculation year')
    assert years.value == 2026 and '2027' not in years.options
    assert any('2026 · Historical estimate' in caption.value for caption in app.caption)
    assert not app.exception and not app.error


def test_search_updates_matching_rows_without_discarding_earlier_selections():
    app = AppTest.from_string("""
import streamlit as st
from portfolio_app.interface.shared.visible_choices import select_scope
options = {i: 'Fund ' + str(i) for i in range(12)}
chosen, _ = select_scope('ETFs', options, 'tax_funds_example')
st.session_state.selected = chosen
""").run()
    assert app.session_state.selected == list(range(12))
    app.text_input[0].set_value('fUND 1').run()
    assert app.pills[0].value == [1, 10, 11]
    assert app.session_state.selected == list(range(12))
    by_label(app.button, 'Clear matches').click().run()
    assert app.session_state.selected == [0, *range(2, 10)]
    app.pills[0].set_value([10]).run()
    app.text_input[0].set_value('unlisted').run()
    assert not app.pills and app.caption[0].value == 'No matching rows.'
    app.text_input[0].set_value('').run()
    assert app.session_state.selected == app.pills[0].value == [0, *range(2, 11)]
    by_label(app.button, 'Clear selection').click().run()
    assert app.session_state.selected == app.pills[0].value == []
    app.text_input[0].set_value('fund 1').run()
    by_label(app.button, 'Select matches').click().run()
    app.text_input[0].set_value('').run()
    assert app.session_state.selected == app.pills[0].value == [1, 10, 11]
    by_label(app.button, 'Select all').click().run()
    assert app.session_state.selected == app.pills[0].value == list(range(12))
    assert not app.exception and not app.error


def test_accumulating_funds_calculate_automatically_with_existing_metadata(tmp_path, monkeypatch):
    from portfolio_app.analytics.fundamentals import FundFee
    from portfolio_app.taxes.tax_evidence import save_inputs
    app = launch(tmp_path)
    raw, revision = load_inputs(tmp_path)
    for value in raw['funds'].values():
        value.pop('distribution_mode')
    save_inputs(tmp_path, raw, revision)
    policy = FundFee(.001, 'https://example.invalid/invented-policy', '2026-01-01', accumulating=True)
    monkeypatch.setattr('portfolio_app.analytics.fundamentals.PUBLIC_FEES', dict(SYNTHETIC001=policy, SYNTHETIC002=policy))
    app.run()
    assert not app.exception and not app.error
    assert by_label(app.metric, 'Vorabpauschale').value == '€560.00'
    assert set(list_frame(app, 'Fund tax estimates')['Status']) == {'Accumulating'}
    by_label(app.radio, 'Calculation year').set_value(2025).run()
    assert by_label(app.metric, 'Vorabpauschale').value == '€442.75'
    assert set(list_frame(app, 'Fund tax estimates')['Status']) == {'Accumulating'}


def test_tax_interactions_reuse_price_index_until_evidence_changes(tmp_path, monkeypatch):
    from portfolio_app.interface.views.taxes import tax_ui
    from portfolio_app.performance.history_observations import Observation, ObservationStore, save_observations
    snapshots = []
    original = tax_ui.observation_market
    def recorded(item, index, year, boundary):
        snapshots.append(index)
        return original(item, index, year, boundary)
    monkeypatch.setattr(tax_ui, 'observation_market', recorded)
    app = launch(tmp_path)
    initial = snapshots[0]
    by_label(app.radio, 'Calculation year').set_value(2025).run()
    assert all(index is initial for index in snapshots)
    new_price = Observation('invented', 'price', 'invented-position', '2025-01-02', D('90'), 'EUR')
    save_observations(tmp_path, ObservationStore((new_price,)), None)
    app.run()
    assert not app.exception
    assert snapshots[-1] is not initial
    assert snapshots[-1]['invented-position'] == (new_price,)


def test_tax_candidates_depend_on_fund_identities_not_constituents(tmp_path, monkeypatch):
    from portfolio_app.interface.views.taxes import tax_ui
    original = tax_ui.candidates
    calls = []
    def counted(*args):
        calls.append(1)
        return original(*args)
    monkeypatch.setattr(tax_ui, 'candidates', counted)
    app = launch(tmp_path)
    etfs = tmp_path / 'etfs'
    etfs.mkdir(exist_ok=True)
    (etfs / 'invented.yaml').write_text('fund_id: invented\nname: Invented fund\nisin: ZZ0000000001\n'
        'tickers: [INVENTED]\nas_of: 2025-10-01\nsource: Invented data\nholdings_file: invented.csv\n')
    path = etfs / 'invented.csv'
    path.write_text('constituent_id,name,ticker,isin,weight\na,Invented A,,,0.5\n')
    calls.clear()
    app.run()
    assert not app.exception and len(calls) == 1
    path.write_text(path.read_text().replace('0.5', '0.25'))
    app.run()
    assert not app.exception and len(calls) == 1


def test_allowance_edits_reuse_projected_ownership(tmp_path, monkeypatch):
    from portfolio_app.interface.views.taxes import tax_ui

    observed = {}
    original = tax_ui.result_for
    def capture(item, *args, **kwargs):
        observed[item.key] = item.holding
        return original(item, *args, **kwargs)
    monkeypatch.setattr(tax_ui, 'result_for', capture)
    app = launch(tmp_path)
    by_label(app.radio, 'Calculation year').set_value(2025).run()
    previous = observed.copy()
    observed.clear()
    by_label(app.number_input, 'Available allowance · 2026 (€)').set_value(100.).run()
    assert by_label(app.metric, 'Estimated tax').value == '€55.36'
    assert previous.keys() == observed.keys() and observed
    assert all(holding is previous[key] for key, holding in observed.items())


def test_year_change_keeps_selected_accounts_and_funds_and_resets_allowance(tmp_path):
    app = launch(tmp_path)
    year = lambda: by_label(app.radio, 'Calculation year')
    accounts = lambda: by_label(app.pills, 'Broker / account')
    funds = lambda: by_label(app.pills, 'ETFs')
    year().set_value(2025).run()
    accounts().set_value(['Invented broker A']).run()
    selected = funds().value[:1]
    funds().set_value(selected).run()
    by_label(app.number_input, 'Available allowance · 2026 (€)').set_value(50.).run()
    year().set_value(2024).run()
    assert accounts().value == ['Invented broker A'] and funds().value == selected
    assert by_label(app.number_input, 'Available allowance · 2025 (€)').value == 0
    accounts().set_value(['Invented broker B']).run()
    assert not funds().value
    assert any('Outside this selection' in caption.value for caption in app.caption)
    accounts().set_value(['Invented broker A']).run()
    assert funds().value == selected
    funds().set_value([]).run()
    year().set_value(2025).run()
    assert not funds().value and accounts().value == ['Invented broker A']
    assert not app.exception and not app.error


def test_unknown_policy_recovery_and_exemption_reset(tmp_path, monkeypatch):
    from portfolio_app.taxes.tax_evidence import save_inputs

    app = launch(tmp_path)
    raw, revision = load_inputs(tmp_path)
    for fund in raw['funds'].values():
        del fund['exemption']
        del fund['distribution_mode']
    save_inputs(tmp_path, raw, revision)
    by_label(app.radio, 'Calculation year').set_value(2025).run()
    assert set(list_frame(app, 'Fund tax estimates').Status) == {'Check whether the fund accumulates or distributes'}
    review_inputs(app)
    assert not any('payouts' in field.label for field in app.text_input)
    by_label(app.radio, 'Distribution policy').set_value('Accumulating / no distributions').run()
    by_label(app.button, 'Save tax inputs').click().run()
    assert not app.exception and not app.error
    assert 'exemption' not in load_inputs(tmp_path)[0]['funds']['2025:SYNTHETIC001']
    assert any('0% Teilfreistellung applied' in c.value for c in app.caption)
    assert by_label(app.metric, 'Taxable amount').value == '€265.65'
    monkeypatch.setattr('portfolio_app.interface.views.taxes.tax_ui.issuer_profiles', lambda _: {
        'SYNTHETIC001': dict(source='https://example.invalid/invented', as_of='2025-01-02',
                             policy='Accumulating', german_tax_category='Aktienfonds')})
    app.run()
    assert by_label(app.metric, 'Taxable amount').value == '€185.96'
    review_inputs(app)
    by_label(app.radio, 'Teilfreistellung').set_value(D(0))
    by_label(app.button, 'Save tax inputs').click().run()
    assert not app.exception and by_label(app.metric, 'Taxable amount').value == '€265.65'
    assert load_inputs(tmp_path)[0]['funds']['2025:SYNTHETIC001']['exemption'] == '0'
    review_inputs(app)
    by_label(app.button, 'Reset rate').click().run()
    by_label(app.button, 'Save tax inputs').click().run()
    assert by_label(app.metric, 'Taxable amount').value == '€185.96'
    assert not any('0% Teilfreistellung applied' in c.value for c in app.caption)


def test_legacy_zero_is_preserved_and_flagged_until_reviewed(tmp_path, monkeypatch):
    from portfolio_app.taxes.tax_evidence import save_inputs

    monkeypatch.setattr('portfolio_app.interface.views.taxes.tax_ui.issuer_profiles', lambda _: {
        'SYNTHETIC001': dict(source='https://example.invalid/invented', as_of='2025-01-02',
                             policy='Accumulating', german_tax_category='Aktienfonds')})
    app = launch(tmp_path)
    raw, revision = load_inputs(tmp_path)
    raw['funds']['2025:SYNTHETIC001']['exemption'] = '0'
    save_inputs(tmp_path, raw, revision)
    by_label(app.radio, 'Calculation year').set_value(2025).run()
    assert any('0% Teilfreistellung applied' in c.value for c in app.caption)
    review_inputs(app)
    assert by_label(app.radio, 'Teilfreistellung').value == 'Saved'
    by_label(app.button, 'Save tax inputs').click().run()
    assert any('0% Teilfreistellung applied' in c.value for c in app.caption)
    review_inputs(app)
    by_label(app.radio, 'Teilfreistellung').set_value(D(0))
    by_label(app.button, 'Save tax inputs').click().run()
    assert not any('0% Teilfreistellung applied' in c.value for c in app.caption)
    assert load_inputs(tmp_path)[0]['funds']['2025:SYNTHETIC001']['exemption_confirmed']


def test_reference_fallback_only_for_unknown_and_no_repeated_work_on_failed_write(tmp_path, monkeypatch):
    from datetime import date
    from types import SimpleNamespace
    from portfolio_app.interface.views.taxes import tax_ui
    from portfolio_app.taxes import firds
    year = date.today().year - 2
    latest = firds.publication(date.today().year, date.today()).year
    isins = {'invented-1', 'invented-2', 'invented-3'}
    history = firds.Snapshot(date(year, 12, 1), dict(zip(sorted(isins), ['Conflict', 'Mixed', 'Unknown'])))
    current = firds.Snapshot(date(latest, 1, 1), dict.fromkeys(isins, 'Accumulating'))
    monkeypatch.setattr(tax_ui, 'st', SimpleNamespace(session_state={}))
    monkeypatch.setattr(tax_ui, 'cached_input', lambda key, stamp, load, **kwargs: load())
    monkeypatch.setattr(firds, 'read_snapshot', lambda directory, period: history if period == year else current)
    requests = []
    def queue(directory, period, cached, *, force):
        requests.append(period)
        return period == latest
    monkeypatch.setattr(firds, 'request_snapshot', queue)
    assert tax_ui._references(tmp_path, year, isins, demo=True, retry=False) == ({}, set())
    assert tax_ui._references(tmp_path, year, set(), demo=False, retry=False) == ({}, set())
    assert not requests
    for retry, count in [(False, 1), (False, 1), (True, 2)]:
        result, jobs = tax_ui._references(tmp_path, year, isins, demo=False, retry=retry)
        assert result == {'invented-1': history, 'invented-2': history, 'invented-3': current}
        assert requests.count(latest) == count


def test_detected_values_stay_automatic_when_only_the_payout_changes(tmp_path, monkeypatch):
    from portfolio_app.taxes.tax_evidence import save_inputs

    app = launch(tmp_path)
    raw, revision = load_inputs(tmp_path)
    key = '2025:SYNTHETIC001'
    raw['funds'][key] = {}
    save_inputs(tmp_path, raw, revision)
    market = dict(start_price='100', end_price='115', distributions='0.5', distribution_count=1)
    monkeypatch.setattr('portfolio_app.interface.views.taxes.tax_ui.read_market', lambda *_: market)
    monkeypatch.setattr('portfolio_app.interface.views.taxes.tax_ui.issuer_profiles', lambda _: {
        'SYNTHETIC001': dict(source='https://example.invalid/invented', as_of='2025-01-02',
                             policy='Distributing', german_tax_category='Aktienfonds')})
    by_label(app.radio, 'Calculation year').set_value(2025).run()
    review_inputs(app)
    assert by_label(app.radio, 'Distribution policy').value == 'Distributing'
    assert by_label(app.radio, 'Teilfreistellung').value == D('.30')
    assert by_label(app.text_input, 'Year-end price').value == '115'
    assert by_label(app.text_input, 'Gross payouts per share (€)').value == '0.5'
    by_label(app.text_input, 'Gross payouts per share (€)').set_value('1,25').run()
    by_label(app.radio, 'Distribution policy').set_value('Accumulating / no distributions').run()
    by_label(app.button, 'Reset policy').click().run()
    assert by_label(app.text_input, 'Gross payouts per share (€)').value == '1,25'
    assert any(m.label == 'Vorabpauschale' and m.value == '€52.10' for m in app.metric)
    assert load_inputs(tmp_path)[0] == raw
    by_label(app.button, 'Save tax inputs').click().run()
    saved = load_inputs(tmp_path)[0]['funds'][key]
    assert saved['distribution_mode'] == 'Automatic' and saved['payout_override'] == '1.25'
    assert 'exemption' not in saved and not saved['start_price'] and not saved['end_price']
    assert not saved.get('source')
    review_inputs(app)
    by_label(app.button, 'Reset payouts').click().run()
    assert by_label(app.text_input, 'Gross payouts per share (€)').value == '0.5'
    by_label(app.text_input, 'Year-start price').set_value('abc').run()
    assert by_label(app.button, 'Save tax inputs').disabled and app.error
    by_label(app.button, 'Reset start price').click().run()
    assert by_label(app.text_input, 'Year-start price').value == '100'
    by_label(app.button, 'Save tax inputs').click().run()
    assert 'payout_override' not in load_inputs(tmp_path)[0]['funds'][key]


def test_stale_account_lots_require_confirmation_and_stay_scoped(tmp_path):
    from portfolio_app.taxes.tax_evidence import save_inputs
    app = launch(tmp_path)
    by_label(app.radio, 'Calculation year').set_value(2025).run()
    table = list_data(app, 'Fund tax estimates')
    row = next(r for r in table['rows'] if r['Fund'] == 'Invented Alpha' and r['Account'] == 'Invented broker A')
    key = '2025:' + row['id']
    raw, revision = load_inputs(tmp_path)
    original = dict(fingerprint='b'*64, lots=[dict(quantity='12', acquired='2025-07-01')])
    raw['ownership'] = {key: original}
    save_inputs(tmp_path, raw, revision)
    app.run()
    review_inputs(app)
    assert by_label(app.checkbox, 'Complete acquisition history · Invented broker A').value
    by_label(app.button, 'Save tax inputs').click().run()
    assert load_inputs(tmp_path)[0]['ownership'][key] == original
    review_inputs(app)
    by_label(app.checkbox, 'Confirm lots after history changes').check().run()
    assert any(m.value == '€10.63' for m in app.metric)
    by_label(app.button, 'Save tax inputs').click().run()
    saved = load_inputs(tmp_path)[0]['ownership']
    assert list(saved) == [key] and saved[key]['fingerprint'] != original['fingerprint']
    review_inputs(app, 'Invented broker B')
    assert not any('acquisition history' in field.label for field in app.checkbox)
