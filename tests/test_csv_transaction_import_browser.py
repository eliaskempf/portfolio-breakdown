"""Browser acceptance of the common lifecycle, with invented transactions only."""
from browser_runtime import browser_session
import csv
from io import StringIO
import os
import re
import time
import pytest
from test_import_browser import import_page
from portfolio_app.ledger.account_journal import load_journal
from portfolio_app.ledger.security_history import replay_securities
from browser_support import open_app_menu, settle_layout, settle as render_settle

playwright = pytest.importorskip('playwright.sync_api')


def settle(page):
    try:
        render_settle(page)
    except AssertionError:
        assert not page.get_by_test_id('stException').count(), page.get_by_test_id('stException').all_text_contents()
        raise


def upload(page, content):
    page.get_by_role('button', name='Import', exact=True).click()
    settle(page)
    page.locator('input[type=file]').set_input_files({'name':'invented-transactions.csv', 'mimeType':'text/csv', 'buffer':content})
    settle(page)


def open_existing_import(page):
    # A reload can expose tabs before its first render finishes. Complete that
    # render before navigation, including when Positions was already selected.
    with page.expect_websocket(predicate=lambda socket: '/_stcore/stream' in socket.url):
        page.reload()
    runs = page.streamlit_reruns
    runs.wait()
    settle(page)
    positions = page.get_by_role('tab', name='Positions', exact=True)
    if positions.get_attribute('aria-selected') != 'true':
        runs.click(page, positions)
    playwright.expect(positions).to_have_attribute('aria-selected', 'true')
    imports = page.get_by_role('button', name='Import', exact=True)
    if not page.get_by_role('heading', name='Import', exact=True).is_visible():
        runs.click(page, imports)


def test_closed_new_holding_category_survives_browser_review(import_page):
    from portfolio_app.portfolio.positions import read_snapshot
    page, path = import_page
    path.parent.mkdir(exist_ok=True)
    path.with_name('allocation.yaml').write_text('version: 2\nbuckets:\n'
        '  - {id: invented-category, name: Invented category, target: 1}\n')
    page.reload(); settle(page)
    upload(page, b'reference,date,type,asset,quantity,amount,currency\n'
        b'b,2024-01-01,buy,AUR,2,20,EUR\ns,2024-01-02,sell,AUR,2,30,EUR\n')
    group = page.get_by_role('radiogroup', name='Category · AUR', exact=True)
    initial = group.get_by_role('radio', name='Unassigned', exact=True)
    category = group.get_by_role('radio', name='Invented category', exact=True)
    playwright.expect(initial).to_be_checked()
    initial.focus()
    playwright.expect(initial).to_be_focused()
    initial.press('ArrowRight'); settle(page)
    playwright.expect(category).to_be_checked()
    page.get_by_role('button', name='Review against portfolio', exact=True).click(); settle(page)
    page.get_by_role('button', name='Edit selection', exact=True).click(); settle(page)
    playwright.expect(category).to_be_checked()
    page.get_by_role('button', name='Review against portfolio', exact=True).click(); settle(page)
    page.get_by_role('button', name='Apply import', exact=True).click(); settle(page)
    saved = read_snapshot(path).holdings.iloc[0]
    assert saved.bucket_id == 'invented-category'
    assert next(iter(replay_securities(load_journal(path.parent)[0].securities).positions.values())).quantity == 0
    assert not page.get_by_test_id('stException').count()
    lookup = page.get_by_role('combobox', name='Find a sold or empty position')
    for view in ('Holdings', 'History'):
        page.get_by_role('radio', name=view, exact=True).click(); settle(page)
        lookup.fill('Aur')
        page.get_by_role('option', name=re.compile('Aur', re.I)).wait_for()
        lookup.press('Enter'); settle(page)
        sale = page.get_by_role('table', name='Transactions').get_by_role('row').filter(has_text='Sell')
        playwright.expect(sale).to_contain_text('30.00 EUR')
        page.get_by_role('dialog').get_by_role('button', name='Close', exact=True).first.click(); settle(page)
        playwright.expect(page.get_by_role('dialog')).to_have_count(0)
        playwright.expect(lookup).to_be_visible()
    page.get_by_role('radio', name='Holdings', exact=True).click(); settle(page)
    playwright.expect(page.get_by_role('table', name='Positions').get_by_text('Aur', exact=True)).to_have_count(0)
    open_app_menu(page, 'Settings')
    page.get_by_text('Show sold positions', exact=True).click(); settle(page)
    page.get_by_role('button', name='Done', exact=True).click(); settle(page)
    open_transactions(page, 'Aur')
    playwright.expect(page.get_by_role('table', name='Transactions', exact=True)).to_be_visible()


def listing_field(page, asset):
    from portfolio_app.ingestion.transaction_csv import digest
    return page.locator(f'[class*="{digest(asset)[:12]}_listing_"][class*="_picker"]').get_by_role('button').first


def apply_reviewed_batch(page):
    table = page.get_by_role('table', name='Before import → After import')
    playwright.expect(table.locator('tbody tr')).to_have_count(2)
    playwright.expect(table.locator('thead th')).to_have_text(
        ['Holding', 'Quantity', 'Remaining cost basis', 'Average cost per unit'])
    playwright.expect(page.get_by_role('combobox', name='Holding to review')).to_have_count(0)
    playwright.expect(page.get_by_test_id('stAlert').filter(has_text='Quantity mismatch')).to_have_text(
        'Quantity mismatch · 1 of 2 holdings')
    changed = table.locator('tbody tr').filter(has_text=re.compile('orb', re.I))
    playwright.expect(changed.locator('td').first).to_have_text('4 → 5 (+1)')
    unchanged = table.locator('tbody tr').filter(has_text=re.compile('aur', re.I))
    playwright.expect(unchanged.locator('td').first).to_have_text('8')
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Apply history', exact=True))
    playwright.expect(page.get_by_role('table', name='Transactions', exact=True)).to_be_visible()


def open_transactions(page, name):
    assert not page.get_by_role('dialog').count()
    page.get_by_role('table', name='Positions', exact=True).get_by_text(name, exact=True).click(); settle(page)
    page.get_by_role('dialog').get_by_role('radio', name='Transactions', exact=True).click(); settle(page)


