"""Synthetic futures products sharing a single, reconciled broker balance."""
from dataclasses import replace
from decimal import Decimal

import pandas as pd
import pytest

from portfolio_app.derivatives.derivative_types import ContractSpec, PriceObservation
from portfolio_app.derivatives.futures_investments import assign_investment, investment_positions
from portfolio_app.derivatives.investment_presentation import investment_exposure, investment_risk_positions
from portfolio_app.exposure.exposure_presentation import exposure_positions
from portfolio_app.exposure.portfolio_exposure import calculate_portfolio_exposure
from portfolio_app.ledger.account_journal import (
    Event, InvestmentSpec, PositionSpec, append_event, journal_from_dict, journal_to_dict,
    load_journal, save_journal,
)
from portfolio_app.ledger.futures_strategy import (
    FuturesStrategy, combine_investments, split_strategy, update_strategy,
)
from portfolio_app.portfolio.actual_portfolio import journal_positions
from portfolio_app.portfolio.allocation import Allocation, Bucket
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.portfolio import prepare_portfolio
from portfolio_app.portfolio.positions import read_snapshot
from test_futures_investments import grouped

FIRST = 'investment:synthetic'
POOL = FuturesStrategy('strategy:pair', 'Invented pair', (FIRST, 'second'), '2026-01-03', 'one')


def pair(tmp_path):
    service, journal, first = grouped(tmp_path, capital=10000)
    other = ContractSpec('OTHER', first.expiry, 'EUR', 10, 1)
    journal = replace(journal, contracts=(first, other), positions=(
        replace(journal.positions[0], bucket_id='one'), PositionSpec('q', 'a', other.id, 'two')))
    journal = append_event(journal, Event('sell', '2026-01-02', 'trade', position_id='q', quantity=-1, price=800))
    journal = assign_investment(journal, InvestmentSpec('second', 'Other index', 'a', 'EUR', 5000, 5000), ['q'])
    raw = journal_positions(prepare_portfolio(read_snapshot(tmp_path/'holdings.csv').holdings, service),
                            journal, service, marks={'p': PriceObservation(first.id, '2026-01-03', Decimal(1050)),
                                                    'q': PriceObservation(other.id, '2026-01-03', Decimal(810))})
    return raw, journal


def test_strategy_keeps_capital_exposure_and_risk_separate(tmp_path):
    raw, journal = pair(tmp_path)
    assert 'strategies' not in journal_to_dict(journal)
    assert journal_from_dict(journal_to_dict(journal)) == journal
    combined = combine_investments(journal, POOL)
    display = investment_positions(raw, combined)
    pool = display[display.position_id == POOL.id]
    assert len(display) == 2
    assert pool.current_value_reporting.item() == 15892
    assert pool.unrealized_gain_reporting.item() == 892
    assert pool.return_pct.isna().all()
    assert pool.contracts.isna().all()
    assert display.current_value_reporting.sum() == raw.current_value_reporting.sum() == 20892
    products = display.attrs['strategy_products'][POOL.id]
    assert [i['unrealized_gain_reporting'] for i in products] == [992, -100]
    assert [i['contracts'] for i in products] == [2, -1]
    expanded = investment_risk_positions(pool, raw)
    assert expanded.current_value_reporting.sum() == 15892
    assert set(expanded.position_id) >= {'p', 'q'}
    config = Allocation((Bucket('one', 'One'), Bucket('two', 'Two')))
    result = investment_exposure(calculate_portfolio_exposure(raw, allocation=config), display)
    assert result.capital.value.sum() == 20892
    assert result.exposures.set_index('source_position_id').loc['second', 'bucket_id'] == 'two'
    market = exposure_positions(display, result).set_index('position_id')
    assert POOL.id not in market.index
    assert market.loc[FIRST, 'current_value_reporting'] == 21000
    assert market.loc['second', 'current_value_reporting'] == -8100
    assert combined.events == journal.events


