"""Synthetic normal-workspace study workflows; no network or private inputs."""
from types import SimpleNamespace

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from portfolio_app.studies.generalized_studies import ScenarioContract
from portfolio_app.interface.views.studies.generalized_studies_ui import (
    MODES, _bank_rate_rows, _benchmark_period, _retain_bank_evidence, fetch_proxy_rows, load_study_settings,
    prepare_study, save_study_settings,
)
from portfolio_app.portfolio.holdings import DataError


def config(mode='Forward Monte Carlo'):
    return dict(product='SYNTHETIC', currency='EUR', multiplier=10., tick=.01,
        expiry='2026-06-18', convention='price', quantity=1, mark=100.,
        start='2026-01-01', end='2026-01-05', mode=mode,
        pools=[dict(currency=c, bank=0., broker=1000. if c == 'EUR' else 0., fx=1.,
                    bank_credit=0., broker_credit=0., broker_debit=0.) for c in ('EUR','USD','GBP')],
        collateral=[dict(currency='EUR', value=0., haircut=.2)],
        initial_margin=100., maintenance_margin=50., haircut=10., credit=0., scale_margin=False,
        policies=[dict(name='Synthetic baseline', enabled=False, target=0., trigger=0., sources='EUR,USD,GBP',
                       delay=3, conversion_cost=0., transfer_fee=0., reenter=False, reset='never')],
        fee=0., slippage=0., payments=[dict(date='',currency='EUR',amount=0.,kind='tax',pool='broker')],
        annual_return=0., volatility=0., carry=0., day_count=360, paths_count=2,
        rolls=[dict(date='2026-01-02',next_expiry='2026-09-17')] if mode == 'Rolling Monte Carlo' else [dict(date='',next_expiry='')],
        history=[dict(date=f'2026-01-0{i}',price=100.+i-1,EUR=1.,USD=1.,GBP=1.,roll_entry=None,next_expiry='') for i in range(1,4)],
        history_source='Explicitly invented index history', history_benchmark='Invented index',
        history_currency='EUR',history_convention='price',cohort_window=3,cohort_step=1,gate=False,threshold=15.)


@pytest.mark.parametrize('mode', MODES)
def test_all_modes_run_from_normal_workspace_and_save_settings_only(tmp_path, mode):
    save_study_settings(tmp_path, 'manual:EUR', config(mode), None)
    actual = tmp_path/'synthetic-real-journal.json'
    actual.write_text('{"synthetic": true}')
    before = actual.read_bytes()
    script = ('from pathlib import Path\n'
              'from portfolio_app.interface.views.studies.generalized_studies_ui import render_generalized_studies\n'
              f'render_generalized_studies(Path({str(tmp_path)!r}))')
    app = AppTest.from_string(script).run(timeout=20)
    assert not app.exception
    next(b for b in app.button if b.label == 'Run study').click().run(timeout=20)
    assert not app.exception
    assert not app.error, [x.value for x in app.error]
    assert any('Cash reconciliation error' in x.value for x in app.caption)
    next(b for b in app.button if b.label == 'Save study settings').click().run(timeout=20)
    assert not app.exception and not app.error
    assert load_study_settings(tmp_path)[0]['manual:EUR']['mode'] == mode
    assert actual.read_bytes() == before
    assert not (tmp_path/'futures-sandbox.json').exists()


def test_actual_position_is_copied_into_study_form(tmp_path):
    script = ('from portfolio_app.derivatives.derivative_types import ContractSpec\n'
              'from portfolio_app.interface.views.studies.generalized_studies_ui import render_generalized_studies\n'
              'from decimal import Decimal\n'
              "contract=ContractSpec('SYNTHETIC','2027-06-18','USD',Decimal('5'),Decimal('.1'))\n"
              "render_generalized_studies(positions=[dict(id='synthetic-position',name='Invented future',contract=contract,quantity=-2,last_price=Decimal('300'))])")
    app = AppTest.from_string(script).run()
    next(s for s in app.radio if s.label == 'Study position').set_value('synthetic-position').run()
    assert not app.exception
    assert next(n for n in app.number_input if n.label == 'Signed scenario contracts').value == -2
    assert next(n for n in app.number_input if n.label == 'Opening price in points').value == 300.


def test_fractional_contract_and_delay_inputs_are_rejected():
    c = ScenarioContract('SYNTHETIC', 'EUR', 10., '2026-06-18')
    data = config()
    data['quantity'] = 1.5
    with pytest.raises(DataError, match='whole'):
        prepare_study(data, c, 'EUR')
    data = config()
    data['policies'][0].update(enabled=True, delay=1.5)
    with pytest.raises(DataError, match='whole'):
        prepare_study(data, c, 'EUR')


def test_known_product_refuses_wrong_proxy_index_identity():
    c = ScenarioContract('FESX', 'EUR', 10., '2026-06-18', return_convention='price')
    with pytest.raises(DataError, match='benchmark'):
        prepare_study(config('Historical proxy reconstruction'), c, 'EUR')


