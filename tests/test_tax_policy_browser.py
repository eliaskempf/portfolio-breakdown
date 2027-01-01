"""An invented user source and register observation happen to use the same URL."""
import csv
from datetime import date
import json
import os

import pytest

from browser_runtime import browser_session
from browser_support import open_app, settle
from portfolio_app.analytics.fundamentals import FundFee, save_fee_override
from portfolio_app.localization import catalog
from portfolio_app.taxes import firds
from portfolio_app.taxes.tax_evidence import load_inputs, save_inputs
from synthetic_view import synthetic_view
from tax_sample import create_tax_sample
from test_etf_discovery import invented_isin


expect = pytest.importorskip('playwright.sync_api').expect
RELEASE = date(2025, 12, 27)


def _prepare(directory):
    create_tax_sample(directory)
    alpha, beta = invented_isin(111), invented_isin(112)
    holdings = directory / 'holdings.csv'
    holdings.write_text(holdings.read_text().replace('SYNTHETIC001', alpha).replace('SYNTHETIC002', beta))
    inputs, revision = load_inputs(directory)
    for i, isin in enumerate((alpha, beta), 1):
        row = inputs['funds'].pop(f'2025:SYNTHETIC00{i}')
        row.pop('distribution_mode')
        inputs['funds']['2025:' + isin] = row
    save_inputs(directory, inputs, revision)
    save_fee_override(directory / 'fund-fees.json', 'isin:' + beta,
                      FundFee(.002, firds.archive_url(RELEASE), '2025-10-20', accumulating=True))
    cache = firds.cache_path(directory, 2025)
    cache.parent.mkdir(exist_ok=True, parents=True)
    cache.write_text(json.dumps(dict(as_of=str(RELEASE), failed_on=None,
                                     policies=dict.fromkeys((alpha, beta), 'Accumulating'))))
    files = [directory / name for name in ('tax-inputs.json', 'fund-fees.json', 'account-journal.json')]
    return {p: p.read_bytes() for p in [cache, *files]}


def _view():
    from pathlib import Path
    from unittest.mock import patch

    import streamlit as st
    from portfolio_app.interface.views.taxes import tax_ui
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.localization import PresentationPreferences
    from portfolio_app.portfolio.positions import read_snapshot
    from portfolio_app.taxes import firds

    directory = Path(__file__).parent / 'invented'
    st.set_page_config(layout='wide')
    st.session_state.app_presentation = PresentationPreferences(language=(directory.parent / 'language').read_text())
    st.session_state.setdefault('tax_year', 2025)
    st.session_state.main_tabs = 'Taxes'
    with patch.object(firds, 'request_snapshot', return_value=False), patch.object(tax_ui, 'request_market', return_value=False):
        tax_ui.render_taxes(directory, read_snapshot(directory / 'holdings.csv').holdings, load_journal(directory)[0])


@pytest.mark.parametrize('language,width', [('en', 1366), ('de', 390)])
def test_policy_credit_is_local_to_the_winning_record(tmp_path, language, width):
    (tmp_path / 'language').write_text(language)
    tr = catalog(language).gettext
    unchanged = _prepare(tmp_path / 'invented')
    with synthetic_view(tmp_path, _view) as url, browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'),
                                         args=['--no-sandbox', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'])
        page = browser.new_page(viewport={'width': width, 'height': 950})
        unexpected = []

        def local(route):
            if route.request.url.startswith(url + '/'):
                return route.continue_()
            unexpected.append(route.request.resource_type)
            route.abort()

        page.route('**/*', local)
        open_app(page, url)
        table = page.get_by_role('table', name=tr('Fund tax estimates'))
        expect(table.get_by_text(tr('Accumulating'), exact=True)).to_have_count(3, timeout=15000)
        expect(table).not_to_contain_text('Project-Id-Version')
        expect(page.get_by_role('link', name='ESMA FIRDS', exact=True)).to_have_attribute('href', firds.REGISTER)
        for fund, origin in [('Alpha', 'Derived from ESMA FIRDS classification codes'), ('Beta', 'Saved fund fee')]:
            button = tr('Review inputs for {holding}').format(holding=f'Invented {fund} · Invented broker A')
            table.get_by_role('button', name=button).press('Enter')
            dialog = page.get_by_role('dialog', name=tr('Fund tax inputs'))
            policy = dialog.get_by_test_id('stRadio').filter(has_text=tr('Distribution policy'))
            policy.get_by_test_id('stTooltipIcon').hover()
            tooltip = page.get_by_role('tooltip')
            expect(tooltip).to_contain_text(tr(origin))
            expect(tooltip.get_by_role('link')).to_have_attribute('href', firds.archive_url(RELEASE))
            if fund == 'Beta':
                expect(tooltip).not_to_contain_text('ESMA FIRDS')
            dialog.get_by_role('button', name=tr('Cancel')).press('Enter')
            expect(dialog).to_have_count(0)
            settle(page)

        def download():
            with page.expect_download() as downloading:
                page.get_by_text(tr('Download fund estimates'), exact=True).click()
            with downloading.value.path().open(newline='', encoding='utf-8-sig') as file:
                return list(csv.DictReader(file))

        compact = download()
        page.get_by_role('checkbox', name=tr('Include sources in CSV'), exact=True).press('Space')
        settle(page)
        detailed = download()
        assert len(detailed) == len(compact) == 3
        for small, row in zip(compact, detailed, strict=True):
            assert small == {k: row[k] for k in small}
            assert row['Vorabpauschale'] and row['Tax before allowance']
            policy = row['Distribution policy source']
            if 'Alpha' in row['Fund']:
                assert 'ESMA FIRDS · derived' in small['Status'] and firds.archive_url(RELEASE) in policy
            else:
                assert 'Saved fund fee' in policy and '2025-10-20' in policy
                assert 'FIRDS' not in str(row) and firds.archive_url(RELEASE) not in str(row)
        assert not unexpected
        expect(page.get_by_test_id('stException')).to_have_count(0)
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        browser.close()
    assert all(path.read_bytes() == before for path, before in unchanged.items())
