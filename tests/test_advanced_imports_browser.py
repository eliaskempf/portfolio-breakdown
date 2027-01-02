"""Verify that old browser widgets cannot relabel a newly imported study."""
import pytest

playwright = pytest.importorskip('playwright.sync_api')

from browser_support import select_tab, settle
import test_futures_freshness_browser as preview
from test_futures_freshness_browser import futures_page  # noqa: F401
from test_generalized_studies_ui import config, load_study_settings, save_study_settings


@pytest.fixture
def synthetic_imports(monkeypatch, request):
    base = preview.preview_script
    imports = '''
import pandas as pd
from portfolio_app.analytics import risk_data
from portfolio_app.market.acquisition import Provenance
from portfolio_app.studies import study_market
dates = pd.date_range('2026-01-01', periods=3)
publisher = Provenance('synthetic', 'Invented exchange', 'adjusted', '2026-01-06T00:00:00+00:00')
class Service:
    def get(self, *args, **kwargs):
        return risk_data.AdjustedHistory(pd.Series([101., 102., 103.], index=dates), 'USD', source=publisher)
    def cash(self, *args, **kwargs):
        return risk_data.AdjustedHistory(pd.Series([.7, .8, .9], index=dates), 'EUR')
risk_data.RiskHistoryService = lambda *_: Service()
study_market.benchmark_history = lambda *_: study_market.RateHistory(
    'EUR', 'SYNTH', pd.Series([.02, .03], index=dates[:2]), 'Invented rates', 'ACT/360')
'''
    monkeypatch.setattr(preview, 'preview_script',
                        lambda root, before_render='': imports + base(root, before_render))
    # Start the preview only after installing the synthetic providers.
    return request.getfixturevalue('futures_page')


def test_price_import_replaces_old_browser_fields_and_survives_save(synthetic_imports):
    page, root, *_ = synthetic_imports
    saved = dict(config('Historical proxy reconstruction'), ticker='TEST')
    save_study_settings(root, 'manual:EUR', saved, None)
    select_tab(page, 'Futures')
    page.get_by_role('radio', name='Studies', exact=True).click()
    settle(page)
    page.get_by_role('radio', name='Advanced studies', exact=True).click()
    settle(page)
    page.get_by_role('radio', name='Manual contract', exact=True).press('Space')
    settle(page)
    source = page.get_by_role('textbox', name='Historical proxy source', exact=True)
    playwright.expect(source).to_have_value(saved['history_source'])
    page.get_by_role('button', name='Load free proxy and dated FX').click()
    playwright.expect(source).to_have_value('TEST · Invented exchange')
    settle(page)
    playwright.expect(source).to_be_disabled()
    playwright.expect(page.get_by_role('button', name='Run study')).to_be_disabled()
    playwright.expect(page.get_by_text('Historical prices must be in contract currency.', exact=False)).to_be_visible()
    playwright.expect(page.get_by_text('Cash, collateral and currency', exact=True)).to_be_visible()
    page.get_by_role('button', name='Load free bank benchmark rates').click()
    playwright.expect(page.get_by_text('EUR · SYNTH · ACT/360', exact=True)).to_be_visible()
    settle(page)
    page.get_by_role('button', name='Save study settings', exact=True).click()
    settle(page)
    persisted = load_study_settings(root)[0]['manual:EUR']
    assert persisted['history_currency'] == 'USD' and persisted['history_convention'] == 'unknown'
    assert not persisted['history_benchmark']
    assert persisted['other_inputs']['bank_evidence'][0]['dates'] == ['2026-01-01', '2026-01-02']


