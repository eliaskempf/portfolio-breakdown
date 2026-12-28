"""Unowned references in a synthetic portfolio with a disabled network."""
from browser_support import settle, select_tab
from portfolio_app.funds.leverage_settings import load_leverage_settings
from test_future_proxy_exposure import write_proxy
from test_futures_freshness_browser import futures_page, playwright  # noqa: F401


def test_product_proxy_expansion_and_override(futures_page):
    page, root, _, _ = futures_page
    write_proxy(root)
    manifest = root / 'etfs' / 'invented.yaml'
    manifest.write_text(manifest.read_text().replace('ZZ0000000000', 'IE00BJ0KDQ92'))
    select_tab(page, 'Exposure')
    table = page.get_by_role('table', name='Exposure assets', exact=True)
    playwright.expect(table).to_contain_text('Invented second')
    page.get_by_role('button', name='Data & settings', exact=True).click()
    page.get_by_text('Futures proxies', exact=True).click()
    field = page.get_by_role('textbox', name='FMWN · ETF ISIN')
    playwright.expect(field).to_have_attribute('placeholder', 'IE00BJ0KDQ92')
    field.fill('INVALID')
    page.get_by_role('button', name='Save proxy').click()
    playwright.expect(page.get_by_text('Enter a valid ETF ISIN.')).to_be_visible()
    field.fill('IE00B4L5Y983')
    page.get_by_role('button', name='Save proxy').click()
    playwright.expect(page.get_by_text('No usable holdings snapshot', exact=False)).to_be_visible()
    assert dict(load_leverage_settings(root)[0].index_proxies) == {'FMWN': 'IE00B4L5Y983'}
    playwright.expect(table).not_to_contain_text('Invented second')
    field.fill('')
    page.get_by_role('button', name='Save proxy').click()
    playwright.expect(table).to_contain_text('Invented second')
    settle(page)
    assert not load_leverage_settings(root)[0].index_proxies
    assert not page.get_by_test_id('stException').count()
