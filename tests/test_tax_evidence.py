"""Invented prices, FX and distributions only; network providers are injected."""
from datetime import date
from decimal import Decimal as D
import json
import pandas as pd
import pytest

from portfolio_app.portfolio.holdings import DataError
from portfolio_app.taxes.tax_evidence import (cache_path, market_key, market_from_frame, to_eur, parse_ecb, prepare_inputs,
    load_inputs, save_inputs, read_market, request_market)


def frame(rows):
    return pd.DataFrame(rows, columns=['date', 'Close', 'Dividends', 'Stock Splits']).set_index('date').set_axis(pd.to_datetime([r[0] for r in rows]))


def test_per_date_fx_and_gross_distributions():
    f = frame([('2025-01-02', 100, 0, 0), ('2025-06-02', 110, 2, 0), ('2025-12-30', 120, 0, 0)])
    rates = {'2025-01-02': {'USD': D(2)}, '2025-06-02': {'USD': D(4)}, '2025-12-30': {'USD': D(3)}}
    data = market_from_frame(f, 'USD', 2025, '2026-01-01', rates)
    assert D(data['start_price']) == 50
    assert D(data['end_price']) == 40
    assert D(data['distributions']) == D('.5')


def test_splits_inside_and_after_year_are_not_double_adjusted():
    # Provider history is normalized for a 2:1 split in Y and a 3:1 split in Y+1.
    f = frame([('2025-01-02', 10, 0, 0), ('2025-03-03', 11, 1, 0),
               ('2025-07-01', 12, 0, 2), ('2025-12-30', 13, 0, 0), ('2026-03-02', 14, 0, 3)])
    data = market_from_frame(f, 'EUR', 2025, '2026-11-01', {})
    assert D(data['start_price']) == 30
    assert D(data['end_price']) == 39
    assert D(data['distributions']) == 3
    assert data['splits'] == [('2025-07-01', '2')]


def test_missing_start_end_and_empty_distribution_history():
    f = frame([('2025-06-02', 100, 0, 0)])
    data = market_from_frame(f, 'EUR', 2025, '2026-01-01', {})
    assert data['start_price'] is None and data['end_price'] is None
    assert prepare_inputs(2025, {}, data).distributions is None
    assert prepare_inputs(2025, {'distribution_mode': 'Accumulating / no distributions'}, data).distributions == 0


def test_manual_overrides_and_forecast_additions():
    data = {'start_price': '100', 'end_price': '110', 'distributions': '1', 'distribution_count': 1}
    manual = {'end_price': '120', 'expected_distributions': '.5'}
    inputs = prepare_inputs(2026, manual, data, forecast=True, current_price=D(130))
    assert inputs.end_price == 120 and inputs.distributions == D('1.5')
    assert prepare_inputs(2026, {}, data, forecast=True, current_price=D(130)).end_price == 130
    assert prepare_inputs(2025, manual, data).distributions == 1


def test_fx_weekends_bounded_and_no_future_rate():
    rates = {'2025-06-06': {'USD': D(2)}, '2025-06-09': {'USD': D(3)}}
    assert to_eur(D(10), 'USD', '2025-06-08', rates) == 5
    with pytest.raises(DataError):
        to_eur(D(10), 'USD', '2025-06-05', rates)
    with pytest.raises(DataError):
        to_eur(D(10), 'USD', '2025-07-05', rates)


def test_ecb_xml():
    assert parse_ecb(b'<root><Cube time="2025-01-02"><Cube currency="USD" rate="2"/></Cube></root>') == {'2025-01-02': {'USD': D(2)}}


def test_private_input_round_trip_and_stale_write(tmp_path):
    raw, rev = load_inputs(tmp_path)
    raw['funds']['2025:invented'] = {'exemption': '.3', 'start_price': '100', 'source': 'Invented assumption'}
    save_inputs(tmp_path, raw, rev)
    saved, newer = load_inputs(tmp_path)
    assert saved == raw and newer
    with pytest.raises(DataError):
        save_inputs(tmp_path, raw, rev)
    assert not (tmp_path/'account-journal.json').exists()


class Jobs:
    def __init__(self):
        self.queued = {}

    def pending(self, workspace, key):
        return key in self.queued

    def request(self, workspace, key, work):
        assert key not in self.queued
        self.queued[key] = work
        return True

    def run(self, ticker='SYN'):
        self.queued.pop(market_key(2025, 'invented', ticker))()


@pytest.fixture
def clock(monkeypatch):
    class Clock(date):
        day = '2026-01-02'

        @classmethod
        def today(cls):
            return cls.fromisoformat(cls.day)

    monkeypatch.setattr('portfolio_app.taxes.tax_evidence.date', Clock)
    return Clock


