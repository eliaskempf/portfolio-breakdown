"""CSV balance review with synthetic holdings."""
from portfolio_app.ledger.account_journal import load_journal
from portfolio_app.ledger.security_history import replay_securities
from test_import_browser import import_page
from test_csv_transaction_import_browser import upload, settle, playwright


def test_all_holdings_are_visible_before_applying_the_batch(import_page):
    page, path = import_page
    upload(page, b'reference,date,type,asset,quantity,amount,currency,estimated\n'
           b'first,2024-01-02,buy,AUR,2,10,EUR,no\nsecond,2024-01-03,buy,BRN,1,16,EUR,yes\n')
    page.get_by_role('button', name='Review against portfolio', exact=True).click()
    table = page.get_by_role('table', name='Before import → After import')
    playwright.expect(table.get_by_role('columnheader')).to_have_text(
        ['Holding', 'Quantity', 'Total cost', 'Avg. buy-in', 'Approve', *(['Before', 'After'] * 3)])
    for asset, cells in [('AUR', ['—', '2', '—', '€10.00', '—', '€5.00']),
                         ('BRN', ['—', '1', '—', '€16.00', '—', '€16.00'])]:
        row = table.get_by_role('row').filter(has_text=asset)
        playwright.expect(row.locator('td.number')).to_have_text(cells)
    status = table.get_by_text('Estimated cost', exact=True)
    playwright.expect(status).to_have_count(1)
    assert '2024-01-03' in status.get_attribute('title')
    assert table.locator('td.number').first.evaluate("el => getComputedStyle(el).textAlign") == 'right'
    playwright.expect(page.get_by_role('combobox', name='Holding to review')).to_have_count(0)
    apply = page.get_by_role('button', name='Apply reviewed holdings', exact=True)
    boxes = table.get_by_role('checkbox')
    playwright.expect(apply).to_be_disabled()
    boxes.nth(1).check(); settle(page)
    playwright.expect(apply).to_be_disabled()
    boxes.first.check(); settle(page)
    playwright.expect(apply).to_be_enabled()
    boxes.nth(1).uncheck(); settle(page)
    playwright.expect(apply).to_be_disabled()
    assert not path.exists()
    boxes.nth(1).check(); settle(page)
    apply.click(); settle(page)
    states = replay_securities(load_journal(path.parent)[0].securities).positions
    assert sorted(s.quantity for s in states.values()) == [1, 2]


def test_changing_transactions_clears_row_approvals(import_page):
    page, path = import_page
    upload(page, b'reference,date,type,asset,quantity,amount,currency\n'
           b'first,2024-01-02,buy,AUR,2,10,EUR\nrepeat,2024-01-02,buy,AUR,2,10,EUR\n'
           b'second,2024-01-03,buy,BRN,1,16,EUR\n')
    page.get_by_role('button', name='Review against portfolio', exact=True).click()
    table = page.get_by_role('table', name='Before import → After import')
    boxes = table.get_by_role('checkbox')
    playwright.expect(boxes).to_have_count(2)
    for box in boxes.all():
        box.check(); settle(page)
    apply = page.get_by_role('button', name='Apply reviewed holdings', exact=True)
    playwright.expect(apply).to_be_enabled()
    group = page.get_by_text('2 similar transactions · AUR', exact=True)
    group.click(); settle(page)
    choices = page.get_by_role('combobox', name='Keep transactions · AUR', exact=True)
    choices.press('Backspace'); settle(page)
    playwright.expect(table.locator('input:checked')).to_have_count(0)
    playwright.expect(apply).to_be_disabled()
    assert not path.exists()
