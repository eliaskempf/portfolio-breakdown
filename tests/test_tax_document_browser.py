"""Synthetic 2025 tax estimate with real FX document parsing, fallback and reuse."""
import csv
from decimal import Decimal
import json
import os
import time

import pytest

from browser_runtime import browser_session
from synthetic_view import synthetic_view
from browser_support import open_app, settle
from portfolio_app.ledger.account_journal import Journal, save_journal
from portfolio_app.ledger.security_history import SecurityBook, SecurityEvent
from portfolio_app.performance.cost_basis import fingerprint
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.taxes.tax_evidence import read_market, save_inputs

expect = pytest.importorskip('playwright.sync_api').expect


def _holdings(directory):
    directory.mkdir()
    path = directory / 'holdings.csv'
    path.write_text('id,name,ticker,isin,instrument_type,shares,acquisition_price,acquisition_currency,account\n'
                    'fund-a,Invented Alpha ETF,SYN-A,SYNTHETIC001,etf,100,100,EUR,Invented broker A\n')
    row = read_snapshot(path).holdings.to_dict('records')[0]
    opening = SecurityEvent('opening-a', 'opening', '2024-12-31', quantity=Decimal(100),
                            amount=Decimal(10000), currency='EUR')
    book = SecurityBook(row['position_id'], row['id'], fingerprint(row), records=(opening,), active_ids=(opening.id,))
    save_journal(directory, Journal(version=2, securities=(book,)), None)
    evidence = {'distribution_mode': 'Distributing', 'exemption': '.30'}
    save_inputs(directory, {'version': 1, 'funds': {'2025:SYNTHETIC001': evidence}, 'settings': {}}, None)


def _render():
    import os
    from pathlib import Path

    import pandas as pd
    import streamlit as st

    from portfolio_app.interface.views.taxes.tax_ui import render_taxes
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.market import datahub, fixings, nbb
    from portfolio_app.market.acquisition import Capability, Source
    from portfolio_app.market.contracts import Basis, DailyBars
    from portfolio_app.market.feeds import (
        BUNDESBANK_BASKET, DATAHUB_ECB, ECB_EXR, ECB_XML, FRANKFURTER_BASKET, NBB_STAT, Policy, public_feeds,
    )
    from portfolio_app.market.service import market_for
    from portfolio_app.portfolio.positions import read_snapshot

    directory = Path(__file__).parent / 'invented'
    backup = (directory / 'backup').read_text()
    routes = (ECB_EXR, NBB_STAT, DATAHUB_ECB, BUNDESBANK_BASKET, FRANKFURTER_BASKET)
    route = next(source for source in routes if source.id == backup)
    currency = 'CAD' if route in (BUNDESBANK_BASKET, FRANKFURTER_BASKET) else 'USD'
    if route == DATAHUB_ECB:
        os.environ['PORTFOLIO_DATAHUB_PERSONAL'] = '1'
    elif route == NBB_STAT:
        os.environ['PORTFOLIO_NBB_NONCOMMERCIAL'] = '1'

    def record(operation):
        with (directory / 'operations').open('a') as log:
            print(operation, file=log)

    class Listing:
        def daily(self, request):
            record(request.instrument)
            assert request.instrument == 'SYN-A' and request.basis == Basis.ACTIONS
            prices = pd.DataFrame({'Close': [125., 130., 165.], 'Dividends': [0., .625, 0.], 'Stock Splits': 0.},
                                  index=pd.to_datetime(['2025-01-02', '2025-05-01', '2025-12-30'], utc=True))
            return DailyBars(prices, currency, instrument=request.instrument, basis=request.basis)

    def get_bytes(url, *, hosts, redirects=True, **kwargs):
        if not redirects and hosts == {'www.ecb.europa.eu'} and url == (
                'https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.xml'):
            record('xml')
            # Valid opening fixing alone cannot cover all three events.
            return f'<Cube><Cube time="2025-01-02"><Cube currency="{currency}" rate="1.25"/></Cube></Cube>'.encode()
        if not redirects and hosts == {'data-api.ecb.europa.eu'} and url == (
                'https://data-api.ecb.europa.eu/service/data/EXR/D..EUR.SP00.A'
                '?startPeriod=1999-01-01&format=csvdata&detail=dataonly'):
            record('ecb-exr')
            if (directory / 'incomplete').exists():
                return b'invalid'
            # May 1 is a TARGET holiday. Use April 30, never May 2.
            return (b'KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE\n'
                    b'EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2025-01-02,1.25\n'
                    b'EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2025-04-30,1.25\n'
                    b'EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2025-05-02,2.00\n'
                    b'EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2025-12-30,1.50\n')
        if (route == DATAHUB_ECB and url == datahub.URL and kwargs.get('redirect_to') == datahub.STORAGE
                or route == NBB_STAT and not redirects and hosts == {nbb.HOST}
                or route == BUNDESBANK_BASKET and not redirects and hosts == {'api.statistiken.bundesbank.de'}
                or route == FRANKFURTER_BASKET and not redirects and hosts == {'api.frankfurter.dev'}):
            record(backup)
            return b'invalid' if (directory / 'incomplete').exists() else (directory / 'publication').read_bytes()
        record('unexpected')
        raise AssertionError('Unexpected public document request')

    reader = market_for(directory)
    reader._adapters = {'invented': Listing()}
    reader._priority = {Capability.ACTIONS: (Source('invented', 'Invented exchange'),)}
    public_feeds().policies[Capability.FIXING, 'EUR'] = Policy((ECB_XML, route))
    fixings.get_bytes = get_bytes
    st.set_page_config(layout='wide')
    st.session_state.setdefault('tax_year', 2025)
    st.session_state.main_tabs = 'Taxes'
    render_taxes(directory, read_snapshot(directory / 'holdings.csv').holdings, load_journal(directory)[0])