def observations(ticker, fetched_on, *, end='2025-12-30', price=110):
    rows = [('2025-01-02', 100, 0, 0), ('2025-07-07', 102, 2, 0), (end, price, 0, 0)]
    data = market_from_frame(frame(rows), 'EUR', 2025, fetched_on, {})
    return dict(data, ticker=ticker, fetched_on=fetched_on)


def test_listing_jobs_finish_out_of_order_and_manual_inputs_survive(tmp_path, clock):
    jobs = Jobs()
    manual = {'start_price': '99', 'distribution_mode': 'Manual total', 'distributions': '3'}
    save_inputs(tmp_path, {'version': 1, 'funds': {'2025:invented': manual}, 'settings': {}}, None)
    def download(ticker, year):
        return observations(ticker, clock.day, price=110 if ticker == 'SYN' else 120)
    for ticker in ('SYN', 'OTHER', 'SYN', 'OTHER'):
        assert request_market(tmp_path, 2025, 'invented', ticker, jobs=jobs, download=download)
    assert len(jobs.queued) == 2
    jobs.run('OTHER')
    newest = read_market(tmp_path, 2025, 'invented', 'OTHER')
    assert newest['end_price'] == '120'
    assert not read_market(tmp_path, 2025, 'invented', 'SYN')
    jobs.run()
    assert read_market(tmp_path, 2025, 'invented', 'SYN')['end_price'] == '110'
    assert read_market(tmp_path, 2025, 'invented', 'OTHER') == newest
    assert not request_market(tmp_path, 2025, 'invented', 'SYN', jobs=jobs, download=download)
    assert request_market(tmp_path, 2025, 'invented', 'NEW', jobs=jobs, download=download, cached=newest)
    assert load_inputs(tmp_path)[0]['funds']['2025:invented'] == manual
    inputs = prepare_inputs(2025, manual, newest)
    assert (inputs.start_price, inputs.end_price, inputs.distributions) == (99, 120, 3)


def test_matching_legacy_document_is_read_only_and_failure_date_is_not_success(tmp_path, clock):
    path = cache_path(tmp_path, 2025, 'invented')
    path.parent.mkdir(parents=True)
    data = dict(observations('SYN', clock.day), year=2025, instrument='invented')
    path.write_text(json.dumps(data))
    assert read_market(tmp_path, 2025, 'invented', 'SYN') == data
    assert not read_market(tmp_path, 2025, 'invented', 'OTHER')
    assert not read_market(tmp_path, 2025, 'invented', '')
    path.write_text(json.dumps(dict(data, error='failed')))
    failed = read_market(tmp_path, 2025, 'invented', 'SYN')
    assert failed['failed_on'] == clock.day and 'fetched_on' not in failed and 'end_price' not in failed
    assert json.loads(path.read_text()) == dict(data, error='failed')


@pytest.mark.parametrize('bad', [
    dict(year=2024), dict(instrument='unrelated'), dict(ticker='OTHER'), dict(start_date='bad'),
    dict(fetched_on='20251231'), dict(fetched_on='2026-02-01'), dict(end_date='2025-01-01'),
    dict(distribution_dates=['2026-01-01']), dict(start_price='-1')])
def test_cache_filename_does_not_authorize_unrelated_or_invalid_data(tmp_path, clock, bad):
    args = (tmp_path, 2025, 'invented', 'SYN')
    path = cache_path(*args)
    path.parent.mkdir(parents=True)
    data = dict(observations('SYN', clock.day), year=2025, instrument='invented')
    path.write_text(json.dumps(dict(data, **bad)))
    assert not read_market(*args)


def test_recheck_price_windows_before_combining_with_recorded_closes(tmp_path, clock):
    args = (tmp_path, 2025, 'invented', 'SYN')
    path = cache_path(*args)
    path.parent.mkdir(parents=True)
    data = dict(observations('SYN', clock.day), year=2025, instrument='invented',
                start_date='2025-01-11', end_date='2025-12-20')
    path.write_text(json.dumps(data))
    partial = read_market(*args)
    assert partial['start_price'] is partial['end_price'] is partial['distributions'] is None
    assert 'start_date' not in partial and 'end_date' not in partial


