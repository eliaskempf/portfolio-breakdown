"""Tax attribution follows the selected evidence, including manual zeroes."""
from decimal import Decimal
from types import SimpleNamespace

import pytest

from portfolio_app.interface.views.taxes.tax_sources import export_sources, merge_market, observation_source, quote_label
from portfolio_app.taxes.tax_evidence import prepare_inputs


def history(**overrides):
    record = dict(start_price='101', start_date='2025-01-03', end_price='115', end_date='2025-12-30',
        distributions='0.5', distribution_dates=['2025-04-04', '2025-06-02'], distribution_count=2,
        original_currency='USD', price_source=dict(origin='Invented provider', provider='invented',
            retrieved='2026-01-06T09:00:00Z'),
        fixing_source=dict(origin='ECB', provider='ecb-xml', retrieved='2026-01-06T10:00:00Z'),
        fixings={'2025-01-03': {'effective': '2025-01-02'}, '2025-04-04': {'effective': '2025-04-04'},
                 '2025-06-02': {'effective': '2025-05-30'}, '2025-12-30': {'effective': '2025-12-30'}})
    return dict(record, **overrides)


def sources(market, *, forecast=False, price=None, **manual):
    item = SimpleNamespace(current_price=price, quote_date='2025-12-17')
    inputs = prepare_inputs(2025, manual, market, forecast=forecast, current_price=price)
    return export_sources(item, manual, market, inputs, forecast)


def test_basiszins_credit_is_independent_of_the_fx_publisher_and_delivery():
    from portfolio_app.taxes.vorabpauschale import RULES

    record = sources(merge_market({}, history()))
    assert record['Basiszins source'] == 'Source: Deutsche Bundesbank · ' + RULES[2025].source
    assert 'ECB' in record['Year-start price source'] and 'Bundesbank' not in record['Year-start price source']


@pytest.mark.parametrize('side', ['start', 'end'])
def test_observation_date_and_publisher_follow_the_selected_endpoint(side):
    field = side + '_price'
    stamp = side + '_date'
    recorded = dict(start_price='100', start_date='2025-01-02', end_price='110', end_date='2025-12-29',
                    source='Recorded EUR price observations')
    market = merge_market(recorded, history(**{field: None, 'distributions': None}))
    assert market[field] == recorded[field] and market[stamp] == recorded[stamp]
    assert observation_source(market, field) == 'Recorded EUR close · ' + recorded[stamp]
    assert sources(market)['Payout source'] == 'Unavailable'
    remaining = observation_source(market, 'start_price' if side == 'end' else 'end_price')
    assert 'Invented provider' in remaining and 'ECB reference date' in remaining
    assert '2025-06-02' not in remaining
    failed = merge_market(recorded, {'error': 'Unavailable'})
    assert observation_source(failed, field) == 'Recorded EUR close · ' + recorded[stamp]


def test_prices_payouts_and_classification_use_independent_dated_evidence():
    from portfolio_app.taxes.tax_service import PolicyOrigin

    market = merge_market({}, history(distribution_policy='Distributing',
        distribution_origin=PolicyOrigin.FIRDS,
        distribution_verified_on='2025-05-01', distribution_source='https://firds.esma.europa.eu/invented',
        exemption=Decimal('.30'), exemption_checked='2025-01-06', exemption_source='https://example.invalid/profile'))
    # Legacy Automatic drafts may carry an unused amount.
    details = sources(market, distributions='42', source='private text')
    start = details['Year-start price source']
    assert 'Converted from USD to EUR' in start and '2025-01-03 · ECB reference date 2025-01-02' in start
    assert '2026-01-06T09:00:00Z' in start and '2026-01-06T10:00:00Z' in start
    assert '2025-04-04' not in start
    payouts = details['Payout source']
    assert '2025-04-04 · ECB reference date 2025-04-04' in payouts
    assert '2025-06-02 · ECB reference date 2025-05-30' in payouts
    assert '2025-01-03' not in payouts and 'FIRDS' not in payouts
    assert 'ESMA FIRDS' in details['Distribution policy source']
    assert 'https://example.invalid/profile' in details['Teilfreistellung source']
    assert 'private text' not in repr(details)
    manual = sources(market, start_price='101', end_price='115', payout_override='0', exemption='0')
    for key in ('Year-start price source', 'Year-end price source', 'Payout source', 'Teilfreistellung source'):
        assert manual[key] == 'Manually set'
    assert manual['Distribution policy source'] == details['Distribution policy source']


def test_failed_market_check_only_qualifies_downloaded_fields_in_source_exports():
    recorded = dict(end_price='110', end_date='2025-12-29')
    downloaded = history(end_price=None)
    original = merge_market(recorded, downloaded)
    failed = merge_market(recorded, dict(downloaded, failed_on='2026-01-08', error='private text'))
    before, after = sources(original), sources(failed)
    for column in ('Year-start price source', 'Payout source'):
        assert after[column] == before[column] + ' · Saved observation · refresh failed 2026-01-08'
    assert 'private text' not in repr(after)
    assert after['Year-end price source'] == before['Year-end price source'] == 'Recorded EUR close · 2025-12-29'
    assert observation_source(failed, 'start_price', display=True) == observation_source(original, 'start_price', display=True)
    assert sources(failed, start_price='150')['Year-start price source'] == 'Manually set'
    assert 'refresh failed' not in sources(failed, forecast=True, price='105')['Year-end price source']


