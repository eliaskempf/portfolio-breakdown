"""Synthetic multi-fund portfolios for master and per-fund look-through."""

import json

import pytest
import yaml
from streamlit.testing.v1 import AppTest

from test_ui import display_setting, by_label, launch, theme_view
from list_helpers import exposure_breakdown, list_frame
from test_ui import activate


@pytest.fixture
def multi_fund_workspace(tmp_path):
    (tmp_path / 'holdings.csv').write_text(
        'id,name,ticker,isin,shares,acquisition_price,acquisition_currency,target_allocation,instrument_type,exposure_kind\n'
        'company,Invented Alpha,COMPANY,ZZ1111111111,1,20,EUR,0.2,equity,equity\n'
        'world,Synthetic World,FUND-A,ZZ2222222222,1,20,EUR,0.4,etf,equity\n'
        'emerging,Synthetic Emerging,FUND-B,ZZ3333333333,1,20,EUR,0.4,etf,equity\n'
        'unsupported,Unsupported Fund,FUND-C,ZZ4444444444,0,,,0,etf,unknown\n'
    )
    (tmp_path / 'demo_prices.json').write_text(json.dumps({'prices': {
        ticker: {'price': 100, 'currency': 'EUR', 'observed_at': '2026-01-01T12:00:00+00:00'}
        for ticker in ['COMPANY', 'FUND-A', 'FUND-B']}, 'fx': {}}))
    directory = tmp_path / 'etfs'
    directory.mkdir()
    for fund_id, name, isin, ticker, weight in [
        ('world', 'Synthetic World', 'ZZ2222222222', 'FUND-A', .5),
        ('emerging', 'Synthetic Emerging', 'ZZ3333333333', 'FUND-B', .25),
    ]:
        (directory / f'{fund_id}.csv').write_text(
            'constituent_id,name,ticker,isin,weight,instrument_type\n'
            f'company,Invented Alpha,COMPANY,ZZ1111111111,{weight},equity\n'
        )
        (directory / f'{fund_id}.yaml').write_text(yaml.safe_dump({
            'fund_id': fund_id, 'name': name, 'isin': isin, 'tickers': [ticker],
            'as_of': '2026-01-01', 'source': 'https://example.invalid/synthetic-holdings',
            'holdings_file': f'{fund_id}.csv', 'equity_fund': True,
        }))
    return tmp_path


def individual_funds(app):
    by_label(app.button, 'ETF sources').click().run()
    by_label(app.segmented_control, 'ETF sources').set_value('Individual ETFs').run()


def effective(app):
    return list_frame(app, 'Exposure assets')


def test_search_keeps_hidden_fund_choices_and_empty_results(tmp_path):
    app = AppTest.from_string(f"""
from pathlib import Path
from datetime import date
import pandas as pd
from portfolio_app.funds.etf import FundSnapshot
from portfolio_app.interface.views.funds.etf_selection import render_etf_choices
directory = Path({str(tmp_path)!r})
funds = [FundSnapshot(str(i), f'Invented fund {{i}}', f'ZZ{{i:010d}}', (), date(2026,1,1),
                      'Invented', pd.DataFrame(), None) for i in range(8)]
rows = [dict(isin=f.isin, name=f.name, instrument_type='etf') for f in funds]
render_etf_choices(pd.DataFrame(rows), funds, directory)
""").run()
    by_label(app.toggle, 'Invented fund 3').set_value(False).run()
    app.text_input[0].set_value('ZZ0000000006').run()
    assert [t.label for t in app.toggle] == ['Invented fund 6']
    app.toggle[0].set_value(False).run()
    app.text_input[0].set_value('unmatched').run()
    assert not app.toggle and app.caption[0].value == 'No matching rows.'
    app.text_input[0].set_value('').run()
    assert not app.exception
    assert [t.label for t in app.toggle if not t.value] == ['Invented fund 3', 'Invented fund 6']


