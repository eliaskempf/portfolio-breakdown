"""Refresh disputed history without altering a separate synthetic rate snapshot."""
from dataclasses import asdict
import json
import os

import pytest

from browser_runtime import browser_session
from browser_support import open_app, settle
from portfolio_app.localization import catalog
from portfolio_app.market.feeds import ECB_ESTR
from portfolio_app.studies.futures_reference import REFERENCE_FILE
from synthetic_view import synthetic_view
from portfolio_app.studies.futures_workspace import SANDBOX_FILE, load_historical
from test_futures_history import historical_position, synthetic_history_snapshot
from test_study_rate_notices import _rate_source

expect = pytest.importorskip('playwright.sync_api').expect


def _render():
    from pathlib import Path
    import streamlit as st
    from portfolio_app.interface.shared.presentation import apply_style
    from portfolio_app.interface.views.studies import futures_history_ui as view
    from portfolio_app.localization import PresentationPreferences
    from portfolio_app.studies.futures_comparison import ComparisonSettings
    from portfolio_app.studies.futures_history_data import HISTORY_FILE
    from portfolio_app.studies.futures_workspace import load_sandbox

    root = Path(__file__).parent
    st.set_page_config(layout='wide')
    st.session_state.app_presentation = PresentationPreferences(language=(root / 'language').read_text())
    apply_style()

    def refresh(folder, *_):
        target = folder / HISTORY_FILE
        target.write_bytes((folder / ('resolved' if target.exists() else 'initial')).read_bytes())

    view.refresh_history = refresh
    position, _ = load_sandbox(root)
    results, settings = st.container(), st.container()
    with results:
        view.render_historical(position, root, 'synthetic', ComparisonSettings(), settings)


@pytest.mark.parametrize('language,width', [('en', 1320), ('de', 390)])
def test_history_refresh_handles_disputed_anchor_and_recovery(tmp_path, language, width):
    (tmp_path / 'language').write_text(language)
    tr = catalog(language).gettext
    position = historical_position()
    (tmp_path / SANDBOX_FILE).write_text(json.dumps(dict(
        version=2, instrument=position.instrument, simulation=True, position=asdict(position))))
    raw = synthetic_history_snapshot()
    raw['rate_provenance'] = _rate_source(ECB_ESTR.id, '2003-10-01')
    (tmp_path / 'initial').write_text(json.dumps(raw))
    raw['rate_provenance'] = _rate_source(ECB_ESTR.id, '2003-10-03')
    raw['rates'][-2] = .03
    (tmp_path / 'resolved').write_text(json.dumps(raw))
    source = _rate_source(ECB_ESTR.id, '2003-10-02')
    source['basis'] = '€STR annual fraction'
    content = json.dumps(dict(estr_rate=.03, estr_percent='3', estr_reference_date='2003-09-29',
                              rate_provenance=source, fetched_at=source['retrieved'],
                              long_initial=50, short_initial=50, long_maintenance=40, short_maintenance=40))
    (tmp_path / REFERENCE_FILE).write_text(content)
    with synthetic_view(tmp_path, _render) as url, browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        page = browser.new_page(viewport=dict(width=width, height=920))
        open_app(page, url)
        refresh = page.get_by_role('button', name=tr('Refresh historical comparison data'), exact=True)
        expect(refresh).to_be_visible()
        expect(page.get_by_test_id('stExpander')).to_have_count(0)
        expect(page.locator('.js-plotly-plot')).to_have_count(0)
        refresh.press('Enter')
        conflict = page.get_by_text(tr('The ECB rate conflicts with another saved study. Refresh the official observations.'))
        expect(conflict).to_be_visible()
        expect(page.locator('.js-plotly-plot')).to_have_count(0)
        refresh.press('Space')
        expect(page.locator('.js-plotly-plot')).to_have_count(1)
        expect(conflict).to_have_count(0)
        expect(page.get_by_test_id('stDataFrame')).to_be_visible()
        page.get_by_role('button', name=tr('Save historical comparison'), exact=True).press('Enter')
        expect(page.get_by_text(tr('Historical comparison settings saved.'), exact=True)).to_be_visible()
        settle(page)
        expect(page.get_by_test_id('stException')).to_have_count(0)
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
        assert load_historical(tmp_path)[0].end_date == position.quote_date
        assert (tmp_path / REFERENCE_FILE).read_text() == content
        browser.close()