def open_correction(page, index):
    radio = page.get_by_role('radio', name='Use correction', exact=True, include_hidden=True).nth(index)
    if not radio.is_visible():
        page.get_by_text(re.compile('^Changed transaction ·')).nth(index).click()
    settle_layout(page)
    radio = page.get_by_role('radio', name='Use correction', exact=True, include_hidden=True).nth(index)
    playwright.expect(radio).to_be_visible()
    return radio


def test_correction_target_is_reachable_after_expansion():
    """An idle DOM can still clip a radio control during a real height animation."""
    with browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'),
                                         args=['--no-sandbox'])
        try:
            page = browser.new_page()
            page.set_default_timeout(5000)
            page.set_content('''<div data-testid="stApp" data-test-script-state="notRunning">
                <span id="decoration">Synthetic activity</span>
                <details style="box-sizing:border-box;border:1px solid">
                    <summary>Changed transaction · Invented correction</summary>
                    <div style="padding:24px"><div style="height:100px">Source comparison</div>
                    <label><input type="radio">Use correction</label></div>
                </details></div>''')
            page.evaluate('''() => {
                window.decoration = document.querySelector('#decoration').animate(
                    {opacity: [0.5, 1]}, {duration: 300, iterations: Infinity});
                const details = document.querySelector('details');
                details.querySelector('summary').onclick = event => {
                    event.preventDefault();
                    const start = details.getBoundingClientRect().height;
                    details.open = true;
                    const end = details.getBoundingClientRect().height;
                    details.style.height = `${start}px`;
                    details.style.overflow = 'hidden';
                    const animation = details.animate({height: [`${start}px`, `${end}px`]},
                        {duration: 1200, easing: 'linear'});
                    animation.onfinish = () => {
                        details.style.height = '';
                        details.style.overflow = '';
                    };
                };
            }''')
            radio = open_correction(page, 0)
            # Check target geometry, not whether a particular wait API ran.
            bounds = radio.evaluate('''element => {
                const target = element.closest('label').getBoundingClientRect();
                const clip = element.closest('details').getBoundingClientRect();
                return {top: target.top, bottom: target.bottom,
                        clipTop: clip.top, clipBottom: clip.bottom};
            }''')
            assert bounds['clipTop'] <= bounds['top'] < bounds['bottom'] <= bounds['clipBottom'], bounds
            assert page.evaluate("window.decoration.playState === 'running'")
            page.get_by_text('Use correction', exact=True).click()
            playwright.expect(radio).to_be_checked()
        finally:
            browser.close()


@pytest.mark.parametrize('import_page', ['delayed_transaction_save'], indirect=True)
def test_second_same_day_file_has_order_review_before_apply(import_page):
    page,path = import_page
    header = b'reference,date,type,asset,quantity,amount,currency\n'
    upload(page,header+b'a,2024-01-02,buy,BTC,2,20,EUR\n')
    page.get_by_role('button',name='Review against portfolio',exact=True).click(); settle(page)
    page.get_by_role('button',name='Apply import',exact=True).click()
    # Dismiss the dialog after the journal is written, before the saving script resumes.
    saved = path.parent.parent / 'transaction-saved'
    deadline = time.monotonic() + 10
    while not saved.exists():
        assert time.monotonic() < deadline, 'First transaction was not saved'
        page.wait_for_timeout(20)
    page.keyboard.press('Escape')
    playwright.expect(page.get_by_text('Reviewed transactions applied.', exact=True)).to_be_visible()
    page.streamlit_reruns.click(page, page.get_by_role('button',name='Import',exact=True))
    page.locator('input[type=file]').set_input_files({'name':'invented-second.csv','mimeType':'text/csv',
        'buffer':header+b'b,2024-01-02,sell,BTC,1,30,EUR\n'})
    settle(page)
    page.get_by_role('button',name='Review against portfolio',exact=True).click(); settle(page)
    playwright.expect(page.get_by_text('Review same-day order',exact=True)).to_be_visible()
    playwright.expect(page.get_by_role('spinbutton')).to_have_count(2)
    assert not page.get_by_role('button',name='Apply import',exact=True).count()
    page.get_by_role('button',name='Use reviewed order',exact=True).click(); settle(page)
    page.get_by_role('button',name='Apply import',exact=True).click(); settle(page)
    assert not page.get_by_test_id('stException').count()
    assert next(iter(replay_securities(load_journal(path.parent)[0].securities).positions.values())).quantity == 1


def test_excluding_all_rows_has_explicit_save_and_reopens(import_page):
    page,path = import_page
    content = (b'reference,date,type,asset,quantity,amount,currency\n'
        b'a,2024-01-02,buy,BTC,1,10,EUR\nb,2024-01-02,buy,BTC,1,10,EUR\n')
    upload(page,content)
    rows = page.get_by_role('table', name='Transactions to import').get_by_role('row')
    for index in (1, 2):
        row = rows.nth(index)
        row.get_by_role('checkbox').uncheck(); settle(page)
        row.get_by_role('button', name='Remember as duplicate').click(); settle(page)
    page.get_by_role('button',name='Review against portfolio',exact=True).click(); settle(page)
    page.get_by_role('button',name='Save exclusions',exact=True).click(); settle(page)
    assert not path.exists() and not load_journal(path.parent)[0].securities[0].active
    assert not page.get_by_test_id('stException').count()


