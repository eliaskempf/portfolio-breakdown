"""Reporting-currency settings and menu round trips in the real release UI."""
import json
import re
import pytest
from browser_support import open_app_menu, select_tab, settle
from test_ux_browser import ux_page

playwright = pytest.importorskip('playwright.sync_api')


def test_currency_review_estimates_and_all_main_tabs(ux_page):
    page, directory = ux_page
    quotes = json.loads((directory / 'demo_prices.json').read_text())
    quotes['fx'] = {c: dict(price=r, currency='EUR', observed_at='2026-09-01T12:00:00+00:00') for c,r in [('USD', .8), ('GBP', 1.2)]}
    (directory / 'demo_prices.json').write_text(json.dumps(quotes))
    original = (directory / 'holdings.csv').read_bytes()
    open_app_menu(page, 'Preferences')
    settings = page.get_by_test_id('stPopoverBody')
    settings.get_by_role('radio', name='USD', exact=True).click()
    settings.get_by_role('button', name='Review currency change', exact=True).click()
    dialog = page.get_by_role('dialog', name='Change portfolio currency')
    playwright.expect(dialog).to_contain_text('3 positions have incomplete costs')
    dialog.get_by_role('button', name='Cancel currency change').click()
    playwright.expect(page.get_by_test_id('stMetric').filter(has=page.get_by_text('Current value', exact=True))).to_contain_text('€330.00')
    assert (directory / 'holdings.csv').read_bytes() == original
    if not settings.is_visible():
        open_app_menu(page, 'Preferences')
    settings.get_by_role('radio', name='USD', exact=True).click()
    settings.get_by_role('button', name='Review currency change', exact=True).click()
    dialog.get_by_role('button', name='Apply currency change').click()
    playwright.expect(page.get_by_test_id('stMetric').filter(has=page.get_by_text('Current value', exact=True))).to_contain_text('$412.50')

    playwright.expect(page.get_by_role('columnheader', name='Value (USD)', exact=False).first).to_be_visible()
    views = {
        'Positions': page.get_by_role('table', name='Positions', exact=True),
        'Exposure': page.get_by_role('table', name='Exposure assets', exact=True),
        'Rebalance': page.get_by_role('button', name='Calculate plan', exact=True),
        'Overview': page.get_by_role('radio', name='Allocation', exact=True),
    }
    for tab in ['Positions', 'Exposure', 'Rebalance', 'Overview']:
        navigation = page.get_by_role('tab', name=tab, exact=True)
        playwright.expect(navigation).to_have_count(1)
        navigation.click()
        # Idle can briefly describe the previous run. Wait for this view's
        # content before advancing through the next navigation interaction.
        playwright.expect(views[tab]).to_be_visible()
        page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'")
        playwright.expect(navigation).to_have_count(1)
        playwright.expect(navigation).to_have_attribute('aria-selected', 'true')
        playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
    assert (directory / 'holdings.csv').read_bytes() == original
    page.reload()
    playwright.expect(page.get_by_test_id('stMetric').filter(has=page.get_by_text('Current value', exact=True))).to_contain_text('$412.50')


