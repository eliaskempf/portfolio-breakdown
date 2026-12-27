"""CSV balance review with synthetic holdings."""
import re
from browser_support import select_tab
from portfolio_app.ledger.account_journal import load_journal
from portfolio_app.ledger.security_history import replay_securities
from test_import_browser import import_page
from test_csv_transaction_import_browser import upload, settle, playwright


def review(page):
    page.get_by_role('button', name='Review against portfolio', exact=True).click()
    settle(page)
    dialog = page.get_by_role('dialog', name='Review against portfolio')
    playwright.expect(dialog).to_be_visible()
    playwright.expect(dialog.get_by_role('table', name='Transactions to import')).to_have_count(0)


def edit(page):
    page.get_by_role('button', name='Edit selection', exact=True).click()
    settle(page)
    playwright.expect(page.get_by_role('table', name='Before import → After import')).to_have_count(0)


def test_partial_import_leaves_other_holdings_available_on_reupload(import_page):
    page, path = import_page
    content = (b'reference,date,type,asset,quantity,amount,currency,estimated\n'
               b'first,2024-01-02,buy,AUR,2,10,EUR,no\nsecond,2024-01-03,buy,BRN,1,16,EUR,yes\n')
    upload(page, content)
    pdf = page.get_by_role('radio', name='Statement PDFs', exact=True)
    playwright.expect(pdf).to_have_count(0)
    review(page)
    dialog = page.get_by_role('dialog', name='Review against portfolio')
    playwright.expect(dialog).to_be_visible()
    playwright.expect(dialog.get_by_role('button', name='Apply import')).to_be_enabled()
    page.keyboard.press('Escape')
    playwright.expect(dialog).to_have_count(0)
    playwright.expect(page.get_by_role('checkbox', name='Include BRN')).to_be_checked()
    review(page)
    table = page.get_by_role('table', name='Before import → After import')
    playwright.expect(table.locator('thead th')).to_have_text(['Holding', 'Quantity', 'Remaining cost basis', 'Average cost per unit'])
    playwright.expect(dialog.get_by_text('Purchased units only')).to_have_count(0)
    playwright.expect(table.locator('tbody tr')).to_have_count(2)
    for asset, values in [('AUR', ['2', '€10.00', '€5.00']), ('BRN', ['1', '€16.00', '€16.00'])]:
        row = table.locator('tbody tr').filter(has_text=asset)
        playwright.expect(row.locator('td')).to_have_text(['— → ' + value for value in values])
    original = page.viewport_size
    for width in (1280, 760, 390):
        page.set_viewport_size({'width': width, 'height': 850})
        assert table.evaluate('el => el.closest(".scroll").scrollWidth <= el.closest(".scroll").clientWidth')
    page.set_viewport_size(original)
    playwright.expect(page.get_by_text(re.compile(r'BRN.*Purchase cost includes an estimated price.*2024-01-03'))).to_be_visible()
    assert table.locator('td.number').first.evaluate("el => getComputedStyle(el).textAlign") == 'right'
    playwright.expect(page.get_by_role('combobox', name='Holding to review')).to_have_count(0)
    apply = page.get_by_role('button', name='Apply import', exact=True)
    boxes = page.get_by_role('checkbox', name=re.compile('^Include '))
    playwright.expect(dialog.get_by_role('checkbox', name=re.compile('^Include '))).to_have_count(0)
    edit(page)
    playwright.expect(boxes).to_have_count(2)
    brn = table.get_by_role('row').filter(has_text='BRN')
    page.get_by_role('checkbox', name=re.compile('^Include BRN')).uncheck(); settle(page)
    select_tab(page, 'Overview')
    select_tab(page, 'Positions')
    playwright.expect(page.get_by_role('checkbox', name=re.compile('^Include BRN'))).not_to_be_checked()
    review(page)
    playwright.expect(brn).to_have_count(0)
    playwright.expect(apply).to_be_enabled()
    edit(page)
    page.get_by_role('checkbox', name=re.compile('^Include AUR')).uncheck(); settle(page)
    review(page)
    playwright.expect(apply).to_be_disabled()
    edit(page)
    page.get_by_role('checkbox', name=re.compile('^Include AUR')).check(); settle(page)
    playwright.expect(boxes).to_have_count(2)
    assert not path.exists()
    review(page)
    apply.click(); settle(page)
    saved, _ = load_journal(path.parent)
    assert [r.facts['asset_id'] for r in saved.transaction_imports] == ['AUR']
    assert len(saved.securities) == 1
    from portfolio_app.portfolio.positions import read_snapshot
    assert len(read_snapshot(path).holdings) == 1
    upload(page, content)
    review(page)
    playwright.expect(table.locator('tbody tr')).to_have_count(1)
    playwright.expect(table.locator('tbody th').first).to_contain_text('BRN')
    page.get_by_role('button', name='Apply import', exact=True).click(); settle(page)
    states = replay_securities(load_journal(path.parent)[0].securities).positions
    assert sorted(s.quantity for s in states.values()) == [1, 2]