@pytest.mark.parametrize('removal', [False, True])
@pytest.mark.parametrize('invalid_pending', [False, True])
def test_changed_sources_show_fields_and_require_individual_decisions(import_page, removal, invalid_pending):
    from dataclasses import replace
    from decimal import Decimal
    from portfolio_app.ledger.history_commands import correct_transaction, remove_transactions, save_history
    from portfolio_app.portfolio.positions import read_snapshot
    from portfolio_app.ingestion.transaction_csv import read_csv
    from portfolio_app.ledger.transaction_import_commands import save_transaction_import
    page, path = import_page
    header = 'reference,date,type,asset,quantity,amount,currency\n'
    original = read_csv(header+'a,2024-01-02,buy,AUR,10,100,EUR\nb,2024-01-03,buy,AUR,5,60,EUR\n')
    save_transaction_import(path.parent, original, {('Portfolio', 'AUR'): 'aur'},
        expected_journal_revision=None, expected_holdings_revision=None,
        additions=[dict(position_key='aur', id='aur', name='Invented Aurora', account='Portfolio')],
        selected_ids=[r.identity for r in original], starts_at_zero=True,
        accept_reconciliation=True, comparison_date='2024-01-04')
    journal, revision = load_journal(path.parent)
    candidate = correct_transaction(journal.securities[0], original[0].identity, quantity=Decimal(11))
    candidate = replace(candidate, active_ids=tuple(i for i in candidate.active_ids if i != original[0].identity)
                        + (candidate.records[-1].id,))
    if removal:
        candidate = remove_transactions(candidate, [candidate.records[-1].id])
    save_history(path.parent, candidate, expected_journal_revision=revision,
        expected_holdings_revision=read_snapshot(path).revision, activate=True, accept_balance_change=True)
    page.reload(); settle(page)
    page.get_by_role('tab', name='Positions', exact=True).click(); settle(page)
    page.get_by_role('button', name='Import', exact=True).click(); settle(page)
    incoming = header+'a,2024-01-02,buy,AUR,10,101,EUR\nb,2024-01-03,buy,AUR,5,62,EUR\n'
    pending = incoming.replace(',101,', ',unknown,' if invalid_pending else ',102,').replace(',62,', ',61,')
    page.locator('input[type=file]').set_input_files({'name': 'invented-invalid-correction.csv', 'mimeType': 'text/csv',
        'buffer': pending.encode()})
    settle(page)
    playwright.expect(page.get_by_role('button', name='Save upload for later', exact=True)).to_be_visible()
    assert not page.get_by_test_id('stException').count()
    for index in range(2):
        radio = open_correction(page, index)
        page.get_by_text('Use correction', exact=True).nth(index).click(); settle(page)
        playwright.expect(radio).to_be_checked()
    page.get_by_role('button', name='Save upload for later', exact=True).click(); settle(page)
    assert len(load_journal(path.parent)[0].transaction_imports) == 4
    page.locator('input[type=file]').set_input_files({'name': 'invented-corrections.csv', 'mimeType': 'text/csv', 'buffer': incoming.encode()})
    settle(page)
    review = page.get_by_role('button', name='Review against portfolio', exact=True)
    playwright.expect(review).to_be_disabled()
    expanders = page.get_by_text(re.compile('^Changed transaction ·'))
    playwright.expect(expanders).to_have_count(2)
    open_correction(page, 0)
    if removal:
        playwright.expect(page.get_by_text('Use correction restores your removed transaction.', exact=True)).to_be_visible()
    else:
        playwright.expect(page.get_by_text('Use correction replaces your later edit.', exact=True)).to_be_visible()
        playwright.expect(page.get_by_text('Current history', exact=True)).to_be_visible()
        playwright.expect(page.get_by_role('cell', name='11', exact=True)).to_be_visible()
    playwright.expect(page.get_by_text('Gross amount', exact=True).nth(0)).to_be_visible()
    checks = page.get_by_role('radio', name='Use correction', exact=True, include_hidden=True)
    page.get_by_text('Keep current', exact=True).nth(0).click(); settle(page)
    playwright.expect(page.get_by_role('radio', name='Keep current', exact=True).first).to_be_checked()
    playwright.expect(review).to_be_disabled()
    open_correction(page, 1)
    page.get_by_text('Use correction', exact=True).nth(1).click(); settle(page)
    playwright.expect(checks.nth(1)).to_be_checked()
    playwright.expect(review).to_be_enabled()
    review.click(); settle(page)
    playwright.expect(page.get_by_role('button', name='Apply import', exact=True)).to_be_visible()
    quantity = 5 if removal else 16
    assert replay_securities(load_journal(path.parent)[0].securities).positions['aur'].quantity == quantity
    assert not load_journal(path.parent)[0].kept_imports
    page.get_by_role('button', name='Apply import', exact=True).click()
    playwright.expect(page.get_by_text('Reviewed transactions applied.', exact=True)).to_be_visible()
    saved, _ = load_journal(path.parent)
    assert replay_securities(saved.securities).positions['aur'].quantity == quantity
    assert {r.facts['gross_amount'] for r in saved.kept_imports} == {'101'}
    assert saved.transaction_imports[-1].facts['gross_amount'] == '62'
    assert not page.get_by_test_id('stException').count()


def test_keep_current_cancel_and_reimport(import_page):
    from portfolio_app.ingestion.transaction_csv import read_csv
    from portfolio_app.ledger.transaction_import_commands import save_transaction_import
    page, path = import_page
    header = 'reference,date,type,asset,quantity,amount,currency'
    original = header + '\na,2024-01-02,buy,AUR,2,20,EUR\n'
    save_transaction_import(path.parent, read_csv(original), {},
        expected_holdings_revision=None, expected_journal_revision=None)
    # The saved source has no position. Declining a changed version must never
    # require a mapping, even when that version cannot be used as a transaction.
    open_existing_import(page)
    def send(amount):
        page.locator('input[type=file]').set_input_files({'name': 'invented-changes.csv', 'mimeType': 'text/csv',
            'buffer': original.replace(',20,', f',{amount},').encode()})
        settle(page)
    send('unknown')
    open_correction(page, 0)
    page.get_by_text('Keep current', exact=True).click(); settle(page)
    save = page.get_by_role('button', name='Save decisions', exact=True)
    playwright.expect(save).to_be_enabled()
    page.get_by_role('button', name='Discard', exact=True).click(); settle(page)
    assert not load_journal(path.parent)[0].kept_imports and not path.exists()
    send('unknown')
    open_correction(page, 0)
    keep = page.get_by_role('radio', name='Keep current', exact=True)
    playwright.expect(keep).not_to_be_checked()
    keep.focus()
    page.keyboard.press('Space'); settle(page)
    save.click(); settle(page)
    assert len(load_journal(path.parent)[0].kept_imports) == 1 and not path.exists()
    open_existing_import(page)
    send('unknown')
    playwright.expect(page.get_by_text('Kept current · 1', exact=True)).to_be_visible()
    playwright.expect(page.get_by_text(re.compile('^Changed transaction ·'))).to_have_count(0)
    send('22')
    open_correction(page, 0)
    playwright.expect(keep).not_to_be_checked()
    playwright.expect(page.get_by_role('button', name='Review against portfolio', exact=True)).to_be_disabled()


