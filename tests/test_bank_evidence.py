"""Only compatible benchmark deliveries may update a retained study."""
from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from streamlit.testing.v1 import AppTest

from portfolio_app.interface.views.studies import generalized_studies_ui as ui
from portfolio_app.market import feeds, rate_feeds
from portfolio_app.market.acquisition import Capability, Gateway
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.studies import study_market
from test_generalized_studies_ui import config

POOL = dict(broker_credit=.01, broker_debit=.055)
POINTS = {'2025-12-30': '3.01', '2025-12-31': '3.02', '2026-01-02': '3.03'}


def publication(monkeypatch, points, *, delivery='xml', start='2025-12-29', end='2026-01-05', hour=12,
                sparse=True):
    now = datetime(2026, 1, 7, hour, tzinfo=timezone.utc)
    registry = feeds.Feeds(Gateway(now=lambda: now), {
        (Capability.BENCHMARK, 'GBP'): feeds.Policy((feeds.BOE_CSV, feeds.BOE_XML))})
    if delivery == 'xml':
        body = ''.join(f'<obs TIME="{key}" OBS_VALUE="{value}"/>' for key, value in sorted(points.items()))
        responses = [b'', f'<root><series SCODE="IUDSOIA">{body}</series></root>'.encode()]
    else:
        body = ''.join(f'{key},{value}\n' for key, value in sorted(points.items()))
        responses = [('DATE,IUDSOIA\n' + body).encode()]
    monkeypatch.setattr(rate_feeds, 'get_bytes', Mock(side_effect=responses))
    monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: registry)
    with monkeypatch.context() as patch:
        if sparse:
            # Deliberately pass invalid gaps through the acquisition filter
            # to exercise the independent saved-schedule checks below.
            patch.setattr('portfolio_app.market.rate_windows.check_sonia', lambda *args: None)
        return study_market.benchmark_history('GBP', start, end)


@pytest.mark.parametrize('day', ['2026-01-01', '2026-01-02'])
def test_sonia_database_checks_before_schedule_import(monkeypatch, day):
    points = {'2025-12-30': '3.01', '2025-12-31': '3.02', day: '3.03'}
    request = dict(start='2025-12-30', end='2026-01-02', sparse=False)
    if day == '2026-01-01':
        with pytest.raises(DataError):
            publication(monkeypatch, points, **request)
        return
    observed = publication(monkeypatch, points, **request)
    rows = ui._bank_rate_rows([], observed, POOL)
    assert observed.provenance.provider == feeds.BOE_XML.id
    assert [row['date'] for row in rows] == list(points)
    assert rows[-1]['bank_credit'] == pytest.approx(.0303)


def saved(monkeypatch, points=POINTS):
    existing = publication(monkeypatch, points, delivery='csv', hour=11)
    rows = ui._bank_rate_rows([], existing, POOL)
    rows[0]['broker_debit'] = .09
    return rows, [ui._bank_evidence(existing)]


def test_rejected_import_leaves_saved_schedule_and_attribution_intact(monkeypatch, tmp_path):
    rates, evidence = saved(monkeypatch)
    scenario = dict(config(), rate_schedule=rates, other_inputs=dict(bank_evidence=evidence))
    ui.save_study_settings(tmp_path, 'manual:EUR', scenario, None)
    conflict = publication(monkeypatch, {'2025-12-30': '3.01', '2025-12-31': '7.89'})
    monkeypatch.setattr(study_market, 'benchmark_history', lambda *_: conflict)
    app = AppTest.from_string('''
from portfolio_app.interface.views.studies.generalized_studies_ui import render_generalized_studies
import streamlit as st
render_generalized_studies(st.session_state.directory)
''')
    app.session_state['directory'] = tmp_path
    app.run()
    next(s for s in app.radio if s.label == 'Optional free bank-rate benchmark currency').set_value('GBP').run()
    next(b for b in app.button if b.label == 'Load free bank benchmark rates').click().run()
    assert not app.exception and any('saved' in x.value for x in app.error)
    next(b for b in app.button if b.label == 'Save study settings').click().run()
    result = ui.load_study_settings(tmp_path)[0]['manual:EUR']
    assert result['rate_schedule'] == rates and result['other_inputs']['bank_evidence'] == evidence


@pytest.mark.parametrize('bad', [
    {'2025-12-30': '3.01', '2025-12-31': '3.02'},
    POINTS | {'2025-12-31': '3.021'},
    POINTS | {'2025-12-31': '3.02000000000000001'},
    POINTS | {'2026-01-01': '3.02'},
    POINTS | {'2025-12-29': '3.02'},
])
def test_alternate_cannot_change_exact_values_fill_gaps_or_shorten(monkeypatch, bad):
    rows, evidence = saved(monkeypatch)
    unchanged = deepcopy((rows, evidence))
    alternative = publication(monkeypatch, bad)
    with pytest.raises(DataError, match='saved'):
        ui._bank_rate_rows(rows, alternative, POOL, evidence)
    assert (rows, evidence) == unchanged


