"""Follow the premium, spot and curve through an edit using real application views."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from browser_support import download_table, select_tab, settle
from portfolio_app.ledger import account_journal as ledger
from portfolio_app.localization import catalog, save_choice
from portfolio_app.market import option_market as options, rate_feeds
from portfolio_app.market.acquisition import Failure, Gateway, Provenance, Result
from portfolio_app.market.contracts import Basis, DailyBars
from portfolio_app.market.feeds import Feeds
from test_futures_freshness_browser import futures_page, playwright
from test_option_market import SERIES, quote
from test_options import ENTRY, SPREAD


_DAY = """
from portfolio_app.market.fx import HistoricalFX, DatedRate
HistoricalFX.cached = lambda self, source, target, day: (DatedRate(.90, day, 'Synthetic'), False)
from datetime import date
from portfolio_app.interface.views.derivatives import options_ui, option_analysis_ui
class TradeDay(date):
    @classmethod
    def today(cls):
        return date(2026, 7, 14)
options_ui.date = option_analysis_ui.date = TradeDay
"""


@pytest.fixture
def language_choice(language):
    save_choice('language', language)


def _records(root, journal, monkeypatch, provider):
    trade = datetime(2026, 7, 14, 19, tzinfo=timezone.utc)
    # Seven in New York the next morning, inside the rolling file's
    # eligible window. The option itself was observed on the trade day.
    checked = trade + timedelta(hours=16)
    series = tuple(replace(c, expiry='2026-12-18') for c in SERIES)
    spread = replace(SPREAD, account_id='a')
    fills = tuple(replace(f, contract_id=c.id) for f, c in zip(ENTRY.fills, series, strict=True))
    entry = replace(ENTRY, date=str(trade.date()), account_id='a', fills=fills)
    journal = ledger.record_options(journal, (entry,), series=series, strategies=(spread,))
    ledger.save_journal(root, journal, ledger.load_journal(root)[1])
    feeds = Feeds(Gateway(now=lambda: checked))
    monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: feeds)
    source = Provenance('alternate', 'Synthetic Exchange', 'chain', (trade + timedelta(minutes=4)).isoformat(),
                        fallback=Failure.INCOMPLETE)
    dates = pd.bdate_range('2025-01-03', str(trade.date()), tz='America/New_York')
    bars = DailyBars(pd.DataFrame({'Dividends': 0.}, index=dates), 'USD', instrument='SYN', basis=Basis.DIVIDENDS)
    curve = Result({trade.date(): {'1 Mo': '3', '1 Yr': '4'}},
                   Provenance(provider, 'US Treasury', 'nominal par percent', checked.isoformat()))
    estimate = options.ModelInputs(SimpleNamespace(dividends=lambda ticker: bars), lambda year: curve)
    saved = {}
    for c in series:
        q = options.select_quote(c, dict(quote(c), lastTradeDate=trade), 400, checked,
                                 spot_time=trade + timedelta(minutes=2), provenance=source)
        saved[c.id] = estimate(c, q)
    options.write_quotes(root, saved, None)
    return series, source


@pytest.mark.usefixtures('language_choice')
@pytest.mark.parametrize('futures_page', [_DAY], indirect=True, ids=['marks'])
@pytest.mark.parametrize('language,width,provider', [('en', 1320, 'treasury-xml'), ('de', 390, 'yieldwatch')])
def test_same_day_price_attribution_after_reload_and_download(futures_page, language, width, provider, monkeypatch):
    page, root, journal, _ = futures_page
    tr = catalog(language).gettext
    series, source = _records(root, journal, monkeypatch, provider)
    page.set_viewport_size(dict(width=width, height=920))
    credit = tr('US Treasury via YieldWatch') if provider == 'yieldwatch' else 'US Treasury XML'

    def open_strategy():
        page.evaluate('delete window.showSaveFilePicker')
        select_tab(page, tr('Positions'))
        page.get_by_role('button', name=tr('More actions')).click()
        page.get_by_text(tr('Option strategies'), exact=True).first.click()
        settle(page)
        playwright.expect(page.get_by_text(tr('Strategy details'), exact=True)).to_be_visible()
        assert not page.get_by_test_id('stException').count()
        return download_table(page, page.get_by_test_id('stDataFrame').first, tr)

    rows = open_strategy()
    assert all(credit in r[tr('Assumptions')] for r in rows[:2])
    page.get_by_role('combobox', name=tr('Strategy details')).click()
    page.get_by_role('option', name=tr('Prices & Greeks'), exact=True).click()
    settle(page)
    playwright.expect(page.get_by_text(tr('Kept if left blank'), exact=False)).to_be_visible()
    field = page.get_by_label(tr('Long unit delta'), exact=True)
    field.fill('0.60')
    field.press('Tab')
    settle(page)
    page.get_by_role('button', name=tr('Save quote'), exact=True).press('Enter')
    settle(page)
    playwright.expect(page.get_by_text(tr('Manual') + ' · 2026-07-14', exact=False).first).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert not page.get_by_test_id('stException').count()
    saved, revision = options.read_quotes(root)
    edited = saved[series[0].id]
    assert edited.reused.retrieved == source.retrieved
    assert edited.curve is edited.rate is None and edited.prior_rate.curve.source.provider == provider
    page.reload()
    page.locator('tr[data-position-id="investment:synthetic"]').wait_for()
    settle(page)
    rows = open_strategy()
    used, untouched = (r[tr('Assumptions')] for r in rows[:2])
    assert 'Synthetic Exchange' in used and source.retrieved in used and tr('Alternative') in used
    assert tr('Spot') in used and tr('Premium') in used and '15:02:00' in used and '15:00:00' in used
    assert credit not in used and credit in untouched
    assert options.read_quotes(root)[1] == revision
