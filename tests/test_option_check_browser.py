"""Verify the current option warning alongside a real synthetic futures workspace."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from browser_support import select_tab, settle
from portfolio_app.ledger import account_journal as ledger
from portfolio_app.market.option_market import FILE, Quote, read_quotes, write_quotes
from test_futures_freshness_browser import futures_page, playwright
from test_option_market import SERIES
from test_options import ENTRY, SPREAD


_CHECK = """
from portfolio_app.market.fx import HistoricalFX, DatedRate
HistoricalFX.cached = lambda self, source, target, day: (DatedRate(.90, day, 'Synthetic'), False)
if (root/'check-options').exists():
    from portfolio_app.interface.views.derivatives import option_refresh
    from portfolio_app.ledger import account_journal
    journal, _ = account_journal.load_journal(root)
    state = account_journal.replay(journal)
    def unavailable(*a):
        raise ValueError('Invented sensitive response')
    _, check = option_refresh.update_market(root, journal, state, history=False,
                                          provider=SimpleNamespace(chain=unavailable))
    option_refresh._publish(str(root.resolve()), option_refresh._scope(journal, state), check)
    (root/'check-options').unlink()
"""


@pytest.mark.parametrize('futures_page', [_CHECK], indirect=True, ids=['retained'])
def test_display_retained_option_warning_and_clear_it_on_manual_replacement(futures_page):
    page, root, journal, _ = futures_page
    today = date.today()
    stamp = datetime.now(timezone.utc).isoformat()
    series = tuple(replace(c, expiry=(today + timedelta(days=90)).isoformat()) for c in SERIES)
    spread = replace(SPREAD, account_id='a')
    fills = tuple(replace(f, contract_id=c.id) for f, c in zip(ENTRY.fills, series, strict=True))
    trade = replace(ENTRY, date=today.isoformat(), account_id='a', fills=fills)
    journal = ledger.record_options(journal, (trade,), series=series, strategies=(spread,))
    ledger.save_journal(root, journal, ledger.load_journal(root)[1])
    quotes = {c.id: Quote(c.id, today.isoformat(), 23, 410, 'Synthetic Exchange', stamp) for c in series}
    write_quotes(root, quotes, None)
    original = (root / FILE).read_bytes()
    (root / 'check-options').touch()
    select_tab(page, 'Exposure')
    warning = page.get_by_text('Option refresh failed. Using saved premiums.', exact=True)
    playwright.expect(warning).to_be_visible()
    playwright.expect(page.locator('body')).not_to_contain_text('Invented sensitive response')
    assert (root / FILE).read_bytes() == original
    page.set_viewport_size(dict(width=390, height=820))
    sources = page.get_by_role('checkbox', name='Source positions & price details', exact=True)
    sources.focus()
    page.keyboard.press('Space')
    settle(page)
    playwright.expect(warning).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    manual = {k: replace(v, source='Manual') for k, v in quotes.items()}
    write_quotes(root, manual, read_quotes(root)[1])
    details = page.get_by_role('checkbox', name='Show price details', exact=True)
    details.focus()
    page.keyboard.press('Space')
    playwright.expect(details).to_be_checked()
    settle(page)
    playwright.expect(warning).to_have_count(0)
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
    assert read_quotes(root)[0] == manual
