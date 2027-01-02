"""Real-browser position entry using only synthetic workspaces and offline search."""
import os
import re
import pytest

from browser_runtime import browser_session
from portfolio_app.localization import catalog
from synthetic_view import synthetic_view
from test_ux_browser import playwright, ux_page  # noqa: F401
from browser_support import check_menu_hover, open_app, open_app_menu, select_tab, settle, settle_layout


def _saved_picker():
    from pathlib import Path
    from unittest.mock import patch
    import streamlit as st
    from portfolio_app.interface.shared import instrument_ui
    from portfolio_app.interface.shared.presentation import apply_style
    from portfolio_app.interface.views.positions.position_ui import render_position_form
    from portfolio_app.localization import PresentationPreferences
    from portfolio_app.market.instruments import Instrument
    from portfolio_app.portfolio.positions import read_snapshot

    root = Path(__file__).parent
    path = root / 'holdings.csv'
    st.set_page_config(layout='wide')
    st.session_state.app_presentation = PresentationPreferences(language=(root / 'language').read_text())
    st.session_state.setdefault('position_edit_fields_without_history', True)
    apply_style()
    with patch.object(instrument_ui, 'InstrumentSearch') as provider:
        provider.return_value.last_error = ''
        provider.return_value.search.side_effect = lambda q: [Instrument('DUPE', 'Shared', kind='ETF')] if q == 'dupe' else []
        provider.return_value.details.side_effect = lambda selected: selected
        render_position_form(path, read_snapshot(path), [])