def test_transaction_exclusions_and_holding_selection_are_independent(import_page):
    page, path = import_page
    upload(page, b'reference,date,type,asset,quantity,amount,currency\n'
           b'first,2024-01-02,buy,AUR,2,10,EUR\nrepeat,2024-01-02,buy,AUR,2,10,EUR\n'
           b'second,2024-01-03,buy,BRN,1,16,EUR\n')
    table = page.get_by_role('table', name='Before import → After import')
    boxes = page.get_by_role('checkbox', name=re.compile('^Include '))
    playwright.expect(boxes).to_have_count(2)
    page.get_by_role('checkbox', name=re.compile('^Include BRN')).uncheck(); settle(page)
    apply = page.get_by_role('button', name='Apply import', exact=True)
    row = page.get_by_role('table', name='Transactions to import').get_by_role('row').nth(2)
    row.get_by_role('checkbox').uncheck(); settle(page)
    row.get_by_role('button', name='Remember as duplicate').click(); settle(page)
    holding = page.get_by_role('checkbox', name='Include AUR')
    holding.uncheck(); settle(page)
    holding.check(); settle(page)
    playwright.expect(row.get_by_role('checkbox')).to_be_disabled()
    playwright.expect(row.get_by_role('button', name='Undo duplicate decision')).to_be_visible()
    review(page)
    playwright.expect(table.locator('tbody th').first).to_contain_text('AUR')
    playwright.expect(table.locator('td .after').first).to_have_text('2')
    playwright.expect(apply).to_be_enabled()
    assert not path.exists()


def test_duplicate_decision_applies_to_the_linked_group(import_page):
    page, path = import_page
    upload(page, b'schema_version,source_id,event_id,timestamp_utc,event_type,account_id,asset_id,quantity,gross_amount,currency,fee_amount,group_id,sequence\n'
           b'1,Sample,a,2024-01-02T10:00:00Z,buy,Desk,AUR,1,7,EUR,0,first,1\n'
           b'1,Sample,b,2024-01-03T10:00:00Z,buy,Desk,AUR,2,12,EUR,0,first,1\n'
           b'1,Sample,c,2024-01-02T10:00:00Z,buy,Desk,AUR,1,7,EUR,0,second,2\n'
           b'1,Sample,d,2024-01-03T10:00:00Z,buy,Desk,AUR,2,12,EUR,0,second,2\n')
    table = page.get_by_role('table', name='Transactions to import', exact=True)
    linked = table.get_by_role('checkbox').nth(1)
    linked.uncheck(); settle(page)
    table.get_by_role('button', name='Remember as duplicate').click(); settle(page)
    playwright.expect(linked).to_be_disabled()
    table.get_by_role('button', name='Undo duplicate decision').click(); settle(page)
    playwright.expect(linked).not_to_be_checked()
    table.get_by_role('button', name='Remember as duplicate').click(); settle(page)
    review(page)
    page.get_by_role('button', name='Apply import', exact=True).click(); settle(page)
    journal, _ = load_journal(path.parent)
    assert len(journal.transaction_imports) == 4
    assert next(iter(replay_securities(journal.securities).positions.values())).quantity == 3


def test_unchecking_the_fee_holding_defers_the_whole_exchange(import_page):
    page, path = import_page
    upload(page, b'reference,date,type,asset,quantity,amount,currency,received_asset,received_quantity,fee,fee_asset\n'
           b'a,2024-01-02,buy,AUR,10,50,EUR,,,,\n'
           b'b,2024-01-02,buy,BRN,5,20,EUR,,,,\n'
           b'fee-inventory,2024-01-02,buy,ORB,4,8,EUR,,,,\n'
           b'x,2024-01-03,exchange,AUR,2,6,EUR,BRN,3,1,ORB\n')
    review(page)
    table = page.get_by_role('table', name='Before import → After import')
    def amount(asset):
        return table.locator('tbody tr').filter(has_text=asset).locator('td .after').first
    playwright.expect(amount('AUR')).to_have_text('8')
    playwright.expect(amount('BRN')).to_have_text('8')
    details = page.get_by_test_id('stExpander').filter(has_text='Transactions (4)')
    details.get_by_text('Transactions (4)', exact=True).click()
    playwright.expect(details.get_by_role('table')).to_have_count(6)
    playwright.expect(details.get_by_text('Exchange', exact=True)).to_have_count(2)
    playwright.expect(details.get_by_text('Fee in units', exact=True)).to_be_visible()
    playwright.expect(details.get_by_text('-1', exact=True)).to_be_visible()
    edit(page)
    page.get_by_role('checkbox', name=re.compile('^Include ORB')).uncheck(); settle(page)
    review(page)
    playwright.expect(amount('AUR')).to_have_text('10')
    playwright.expect(amount('BRN')).to_have_text('5')
    playwright.expect(amount('ORB')).to_have_count(0)
    playwright.expect(page.get_by_text('Transactions (2)', exact=True)).to_be_visible()
    playwright.expect(page.get_by_text('Transactions to import: 2', exact=True)).to_be_visible()
    page.get_by_role('button', name='Apply import', exact=True).click(); settle(page)
    journal, _ = load_journal(path.parent)
    assert [r.raw['reference'] for r in journal.transaction_imports] == ['a', 'b']
    assert sorted(s.quantity for s in replay_securities(journal.securities).positions.values()) == [5, 10]