def test_master_expands_all_and_per_fund_switch_preserves_totals_and_choices(multi_fund_workspace):
    path = multi_fund_workspace / 'holdings.csv'
    before = path.read_bytes()
    app = launch(multi_fund_workspace)
    individual_funds(app)
    assert not app.exception
    assert not any('Unsupported Fund' in info.value for info in app.info)
    display_setting(app, 'Show sold positions', True)
    assert by_label(app.toggle, 'Break down ETFs').value
    by_label(app.toggle, 'Break down ETFs').set_value(True).run()
    assert not app.exception and not app.error
    assert by_label(app.toggle, 'Synthetic World').value
    assert by_label(app.toggle, 'Synthetic Emerging').value
    assert any('No breakdown available: Unsupported Fund' in info.value for info in app.info)
    table = effective(app)
    assert table.loc[table.Asset == 'Invented Alpha', 'Total'].iloc[0] == 175.
    assert table['Total'].sum() == 300.
    by_label(app.toggle, 'Synthetic World').set_value(False).run()
    assert not app.exception and not app.error
    table = effective(app)
    assert table.loc[table.Asset == 'Invented Alpha', 'Total'].iloc[0] == 125.
    assert table.loc[table.Asset == 'Synthetic World', 'Total'].iloc[0] == 100.
    assert table['Total'].sum() == 300.
    app.session_state['etf_setup_open'] = None
    app.run()
    assert not any(t.label == 'Synthetic World' for t in app.toggle)
    assert effective(app).loc[lambda t: t.Asset == 'Invented Alpha', 'Total'].item() == 125.
    individual_funds(app)
    # Targets follow the same selective expansion, and the intact fund retains
    # its own performance instead of inheriting missing constituent history.
    theme_view(app)
    chart = next(item.value for item in app.dataframe if 'Category' in item.value and 'Target portfolio %' in item.value)
    world = chart.loc[chart.Category == 'Synthetic World'].iloc[0]
    assert world['Target portfolio %'] == 40.
    assert world['Performance coverage'] == 'Complete'
    assert chart['Target portfolio %'].sum() == pytest.approx(100.)
    by_label(app.toggle, 'Break down ETFs').set_value(False).run()
    by_label(app.toggle, 'Break down ETFs').set_value(True).run()
    assert not by_label(app.toggle, 'Synthetic World').value
    assert by_label(app.toggle, 'Synthetic Emerging').value
    assert path.read_bytes() == before


def test_companies_only_respects_individual_fund_expansion(multi_fund_workspace):
    app = launch(multi_fund_workspace)
    individual_funds(app)
    by_label(app.toggle, 'Break down ETFs').set_value(True).run()
    by_label(app.toggle, 'Synthetic World').set_value(False).run()
    by_label(app.checkbox, 'Companies only').check().run()
    assert not app.exception and not app.error
    companies = list_frame(app, 'Company exposure')
    assert companies['Total'].sum() == 125.
    app.session_state['company_unresolved'] = True
    app.run()
    unresolved = next(item.value for item in app.dataframe if 'Status' in item.value and 'Exposure' in item.value)
    assert 'Synthetic World' in unresolved.Exposure.tolist()


def test_company_search_reuses_ownership_until_positions_or_fund_weights_change(multi_fund_workspace, monkeypatch):
    from portfolio_app.interface.views.exposure import stock_ui
    calculate = stock_ui.stock_exposure
    calls = []

    def count(*args, **kwargs):
        calls.append(1)
        return calculate(*args, **kwargs)

    monkeypatch.setattr(stock_ui, 'stock_exposure', count)

    app = launch(multi_fund_workspace)
    assert not calls
    by_label(app.checkbox, 'Companies only').check().run()

    def visible_totals():
        assert not app.exception and not app.error
        return list_frame(app, 'Company exposure')['Total'].tolist()

    assert visible_totals() == [175.]
    by_label(app.text_input, 'Search exposure').set_value('absent synthetic name').run()
    assert any(info.value == 'No companies match this search.' for info in app.info)
    by_label(app.text_input, 'Search exposure').set_value('alpha').run()
    assert visible_totals() == [175.]
    assert len(calls) == 1

    weights = multi_fund_workspace / 'etfs' / 'world.csv'
    weights.write_text(weights.read_text().replace(',0.5,equity', ',0.2,equity'))
    app.run()
    assert visible_totals() == [145.]
    assert len(calls) == 2
    by_label(app.multiselect, 'Holdings').set_value(['company', 'world']).run()
    assert visible_totals() == [120.]
    assert len(calls) == 3