def test_legacy_eur_cache_does_not_imply_conversion_or_invent_fixing_dates():
    old = dict(start_price='100', start_date='2025-01-03', source='Yahoo unadjusted market history; ECB reference FX')
    eur = sources(merge_market({}, dict(old, original_currency='EUR')))['Year-start price source']
    assert 'ECB' not in eur and 'Yahoo Finance' in eur
    usd = sources(merge_market({}, dict(old, original_currency='USD')))['Year-start price source']
    assert 'ECB · Reference date unavailable' in usd
    assert '2025-01-03' in usd
    unspecified = observation_source(merge_market({}, dict(old, source=None)), 'start_price')
    assert 'Yahoo' not in unspecified and 'ECB' not in unspecified


def test_forecast_uses_current_eur_quote_and_qualifies_additional_payouts():
    market = merge_market({}, history())
    market['quote_label'] = quote_label(dict(price_status='manual', import_source='snapshot'))
    result = sources(market, forecast=True, price='105', expected_distributions='1')
    assert result['Year-end price source'] == 'Imported portfolio price · 2025-12-17'
    assert 'Invented provider' in result['Payout source'] and 'Additional expected payouts' in result['Payout source']
    override = sources(market, forecast=True, price='105', end_price='105')
    assert override['Year-end price source'] == 'Manually set'
    assert 'Imported' not in sources(market, price='105')['Year-end price source']


def test_absence_policy_and_manual_distribution_assumptions_are_distinct():
    empty = merge_market({}, history(distributions='0', distribution_count=0, distribution_dates=[]))
    assert sources(empty)['Payout source'] == 'Unavailable'
    assert sources(empty, distribution_mode='Market history')['Payout source'] == 'Zero payouts assumed'
    assert sources(empty, distribution_mode='Manual total', distributions='0')['Payout source'] == 'Manually set'
    accumulating = dict(empty, distribution_policy='Accumulating', distribution_source='private note',
                        distribution_verified_on='2024-06-03')
    details = sources(accumulating)
    assert details['Payout source'] == 'Accumulating · payouts €0'
    assert details['Distribution policy source'] == 'Accumulating · 2024-06-03 · Saved fund profile'
    assert sources(accumulating, payout_override='1')['Payout source'] == 'Unavailable'


@pytest.mark.parametrize('listing', ['NEW', ''])
def test_recorded_history_excludes_a_different_listing_without_changing_user_evidence(listing):
    from portfolio_app.performance.history_observations import Observation, ObservationStore
    from portfolio_app.taxes.tax_service import observation_market

    candidate = SimpleNamespace(holding=SimpleNamespace(positions=('fixture',), splits=()), ticker=listing)
    downloaded = 'Yahoo Close, split normalization reversed'
    entries = [
        Observation('one', 'price', 'fixture', '2025-01-02', Decimal(100), 'EUR', listing='OLD', source=downloaded),
        Observation('two', 'price', 'fixture', '2025-12-30', Decimal(125), 'EUR', listing='NEW', source=downloaded),
    ]

    def build():
        return merge_market(observation_market(candidate, ObservationStore(tuple(entries)), 2025, '2025-12-31'), {})

    market = build()
    assert market.get('start_price') is None
    if listing:
        assert market['end_price'] == '125'
        assert observation_source(market, 'end_price') == 'Recorded EUR close · NEW · Yahoo Finance · 2025-12-30'
    else:
        assert market.get('end_price') is None
    entries.append(Observation('three', 'price', 'fixture', '2025-01-03', Decimal(110), 'EUR'))
    market = build()
    assert market['start_price'] == '110'
    assert observation_source(market, 'start_price') == 'Recorded EUR close · Manually set · 2025-01-03'
    assert entries[0].listing == 'OLD' and entries[1].amount == Decimal(125)


def test_same_day_disagreement_in_depot_requires_review_and_keeps_private_notes_out():
    from portfolio_app.performance.history_observations import Observation, ObservationStore
    from portfolio_app.taxes.tax_service import observation_market

    observations = ObservationStore(tuple(Observation(str(i), 'price', p, date, Decimal(n), 'EUR',
        source='private note') for i, (p, date, n) in enumerate((
            ('a', '2025-01-02', 100), ('b', '2025-01-02', 101), ('a', '2025-12-30', 103)))))
    for positions in (('a', 'b'), ('b', 'a')):
        candidate = SimpleNamespace(holding=SimpleNamespace(positions=positions, splits=()), ticker='SYN')
        market = merge_market(observation_market(candidate, observations, 2025, '2025-12-31'), {})
        assert market.get('start_price') is None and market['end_price'] == '103'
        assert 'private note' not in observation_source(market, 'end_price')