def test_funding_and_split_reconcile_after_reload(tmp_path):
    raw, before = pair(tmp_path)
    journal = combine_investments(before, POOL)
    updated = update_strategy(journal, POOL.id, name=POOL.name, bucket_id='one', amount=5000, day='2026-01-04')
    save_journal(tmp_path, updated, None)
    reloaded, revision = load_journal(tmp_path)
    assert reloaded == updated
    display = investment_positions(raw, reloaded)
    assert display.current_value_reporting.tolist() == [20892]
    assert display.unrealized_gain_reporting.item() == 892
    with pytest.raises(DataError, match='unallocated'):
        update_strategy(updated, POOL.id, name=POOL.name, bucket_id='one', amount=1, day='2026-01-04')
    with pytest.raises(DataError, match='add up'):
        split_strategy(updated, POOL.id, '2026-01-04', {FIRST: 10000, 'second': 5000})
    reduced = update_strategy(updated, POOL.id, name=POOL.name, bucket_id='one', amount=-2000, day='2026-01-05')
    split = split_strategy(reduced, POOL.id, '2026-01-06', {FIRST: 10000, 'second': 8000})
    assert split.events == before.events
    save_journal(tmp_path, split, revision)
    assert load_journal(tmp_path)[0] == split
    assert not split.active_strategies
    separate = investment_positions(raw, split)
    assert separate.current_value_reporting.sum() == 20892
    assert separate.set_index('position_id').loc['second', 'current_value_reporting'] == 7900


def test_pool_validation_and_missing_inputs(tmp_path):
    raw, before = pair(tmp_path)
    journal = combine_investments(before, POOL)
    with pytest.raises(DataError, match='already belongs'):
        combine_investments(journal, replace(POOL, id='other'))
    with pytest.raises(DataError, match='existing contract'):
        combine_investments(before, replace(POOL, members=(FIRST, 'missing')))
    with pytest.raises(DataError, match='same account'):
        replace(journal, investments=(before.investments[0], replace(before.investments[1], currency='GBP')))
    with pytest.raises(DataError, match='shared'):
        assign_investment(journal, replace(journal.investments[0], allocated_capital=9999), ['p'])
    raw.loc[raw.position_id == 'p', 'current_value_reporting'] = float('nan')
    display = investment_positions(raw, journal).set_index('position_id')
    assert pd.isna(display.loc[POOL.id, 'current_value_reporting'])
    assert display.attrs['strategy_products'][POOL.id][1]['unrealized_gain_reporting'] == -100


def test_create_edit_and_split_in_normal_app(tmp_path):
    from test_accounts_ui import launch_actual
    from test_ui import activate, by_label
    from list_helpers import list_data
    _, journal = pair(tmp_path)
    save_journal(tmp_path, journal, None)
    app = launch_actual(tmp_path)
    activate(app, 'Futures')
    by_label(app.button, 'Combine investments').click().run()
    by_label(app.multiselect, 'Combine with').set_value(['second']).run()
    by_label(app.text_input, 'Strategy name').set_value('Combined example').run()
    by_label(app.button, 'Review strategy').click().run()
    assert load_journal(tmp_path)[0] == journal
    by_label(app.button, 'Save strategy').click().run()
    assert not app.exception
    grouped_journal = load_journal(tmp_path)[0]
    strategy = grouped_journal.active_strategies[0]
    assert by_label(app.metric, 'Strategy value').value == '€14,992.00'
    activate(app, 'Overview')
    assert not app.exception
    data = list_data(app, 'Positions')
    assert [r['id'] for r in data['children'][strategy.id]] == [FIRST, 'second']
    assert all(r['value'] is None for r in data['children'][strategy.id])
    activate(app, 'Positions')
    assert not app.exception
    assert len(list_data(app, 'Positions')['children'][strategy.id]) == 2
    activate(app, 'Futures')
    by_label(app.button, 'Edit strategy').click().run()
    by_label(app.text_input, 'Funding change (EUR)').set_value('1000').run()
    by_label(app.button, 'Review strategy').click().run()
    by_label(app.button, 'Save strategy').click().run()
    assert not app.exception
    assert by_label(app.metric, 'Strategy value').value == '€15,992.00'
    by_label(app.selectbox, 'Strategy action').set_value('Separate positions').run()
    by_label(app.text_input, 'Other index (EUR)').set_value('6000').run()
    by_label(app.button, 'Review strategy').click().run()
    by_label(app.button, 'Save strategy').click().run()
    assert not app.exception
    assert not load_journal(tmp_path)[0].active_strategies


def observations(prices):
    from portfolio_app.performance.history_observations import Observation, ObservationStore
    return ObservationStore(tuple(
        Observation(f'{p}-{stamp}', 'price', p, stamp, price, 'EUR')
        for stamp, first, second in prices
        for p, price in (('p', first), ('q', second)) if price is not None
    ))