def test_currency_review_restores_view_filters_and_warns_before_discarding_draft(ux_page):
    page, directory = ux_page
    holdings = (directory / 'holdings.csv').read_bytes()

    def open_review():
        settings = open_app_menu(page, 'Preferences')
        settings.get_by_role('radio', name='USD', exact=True).click()
        settings.get_by_role('button', name='Review currency change', exact=True).click()
        review = page.get_by_role('dialog', name='Change portfolio currency', exact=True)
        playwright.expect(review).to_be_visible()
        return review

    select_tab(page, 'Rebalance')
    amount = page.get_by_role('spinbutton', name='Contribution (EUR)', exact=True)
    amount.fill('750')
    amount.press('Enter')
    page.get_by_role('button', name='Calculate plan', exact=True).click()
    playwright.expect(page.get_by_role('table', name='Contribution breakdown', exact=True)).to_be_visible()

    select_tab(page, 'Positions')
    page.get_by_role('button', name=re.compile('Add position$')).first.click()
    editor = page.get_by_role('dialog')
    editor.get_by_role('button', name='No match? Enter investment details', exact=True).click()
    name = editor.get_by_role('textbox', name='Instrument name', exact=True)
    name.fill('Invented currency review draft')
    name.press('Tab')
    settle(page)
    page.keyboard.press('Escape')
    resume = page.get_by_role('button', name='Resume unsaved edit', exact=True)
    playwright.expect(resume).to_be_visible()
    review = open_review()
    playwright.expect(review).to_contain_text('discards your unsaved position edit')
    review.get_by_role('button', name='Cancel currency change', exact=True).click()
    playwright.expect(page.get_by_role('tab', name='Positions', exact=True)).to_have_attribute('aria-selected', 'true')
    resume.click()
    playwright.expect(name).to_have_value('Invented currency review draft')
    page.keyboard.press('Escape')
    playwright.expect(resume).to_be_visible()

    select_tab(page, 'Exposure')
    search = page.get_by_role('textbox', name='Search exposure', exact=True)
    search.fill('Regional')
    search.press('Enter')
    playwright.expect(page.get_by_text('1 matching assets', exact=False)).to_be_visible()
    page.get_by_role('radio', name='Geography', exact=True).click()
    countries = page.get_by_role('radio', name='Countries', exact=True)
    countries.click()
    playwright.expect(countries).to_be_checked()
    open_review()
    page.keyboard.press('Escape')
    playwright.expect(page.get_by_role('tab', name='Exposure', exact=True)).to_have_attribute('aria-selected', 'true')
    playwright.expect(search).to_have_value('Regional')
    playwright.expect(countries).to_be_checked()

    select_tab(page, 'Rebalance')
    playwright.expect(amount).to_have_value('750.00')
    playwright.expect(page.get_by_role('table', name='Contribution breakdown', exact=True)).to_be_visible()
    review = open_review()
    playwright.expect(review).to_contain_text('clears monetary planning inputs and calculated plans')
    playwright.expect(review).to_contain_text('discards your unsaved position edit')
    review.get_by_role('button', name='Apply currency change', exact=True).click()
    playwright.expect(page.get_by_role('tab', name='Rebalance', exact=True)).to_have_attribute('aria-selected', 'true')
    playwright.expect(page.get_by_role('spinbutton', name='Contribution (USD)', exact=True)).not_to_have_value('750.00')
    playwright.expect(page.get_by_role('table', name='Contribution breakdown', exact=True)).to_have_count(0)
    select_tab(page, 'Positions')
    playwright.expect(page.get_by_role('table', name='Positions', exact=True)).to_be_visible()
    playwright.expect(resume).to_have_count(0)
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
    assert (directory / 'holdings.csv').read_bytes() == holdings


@pytest.mark.parametrize('currency,symbol', [('USD', '$'), ('GBP', '£')])
def test_tour_returns_to_reporting_currency_and_plan(ux_page, currency, symbol):
    from portfolio_app.portfolio.portfolio_settings import save_settings
    page, directory = ux_page
    quotes = json.loads((directory / 'demo_prices.json').read_text())
    quotes['fx'] = {c: dict(price=r, currency='EUR', observed_at='2026-09-01T12:00:00+00:00')
                    for c, r in [('USD', .8), ('GBP', 1.2)]}
    (directory / 'demo_prices.json').write_text(json.dumps(quotes))
    save_settings(directory, currency, None)
    saved = {name: (directory / name).read_bytes() for name in ('holdings.csv', 'portfolio.yaml')}
    page.reload()
    value = page.get_by_test_id('stMetric').filter(has=page.get_by_text('Current value', exact=True))
    playwright.expect(value).to_contain_text(symbol)
    # The metric can arrive before the reload finishes. Acknowledge that render
    # and the navigation request before using the new tab's controls.
    page.streamlit_reruns.click(page, page.get_by_role('tab', name='Rebalance', exact=True))
    amount = page.get_by_role('spinbutton', name=f'Contribution ({currency})', exact=True)
    amount.fill('750')
    amount.press('Enter')
    page.get_by_role('button', name='Calculate plan', exact=True).click()
    playwright.expect(page.get_by_role('table', name='Contribution breakdown', exact=True)).to_be_visible()
    open_app_menu(page, 'Help')
    page.get_by_role('button', name='Take the tour', exact=True).click()
    playwright.expect(page.locator('.portfolio-tour-overlay')).to_have_attribute('data-ready', 'true')
    demo_value = page.get_by_test_id('stMetric').filter(has=page.get_by_text('Portfolio value', exact=True))
    playwright.expect(demo_value).to_contain_text('€93,184.35')
    page.get_by_role('button', name='Skip tour', exact=True).click()
    playwright.expect(page.locator('.portfolio-tour-overlay')).to_have_count(0)
    playwright.expect(amount).to_have_value('750.00')
    playwright.expect(page.get_by_role('table', name='Contribution breakdown', exact=True)).to_be_visible()
    page.get_by_role('tab', name='Overview', exact=True).click()
    playwright.expect(value).to_contain_text(symbol)
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
    assert {name: (directory / name).read_bytes() for name in saved} == saved
