"""Portfolio selection never changes tax ownership or duplicates allowances."""
from decimal import Decimal as D
import pytest
from tax_sample import create_tax_sample
from portfolio_app.taxes.tax_service import candidates, result_for, combined
from portfolio_app.taxes.tax_evidence import load_inputs, evidence_key


def test_broker_groups_and_combined_sum(tmp_path):
    rows, journal = create_tax_sample(tmp_path)
    items = candidates(rows, journal, '2025-12-31')
    raw, _ = load_inputs(tmp_path)
    assert len(items) == 3
    results = [result_for(c, 2025, raw['funds'][evidence_key(2025, c.instrument)], {})[1] for c in items]
    gross, tax, count, total = combined(results, D(100))
    assert gross == D('442.75') and count == total == 3
    assert tax.taxable == D('309.925')
    assert tax.allowance_used == 100


def test_partial_result_is_counted_and_unknown_not_zero(tmp_path):
    rows, journal = create_tax_sample(tmp_path)
    item = candidates(rows, journal, '2025-12-31')[0]
    unknown = result_for(item, 2025, {}, {})[1]
    known = result_for(item, 2025, {'start_price': '100', 'end_price': '110', 'distribution_mode': 'Accumulating / no distributions'}, {})[1]
    _, _, count, total = combined([unknown, known])
    assert count == 1 and total == 2


def test_reviewed_lots_require_unchanged_history(tmp_path):
    rows, journal = create_tax_sample(tmp_path)
    item = candidates(rows, journal, '2025-12-31')[0]
    raw, _ = load_inputs(tmp_path)
    manual = raw['funds'][evidence_key(2025, item.instrument)]
    override = {'fingerprint': 'a'*64, 'lots': [{'quantity': '10', 'acquired': '2025-07-01'}]}
    assert result_for(item, 2025, manual, {}, override=override, fingerprint='b'*64)[1].gross is None
    assert result_for(item, 2025, manual, {}, override=override, fingerprint='a'*64)[1].gross == D('8.86')


def test_only_splits_within_the_calculation_year_need_price_reconciliation(tmp_path):
    from dataclasses import replace
    from portfolio_app.taxes.vorabpauschale import TaxLot
    rows, journal = create_tax_sample(tmp_path)
    item = candidates(rows, journal, '2025-12-31')[0]
    raw, _ = load_inputs(tmp_path)
    manual = raw['funds'][evidence_key(2025, item.instrument)]
    # Both inputs already use the units established by the earlier split.
    old = replace(item.holding, lots=(TaxLot(D(100), '2023-01-01'),),
                  splits=(('2024-06-01', D(2)),))
    assert result_for(replace(item, holding=old), 2025, manual, {})[1].gross == D('177.10')
    current = replace(old, splits=(('2025-06-01', D(2)),))
    assert result_for(replace(item, holding=current), 2025, manual, {})[1].gross is None


def test_verified_accumulating_policy_is_reused_without_manual_inputs(tmp_path, monkeypatch):
    from portfolio_app.analytics.fundamentals import FundFee
    from portfolio_app.taxes.tax_service import distribution_evidence
    rows, journal = create_tax_sample(tmp_path)
    item = candidates(rows, journal, '2025-12-31')[0]
    policy = FundFee(.001, 'https://example.invalid/invented-fund', '2025-01-01', accumulating=True)
    monkeypatch.setattr('portfolio_app.analytics.fundamentals.PUBLIC_FEES', {item.instrument: policy})
    market = distribution_evidence(item, {'start_price': '100', 'end_price': '110'})
    inputs, result, _ = result_for(item, 2025, {}, market)
    assert inputs.distributions == 0 and result.gross == D('177.10')
    assert market['distribution_source'] == policy.source
    # A verification timestamp is not the policy's effective-from date.
    assert distribution_evidence(item, {})['distribution_policy'] == 'Accumulating'


def test_private_policy_override_precedes_public_accumulation(tmp_path, monkeypatch):
    from portfolio_app.analytics.fundamentals import FundFee
    from portfolio_app.taxes.tax_service import distribution_evidence
    rows, journal = create_tax_sample(tmp_path)
    item = candidates(rows, journal, '2025-12-31')[0]
    policy = FundFee(.001, 'https://example.invalid/invented-fund', '2025-01-01', accumulating=True)
    monkeypatch.setattr('portfolio_app.analytics.fundamentals.PUBLIC_FEES', {item.instrument: policy})
    from dataclasses import replace
    assert not distribution_evidence(item, {}, {'isin:'+item.instrument: replace(policy, accumulating=False)})