def test_company_search_keeps_source_rows_with_their_company(multi_fund_workspace):
    with (multi_fund_workspace / 'etfs' / 'world.csv').open('a') as holdings:
        holdings.write('invented-beta,Invented Beta,BETA,ZZ5555555555,0.2,equity\n')
    app = launch(multi_fund_workspace)
    by_label(app.checkbox, 'Companies only').check().run()
    app.session_state['company_sources'] = True
    app.session_state['company_unresolved'] = True
    app.run()

    def sources():
        return next(item.value for item in app.dataframe if 'Origin' in item.value)

    def unresolved():
        return next(item.value for item in app.dataframe if 'Exposure' in item.value and 'Status' in item.value)

    assert set(sources().Company) == {'Invented Alpha', 'Invented Beta'}
    coverage = unresolved()
    def search(query):
        by_label(app.text_input, 'Search exposure').set_value(query).run()

    search(' aLPHA ')
    assert not app.exception
    summary = list_frame(app, 'Company exposure')
    assert summary.Company.tolist() == ['Invented Alpha']
    assert summary['Whole-portfolio %'].item() == pytest.approx(100 * 175 / 300)
    detail = sources()
    assert set(detail.Company) == {'Invented Alpha'}
    assert detail.groupby('Origin').Value.sum().to_dict() == {'Direct': 100, 'ETF-derived': 75}
    assert set(detail['Source instrument']) == {'Invented Alpha', 'Synthetic Emerging', 'Synthetic World'}
    assert {'Source position', 'Company ID'}.isdisjoint(detail.columns)
    assert unresolved().equals(coverage)

    search('zz5555555555')
    assert set(sources().Company) == {'Invented Beta'}
    search('175.0')
    assert any(info.value == 'No companies match this search.' for info in app.info)
    assert not any('Origin' in item.value for item in app.dataframe)
    assert unresolved().equals(coverage)
    search('')
    app.session_state['company_sources'] = True
    app.run()
    assert set(sources().Company) == {'Invented Alpha', 'Invented Beta'}


def test_proxy_status_and_newly_supported_funds_default_on(multi_fund_workspace):
    directory = multi_fund_workspace / 'etfs'
    path = directory / 'world.yaml'
    manifest = yaml.safe_load(path.read_text())
    manifest['proxy_source'] = 'Invented same-index fund; approximate exposure'
    path.write_text(yaml.safe_dump(manifest))
    app = launch(multi_fund_workspace)
    individual_funds(app)
    display_setting(app, 'Show sold positions', True)
    by_label(app.toggle, 'Break down ETFs').set_value(True).run()
    assert by_label(app.toggle, 'Synthetic World (proxy)').value
    assert any('Proxy:' in item.value for item in app.caption)
    by_label(app.toggle, 'Synthetic Emerging').set_value(False).run()
    manifest.update(fund_id='new', name='New synthetic breakdown', isin='ZZ4444444444', tickers=['FUND-C'], proxy_source='')
    (directory / 'new.yaml').write_text(yaml.safe_dump(manifest))
    app.run()
    assert not app.exception
    assert by_label(app.toggle, 'Unsupported Fund').value
    assert not by_label(app.toggle, 'Synthetic Emerging').value


def test_reviewed_company_mapping_reaches_allocation_and_stock_ui(multi_fund_workspace):
    directory = multi_fund_workspace / 'etfs'
    for name in ['world', 'emerging']:
        (directory / f'{name}.csv').write_text(
            'constituent_id,name,ticker,isin,weight,instrument_type\n'
            'invented-local-share,Invented local ordinary share,,,0.5,equity\n')
    (multi_fund_workspace / 'company-identities.yaml').write_text(yaml.safe_dump({
        'security:ZZ1111111111': 'reviewed-invented-issuer',
        'instrument:invented-local-share': 'reviewed-invented-issuer',
    }))
    app = launch(multi_fund_workspace)
    by_label(app.toggle, 'Break down ETFs').set_value(True).run()
    assert not app.exception and not app.error
    company = exposure_breakdown(app).loc[lambda x: x.Asset == 'Invented Alpha'].iloc[0]
    assert company['Direct'] == 100.
    assert company['ETF-derived'] == 100.
    by_label(app.checkbox, 'Companies only').check().run()
    assert not app.exception
    companies = list_frame(app, 'Company exposure')
    assert companies['Total'].tolist() == [200.]


