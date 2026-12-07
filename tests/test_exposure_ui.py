import pandas as pd
import pytest

from test_etf_selection import multi_fund_workspace as multi_fund_workspace, effective
from test_ui import launch, by_label, selected_value
from list_helpers import exposure_breakdown, list_data


def test_default_exposure_is_all_assets_without_chart_or_label_requirement(multi_fund_workspace):
    app = launch(multi_fund_workspace)
    assert not app.exception
    assert by_label(app.get('button_group'), 'Exposure view').value == 'Assets'
    assert by_label(app.toggle, 'Break down ETFs').value
    table = effective(app)
    assert table['Total'].sum() == 300
    assert table['Allocation %'].sum() == pytest.approx(100)
    assert table.loc[table.Asset.eq('Invented Alpha'), 'Total'].tolist() == [175]
    by_label(app.text_input, 'Search exposure').set_value('zz1111111111').run()
    match = effective(app)
    assert match.Asset.tolist() == ['Invented Alpha']
    assert match['Allocation %'].tolist() == pytest.approx([100 * 175 / 300])
    by_label(app.text_input, 'Search exposure').set_value('').run()
    assert len(app.tabs[1].get('plotly_chart')) == 0
    assert by_label(app.tabs[1].metric, 'Current value').value == '€300.00'
    assert by_label(app.tabs[1].metric, 'Portfolio share').value == '100.0%'
    assert not any('source positions' in caption.value or 'use a proxy' in caption.value for caption in app.tabs[1].caption)
    assert list_data(app, 'Exposure assets')['maxHeight'] == 620
    data = list_data(app, 'Exposure assets')
    assert data['rows']['fields'] == ['asset_id', *(column['key'] for column in data['columns'])]
    assert 'Ticker' not in data['rows']['fields'] and 'Direct' not in data['rows']['fields']
    by_label(app.checkbox, 'Show tickers').check().run()
    assert 'Ticker' in list_data(app, 'Exposure assets')['rows']['fields']
    by_label(app.toggle, 'Break down ETFs').set_value(False).run()
    table = effective(app)
    assert table['Total'].sum() == 300
    assert exposure_breakdown(app)['ETF-derived'].sum() == 0
    assert list_data(app, 'Exposure assets')['maxHeight'] is None


def test_fund_components_reused_until_constituent_evidence_changes(multi_fund_workspace, monkeypatch):
    from portfolio_app.funds import etf

    original = etf._component_columns
    calls = []
    def observed(fund, resolve):
        calls.append(fund.fund_id)
        return original(fund, resolve)
    monkeypatch.setattr(etf, '_component_columns', observed)

    app = launch(multi_fund_workspace)
    assert effective(app).loc[lambda r: r.Asset.eq('Invented Alpha'), 'Total'].item() == 175.
    assert sorted(calls) == ['emerging', 'world']
    by_label(app.get('button_group'), 'Exposure view').set_value('Themes & sectors').run()
    assert not app.exception
    assert len(calls) == 2  # Primary value, targets and performance used the same weights.

    path = multi_fund_workspace / 'etfs' / 'world.csv'
    path.write_text(path.read_text().replace(',0.5,equity', ',0.6,equity'))
    by_label(app.get('button_group'), 'Exposure view').set_value('Assets').run()
    assert not app.exception
    assert effective(app).loc[lambda r: r.Asset.eq('Invented Alpha'), 'Total'].item() == 185.
    assert 'world' in calls[2:]


@pytest.mark.parametrize('language', ['en', 'de'])
def test_scope_before_first_assignment_keeps_holdings_file_intact(multi_fund_workspace, monkeypatch, language):
    from portfolio_app.localization import catalog, save_choice

    monkeypatch.setenv('PORTFOLIO_LOCALIZATION_REVIEW', '1')
    save_choice('language', language)
    directory = multi_fund_workspace
    holdings = directory / 'holdings.csv'
    rows = pd.read_csv(holdings).drop(columns=['bucket_id'], errors='ignore')
    rows.to_csv(holdings, index=False)
    initial = holdings.read_bytes()
    (directory / 'allocation.yaml').write_text('version: 2\nbuckets:\n  - id: named\n    name: Ohne Zuordnung\n')
    app = launch(directory)
    translate = catalog(language, drafts=True).gettext
    assert not app.exception
    all_rows = list_data(app, translate('Exposure assets'))['rows']
    scope = by_label(app.selectbox, translate('Source scope'))
    assert 'Ohne Zuordnung' in scope.options
    assert ('Ohne Zuordnung (Systemoption)' if language == 'de' else 'Unassigned') in scope.options
    scope.set_value('named').run()
    assert not app.exception
    assert translate('No holdings match the selected filters.') in [item.value for item in app.info]
    app.selectbox(key='exposure_scope').set_value('unassigned').run()
    assert not app.exception
    assert app.selectbox(key='exposure_scope').value == 'unassigned'
    assert list_data(app, translate('Exposure assets'))['rows'] == all_rows
    assert holdings.read_bytes() == initial


