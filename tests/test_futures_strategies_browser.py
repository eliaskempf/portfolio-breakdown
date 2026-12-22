"""Synthetic keyboard and pointer navigation for the shared-capital row."""
from dataclasses import replace

from browser_support import settle, select_tab
from portfolio_app.ledger.account_journal import load_journal, save_journal
from portfolio_app.ledger.futures_strategy import combine_investments
from test_futures_freshness_browser import futures_page, playwright  # noqa: F401
from test_futures_strategies import POOL, pair


def test_strategy_expansion_is_separate_from_opening_details(futures_page, tmp_path):
    page, root, _, _ = futures_page
    fixture = tmp_path / 'pair'
    fixture.mkdir()
    _, journal = pair(fixture)
    _, revision = load_journal(root)
    save_journal(root, combine_investments(journal, replace(POOL, start='2026-01-02')), revision)
    page.reload()
    for tab in ('Overview', 'Positions'):
        if tab == 'Positions':
            select_tab(page, tab)
        table = page.get_by_role('table', name='Positions', exact=True)
        parent = table.locator('tr[data-position-id="strategy:pair"]')
        parent.wait_for()
        parent.locator('[data-group-toggle]').click()
        playwright.expect(table.locator('tr[data-position-id="second"]')).to_contain_text('Shared capital')
        playwright.expect(page.get_by_role('dialog')).to_have_count(0)
        parent.focus()
        page.keyboard.press('Enter')
        dialog = page.get_by_role('dialog')
        playwright.expect(dialog.get_by_text('Strategy value', exact=True)).to_be_visible()
        dialog.get_by_text('Compare performance', exact=True).click()
        dialog.get_by_role('button', name='Calculate performance').click()
        playwright.expect(dialog.get_by_text('Cumulative TWR', exact=True)).to_be_visible()
        page.keyboard.press('Escape')
        dialog.wait_for(state='hidden')
        settle(page)
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