def test_only_newer_authority_can_correct_existing_values(monkeypatch):
    rows, evidence = saved(monkeypatch)
    changes = POINTS | {'2025-12-30': '3.06', '2026-01-01': '3.05'}
    for hour in (10, 12):
        revision = publication(monkeypatch, changes, delivery='csv', hour=hour)
        if hour == 10:
            with pytest.raises(DataError, match='saved'):
                ui._bank_rate_rows(rows, revision, POOL, evidence)
            continue
        corrected = ui._bank_rate_rows(rows, revision, POOL, evidence)
        assert corrected[0]['bank_credit'] == pytest.approx(.0306)
        assert corrected[0]['broker_debit'] == .09 and len(corrected) == 4


@pytest.mark.parametrize('delivery', ['csv', 'xml'])
def test_older_identical_observations_cannot_move_a_saved_schedule_backwards(monkeypatch, delivery):
    rows, evidence = saved(monkeypatch)
    original = deepcopy((rows, evidence))
    earlier = publication(monkeypatch, POINTS, delivery=delivery, hour=9)
    with pytest.raises(DataError, match='saved'):
        ui._bank_rate_rows(rows, earlier, POOL, evidence)
    intervening = publication(monkeypatch, POINTS | {'2025-12-30': '3.06'}, delivery='csv', hour=10)
    with pytest.raises(DataError, match='saved'):
        ui._bank_rate_rows(rows, intervening, POOL, evidence)
    assert (rows, evidence) == original


def test_extension_disjoint_history_and_manual_changes_keep_their_own_sources(monkeypatch):
    rows, evidence = saved(monkeypatch)
    rows[1] = dict(rows[1], source='Manual', bank_credit=.44)
    evidence, _ = ui._retain_bank_evidence(evidence, rows, rows)
    additional = publication(monkeypatch, POINTS | {'2026-01-05': '3.04'})
    updated = ui._bank_rate_rows(rows, additional, POOL, evidence)
    assert updated[1] == rows[1] and updated[-1]['bank_credit'] == pytest.approx(.0304)
    assert updated[0]['broker_debit'] == .09
    before = publication(monkeypatch, {'2025-12-15': '3.00'}, start='2025-12-15', end='2025-12-16')
    extended = ui._bank_rate_rows(updated, before, POOL, evidence)
    assert extended[:-1] == updated and extended[-1]['date'] == '2025-12-15'
    narrowed = publication(monkeypatch, {'2025-12-30': '3.01'}, end='2025-12-30')
    assert ui._bank_rate_rows(rows, narrowed, POOL, evidence) == rows


def test_legacy_and_later_overrides_keep_their_evidence_separate(monkeypatch):
    rows, evidence = saved(monkeypatch)
    edited = deepcopy(rows)
    edited[0]['bank_credit'] = .57
    records, reset = ui._retain_bank_evidence(evidence, rows, edited)
    assert reset and edited[0]['source'] == 'Manual'
    assert list(records[0]['percent']) == records[0]['dates'] == ['2025-12-31', '2026-01-02']
    alternate = publication(monkeypatch, POINTS | {'2026-01-02': '3.04'})
    with pytest.raises(DataError, match='saved'):
        ui._bank_rate_rows(edited, alternate, POOL, [])
    official = publication(monkeypatch, POINTS | {'2026-01-02': '3.04'}, delivery='csv')
    revised = ui._bank_rate_rows(edited, official, POOL, [])
    assert revised[0] == edited[0] and revised[-1]['bank_credit'] == pytest.approx(.0304)


def test_resume_cannot_add_an_interior_day_after_a_narrower_refresh(monkeypatch):
    rows, evidence = saved(monkeypatch)
    narrow = publication(monkeypatch, {'2026-01-02': '3.03'}, start='2026-01-02')
    refreshed = ui._bank_rate_rows(rows, narrow, POOL, evidence)
    kept, reset = ui._retain_bank_evidence([ui._bank_evidence(narrow), *evidence], refreshed, refreshed)
    assert not reset
    inserted = publication(monkeypatch, POINTS | {'2026-01-01': '3.95'})
    with pytest.raises(DataError, match='saved'):
        ui._bank_rate_rows(refreshed, inserted, POOL, kept)


def test_genuinely_disjoint_windows_do_not_block_the_days_in_between(monkeypatch):
    rows, evidence = saved(monkeypatch)
    earlier = publication(monkeypatch, {'2025-12-15': '3'}, start='2025-12-15', end='2025-12-16')
    updated = ui._bank_rate_rows(rows, earlier, POOL, evidence)
    records, _ = ui._retain_bank_evidence([ui._bank_evidence(earlier), *evidence], updated, updated)
    between = publication(monkeypatch, {'2025-12-22': '2.7'}, start='2025-12-17', end='2025-12-23')
    extended = ui._bank_rate_rows(updated, between, POOL, records)
    assert extended[-1]['date'] == '2025-12-22'
