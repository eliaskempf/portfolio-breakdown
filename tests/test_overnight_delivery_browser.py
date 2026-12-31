"""Browser study using invented publications and the ordinary market readers."""
import csv
from datetime import date, timedelta
import json

import pytest

playwright = pytest.importorskip('playwright.sync_api')

from browser_support import select_tab, settle
from portfolio_app.interface.shared.money import format_money
from portfolio_app.localization import catalog, save_choice
from portfolio_app.market.target_calendar import ESTR_START, target_day
from portfolio_app.studies.study_market import BENCHMARKS
from test_agent_data_hub import document
from test_futures_freshness_browser import futures_page  # noqa: F401
from test_generalized_studies_ui import config, load_study_settings, save_study_settings
from test_official_feeds import ofr
from test_ofr import published_through


# One primary failure and one full, alternative response. No risk of fetching
# a real archive. Test the actual readers, application, storage and CSV downloads.
DELIVERY = """
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit
from portfolio_app.market import feeds, rate_feeds
from portfolio_app.market.acquisition import Capability, Failure, Unavailable

now = datetime(2026, 1, 8, 21, tzinfo=timezone.utc)
registry = feeds.public_feeds()
registry.gateway.now = lambda: now
choices = {
    'EUR': (feeds.ECB_ESTR, feeds.ADH_EUR),
    'GBP': (feeds.BOE_CSV, feeds.BOE_XML),
    'USD': (feeds.NY_FED, feeds.OFR),
}
for currency, pair in choices.items():
    registry.policies[Capability.BENCHMARK, currency] = feeds.Policy(pair)

def fetch(url, *, hosts, redirects, **kw):
    assert not redirects
    link = urlsplit(url)
    assert link.scheme == 'https' and hosts == {link.hostname}
    with (root/'deliveries').open('a') as log:
        log.write(link.hostname + '\\n')
    fields = parse_qs(link.query)
    if link.hostname in {'markets.newyorkfed.org', 'data-api.ecb.europa.eu'} or 'csv.x' in fields:
        raise Unavailable(Failure.MISSING)
    if link.hostname == 'api.agentdatahub.de':
        kw['inspect_headers']({'X-Credit-Cost': '1', 'X-Free-Tier-Remaining': '1998'})
    elif link.hostname == 'data.financialresearch.gov':
        assert fields['mnemonic'] == ['FNYR-SOFR-A']
    else:
        assert fields['xml.x'] == ['yes'] and fields['SeriesCodes'] == ['IUDSOIA']
    return (root/'alternate').read_bytes()

rate_feeds.get_bytes = fetch
"""


def _publication(currency, days):
    final = date(2026, 1, 7)
    if currency == 'GBP':
        records = ''.join(f'<obs TIME="{day}" OBS_VALUE="1.25"/>' for day in days)
        return f'<root><series SCODE="IUDSOIA">{records}</series></root>'.encode()
    if currency == 'USD':
        return ofr([(day, 1.25) for day, _ in published_through(final)])
    payload = document(1.25)
    archive = payload['data']
    rows = [dict(period=str(day), value=1.25) for n in range((final - ESTR_START).days + 1)
            if target_day(day := ESTR_START + timedelta(days=n))]
    archive.update(history=rows, latest=rows[-1])
    archive['available'].update(to=str(final), points=len(rows))
    payload['answered_with']['period'] = str(final)
    return json.dumps(payload).encode()


def _download(page, grid, tr):
    grid.scroll_into_view_if_needed()
    download = grid.get_by_role('button', name=tr('Download as CSV'), exact=True)
    with page.expect_download() as downloading:
        download.press('Enter')
    with downloading.value.path().open(encoding='utf-8-sig') as file:
        return list(csv.DictReader(file))


@pytest.fixture
def study_language(language):
    save_choice('language', language)


