"""Rule dialogs in an isolated synthetic futures workspace."""
from browser_support import select_tab, settle
from portfolio_app.derivatives.strategy_policy import Band, Policy, Product, Reserve, Rule, load_policy, save_policy
from test_futures_freshness_browser import futures_page, playwright


def save_rule(page, dialog, label='Save rule'):
    # Changing the rule type replaces the form. The new fields can appear
    # while the previous form still has its own Save button.
    page.reruns.click(page, dialog.get_by_role('button', name=label, exact=True))


def select_region(page, dialog):
    picker = dialog.get_by_test_id('stMultiSelect').get_by_role('combobox')
    picker.fill('FXXP')
    page.get_by_role('option', name='FXXP · STOXX Europe 600', exact=True).click()
    playwright.expect(dialog.get_by_test_id('stMultiSelect')).to_contain_text('FXXP')
    settle(page)
    options = page.get_by_role('listbox')
    if options.is_visible():
        picker.press('Escape')
        playwright.expect(options).to_have_count(0)


def test_product_labels_and_rule_lifecycle(futures_page):
    page, root, journal, _ = futures_page
    pid = journal.investments[0].id
    products = (Product(pid, margin=500, eligible=True),
                Product('region', product='FXXP', listed=True, margin=300, multiplier=50, bucket='one'),
                Product('second', product='FMEU', listed=True, margin=300, multiplier=100, bucket='one',
                        expiry='2034-03-17'))
    reserve = Reserve(pid, (Band('2026-01-01', .2, .25),), products)
    policy = Policy((reserve,), sizing='dynamic')
    save_policy(root, policy, None)
    select_tab(page, 'Rebalance')
    select_tab(page, 'Targets')
    page.get_by_text('Futures targets', exact=True).click()
    page.get_by_text('Advanced rules', exact=True).click()
    dialog = page.get_by_role('dialog')
    add = page.get_by_role('button', name='Add rule', exact=True)
    add.focus()
    page.keyboard.press('Enter')
    dialog.wait_for()
    expect = playwright.expect
    expect(dialog.get_by_test_id('stCheckbox')).to_have_count(0)
    picker = dialog.get_by_role('combobox', name='Products', exact=True)
    picker.click()
    options = page.get_by_role('listbox')
    expect(options).to_contain_text('FMEU')
    expect(options).not_to_contain_text('Next quarterly expiry')
    expect(options).not_to_contain_text('2034-03-17')
    picker.press('Escape')
    expect(options).to_have_count(0)
    expect(dialog).not_to_contain_text('Remove rule')
    expect(dialog).not_to_contain_text('Delete rule')
    page.keyboard.press('Escape')
    expect(dialog).to_have_count(0)
    settle(page)
    assert load_policy(root)[0] == policy
    add.click()
    dialog.get_by_text('Minimum exposure share', exact=True).click()
    dialog.get_by_role('combobox', name='Primary product', exact=True).wait_for()
    save_rule(page, dialog)
    expect(dialog).to_contain_text('Select at least one other product.')
    select_region(page, dialog)
    save_rule(page, dialog)
    expect(dialog).to_have_count(0)
    settle(page)
    rule = Rule((pid, 'region'), 50, kind='share')
    assert load_policy(root)[0].rules == (rule,)
    page.get_by_text('50% of long exposure', exact=False).first.click()
    expect(dialog).to_contain_text('Edit rule')
    page.set_viewport_size({'width': 390, 'height': 820})
    dialog.get_by_text('Contract ratio', exact=True).click()
    dialog.get_by_text('Primary contracts per other long contract', exact=True).wait_for()
    save_rule(page, dialog)
    expect(dialog).to_have_count(0)
    settle(page)
    assert load_policy(root)[0].rules == (Rule((pid, 'region'), 2, kind='ratio'),)
    page.get_by_text('2 × other long contracts', exact=False).first.click()
    dialog.get_by_text('Delete rule', exact=True).click()
    expect(dialog).to_contain_text('Delete this rule from futures targets?')
    settle(page)  # The confirmation replaces a button with the same label.
    dialog.get_by_role('button', name='Delete rule', exact=True).click()
    expect(dialog).to_have_count(0)
    settle(page)
    add.wait_for()
    assert load_policy(root)[0] == policy
    page.reruns.click(page, page.get_by_role('radio', name='Contracts', exact=True))
    expect(page.get_by_text('Add eligible contract', exact=True)).to_be_visible()
    expect(page.locator('[data-testid=stException]')).to_have_count(0)