def test_free_history_uses_exact_fx_and_does_not_guess_proxy_identity():
    dates = pd.date_range('2026-01-01', periods=3)
    class Service:
        def get(self, *args, **kwargs):
            return SimpleNamespace(prices=pd.Series([100.,101.,102.],index=dates),currency='USD',status='fresh')
        def cash(self, source, target, *args, **kwargs):
            return SimpleNamespace(prices=pd.Series([.8,.81,.82],index=dates),currency=target,status='fresh')
    rows, provenance = fetch_proxy_rows('SYNTHETIC', 3, 'EUR', service=Service())
    assert rows[1]['price'] == 101.
    assert rows[1]['USD'] == .81
    assert provenance == {'ticker': 'SYNTHETIC', 'currency': 'USD', 'reporting': 'EUR',
                          'price': None, 'fx': {'USD': None}}
    assert rows[0]['GBP'] is None
    class Missing(Service):
        def cash(self, *args, **kwargs):
            return SimpleNamespace(prices=pd.Series([.8,.82],index=dates[[0,2]]),currency='EUR',status='fresh')
    with pytest.raises(DataError, match='align'):
        fetch_proxy_rows('SYNTHETIC', 3, 'EUR', service=Missing())


def test_old_results_disappear_when_inputs_change(tmp_path):
    save_study_settings(tmp_path, 'manual:EUR', config(), None)
    script = ('from pathlib import Path\nfrom portfolio_app.interface.views.studies.generalized_studies_ui import render_generalized_studies\n'
              f'render_generalized_studies(Path({str(tmp_path)!r}))')
    app = AppTest.from_string(script).run()
    next(b for b in app.button if b.label == 'Run study').click().run()
    next(n for n in app.number_input if n.label == 'Opening price in points').set_value(110.).run()
    assert any('Inputs changed' in i.value for i in app.info)
    assert not any('Cash reconciliation error' in c.value for c in app.caption)


def test_imported_proxy_keeps_native_currency_and_provenance_until_edit(tmp_path, monkeypatch):
    from portfolio_app.analytics import risk_data
    from portfolio_app.market.acquisition import Provenance

    price = Provenance('synthetic', 'Invented exchange', 'adjusted', '2026-01-05T00:00:00+00:00')
    fx = Provenance('synthetic-fx', 'Invented FX', 'fx', '2026-01-06T00:00:00+00:00')
    dates = pd.date_range('2026-01-01', periods=3)

    class Service:
        def get(self, *args, **kwargs):
            return risk_data.AdjustedHistory(pd.Series([101., 102., 103.], index=dates), 'USD', source=price)

        def cash(self, *args, **kwargs):
            return risk_data.AdjustedHistory(pd.Series([.7, .8, .9], index=dates), 'EUR', source=fx)

    monkeypatch.setattr(risk_data, 'RiskHistoryService', lambda *_: Service())
    save_study_settings(tmp_path, 'manual:EUR', dict(config('Historical proxy reconstruction'), ticker='TEST'), None)
    script = ('from pathlib import Path\n'
              'from portfolio_app.interface.views.studies.generalized_studies_ui import render_generalized_studies\n'
              f'render_generalized_studies(Path({str(tmp_path)!r}))')
    app = AppTest.from_string(script).run()

    def field(widgets, label):
        return next(widget for widget in widgets if widget.label == label)

    field(app.button, 'Load free proxy and dated FX').click().run()
    assert not app.exception and not app.error
    unit = field(app.radio, 'Historical series currency')
    assert unit.value == 'USD' and unit.disabled
    assert field(app.text_input, 'Underlying index identity for this scenario').value == ''
    assert field(app.radio, 'Historical series return convention').value == 'unknown'
    assert field(app.text_input, 'Historical proxy source').value == 'TEST · Invented exchange'
    assert field(app.button, 'Run study').disabled
    assert 'contract currency' in app.warning[0].value
    field(app.button, 'Save study settings').click().run()
    saved = load_study_settings(tmp_path)[0]['manual:EUR']
    evidence = saved['other_inputs']['proxy_evidence']
    assert evidence['price']['retrieved'] == price.retrieved
    assert evidence['fx']['USD']['provider'] == fx.provider
    assert 'GBP' not in evidence['fx'] and all(row['GBP'] is None for row in saved['history'])
    assert saved['history_currency'] == 'USD'
    app = AppTest.from_string(script).run()
    assert field(app.radio, 'Historical series currency').disabled
    assert 'Invented FX' in field(app.text_input, 'Historical proxy source').help
    monkeypatch.setattr(Service, 'cash', lambda *_a, **_kw: risk_data.AdjustedHistory(pd.Series(dtype=float), '', 'unavailable'))
    field(app.button, 'Load free proxy and dated FX').click().run()
    assert app.error and not app.exception
    assert field(app.text_input, 'Historical proxy source').value == 'TEST · Invented exchange'
    key = next(k for k in app.session_state.to_dict() if k.endswith('_proxy_history0'))
    app.session_state[key] = {'edited_rows': {0: {'USD': .82}}, 'added_rows': [], 'deleted_rows': []}
    app.run()
    assert field(app.radio, 'Historical series currency').disabled
    assert 'USD → EUR' not in field(app.text_input, 'Historical proxy source').help
    app.session_state[key] = {'edited_rows': {0: {'USD': .82, 'price': 111.}}, 'added_rows': [], 'deleted_rows': []}
    app.run()
    assert not app.exception
    assert field(app.text_input, 'Historical proxy source').value == ''
    assert not field(app.radio, 'Historical series currency').disabled
    field(app.button, 'Save study settings').click().run()
    saved = load_study_settings(tmp_path)[0]['manual:EUR']
    assert 'proxy_evidence' not in saved['other_inputs']
    assert saved['history'][0]['price'] == 111.


