"""Analytics interaction checks in temporary, explicitly synthetic workspaces."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from portfolio_app.analytics.analytics_service import load_metrics
from portfolio_app.portfolio.holdings import load_holdings
from test_ui import activate, by_label, launch


@pytest.fixture(autouse=True)
def no_live_analytics(monkeypatch):
    calls = []
    def fail(*args, **kwargs):
        calls.append(1)
        raise AssertionError('UI tests must not fetch live analytics')
    monkeypatch.setattr('portfolio_app.analytics.fundamentals.YahooFundamentalsProvider.fetch', fail)
    monkeypatch.setattr('portfolio_app.analytics.risk_data.YahooRiskHistoryProvider.fetch', fail)
    yield
    assert not calls, 'A demo UI attempted live analytics access'


@pytest.mark.parametrize('sources,link_column', [
    (['Synthetic demo'], None),
    (['https://example.com/issuer', ''], 'Source'),
    (['https://example.com/issuer', 'Printed statement'], 'Source link'),
])
def test_metric_sources_link_only_web_addresses(monkeypatch, sources, link_column):
    from portfolio_app.analytics.fundamentals import Fundamentals, Metric
    from portfolio_app.interface.views.analytics import analytics_ui

    frames = []
    monkeypatch.setattr(analytics_ui.st, 'dataframe', lambda frame, **options: frames.append((frame, options)))
    monkeypatch.setattr(analytics_ui.st, 'caption', lambda message: None)
    snapshots = {source: Fundamentals('INVENTED', metrics={'trailing_pe': Metric(12, source=source)})
                 for source in sources}
    analytics_ui.render_sources(snapshots)
    frame, options = frames[0]
    assert set(options['column_config']) == ({link_column} if link_column else set())
    if link_column == 'Source link':
        assert frame.Source.tolist() == ['', 'Printed statement']
        assert frame[link_column].dropna().tolist() == ['https://example.com/issuer']
    else:
        assert frame.Source.tolist() == sources


def test_position_presets_details_and_risk(sample_data_dir):
    app = launch(sample_data_dir)
    activate(app, 'Positions')
    assert by_label(app.get('button_group'), 'Position view').value == 'Holdings'
    assert not any(c.label == 'Show instrument metrics' for c in app.checkbox)
    by_label(app.get('button_group'), 'Position view').set_value('Valuation').run()
    assert not app.exception
    assert by_label(app.pills, 'Visible metrics').value == ['trailing_pe', 'forward_pe', 'fund_pe']
    app.session_state['position_edit_selected'] = 'position-0'
    app.session_state['position_edit_action'] = 'Details'
    app.session_state['position_edit_dialog'] = True
    app.run()
    by_label(app.get('button_group'), 'Position detail view').set_value('Key metrics').run()
    assert not app.exception
    assert by_label(app.metric, 'P/E (trailing)').value == '20.00'
    # Native close is exercised in the browser lifecycle suite.
    app.session_state['position_edit_dialog'] = False
    app.run()
    by_label(app.get('button_group'), 'Position view').set_value('Income & fees').run()
    assert not app.exception
    by_label(app.get('button_group'), 'Position view').set_value('Risk').run()
    assert not app.exception
    assert by_label(app.button, 'Refresh risk').disabled
    assert by_label(app.text_input, 'Benchmark ticker').value == 'IUSQ.DE'
    by_label(app.get('button_group'), 'History window').set_value(1).run()
    assert not app.exception
    activate(app, 'Overview')
    activate(app, 'Positions')
    assert by_label(app.get('button_group'), 'Position view').value == 'Risk'
    assert by_label(app.get('button_group'), 'History window').value == 1
    by_label(app.get('button_group'), 'Position view').set_value('Valuation').run()
    by_label(app.pills, 'Visible metrics').set_value(['forward_pe']).run()
    by_label(app.get('button_group'), 'Position view').set_value('Income & fees').run()
    by_label(app.get('button_group'), 'Position view').set_value('Valuation').run()
    assert by_label(app.pills, 'Visible metrics').value == ['forward_pe']
    reopened = launch(sample_data_dir, tab='Positions')
    by_label(reopened.get('button_group'), 'Position view').set_value('Valuation').run()
    assert by_label(reopened.pills, 'Visible metrics').value == ['forward_pe']


def test_portfolio_analytics_uses_overview_scope_and_risk(sample_data_dir):
    from portfolio_app.portfolio.allocation import migration_preview
    app = launch(sample_data_dir)
    activate(app, 'Overview')
    by_label(app.get('button_group'), 'Overview view').set_value('Analytics').run()
    assert not app.exception
    assert not any(c.label in {'Show portfolio analytics', 'Load portfolio fundamentals', 'Load historical risk'} for c in app.checkbox)
    assert by_label(app.metric, 'Direct-stock P/E').value == '20.00'
    by_label(app.button, 'Calculate risk').click().run()
    assert not app.exception
    by_label(app.button, 'Details').click().run()
    assert not app.exception
    assert any('known valued assets' in caption.value for caption in app.caption)
    assert by_label(app.metric, 'Beta').value != '—'
    by_label(app.text_input, 'Benchmark ticker').set_value('SYNTHETIC-BENCHMARK').run()
    assert not app.exception
    activate(app, 'Positions')
    activate(app, 'Overview')
    assert by_label(app.get('button_group'), 'Overview view').value == 'Analytics'
    assert by_label(app.text_input, 'Benchmark ticker').value == 'SYNTHETIC-BENCHMARK'
    config, _ = migration_preview(load_holdings(sample_data_dir / 'holdings.csv'))
    category = config.buckets[0].id
    by_label(app.selectbox, 'Category').set_value(category).run()
    assert app.session_state['strategic_category'] == category
    assert by_label(app.get('button_group'), 'Overview view').value == 'Analytics'
    assert not app.exception
    assert by_label(app.metric, 'Subset beta').value != '—'
    assert by_label(app.metric, 'Subset volatility (annualized)').value != '—'
    by_label(app.selectbox, 'Category').set_value('').run()
    assert by_label(app.metric, 'Beta').value != '—'
    accounts = by_label(app.pills, 'Accounts')
    assert len(accounts.options) > 1
    accounts.set_value([accounts.options[0]]).run()
    assert not app.exception
    assert by_label(app.metric, 'Subset beta').value != '—'
    assert any('Portfolio contribution' in item.value for item in app.caption)
    by_label(app.pills, 'Accounts').set_value([]).run()
    assert not app.exception
    assert any('No held positions' in info.value for info in app.info)
    assert 'Refresh fundamentals' not in [button.label for button in app.button]


def test_private_fee_edit_roundtrip_in_invented_workspace(tmp_path):
    from test_ui import open_popover
    from portfolio_app.analytics.fundamentals import load_fee_overrides
    (tmp_path / 'holdings.csv').write_text('id,name,ticker,isin,shares,instrument_type\nf,Invented fund,FFF,,1,etf\n')
    script = ('from pathlib import Path\n'
              'from portfolio_app.portfolio.positions import read_snapshot\n'
              'from portfolio_app.interface.views.analytics.position_metrics_ui import render_instrument_metrics\n'
              f'p = Path({str(tmp_path / "holdings.csv")!r})\n'
              'render_instrument_metrics(read_snapshot(p).holdings.iloc[0], p.parent, demo=True)\n')
    app = AppTest.from_string(script).run()
    assert not app.exception
    by_label(app.number_input, 'Annual fund fee (%)').set_value(.4)
    by_label(app.text_input, 'Fee source').set_value('Invented issuer factsheet')
    by_label(app.checkbox, 'Verified accumulating share class').check()
    by_label(app.button, 'Save private fee').click().run()
    assert not app.exception
    fee = load_fee_overrides(tmp_path / 'fund-fees.json')['ticker:FFF']
    assert fee.rate == .004 and fee.accumulating
    open_popover(app, 'Remove private fee')
    choices = [b.label for b in app.button if b.label in {'Keep private fee', 'Remove private fee'}]
    assert choices == ['Keep private fee', 'Remove private fee']
    by_label(app.button, 'Keep private fee').click().run()
    assert load_fee_overrides(tmp_path / 'fund-fees.json')['ticker:FFF'] == fee
    open_popover(app, 'Remove private fee')
    by_label(app.button, 'Remove private fee').click().run()
    assert not app.exception
    assert load_fee_overrides(tmp_path / 'fund-fees.json') == {}


def test_fundamental_fetch_deduplicates_account_rows(tmp_path, monkeypatch):
    from portfolio_app.analytics.fundamentals import Fundamentals
    (tmp_path / 'holdings.csv').write_text('id,name,ticker,shares,account\na,Invented A,AAA,1,First\na,Invented A,AAA,2,Second\n')
    calls = []
    def fetch(self, ticker):
        calls.append(ticker)
        return Fundamentals(ticker, 'equity')
    monkeypatch.setattr('portfolio_app.analytics.fundamentals.YahooFundamentalsProvider.fetch', fetch)
    snapshots = load_metrics(load_holdings(tmp_path / 'holdings.csv'), tmp_path)
    assert calls == ['AAA']
    assert set(snapshots) == {'a'}


@pytest.mark.parametrize('scoped', [False, True])
def test_partial_integrated_risk_shows_metrics_and_visible_exclusions(scoped):
    script = '''
import pandas as pd
from portfolio_app.analytics.risk import risk_analytics
from portfolio_app.interface.views.analytics.portfolio_analytics_ui import render_risk_dashboard
dates = pd.date_range('2023-01-06', periods=131, freq='W-FRI')
prices = pd.Series([100 * (1.001 ** i) * (1.01 if i % 2 else 1) for i in range(131)], index=dates)
held = pd.DataFrame(dict(id=['covered', 'new'], name=['Invented established share', 'Invented recent share'],
    shares=[1., 1.], ticker=['SYNTH-OLD', 'SYNTH-NEW'], instrument_type='equity',
    current_value_reporting=[80., 20.], quote_currency='EUR'))
result = risk_analytics(held, {'covered': prices, 'new': prices.tail(8)}, prices,
    today=dates[-1] + pd.Timedelta(days=2), exposures={}, net_equity=100.)
render_risk_dashboard(result, pd.DataFrame({'Status': ['cached']}), held)
'''
    if scoped:
        script = script.replace('net_equity=100.)', 'net_equity=100., scoped=True)')
        script = script.replace("['cached']}), held)", "['cached']}), held, scoped=True)")
    app = AppTest.from_string(script).run()
    assert not app.exception
    assert by_label(app.metric, 'Subset beta' if scoped else 'Beta').value == ('1.00' if scoped else '0.80')
    assert by_label(app.metric, 'Subset volatility (annualized)' if scoped else 'Annualized volatility').value != '—'
    assert not app.warning
    assert any('Partial estimate' in item.value and '1 excluded' in item.value for item in app.caption)
    assert not any('Invented recent share' in frame.value.to_string() for frame in app.dataframe)
    by_label(app.button, 'Details').click().run()
    assert not app.exception
    assert any('Invented recent share' in frame.value.to_string() for frame in app.dataframe)
    assert any(('renormalized within the selected' if scoped else 'not renormalized') in item.value for item in app.markdown)
    if scoped:
        assert any('Portfolio contribution **0.80**' in item.value for item in app.caption)


def test_workspace_switch_resets_analytics_options(tmp_path, sample_data_dir):
    import shutil
    second = tmp_path / 'second-demo'
    shutil.copytree(sample_data_dir, second)
    script = ('from pathlib import Path\nimport streamlit as st\n'
              'from portfolio_app.portfolio.holdings import load_holdings\n'
              'from portfolio_app.market.prices import PriceService, StaticProvider\n'
              'from portfolio_app.portfolio.portfolio import prepare_portfolio\n'
              'from portfolio_app.interface.views.analytics.portfolio_analytics_ui import render_portfolio_analytics\n'
              f'directories = [Path({str(sample_data_dir)!r}), Path({str(second)!r})]\n'
              'index = st.selectbox("Test workspace", [0, 1])\n'
              'p = directories[index]\n'
              'valued = prepare_portfolio(load_holdings(p / "holdings.csv"), PriceService(StaticProvider(p / "demo_prices.json")))\n'
              'render_portfolio_analytics(valued, p, [], demo=True)\n')
    app = AppTest.from_string(script, default_timeout=15).run()
    by_label(app.pills, 'Accounts').set_value([]).run()
    by_label(app.selectbox, 'Test workspace').set_value(1).run()
    assert len(by_label(app.pills, 'Accounts').value) == 2
    assert not app.exception


@pytest.mark.parametrize('cash_only', [False, True])
def test_heatmap_omits_undefined_cash_but_preserves_risk_and_fx_cash(cash_only):
    import json
    script = '''
import numpy as np
import pandas as pd
from portfolio_app.analytics.risk import risk_analytics
from portfolio_app.interface.views.analytics.portfolio_analytics_ui import render_risk_dashboard
cash_only = CASH_ONLY
dates = pd.date_range('2023-01-06', periods=131, freq='W-FRI')
prices = pd.Series(100 * np.cumprod(1 + .01 * np.sin(np.arange(131))), index=dates)
held = pd.DataFrame(dict(id=['eur', 'fx'], name=['Invented EUR cash', 'Invented FX cash'],
    shares=[1., 1.], ticker=['', ''], instrument_type='cash',
    current_value_reporting=[80., 20.], quote_currency=['EUR', 'USD']))
if cash_only:
    held = held.iloc[:1]
result = risk_analytics(held, {'fx': prices}, prices, today=dates[-1] + pd.Timedelta(days=2))
before_holdings = result.holdings.copy(deep=True)
before_correlations = result.correlations.copy(deep=True)
before_metrics = (result.beta, result.volatility, result.correlation, result.covered_value)
render_risk_dashboard(result, pd.DataFrame({'Status': ['cached']}), held)
pd.testing.assert_frame_equal(result.holdings, before_holdings)
pd.testing.assert_frame_equal(result.correlations, before_correlations)
assert (result.beta, result.volatility, result.correlation, result.covered_value) == before_metrics
assert 'eur' in result.holdings.index and result.correlations.loc['eur'].isna().all()
'''.replace('CASH_ONLY', repr(cash_only))
    app = AppTest.from_string(script).run()
    assert not app.exception
    assert any('Invented EUR cash' in frame.value.to_string() for frame in app.dataframe)
    if cash_only:
        assert len(app.get('plotly_chart')) == 0
        assert any(item.value == 'No varying returns to compare.' for item in app.caption)
        assert not any(item.label == 'Expand' for item in app.toggle)
    else:
        chart = json.loads(app.get('plotly_chart')[0].proto.spec)
        assert chart['layout']['xaxis']['ticktext'] == ['Invented FX cash']
        assert chart['layout']['yaxis']['ticktext'] == ['Invented FX cash']
        by_label(app.toggle, 'Expand').set_value(True).run()
        assert not app.exception
        expanded = json.loads(app.get('plotly_chart')[0].proto.spec)
        assert expanded['layout']['xaxis']['ticktext'] == ['Invented FX cash']


def test_calculate_risk_uses_fresh_histories_and_refresh_reloads_them(tmp_path, monkeypatch):
    from portfolio_app.analytics.risk_data import DEFAULT_BENCHMARK, DemoRiskHistoryProvider, RiskHistoryService
    from portfolio_app.interface.views.analytics import portfolio_analytics_ui
    benchmark = DEFAULT_BENCHMARK
    provider = DemoRiskHistoryProvider()
    RiskHistoryService(provider, tmp_path / '.cache' / 'risk-history').get(benchmark)
    calls = []
    def fetch(self, ticker, years):
        calls.append(ticker)
        return provider.fetch(ticker, years)
    monkeypatch.setattr('portfolio_app.analytics.risk_data.YahooRiskHistoryProvider.fetch', fetch)
    monkeypatch.setattr(portfolio_analytics_ui, 'view_metrics', lambda *args, **kwargs: {})
    app = AppTest.from_string(f"""
