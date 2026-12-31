"""Only synthetic local references and study paths."""
from dataclasses import asdict
from datetime import date
import json

import pandas as pd
from streamlit.testing.v1 import AppTest

from portfolio_app.interface.views.studies.benchmark_notices import estr_inputs
from portfolio_app.market.acquisition import Coverage, Provenance
from portfolio_app.market.feeds import ECB_ESTR
from portfolio_app.studies.futures_comparison import ComparisonSettings
from portfolio_app.studies.futures_funding import FundingPolicy, FundingStudy
from portfolio_app.studies.futures_funding_data import save_funding_settings
from portfolio_app.studies.futures_history_data import HISTORY_FILE
from portfolio_app.studies.futures_reference import REFERENCE_FILE, estr_reference_for_start
from test_futures_history import synthetic_history_snapshot


def _rate_source(provider, day):
    return asdict(Provenance(provider, 'ECB', 'overnight percent', day + 'T10:00:00+00:00',
                             Coverage(currency='EUR')))


def test_legacy_notices_only_cover_the_right_currency_publisher_and_bank_observation():
    from portfolio_app.interface.views.studies.benchmark_notices import bank_cells, notice_records
    from portfolio_app.studies.study_market import BENCHMARKS

    url = BENCHMARKS['GBP'][2]
    original = dict(currency='GBP', date='2026-01-02', source=url, bank_credit=.02)
    rows = [original, dict(original, currency='USD'), dict(original, date='2026-01-05', source='Manual'),
            dict(original, date='2026-01-06', bank_credit=None), dict(original, date=''),
            dict(original, date='2026-01-07', source=url + '.invalid')]
    notices = notice_records(rows, [])
    assert len(notices) == 1 and notices[0]['dates'] == ['2026-01-02']
    assert not {'percent', 'provenance'} & notices[0].keys()
    first, *rest = bank_cells(rows, notices)
    assert 'SONIA' in first and 'https://www.bankofengland.co.uk/legal' in first
    assert not any(rest)


def test_us_bank_rate_keeps_the_publisher_and_direct_rules_across_mirrors():
    from portfolio_app.interface.views.studies.benchmark_notices import bank_caption, bank_cells, notice_records
    from portfolio_app.studies.study_market import BENCHMARKS

    terms = 'https://www.newyorkfed.org/privacy/termsofuse#use_restrictions'
    name, convention, url = BENCHMARKS['USD']
    first, second = '2026-01-02', '2026-01-05'
    rows = [dict(currency='USD', date=day, source=url, bank_credit=.02) for day in (first, second)]
    imported = dict(currency='USD', benchmark=name, day_count=convention, source=url, dates=[first],
                    provenance=dict(origin='New York Fed', provider='ofr', retrieved='2026-01-07T21:00:00Z'))
    records = notice_records(rows, [imported])
    recorded, legacy = bank_cells(rows, records)
    for cell, item in zip((recorded, legacy), records, strict=True):
        assert 'Secured Overnight Financing Rate (SOFR) Data' in cell
        assert '© Federal Reserve Bank of New York' in cell and 'DTCC Solutions LLC' in cell
        assert terms in cell and url in cell and 'ACT/360' in cell
        assert terms in bank_caption(item) and terms in bank_caption(item, short=True)
    assert ' · ofr · ' in recorded and ' · ofr · ' not in legacy
    for field in ('source', 'day_count', 'benchmark'):
        assert terms not in bank_caption({**imported, field: 'Manual'})


