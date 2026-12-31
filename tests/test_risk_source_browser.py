"""Two risk surfaces share the same synthetic prices and stale exchange rate."""
import os

import pytest

from browser_runtime import browser_session
from browser_support import open_app, settle
from portfolio_app.localization import catalog
from synthetic_view import synthetic_view

expect = pytest.importorskip('playwright.sync_api').expect


def _render():
    from pathlib import Path
    import numpy as np
    import pandas as pd
    import streamlit as st
    from portfolio_app.analytics.analytics_service import load_risk
    from portfolio_app.analytics.risk_data import AdjustedHistory, RiskHistoryService
    from portfolio_app.interface.shared.presentation import apply_style
    from portfolio_app.interface.views.analytics import portfolio_analytics_ui, position_metrics_ui
    from portfolio_app.localization import PresentationPreferences
    from portfolio_app.market.acquisition import Coverage, Provenance

    root = Path(__file__).parent
    st.set_page_config(layout='wide')
    st.session_state.app_presentation = PresentationPreferences(language=(root / 'language').read_text())
    apply_style()
    days = pd.date_range('2023-01-06', periods=131, freq='W-FRI')
    prices = pd.Series(100 * np.cumprod(1 + .01 * np.sin(np.arange(131))), index=days)
    held = pd.DataFrame(dict(id=['equity', 'cash'], name=['Invented share', 'Invented balance'],
        shares=1., ticker=['SYNTH', ''], instrument_type=['equity', 'cash'], quote_currency=['EUR', 'USD'],
        current_value_reporting=[80., 20.], reporting_currency='EUR'))

    class Histories(RiskHistoryService):
        def get(self, ticker, years=3, *, refresh=False):
            if ticker != 'USDEUR=X':
                return AdjustedHistory(prices, 'EUR')
            stamp = '2025-07-04T20:00:00+00:00'
            source = Provenance('Invented provider', 'Invented origin', 'close', stamp,
                                Coverage('2025-07-04', 'EUR', complete=False, confirmed_through='2025-07-04'))
            return AdjustedHistory(prices / 100, 'EUR', 'stale', stamp, 'Invented error', source)

    def estimate(*args, **kwargs):
        return load_risk(held, root, False, 'BENCH', 3, service=Histories(None), today='2025-07-08')

    if st.toggle('Position list'):
        position_metrics_ui.view_risk = estimate
        _, _, _, detail = position_metrics_ui.position_metric_toolbar(held, root)
        position_metrics_ui.render_position_metric_sources(detail)
    else:
        result, status = estimate()
        portfolio_analytics_ui.render_risk_dashboard(result, status, held)


@pytest.mark.parametrize('language,width', [('en', 1366), ('de', 390)])
def test_shared_risk_evidence_in_both_views(tmp_path, language, width):
    (tmp_path / 'language').write_text(language)
    tr = catalog(language).gettext
    with synthetic_view(tmp_path, _render) as url, browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': width, 'height': 900})
        open_app(page, url)
        for positions in (False, True):
            if positions:
                page.get_by_role('switch', name='Position list').press('Space')
                page.get_by_role('radio', name=tr('Risk'), exact=True).press('Space')
                settle(page)
                expect(page.get_by_role('radio', name=tr('3 years'), exact=True)).to_be_checked()
            expect(page.get_by_text(tr('Cached fallback data') + ' · USD/EUR')).to_be_visible()
            expect(page.get_by_text(tr('Partial history') + ' · USD/EUR')).to_be_visible()
            trigger = page.get_by_role('button', name=tr('Metric sources & coverage' if positions else 'Details'), exact=True)
            trigger.focus()
            trigger.press('Enter')
            dialog = page.get_by_role('dialog')
            frame = dialog.get_by_test_id('stDataFrame')
            expect(frame).to_be_visible()
            expect(frame.locator('canvas table [role=columnheader]').filter(has_text=tr('Input'))).to_have_count(1)
            assert dialog.evaluate('e => e.getBoundingClientRect().width <= innerWidth + 1')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
            if positions:
                page.keyboard.press('Escape')
            else:
                dialog.get_by_role('button', name=tr('Close sources'), exact=True).press('Space')
            expect(dialog).to_have_count(0)
            expect(page.get_by_test_id('stException')).to_have_count(0)
        browser.close()