def test_saved_keep_can_be_reconsidered_after_removal_without_reupload(import_page):
    from portfolio_app.ingestion.transaction_csv import read_csv
    from portfolio_app.ledger.history_commands import remove_transactions, save_history
    from portfolio_app.portfolio.positions import read_snapshot
    from portfolio_app.ledger.transaction_import_commands import save_transaction_import
    page, path = import_page
    original = 'reference,date,type,asset,quantity,amount,currency\na,2024-01-02,buy,AUR,1,10,EUR\n'
    first = read_csv(original)[0]
    updated = read_csv(original.replace(',1,10,', ',3,30,'))[0]
    mapping = {('Portfolio', 'AUR'): 'aur'}
    save_transaction_import(path.parent, [first], mapping, expected_journal_revision=None, expected_holdings_revision=None,
        additions=[dict(position_key='aur', id='aur', name='Invented Aurora', account='Portfolio')],
        selected_ids=[first.identity], starts_at_zero=True, accept_reconciliation=True, comparison_date='2024-01-04')
    journal, stamp = load_journal(path.parent)
    snapshot = read_snapshot(path)
    save_history(path.parent, remove_transactions(journal.securities[0], [first.identity]),
                 expected_journal_revision=stamp, expected_holdings_revision=snapshot.revision,
                 activate=True, accept_balance_change=True)
    _, stamp = load_journal(path.parent)
    save_transaction_import(path.parent, [updated], {}, expected_journal_revision=stamp,
                            expected_holdings_revision=snapshot.revision, keep_ids=[updated.identity])
    before, stamp = load_journal(path.parent)
    open_existing_import(page)
    page.get_by_text('Saved imports', exact=True).click(); settle(page)
    selector = page.get_by_role('combobox', name='Reconsider kept correction', exact=True)
    selector.click()
    page.get_by_role('option', name=re.compile('AUR')).click(); settle(page)
    radio = open_correction(page, 0)
    playwright.expect(page.get_by_role('radio', name='Keep current', exact=True)).to_be_checked()
    playwright.expect(page.get_by_text('Use correction restores your removed transaction.', exact=True)).to_be_visible()
    page.get_by_text('Use correction', exact=True).click(); settle(page)
    playwright.expect(radio).to_be_checked()
    playwright.expect(page.get_by_role('button', name='Save upload for later')).to_have_count(0)
    review = page.get_by_role('button', name='Review against portfolio', exact=True)
    review.click(); settle(page)
    page.get_by_role('button', name='Edit selection', exact=True).click(); settle(page)
    assert load_journal(path.parent) == (before, stamp)
    review.click(); settle(page)
    page.get_by_role('button', name='Apply import', exact=True).click(); settle(page)
    after, _ = load_journal(path.parent)
    assert after.kept_imports == before.kept_imports and after.transaction_imports[-1].id == updated.identity
    assert replay_securities(after.securities).positions['aur'].quantity == 3
    open_existing_import(page)
    page.get_by_text('Saved imports', exact=True).click(); settle(page)
    playwright.expect(selector).to_have_count(0)
    assert not page.get_by_test_id('stException').count()


def test_simple_upload_apply_edit_and_remove_in_normal_transactions(import_page):
    page, path = import_page
    runs = page.streamlit_reruns
    content = (b'reference,date,type,asset,quantity,amount,currency,received_asset,received_quantity\n'
               b'b,2024-01-02,buy,AUR,10,100,EUR,,\n'
               b'x,2024-01-03,exchange,AUR,2,25,EUR,ORB,4\n')
    upload(page, content)
    playwright.expect(page.get_by_role('combobox', name='Show transactions for')).to_have_count(0)
    assert not path.exists()
    runs.click(page, page.get_by_role('button', name='Save upload for later', exact=True))
    assert len(load_journal(path.parent)[0].transaction_imports) == 2
    assert not path.exists()
    page.get_by_role('tab', name='Overview', exact=True).click(); settle(page)
    page.get_by_role('tab', name='Positions', exact=True).click(); settle(page)
    runs.click(page, page.get_by_role('button', name='Review against portfolio', exact=True))
    runs.click(page, page.get_by_role('button', name='Apply import', exact=True))
    open_transactions(page, 'Aur')
    table = page.get_by_role('table', name='Transactions', exact=True)
    playwright.expect(table).to_be_visible()
    journal, _ = load_journal(path.parent)
    assert sorted(s.quantity for s in replay_securities(journal.securities).positions.values()) == [4,8]
    # Both legs use the normal list. Correction is saved as evidence first.
    table.get_by_role('button', name=re.compile('Edit .*Exchange')).click(); settle(page)
    value = page.get_by_role('textbox', name='Received quantity', exact=True)
    runs.commit_text(page, value, '5')
    runs.click(page, page.get_by_role('button', name='Save changes', exact=True))
    assert sorted(s.quantity for s in replay_securities(load_journal(path.parent)[0].securities).positions.values()) == [4,8]
    runs.click(page, page.get_by_role('button', name='Review against portfolio', exact=True))
    apply_reviewed_batch(page)
    assert sorted(s.quantity for s in replay_securities(load_journal(path.parent)[0].securities).positions.values()) == [5,8]
    table = page.get_by_role('table', name='Transactions', exact=True)
    table.get_by_role('checkbox', name=re.compile('Select .*Exchange')).check()
    runs.click(page, page.get_by_role('button', name='Remove selected (1)', exact=True))
    runs.click(page, page.get_by_role('button', name='Remove transactions', exact=True))
    assert sorted(s.quantity for s in replay_securities(load_journal(path.parent)[0].securities).positions.values()) == [0,10]
    assert not page.get_by_test_id('stException').count()


def test_estimated_checkpoint_requires_explicit_reconciliation(import_page):
    from test_inventory_imports import row, estimate
    from portfolio_app.ingestion.transaction_csv import FIELDS_V2
    page, path = import_page
    stream=StringIO(); writer=csv.DictWriter(stream,fieldnames=FIELDS_V2); writer.writeheader(); writer.writerow(row('balance',**estimate()).facts)
    upload(page, stream.getvalue().encode())
    page.get_by_role('button', name='Review against portfolio', exact=True).click(); settle(page)
    apply=page.get_by_role('button', name='Apply import', exact=True)
    playwright.expect(apply).to_be_disabled()
    page.get_by_text('Accept the displayed replacement balances', exact=True).click(); settle(page)
    playwright.expect(apply).to_be_enabled()
    apply.click(); settle(page)
    assert not page.get_by_role('dialog').count()
    states=replay_securities(load_journal(path.parent)[0].securities).positions
    assert sum(s.quantity for s in states.values()) == 10
    assert next(iter(states.values())).costs[0]['quality'] == 'estimated'
    assert not page.get_by_test_id('stException').count()