@pytest.mark.parametrize(('status', 'label'), [
    ('cached fallback', 'Saved market price (refresh failed)'),
    ('stale', 'Stale market price'),
    ('cached', 'Cached market price'),
    ('fresh', 'Latest market price'),
])
def test_forecast_price_origin_and_failed_refresh_survive_normal_valuation(status, label):
    import pandas as pd
    from datetime import datetime, timezone
    from portfolio_app.market.acquisition import Failure, Provenance
    from portfolio_app.market.prices import PriceResult, Quote
    from portfolio_app.portfolio.valuation import value_holdings
    from portfolio_app.interface.views.taxes.tax_sources import quote_evidence

    assert quote_label(dict(price_status=status)) == label
    now = datetime(2025, 12, 17, tzinfo=timezone.utc)
    source = Provenance('alt', 'Invented exchange', 'close', now.isoformat(), fallback=Failure.TEMPORARY)
    prices = SimpleNamespace(now=lambda: now, price=lambda *a, **k: PriceResult(Quote(105, 'EUR', now, source), status))
    valued = value_holdings(pd.DataFrame([dict(position_id='first', shares=1., ticker='SYN')]), prices)
    quote = valued.to_dict('records')[0]
    market = quote_evidence(quote, valued)
    result = sources(market, forecast=True, price='105')['Year-end price source']
    assert label in result and 'Invented exchange' in result and 'alt' in result
    assert 'Backup source' in result and now.isoformat() in result
    assert 'Invented' not in repr(quote_evidence(dict(quote, price_status='manual'), valued))
    assert sources(market, forecast=True, price='105', end_price='105')['Year-end price source'] == 'Manually set'


def test_tax_field_help_names_the_actual_fx_delivery_when_used():
    market = merge_market({}, history())
    for provider, name in [('ecb-xml', 'ECB XML'), ('ecb-exr', 'ECB EXR'),
                           ('nbb-stat', 'National Bank of Belgium (NBB.Stat)'),
                           ('datahub-ecb', 'DataHub Core'),
                           ('bundesbank-ecb-basket', 'Deutsche Bundesbank'),
                           ('frankfurter-ecb-basket', 'Frankfurter'),
                           ('bundesbank-ecb', 'Deutsche Bundesbank'), ('frankfurter-ecb', 'Frankfurter')]:
        market['fixing_source'].update(provider=provider,
                                       fallback='temporarily unavailable' if provider != 'ecb-xml' else None)
        label = observation_source(market, 'start_price', display=True)
        assert name in label and market['fixing_source']['retrieved'] in label
        assert ('Backup source' in label) == (provider != 'ecb-xml')
        original = dict(market, original_currency='EUR')
        assert name not in observation_source(original, 'start_price', display=True)
        assert provider in observation_source(market, 'start_price')


@pytest.mark.parametrize('display', [True, False])
@pytest.mark.parametrize('provider, credit', [
    ('bundesbank-ecb', 'Deutsche Bundesbank'),
    ('bundesbank-ecb-basket', 'Deutsche Bundesbank'),
    ('nbb-stat', 'National Bank of Belgium (NBB.Stat)'),
    ('datahub-ecb', 'DataHub Core'),
])
def test_conversion_credit_and_unrounded_divisor_follow_the_selected_event(display, provider, credit):
    market = merge_market({}, history())
    market['fixing_source'].update(provider=provider, fallback='temporarily unavailable')
    market['fixings']['2025-01-03']['units_per_eur'] = '1.2040'
    market['fixings']['2025-04-04']['units_per_eur'] = '1.1789'
    market['fixings']['2025-06-02']['units_per_eur'] = '1.1500'
    price = observation_source(market, 'start_price', display=display)
    assert 'Source: ECB statistics.' in price and credit in price
    if provider == 'datahub-ecb':
        for expected in ('Rufus Pollock', 'https://datahub.io/core/euro-exchange-rates',
                         'CC BY 4.0', 'https://creativecommons.org/licenses/by/4.0/',
                         'Selected observations, rates unchanged.'):
            assert expected in price
    else:
        assert 'Source: ' + credit in price
    assert 'Backup source' in price and 'Divided by 1.2040 USD per EUR' in price
    assert '1.1789' not in price and '1.1500' not in price
    payouts = observation_source(market, 'distributions', display=display)
    assert '1.1789 USD per EUR' in payouts and '1.1500 USD per EUR' in payouts and '1.2040' not in payouts
    euros = observation_source(dict(market, original_currency='EUR'), 'start_price', display=display)
    assert '1.2040' not in euros and 'ECB' not in euros and credit not in euros
    assert sources(market, start_price='101')['Year-start price source'] == 'Manually set'
    market['fixing_source'].update(provider='ecb-exr', fallback=None)
    direct = observation_source(market, 'start_price', display=display)
    assert 'Source: ECB statistics.' in direct and credit not in direct and 'Backup source' not in direct