@pytest.mark.parametrize('day', ['2025-09-10', '2025-12-30', '2025-12-31'])
def test_forecast_does_not_become_final_after_new_year_failure(tmp_path, clock, day):
    jobs = Jobs()
    args = (tmp_path, 2025, 'invented', 'SYN')
    clock.day = day
    request_market(*args, jobs=jobs, download=lambda *_: observations('SYN', day, end=day))
    jobs.run()
    assert read_market(*args)['end_price'] == '110'
    clock.day = '2026-01-01'
    assert read_market(*args)['end_price'] is None
    def unavailable(*_):
        raise OSError
    assert request_market(*args, jobs=jobs, download=unavailable)
    jobs.run()
    failed = read_market(*args)
    assert failed['failed_on'] == clock.day and failed['fetched_on'] == day
    assert failed['end_price'] is None and failed['distributions'] is None
    assert not request_market(*args, jobs=jobs, download=unavailable)
    assert json.loads(cache_path(*args).read_text())['end_price'] == '110'
    clock.day = '2026-01-02'
    assert request_market(*args, jobs=jobs, download=lambda *_: observations('SYN', clock.day, price=140))
    jobs.run()
    final = read_market(*args)
    assert final['end_price'] == '140' and final['distributions'] == '2' and 'failed_on' not in final


@pytest.mark.parametrize('partial', [
    dict(end_date='2025-12-29'), dict(start_date='2025-01-03'), dict(end_price=None),
    dict(distribution_count=0, distribution_dates=[], distributions='0'), dict(ticker='OTHER'),
    dict(currency='USD'), dict(end_price='NaN'), dict(end_date='2026-01-01')])
def test_post_year_holiday_estimate_rechecked_and_preserved_on_regression(tmp_path, clock, partial):
    jobs = Jobs()
    args = (tmp_path, 2025, 'invented', 'SYN')
    request_market(*args, jobs=jobs, download=lambda *_: observations('SYN', clock.day))
    jobs.run()
    previous = read_market(*args)
    assert previous['end_date'] == '2025-12-30'
    clock.day = '2026-01-03'
    assert request_market(*args, jobs=jobs, cached={},
                          download=lambda *_: dict(observations('SYN', clock.day, price=999), **partial))
    jobs.run()
    failed = read_market(*args)
    assert failed.pop('failed_on') == clock.day and failed.pop('error') and failed == previous
    assert request_market(*args, jobs=jobs, force=True, download=lambda *_: observations('SYN', clock.day, price=200))
    jobs.run()
    assert read_market(*args)['end_price'] == '200'


def test_worker_rechecks_newer_document_before_fetch_and_before_save(tmp_path, clock):
    jobs = Jobs()
    args = (tmp_path, 2025, 'invented', 'SYN')
    path = cache_path(*args)
    path.parent.mkdir(parents=True)
    def publish(price):
        payload = dict(observations('SYN', clock.day, price=price), year=2025, instrument='invented')
        path.write_text(json.dumps(payload))
    request_market(*args, jobs=jobs, download=lambda *_: pytest.fail('Already refreshed'))
    publish(125)
    jobs.run()
    assert read_market(*args)['end_price'] == '125'
    def failure_after_write(*_):
        publish(130)
        raise OSError
    request_market(*args, jobs=jobs, force=True, download=failure_after_write)
    with pytest.raises(DataError, match='changed'):
        jobs.run()
    assert read_market(*args)['end_price'] == '130'


def test_quote_subunits_do_not_silently_set_distribution_units():
    data = market_from_frame(frame([('2025-01-02', 10000, 0, 0), ('2025-12-30', 11000, 2, 0)]),
                             'EUR', 2025, '2026-01-01', {}, multiplier=D('.01'))
    assert D(data['start_price']) == 100 and D(data['end_price']) == 110
    assert data['distributions'] is None
    assert prepare_inputs(2025, {}, data).distributions is None


def test_distributing_fund_download_is_used_automatically():
    from portfolio_app.taxes.tax_evidence import download_market
    class Provider:
        history_metadata = {'currency': 'USD'}
        def history(self, **kwargs):
            assert kwargs['actions'] and not kwargs['auto_adjust']
            return frame([('2025-01-02', 200, 0, 0), ('2025-06-02', 220, 4, 0), ('2025-12-30', 240, 0, 0)])
    rates = {day: {'USD': D(2)} for day in ('2025-01-02', '2025-06-02', '2025-12-30')}
    market = download_market('SYNTHETIC', 2025, today=date(2026, 1, 2), factory=lambda ticker: Provider(), fx_loader=lambda day: rates)
    inputs = prepare_inputs(2025, {}, market)
    assert inputs.distributions == D(2)
    assert inputs.start_price == 100 and inputs.end_price == 120


