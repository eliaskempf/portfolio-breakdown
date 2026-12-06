"""Public offline demo in an English browser with German UI preferences."""
import pytest
from browser_support import open_app, open_app_menu, select_tab, settle, settle_layout
from test_intro_browser import intro_page as intro_page, intro_server as intro_server, playwright


@pytest.mark.parametrize('intro_server', ['public-demo'], indirect=True)
def test_language_confirmation_and_bank_editor(intro_page):
    page, url, root = intro_page
    open_app(page, url)
    dialog = page.get_by_role('dialog')
    dialog.get_by_role('combobox', name='Language', exact=True).click()
    page.get_by_role('option', name='Deutsch', exact=True).click()
    dialog.get_by_role('button', name='Deutsches Format verwenden').click()
    dialog.get_by_role('button', name='Demo öffnen').click()
    page.get_by_role('button', name='Später', exact=True).click()
    select_tab(page, 'Exposure')
    playwright.expect(page.get_by_text('ETF breakdown', exact=True)).to_be_visible()
    playwright.expect(page.get_by_text('Marktexposure', exact=True)).to_be_visible()
    playwright.expect(page.get_by_text('Netto Portfoliowert', exact=True)).to_be_visible()
    select_tab(page, 'Rebalancing')
    select_tab(page, 'Ziele')
    playwright.expect(page.get_by_text('Ihr Plan verwendet die Zielgewichtungen der Kategorien.', exact=True)).to_be_visible()
    select_tab(page, 'Planung')
    amount = page.get_by_role('spinbutton', name='Beitrag (EUR)', exact=True)
    amount.fill('1234.56')
    amount.press('Enter')
    settle(page)
    page.get_by_role('button', name='App-Menü', exact=True).click()
    panel = page.get_by_test_id('stPopoverBody')
    panel.get_by_text('Einstellungen', exact=True).click()
    settle_layout(page)
    panel.get_by_role('combobox', name='Sprache', exact=True).click()
    page.get_by_role('option', name='English', exact=True).click()
    dialog.get_by_role('button', name='Keep current format', exact=True).click()
    settle(page)
    playwright.expect(page.get_by_role('tab', name='Rebalance', exact=True)).to_have_attribute('aria-selected', 'true')
    assert float(page.get_by_role('spinbutton', name='Contribution (EUR)', exact=True).input_value()) == 1234.56
    section = open_app_menu(page, 'Preferences')
    section.get_by_role('combobox', name='Language', exact=True).click()
    page.get_by_role('option', name='Deutsch', exact=True).click()
    settle(page)
    assert float(amount.input_value()) == 1234.56
    menu = page.get_by_role('button', name='App-Menü', exact=True)
    if menu.get_attribute('aria-expanded') == 'true':
        menu.click()
    select_tab(page, 'Positionen')
    page.get_by_role('button', name='Position hinzufügen', exact=True).click()
    dialog.get_by_role('radio', name='Bankkonto', exact=True).click()
    playwright.expect(dialog.get_by_text('Anfangssaldo (EUR)', exact=True)).to_be_visible()
    playwright.expect(dialog.get_by_role('button', name='Schließen', exact=True).first).to_be_visible()
    playwright.expect(page.locator('html')).to_have_attribute('lang', 'de')
    page.keyboard.press('Escape')
    playwright.expect(dialog).to_have_count(0)
    settle(page)
    assert not list((root / 'empty').glob('*'))


@pytest.fixture(autouse=True)
def enable_translation_preview(monkeypatch):
    monkeypatch.setenv('PORTFOLIO_LOCALIZATION_REVIEW', '1')


def test_window_controls_follow_language_of_embedded_app(intro_page):
    from test_intro_browser import open_window_splash
    page, url, _ = intro_page
    frame = open_window_splash(page, url)
    page.evaluate('PortfolioSplash.setFullscreen(true)')
    playwright.expect(page.get_by_role('button', name='Exit', exact=True)).to_be_visible()
    frame.locator('body').evaluate("() => parent.postMessage({portfolioLanguage:'de'}, location.origin)")
    playwright.expect(page.get_by_role('button', name='Beenden', exact=True)).to_be_visible()
    playwright.expect(page.locator('html')).to_have_attribute('lang', 'de')
    frame.locator('body').evaluate("() => parent.postMessage({portfolioLanguage:'en'}, location.origin)")
    playwright.expect(page.get_by_role('button', name='Exit', exact=True)).to_be_visible()