@pytest.mark.parametrize('year', [2018, 2020, 2023, 2025, 2026])
def test_policy_verification_date_does_not_gate_calculation_year(tmp_path, monkeypatch, year):
    from dataclasses import replace
    from portfolio_app.analytics.fundamentals import FundFee
    from portfolio_app.taxes.tax_service import distribution_evidence
    from portfolio_app.taxes.vorabpauschale import TaxLot
    rows, journal = create_tax_sample(tmp_path)
    item = candidates(rows, journal, '2025-12-31')[0]
    item = replace(item, holding=replace(item.holding, lots=(TaxLot(D(100), '2010-01-01'),)))
    policy = FundFee(.001, 'https://example.invalid/invented-policy', '2026-01-01', accumulating=True)
    monkeypatch.setattr('portfolio_app.analytics.fundamentals.PUBLIC_FEES', {item.instrument: policy})
    evidence = distribution_evidence(item, {'start_price': '100', 'end_price': '110'})
    assert result_for(item, year, {}, evidence)[1].gross > 0
    assert result_for(item, year, {'distribution_mode': 'Manual total', 'distributions': '10'}, evidence)[1].gross == 0
    # A different share class without policy evidence must remain unknown.
    other = replace(item, instrument='SYNTHETIC-UNCLASSIFIED')
    unknown = distribution_evidence(other, {'start_price': '100', 'end_price': '110'})
    assert result_for(other, year, {}, unknown)[1].gross is None


def test_year_evidence_overrides_assumptions_but_never_explicit_payout_modes(tmp_path):
    from datetime import date
    from portfolio_app.taxes.firds import Snapshot
    from portfolio_app.taxes.tax_service import distribution_evidence
    rows, journal = create_tax_sample(tmp_path)
    item = candidates(rows, journal, '2025-12-31')[0]
    prices = {'start_price': '100', 'end_price': '110', 'distributions': '0', 'distribution_count': 0}
    profile = dict(as_of='2026-01-01', policy='Accumulating', source='https://example.invalid/profile')
    assumed = distribution_evidence(item, prices, year=2025, profile=profile)
    assert assumed['policy_assumed'] and result_for(item, 2025, {}, assumed)[0].distributions == 0
    history = Snapshot(date(2025, 12, 27), {item.instrument: 'Distributing'})
    market = distribution_evidence(item, prices, year=2025, reference=history, profile=profile)
    assert not market['policy_assumed']
    assert result_for(item, 2025, {}, market)[1].issues == ('Distributing fund · annual distributions missing',)
    for mode, value in [('Unknown', None), ('Market history', 0), ('Manual total', 2),
                        ('Accumulating / no distributions', 0), ('Distributing', 2)]:
        manual = {'distribution_mode': mode, 'distributions': '2'}
        assert result_for(item, 2025, manual, market)[0].distributions == value
    profile['as_of'] = '2025-06-01'
    conflict = distribution_evidence(item, prices, year=2025, reference=history, profile=profile)
    assert len(conflict['conflicting_sources']) == 2
    assert result_for(item, 2025, {}, conflict)[1].issues == ('Conflicting payout policies · review share class',)
    paid = dict(conflict, distribution_count=1, distributions='1')
    assert result_for(item, 2025, {}, paid)[1].gross is None
    assert result_for(item, 2025, {'distribution_mode': 'Distributing'}, paid)[0].distributions == 1


def test_listing_match_and_exact_german_class_only(tmp_path):
    from datetime import date
    from dataclasses import replace
    from portfolio_app.funds.etf import FundSnapshot
    from portfolio_app.funds.etf_discovery import share_class_summary
    from portfolio_app.taxes.tax_service import distribution_evidence, issuer_profiles
    from test_etf_discovery import invented_isin
    rows, journal = create_tax_sample(tmp_path)
    rows['isin'] = ''
    rows['name'] = 'Invented equity ETF (Acc)'
    isin = invented_isin(111)
    summary = share_class_summary(isin, 'https://example.invalid', 'Distributing', 'Aktienfonds')
    fund = FundSnapshot('invented', 'Invented', isin, ('SYN-A',), date(2025, 1, 1), '',
                        rows, provider='Xtrackers', asset_class='equity', summaries=summary)
    def alpha(*funds):
        return next(c for c in candidates(rows, journal, '2025-12-31', funds) if c.ticker == 'SYN-A')
    item = alpha(fund)
    assert item.isin == isin and item.key == alpha().key
    assert not alpha(fund, replace(fund, isin=invented_isin(112))).isin
    assert not distribution_evidence(item, {}, year=2025)
    for other in (replace(fund, proxy_source='proxy'), replace(fund, provider='manual'),
                  replace(fund, isin=invented_isin(112))):
        assert not issuer_profiles([other])
    profile = issuer_profiles([fund])[isin]
    market = distribution_evidence(item, {}, year=2025, profile=profile)
    assert market['distribution_policy'] == 'Distributing' and market['exemption'] == D('.3')
    assert result_for(item, 2025, {'exemption': '0'}, market)[0].exemption == 0
    assert result_for(item, 2025, {'distribution_mode': 'Unknown'}, market)[0].exemption == D('.3')
    for category in ('equity', None, 'Unknown'):
        other = dict(profile, german_tax_category=category)
        assert 'exemption' not in distribution_evidence(item, {}, year=2025, profile=other)