def test_reloading_equal_rates_keeps_the_existing_run_and_exports_with_their_own_source(tmp_path, monkeypatch):
    from portfolio_app.market.acquisition import Provenance
    from portfolio_app.studies import study_market

    def rates(delivery, day):
        return study_market.RateHistory(
            'EUR', 'ESTR', pd.Series([.02], index=pd.to_datetime(['2026-01-02'])),
            study_market.BENCHMARKS['EUR'][2], 'ACT/360',
            provenance=Provenance(delivery, 'ECB', 'overnight percent', day + 'T09:00:00+00:00'))

    deliveries = iter([rates('first-delivery', '2026-01-06'), rates('new-delivery', '2026-01-07')])
    monkeypatch.setattr(study_market, 'benchmark_history', lambda *_: next(deliveries))
    save_study_settings(tmp_path, 'manual:EUR', config(), None)
    script = ('from pathlib import Path\n'
              'from portfolio_app.interface.views.studies.generalized_studies_ui import render_generalized_studies\n'
              f'render_generalized_studies(Path({str(tmp_path)!r}))')
    app = AppTest.from_string(script).run()

    def click(label):
        next(b for b in app.button if b.label == label).click().run(timeout=20)
        assert not app.exception and not app.error

    def check_run(provider):
        exports = [df.value for df in app.dataframe if 'Bank rate inputs' in df.value]
        assert len(exports) == 4
        assert all(provider in df['Bank rate inputs'].iloc[0] for df in exports)

    click('Load free bank benchmark rates')
    click('Run study')
    check_run('first-delivery')
    click('Load free bank benchmark rates')
    schedule, = (df.value for df in app.dataframe if 'bank_rate_details' in df.value)
    assert any('new-delivery' in value for value in schedule.bank_rate_details)
    check_run('first-delivery')
    click('Run study')
    check_run('new-delivery')


def test_policy_search_can_show_no_matches_and_recover():
    app = AppTest.from_string('''
import streamlit as st
from portfolio_app.interface.shared.visible_choices import choose
selected = choose('Sample path', {str(i): 'Policy '+str(i) for i in range(10)}, 'inspect')
if selected is not None:
    st.caption('Selected ' + selected)
''').run()
    assert app.radio[0].value == '0'
    app.radio[0].set_value('5').run()
    app.text_input[0].set_value('Policy 7').run()
    assert not app.exception and app.radio[0].options == ['Policy 7']
    assert [c.value for c in app.caption] == ['Selected 7']
    app.text_input[0].set_value('unknown').run()
    assert not app.exception and not app.radio
    assert [c.value for c in app.caption] == ['No matching rows.']
    app.text_input[0].set_value('').run()
    assert not app.exception and len(app.radio[0].options) == 10


def test_bank_provenance_follows_bank_rates_only(tmp_path, monkeypatch):
    from portfolio_app.market.acquisition import Provenance
    from portfolio_app.studies import study_market

    rate = study_market.RateHistory(
        'EUR', 'SYNTH', pd.Series([.02, .03], index=pd.date_range('2026-01-02', periods=2)),
        'Invented rates', 'ACT/360', 'Delayed',
        Provenance('synthetic', 'Invented bank', 'percent', '2026-01-06T00:00:00+00:00'))
    monkeypatch.setattr(study_market, 'benchmark_history', lambda *_: rate)
    save_study_settings(tmp_path, 'manual:EUR', config(), None)
    script = ('from pathlib import Path\n'
              'from portfolio_app.interface.views.studies.generalized_studies_ui import render_generalized_studies\n'
              f'render_generalized_studies(Path({str(tmp_path)!r}))')
    app = AppTest.from_string(script).run()
    next(b for b in app.button if b.label == 'Load free bank benchmark rates').click().run()
    assert not app.exception and not app.error
    assert any('SYNTH · ACT/360' in c.value and 'Delayed' in c.help for c in app.caption)
    key = next(k for k in app.session_state.to_dict() if k.endswith('_rate_schedule1'))
    app.session_state[key] = {'edited_rows': {1: {'bank_credit': .05}, 2: {'broker_credit': .04}},
                              'added_rows': [], 'deleted_rows': []}
    app.run()
    assert not app.exception
    next(b for b in app.button if b.label == 'Save study settings').click().run()
    saved = load_study_settings(tmp_path)[0]['manual:EUR']
    assert saved['rate_schedule'][1]['source'] == 'Manual'
    assert saved['rate_schedule'][1]['bank_credit'] == .05
    assert saved['rate_schedule'][2]['source'] == 'Invented rates'
    assert saved['rate_schedule'][2]['broker_credit'] == .04
    evidence, = saved['other_inputs']['bank_evidence']
    assert evidence['dates'] == ['2026-01-03']
    assert evidence['provenance']['origin'] == 'Invented bank'
    assert evidence['qualification'] == 'Delayed'