@pytest.mark.parametrize('language,width', [('en', 1366), ('de', 390)])
def test_ambiguous_search_needs_deliberate_saved_choice(tmp_path, language, width):
    tr = catalog(language).gettext
    (tmp_path / 'language').write_text(language)
    path = tmp_path / 'holdings.csv'
    path.write_text('id,name,ticker,isin,shares\n'
                    'one,Shared,DUPE,US0378331005,1\n'
                    'two,Shared,DUPE,DE0005933931,1\n'
                    + ''.join(f'item{i},Other {i},FAKE{i},,1\n' for i in range(6)))
    before = path.read_bytes()
    with synthetic_view(tmp_path, _saved_picker) as url, browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'),
            args=['--no-sandbox', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'])
        page = browser.new_page(viewport={'width': width, 'height': 950})
        page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
        open_app(page, url)
        amount = page.get_by_role('textbox', name=tr('Quantity held (total)'), exact=True)
        amount.fill('3')
        amount.press('Enter')
        settle(page)
        search = page.get_by_role('searchbox', name=tr('Find an investment'), exact=True)
        search.fill('DUPE')
        choice = page.locator('.results article > button').last
        playwright.expect(choice).to_contain_text('DUPE')
        search.press('ArrowDown')
        for _ in range(2):
            page.keyboard.press('ArrowDown')
        playwright.expect(choice).to_be_focused()
        choice.press('Enter')
        playwright.expect(page.get_by_role('alert')).to_contain_text(
            tr('Check the saved instrument for this ticker. Search by its saved name or ISIN.'))
        search.fill('NO MATCH')
        playwright.expect(page.locator('.results article')).to_have_count(0)
        playwright.expect(amount).to_have_value('3')
        search.fill('DE0005933931')
        saved = page.locator('.results article > button').first
        playwright.expect(saved).to_contain_text('DE0005933931')
        search.press('ArrowDown')
        playwright.expect(saved).to_be_focused()
        saved.press('Enter')
        playwright.expect(page.locator('.listing-summary')).to_contain_text('DE0005933931')
        settle(page)  # Wait for the previous form's amount field to unmount.
        playwright.expect(amount).to_have_value('3')
        playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        browser.close()
    assert before == path.read_bytes()


def add_manually(page, *, purchase=False):
    select_tab(page, 'Positions')
    page.get_by_role('button', name=re.compile(r'^(?:add )?Add position$')).click()
    dialog = page.get_by_role('dialog')
    if not purchase:
        page.streamlit_reruns.click(page, dialog.get_by_role('button', name='Enter without purchase history', exact=True))
    dialog.get_by_role('button', name='Manual entry', exact=True).click()
    # The amount fields already exist in search mode. Wait for the manual
    # form's completed rerender before opening a dropdown that it would dismiss.
    playwright.expect(dialog.get_by_role('button', name='Search investments', exact=True)).to_be_visible()
    settle(page)
    return dialog


def enter(dialog, label, value):
    field = dialog.get_by_role('textbox', name=label, exact=True)
    field.fill(value)
    field.press('Tab')


def test_position_types_fit_and_future_is_selectable(ux_page):
    page, _ = ux_page
    select_tab(page, 'Positions')
    page.get_by_role('button', name=re.compile(r'^(?:add )?Add position$')).click()
    dialog = page.get_by_role('dialog')
    playwright.expect(dialog.get_by_text('No match? Enter investment details')).to_have_count(0)
    playwright.expect(dialog.get_by_text('Quantity bought: enter a value greater than zero.')).to_have_count(0)
    playwright.expect(dialog.get_by_role('button', name='Manual entry', exact=True)).to_be_visible()
    playwright.expect(dialog.get_by_role('button', name='Save purchase', exact=True)).to_be_disabled()
    instrument = dialog.get_by_role('combobox', name='Existing instrument')
    future = dialog.get_by_role('radio', name='Future', exact=True)
    playwright.expect(instrument).to_have_count(0)
    help_icon = dialog.get_by_role('button', name='Help for Position type').locator('xpath=ancestor::span[@data-testid="stTooltipIcon"]')
    assert help_icon.evaluate('el => getComputedStyle(el).pointerEvents') == 'none'
    playwright.expect(dialog.get_by_role('radiogroup', name='Entry method')).to_have_count(0)
    dialog.get_by_role('button', name='Help for Position type', exact=True).focus()
    playwright.expect(page.get_by_role('tooltip').filter(has_text='ETFs, ETCs')).to_be_visible()
    group = dialog.get_by_role('radiogroup', name='Position type')
    hints = dialog.locator('.position-type-examples')
    page.mouse.move(0, 0)
    # Enter the group by keyboard, then hover an earlier option while the
    # last option retains keyboard focus.
    dialog.get_by_role('button', name='Help for Position type', exact=True).focus()
    page.keyboard.press('Tab')
    playwright.expect(group.get_by_role('radio', name='Listed investment')).to_be_focused()
    playwright.expect(hints.locator('span:visible')).to_contain_text('ETFs')
    future.focus()
    playwright.expect(hints.locator('span:visible')).to_contain_text('expiry date')
    picker = dialog.get_by_role('searchbox', name='Find an investment')
    sizes = {}
    for width in (1440, 880, 620, 390):
        page.set_viewport_size({'width': width, 'height': 950})
        next_field = dialog.get_by_role('searchbox', name='Find an investment')
        distance = next_field.bounding_box()['y'] - group.bounding_box()['y']
        for label, example in [('Cash account', 'savings'), ('Listed investment', 'ETFs'),
                               ('Future', 'expiry date'), ('Physical asset', 'gold coins')]:
            option = group.get_by_role('radio', name=label, exact=True)
            option.hover()
            playwright.expect(hints.locator('span:visible')).to_have_count(1)
            playwright.expect(hints.locator('span:visible')).to_contain_text(example)
            visible_hint = hints.locator('span:visible')
            bounds = option.bounding_box()
            hint_bounds = visible_hint.bounding_box()
            label_bounds = dialog.locator('.st-key-position_type_control [data-testid="stWidgetLabel"]').bounding_box()
            assert label_bounds['y'] + label_bounds['height'] <= group.bounding_box()['y'] + 1
            assert label_bounds['x'] + label_bounds['width'] <= hint_bounds['x']
            assert hint_bounds['y'] + hint_bounds['height'] <= group.bounding_box()['y'] + 1
            if width == 1440 and label == 'Physical asset':
                # The reader can move directly from the button into its example.
                x = bounds['x'] + bounds['width'] / 2
                page.mouse.move(x, hint_bounds['y'] + hint_bounds['height'] / 2, steps=24)
                playwright.expect(visible_hint).to_contain_text(example)
            y = next_field.bounding_box()['y']
            assert abs((y - group.bounding_box()['y']) - distance) < 1
            playwright.expect(option).to_be_in_viewport(ratio=1)
            assert option.evaluate("""el => {
                const r = el.getBoundingClientRect();
                return el.contains(document.elementFromPoint(r.right - 2, r.top + r.height / 2));
            }""")
        sizes[width] = picker.bounding_box()['width']
    assert sizes[1440] > sizes[390]
    future.click()
    playwright.expect(dialog.get_by_role('combobox', name='Futures product')).to_be_visible()
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_position_forms_keep_the_same_anchor_and_use_available_height(ux_page):
    page, _ = ux_page
    page.set_viewport_size({'width': 1366, 'height': 900})
    select_tab(page, 'Positions')
    page.get_by_role('button', name=re.compile(r'Add position$')).click()
    dialog = page.get_by_role('dialog')
    group = dialog.get_by_role('radiogroup', name='Position type')
    playwright.expect(group).to_be_visible()
    settle_layout(page)
    frame, tabs = dialog.bounding_box(), group.bounding_box()
    heights = []
    for label in ('Listed investment', 'Cash account', 'Physical asset', 'Future', 'Option', 'Listed investment'):
        option = group.get_by_role('radio', name=label, exact=True)
        if not option.is_checked():
            page.streamlit_reruns.click(page, option)
        settle_layout(page)
        rect = dialog.bounding_box()
        assert all(rect[key] == frame[key] for key in ('x', 'y', 'width'))
        assert group.bounding_box() == tabs
        assert rect['y'] == 24 and rect['height'] <= 852
        assert dialog.evaluate('e => e.lastElementChild.scrollHeight <= e.lastElementChild.clientHeight + 1')
        heights.append(rect['height'])
    assert heights[1] < heights[0] == heights[-1]
    page.set_viewport_size({'width': 390, 'height': 600})
    settle_layout(page)
    assert dialog.bounding_box()['height'] == pytest.approx(552, abs=1)
    assert dialog.evaluate('e => e.lastElementChild.scrollHeight > e.lastElementChild.clientHeight')
    playwright.expect(dialog.get_by_role('button', name='Cancel', exact=True)).to_be_enabled()


def test_position_type_help_opens_with_a_touch_tap(ux_page):
    desktop, _ = ux_page
    with desktop.context.browser.new_context(has_touch=True, is_mobile=True,
            viewport={'width': 390, 'height': 850}) as mobile:
        page = mobile.new_page()
        open_app(page, desktop.url)
        select_tab(page, 'Positions')
        page.get_by_role('button', name=re.compile(r'^(?:add )?Add position$')).tap()
        dialog = page.get_by_role('dialog')
        group = dialog.get_by_role('radiogroup', name='Position type')
        hints = dialog.locator('.position-type-examples')
        assert hints.evaluate("el => el.getBoundingClientRect().height") == 0
        help_button = dialog.get_by_role('button', name='Help for Position type', exact=True)
        help_button.tap()
        help_text = page.get_by_role('tooltip').filter(has_text='Listed investment')
        playwright.expect(help_text).to_contain_text('gold coins')
        playwright.expect(help_text).to_contain_text('expiry date')
        playwright.expect(group.get_by_role('radio', name='Listed investment')).to_be_checked()
        group.get_by_role('radio', name='Physical asset', exact=True).tap()
        playwright.expect(group.get_by_role('radio', name='Physical asset', exact=True)).to_be_checked()
        playwright.expect(help_text).to_have_count(0)
        playwright.expect(hints).to_be_hidden()
        # A keyboard attached to a touch device can still inspect the focused type.
        help_button.focus()
        page.keyboard.press('Tab')
        playwright.expect(group.get_by_role('radio', name='Physical asset', exact=True)).to_be_focused()
        playwright.expect(hints.locator('span:visible')).to_contain_text('gold coins')
        playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_alternate_holding_entry_keeps_the_two_drafts_separate(ux_page):
    page, _ = ux_page
    dialog = add_manually(page, purchase=True)
    runs = page.streamlit_reruns

    def field(name):
        return dialog.get_by_role('textbox', name=name, exact=True)

    purchase = [('Instrument name', 'Invented investment'), ('Quantity bought', '4'),
                ('Unit price', '22'), ('Fees', '1')]
    for name, value in purchase:
        runs.commit_text(page, field(name), value)
    fallback = dialog.get_by_role('button', name='Enter without purchase history', exact=True)
    runs.click(page, fallback)
    playwright.expect(field('Quantity bought')).to_have_count(0)
    playwright.expect(field('Quantity held (total)')).to_have_value('')
    playwright.expect(dialog.get_by_text('Performance starts at the closing value', exact=False)).to_be_visible()
    runs.commit_text(page, field('Quantity held (total)'), '15')
    runs.click(page, dialog.get_by_role('button', name='Enter a purchase', exact=True))
    for name, value in purchase:
        playwright.expect(field(name)).to_have_value(value)
    runs.click(page, fallback)
    playwright.expect(field('Quantity held (total)')).to_have_value('15')


def test_recording_method_and_draft_survive_inspecting_another_position(ux_page):
    page, _ = ux_page
    dialog = add_manually(page)
    method = dialog.get_by_role('button', name='Enter a purchase', exact=True)
    playwright.expect(method).to_be_visible()
    name = dialog.get_by_role('textbox', name='Instrument name', exact=True)
    page.streamlit_reruns.commit_text(page, name, 'Invented unfinished holding')
    page.keyboard.press('Escape')
    playwright.expect(dialog).to_have_count(0)
    playwright.expect(page.get_by_role('button', name='Discard draft & add position', exact=True)).to_be_visible()
    actions = page.locator('.st-key-position_list_actions')
    for width in (1440, 390):
        page.set_viewport_size({'width': width, 'height': 1000})
        resume = actions.get_by_role('button', name='Resume unsaved edit', exact=True)
        discard = actions.get_by_role('button', name='Discard draft & add position', exact=True)
        playwright.expect(resume).to_have_attribute('kind', 'primary')
        playwright.expect(discard).to_have_attribute('kind', 'secondary')
        resume.focus()
        page.keyboard.press('Tab')
        playwright.expect(discard).to_be_focused()
    page.set_viewport_size({'width': 1440, 'height': 1000})
    search = page.get_by_role('searchbox', name='Filter positions')
    search.fill('Global')
    table = page.get_by_role('table', name='Positions', exact=True)
    sort = table.get_by_role('columnheader').first
    sort.get_by_role('button').click()
    order = sort.get_attribute('aria-sort')
    rows = table.get_by_role('row').all_text_contents()
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Import', exact=True))
    playwright.expect(page.get_by_role('button', name='Discard draft & add position', exact=True)).to_have_count(0)
    playwright.expect(page.get_by_role('button', name='Resume unsaved edit', exact=True)).to_have_count(0)
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Back to positions', exact=True))
    table = page.get_by_role('table', name='Positions', exact=True)
    playwright.expect(search).to_have_value('Global')
    playwright.expect(sort).to_have_attribute('aria-sort', order)
    assert rows == table.get_by_role('row').all_text_contents()
    edit = table.get_by_role('button', name='Edit Invented Global · First', exact=True)
    page.streamlit_reruns.click(page, edit)
    dialog.get_by_role('button', name='Keep draft and view details').click()
    playwright.expect(dialog.get_by_role('radio', name='History', exact=True)).to_be_visible()
    page.keyboard.press('Escape')
    playwright.expect(dialog).to_have_count(0)
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Resume unsaved edit'))
    playwright.expect(name).to_have_value('Invented unfinished holding')
    playwright.expect(method).to_be_visible()


def test_linked_entry_layout_tooltips_and_save(ux_page):
    page, directory = ux_page
    dialog = add_manually(page)
    quantity = dialog.get_by_role('textbox', name='Quantity held (total)', exact=True)
    playwright.expect(quantity).to_have_value('')
    currency = dialog.get_by_role('combobox', name='Buy-in currency', exact=True)
    playwright.expect(currency).to_be_visible()
    currency.click()
    playwright.expect(page.get_by_role('option')).to_have_count(3)
    playwright.expect(page.get_by_role('option', name='EUR', exact=True)).to_be_visible()
    page.keyboard.press('Escape')
    enter(dialog, 'Instrument name', 'Invented browser addition')
    enter(dialog, 'Quantity held (total)', '2.5')
    enter(dialog, 'Average buy-in per unit (optional)', '12.34')
    total = dialog.get_by_role('textbox', name='Total buy-in (optional)', exact=True)
    playwright.expect(total).to_have_value('30.85')
    enter(dialog, 'Total buy-in (optional)', '100')
    # Wait for the cost callback before editing the dependent quantity.
    playwright.expect(dialog.get_by_role('textbox', name='Average buy-in per unit (optional)', exact=True)).to_have_value('40')
    enter(dialog, 'Quantity held (total)', '4')
    playwright.expect(dialog.get_by_role('textbox', name='Average buy-in per unit (optional)', exact=True)).to_have_value('25')
    category = dialog.get_by_role('combobox', name='Category (optional)', exact=True)
    target = dialog.get_by_role('spinbutton', name='Target within category % (optional)', exact=True)
    assert abs(category.bounding_box()['y'] - target.bounding_box()['y']) < 6
    for width in (620, 390):
        page.set_viewport_size({'width': width, 'height': 950})
        assert dialog.evaluate('el => el.scrollWidth <= el.clientWidth + 1')
    page.set_viewport_size({'width': 1440, 'height': 1000})
    dialog.get_by_role('button', name='Help for Quantity held (total)', exact=True).focus()
    playwright.expect(page.get_by_role('tooltip').filter(has_text='Total units currently held')).to_be_visible()
    page.keyboard.press('Escape')
    # Escape on a help tooltip must not discard the draft if the dialog closes.
    if dialog.count() == 0:
        page.get_by_role('button', name='Resume unsaved edit', exact=True).click()
    dialog.get_by_role('button', name='Save position', exact=True).click()
    playwright.expect(dialog).to_have_count(0)
    from portfolio_app.portfolio.holdings import load_holdings
    saved = load_holdings(directory / 'holdings.csv').iloc[-1]
    assert saved['name'] == 'Invented browser addition' and saved.shares == 4
    assert saved.acquisition_price == 25
    settle(page)


def test_existing_holding_draft_resumes_without_purchase_calculator(ux_page):
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.portfolio.holdings import load_holdings
    page, directory = ux_page
    journal = load_journal(directory)
    dialog = add_manually(page)
    playwright.expect(dialog.get_by_text('Calculate from purchases', exact=True)).to_have_count(0)
    enter(dialog, 'Instrument name', 'Invented summary')
    enter(dialog, 'Quantity held (total)', '5')
    enter(dialog, 'Total buy-in (optional)', '563')
    average = dialog.get_by_role('textbox', name='Average buy-in per unit (optional)', exact=True)
    playwright.expect(average).to_have_value('112.6')
    dialog.get_by_role('button', name='Close', exact=True).click()
    page.get_by_role('button', name='Resume unsaved edit', exact=True).click()
    playwright.expect(average).to_have_value('112.6')
    dialog.get_by_role('button', name='Save position', exact=True).click()
    playwright.expect(dialog).to_have_count(0)
    settle(page)
    saved = load_holdings(directory / 'holdings.csv').iloc[-1]
    assert saved.shares == 5 and saved.acquisition_price == 112.6
    assert not saved.get('purchase_history')
    updated = load_journal(directory)[0]
    assert updated.securities[:-1] == journal[0].securities
    book = updated.securities[-1]
    assert book.position_id == saved.position_id and book.active
    opening, = book.records
    assert opening.kind == 'opening' and opening.quantity == 5


def test_search_selection_and_settings_help(ux_page):
    page, _ = ux_page
    table = page.get_by_role('table', name='Allocation', exact=True)
    header = table.get_by_role('button', name='Target (%)', exact=True)
    header.focus()
    playwright.expect(table.locator('.header-help').filter(has_text='Desired allocation')).to_be_visible()
    assert 'portfolio' in header.get_attribute('aria-description').lower()
    open_app_menu(page, 'Settings')
    playwright.expect(page.get_by_text('Portfolio currency · EUR', exact=True)).to_be_visible()
    page.keyboard.press('Escape')
    playwright.expect(page.get_by_role('button', name='Main menu', exact=True)).to_be_hidden()
    select_tab(page, 'Positions')
    page.get_by_role('button', name=re.compile(r'^(?:add )?Add position$')).click()
    dialog = page.get_by_role('dialog')
    for suggestion in ('VanEck', 'Semiconductors', 'NVIDIA'):
        playwright.expect(dialog.get_by_role('button', name=suggestion, exact=True)).to_have_count(0)
    search = dialog.get_by_role('searchbox', name='Find an investment', exact=True)
    search.fill('IE00BMC38736')
    suggested = dialog.locator('.results article > button').first
    playwright.expect(suggested).to_have_accessible_name(re.compile('^Select VVSM[.]DE .*EUR · Xetra'))
    other = dialog.locator('summary').filter(has_text='Other price sources')
    playwright.expect(other).to_have_text('Other price sources (4)')
    search.press('ArrowDown')
    playwright.expect(suggested).to_be_focused()
    suggested.press('ArrowDown')
    playwright.expect(other).to_be_focused()
    other.press('Enter')
    for symbol, currency in [('SMH.L', 'USD'), ('SMGB.L', 'GBP')]:
        london = dialog.get_by_role('button', name=f'Select {symbol} on London · {currency}', exact=True)
        playwright.expect(london).to_be_visible()
    other.press('ArrowDown')
    playwright.expect(dialog.get_by_role('button', name='Select SMH.L on London · USD', exact=True)).to_be_focused()
    page.keyboard.press('Enter')
    playwright.expect(dialog.get_by_role('button', name='Change investment', exact=True)).to_be_visible()
    playwright.expect(search).to_have_count(0)
    name = dialog.get_by_role('textbox', name='Instrument name', exact=True)
    summary = dialog.locator('.listing-summary')
    ticker = summary.locator('strong')
    playwright.expect(summary).to_contain_text('VanEck Semiconductor UCITS ETF')
    playwright.expect(ticker).to_have_text('SMH.L')
    playwright.expect(summary).to_contain_text('London · USD')
    playwright.expect(summary).to_contain_text('IE00BMC38736')
    dialog.get_by_role('button', name='Change investment', exact=True).click()
    search.fill('IE00BMC38736')
    playwright.expect(suggested).to_have_accessible_name(re.compile('^Select SMH[.]L .*USD · London'))
    search.fill('vvsm.de')
    playwright.expect(suggested).to_have_accessible_name(re.compile('^Select VVSM[.]DE .*EUR · Xetra'))
    search.fill('IE00BMC38736')
    playwright.expect(suggested).to_have_accessible_name(re.compile('^Select SMH[.]L .*USD · London'))
    suggested.click()
    playwright.expect(dialog.get_by_role('button', name='Change investment', exact=True)).to_be_visible()
    playwright.expect(ticker).to_have_text('SMH.L')
    playwright.expect(search).to_have_count(0)
    settle_layout(page)
    playwright.expect(summary).to_have_count(1)
    dialog.get_by_role('button', name='Edit details', exact=True).click()
    playwright.expect(name).to_have_value('VanEck Semiconductor UCITS ETF')
    playwright.expect(name).to_be_editable()
    enter(dialog, 'Instrument name', 'Invented display name')
    playwright.expect(name).to_have_value('Invented display name')
    dialog.get_by_role('button', name='Close', exact=True).click()
    page.get_by_role('button', name='Resume unsaved edit', exact=True).click()
    playwright.expect(name).to_have_value('Invented display name')
    playwright.expect(ticker).to_have_text('SMH.L')
    playwright.expect(dialog.locator('[data-testid=stExpander]')).to_have_count(0)
    playwright.expect(summary).to_contain_text('IE00BMC38736')
    settle(page)


def test_replacement_does_not_transfer_a_manual_unit_price(ux_page):
    page, directory = ux_page
    before = (directory / 'holdings.csv').read_bytes()
    select_tab(page, 'Positions')
    runs = page.streamlit_reruns
    runs.click(page, page.get_by_role('button', name='Add position', exact=True))
    dialog = page.get_by_role('dialog')
    search = dialog.get_by_role('searchbox', name='Find an investment')
    search.fill('IE00BMC38736')
    dialog.locator('.results article > button').first.click()
    ticker = dialog.locator('.listing-summary strong')
    playwright.expect(ticker).to_have_text('VVSM.DE')

    def manual():
        dialog.get_by_role('combobox', name='Valuation method').click()
        page.get_by_role('option', name='Manual pricing', exact=True).click()
        settle(page)

    manual()
    settle(page)
    quantity = dialog.get_by_role('textbox', name='Quantity bought')
    price = dialog.get_by_role('spinbutton', name='Manual unit price (optional)')
    unit = dialog.get_by_role('textbox', name='Quantity unit')
    stamp = dialog.get_by_role('textbox', name='Manual price date')
    for field, value in [(quantity, '3'), (unit, 'units'), (stamp, '2026-01-02')]:
        runs.commit_text(page, field, value)
    price.fill('42')
    price.press('Enter')
    settle(page)
    playwright.expect(price).to_have_value(re.compile(r'^42([.,]0+)?$'))
    change = dialog.get_by_role('button', name='Change investment', exact=True)
    save = dialog.get_by_role('button', name='Save purchase', exact=True)
    runs.click(page, change)
    playwright.expect(save).to_be_disabled()
    runs.click(page, dialog.get_by_role('button', name='Keep VVSM.DE', exact=True))
    playwright.expect(save).to_be_enabled()
    playwright.expect(stamp).to_have_value('2026-01-02')
    playwright.expect(price).to_have_value(re.compile(r'^42([.,]0+)?$'))
    runs.click(page, change)
    search.fill('IE00BMC38736')
    dialog.locator('summary').filter(has_text='Other price sources').click()
    dialog.get_by_role('button', name='Select SMH.L on London · USD', exact=True).click()
    playwright.expect(ticker).to_have_text('SMH.L')
    playwright.expect(price).to_have_count(0)
    manual()
    playwright.expect(quantity).to_have_value('3')
    for field in (price, unit, stamp):
        playwright.expect(field).to_have_value('')
    playwright.expect(save).to_be_enabled()
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
    assert before == (directory / 'holdings.csv').read_bytes()


def test_more_actions_omits_bulk_purchases_and_transaction_csv_is_available(ux_page):
    page, _ = ux_page
    select_tab(page, 'Positions')
    trigger = page.get_by_role('button', name='More actions', exact=True)
    trigger.press('Enter')
    menu = page.get_by_role('menu', name='More actions', exact=True)
    items = menu.get_by_role('menuitem')
    playwright.expect(items.first).to_be_focused()
    playwright.expect(items).to_have_text(['Update balances', 'Connect live prices', 'Accounts & futures', 'Option strategies'])
    check_menu_hover(page, items.nth(1))
    page.keyboard.press('ArrowDown')
    playwright.expect(items.nth(1)).to_be_focused()
    page.keyboard.press('Escape')
    playwright.expect(trigger).to_be_focused()
    page.set_viewport_size({'width': 390, 'height': 844})
    trigger.click()
    close = menu.get_by_role('menuitem', name='Close', exact=True)
    playwright.expect(close).to_be_visible()
    bounds = menu.bounding_box()
    assert abs(bounds['y'] + bounds['height'] - 844) < 2
    close.click()
    playwright.expect(menu).to_have_count(0)
    playwright.expect(trigger).to_be_focused()
    page.get_by_role('button', name='Import', exact=True).click()
    playwright.expect(page.get_by_role('radio', name='Transaction CSV', exact=True)).to_be_checked()
    playwright.expect(page.get_by_role('button', name='Download CSV template', exact=True)).to_be_visible()
    page.get_by_role('button', name='Back to positions', exact=True).click()
    playwright.expect(page.get_by_role('table', name='Positions', exact=True)).to_be_visible()
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def choose_satellite(dialog):
    dialog.get_by_role('searchbox', name='Find an investment').fill('SYNTH-C')
    dialog.get_by_role('button', name=re.compile('^Select SYNTH-C ')).click()
    playwright.expect(dialog.get_by_role('combobox', name='Purchase destination')).to_be_visible()


def test_buy_same_instrument_at_another_broker(ux_page):
    page, _ = ux_page
    select_tab(page, 'Positions')
    runs = page.streamlit_reruns
    runs.click(page, page.get_by_role('button', name='Add position', exact=True))
    dialog = page.get_by_role('dialog')
    choose_satellite(dialog)
    dialog.get_by_role('combobox', name='Purchase destination', exact=True).click()
    runs.click(page, page.get_by_role('option', name='New account / holding', exact=True))
    for label, value in [('Account / broker (optional)', 'Third'), ('Quantity bought', '3'), ('Unit price', '80')]:
        field = dialog.get_by_role('textbox', name=label, exact=True)
        playwright.expect(field).to_be_visible()
        runs.commit_text(page, field, value)
    runs.click(page, dialog.get_by_role('button', name='Save purchase', exact=True))
    playwright.expect(dialog).to_have_count(0)
    playwright.expect(page.get_by_role('tab', name='Positions', exact=True)).to_have_attribute('aria-selected', 'true')
    table = page.get_by_role('table', name='Positions', exact=True)
    for broker, quantity in [('First', '1'), ('Third', '3')]:
        edit = page.get_by_role('button', name=f'Edit Invented Satellite · {broker}', exact=True)
        row = table.get_by_role('row').filter(has=edit)
        playwright.expect(row.get_by_role('cell', name=quantity, exact=True)).to_be_visible()


def test_purchase_first_save_history_and_followup_sale(ux_page):
    """A new buy and subsequent sale never enter reconstruction/review screens."""
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.ledger.security_history import effective_holdings
    from portfolio_app.portfolio.positions import read_snapshot
    page, directory = ux_page
    dialog = add_manually(page, purchase=True)
    runs = page.streamlit_reruns
    playwright.expect(dialog.get_by_role('textbox', name='Quantity bought', exact=True)).to_be_visible()
    playwright.expect(dialog.get_by_role('textbox', name='Fees', exact=True)).to_have_value('0')
    for label, value in [('Instrument name', 'Invented daily purchase'), ('Quantity bought', '2.5'),
                         ('Unit price', '100'), ('Fees', '3')]:
        runs.commit_text(page, dialog.get_by_role('textbox', name=label, exact=True), value)
    playwright.expect(dialog.get_by_text('Total paid: 253.00 EUR', exact=True)).to_be_visible()
    for width in (620, 390):
        page.set_viewport_size({'width': width, 'height': 950})
        assert dialog.evaluate('el => el.scrollWidth <= el.clientWidth + 1')
    page.set_viewport_size({'width': 1440, 'height': 1000})
    runs.click(page, dialog.get_by_role('button', name='Save purchase', exact=True))
    playwright.expect(dialog).to_have_count(0)
    journal = load_journal(directory)[0]
    assert len(journal.securities) == 1 and len(journal.securities[0].active_ids) == 2
    identity = journal.securities[0].position_id
    holdings = effective_holdings(read_snapshot(directory/'holdings.csv').holdings, journal.securities)
    saved = holdings.loc[holdings.position_id.eq(identity)].iloc[0]
    assert saved.shares == 2.5 and saved.acquisition_price == 101.2
    runs.click(page, page.get_by_role('table', name='Positions', exact=True).locator(f'tr[data-position-id="{identity}"]'))
    runs.click(page, dialog.get_by_text('Transactions', exact=True))
    playwright.expect(dialog.get_by_role('table', name='Transactions', exact=True)).to_be_visible()
    playwright.expect(dialog.get_by_role('heading', name='Review against portfolio', exact=True)).not_to_be_visible()
    runs.click(page, dialog.get_by_role('button', name='Add sell'))
    playwright.expect(dialog.get_by_text('Trade purpose', exact=True)).to_have_count(0)
    playwright.expect(dialog.get_by_role('button', name='Save sale', exact=True)).to_be_visible()
    playwright.expect(dialog.get_by_role('button', name='Record as existing history')).to_be_visible()
    for label, value in [('Quantity sold', '1'), ('Fees', '1'), ('Taxes paid / withheld', '2')]:
        runs.commit_text(page, dialog.get_by_role('textbox', name=label, exact=True), value)
    for width in (620, 390):
        page.set_viewport_size({'width': width, 'height': 950})
        assert dialog.evaluate('el => el.scrollWidth <= el.clientWidth + 1')
        playwright.expect(dialog.get_by_role('textbox', name='Taxes paid / withheld', exact=True)).to_be_visible()
    page.set_viewport_size({'width': 1440, 'height': 1000})
    # Submit directly from the final field. Blurring must not consume the first Save click.
    price = dialog.get_by_role('textbox', name='Unit price', exact=True)
    price.fill('110')
    dialog.get_by_role('button', name='Save sale', exact=True).click()
    playwright.expect(dialog.get_by_role('table', name='Transactions', exact=True)).to_be_visible()
    journal = load_journal(directory)[0]
    assert len(journal.securities[0].active_ids) == 3
    holdings = effective_holdings(read_snapshot(directory/'holdings.csv').holdings, journal.securities)
    assert holdings.loc[holdings.position_id.eq(identity)].iloc[0].shares == 1.5
    settle(page)


@pytest.mark.parametrize('ux_page', ['slow_purchase_selection', 'slow_purchase_selection_existing'], indirect=True)
def test_purchase_ticker_selection_preserves_draft_and_single_action_row(ux_page, request):
    page, _ = ux_page
    select_tab(page, 'Positions')
    page.get_by_role('button', name=re.compile(r'^(?:add )?Add position$')).click()
    dialog = page.get_by_role('dialog')
    for label, value in [('Quantity bought', '2.5'), ('Unit price', '100'), ('Fees', '3')]:
        enter(dialog, label, value)
    search = dialog.get_by_role('searchbox', name='Find an investment', exact=True)
    search.fill('IE00BMC38736')
    choice = dialog.locator('.results article > button').first
    playwright.expect(choice).to_have_accessible_name(re.compile('^Select VVSM[.]DE .*EUR · Xetra'))
    settle(page)
    page.evaluate('''() => {
      window.purchaseActionCounts=[];
      const sample=()=>{window.purchaseActionCounts.push([...document.querySelectorAll('[role="dialog"] button')]
        .filter(b=>b.textContent.trim()==='Save purchase' && b.getClientRects().length).length);};
      window.purchaseActionObserver=new MutationObserver(sample);
      window.purchaseActionObserver.observe(document.body,{subtree:true,childList:true,attributes:true});sample();
    }''')
    choice.click()
    if request.node.callspec.params['ux_page'].endswith('_existing'):
        playwright.expect(dialog.get_by_role('combobox', name='Purchase destination', exact=True)).to_be_visible()
    else:
        playwright.expect(dialog.get_by_role('button', name='Change investment', exact=True)).to_be_visible()
    settle(page)
    playwright.expect(dialog.locator('.listing-summary strong')).to_have_text('VVSM.DE')
    for role, label in [('textbox', 'Account / broker (optional)'), ('combobox', 'Category (optional)'),
                        ('spinbutton', 'Target within category % (optional)')]:
        field = dialog.get_by_role(role, name=label, exact=True)
        playwright.expect(field).to_be_visible()
        assert field.is_disabled() == request.node.callspec.params['ux_page'].endswith('_existing')
    counts = page.evaluate('''() => {window.purchaseActionObserver.disconnect();return window.purchaseActionCounts;}''')
    assert counts and max(counts) <= 1, f'Duplicate Save purchase actions during selection: {max(counts)}'
    for label, value in [('Quantity bought', '2.5'), ('Unit price', '100'), ('Fees', '3')]:
        playwright.expect(dialog.get_by_role('textbox', name=label, exact=True)).to_have_value(value)
    if request.node.callspec.params['ux_page'].endswith('_existing'):
        playwright.expect(dialog.get_by_role('button', name='Save and review', exact=True)).to_have_count(1)
        playwright.expect(dialog.get_by_role('button', name='Save purchase', exact=True)).to_have_count(0)
    else:
        playwright.expect(dialog.get_by_role('button', name='Save purchase', exact=True)).to_have_count(1)
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_resume_opening_balance_step_keeps_trade_inputs_without_replaying_actions(ux_page):
    from portfolio_app.ledger.account_journal import load_journal
    page, root = ux_page
    original = load_journal(root)
    select_tab(page, 'Positions')
    runs = page.streamlit_reruns
    runs.click(page, page.get_by_role('button', name='Add position', exact=True))
    dialog = page.get_by_role('dialog')
    choose_satellite(dialog)
    quantity = dialog.get_by_role('textbox', name='Quantity bought')
    runs.commit_text(page, quantity, '3')
    runs.click(page, dialog.get_by_role('button', name='Record as new purchase'))
    opening = dialog.get_by_role('button', name='Set opening balance')
    runs.click(page, opening)
    page.keyboard.press('Escape')
    playwright.expect(dialog).to_have_count(0)
    runs.click(page, page.get_by_role('button', name='Resume unsaved edit'))
    playwright.expect(dialog.get_by_role('button', name='Save opening balance')).to_be_disabled()
    runs.click(page, dialog.get_by_role('button', name='Back to trade'))
    playwright.expect(quantity).to_have_value('3')
    playwright.expect(opening).to_be_enabled()
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
    assert load_journal(root) == original


@pytest.mark.parametrize('another', [False, True])
def test_existing_destination_backfill_opens_the_same_review(ux_page, another):
    from portfolio_app.ledger.account_journal import load_journal
    page, root = ux_page
    select_tab(page, 'Positions')
    runs = page.streamlit_reruns
    runs.click(page, page.get_by_role('button', name='Add position', exact=True))
    dialog = page.get_by_role('dialog')
    choose_satellite(dialog)
    for label, value in [('Quantity bought', '1'), ('Unit price', '80')]:
        runs.commit_text(page, dialog.get_by_role('textbox', name=label, exact=True), value)
    if another:
        runs.click(page, dialog.get_by_role('button', name='Save and add another', exact=True))
        playwright.expect(dialog.get_by_role('textbox', name='Quantity bought')).to_have_value('')
        runs.click(page, dialog.get_by_role('button', name='Review transactions (1)', exact=True))
    else:
        runs.click(page, dialog.get_by_role('button', name='Save and review', exact=True))
    playwright.expect(dialog.get_by_role('heading', name='Review against portfolio')).to_be_visible()
    playwright.expect(dialog.get_by_role('button', name='Apply history')).to_be_enabled()
    book, = load_journal(root)[0].securities
    assert not book.active and book.position_id == 'stock-c'
    assert not page.get_by_test_id('stException').count()


def test_confirmed_holding_chart_and_correction_after_reload(ux_page):
    from datetime import date, timedelta
    from portfolio_app.performance.history_observations import Observation, ObservationStore, save_observations
    from portfolio_app.portfolio.positions import read_snapshot, save_position
    from test_trade_commands import state

    page, directory = ux_page
    path = directory/'holdings.csv'
    start = date.today()-timedelta(days=7)
    save_position(path, dict(name='Invented closing balance', shares='50', acquisition_price='150',
                             acquisition_currency='EUR', holdings_confirmed_on=start.isoformat()),
                  expected_revision=read_snapshot(path).revision)
    key = read_snapshot(path).holdings.iloc[-1].position_id
    save_observations(directory, ObservationStore(tuple(
        Observation(f'price-{i}', 'price', key, (start+timedelta(days=i)).isoformat(), 180+i, 'EUR')
        for i in range(8))), None)
    page.reload()
    page.locator('.js-plotly-plot').first.wait_for()
    select_tab(page, 'Positions')
    runs = page.streamlit_reruns
    runs.click(page, page.locator(f'tr[data-position-id="{key}"]'))
    dialog = page.get_by_role('dialog')
    playwright.expect(dialog.get_by_role('radio', name='Holdings', exact=True)).to_have_attribute('aria-checked', 'true')
    dialog.locator('.js-plotly-plot').first.wait_for()
    runs.click(page, dialog.get_by_text('Transactions', exact=True))
    table = dialog.get_by_role('table', name='Transactions', exact=True)
    playwright.expect(table.get_by_text('Opening position', exact=True)).to_be_visible()
    runs.click(page, table.get_by_role('button', name=re.compile('^Edit ')))
    runs.commit_text(page, dialog.get_by_role('textbox', name='Total quantity', exact=True), '55')
    runs.click(page, dialog.get_by_role('button', name='Review correction', exact=True))
    assert state(directory)[0].iloc[-1].shares == 50
    runs.click(page, dialog.get_by_role('button', name='Apply correction', exact=True))
    playwright.expect(table.get_by_text('55', exact=True)).to_be_visible()
    assert state(directory)[0].iloc[-1].shares == 55
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)