def test_multi_holding_review_explains_replacement_balance_blocker(import_page):
    from test_inventory_imports import row, estimate
    from portfolio_app.ingestion.transaction_csv import FIELDS_V2
    page, path = import_page
    stream = StringIO()
    writer = csv.DictWriter(stream, fieldnames=FIELDS_V2)
    writer.writeheader()
    for asset in ('AUR', 'BTC'):
        writer.writerow(row('opening-'+asset, asset_id=asset, **estimate()).facts)
    upload(page, stream.getvalue().encode())
    page.get_by_role('button', name='Review against portfolio', exact=True).click()
    accept = page.get_by_role('button', name='Apply import', exact=True)
    playwright.expect(accept).to_be_disabled()
    playwright.expect(page.get_by_text('Confirm replacement balances', exact=True)).to_be_visible()
    page.get_by_text('Accept the displayed replacement balances', exact=True).click()
    playwright.expect(accept).to_be_enabled()
    assert not path.exists()


@pytest.mark.parametrize('width', [1440, 390])
def test_listing_popup_search_selection_dismissal_and_navigation(import_page, width):
    from portfolio_app.portfolio.positions import read_snapshot
    page, path = import_page
    page.set_viewport_size({'width': width, 'height': 1000})
    upload(page, b'reference,date,type,asset,quantity,amount,currency\nb,2024-01-02,buy,BTC,1,100,EUR\n')
    holding = page.get_by_role('radiogroup', name='Holding · BTC', exact=True)
    playwright.expect(holding.get_by_role('radio', name='New position', exact=True)).to_be_checked()
    assert not page.get_by_role('combobox', name='Destination ·', exact=False).count()
    listing = listing_field(page, 'BTC')
    playwright.expect(listing).to_contain_text('BTC-EUR · Bitcoin')
    assert not page.get_by_role('button', name='Search', exact=True).and_(page.get_by_test_id('stBaseButton-secondary')).count()
    assert not page.get_by_role('searchbox', name='Search listings', exact=True).count()
    name = page.get_by_role('textbox', name='Name · BTC', exact=True)
    choice_box, name_box = holding.bounding_box(), name.bounding_box()
    if width > 600:
        assert name_box['x'] > choice_box['x'] + choice_box['width']
        assert abs(choice_box['y'] - name_box['y']) < 5
    name.fill('Invented Bitcoin holding'); name.press('Tab'); settle(page)
    listing.click(); settle(page)
    query = page.get_by_role('searchbox', name='Search listings', exact=True)
    playwright.expect(query).to_be_focused()
    results = page.get_by_role('button', name=re.compile('^Select BTC-'))
    playwright.expect(results.first).to_have_accessible_name('Select BTC-EUR · Bitcoin · EUR · CCC')
    playwright.expect(results.first).to_be_in_viewport(ratio=1)
    playwright.expect(page.get_by_role('button', name='No price listing', exact=True)).to_be_in_viewport(ratio=1)
    page.screenshot(path=str(path.parent.parent / f'synthetic-listing-popup-{width}.png'))
    page.get_by_role('button', name='Select BTC-USD · Bitcoin · USD · CCC', exact=True).click(); settle(page)
    playwright.expect(query).not_to_be_visible()
    assert not path.exists()
    page.get_by_role('tab', name='Overview', exact=True).click(); settle(page)
    page.get_by_role('tab', name='Positions', exact=True).click(); settle(page)
    playwright.expect(listing).to_contain_text('BTC-USD · Bitcoin')
    playwright.expect(name).to_have_value('Invented Bitcoin holding')
    listing.click(); settle(page)
    query.fill('Nvidia'); query.press('Escape'); settle(page)
    playwright.expect(query).not_to_be_visible()
    playwright.expect(listing).to_contain_text('BTC-USD · Bitcoin')
    listing.click(); settle(page)
    page.get_by_role('textbox', name='Name · BTC', exact=True).click(); settle(page)
    playwright.expect(query).not_to_be_visible()
    playwright.expect(listing).to_contain_text('BTC-USD · Bitcoin')
    listing.click(); settle(page)
    query.fill('Bitcoin')
    page.get_by_role('button', name='Select BTC-EUR · Bitcoin · EUR · CCC', exact=True).wait_for()
    query.press('ArrowDown'); page.keyboard.press('Enter'); settle(page)
    playwright.expect(query).not_to_be_visible()
    playwright.expect(listing).to_contain_text('BTC-EUR · Bitcoin')
    listing.click(); settle(page)
    page.get_by_role('button', name='No price listing', exact=True).click(); settle(page)
    playwright.expect(query).not_to_be_visible()
    playwright.expect(listing).to_contain_text('No price listing')
    playwright.expect(name).to_have_value('Invented Bitcoin holding')
    listing.click(); settle(page)
    page.get_by_role('button', name='Select BTC-EUR · Bitcoin · EUR · CCC', exact=True).click(); settle(page)
    assert not path.exists()
    playwright.expect(page.get_by_role('textbox', name='Name · BTC', exact=True)).to_have_value('Invented Bitcoin holding')
    page.screenshot(path=str(path.parent.parent / 'synthetic-import-mapping.png'))
    page.get_by_role('button', name='Review against portfolio', exact=True).click(); settle(page)
    dialog = page.get_by_role('dialog', name='Review against portfolio')
    playwright.expect(dialog.get_by_role('combobox', name='Holding · BTC', exact=True)).to_have_count(0)
    playwright.expect(dialog.get_by_role('radiogroup', name='Holding · BTC', exact=True)).to_have_count(0)
    apply = dialog.get_by_role('button', name='Apply import', exact=True)
    playwright.expect(apply).to_be_visible()
    page.screenshot(path=str(path.parent.parent / 'synthetic-shared-review.png'))
    page.streamlit_reruns.click(page, apply)
    saved = read_snapshot(path).holdings
    assert saved.ticker.tolist() == ['BTC-EUR']
    assert saved.instrument_type.tolist() == ['crypto']
    assert saved.name.tolist() == ['Invented Bitcoin holding']
    assert not page.get_by_test_id('stException').count()