def test_overlapping_benchmark_imports_and_legacy_source_edits():
    from portfolio_app.studies.study_market import BENCHMARKS

    url = BENCHMARKS['EUR'][2]
    days = ['2026-01-02', '2026-01-03', '2026-01-04']
    rates = [dict(date=day, currency='EUR', bank_credit=.02, source=url) for day in days]
    latest = dict(currency='EUR', source=url, dates=days[1:])
    older = dict(currency='EUR', source=url, dates=days[:2])
    assert _retain_bank_evidence([latest, older], rates, rates) == (
        [latest, dict(older, dates=days[:1])], False)
    edited = [dict(rates[0], bank_credit=.05), dict(rates[1], currency='GBP'), dict(rates[2], broker_credit=.07)]
    assert _retain_bank_evidence([], rates, edited) == ([], True)
    assert [row['source'] for row in edited] == ['Manual', 'Manual', url]


def test_external_settings_change_cannot_overwrite_open_draft(tmp_path):
    save_study_settings(tmp_path, 'manual:EUR', config(), None)
    script = ('from pathlib import Path\nfrom portfolio_app.interface.views.studies.generalized_studies_ui import render_generalized_studies\n'
              f'render_generalized_studies(Path({str(tmp_path)!r}))')
    app = AppTest.from_string(script).run()
    _, revision = load_study_settings(tmp_path)
    changed = config()
    changed['mark'] = 200.
    save_study_settings(tmp_path, 'manual:EUR', changed, revision)
    next(b for b in app.button if b.label == 'Save study settings').click().run()
    assert any('changed' in e.value for e in app.error)
    assert load_study_settings(tmp_path)[0]['manual:EUR']['mark'] == 200.
    next(b for b in app.button if b.label == 'Reload saved study settings').click().run()
    assert next(n for n in app.number_input if n.label == 'Opening price in points').value == 200.


def test_mode_switch_keeps_observations_and_calendar_drafts_separate(tmp_path):
    saved = config('Rolling Monte Carlo')
    save_study_settings(tmp_path, 'manual:EUR', saved, None)
    script = ('from pathlib import Path\n'
              'from portfolio_app.interface.views.studies.generalized_studies_ui import render_generalized_studies\n'
              f'render_generalized_studies(Path({str(tmp_path)!r}))')
    app = AppTest.from_string(script).run()

    def field(widgets, label):
        return next(widget for widget in widgets if widget.label == label)

    def switch(mode):
        field(app.radio, 'Study mode').set_value(mode).run()
        assert not app.exception

    def save():
        field(app.button, 'Save study settings').click().run()
        assert not app.exception and not app.error

    field(app.number_input, 'Monte Carlo paths').set_value(7).run()
    pools_key = next(k for k in app.session_state.to_dict() if k.endswith('_pools0'))
    app.session_state[pools_key] = {'edited_rows': {1: {'fx': 1.25}}, 'added_rows': [], 'deleted_rows': []}
    app.run()
    switch('Forward Monte Carlo')
    field(app.button, 'Run study').click().run()
    assert not app.exception and not app.error
    switch('Historical settlements')
    assert all(w.label != 'Scenario start date' for w in app.text_input)
    assert all(w.label != 'Monte Carlo paths' for w in app.number_input)
    assert all(w.label != 'Load free proxy and dated FX' for w in app.button)
    app.run()  # A blank first render must not consume the legacy import option.
    field(app.button, 'Use previously saved observations').click().run()
    assert field(app.text_input, 'Settlement price source').value == saved['history_source']
    field(app.text_input, 'Settlement price source').set_value('Invented settlement record').run()
    key = next(k for k in app.session_state.to_dict() if 'settlement_history1' in k)
    app.session_state[key] = {'edited_rows': {1: {'price': 103.}}, 'added_rows': [], 'deleted_rows': []}
    app.run()
    switch('Historical proxy reconstruction')
    assert field(app.text_input, 'Historical proxy source').value == ''
    # An observed futures price must never become an underlying index level on switching.
    assert not any('price' in grid.value and 103. in grid.value.price.values for grid in app.dataframe)
    field(app.text_input, 'Historical proxy source').set_value('Invented index source').run()
    switch('Funding policy cohorts')
    assert field(app.text_input, 'Historical proxy source').value == 'Invented index source'
    assert all(w.label != 'Prior volatility limit (%)' for w in app.number_input)
    field(app.checkbox, 'Restrict cohorts using prior 20-return volatility').check().run()
    field(app.number_input, 'Prior volatility limit (%)').set_value(11.).run()
    switch('Rolling Monte Carlo')
    assert field(app.number_input, 'Monte Carlo paths').value == 7
    assert any('next_expiry' in grid.value and grid.value.next_expiry.tolist() == ['2026-09-17'] for grid in app.dataframe)
    save()
    persisted = load_study_settings(tmp_path)[0]['manual:EUR']
    assert next(r['fx'] for r in persisted['pools'] if r['currency'] == 'USD') == 1.25
    app = AppTest.from_string(script).run()
    switch('Historical settlements')
    assert field(app.text_input, 'Settlement price source').value == 'Invented settlement record'
    assert any('price' in grid.value and 103. in grid.value.price.values for grid in app.dataframe)
    switch('Funding policy cohorts')
    assert field(app.number_input, 'Prior volatility limit (%)').value == 11.