def _invented_publication(data, backup):
    (data / 'backup').write_text(backup)
    rates = [('2025-01-02', '1.25'), ('2025-04-30', '1.25'), ('2025-05-02', '2.00'), ('2025-12-30', '1.50')]
    if backup == 'datahub-ecb':
        from test_datahub import FIRST, HEADER
        rows = [f'{day},{rate}' + ',' * 40 for day, rate in rates]
        publication = '\n'.join([HEADER, FIRST, *rows])
    elif backup == 'nbb-stat':
        from test_nbb import OBS, sample, series
        observations = ''.join(OBS.replace('2025-01-02', day).replace('1.23450', rate) for day, rate in rates)
        usd = series('USD')
        publication = sample().replace(usd, usd.replace(OBS, observations))
    elif backup == 'bundesbank-ecb-basket':
        from test_fixing_mirror_baskets import bulletin, CODES
        header = bulletin().split('2025-12-25')[0]
        rows = [day + ';' + ';'.join(rate.replace('.', ',') + '00;' if code == 'CAD' else '.;'
                                      for code in CODES) for day, rate in rates]
        publication = header + '\n'.join(rows)
    elif backup == 'frankfurter-ecb-basket':
        rows = [dict(date=day, base='EUR', quote='CAD', rate=float(rate)) for day, rate in rates]
        publication = json.dumps(rows)
    else:
        assert backup == 'ecb-exr'  # The EXR response is built in get_bytes.
        return
    (data / 'publication').write_text(publication, encoding='utf-8')