def test_mixed_portfolio_finds_eur_pairs_missing_from_initial_suggestions(import_page):
    page, path = import_page
    path.parent.mkdir(exist_ok=True)
    path.write_text('id,name,ticker,instrument_type,shares\n'
                    'invented-stock,Invented Company,INVENTED,equity,1\n'
                    'invented-crypto,Invented Bitcoin holding,BTC-USD,crypto,1\n')
    # Simulate broad search returning only USD; exact pair lookup returns EUR.
    script = path.parent.parent/'app.py'
    script.write_text('''
from portfolio_app.market.instruments import Instrument
import portfolio_app.interface.views.ingestion.transaction_mapping_ui as mapping_ui
def synthetic_search(query, cache_dir, demo):
    ticker = query if '-' in query else query+'-USD'
    return [Instrument(ticker, ticker, kind='CRYPTOCURRENCY')], ''
mapping_ui._fetch = synthetic_search
''' + script.read_text())
    before = path.read_bytes()
    open_existing_import(page)
    page.locator('input[type=file]').set_input_files({'name':'invented-transactions.csv', 'mimeType':'text/csv',
        'buffer': b'reference,date,type,asset,quantity,amount,currency\n'
                  b'a,2024-01-02,buy,ADA,1,10,EUR\nb,2024-01-02,buy,LTC,1,20,EUR\n'})
    settle(page)
    for asset in ('ADA', 'LTC'):
        listing = listing_field(page, asset)
        playwright.expect(listing).to_contain_text(asset+'-EUR · '+asset+'-EUR')
    assert path.read_bytes() == before
    assert not page.get_by_test_id('stException').count()


def test_existing_portfolio_opens_transaction_import_directly(import_page):
    page, path = import_page
    path.parent.mkdir(exist_ok=True)
    path.write_text('id,name,ticker,instrument_type,shares,account,quantity_unit,manual_price,manual_price_currency,manual_price_date\n'
                    'invented-btc,Bitcoin,BTC-EUR,crypto,2,Invented wallet,units,100,EUR,2024-01-01\n')
    before = path.read_bytes()
    open_existing_import(page)
    playwright.expect(page.get_by_role('radio', name='Transaction CSV', exact=True)).to_be_checked()
    playwright.expect(page.get_by_role('button', name='Download CSV template', exact=True)).to_be_visible()
    assert not page.get_by_text('empty portfolio', exact=False).count()
    assert not page.get_by_text('experimental', exact=False).count()
    page.locator('input[type=file]').set_input_files({'name':'invented-transactions.csv', 'mimeType':'text/csv',
        'buffer': b'reference,date,type,asset,quantity,amount,currency\nb,2024-01-02,buy,BTC,1,100,EUR\n'})
    settle(page)
    holding = page.get_by_role('radiogroup', name='Holding · BTC', exact=True)
    wallet = holding.get_by_role('radio', name='Bitcoin · Invented wallet', exact=True)
    new = holding.get_by_role('radio', name='New position', exact=True)
    playwright.expect(wallet).to_be_checked()
    wallet.focus(); wallet.press('Backspace'); wallet.press_sequentially('Not an editable name')
    playwright.expect(wallet).to_be_checked()
    assert not page.get_by_test_id('stException').count()
    assert path.read_bytes() == before

    full_width = holding.bounding_box()['width']
    wallet.press('ArrowLeft'); settle(page)
    playwright.expect(new).to_be_checked()
    name = page.get_by_role('textbox', name='Name · BTC', exact=True)
    playwright.expect(name).to_be_visible()
    assert holding.bounding_box()['width'] < full_width
    assert name.bounding_box()['x'] > holding.bounding_box()['x']
    assert abs(holding.bounding_box()['y'] - name.bounding_box()['y']) < 5
    name.fill('Invented separate holding'); name.press('Tab'); settle(page)
    new.press('ArrowRight'); settle(page)
    playwright.expect(wallet).to_be_checked()
    playwright.expect(name).to_have_count(0)
    assert holding.bounding_box()['width'] == full_width
    wallet.press('ArrowLeft'); settle(page)
    playwright.expect(name).to_have_value('Invented separate holding')
    new.press('ArrowRight'); settle(page)
    assert path.read_bytes() == before

    playwright.expect(page.get_by_role('radio', name='Holdings snapshot', exact=True)).to_have_count(0)
    playwright.expect(wallet).to_be_checked()
    assert path.read_bytes() == before
    page.get_by_role('button', name='Discard', exact=True).click(); settle(page)
    page.get_by_role('radio', name='Holdings snapshot', exact=True).click(); settle(page)
    playwright.expect(page.get_by_text('Holdings snapshots initialize an empty portfolio.', exact=False)).to_be_visible()
    page.get_by_role('radio', name='Transaction CSV', exact=True).click(); settle(page)
    playwright.expect(page.get_by_role('button', name='Download CSV template', exact=True)).to_be_visible()


def test_discard_exists_only_for_a_review_and_stays_in_import(import_page):
    page, path = import_page
    page.get_by_role('button', name='Import', exact=True).click(); settle(page)
    assert not page.get_by_role('button', name='Cancel transaction import', exact=True).count()
    assert not page.get_by_role('button', name='Discard', exact=True).count()
    page.locator('input[type=file]').set_input_files({'name':'invented.csv', 'mimeType':'text/csv',
        'buffer': b'reference,date,type,asset,quantity,amount,currency\nb,2024-01-02,buy,BTC,1,100,EUR\n'})
    settle(page)
    page.get_by_role('button', name='Discard', exact=True).click(); settle(page)
    playwright.expect(page.get_by_role('heading', name='Import', exact=True)).to_be_visible()
    playwright.expect(page.get_by_role('radio', name='Transaction CSV', exact=True)).to_be_checked()
    playwright.expect(page.get_by_role('button', name='Download CSV template', exact=True)).to_be_visible()
    assert not page.get_by_role('button', name='Discard', exact=True).count()
    assert not path.exists()


