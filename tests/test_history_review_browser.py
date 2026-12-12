"""CSV balance review with synthetic holdings."""
from portfolio_app.ledger.account_journal import load_journal
from portfolio_app.ledger.security_history import replay_securities
from test_import_browser import import_page
from test_csv_transaction_import_browser import upload, settle, playwright


def test_all_holdings_are_visible_before_applying_the_batch(import_page):
    page, path = import_page
    upload(page, b'reference,date,type,asset,quantity,amount,currency\n'
           b'first,2024-01-02,buy,AUR,2,10,EUR\nsecond,2024-01-03,buy,BRN,1,16,EUR\n')
    page.get_by_role('button', name='Review against portfolio', exact=True).click()
    table = page.get_by_role('table', name='Before import → After import')
    playwright.expect(table.get_by_role('columnheader')).to_have_text(['Holding', 'Quantity', 'Total cost', 'Avg. buy-in'])
    for asset, cells in [('AUR', ['— → 2', '— → €10.00', '— → €5.00']),
                         ('BRN', ['— → 1', '— → €16.00', '— → €16.00'])]:
        playwright.expect(table.get_by_role('row').filter(has_text=asset).get_by_role('cell')).to_have_text(cells)
    playwright.expect(page.get_by_role('combobox', name='Holding to review')).to_have_count(0)
    assert not path.exists()
    page.get_by_role('button', name='Apply history', exact=True).click(); settle(page)
    states = replay_securities(load_journal(path.parent)[0].securities).positions
    assert sorted(s.quantity for s in states.values()) == [1, 2]