def test_source_scope_filters_before_expansion_search_retains_denominator(multi_fund_workspace):
    path = multi_fund_workspace / 'holdings.csv'
    rows = pd.read_csv(path).fillna('')
    rows['portfolio'] = ['Satellite', 'Core', 'Core', 'Core']
    rows.to_csv(path, index=False)
    app = launch(multi_fund_workspace)
    assert by_label(app.button, 'Clear filters').disabled
    by_label(app.selectbox, 'Source scope').set_value('Core').run()
    assert not by_label(app.button, 'Clear filters').disabled
    assert not app.exception
    assert selected_value(app) == '€200.00'
    by_label(app.text_input, 'Search exposure').set_value('Alpha').run()
    table = effective(app)
    assert table.Asset.tolist() == ['Invented Alpha']
    breakdown = exposure_breakdown(app)
    assert breakdown['Direct'].tolist() == [0]
    assert breakdown['ETF-derived'].tolist() == [75]
    assert table['Allocation %'].tolist() == [37.5]
    by_label(app.button, 'Clear filters').click().run()
    assert by_label(app.selectbox, 'Source scope').value == ''
    assert by_label(app.text_input, 'Search exposure').value == ''
    assert effective(app)['Total'].sum() == 300
    assert by_label(app.button, 'Clear filters').disabled
    picker = by_label(app.multiselect, 'Holdings')
    selected_ids = picker.value
    picker.set_value(selected_ids[1:]).run()
    assert any('Excluded holdings: Invented Alpha' in c.value for c in app.caption)
    by_label(app.multiselect, 'Holdings').set_value([]).run()
    assert not by_label(app.button, 'Clear filters').disabled
    assert any(f'{len(selected_ids)} holdings excluded' in c.value for c in app.caption)
    by_label(app.button, 'Clear filters').click().run()
    assert not any(c.value.startswith('Source filters ·') for c in app.caption)
    by_label(app.multiselect, 'Portfolio').set_value(['Core']).run()
    assert any(c.value == 'Source filters · Portfolio' for c in app.caption)


def test_missing_source_value_stays_visible_and_percentages_are_unavailable(multi_fund_workspace):
    path = multi_fund_workspace / 'holdings.csv'
    path.write_text(path.read_text().replace('FUND-C,ZZ4444444444,0,', 'FUND-C,ZZ4444444444,1,'))
    app = launch(multi_fund_workspace)
    assert not app.exception
    table = effective(app)
    assert table.loc[table.Asset.eq('Unsupported Fund'), 'Total'].isna().all()
    assert table['Allocation %'].isna().all()
    assert any('full portfolio percentages are blank' in warning.value for warning in app.warning)


def test_refresh_controls_open_from_a_notification(multi_fund_workspace):
    app = launch(multi_fund_workspace)
    assert not any(button.label == 'Refresh ETF holdings now' for button in app.button)
    app.session_state['exposure_notification_sources'] = True
    app.run()
    assert not app.exception
    assert by_label(app.button, 'Refresh ETF holdings now').disabled  # Offline demo.


def test_saved_category_filters_and_chart_keep_distinct_source_ids(multi_fund_workspace):
    import yaml

    directory = multi_fund_workspace
    holdings = pd.read_csv(directory / 'holdings.csv')
    holdings['bucket_id'] = ['Unspecified', 'lower', '', '']
    holdings['portfolio_category'] = 'Core'
    holdings.loc[holdings.id.eq('unsupported'), 'shares'] = 1  # Unpriced and unassigned.
    holdings.to_csv(directory / 'holdings.csv', index=False)
    (directory / 'allocation.yaml').write_text(yaml.safe_dump({'version': 2, 'buckets': [
        {'id': 'north', 'name': 'North', 'target': .5}, {'id': 'south', 'name': 'South', 'target': .5},
        {'id': 'Unspecified', 'name': 'Listed', 'parent': 'north', 'target': 1},
        {'id': 'lower', 'name': 'Listed', 'parent': 'south', 'target': 1},
    ]}))
    app = launch(directory)
    category = by_label(app.multiselect, 'Portfolio category')
    assert set(category.options) == {'North › Listed', 'South › Listed', 'Unassigned'}
    assert by_label(app.multiselect, 'Portfolio Category (position field)').options == ['Core']
    by_label(app.get('button_group'), 'Exposure view').set_value('Themes & sectors').run()
    grouping = by_label(app.selectbox, 'Group by')
    assert 'Portfolio category' in grouping.options and 'Portfolio Category (position field)' in grouping.options
    grouping.set_value('metadata:bucket_id').run()
    assert not app.exception
    values = next(item.value for item in app.dataframe if 'Category' in item.value and 'Value' in item.value)
    amounts = values.set_index(values.Category.str.strip()).Value
    assert amounts['North › Listed'] == 100 and amounts['South › Listed'] == 100
    assert amounts['Unassigned'] == 100
    by_label(app.multiselect, 'Portfolio category').set_value(['lower']).run()
    assert selected_value(app) == '€100.00'
    assert any(c.value == 'Source filters · Portfolio category' for c in app.caption)