@pytest.mark.parametrize('currency,language,width,legacy', [
    ('GBP', 'en', 1440, False), ('GBP', 'de', 390, False), ('GBP', 'en', 390, True), ('GBP', 'de', 1440, True),
    ('USD', 'en', 1440, False), ('USD', 'de', 390, True),
])
def test_downloaded_rate_evidence_in_native_csv(request, currency, language, width, legacy):
    import csv
    from portfolio_app.localization import catalog, save_choice
    from portfolio_app.studies.study_market import BENCHMARKS

    save_choice('language', language)
    tr = catalog(language).gettext
    page, root, *_ = request.getfixturevalue('synthetic_imports')
    page.set_viewport_size(dict(width=width, height=950))
    page.evaluate('delete window.showSaveFilePicker')
    benchmark, convention, source = BENCHMARKS[currency]
    row = dict(date='2026-01-02', currency=currency, bank_credit=.02, broker_credit=0., broker_debit=0., source=source)
    evidence = dict(currency=currency, benchmark=benchmark, day_count=convention, source=source, dates=[row['date']],
                    provenance=dict(origin='Synthetic bank', provider='stub', retrieved='2026-01-06'),
                    qualification='Synthetic delay')
    saved = dict(config(), rate_schedule=[row], other_inputs={} if legacy else dict(bank_evidence=[evidence]))
    save_study_settings(root, 'manual:EUR', saved, None)
    select_tab(page, tr('Futures'))
    for option in ('Studies', 'Advanced studies'):
        page.get_by_role('radio', name=tr(option), exact=True).click()
        settle(page)
    page.get_by_role('radio', name=tr('Manual contract'), exact=True).press('Space')
    settle(page)
    playwright.expect(page.get_by_text(tr('Cash, collateral and currency'), exact=True)).to_be_visible()
    panel = page.locator('[class*="_benchmark_rates"]')
    panel.get_by_role('radio', name='EUR', exact=True).focus()
    page.keyboard.press('ArrowRight')
    settle(page)
    playwright.expect(panel.get_by_role('radio', name='USD', exact=True)).to_be_checked()
    caption = panel.get_by_role('link', name=f'{currency} · {benchmark} · {convention}', exact=True)
    playwright.expect(caption).to_be_visible()
    url = ('https://www.bankofengland.co.uk/legal' if currency == 'GBP'
           else 'https://www.newyorkfed.org/privacy/termsofuse#use_restrictions')
    playwright.expect(caption).to_have_attribute('href', url)
    if currency == 'GBP':
        playwright.expect(panel.get_by_role('link', name='OGL v3.0')).to_have_attribute(
            'href', 'https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/')
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    grid = panel.get_by_test_id('stDataFrame').last
    grid.scroll_into_view_if_needed()
    download = grid.get_by_role('button', name=tr('Download as CSV'), exact=True)
    download.focus()
    playwright.expect(grid.get_by_test_id('stElementToolbar')).to_have_css('opacity', '1')
    with page.expect_download() as downloading:
        page.keyboard.press('Enter')
    with downloading.value.path().open(encoding='utf-8-sig') as file:
        record, = csv.DictReader(file)
    details = next(value for value in record.values() if url in value)
    if legacy:
        assert tr('Source as recorded. Retrieval details unavailable.') in details
        assert 'Synthetic delay' not in details and '2026-01-06' not in details
    else:
        assert 'Synthetic delay' in details and '2026-01-06' in details
    assert source in details
    if currency == 'GBP':
        assert 'Open Government Licence' in details
        assert ('eingetragenen Marken' if language == 'de' else 'registered trade marks') in details
    else:
        assert 'DTCC Solutions LLC' in details and 'Federal Reserve Bank of New York' in details
    assert not page.get_by_test_id('stException').count()


@pytest.mark.parametrize('language,width', [('en', 1440), ('de', 390)])
def test_proxy_comparison_exports_selected_price_and_fx_only(request, language, width):
    import csv
    from portfolio_app.localization import catalog, save_choice

    save_choice('language', language)
    tr = catalog(language).gettext
    page, root, *_ = request.getfixturevalue('synthetic_imports')
    page.set_viewport_size(dict(width=width, height=900))
    page.evaluate('delete window.showSaveFilePicker')

    def source(name):
        return dict(origin='Synthetic origin', provider=name, retrieved='2026-01-04T20:00:00+00:00')

    evidence = dict(currency='EUR', reporting='EUR', ticker='SYNTH', price=source('Price data'),
                    fx={'USD': source('Dollar rate'), 'GBP': source('Unused pound')})
    saved = dict(config('Historical proxy reconstruction'), other_inputs=dict(proxy_evidence=evidence),
                 history_source='SYNTH · Synthetic origin')
    saved['pools'][1]['broker'] = 1.
    save_study_settings(root, 'manual:EUR', saved, None)
    select_tab(page, tr('Futures'))
    for option in ('Studies', 'Advanced studies', 'Manual contract'):
        page.get_by_role('radio', name=tr(option), exact=True).press('Space')
        settle(page)
    playwright.expect(page.get_by_text(tr('Dated FX for this scenario · {pairs}').format(pairs='USD/EUR'),
                                        exact=True)).to_be_visible()
    run = page.get_by_role('button', name=tr('Run study'), exact=True)
    run.press('Enter')
    settle(page)
    column = tr('Price and FX inputs')
    playwright.expect(page.get_by_text(column + ' · SYNTH', exact=True)).to_be_visible()
    panel = page.locator('[class*="_results"]')
    grid = panel.get_by_test_id('stDataFrame').first
    grid.scroll_into_view_if_needed()
    download = grid.get_by_role('button', name=tr('Download as CSV'), exact=True)
    with page.expect_download() as downloading:
        download.press('Enter')
    with downloading.value.path().open(encoding='utf-8-sig') as file:
        record, = csv.DictReader(file)
    details = record[column]
    assert all(value in details for value in ('Price data', 'Dollar rate', 'SYNTH', 'USD → EUR', '2026-01-04'))
    assert 'Unused pound' not in details
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    assert not page.get_by_test_id('stException').count()