def test_mixed_rate_schedule_keeps_real_evidence_only_on_corresponding_days():
    from portfolio_app.interface.views.studies.benchmark_notices import bank_caption, bank_cells, notice_records
    from portfolio_app.studies.study_market import BENCHMARKS

    name, convention, url = BENCHMARKS['GBP']
    first, second, removed = '2026-01-02', '2026-01-05', '2026-01-06'
    rows = [dict(currency='GBP', date=d, source=url, bank_credit=0.) for d in (first, second)]
    saved = dict(currency='GBP', benchmark=name, day_count=convention, source=url, dates=[second, removed],
                 provenance=dict(provider='example', origin='BoE', retrieved='2026-01-08'))
    records = notice_records(rows, [saved, saved])
    assert [r['dates'] for r in records] == [[second], [first]]
    assert saved['dates'] == [second, removed]
    legacy, actual = bank_cells(rows, records)
    assert 'example' not in legacy and 'example' in actual
    assert 'https://www.bankofengland.co.uk/legal' in bank_caption(records[1])
    assert 'https://' not in bank_caption(dict(saved, day_count='ACT/360'))
    assert 'https://' not in bank_caption(dict(saved, source='Manual'))


def test_source_follows_effective_reference_and_manual_selection(tmp_path):
    snapshot = synthetic_history_snapshot()
    snapshot['rate_provenance'] = _rate_source('stub', '2003-10-02')
    (tmp_path/HISTORY_FILE).write_text(json.dumps(snapshot))
    current = dict(estr_rate=.02, estr_reference_date='2003-10-01')
    point = estr_reference_for_start(tmp_path, current, date(2003, 9, 30))
    funding = estr_inputs(ComparisonSettings(benchmark_source='manual'), point)
    assert '2003-09-30' in funding and 'ECB · stub' in funding and '2003-10-02' in funding
    assert 'Financing source' in funding and 'Cash benchmark' not in funding
    assert not estr_inputs(ComparisonSettings(benchmark_source='manual', financing_source='manual'), point)
    assert not estr_inputs(ComparisonSettings(), None)
    assert 'Retrieval details unavailable' in estr_inputs(ComparisonSettings(), current)


def test_rate_notice_on_previous_funding_run_is_stable_across_edits(tmp_path):
    source = tmp_path/'funding-history.csv'
    series = pd.Series(100., index=pd.bdate_range('2001-01-02', periods=310), name='eur_index')
    series.rename_axis('date').to_csv(source)
    study = FundingStudy(1000., FundingPolicy(700.), (FundingPolicy(400.),), step=21)
    save_funding_settings(tmp_path, study, str(source), None)
    script = f"""
from pathlib import Path
import streamlit as st
from portfolio_app.interface.views.studies.futures_funding_ui import render_funding
from portfolio_app.studies.futures import FuturePosition
from portfolio_app.studies.futures_comparison import ComparisonSettings

position = FuturePosition(mark_price=100., entry_price=100., margin_per_contract=200.,
    maintenance_per_contract=100., quote_date='2025-01-02', contract_expiry='2025-03-21', reference_price=100.)
changed = st.checkbox('New reference')
point = dict(estr_rate=.02, estr_reference_date='2025-01-02' if changed else '2024-12-31')
settings = ComparisonSettings(historical_drift=False, financing_source='manual', savings_rate=.02)
render_funding(position, settings, dict(dated_reference=point), Path({str(tmp_path)!r}), 'synthetic',
               st.container(), stress=changed)
"""
    app = AppTest.from_string(script).run()
    next(b for b in app.button if b.label == 'Run funding study').click().run(timeout=20)
    assert not app.exception and not app.error
    summary, = app.dataframe
    assert '2024-12-31' in summary.value['ECB €STR'].iloc[0]
    app.checkbox[0].check().run(timeout=20)
    assert not app.exception and not app.error
    assert len(app.dataframe) == 2
    for ledger in app.dataframe:
        assert '2024-12-31' in ledger.value['ECB €STR'].iloc[0]
        assert not ledger.value['ECB €STR'].iloc[1:].any()