def test_historical_settlements_ignore_forward_dates_carry_rolls_and_opening_fx():
    saved = config('Historical settlements')
    saved.update(start='invalid', end='invalid', rolls=[{'date': 'bad'}], carry='invalid', day_count=None)
    saved['pools'][0]['fx'] = None
    contract = ScenarioContract('SYNTHETIC', 'EUR', 10., saved['expiry'], return_convention='price')
    _, paths, _ = prepare_study(saved, contract, 'EUR')
    assert [row.price for row in paths[0]] == [100., 101., 102.]


def test_bank_benchmark_import_preserves_other_rates_and_uses_study_dates():
    rows = [dict(date='2026-01-02', currency='USD', bank_credit=0.1),
            dict(date='2026-01-02', currency='EUR', broker_credit=0.02, broker_debit=0.07)]
    rates = SimpleNamespace(currency='EUR', source='Invented rates',
        values=pd.Series([0.03, 0.04], index=pd.to_datetime(['2026-01-02','2026-01-03'])))
    pool = dict(broker_credit=0.01, broker_debit=0.05)
    updated = _bank_rate_rows(rows, rates, pool)
    assert updated[0] == rows[0]
    assert updated[1] == {**rows[1], 'bank_credit': 0.03, 'source': 'Invented rates'}
    assert updated[2]['broker_debit'] == 0.05 and updated[2]['bank_credit'] == 0.04
    with pytest.raises(DataError, match='broker credit and debit rates'):
        _bank_rate_rows(rows, rates, {**pool, 'broker_credit': None})
    history = config('Historical settlements')
    history['end'] = 'inactive date'
    assert _benchmark_period(history, 'EUR')[1].isoformat() == '2026-01-03'
    history.update(mode='Funding policy cohorts', start='2026-01-20')
    assert _benchmark_period(history, 'GBP')[1].isoformat() == '2026-01-22'


@pytest.mark.parametrize('currency,annual', [('EUR', .036), ('USD', .036), ('GBP', .0365)])
@pytest.mark.parametrize('end', ['2026-01-29', '2026-02-02'])
@pytest.mark.parametrize('pinned', [False, True])
def test_study_opening_interest_on_a_holiday_is_independent_of_horizon(currency, annual, end, pinned):
    from portfolio_app.studies.generalized_studies import replay, benchmark_outcomes

    data = config()
    data.update(currency=currency, end=end)
    pool = next(p for p in data['pools'] if p['currency'] == currency)
    pool.update(bank=10000., broker=1000.)
    first, last = _benchmark_period(data, currency)
    observed = pd.Series([annual, 0.], index=pd.to_datetime(['2025-12-31', '2026-01-02'])).loc[str(first):str(last)]
    previous = [dict(date='2025-12-31', currency=currency, source='Manual', bank_credit=2*annual,
                     broker_credit=0., broker_debit=0.)] if pinned else []
    data['rate_schedule'] = _bank_rate_rows(previous, SimpleNamespace(
        currency=currency, source='Invented bank', values=observed), pool)
    contract = ScenarioContract('SYNTHETIC', currency, 10., data['expiry'])
    scenario, paths, _ = prepare_study(data, contract, 'EUR')
    opening = next(paths)[:2]
    interest = 2 if pinned else 1
    assert replay(scenario, opening).attribution['bank_interest'] == pytest.approx(interest)
    assert benchmark_outcomes(scenario, opening, 10000.)[0] == pytest.approx(10000.+interest)
    assert [r['date'] for r in data['rate_schedule']] == ['2025-12-31', '2026-01-02']
    if pinned:
        assert data['rate_schedule'][0] == previous[0]


@pytest.mark.parametrize('currency,opening,first', [
    ('EUR', '2026-05-01', '2026-04-30'), ('GBP', '2026-05-01', '2026-05-01'),
    ('EUR', '2026-05-04', '2026-05-04'), ('GBP', '2026-05-04', '2026-05-01'),
    ('USD', '2026-04-03', '2026-04-02'), ('USD', '2026-04-06', '2026-04-06'),
    ('GBP', '2025-12-28', '2025-12-24'), ('USD', '2018-04-02', '2018-04-02'),
])
def test_study_opening_day_uses_the_benchmark_currency_calendar(currency, opening, first):
    data = dict(config(), start=opening, end='2026-06-05')
    assert _benchmark_period(data, currency)[0].isoformat() == first


def test_validation_lists_missing_and_conflicting_inputs_together():
    script = ('from portfolio_app.interface.views.studies.generalized_studies_ui import render_generalized_studies\n'
              'render_generalized_studies()')
    app = AppTest.from_string(script).run()
    assert not app.exception
    assert next(b for b in app.button if b.label == 'Run study').disabled
    assert len(app.warning) == 1
    for problem in ['product identifier', 'opening price', 'maintenance margin', 'broker cash']:
        assert problem in app.warning[0].value
    next(s for s in app.radio if s.label == 'Study mode').set_value('Historical proxy reconstruction').run()
    for problem in ['historical price source', 'underlying index', 'return conventions', 'two observations']:
        assert problem in app.warning[0].value