from pathlib import Path
import pandas as pd
from portfolio_app.interface.views.analytics.portfolio_analytics_ui import render_portfolio_analytics
holdings = pd.DataFrame([dict(id='invented', name='Invented Share', ticker='SYNTH', account='Test',
    shares=1., current_value_reporting=100., instrument_type='equity', quote_currency='EUR')])
render_portfolio_analytics(holdings, Path({str(tmp_path)!r}), [])
""").run()
    assert not app.exception and calls == []
    by_label(app.button, 'Calculate risk').click().run()
    if 'analytics_risk_refresh' in app.session_state:
        app.session_state['analytics_risk_refresh'].result.result(timeout=8)
        app.run()
    assert not app.exception and calls == ['SYNTH']
    assert by_label(app.metric, 'Beta').value != '—'
    by_label(app.button, 'Refresh risk').click().run()
    if 'analytics_risk_refresh' in app.session_state:
        app.session_state['analytics_risk_refresh'].result.result(timeout=8)
        app.run()
    assert not app.exception and calls == ['SYNTH', benchmark, 'SYNTH']

@pytest.mark.parametrize('positions', [True, False])
def test_cleared_risk_benchmark_shows_recovery_and_skips_calculation(sample_data_dir, monkeypatch, positions):
    from portfolio_app.interface.views.analytics import portfolio_analytics_ui, position_metrics_ui
    from portfolio_app.analytics.risk import DEFAULT_BENCHMARK

    app = launch(sample_data_dir, tab='Positions' if positions else 'Overview')
    if positions:
        by_label(app.get('button_group'), 'Position view').set_value('Risk').run()
    else:
        by_label(app.get('button_group'), 'Overview view').set_value('Analytics').run()
        by_label(app.button, 'Calculate risk').click().run()
    by_label(app.get('button_group'), 'History window').set_value(1).run()
    module = position_metrics_ui if positions else portfolio_analytics_ui
    calls = []
    calculate = module.view_risk

    def counted(*args, **kwargs):
        calls.append(args[3])
        return calculate(*args, **kwargs)

    monkeypatch.setattr(module, 'view_risk', counted)
    by_label(app.text_input, 'Benchmark ticker').set_value('  ').run()
    assert by_label(app.text_input, 'Benchmark ticker').value == '  '
    assert by_label(app.button, 'Refresh risk').disabled
    assert not any(metric.label == 'Beta' for metric in app.metric)
    assert not app.exception and not calls
    assert any('Enter a benchmark ticker.' in item.value and DEFAULT_BENCHMARK in item.value
               for item in app.caption)
    assert not any('Calculate to view risk' in item.value for item in app.caption)
    by_label(app.text_input, 'Benchmark ticker').set_value('synth-index').run()
    assert not app.exception and calls == ['SYNTH-INDEX']
    assert not any('Enter a benchmark ticker.' in item.value for item in app.caption)
    by_label(app.text_input, 'Benchmark ticker').set_value(DEFAULT_BENCHMARK).run()
    assert calls == ['SYNTH-INDEX', DEFAULT_BENCHMARK] and not app.exception
    assert by_label(app.get('button_group'), 'History window').value == 1

def test_history_notices_only_describe_selected_inputs():
    import pandas as pd
    from portfolio_app.interface.views.analytics.risk_source_ui import history_notices
    rows = pd.DataFrame([
        ('USD/EUR', 'stale', '', 'Excluded'),
        ('GBP/EUR', 'cached', 'partial', 'Included'),
        ('GBP/EUR', 'cached', 'partial', 'Included'),
        ('LOCAL', 'stale', '', 'Unavailable'),
    ], columns=['Input', 'Status', 'Coverage', 'Use'])
    assert history_notices(rows) == ['Partial history · GBP/EUR']
    rows.loc[0, 'Use'] = 'Included'
    assert history_notices(rows) == ['Cached fallback data · USD/EUR', 'Partial history · GBP/EUR']
    rows.loc[0, 'Input'] = '![untrusted](https://example.invalid/)'
    assert history_notices(rows) == ['Cached fallback data', 'Partial history · GBP/EUR']
    assert history_notices(rows.iloc[:0]) == []
    assert history_notices(pd.DataFrame({'Status': ['stale']})) == ['Cached fallback data']


def test_empty_source_details_have_an_explicit_state():
    app = AppTest.from_string("""
import pandas as pd
from portfolio_app.interface.views.analytics.risk_source_ui import render_histories
render_histories(pd.DataFrame())
""").run()
    assert not app.exception and not app.dataframe
    assert app.caption[0].value == 'No historical inputs available.'
