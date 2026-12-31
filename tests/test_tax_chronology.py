"""Only successive verified observations can replace saved annual evidence."""
from dataclasses import asdict

import pytest

from portfolio_app.market.acquisition import Coverage, Provenance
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
