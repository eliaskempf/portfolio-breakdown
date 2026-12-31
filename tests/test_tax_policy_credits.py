"""Synthetic distribution evidence, without real fund or user data."""
import csv
from datetime import date
from io import StringIO
from types import SimpleNamespace

import pytest

from portfolio_app.analytics.fundamentals import FundFee
from portfolio_app.interface.views.taxes import tax_sources, tax_ui
from portfolio_app.taxes.firds import Snapshot, archive_url
from portfolio_app.taxes.tax_evidence import prepare_inputs
from portfolio_app.taxes.tax_service import distribution_evidence


DAY = date(2025, 12, 27)
URL = archive_url(DAY)
FUND = SimpleNamespace(isin='SYNTHETIC001', instrument='SYNTHETIC001', ticker='SYN-A', current_price=None)
PRICES = dict(start_price='100', end_price='110', distributions='0', distribution_count=0)
FEE = FundFee(.002, URL, '2025-01-03', accumulating=True)


def automatic(*, fee=None, classification=None, profile=None):
    overrides = {'isin:' + FUND.isin: fee} if fee else {}
    reference = Snapshot(DAY, {FUND.isin: classification}) if classification else None
    return distribution_evidence(FUND, PRICES, overrides, year=2025, reference=reference, profile=profile)


def record(market, mode='Automatic', *, details=False):
    manual = dict(distribution_mode=mode)
    inputs = prepare_inputs(2025, manual, market)
    prepared = [(FUND, manual, market, inputs, None, ())]
    label = market['distribution_policy'] if mode == 'Automatic' else 'Manual policy'
    text = tax_ui._fund_csv([dict(Status=label)], [SimpleNamespace(key='Status')], prepared, False, details)
    row, = csv.DictReader(StringIO(text))
    return row


@pytest.mark.parametrize('which', ['private fee', 'profile', 'legacy', 'fee before agreement'])
def test_url_alone_does_not_establish_a_register_observation(which):
    if which == 'profile':
        market = automatic(profile=dict(policy='Accumulating', source=URL, as_of='2025-05-01'))
    elif which == 'legacy':
        market = dict(PRICES, distribution_policy='Accumulating', distribution_verified_on='2025-04-04',
                      distribution_source=URL)
    else:
        market = automatic(fee=FEE, classification='Accumulating' if which == 'fee before agreement' else None)
    assert record(market) == {'Status': 'Accumulating'}
    policy = record(market, details=True)['Distribution policy source']
    assert 'ESMA FIRDS' not in policy
    if which in ('private fee', 'fee before agreement'):
        assert 'Saved fund fee' in policy and '2025-01-03' in policy and URL not in policy


@pytest.mark.parametrize('classification', ['Accumulating', 'Distributing', 'Mixed', 'Conflict'])
def test_source_and_transformation_follow_automatic_policy_but_not_manual_choice(classification):
    market = automatic(classification=classification)
    for details in (False, True):
        row = record(market, details=details)
        assert 'ESMA FIRDS' in row['Status'] and 'derived' in row['Status']
        if details:
            assert URL in row['Distribution policy source'] and 'ESMA FIRDS' in row['Distribution policy source']
        else:
            assert list(row) == ['Status'] and URL not in row['Status']
        manual = record(market, mode='Manual total', details=details)
        assert 'FIRDS' not in str(manual) and URL not in str(manual)


def test_conflicting_register_and_private_fee_have_distinct_attribution_even_at_the_same_url():
    market = automatic(fee=FEE, classification='Distributing')
    assert market['distribution_policy'] == 'Conflict'
    row = record(market, details=True)
    policy = row['Distribution policy source']
    assert policy.count('ESMA FIRDS') == policy.count(URL) == 1
    assert policy.count('Saved fund fee') == 1
    assert '2025-01-03' in policy and str(DAY) in policy
    assert 'ESMA FIRDS' in row['Status']
    assert prepare_inputs(2025, {}, market).distributions is None


def test_newer_profile_does_not_inherit_the_rejected_register_credit():
    reference = Snapshot(date(2024, 12, 28), {FUND.isin: 'Distributing'})
    market = distribution_evidence(FUND, PRICES, {'isin:' + FUND.isin: FEE}, year=2025, reference=reference)
    assert market['distribution_policy'] == 'Accumulating'
    assert 'FIRDS' not in str(record(market, details=True))


def test_editor_distinguishes_private_sources_from_official_and_keeps_them_literal():
    from portfolio_app.interface.views.taxes.tax_editor import _source

    entries = tax_sources.policy_entries(automatic(fee=FEE, classification='Distributing'))
    private, register = [_source(*entry) for entry in entries]
    assert 'ESMA FIRDS' not in private and 'Saved fund fee' in private
    assert 'ESMA FIRDS' in register and URL in register
    source = '![Invented](https://example.invalid/invented)'
    fee = FundFee(.002, source, '2025-01-03', accumulating=True)
    entry, = tax_sources.policy_entries(automatic(fee=fee))
    assert '![' not in _source(*entry)
    assert source not in str(record(automatic(fee=fee), details=True))