@pytest.mark.parametrize('backup, label', [
    ('ecb-exr', 'ECB EXR'), ('nbb-stat', 'National Bank of Belgium (NBB.Stat)'),
    ('datahub-ecb', 'DataHub Core'),
    ('bundesbank-ecb-basket', 'Deutsche Bundesbank'), ('frankfurter-ecb-basket', 'Frankfurter'),
])
def test_tax_fx_fallback_export_and_failed_refresh(tmp_path, backup, label):
    data = tmp_path / 'invented'
    _holdings(data)
    _invented_publication(data, backup)
    inputs = (data / 'tax-inputs.json').read_bytes()
    journal = (data / 'account-journal.json').read_bytes()
    expected = ['SYN-A', 'xml', backup]
    divisor = '1.2500' if backup == 'bundesbank-ecb-basket' else '1.25'
    currency = 'CAD' if backup.endswith('-basket') else 'USD'
    original = None
    unexpected = []
    with browser_session() as runner:
        browser = runner.chromium.launch(executable_path=os.environ.get('PORTFOLIO_TEST_CHROMIUM'),
                                         args=['--no-sandbox', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'])
        # A fresh server and context must reopen the saved observation without a second acquisition.
        for reopen in (False, True):
            with synthetic_view(tmp_path, _render) as url:
                # The current region follows the browser's number format.
                # On Windows this can differ from the requested page language.
                page = browser.new_page(viewport={'width': 1440, 'height': 950},
                                        locale='de-DE' if reopen else 'en-US')

                def guard(route):
                    if route.request.url.startswith(url + '/'):
                        return route.continue_()
                    unexpected.append(route.request.resource_type)
                    route.abort()
                page.route('**/*', guard)
                open_app(page, url)
                table = page.get_by_role('table', name='Fund tax estimates')
                # EUR 100 opening, 110 closing, and 0.50 payout for 100 shares.
                separator = page.evaluate("""() => new Intl.NumberFormat().formatToParts(1.1)
                    .find(part => part.type === 'decimal').value""")
                expect(table).to_contain_text(f'€127{separator}10', timeout=15000)
                expect(table).to_contain_text(f'€23{separator}46')
                assert (data / 'operations').read_text().splitlines() == expected
                saved = read_market(data, 2025, 'SYNTHETIC001', 'SYN-A')
                source = saved['fixing_source']
                assert (source['origin'], source['provider'], source['fallback']) == ('ECB', backup, 'incomplete observations')
                assert saved['fixings']['2025-05-01'] == {'effective': '2025-04-30', 'units_per_eur': divisor}
                if reopen:
                    assert saved == original
                    (data / 'incomplete').touch()
                    page.streamlit_reruns.click(page, page.get_by_role('button', name='Refresh', exact=True))
                    for _ in range(120):
                        failed = read_market(data, 2025, 'SYNTHETIC001', 'SYN-A')
                        if failed.get('failed_on'):
                            break
                        time.sleep(.1)
                    assert failed.get('failed_on') and failed['fixing_source'] == source
                    assert failed['fixings'] == saved['fixings']
                    assert (data / 'operations').read_text().splitlines() == expected * 2
                    expect(page.get_by_text('Loading tax evidence…')).to_have_count(0)
                    settle(page)
                else:
                    original = saved
                table.get_by_role('button', name='Review inputs for Invented Alpha · Invented broker A').click()
                dialog = page.get_by_role('dialog', name='Fund tax inputs')
                if reopen:
                    expect(dialog).to_contain_text('Market evidence unavailable. Retry or enter inputs.')
                field = page.get_by_role('textbox', name='Gross payouts per share (€)')
                expect(field).to_be_visible()
                assert Decimal(field.input_value()) == Decimal('.50')
                assert Decimal(dialog.get_by_role('textbox', name='Year-start price').input_value()) == 100
                assert Decimal(dialog.get_by_role('textbox', name='Year-end price').input_value()) == 110
                widget = dialog.get_by_test_id('stTextInput').filter(has=field)
                widget.get_by_test_id('stTooltipIcon').hover()
                evidence = '2025-05-01 · ECB reference date 2025-04-30'
                expect(page.get_by_role('tooltip')).to_contain_text(evidence)
                tooltip = page.get_by_role('tooltip')
                expect(tooltip).to_contain_text('Invented exchange')
                expect(tooltip).to_contain_text(label)
                expect(tooltip).to_contain_text('Source: ECB statistics.')
                expect(tooltip).to_contain_text(f'Divided by {divisor} {currency} per EUR')
                expect(tooltip).to_contain_text('Backup source')
                expect(tooltip).to_contain_text(source['retrieved'])
                dialog.get_by_role('button', name='Cancel').click()
                expect(dialog).to_have_count(0)
                settle(page)
                expect(page.get_by_text('Calculation and sources', exact=True)).to_be_visible()
                page.streamlit_reruns.click(page, page.get_by_text('Include sources in CSV', exact=True))
                with page.expect_download() as downloading:
                    page.get_by_text('Download fund estimates', exact=True).click()
                with downloading.value.path().open(newline='', encoding='utf-8') as exported:
                    row, = csv.DictReader(exported)
                assert Decimal(row['Vorabpauschale']) == Decimal('127.10')
                assert Decimal(row['Tax before allowance']) == Decimal('23.46')
                for column in ('Year-start price source', 'Year-end price source', 'Payout source'):
                    assert backup + ' · retrieved ' + source['retrieved'] in row[column]
                    if backup not in ('ecb-exr', 'frankfurter-ecb-basket'):
                        assert label in row[column]
                    if backup == 'datahub-ecb':
                        assert 'CC BY 4.0' in row[column] and 'Rufus Pollock' in row[column]
                    assert 'Source: ECB statistics.' in row[column] and 'Backup source' in row[column]
                    assert 'Invented exchange' in row[column]
                    assert 'ecb-xml' not in row[column]
                    if reopen:
                        assert 'Saved observation · refresh failed ' + failed['failed_on'] in row[column]
                    else:
                        assert 'refresh failed' not in row[column]
                assert evidence in row['Payout source']
                assert f'Divided by {divisor} {currency} per EUR' in row['Payout source']
                expect(page.get_by_test_id('stException')).to_have_count(0)
                page.close()
        browser.close()
    assert not unexpected
    assert (data / 'operations').read_text().splitlines() == expected * 2
    assert (data / 'tax-inputs.json').read_bytes() == inputs
    assert (data / 'account-journal.json').read_bytes() == journal