def test_accumulation_conflict_requires_review_and_manual_overrides_win():
    market = dict(start_price='100', end_price='110', distribution_policy='Accumulating', distribution_count=1, distributions='1')
    assert prepare_inputs(2025, {}, market).issues
    manual = {'distribution_mode': 'Manual total', 'distributions': '2'}
    inputs = prepare_inputs(2025, manual, market)
    assert inputs.distributions == 2 and not inputs.issues


def test_unknown_policy_does_not_claim_missing_distributions_or_mask_other_gaps():
    from portfolio_app.taxes.vorabpauschale import TaxLot, calculate_fund
    lots = (TaxLot(D(10), '2020-03-03'),)
    inputs = prepare_inputs(2025, {}, {'distribution_count': 0, 'distributions': '0'})
    assert calculate_fund(inputs, lots).issues == (
        'Year-start price missing', 'Year-end price missing', 'Check whether the fund accumulates or distributes')
    assert calculate_fund(inputs, ()).gross == 0
    assert calculate_fund(prepare_inputs(2022, {}, {}), lots).gross == 0
    units = prepare_inputs(2025, {}, {'distribution_count': 1, 'distribution_note': 'Distribution currency unit needs review'})
    assert calculate_fund(units, lots).issues[-1] == 'Distribution currency unit needs review'


def test_unexpected_forecast_payout_on_accumulating_class_needs_review():
    evidence = {'distribution_policy': 'Accumulating'}
    inputs = prepare_inputs(2026, {'expected_distributions': '1'}, evidence, forecast=True)
    assert inputs.issues == ('Set expected payouts to zero or choose a different payout method.',)
    override = {'expected_distributions': '1', 'distribution_mode': 'Manual total', 'distributions': '2'}
    assert prepare_inputs(2026, override, evidence, forecast=True).distributions == 3


def test_amount_override_is_independent_of_detection_and_conflicts_require_review():
    observed = dict(distribution_policy='Distributing', distribution_count=1, distributions='0.5')
    # Previous versions sometimes retained a stale manual amount in automatic mode.
    old = dict(distribution_mode='Automatic', distributions='42')
    assert prepare_inputs(2025, old, observed).distributions == D('.5')
    manual = dict(distribution_mode='Automatic', payout_override='1.25')
    assert prepare_inputs(2025, manual, observed).distributions == D('1.25')
    assert prepare_inputs(2025, dict(manual, payout_override='0'), observed).distributions == 0
    assert prepare_inputs(2025, manual, dict(distribution_policy='Accumulating')).issues
    assert prepare_inputs(2025, manual, dict(distribution_policy='Conflict')).distributions is None


@pytest.mark.parametrize('bad', ['opening', 'distribution', 'closing', 'older', 'conflicting', 'denomination'])
def test_annual_refresh_after_restart_preserves_dated_conversion_evidence(tmp_path, clock, bad):
    from dataclasses import asdict
    from portfolio_app.market.acquisition import Coverage, Provenance

    args = (tmp_path, 2025, 'invented', 'SYN')
    jobs = Jobs()

    def converted():
        data = observations('SYN', clock.day)
        source = Provenance('ecb-xml', 'ECB', 'Foreign units per EUR', clock.day+'T10:00:00Z',
                            Coverage(currency='USD'))
        fixings = {day: dict(effective=day, units_per_eur='1.1')
                   for day in [data['start_date'], *data['distribution_dates'], data['end_date']]}
        return dict(data, original_currency='USD', fixing_source=asdict(source), fixings=fixings)

    def publish(data):
        assert request_market(*args, jobs=jobs, force=True, download=lambda *a: data)
        jobs.run()

    publish(converted())
    prior = read_market(*args)
    assert prior['start_price'] == '100' and 'error' not in prior
    clock.day = '2026-01-03'
    revised = converted()
    if bad == 'older':
        revised['fixings']['2025-01-02'].update(effective='2024-12-31', units_per_eur='1.2')
    elif bad == 'conflicting':
        revised['fixing_source']['provider'] = 'ecb-exr'
        revised['fixings']['2025-01-02']['units_per_eur'] = '1.2'
    elif bad == 'denomination':
        revised = observations('SYN', clock.day)
    else:
        del revised['fixings'][dict(opening='2025-01-02', distribution='2025-07-07', closing='2025-12-30')[bad]]
    revised['start_price'] = '90'
    publish(revised)
    held = read_market(*args)
    assert held.pop('failed_on') == clock.day and held.pop('error') and held == prior
    corrected = converted()
    corrected['fixings']['2025-01-02']['units_per_eur'] = '1'
    corrected['start_price'] = '110'
    publish(corrected)
    recovered = read_market(*args)
    assert recovered['start_price'] == '110' and 'error' not in recovered