def test_review_dated_legacy_and_cancel_bulk_replacement(ux_page):
    from portfolio_app.ledger.account_journal import load_journal
    page, directory = ux_page
    path = directory/'holdings.csv'
    rows = path.read_text().splitlines()
    rows[0] += ',holdings_confirmed_on'
    rows[1] += ',2024-01-02'
    rows[2:] = [r+',' for r in rows[2:]]
    path.write_text('\n'.join(rows)+'\n')
    page.reload()
    page.locator('.js-plotly-plot').first.wait_for()
    select_tab(page, 'Positions')
    page.get_by_role('button', name='More actions', exact=True).click()
    page.get_by_role('menuitem', name='Update balances', exact=True).click()
    page.get_by_text('Review dated holdings', exact=True).click()
    settle(page)
    apply = page.get_by_role('button', name='Apply selected openings')
    playwright.expect(apply).to_be_disabled()
    assert load_journal(directory)[1] is None
    page.get_by_text(re.compile('Invented Global.*2024-01-02')).first.click()
    playwright.expect(apply).to_be_enabled()
    page.streamlit_reruns.click(page, apply)
    original = load_journal(directory)
    book, = original[0].securities
    assert book.position_id == 'fund-a' and book.records[0].quantity == 2
    playwright.expect(page.get_by_text('Review dated holdings', exact=True)).to_have_count(0)
    page.get_by_text('Confirm all displayed balances as of today').click()
    page.get_by_role('button', name='Preview changes').click()
    dialog = page.get_by_role('dialog')
    playwright.expect(dialog.get_by_role('button', name='Save replacement balances')).to_be_visible()
    dialog.get_by_role('button', name='Discard changes').click()
    playwright.expect(dialog).to_have_count(0)
    assert load_journal(directory) == original
    playwright.expect(page.get_by_test_id('stException')).to_have_count(0)
