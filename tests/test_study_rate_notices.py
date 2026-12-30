"""Only synthetic local references and study paths."""
from dataclasses import asdict
from datetime import date
import json

import pandas as pd
from streamlit.testing.v1 import AppTest

from portfolio_app.interface.views.studies.benchmark_notices import estr_inputs
from portfolio_app.market.acquisition import Coverage, Provenance
from portfolio_app.studies.futures_comparison import ComparisonSettings
from portfolio_app.studies.futures_funding import FundingPolicy, FundingStudy
from portfolio_app.studies.futures_funding_data import save_funding_settings
from portfolio_app.studies.futures_history_data import HISTORY_FILE
from portfolio_app.studies.futures_reference import estr_reference_for_start
from test_futures_history import synthetic_history_snapshot


def _rate_source(provider, day):
    return asdict(Provenance(provider, 'ECB', 'overnight percent', day + 'T10:00:00+00:00',
                             Coverage(currency='EUR')))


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