@pytest.mark.parametrize('prior,current,earlier,accepted', [
    ('frankfurter-ecb', 'frankfurter-ecb', False, False),
    ('ecb-xml', 'ecb-exr', False, False),
    ('frankfurter-ecb', 'ecb-xml', True, False),
    ('ecb-xml', 'ecb-xml', True, False),
    ('frankfurter-ecb', 'ecb-xml', False, True),
])
def test_saved_fixing_corrections_require_authority_and_order(tmp_path, clock, prior, current, earlier, accepted):
    from dataclasses import asdict
    from portfolio_app.market.acquisition import Coverage, Provenance

    args = (tmp_path, 2025, 'invented', 'SYN')
    def publish(provider, rate, start):
        data = observations('SYN', clock.day)
        source = Provenance(provider, 'ECB', 'Foreign units per EUR', clock.day+'T15:00:00Z',
                            Coverage(currency='USD'), started=start)
        fixings = {day: dict(effective=day, units_per_eur=rate)
                   for day in [data['start_date'], *data['distribution_dates'], data['end_date']]}
        data.update(original_currency='USD', fixing_source=asdict(source), fixings=fixings)
        jobs = Jobs()
        assert request_market(*args, jobs=jobs, force=True, download=lambda *a: data)
        jobs.run()

    day = clock.day
    publish(prior, '1.1', day+'T11:00:00Z')
    clock.day = '2026-01-03'
    publish(current, '1.2', (day if earlier else clock.day)+'T10:00:00Z')
    saved = read_market(*args)
    assert ('error' not in saved) == accepted
    assert saved['fixing_source']['provider'] == (current if accepted else prior)
    assert saved['fixings']['2025-01-02']['units_per_eur'] == ('1.2' if accepted else '1.1')


@pytest.mark.parametrize('before', ['none', 'failed', 'crossed'])
@pytest.mark.parametrize('after', ['success', 'failed'])
def test_pending_tax_conversion_reopens_once_after_an_ecb_release(tmp_path, monkeypatch, clock, before, after):
    from dataclasses import asdict
    from datetime import datetime, timezone
    from portfolio_app.market.acquisition import Coverage, Provenance
    from portfolio_app.taxes import tax_evidence as service

    clock.day = '2025-12-31'
    now = [datetime(2025, 12, 31, 14, 58, tzinfo=timezone.utc)]
    released = datetime(2025, 12, 31, 15, 15, tzinfo=timezone.utc)
    monkeypatch.setattr(service, '_now', lambda: now[0], raising=False)
    jobs = Jobs()
    calls = []
    first, end = '2025-01-02', clock.day

    def download(ticker, year):
        calls.append(ticker)
        if len(calls) == 2 and before != 'none':
            if before == 'crossed':
                now[0] = released
            raise TimeoutError
        if now[0] >= released and after == 'failed':
            raise TimeoutError
        close = end if now[0] >= released else '2025-12-30'
        data = market_from_frame(frame([(first, 100, 0, 0), (end, 300, 0, 0)]), 'USD', year, end,
                                 {first: {'USD': D(2)}, close: {'USD': D(3)}})
        return dict(data, ticker=ticker, fetched_on=end,
                    fixing_source=asdict(Provenance('ecb-xml', 'ECB', 'ECB daily reference, foreign units per EUR',
                        now[0].isoformat(), Coverage(currency='USD', first=first, last=close))),
                    fixings={first: dict(effective=first, units_per_eur='2'),
                             end: dict(effective=close, units_per_eur='3')})

    args = tmp_path, 2025, 'invented', 'SYN'

    def submit(**kwargs):
        return request_market(*args, jobs=jobs, download=download, **kwargs)

    assert submit()
    jobs.run()
    assert not submit()
    if before != 'none':
        assert submit(force=True)
        jobs.run()
        if before == 'failed':
            assert not submit()
        jobs = Jobs()  # A restart has no in-memory state from the failed attempt.
    now[0] = released
    if before != 'none':
        legacy = read_market(*args)
        legacy.pop('retry_after_fixing')
        assert not submit(cached=legacy)
        assert not submit(cached=dict(legacy, retry_after_fixing='2025-12-30T16:15:00+01:00'))
    assert submit(cached=read_market(*args))
    jobs.run()
    assert not submit()
    assert not submit(cached=read_market(*args))
    assert calls == ['SYN'] * (2 if before == 'none' else 3)
    result = read_market(*args)
    assert 'retry_after_fixing' not in result
    assert ('error' in result) == (after == 'failed')
    assert result['fixings'][end]['effective'] == (end if after == 'success' else '2025-12-30')
