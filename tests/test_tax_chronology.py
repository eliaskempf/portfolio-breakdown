"""Only successive verified observations can replace saved annual evidence."""
from dataclasses import asdict

import pytest

from portfolio_app.market.acquisition import Coverage, Provenance
from portfolio_app.market.contracts import Basis
from portfolio_app.market.feeds import BUNDESBANK, ECB_XML
from portfolio_app.taxes.tax_evidence import cache_path, read_market, request_market
from test_tax_evidence import Jobs, clock, observations  # noqa: F401


def converted(day, *, provider=ECB_XML, minute=20, units='2'):
    data = observations('SYN', day)
    source = Provenance(provider.id, provider.origin, 'Foreign units per EUR', day+'T11:00:00Z',
                        Coverage(currency='USD'), started=day+f'T10:{minute:02d}:00Z')
    uses = {d: dict(effective=d, units_per_eur=units)
            for d in [data['start_date'], *data['distribution_dates'], data['end_date']]}
    return dict(data, original_currency='USD', fixing_source=asdict(source), fixings=uses)


def submit(args, data):
    def download(*_):
        if data is None:
            raise OSError('Synthetic outage')
        return data

    jobs = Jobs()
    assert request_market(*args, force=True, jobs=jobs, download=download)
    jobs.run()
    return read_market(*args)


def priced(day, price_minute, fixing_minute, **kwargs):
    data = converted(day, minute=fixing_minute, **kwargs)
    prices = Provenance('yahoo', 'Yahoo Finance', Basis.ACTIONS, day+'T11:00:00Z',
                        Coverage(currency='USD', venue='NMS', zone='America/New_York'),
                        started=day+f'T10:{price_minute:02d}:00Z')
    return dict(data, price_source=asdict(prices))


@pytest.mark.parametrize('which', ['fixing', 'mirror', 'prices', 'unattributed'])
def test_older_identical_observations_do_not_roll_back_tax_evidence(tmp_path, clock, which):
    args = (tmp_path, 2025, 'invented', 'SYN')
    first = submit(args, priced(clock.day, 20, 20))
    if which == 'prices':
        older = priced(clock.day, 0, 30)
    elif which == 'unattributed':
        older = converted(clock.day, minute=30)
    else:
        older = priced(clock.day, 30, 0, provider=BUNDESBANK if which == 'mirror' else ECB_XML)
    second = submit(args, older)
    assert second.pop('failed_on') == clock.day and second.pop('error') and second == first
    change = priced(clock.day, 10, 30) if which == 'prices' else priced(clock.day, 30, 10, units='1')
    third = submit(args, dict(change, end_price='105'))
    assert third.pop('failed_on') == clock.day and third.pop('error') and third == first
    revised = submit(args, dict(priced(clock.day, 40, 40, units='1'), end_price='105'))
    assert 'error' not in revised and revised['end_price'] == '105'


@pytest.mark.parametrize('field', ['price_source', 'fixing_source'])
def test_matching_receipt_advances_both_tax_clocks_before_an_older_correction(tmp_path, clock, field):
    args = (tmp_path, 2025, 'invented', 'SYN')
    submit(args, priced(clock.day, 0, 0))
    latest = submit(args, priced(clock.day, 20, 20))
    assert latest[field]['started'] == clock.day + 'T10:20:00Z'
    other = priced(clock.day, 30, 30, units='1')
    other[field]['started'] = clock.day + 'T10:10:00Z'
    third = submit(args, dict(other, end_price='105'))
    assert third.pop('failed_on') == clock.day and third.pop('error') and third == latest


@pytest.mark.parametrize('unit,accepted', [('GBX', True), ('GBP', False)])
def test_pence_alias_does_not_change_the_filed_listing_or_its_scale(tmp_path, clock, unit, accepted):
    args = (tmp_path, 2025, 'invented', 'SYN')

    def london(currency, minute):
        data = priced(clock.day, minute, minute)
        data['original_currency'] = 'GBP'
        data['fixing_source']['coverage']['currency'] = 'GBP'
        data['price_source']['coverage'].update(currency=currency, venue='LSE', zone='Europe/London')
        return data

    assert 'error' not in submit(args, london('GBp', 10))
    after = submit(args, london(unit, 20))
    assert ('error' not in after) == accepted
    assert after['price_source']['coverage']['currency'] == (unit if accepted else 'GBp')


@pytest.mark.parametrize('field,value', [('venue', 'LSE'), ('zone', ''), ('currency', 'EUR')])
def test_price_refresh_retains_the_original_listing_identity(tmp_path, clock, field, value):
    args = (tmp_path, 2025, 'invented', 'SYN')
    first = submit(args, priced(clock.day, 20, 20))
    other = priced(clock.day, 30, 30)
    other['price_source']['coverage'][field] = value
    updated = submit(args, other)
    assert updated.pop('failed_on') == clock.day and updated.pop('error') and updated == first


@pytest.mark.parametrize('outage', [False, True])
def test_future_failure_stamp_cannot_hide_or_erase_a_prior_fixing(tmp_path, clock, outage):
    args = (tmp_path, 2025, 'invented', 'SYN')
    first = submit(args, converted(clock.day))
    clock.day = '2026-01-03'
    assert submit(args, None)['failed_on'] == clock.day
    clock.day = '2026-01-02'
    assert read_market(*args) == first
    later = None if outage else converted(clock.day, provider=BUNDESBANK, units='1')
    result = submit(args, later)
    assert result.pop('failed_on') == clock.day and result.pop('error') and result == first
    clock.day = '2026-01-03'
    assert read_market(*args)['fixings'] == first['fixings']


@pytest.mark.parametrize('legacy', [False, True])
@pytest.mark.parametrize('queued', [False, True])
def test_future_success_is_held_without_network_or_replacement(tmp_path, clock, legacy, queued):
    args = (tmp_path, 2025, 'invented', 'SYN')
    first = submit(args, converted(clock.day))
    path = cache_path(*args)
    if legacy:
        path = path.rename(cache_path(*args[:-1]))
    before = path.read_bytes()
    jobs = Jobs()
    if not queued:
        clock.day = '2026-01-01'
    assert request_market(*args, jobs=jobs, force=True, cached={}, download=lambda *_: pytest.fail('future')) == queued
    clock.day = '2026-01-01'
    if queued:
        jobs.run()
    assert not read_market(*args) and not jobs.queued and path.read_bytes() == before
    assert cache_path(*args).exists() is not legacy
    clock.day = '2026-01-02'
    assert read_market(*args) == first