def test_german_share_rule_and_return_to_contracts(futures_page):
    from portfolio_app.localization import save_choice

    page, root, journal, _ = futures_page
    pid = journal.investments[0].id
    other = Product('other', product='FXXP', listed=True, margin=300, multiplier=50, bucket='one')
    reserve = Reserve(pid, (Band('2026-01-01', .2, .25),), (Product(pid, margin=500), other))
    save_policy(root, Policy((reserve,)), None)
    save_choice('language', 'de')
    save_choice('region', 'de-DE')
    page.reload()
    select_tab(page, 'Rebalancing')
    select_tab(page, 'Ziele')
    page.get_by_text('Futures-Ziele', exact=True).click()
    page.get_by_text('Erweiterte Regeln', exact=True).click()
    page.get_by_role('button', name='Regel hinzufügen', exact=True).click()
    dialog = page.get_by_role('dialog')
    dialog.get_by_text('Mindestanteil am Exposure', exact=True).click()
    dialog.get_by_text('Hauptprodukt', exact=True).wait_for()
    select_region(page, dialog)
    save_rule(page, dialog, 'Regel speichern')
    playwright.expect(dialog).to_have_count(0)
    settle(page)
    assert load_policy(root)[0].rules == (Rule((pid, 'other'), 50, kind='share'),)
    page.get_by_text('50 % des Long-Exposures', exact=False).first.wait_for()
    page.get_by_role('button', name='Regel hinzufügen', exact=True).click()
    dialog.get_by_text('Maximaler Handelsumfang', exact=True).click()
    turnover = dialog.get_by_role('spinbutton', name='Höchstzahl gehandelter Kontrakte', exact=True)
    turnover.wait_for()
    settle(page)  # Let the previous rule form unmount before editing and saving.
    turnover.fill('0')
    save_rule(page, dialog, 'Regel speichern')
    playwright.expect(dialog).to_have_count(0)
    settle(page)
    assert load_policy(root)[0].rules[-1] == Rule((), kind='turnover', maximum=0)
    page.get_by_text('Gehandelte Kontrakte ≤ 0', exact=True).first.wait_for()
    page.get_by_role('radio', name='Kontrakte', exact=True).click()
    playwright.expect(page.get_by_role('button', name='Kontrakt hinzufügen')).to_be_visible()
    playwright.expect(page.locator('[data-testid=stException]')).to_have_count(0)


def test_limits_on_share_contracts_and_improvement(futures_page):
    page, root, journal, _ = futures_page
    pid = journal.investments[0].id
    other = Product('other', product='FXXP', listed=True, margin=300, multiplier=50, bucket='one')
    reserve = Reserve(pid, (Band('2026-01-01', .2, .25),), (Product(pid, margin=500), other))
    save_policy(root, Policy((reserve,), sizing='dynamic'), None)
    select_tab(page, 'Rebalance')
    select_tab(page, 'Targets')
    page.get_by_text('Futures targets', exact=True).click()
    page.get_by_text('Advanced rules', exact=True).click()
    dialog = page.get_by_role('dialog')
    add = page.get_by_role('button', name='Add rule', exact=True)
    expect = playwright.expect
    page.set_viewport_size({'width': 390, 'height': 820})
    for label, field, value, summary in (
        ('Maximum exposure share', 'Maximum share (%)', '35', '35% of long exposure'),
        ('Maximum turnover', 'Maximum contracts traded', '4', 'Contracts traded ≤ 4'),
        ('Minimum improvement', 'Minimum improvement (percentage points)', '0.5', 'Leverage improvement ≥ 0.5 pp'),
    ):
        add.click()
        dialog.get_by_text(label, exact=True).click()
        amount = dialog.get_by_role('spinbutton', name=field, exact=True)
        amount.wait_for()
        settle(page)
        if label == 'Maximum exposure share':
            select_region(page, dialog)
        else:
            expect(dialog.get_by_role('combobox')).to_have_count(0)
        amount.fill(value)
        save_rule(page, dialog)
        expect(dialog).to_have_count(0)
        settle(page)
        expect(page.get_by_text(summary, exact=False).first).to_be_visible()
    rules = (Rule((pid, 'other'), kind='max_share', maximum=35), Rule((), kind='turnover', maximum=4),
             Rule((), .5, kind='improvement'))
    assert load_policy(root)[0].rules == rules
    page.get_by_text('Contracts traded ≤ 4', exact=True).first.click()
    expect(dialog.get_by_role('spinbutton', name='Maximum contracts traded')).to_have_value('4')
    dialog.get_by_text('Cancel', exact=True).click()
    expect(dialog).to_have_count(0)
    settle(page)
    assert load_policy(root)[0].rules == rules
    expect(page.locator('[data-testid=stException]')).to_have_count(0)