def test_example_runs_in_german_with_distinct_matched_policies(tmp_path):
    from portfolio_app.localization import save_choice
    save_choice('language', 'de')
    save_choice('region', 'de-DE')
    script = ('from portfolio_app.interface.views.studies.generalized_studies_ui import render_generalized_studies\n'
              'render_generalized_studies(example=True)')
    app = AppTest.from_string(script).run(timeout=20)
    assert not app.exception and not app.warning
    next(b for b in app.button if b.key.endswith('_run')).click().run(timeout=20)
    assert not app.exception and not app.error
    result = next(grid.value for grid in app.dataframe if 'Liquidation' in grid.value)
    assert result['Finanzierungsregel'].tolist() == ['Keine Überweisungen', 'Vom Bankkonto nachschießen']
    assert result.Liquidation.nunique() == 2
    assert len(app.get('plotly_chart')) == 1
    next(b for b in app.button if b.label == 'Beispiel zurücksetzen').click().run()
    assert not app.exception and not app.get('plotly_chart')


def test_unknown_foreign_fx_is_only_required_for_active_currencies():
    from portfolio_app.interface.views.studies.study_validation import study_issues
    data = config()
    data['rate_schedule'] = []
    data['pools'][1]['fx'] = None
    contract = ScenarioContract('SYNTHETIC', 'EUR', 10., data['expiry'])
    assert not study_issues(data, contract, 'EUR')
    _, paths, _ = prepare_study(data, contract, 'EUR')
    assert 'USD' not in next(paths)[0].fx
    data['pools'][1]['bank'] = 1.
    assert any('positive FX' in issue for issue in study_issues(data, contract, 'EUR'))


def test_historical_fx_and_roll_issues_follow_active_inputs():
    from portfolio_app.interface.views.studies.study_validation import study_issues
    data = config('Historical settlements')
    contract = ScenarioContract('SYNTHETIC', 'EUR', 10., data['expiry'])
    for row in data['history']:
        row['USD'] = row['GBP'] = None
    assert not study_issues(data, contract, 'EUR')
    _, paths, _ = prepare_study(data, contract, 'EUR')
    assert dict(paths[0][0].fx) == {'EUR': 1.}
    data['pools'][1]['broker'] = 1.
    assert any('dated FX' in issue for issue in study_issues(data, contract, 'EUR'))
    data['pools'][1]['broker'] = 0.
    data['history'][0].update(next_expiry='2026-09-10', roll_entry=101.)
    data['payments'][0].update(date='2026-01-04', amount=3.)
    errors = study_issues(data, contract, 'EUR')
    assert any('roll observations' in e for e in errors)
    assert any('scheduled payment' in e for e in errors)


@pytest.mark.parametrize('edit,expected', [(None, (1300., 900.)), ('initial_margin', (1234., 900.)),
                                           ('maintenance_margin', (1300., 800.)), ('saved', (100., 50.))])
def test_late_margin_estimate_refreshes_only_untouched_defaults(tmp_path, edit, expected):
    if edit == 'saved':
        save_study_settings(tmp_path, 'one:EUR', config(), None)
    app = AppTest.from_string("""
from datetime import datetime, timezone
from pathlib import Path
import streamlit as st
from portfolio_app.derivatives.derivative_market import make_contract
from portfolio_app.interface.views.studies.generalized_studies_ui import render_generalized_studies

position = dict(id='one', name='Example', contract=make_contract('FMWN', '2034-03-17'),
                quantity=2, last_price=1000., broker=5000.)
if st.session_state.get('ready'):
    position.update(estimate=datetime.now(timezone.utc), initial_margin=1300., maintenance_margin=900.)
else:
    position.update(planned=True, initial_margin=1000.)
render_generalized_studies(Path(st.session_state.root), positions=(position,))
""")
    app.session_state['root'] = str(tmp_path)
    app.run()

    def field(name):
        return next(n for n in app.number_input if n.key.endswith('_'+name))

    if edit in ('initial_margin', 'maintenance_margin'):
        field(edit).set_value(1234. if edit == 'initial_margin' else 800.).run()
    app.session_state['ready'] = True
    app.run()
    assert not app.exception
    assert (field('initial_margin').value, field('maintenance_margin').value) == expected
    field('initial_margin').set_value(None).run()
    assert field('initial_margin').value is None


@pytest.mark.parametrize('currency,credit', [
    ('EUR', 'European Central Bank'), ('USD', 'Federal Reserve Bank of New York'),
    ('GBP', 'Open Government Licence v3.0')])
