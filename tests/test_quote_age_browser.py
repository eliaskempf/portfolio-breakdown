"""Verify the displayed dates and ageing FX leg in a synthetic portfolio."""
import os

import pyarrow as pa
import pytest
from streamlit.proto.ForwardMsg_pb2 import ForwardMsg

from browser_runtime import browser_session
from browser_support import open_app, select_tab, settle
from portfolio_app.localization import catalog
from portfolio_app.portfolio.portfolio_settings import save_settings
from synthetic_view import synthetic_view

expect = pytest.importorskip('playwright.sync_api').expect


def _render():
    from datetime import datetime, timedelta, timezone
    from pathlib import Path
    from portfolio_app.funds.etf_refresh import coordinator
    from portfolio_app.interface.ui import render_app
    from portfolio_app.market.acquisition import Coverage, Provenance
    from portfolio_app.market.contracts import Basis
    from portfolio_app.market.prices import PriceService, Quote

    root = Path(__file__).parent
    now = datetime(2026, 9, 9, 12, tzinfo=timezone.utc)

    class Synthetic:
        def quote(self, value, currency, basis, days):
            observed = now - timedelta(days=days)
            source = Provenance('feed', 'Invented market', basis, now.isoformat(),
                                Coverage(observed.date().isoformat(), currency))
            return Quote(value, currency, observed, source)

        def price(self, ticker):
            return self.quote(100., 'USD', Basis.CLOSE, 20)

        def fx(self, code):
            return self.quote({'USD': .8, 'GBP': 1.25}[code], 'EUR', Basis.FX, 20 if code == 'GBP' else 1)

    coordinator.schedule = lambda *a, **k: False
    service = PriceService(Synthetic(), root / 'quotes.json', now=lambda: now)
    render_app(root, ignore_selection=True, price_service=service)


@pytest.mark.parametrize('language,width', [('en', 1320), ('de', 390)])
def test_stale_price_and_one_stale_fx_input_survive_reruns(tmp_path, language, width):
    (tmp_path / 'holdings.csv').write_text('id,name,ticker,shares\nitem,Invented share,SYNTH,1\n')
    save_settings(tmp_path, 'GBP', None)
    config = tmp_path / 'state' / 'presentation'
    config.mkdir(parents=True)
    (config / 'language').write_text(language)
    tr = catalog(language).gettext
    with synthetic_view(tmp_path, _render) as url, browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'), args=['--no-sandbox'])
        page = browser.new_page(viewport=dict(width=width, height=920))
        open_app(page, url)
        select_tab(page, tr('Exposure'))
        sources = page.get_by_role('checkbox', name=tr('Source positions & price details'), exact=True)
        sources.press('Space')
        details = page.get_by_role('checkbox', name=tr('Show price details'), exact=True)
        expect(details).to_be_attached()
        settle(page)
        delivered = []

        def capture(payload):
            if isinstance(payload, bytes):
                data = ForwardMsg.FromString(payload).delta.new_element.dataframe.arrow_data.data
                if data:
                    frame = pa.ipc.open_stream(data).read_all()
                    if tr('Exchange rate source') in frame.column_names:
                        delivered.extend(frame.to_pylist())

        page.streamlit_reruns.socket.on('framereceived', capture)
        details.press('Space')
        expect(details).to_be_checked()
        settle(page)
        page.streamlit_reruns.wait()
        expect(page.get_by_test_id('stException')).to_have_count(0)
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
        row = delivered[-1]
        assert row['current_value_reporting'] == pytest.approx(64.)
        assert row['price_status'] == row['fx_status'] == 'stale'
        assert row['price_observed_at'].startswith('2026-08-20')
        assert row['fx_observed_at'].startswith('2026-08-20')
        assert tr('Using a stale price.') in row['valuation_note']
        assert tr('Using a stale exchange rate.') in row['valuation_note']
        first, second = row[tr('Exchange rate source')].split('GBP/EUR (')
        assert first.count('USD/EUR (') == 1 and tr('Stale observation') not in first
        assert second.count(tr('Stale observation')) == 1
        browser.close()