@pytest.mark.usefixtures('study_language')
@pytest.mark.parametrize('currency,delivery,hosts,language,width', [
    ('EUR', 'agent-data-hub-estr', ['data-api.ecb.europa.eu', 'api.agentdatahub.de'], 'en', 1440),
    ('USD', 'ofr', ['markets.newyorkfed.org', 'data.financialresearch.gov'], 'de', 390),
    ('GBP', 'boe-xml', ['www.bankofengland.co.uk'] * 2, 'en', 390),
])
@pytest.mark.parametrize('futures_page', [DELIVERY], ids=['transport'], indirect=True)
def test_fallback_rate_survives_reload_and_result_export(futures_page, currency, delivery, hosts, language, width):
    page, root, *_ = futures_page
    tr = catalog(language).gettext
    page.set_viewport_size(dict(width=width, height=920))
    page.evaluate('delete window.showSaveFilePicker')
    # The 30-day lookback begins on Saturday 6 December. Dec 26 is a
    # London and TARGET holiday but an effective day for the US rate.
    days = [f'2025-12-{i:02}' for i in range(8, 32) if i not in (13, 14, 20, 21, 25, 27, 28)
            and (i != 26 or currency == 'USD')] + ['2026-01-02', '2026-01-05']
    (root/'alternate').write_bytes(_publication(currency, days))
    study = config()
    next(p for p in study['pools'] if p['currency'] == currency)['bank'] = 10000.
    save_study_settings(root, 'manual:EUR', study, None)
    benchmark, convention, source = BENCHMARKS[currency]
    credit = 'Agent Data Hub' if currency == 'EUR' else delivery
    caption = f'{currency} · {benchmark} · {convention}'
    panel = page.locator('[class*="_benchmark_rates"]')
    for initial in (True, False):
        if not initial:
            page.reload()
            page.evaluate('delete window.showSaveFilePicker')
            page.locator('tr[data-position-id="investment:synthetic"]').wait_for()
            settle(page)
        select_tab(page, tr('Futures'))
        for label in ('Studies', 'Advanced studies', 'Manual contract'):
            page.get_by_role('radio', name=tr(label), exact=True).press('Space')
            settle(page)
        if initial:
            panel.get_by_role('radio', name=currency, exact=True).press('Space')
            settle(page)
            panel.get_by_role('button', name=tr('Load free bank benchmark rates')).press('Enter')
            settle(page)
        assert not page.get_by_test_id('stException').count()
        assert (root/'deliveries').read_text().splitlines() == hosts
        playwright.expect(panel.get_by_text(caption, exact=True)).to_be_visible()
        records = _download(page, panel.get_by_test_id('stDataFrame').last, tr)
        actual = [r for r in records if r['date']]
        assert [r['date'] for r in actual] == days
        assert all(float(r['bank_credit']) == .0125 for r in actual)
        assert all(source not in str(r) for r in records if not r['date'])
        for row in actual:
            text = next(v for v in row.values() if source in v and credit in v.split(' · '))
            assert tr('Alternative') in text and '2026-01-08' in text
        if initial:
            page.get_by_role('button', name=tr('Save study settings'), exact=True).press('Enter')
            settle(page)
            saved = load_study_settings(root)[0]['manual:EUR']
            evidence, = saved['other_inputs']['bank_evidence']
            proof = evidence['provenance']
            assert proof['provider'] == delivery and proof['fallback']
            assert evidence['dates'] == days and evidence['percent'] == dict.fromkeys(days, '1.25')
            rates = [row for row in saved['rate_schedule'] if row['date']]
            assert [row['date'] for row in rates] == days
            assert all(row['bank_credit'] == .0125 and row['broker_credit'] == 0. for row in rates)
    page.get_by_role('button', name=tr('Run study'), exact=True).press('Enter')
    settle(page)
    result = page.locator('[class*="_results"]').get_by_test_id('stDataFrame').first
    row, = _download(page, result, tr)
    details = row[tr('Bank rate inputs')]
    # Four accrual days on 10,000 bank cash. Broker earns zero.
    expected = 11000 + 10000 * .0125 * 4 / (365 if currency == 'GBP' else 360)
    assert row[tr('Median ending wealth')] == format_money(expected, 'EUR')
    assert credit in details.split(' · ')
    assert all(field in details for field in (benchmark, source, tr('Alternative'), '2026-01-08'))
    assert (root/'deliveries').read_text().splitlines() == hosts
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    assert not page.get_by_test_id('stException').count()