@pytest.mark.parametrize('legacy', [False, True])
def test_bank_notice_on_rates_and_results_stays_out_of_settings(tmp_path, currency, credit, legacy):
    from portfolio_app.studies.study_market import BENCHMARKS

    benchmark, day_count, source = BENCHMARKS[currency]
    row = dict(date='2026-01-02', currency=currency, source=source,
               bank_credit=.02, broker_credit=.01, broker_debit=.05)
    record = dict(currency=currency, benchmark=benchmark, source=source, day_count=day_count,
                  dates=[row['date']], qualification='Synthetic delay',
                  provenance=dict(origin='Synthetic bank', provider='stub', retrieved='2026-01-06'))
    inputs = dict(config(), rate_schedule=[row], other_inputs={} if legacy else dict(bank_evidence=[record]))
    save_study_settings(tmp_path, 'manual:EUR', inputs, None)
    script = ('from pathlib import Path\n'
              'from portfolio_app.interface.views.studies.generalized_studies_ui import render_generalized_studies\n'
              f'render_generalized_studies(Path({str(tmp_path)!r}))')
    app = AppTest.from_string(script).run()
    next(b for b in app.button if b.label == 'Run study').click().run(timeout=20)
    assert not app.exception and not app.error
    schedule, = (df.value for df in app.dataframe if 'bank_rate_details' in df.value)
    details = schedule.bank_rate_details.iloc[0]
    assert all(v in details for v in (credit, day_count, source))
    if legacy:
        assert 'Retrieval details unavailable' in details
        assert not any(v in details for v in ('Synthetic delay', '2026-01-06', 'stub'))
    else:
        assert all(v in details for v in ('Synthetic delay', '2026-01-06', 'stub'))
    assert any(c.help and details in c.help for c in app.caption)
    exports = [df.value for df in app.dataframe if 'Bank rate inputs' in df.value]
    assert len(exports) == 4 and all(df['Bank rate inputs'].iloc[0] == details for df in exports)
    next(b for b in app.button if b.label == 'Save study settings').click().run()
    saved = load_study_settings(tmp_path)[0]['manual:EUR']
    assert saved['rate_schedule'] == [row]
    if legacy:
        assert not saved['other_inputs'].get('bank_evidence')

    key = next(k for k in app.session_state.to_dict() if k.endswith('_rate_schedule0'))
    app.session_state[key] = {'edited_rows': {0: {'source': 'My assumption'}}, 'added_rows': [], 'deleted_rows': []}
    app.run()
    assert not app.exception
    assert all('bank_rate_details' not in df.value for df in app.dataframe)
    assert all(credit not in (c.help or '') for c in app.caption)


@pytest.mark.parametrize('currency,active,expected', [
    ('EUR', ('EUR',), []),
    ('EUR', ('GBP',), ['GBPEUR=X']),
    ('USD', ('EUR', 'GBP'), ['USDEUR=X', 'GBPEUR=X']),
    ('GBP', ('EUR', 'USD'), ['GBPEUR=X', 'USDEUR=X']),
])
def test_proxy_import_reads_only_the_required_fx_once(currency, active, expected):
    from portfolio_app.analytics.risk_data import AdjustedHistory, RiskHistoryService
    dates = pd.date_range('2026-01-05', periods=3)
    calls = []

    class Service(RiskHistoryService):
        def get(self, ticker, years=3, *, refresh=False):
            calls.append(ticker)
            assert refresh
            if ticker == 'PROXY':
                return AdjustedHistory(pd.Series([100., 110., 109.], index=dates), currency)
            assert ticker in expected, 'Unexpected unused FX series'
            rate = {'USDEUR=X': .8, 'GBPEUR=X': 1.2}[ticker]
            return AdjustedHistory(pd.Series(rate, index=dates), 'EUR')

    rows, evidence = fetch_proxy_rows('PROXY', 3, currency, active=active, service=Service(None))
    assert calls == ['PROXY', *expected]
    assert set(evidence['fx']) == set(active) - {currency}
    for observation in rows:
        assert observation[currency] == 1.
        for unit in {'EUR', 'USD', 'GBP'} - {currency, *active}:
            assert observation[unit] is None
    if currency == 'USD':
        assert rows[1]['GBP'] == pytest.approx(1.5)
        assert rows[1]['EUR'] == pytest.approx(1.25)
    if currency == 'GBP':
        assert rows[1]['USD'] == pytest.approx(.8 / 1.2)


def test_proxy_import_rejects_an_invalid_payment_currency_before_market_access():
    from portfolio_app.interface.views.studies.study_validation import active_currencies
    saved = config('Historical proxy reconstruction')
    saved['payments'][0].update(date='2026-01-02', currency='INVALID')
    with pytest.raises(DataError, match='currency'):
        fetch_proxy_rows('PROXY', 3, 'EUR', active=active_currencies(saved, 'EUR', 'EUR'), service=object())


@pytest.mark.parametrize('origin', ['payment', 'collateral', 'bank', 'broker'])
def test_scenario_only_requires_a_new_history_when_currency_becomes_active(origin):
    from portfolio_app.interface.views.studies.study_validation import active_currencies, study_issues
    data = config('Historical proxy reconstruction')
    contract = ScenarioContract('SYNTHETIC', 'EUR', 10., data['expiry'], return_convention='price')
    for item in data['history']:
        item['USD'] = item['GBP'] = None
    assert active_currencies(data, 'EUR', 'EUR') == {'EUR'}
    assert not study_issues(data, contract, 'EUR')
    if origin == 'payment':
        data['payments'][0].update(date='2026-01-02', currency='GBP', amount=3.)
    elif origin == 'collateral':
        data['collateral'][0].update(currency='GBP', value=10.)
    else:
        data['pools'][2][origin] = 10.
    assert active_currencies(data, 'EUR', 'EUR') == {'GBP', 'EUR'}
    assert any('dated FX' in issue for issue in study_issues(data, contract, 'EUR'))