def test_choose_transactions_defers_linked_entries_and_allows_later_import(import_page):
    page, path = import_page
    content = (b'schema_version,source_id,event_id,timestamp_utc,event_type,account_id,asset_id,quantity,gross_amount,currency,fee_amount,group_id\n'
               b'1,Sample,a,2024-01-02T10:00:00Z,buy,Desk,AUR,1,7,EUR,0,bundle\n'
               b'1,Sample,b,2024-01-03T10:00:00Z,buy,Desk,AUR,2,9,EUR,0,bundle\n'
               b'1,Sample,c,2024-01-04T10:00:00Z,buy,Desk,AUR,4,10,EUR,0,\n')
    upload(page, content)
    playwright.expect(page.get_by_text('Choose transactions', exact=True)).to_have_count(0)
    group = page.get_by_role('checkbox', name='2024-01-02', exact=False)
    playwright.expect(group).to_have_accessible_name(re.compile('2024-01-02.*2024-01-03'))
    group.uncheck(); settle(page)
    review(page)
    table = page.get_by_role('table', name='Before import → After import')
    playwright.expect(table.locator('td .after').first).to_have_text('4')
    edit(page)
    playwright.expect(group).not_to_be_checked()
    review(page)
    playwright.expect(table.locator('td .after').first).to_have_text('4')
    playwright.expect(page.get_by_role('dialog').get_by_role('checkbox')).to_have_count(0)
    page.get_by_role('button', name='Apply import', exact=True).click(); settle(page)
    assert [r.facts['event_id'] for r in load_journal(path.parent)[0].transaction_imports] == ['c']
    upload(page, content)
    review(page)
    playwright.expect(table.locator('td').first).to_have_text('4 → 7 (+3)')
    page.get_by_role('button', name='Apply import', exact=True).click(); settle(page)
    saved = load_journal(path.parent)[0]
    assert len(saved.transaction_imports) == 3
    assert next(iter(replay_securities(saved.securities).positions.values())).quantity == 7


def test_receipt_warning_is_visible_and_follows_the_selection(import_page):
    import csv
    from io import StringIO
    from portfolio_app.ingestion.transaction_csv import FIELDS_V2
    from test_inventory_imports import row

    page, path = import_page
    page.set_viewport_size({'width': 390, 'height': 850})
    receipt = row('invented-dust', 'unpaid_receipt', acquisition_cost='0.0004',
                  acquisition_currency='EUR', cost_quality='estimated', cost_source='Invented estimate')
    reward = row('invented-reward', 'reward', asset_id='BRN', valuation_amount='4.25',
                 valuation_currency='EUR', valuation_quality='estimated', valuation_source='Invented price')
    stream = StringIO()
    writer = csv.DictWriter(stream, fieldnames=FIELDS_V2)
    writer.writeheader()
    writer.writerows([receipt.facts, reward.facts])
    upload(page, stream.getvalue().encode())
    table = page.get_by_role('table', name='Transactions to import', exact=True)
    warning = page.get_by_text(re.compile(r'^AUR · 2024-04-01 · Units are counted'))
    review(page)
    playwright.expect(warning).to_be_visible()
    edit(page)
    playwright.expect(page.get_by_text('Transaction details', exact=True)).to_have_count(0)
    dust = table.get_by_role('row').filter(has_text='Received without payment')
    playwright.expect(dust).to_contain_text('< €0.01')
    playwright.expect(dust).not_to_contain_text('estimated')
    playwright.expect(table.get_by_role('row').filter(has_text='BRN')).to_contain_text('€4.25 · estimated')
    dust.get_by_role('button', name='CSV row 2').focus()
    page.keyboard.press('Enter'); settle(page)
    playwright.expect(page.get_by_text('invented-dust', exact=True)).to_be_visible()
    playwright.expect(dust.get_by_role('checkbox')).to_be_checked()
    dust.get_by_role('checkbox').focus()
    page.keyboard.press('Space'); settle(page)
    review(page)
    playwright.expect(warning).to_have_count(0)
    apply = page.get_by_role('button', name='Apply import', exact=True)
    playwright.expect(apply).to_be_enabled()
    edit(page)
    # Both clicks can reach Streamlit before either projected balance is redrawn.
    table.get_by_role('checkbox').first.evaluate('''box => {
        const [receipt, reward] = box.closest('table').querySelectorAll('input');
        receipt.click();
        reward.click();
    }''')
    boxes = table.get_by_role('checkbox')
    playwright.expect(boxes.first).to_be_checked()
    playwright.expect(boxes.last).not_to_be_checked()
    review(page)
    playwright.expect(warning).to_be_visible()
    balances = page.get_by_role('table', name='Before import → After import')
    playwright.expect(balances.get_by_role('row').filter(has_text='BRN')).to_have_count(0)
    assert not path.exists()