def test_estimated_merge_review_undo_restore_and_reload(multi_fund_workspace):
    directory = multi_fund_workspace / 'etfs'
    for index, name in enumerate(['world', 'emerging']):
        label = 'Invented Photon NV' if index == 0 else 'INVENTED PHOTON'
        (directory / f'{name}.csv').write_text(
            'constituent_id,name,ticker,isin,weight,instrument_type\n'
            f'provider-{index},{label},,,0.5,equity\n')
    protected = {path: path.read_bytes() for path in [multi_fund_workspace / 'holdings.csv', *directory.iterdir()]}
    app = launch(multi_fund_workspace)
    by_label(app.toggle, 'Break down ETFs').set_value(True).run()
    assert not app.exception and not app.error
    assert effective(app).loc[lambda x: x.Asset.str.endswith(' *'), 'Total'].tolist() == [100.]
    assert any('Estimated name match' in item.value for item in app.caption)
    provenance = next(item.value for item in app.dataframe if 'Original asset' in item.value)
    assert set(provenance.Source) == {'Synthetic World', 'Synthetic Emerging'}
    by_label(app.button, 'Undo merge').click().run()
    assert not app.exception and not app.error
    assert not effective(app).Asset.str.endswith(' *').any()
    assert len(effective(app).loc[lambda x: x.Asset.str.contains('Photon')]) == 2
    by_label(app.checkbox, 'Companies only').check().run()
    stock = list_frame(app, 'Company exposure')
    assert len(stock) == 3  # The original direct stock plus two separate fund stocks.
    reloaded = launch(multi_fund_workspace)
    by_label(reloaded.toggle, 'Break down ETFs').set_value(True).run()
    assert not effective(reloaded).Asset.str.endswith(' *').any()
    by_label(reloaded.button, 'Restore merge').click().run()
    assert not reloaded.exception and not reloaded.error
    assert effective(reloaded).loc[lambda x: x.Asset.str.endswith(' *'), 'Total'].tolist() == [100.]
    assert all(path.read_bytes() == content for path, content in protected.items())


def test_old_company_view_restores_assets_with_filter_and_can_be_cleared(multi_fund_workspace):
    app = launch(multi_fund_workspace, tab='Overview')
    app.session_state['exposure_view'] = 'Companies'
    activate(app, 'Exposure')
    assert not app.exception
    view = by_label(app.get('button_group'), 'Exposure view')
    assert view.value == 'Assets'
    assert view.options == ['Assets', 'Themes & sectors', 'Geography']
    assert by_label(app.checkbox, 'Companies only').value
    assert list_frame(app, 'Company exposure').Total.tolist() == [175.]
    by_label(app.button, 'Clear filters').click().run()
    assert not by_label(app.checkbox, 'Companies only').value
    assert effective(app).Total.sum() == 300.


def test_interrupted_render_restores_missing_filter_widget_state(multi_fund_workspace):
    app = launch(multi_fund_workspace)
    by_label(app.multiselect, 'Holdings').set_value(['world', 'emerging']).run()
    key = app.session_state['filter_holdings_widget']
    # Recreate a session whose remembered selection survived widget cleanup.
    app = AppTest.from_string(
        'from pathlib import Path\nfrom portfolio_app.interface.ui import render_app\n'
        f'render_app(Path({str(multi_fund_workspace)!r}), demo=True)\n',
        default_timeout=15,
    )
    app.session_state['filter_holdings_widget'] = key
    app.session_state['filter_holdings_selection'] = ['world', 'emerging']
    app.run()
    assert not app.exception
    activate(app, 'Exposure')
    assert set(by_label(app.multiselect, 'Holdings').value) == {'world', 'emerging'}
    # An intentional empty selection remains empty.
    by_label(app.multiselect, 'Holdings').set_value([]).run()
    assert by_label(app.multiselect, 'Holdings').value == []


def test_reviewed_company_name_reaches_chart_and_merge_review(multi_fund_workspace):
    (multi_fund_workspace / 'company-identities.yaml').write_text('security:ZZ1111111111: invented-issuer\n')
    (multi_fund_workspace / 'company-names.yaml').write_text('invented-issuer: Invented issuer display name\n')
    app = launch(multi_fund_workspace)
    by_label(app.toggle, 'Break down ETFs').set_value(True).run()
    assert not app.exception and not app.error
    assert 'Invented issuer display name' in effective(app).Asset.tolist()
    provenance = next(item.value for item in app.dataframe if 'Original asset' in item.value)
    assert set(provenance['Original asset']) == {'Invented Alpha'}