def test_partial_fills_share_one_optional_group_and_apply_together(import_page):
    page, path = import_page
    upload(page, b'reference,date,type,asset,quantity,amount,currency\n'
        b'b,2024-01-01,buy,AUR,6,60,EUR\n'
        b's1,2024-01-02,sell,AUR,2,30,EUR\ns2,2024-01-02,sell,AUR,2,30,EUR\ns3,2024-01-02,sell,AUR,2,30,EUR\n')
    apply = page.get_by_role('button', name='Apply import', exact=True)
    playwright.expect(apply).to_have_count(0)
    duplicate = page.get_by_text('Possible duplicate.', exact=False)
    playwright.expect(duplicate).to_have_count(3)
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Review against portfolio', exact=True))
    dialog = page.get_by_role('dialog', name='Review against portfolio')
    playwright.expect(dialog.get_by_text('Possible duplicate.', exact=False)).to_have_count(1)
    playwright.expect(dialog.get_by_role('combobox', name='Resolve match', exact=False)).to_have_count(0)
    playwright.expect(dialog.get_by_role('combobox', name='Holding · AUR', exact=True)).to_have_count(0)
    playwright.expect(dialog.get_by_role('radiogroup', name='Holding · AUR', exact=True)).to_have_count(0)
    playwright.expect(apply).to_be_enabled()
    page.screenshot(path=str(path.parent.parent / 'synthetic-partial-fills-review.png'))
    assert not path.exists()
    page.streamlit_reruns.click(page, apply)
    assert not page.get_by_role('dialog').count()
    journal, _ = load_journal(path.parent)
    assert not page.get_by_role('table', name='Positions', exact=True).get_by_text('Aur', exact=True).count()
    open_app_menu(page, 'Settings')
    page.get_by_text('Show sold positions', exact=True).click(); settle(page)
    page.get_by_role('button', name='Done', exact=True).click(); settle(page)
    open_transactions(page, 'Aur')
    assert len(journal.transaction_imports) == 4
    assert next(iter(replay_securities(journal.securities).positions.values())).quantity == 0


def test_two_cost_metrics_for_new_and_existing_holdings(import_page):
    page, path = import_page
    header = b'reference,date,type,asset,quantity,amount,currency,fee,estimated\n'
    upload(page, header + b'start,2024-01-02,buy,AUR,10,80,EUR,0,no\n')
    review = page.get_by_role('button', name='Review against portfolio', exact=True)
    apply = page.get_by_role('button', name='Apply import', exact=True)
    review.click(); settle(page)
    table = page.get_by_role('table', name='Before import → After import')
    cells = table.locator('tbody td')
    playwright.expect(cells).to_have_text(['— → 10', '— → €80.00', '— → €8.00'])
    playwright.expect(page.get_by_text('Quantity mismatch', exact=False)).to_have_count(0)
    apply.click(); settle(page)

    upload(page, header + b'b,2024-02-02,buy,AUR,3,33,EUR,2,no\n'
           b'r,2024-02-03,income,AUR,1,2.50,EUR,0,yes\n'
           b'f,2024-02-04,fee,AUR,.25,,,0,no\n'
           b's,2024-02-05,sell,AUR,2,40,EUR,0,no\n')
    review.click(); settle(page)
    playwright.expect(cells).to_have_text(
        ['10 → 11.75 (+1.75)', '€80.00 → €99.50 (+€19.50)', '€8.00 → €8.47 (+€0.47)'])
    playwright.expect(page.get_by_text('Cost basis includes an estimate. · 2024-02-03', exact=False)).to_be_visible()
    page.get_by_text('Purchased units only', exact=True).click(); settle(page)
    details = page.get_by_role('table', name='Purchased units only')
    playwright.expect(details.locator('tbody td')).to_have_text(
        ['10 → 10.75 (+0.75)', '€80.00 → €97.00 (+€17.00)', '€8.00 → €9.02 (+€1.02)'])
    warning = page.get_by_test_id('stAlert').filter(has_text='Quantity mismatch')
    playwright.expect(warning).to_have_text('Quantity mismatch · 10 → 11.75')
    assert table.bounding_box()['y'] < warning.bounding_box()['y'] < apply.bounding_box()['y']
    apply.click(); settle(page)
    journal, _ = load_journal(path.parent)
    assert len(journal.transaction_imports) == 5
    assert not page.get_by_test_id('stException').count()


def test_backfill_replaces_confirmed_close_once(import_page):
    from portfolio_app.portfolio.positions import save_position
    page, path = import_page
    save_position(path, dict(name='Invented stock', ticker='AUR', shares='10', instrument_type='equity',
                             holdings_confirmed_on='2024-01-02', account='Invented depot'), expected_revision=None)
    original, revision = load_journal(path.parent)
    saved, = original.securities[0].records
    open_existing_import(page)
    page.locator('input[type=file]').set_input_files({
        'name':'invented-transactions.csv', 'mimeType':'text/csv',
        'buffer': b'reference,date,type,asset,quantity,amount,currency,fee\nb,2024-01-02,buy,AUR,10,80,EUR,0\n'})
    settle(page)
    consent = page.get_by_text(re.compile('Replace the opening for .*2024-01-02'))
    playwright.expect(consent).to_be_visible()
    assert load_journal(path.parent)[1] == revision
    page.streamlit_reruns.click(page, consent)
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Review against portfolio', exact=True))
    playwright.expect(page.get_by_text('Saved opening excluded from reconstructed history.')).to_be_visible()
    assert load_journal(path.parent)[1] == revision
    page.streamlit_reruns.click(page, page.get_by_role('button', name='Apply import', exact=True))
    journal, _ = load_journal(path.parent)
    book, = journal.securities
    assert saved in book.records and saved.id not in book.active_ids
    assert replay_securities(journal.securities).positions[book.position_id].quantity == 10
    assert not page.get_by_test_id('stException').count()

