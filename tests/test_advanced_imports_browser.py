"""Verify that old browser widgets cannot relabel a newly imported study."""
import pytest

playwright = pytest.importorskip('playwright.sync_api')

from browser_support import select_tab, settle
import test_futures_freshness_browser as preview
from test_futures_freshness_browser import futures_page  # noqa: F401
from test_generalized_studies_ui import config, load_study_settings, save_study_settings
from test_interface_workflows_browser import select


@pytest.fixture
def synthetic_imports(monkeypatch, request):
    base = preview.preview_script
    imports = '''
import pandas as pd
from portfolio_app.analytics import risk_data
from portfolio_app.market.acquisition import Provenance
from portfolio_app.studies import study_market
dates = pd.date_range('2026-01-01', periods=3)
publisher = Provenance('synthetic', 'Invented exchange', 'adjusted', '2026-01-06T00:00:00+00:00')
class Service:
    def get(self, *args, **kwargs):
        return risk_data.AdjustedHistory(pd.Series([101., 102., 103.], index=dates), 'USD', source=publisher)
    def cash(self, *args, **kwargs):
        return risk_data.AdjustedHistory(pd.Series([.7, .8, .9], index=dates), 'EUR')
risk_data.RiskHistoryService = lambda *_: Service()
study_market.benchmark_history = lambda *_: study_market.RateHistory(
    'EUR', 'SYNTH', pd.Series([.02, .03], index=dates[:2]), 'Invented rates', 'ACT/360')
'''
    monkeypatch.setattr(preview, 'preview_script', lambda root: imports + base(root))
    # Start the preview only after installing the synthetic providers.
    return request.getfixturevalue('futures_page')


def test_price_import_replaces_old_browser_fields_and_survives_save(synthetic_imports):
    page, root, *_ = synthetic_imports
    saved = dict(config('Historical proxy reconstruction'), ticker='TEST')
    save_study_settings(root, 'manual:EUR', saved, None)
    select_tab(page, 'Futures')
    page.get_by_role('radio', name='Studies', exact=True).click()
    settle(page)
    page.get_by_role('radio', name='Advanced studies', exact=True).click()
    settle(page)
    select(page, 'Strategy or investment', 'Manual contract')
    source = page.get_by_role('textbox', name='Historical proxy source', exact=True)
    playwright.expect(source).to_have_value(saved['history_source'])
    page.get_by_role('button', name='Load free proxy and dated FX').click()
    playwright.expect(source).to_have_value('TEST · Invented exchange')
    settle(page)
    playwright.expect(source).to_be_disabled()
    playwright.expect(page.get_by_role('button', name='Run study')).to_be_disabled()
    playwright.expect(page.get_by_text('Historical prices must be in contract currency.', exact=False)).to_be_visible()
    page.get_by_text('Cash, collateral and currency', exact=True).click()
    settle(page)
    page.get_by_role('button', name='Load free bank benchmark rates').click()
    playwright.expect(page.get_by_text('EUR · SYNTH · ACT/360', exact=True)).to_be_visible()
    settle(page)
    page.get_by_role('button', name='Save study settings', exact=True).click()
    settle(page)
    persisted = load_study_settings(root)[0]['manual:EUR']
    assert persisted['history_currency'] == 'USD' and persisted['history_convention'] == 'unknown'
    assert not persisted['history_benchmark']
    assert persisted['other_inputs']['bank_evidence'][0]['dates'] == ['2026-01-01', '2026-01-02']