def test_strategy_flow_boundaries_and_relative_comparison(tmp_path):
    from portfolio_app.performance.strategy_performance import strategy_performance
    _, journal = pair(tmp_path)
    pool = replace(POOL, start='2026-01-02')
    journal = combine_investments(journal, pool)
    journal = update_strategy(journal, pool.id, name=pool.name, bucket_id='one', amount=2000, day='2026-01-04')
    journal = update_strategy(journal, pool.id, name=pool.name, bucket_id='one', amount=-1000, day='2026-01-05')
    marks = observations([('2026-01-02', 1000, 800), ('2026-01-03', 1050, 800),
                          ('2026-01-04', 1050, 810), ('2026-01-05', 1100, 810)])
    result = strategy_performance(journal, journal.active_strategies[0], marks, '2026-01-05', '.25')
    assert result.gain == 1900
    assert result.twr == pytest.approx((1+1000/14992) * (1+900/17992) - 1)
    assert sum(float(p.contribution_pp) for p in result.products) == pytest.approx(100*result.twr)
    assert result.products[0].gain == 2000
    assert result.products[0].average_target == Decimal(62000) / 12
    assert result.products[1].gain == -100
    assert float(result.products[1].relative_pct) == pytest.approx(-100*100/(24100/12))
    assert result.xirr is not None
    no_flow_mark = observations([('2026-01-02', 1000, 800), ('2026-01-05', 1100, 810)])
    limited = strategy_performance(journal, journal.active_strategies[0], no_flow_mark, '2026-01-05', '.25')
    assert limited.gain == 1900
    assert limited.twr is None and limited.xirr == result.xirr
    assert limited.products[0].relative_pct is None


def test_comparison_uses_gross_held_quantities_and_counts_settlement_once(tmp_path):
    from portfolio_app.performance.strategy_performance import strategy_performance
    _, before = pair(tmp_path)
    pool = replace(POOL, start='2026-01-02')
    journal = combine_investments(before, pool)
    journal = append_event(journal, Event('settle', '2026-01-03', 'settlement', position_id='p',
                                         price=1050, value_date='2026-01-06'))
    journal = append_event(journal, Event('close', '2026-01-03', 'trade', position_id='q',
                                         quantity=1, price=810))
    marks = observations([('2026-01-02', 1000, 800), ('2026-01-04', 1050, None)])
    result = strategy_performance(journal, pool, marks, '2026-01-04', '.25')
    assert result.gain == 900
    assert result.products[0].average_target == 5125
    assert result.products[1].average_target == 2000
    assert result.products[1].active_days == 1
    assert result.products[1].relative_pct == -5
    adjusted = strategy_performance(journal, pool, marks, '2026-01-04', '.20')
    assert adjusted.products[1].relative_pct == Decimal('-6.25')
    assert adjusted.twr == result.twr


def test_past_results_survive_separation_and_later_allocations(tmp_path):
    from portfolio_app.performance.strategy_performance import strategy_performance
    _, before = pair(tmp_path)
    journal = combine_investments(before, POOL)
    marks = observations([('2026-01-03', 1000, 800), ('2026-01-04', 1050, 810)])
    original = strategy_performance(journal, POOL, marks, '2026-01-04', '.25')
    split = split_strategy(journal, POOL.id, '2026-01-04', {FIRST: 9000, 'second': 6000})
    later = assign_investment(split, replace(split.investments[0], allocated_capital=13000), ['p'])
    restored = journal_from_dict(journal_to_dict(later))
    assert strategy_performance(restored, restored.strategies[0], marks, '2026-01-04', '.25') == original
    with pytest.raises(DataError):
        strategy_performance(restored, restored.strategies[0], marks, '2026-01-05', '.25')


def test_shared_principal_and_settled_profit_can_be_released(tmp_path):
    service, before, contract = grouped(tmp_path, capital=1000)
    journal = replace(before, positions=(*before.positions, PositionSpec('q', 'a', contract.id)))
    journal = assign_investment(journal, InvestmentSpec('second', 'Other history', 'a', 'EUR', 0, 0), ['q'])
    journal = combine_investments(journal, POOL)
    journal = append_event(journal, Event('settled', '2026-01-04', 'settlement', position_id='p', price=1050))
    updated = update_strategy(journal, POOL.id, name=POOL.name, bucket_id='one', amount=-1100, day='2026-01-05')
    raw = journal_positions(prepare_portfolio(read_snapshot(tmp_path/'holdings.csv').holdings, service),
                            updated, service)
    display = investment_positions(raw, updated).set_index('position_id')
    assert display.loc[POOL.id, 'current_value_reporting'] == 892
    assert display.loc[POOL.id, 'unrealized_gain_reporting'] == 992
    assert display.current_value_reporting.sum() == 20992
    with pytest.raises(DataError, match='strategy cash'):
        update_strategy(updated, POOL.id, name=POOL.name, bucket_id='one', amount=-893, day='2026-01-05')