@pytest.mark.parametrize('extended,width', [(False, 390), (True, 1440), (True, 390)])
def test_namesake_destinations_keep_the_requested_price_listing(import_page, extended, width):
    page, path = import_page
    path.parent.mkdir(exist_ok=True)
    symbols = ['XYZ', 'ABC', 'DEF', 'GHI', 'JKL'] if extended else ['XYZ', 'ABC']
    path.write_text('position_key,id,name,ticker,instrument_type,shares,account,quantity_unit,manual_price,manual_price_currency,manual_price_date\n'
                    + ''.join(f'row-{ticker},stock-{ticker},Fund,{ticker},equity,1,Desk,units,10,EUR,2024-01-01\n'
                              for ticker in symbols))
    before = path.read_bytes()
    open_existing_import(page)
    page.set_viewport_size({'width': width, 'height': 1000})
    page.locator('input[type=file]').set_input_files({'name':'invented.csv', 'mimeType':'text/csv',
        'buffer':b'reference,date,type,asset,quantity,amount,currency\nb,2024-01-02,buy,Fund,1,10,EUR\n'})
    settle(page)
    playwright.expect(page.get_by_text('Multiple holdings match', exact=True)).to_be_visible()
    if extended:
        choice = page.get_by_role('combobox', name='Holding · Fund', exact=True)
        for ticker in ['XYZ', 'ABC']:
            choice.click()
            choice.fill(ticker)
            playwright.expect(page.get_by_role('option', name=f'Fund · Desk · {ticker}', exact=True)).to_be_visible()
            choice.press('ArrowDown'); choice.press('Enter'); settle(page)
            playwright.expect(choice).to_have_value(f'Fund · Desk · {ticker}')
            playwright.expect(listing_field(page, 'Fund')).to_contain_text(ticker)
    else:
        choices = page.get_by_role('radiogroup', name='Holding · Fund', exact=True)
        first = choices.get_by_role('radio', name='Fund · Desk · XYZ', exact=True)
        first.focus(); first.press('Space'); settle(page)
        playwright.expect(first).to_be_checked()
        playwright.expect(listing_field(page, 'Fund')).to_contain_text('XYZ')
        first.press('ArrowRight'); settle(page)
        playwright.expect(choices.get_by_role('radio', name='Fund · Desk · ABC', exact=True)).to_be_checked()
        playwright.expect(listing_field(page, 'Fund')).to_contain_text('ABC')
    assert path.read_bytes() == before
    assert not page.get_by_test_id('stException').count()

def _disputed_listing_review():
    from pathlib import Path
    from dataclasses import replace
    from types import SimpleNamespace
    from unittest.mock import patch
    import streamlit as st
    from portfolio_app.interface.shared import listing_picker
    from portfolio_app.interface.shared.presentation import apply_style
    from portfolio_app.interface.views.ingestion import transaction_mapping_ui as mapping_ui
    from portfolio_app.ingestion.transaction_csv import read_csv
    from portfolio_app.ledger.account_journal import Journal
    from portfolio_app.localization import PresentationPreferences
    from portfolio_app.market.acquisition import Failure, Unavailable
    from portfolio_app.market.instruments import Instrument, InstrumentSearch
    from portfolio_app.portfolio.positions import read_snapshot

    root = Path(__file__).parent
    st.set_page_config(layout='wide')
    st.session_state.app_presentation = PresentationPreferences(language=(root / 'language').read_text())
    apply_style()

    class SyntheticDirectory:
        def __init__(self, _): self.last_error = ''
        def search(self, query):
            if not (root / 'refreshed').exists():
                return [Instrument('SYN', 'Synthetic', 'Venue', 'ETF', 'DE0005933931')]
            rows = [dict(symbol='SYN', quoteType='ETF', currency=unit) for unit in ('GBP', 'GBp')]
            with patch('yfinance.Search', return_value=SimpleNamespace(quotes=rows)):
                return InstrumentSearch(root / 'refreshed-directory').search(query)
        def details(self, item):
            if not (root / 'confirmed').exists():
                raise Unavailable(Failure.CONFLICT)
            return replace(item, currency='EUR')

    listing_picker.InstrumentSearch = mapping_ui.InstrumentSearch = SyntheticDirectory
    if st.button('Refresh synthetic directory'):
        (root / 'refreshed').touch()
        st.session_state['import_tx_listing_cache'].clear()
    rows = read_csv('reference,date,type,asset,quantity,amount,currency\nabc,2024-01-02,buy,SYN,1,100,EUR\n')
    mapping, additions, _ = mapping_ui.render_mapping(root, read_snapshot(root / 'holdings.csv'), Journal(),
                                                      rows, 'synthetic-import')
    selected = additions[0]['ticker'] if mapping and additions else 'blocked'
    st.text('Mapping ' + (selected or 'cleared'))


@pytest.mark.parametrize('language,width', [('en', 1366), ('de', 390)])
def test_disputed_listing_callback_prevents_draft_application(tmp_path, language, width):
    from browser_support import open_app
    from portfolio_app.localization import catalog
    from synthetic_view import synthetic_view

    tr = catalog(language).gettext
    (tmp_path / 'language').write_text(language)
    with synthetic_view(tmp_path, _disputed_listing_review) as url, browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'),
            args=['--no-sandbox', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'])
        page = browser.new_page(viewport={'width': width, 'height': 950})
        page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
        open_app(page, url)
        listing = listing_field(page, 'SYN')
        playwright.expect(page.get_by_text('Mapping SYN', exact=True)).to_be_visible()
        page.streamlit_reruns.click(page, listing)
        query = page.get_by_role('searchbox', name=tr('Search listings'), exact=True)
        playwright.expect(query).to_be_focused()
        select = page.get_by_role('button', name=re.compile('^' + re.escape(tr('Select')) + ' SYN'))
        query.press('ArrowDown')
        playwright.expect(select).to_be_focused()
        select.press('Enter')
        playwright.expect(page.get_by_text('Mapping blocked', exact=True)).to_be_visible()
        error = tr('The listing details conflict. Check the identifier, currency and instrument type.')
        playwright.expect(page.get_by_text(error, exact=True)).to_be_visible()
        page.streamlit_reruns.wait()
        query.press('Escape')
        page.streamlit_reruns.wait()
        playwright.expect(query).not_to_be_visible()
        playwright.expect(page.get_by_text('Mapping blocked', exact=True)).to_be_visible()
        page.streamlit_reruns.click(page, listing)
        playwright.expect(query).to_be_focused()
        playwright.expect(select).to_be_visible()
        (tmp_path / 'confirmed').touch()
        select.click()
        playwright.expect(query).not_to_be_visible()
        playwright.expect(page.get_by_text('Mapping SYN', exact=True)).to_be_visible()
        page.get_by_role('button', name='Refresh synthetic directory').click()
        playwright.expect(page.get_by_text('Mapping blocked', exact=True)).to_be_visible()
        assert not page.locator('[data-testid=stException]').count()
        assert not (tmp_path / 'holdings.csv').exists()
        browser.close()