def test_fund_selection_survives_master_hiding_it_in_the_same_rerun(multi_fund_workspace):
    app = launch(multi_fund_workspace)
    individual_funds(app)
    by_label(app.toggle, 'Break down ETFs').set_value(True).run()
    by_label(app.toggle, 'Synthetic World').set_value(False)
    by_label(app.toggle, 'Break down ETFs').set_value(False).run()
    by_label(app.toggle, 'Break down ETFs').set_value(True).run()
    assert not app.exception and not app.error
    assert not by_label(app.toggle, 'Synthetic World').value
    assert by_label(app.toggle, 'Synthetic Emerging').value


def test_return_visits_reuse_expansion_and_invalidate_changed_evidence(multi_fund_workspace, monkeypatch):
    from portfolio_app.interface.views.exposure import exposure_ui, exposure_assets_ui

    calls = []
    for module, name in ((exposure_ui, 'prepare_exposures'), (exposure_assets_ui, 'preview_facts')):
        original = getattr(module, name)
        def counted(*args, _call=original, **kwargs):
            calls.append(_call.__name__)
            return _call(*args, **kwargs)
        monkeypatch.setattr(module, name, counted)

    from portfolio_app.exposure.company_merges import MergePlan
    prepared = []
    for owner, method in ((exposure_ui, 'build_plan'), (MergePlan, 'apply')):
        original = getattr(owner, method)
        def counted_plan(*args, _name=method, _call=original, **kwargs):
            prepared.append(_name)
            return _call(*args, **kwargs)
        monkeypatch.setattr(owner, method, counted_plan)

    app = launch(multi_fund_workspace)
    def company():
        assert not app.exception
        return effective(app).loc[lambda t: t.Asset.eq('Invented Alpha')].iloc[0]

    assert company()['Total'] == 175.
    calls.clear()
    activate(app, 'Overview')
    activate(app, 'Exposure')
    by_label(app.text_input, 'Search exposure').set_value('Alpha').run()
    assert company()['Total'] == 175.
    assert not calls

    path = multi_fund_workspace / 'etfs/world.csv'
    path.write_text(path.read_text().replace('0.5,equity', '0.3,equity'))
    app.run()
    assert company()['Total'] == 155.
    assert calls == ['prepare_exposures', 'preview_facts']
    quotes = multi_fund_workspace / 'demo_prices.json'
    data = json.loads(quotes.read_text())
    data['prices']['COMPANY']['price'] = 120
    quotes.write_text(json.dumps(data))
    app.run()
    assert company()['Total'] == 175.
    assert prepared == ['build_plan', 'apply'] * 2  # Initial and corrected fund.
    # A quantity edit changes both holdings and exposures while retaining issuer identities.
    path = multi_fund_workspace / 'holdings.csv'
    original = path.read_text()
    path.write_text(original.replace('ZZ1111111111,1,20', 'ZZ1111111111,2,20'))
    app.run()
    assert company()['Total'] == 295.
    assert prepared == ['build_plan', 'apply'] * 2
    path.write_text(original)
    app.run()

    (multi_fund_workspace / 'classifications.yaml').write_text(yaml.safe_dump({
        'company': {'classifications': {'sector': [['Invented industry']]}}}))
    app.run()
    assert company()['Labels'] == ['Invented industry']
    assert prepared == ['build_plan', 'apply'] * 3

    app.session_state['exposure_merges_open'] = False
    by_label(app.toggle, 'Break down ETFs').set_value(False).run()
    path.write_text(original.replace('Invented Alpha', 'Revised Alpha'))
    app.run()
    assert not app.exception and prepared == ['build_plan', 'apply'] * 3
    app.session_state['exposure_merges_open'] = True
    app.run()
    assert not app.exception and prepared == ['build_plan', 'apply'] * 3 + ['build_plan']



def test_exposure_geography_is_resolved_only_on_demand(multi_fund_workspace, monkeypatch):
    from portfolio_app.interface.views.exposure import exposure_ui
    original = exposure_ui.resolve_geography
    calls = []
    def resolve(*args):
        calls.append(1)
        return original(*args)
    monkeypatch.setattr(exposure_ui, 'resolve_geography', resolve)
    app = launch(multi_fund_workspace)
    assert not app.exception and not calls
    by_label(app.selectbox, 'Asset classifications').set_value('geography').run()
    assert not app.exception and len(calls) == 1
    by_label(app.get('button_group'), 'Exposure view').set_value('Geography').run()
    assert not app.exception and len(calls) == 1