@pytest.mark.parametrize('mode', ['Historical proxy reconstruction', 'Funding policy cohorts'])
def test_price_and_active_fx_receipts_follow_the_run_and_exports(tmp_path, mode):
    from dataclasses import asdict
    from portfolio_app.market.acquisition import Provenance
    def delivery(provider):
        return asdict(Provenance(provider, 'Invented exchange', 'adjusted', '2026-01-04T20:00:00+00:00'))

    saved = config(mode)
    saved['pools'][1]['broker'] = 1.
    saved['history_source'] = 'SYNTH · Invented exchange'
    saved['other_inputs'] = {'proxy_evidence': dict(currency='EUR', reporting='EUR', ticker='SYNTH',
        price=delivery('First-price'), fx={'USD': delivery('First-fx'), 'GBP': delivery('Unused-fx')})}
    save_study_settings(tmp_path, 'manual:EUR', saved, None)
    script = ('from pathlib import Path\n'
              'from portfolio_app.interface.views.studies.generalized_studies_ui import render_generalized_studies\n'
              f'render_generalized_studies(Path({str(tmp_path)!r}))')
    app = AppTest.from_string(script).run()

    def run():
        action = next(b for b in app.button if b.label == 'Run study')
        assert not action.disabled
        action.click().run(timeout=20)
        assert not app.exception and not app.error

    def sources():
        values = [frame.value['Price and FX inputs'] for frame in app.dataframe if 'Price and FX inputs' in frame.value]
        assert len(values) == 4 and len(set(column.iloc[0] for column in values)) == 1
        assert values[-1].iloc[1:].eq('').all()
        return values[0].iloc[0]

    run()
    first = sources()
    assert all(text in first for text in ('SYNTH', 'First-price', 'USD → EUR', 'First-fx', '2026-01-04'))
    assert 'Unused-fx' not in first
    draft = next(k for k in app.session_state.to_dict() if k.endswith('_draft'))
    evidence = app.session_state[draft]['proxy_evidence']
    evidence['price'] = delivery('Second-price')
    evidence['fx']['USD'] = delivery('Second-fx')
    app.run()
    assert sources() == first
    run()
    assert 'Second-price' in sources() and 'Second-fx' in sources()
    table_key = next(k for k in app.session_state.to_dict() if k.endswith('_proxy_history0'))
    app.session_state[table_key] = {'edited_rows': {0: {'USD': .82}}, 'added_rows': [], 'deleted_rows': []}
    app.run()
    run()
    assert 'Second-price' in sources() and 'Second-fx' not in sources()


def test_study_cross_rate_receipts_identify_each_real_delivery():
    from portfolio_app.interface.views.studies.benchmark_notices import proxy_details
    legs = [dict(pair=dict(base=unit, target='EUR'), inverse=inverse,
                 source=dict(provider='Source-' + unit, origin='Invented', retrieved='2026-01-0'+day))
            for unit, inverse, day in [('USD', False, '4'), ('GBP', True, '5')]]
    receipt = dict(currency='GBP', reporting='GBP', ticker='SYNTH', price=None, fx={'USD':
        dict(origin='Calculated cross', provider='calculated', retrieved='2026-01-05', legs=legs)})
    text = proxy_details(receipt)
    assert 'USD → GBP' in text
    assert 'USD/EUR' in text and 'GBP/EUR' in text and '÷' in text
    assert all(token in text for token in ('Source-USD', 'Source-GBP', '2026-01-04', '2026-01-05'))


def test_study_scope_keeps_newly_named_drafts_separate_and_searchable(tmp_path):
    save_study_settings(tmp_path, 'manual:EUR', config(), None)
    script = ('from pathlib import Path\n'
              'from portfolio_app.interface.views.studies.generalized_studies_ui import render_generalized_studies\n'
              f'render_generalized_studies(Path({str(tmp_path)!r}))')
    app = AppTest.from_string(script, default_timeout=10).run()

    def field(widgets, label):
        assert not app.exception
        return next(w for w in widgets if w.label == label)

    assert not app.selectbox and not app.expander
    field(app.radio, 'Saved scenario').set_value(('new',)).run()
    assert not any(b.label == 'Save study settings' for b in app.button)
    field(app.text_input, 'New scenario name').set_value('Default').run()
    assert 'already saved' in app.warning[0].value
    field(app.text_input, 'New scenario name').set_value('Invented alternate').run()
    field(app.text_input, 'Product identifier').set_value('INVENTED').run()
    field(app.button, 'Save study settings').click().run()
    assert field(app.radio, 'Saved scenario').value == 'Invented alternate'
    stored, revision = load_study_settings(tmp_path)
    assert stored['manual:EUR']['product'] == 'SYNTHETIC'
    assert stored['manual:EUR:Invented alternate']['product'] == 'INVENTED'
    for i in range(5):
        save_study_settings(tmp_path, f'manual:EUR:Group {i}', config(), revision)
        _, revision = load_study_settings(tmp_path)
    app = AppTest.from_string(script, default_timeout=10).run()
    field(app.text_input, 'Search · Saved scenario').set_value('No matches here').run()
    assert not app.exception and not any(b.label == 'Save study settings' for b in app.button)
    field(app.text_input, 'Search · Saved scenario').set_value('alternate').run()
    assert field(app.radio, 'Saved scenario').value == 'Invented alternate'
    assert field(app.text_input, 'Product identifier').value == 'INVENTED'