def test_strategy_comparison_dialog_uses_historical_prices_and_drills_into_product(tmp_path):
    from datetime import date
    from test_accounts_ui import launch_actual
    from test_ui import activate, by_label
    from list_helpers import list_frame
    from portfolio_app.performance.history_observations import save_observations
    from portfolio_app.interface.views.positions.position_list import list_context
    _, before = pair(tmp_path)
    journal = combine_investments(before, POOL)
    save_journal(tmp_path, journal, None)
    marks = observations([('2026-01-03', 1000, 800), ('2026-01-04', 1050, 810)])
    save_observations(tmp_path, marks, None)
    app = launch_actual(tmp_path)
    activate(app, 'Positions')
    snapshot = read_snapshot(tmp_path/'holdings.csv')
    app.session_state['position_edit_open_request'] = dict(id=POOL.id, context=list_context(tmp_path/'holdings.csv'),
                                                          revision=snapshot.revision, action='details')
    app.run()
    assert not app.exception
    by_label(app.get('button_group'), 'Position detail view').set_value('Performance').run()
    by_label(app.date_input, 'Closing date').set_value(date(2026, 1, 4)).run()
    by_label(app.button, 'Calculate performance').click().run()
    assert not app.exception
    assert by_label(app.metric, 'Period gain').value == '+€900.00'
    assert list_frame(app, 'Product comparison').ratio.tolist() == [20., -5.]
    from portfolio_app.interface.views.derivatives.accounts_ui import _key
    app.session_state[_key(tmp_path)+'strategy_detail_'+POOL.id+'_product'] = 'second'
    app.run()
    assert not app.exception
    assert by_label(app.metric, 'Net P&L')
    by_label(app.button, 'Back to Invented pair').click().run()
    assert by_label(app.metric, 'Strategy value')


def test_backdated_funding_cannot_use_later_cash(tmp_path):
    _, before = pair(tmp_path)
    journal = combine_investments(before, POOL)
    journal = append_event(journal, Event('later', '2026-01-06', 'cash_adjust',
                                          account_id='a', currency='EUR', amount=2000))
    with pytest.raises(DataError, match='selected date'):
        update_strategy(journal, POOL.id, name=POOL.name, bucket_id='one', amount=6000, day='2026-01-05')


def test_linked_roll_uses_larger_leg_and_keeps_cumulative_product_pnl(tmp_path):
    from portfolio_app.ledger.account_journal import add_contract, add_position, roll
    from portfolio_app.performance.history_observations import Observation
    from portfolio_app.performance.strategy_performance import strategy_performance
    _, before = pair(tmp_path)
    journal = combine_investments(before, POOL)
    successor = replace(journal.contracts[0], expiry='2027-06-18')
    journal = add_position(add_contract(journal, successor),
                           PositionSpec('next', 'a', successor.id, 'one', investment_id=FIRST))
    journal = roll(journal,
                   close=Event('old', '2026-01-04', 'trade', position_id='p',
                               quantity=-2, price=1020, group_id='roll', note='Roll: close current maturity'),
                   opening=Event('new', '2026-01-04', 'trade', position_id='next',
                                 quantity=2, price=1100, group_id='roll', note='Roll: open new maturity'))
    marks = observations([('2026-01-03', 1000, 800), ('2026-01-04', None, 800)])
    marks = replace(marks, observations=(*marks.observations,
                    Observation('new-close', 'price', 'next', '2026-01-04', 1110, 'EUR')))
    result = strategy_performance(journal, POOL, marks, '2026-01-04', '.25')
    product = result.products[0]
    assert product.average_target == 5500
    assert product.gain == 600
    assert result.twr == pytest.approx(600 / 14992)
    legacy = append_event(journal, Event('total', '2026-01-04', 'fee', position_id='p',
                          currency='EUR', amount=6, group_id='roll', note='Roll transaction fees'))
    net = strategy_performance(legacy, POOL, marks, '2026-01-04', '.25')
    by_id = {c.member: c.gain for c in net.contracts}
    assert (by_id['p'], by_id['next']) == (397, 197)
    assert net.products[0].gain == net.gain == 594
    assert net.twr == pytest.approx(594 / 14992)