def test_historical_and_forward_exports_use_their_own_sources(tmp_path):
    snapshot = synthetic_history_snapshot()
    snapshot['rate_provenance'] = _rate_source('history', '2003-10-01')
    (tmp_path/HISTORY_FILE).write_text(json.dumps(snapshot))
    script = f"""
from pathlib import Path
import streamlit as st
from portfolio_app.interface.views.studies.futures_history_ui import render_historical
from portfolio_app.interface.views.studies.futures_comparison_ui import render_comparison
from portfolio_app.studies.futures import FuturePosition
from portfolio_app.studies.futures_comparison import ComparisonSettings

position = FuturePosition(quote_date='2003-09-30', contract_expiry='2003-12-19', reference_price=100.,
                          entry_price=100., mark_price=100., margin_per_contract=1000., maintenance_per_contract=500.)
settings = ComparisonSettings(historical_drift=False, start_date='2003-09-30')
reference = dict(estr_rate=.03, estr_reference_date='2003-09-29',
                 rate_provenance={_rate_source('snapshot', '2003-09-30')!r})
if st.checkbox('Forward'):
    provenance = dict(estimate=None, financing_label='Synthetic financing', dated_reference=reference,
                      financing_error=None, benchmark_error=None)
    render_comparison(position, settings, provenance, None)
else:
    render_historical(position, Path({str(tmp_path)!r}), 'synthetic', settings, st.container())
"""
    app = AppTest.from_string(script).run(timeout=20)
    assert not app.exception and not app.error
    legs, = app.dataframe
    assert 'ECB · history' in legs.value['ECB €STR'].iloc[0]
    assert any('Adjusted closes' in c.value and 'Retrieval details unavailable' in c.help for c in app.caption)
    app.checkbox[0].check().run(timeout=20)
    assert not app.exception and not app.error
    assert len(app.dataframe) == 2
    for table in app.dataframe:
        assert 'ECB · snapshot' in table.value['ECB €STR'].iloc[0]


def test_history_checks_corrected_input_only_where_it_affects_the_projection(tmp_path):
    history = synthetic_history_snapshot()
    history['rate_provenance'] = _rate_source(ECB_ESTR.id, '2003-10-01')
    saved = tmp_path / HISTORY_FILE
    content = json.dumps(history)
    saved.write_text(content)

    def newer(day):
        source = _rate_source(ECB_ESTR.id, '2003-10-02')
        source['basis'] = '€STR annual fraction'
        snapshot = dict(estr_rate=.03, estr_percent='3', estr_reference_date=day,
                        rate_provenance=source, fetched_at=source['retrieved'],
                        long_initial=50, short_initial=50, long_maintenance=40, short_maintenance=40)
        (tmp_path / REFERENCE_FILE).write_text(json.dumps(snapshot))

    newer('2003-09-29')
    app = AppTest.from_string(f"""
from pathlib import Path
import streamlit as st
from portfolio_app.interface.views.studies.futures_history_ui import render_historical
from portfolio_app.studies.futures import FuturePosition
from portfolio_app.studies.futures_comparison import ComparisonSettings

position = FuturePosition(quote_date='2003-09-30', contract_expiry='2003-12-19', reference_price=100.,
                          entry_price=100., mark_price=100., margin_per_contract=1000., maintenance_per_contract=500.)
settings = ComparisonSettings(benchmark_source='manual' if st.checkbox('Cash') else 'ecb',
                              financing_source='manual' if st.checkbox('Carry') else 'ecb')
render_historical(position, Path({str(tmp_path)!r}), 'synthetic', settings, st.container())
""", default_timeout=15).run()
    # Sep 29 is needed only for the financing anchor, after the last roll.
    assert not app.exception and any('conflict' in e.value for e in app.error)
    assert not app.dataframe
    app.checkbox[1].check().run()
    assert not app.exception and not app.error and app.dataframe
    # A Friday correction also invalidates a prior-rate carry into the weekend.
    newer('2003-09-12')
    app.run()
    assert not app.exception and any('conflict' in e.value for e in app.error)
    app.checkbox[0].check().run()
    assert not app.exception and not app.error and app.dataframe
    assert saved.read_text() == content
