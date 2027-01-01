"""Invented option contracts and accounts. No provider or local portfolio needed."""
from dataclasses import replace
from decimal import Decimal as D

import pytest

from portfolio_app.derivatives.option_valuation import OptionMark, strategy_results
from portfolio_app.ledger.account_activity import activity_rows
from portfolio_app.ledger.account_journal import (
    Account, Event, Journal, OptionEvent, append_event, journal_from_dict, journal_to_dict,
    load_journal, record_options, replay, save_journal,
)
from portfolio_app.ledger.options import OptionFill, OptionSeries, OptionStrategy
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.backup import commit_restore, create_backup, inspect_backup

DAY = '2025-01-03'
CLOSE = '2025-03-05'
LOW = OptionSeries('invented-stock', 'SYN', 'USD', '2025-12-19', 400, 'call', 100)
HIGH = replace(LOW, strike=450)
SPREAD = OptionStrategy('spread', 'Synthetic vertical', 'broker', 'USD')
OTHER = replace(SPREAD, id='other', name='Second strategy')
CASH = ('broker', 'USD')


def account():
    return Journal(accounts=(Account('broker', 'Synthetic broker'),), events=(
        Event('fund', '2025-01-02', 'cash_open', account_id='broker', currency='USD', amount=10000),))


def trade(identity, *fills, date=DAY, strategy=SPREAD, **kwargs):
    return OptionEvent(identity, date, 'option_trade', account_id=strategy.account_id, currency=strategy.currency,
                       strategy_id=strategy.id, fills=fills, **kwargs)


ENTRY = trade('enter', OptionFill(LOW.id, 1, 35, 'open'), OptionFill(HIGH.id, -1, 15, 'open'))
EXIT = trade('exit', OptionFill(LOW.id, -1, 55, 'close'), OptionFill(HIGH.id, 1, 23, 'close'), date=CLOSE)


def opened(*events):
    return record_options(account(), (ENTRY, *events), series=(LOW, HIGH), strategies=(SPREAD,))


def test_vertical_cash_lots_corrections_and_restored_history(tmp_path):
    journal = opened(EXIT)
    initial = replay(journal, as_of=DAY)
    assert initial.cash[CASH] == 8000
    assert [b.cost for b in initial.options.values()] == [3500, -1500]
    assert [b.quantity for b in initial.options.values()] == [1, -1]
    assert [r['Amount'] for r in activity_rows(journal)[:2]] == ['3200.00', '-2000.00']
    assert append_event(journal, EXIT) == journal
    source = tmp_path / 'invented'
    source.mkdir()
    save_journal(source, journal, None)
    saved, revision = load_journal(source)
    assert saved == journal
    corrected = append_event(saved, replace(EXIT, id='fix', replaces=EXIT.id, fills=(
        replace(EXIT.fills[0], price=54), EXIT.fills[1])))
    assert replay(corrected).cash[CASH] == 11100
    save_journal(source, corrected, revision)
    with pytest.raises(DataError):
        save_journal(source, saved, revision)
    draft = inspect_backup(create_backup(source))
    try:
        restored = commit_restore(draft, tmp_path / 'restored', source)
        assert load_journal(restored)[0] == corrected
    finally:
        draft.close()
    state = replay(saved)
    assert state.cash[CASH] == 11200
    assert [b.realized for b in state.options.values()] == [2000, -800]
    assert all(not b.lots and not b.quantity for b in state.options.values())
    assert len(state.cash_movements) == 3


def test_strategy_ownership_and_netting_across_strategies():
    first = trade('a', OptionFill(LOW.id, 1, 20, 'open'))
    second = trade('b', OptionFill(LOW.id, 1, 30, 'open'), strategy=OTHER)
    journal = record_options(account(), (first, second), series=(LOW,), strategies=(SPREAD, OTHER))
    close = trade('sell', OptionFill(LOW.id, -1, 31, 'close'), strategy=OTHER)
    state = replay(append_event(journal, close))
    assert state.options[OTHER.id, LOW.id].realized == 100
    assert state.options[SPREAD.id, LOW.id].cost == 2000
    with pytest.raises(DataError, match='offsetting'):
        append_event(journal, trade('flip', OptionFill(LOW.id, -2, 31, 'reverse'), strategy=OTHER))
    with pytest.raises(DataError, match='matching opposite'):
        append_event(append_event(journal, close), replace(close, id='again'))


def test_partial_fifo_and_reversal_preserve_exact_cash_and_fee_remainders():
    entries = (trade('a', OptionFill(LOW.id, 3, 10, 'open', fee=1)),
               trade('b', OptionFill(LOW.id, 1, 15, 'open')),
               trade('c', OptionFill(LOW.id, -1, 20, 'close', tax=2)))
    journal = record_options(account(), entries, series=(LOW,), strategies=(SPREAD,))
    leg = replay(journal).options[SPREAD.id, LOW.id]
    assert leg.realized == D('997.67')
    assert [lot.cost for lot in leg.lots] == [D('2000.67'), 1500]
    journal = append_event(journal, trade('flip', OptionFill(LOW.id, -5, 12, 'reverse', fee='1.01')))
    state = replay(journal)
    leg = state.options[SPREAD.id, LOW.id]
    assert leg.quantity == -2
    assert leg.cost == D('-2399.60')
    assert state.cash[CASH] + leg.cost == 10000 + leg.realized
    with pytest.raises(DataError, match='reversal'):
        append_event(journal, trade('large', OptionFill(LOW.id, 3, 12, 'close')))


def test_premium_claim_fee_receipt_and_confirmed_expiry():
    short = trade('write', OptionFill(LOW.id, -1, 3, 'open', fee=1), value_date='2025-01-06')
    journal = record_options(account(), (short,), series=(LOW,), strategies=(SPREAD,))
    state = replay(journal)
    assert state.cash[CASH] == 10000
    assert state.pending['write'].amount == 299
    assert state.options[SPREAD.id, LOW.id].market_value(3) == -300
    received = append_event(journal, Event('paid', '2025-01-06', 'receive', reference='write'))
    assert replay(received).cash[CASH] == 10299
    with pytest.raises(DataError, match='expiry date'):
        append_event(received, trade('early', OptionFill(LOW.id, 1, 0, 'expire')))
    expired = append_event(received, trade('expiry', OptionFill(LOW.id, 1, 0, 'expire'), date=LOW.expiry))
    assert replay(expired).options[SPREAD.id, LOW.id].realized == 299
    assert not replay(expired).pending


def test_schema_identity_and_atomic_rejection():
    assert LOW.id == replace(LOW, strike='400.00', provider_symbol='ALT').id
    assert len({LOW.id, HIGH.id, replace(LOW, right='put').id, replace(LOW, revision='adjusted').id}) == 4
    for version in range(1, 9):
        old = replace(account(), version=version)
        raw = journal_to_dict(old)
        assert 'option_series' not in raw and 'option_strategies' not in raw
        assert journal_from_dict(raw) == old
    with pytest.raises(DataError, match='version 9'):
        replace(opened(), version=8)
    with pytest.raises(DataError, match='Unsupported'):
        journal_from_dict({'version': 10})
    with pytest.raises(DataError, match='Duplicate'):
        record_options(account(), (ENTRY,), series=(LOW, LOW, HIGH), strategies=(SPREAD,))
    with pytest.raises(DataError, match='incompatible'):
        record_options(account(), (ENTRY,), series=(LOW,), strategies=(SPREAD,))
    with pytest.raises(DataError, match='one fill'):
        replace(ENTRY, fills=ENTRY.fills * 2)
    with pytest.raises(DataError, match='individual fills'):
        replace(ENTRY, amount=50)
    with pytest.raises(DataError, match='whole'):
        replace(ENTRY.fills[0], quantity=0.5)
    with pytest.raises(DataError, match='after option expiry'):
        opened(replace(EXIT, date='2026-01-06'))
    assert replay(account()).cash[CASH] == 10000


def test_performance_without_intermediate_quotes_and_boundary_gaps(tmp_path):
    from portfolio_app.performance.history_observations import HistoryScope, Observation, ObservationStore
    from portfolio_app.performance.personal_performance import HistoryCalculation, calculate_history

    save_journal(tmp_path, opened(EXIT), None)
    journal, _ = load_journal(tmp_path)
    result = strategy_results(replay(journal, as_of=CLOSE), CLOSE)[SPREAD.id]
    assert result.initial_debit == 2000
    assert result.realized == result.gain == 1200
    assert result.unrealized == 0
    assert result.return_on_debit == D('0.60')
    scope = HistoryScope(accounts=('broker',))
    empty = ObservationStore()
    history = calculate_history(journal, scope, empty, '2025-01-02', CLOSE, 'USD')
    assert history.gain == 1200
    assert history.time_weighted == pytest.approx(.12)
    assert history.money_weighted is not None
    assert strategy_results(replay(journal, as_of=DAY), DAY)[SPREAD.id].gain is None
    deposit = Event('contribution', '2025-01-08', 'cash_flow', account_id='broker', currency='USD', amount=1000)
    journal = append_event(journal, deposit)
    partial = calculate_history(journal, scope, empty, '2025-01-02', CLOSE, 'USD')
    assert partial.gain == 1200
    assert partial.time_weighted is None
    assert partial.money_weighted is not None
    marks = ObservationStore((Observation('low', 'price', LOW.id, '2025-01-07', 40, 'USD'),
                              Observation('high', 'price', HIGH.id, '2025-01-07', 17, 'USD')))
    calculation = HistoryCalculation(journal, marks)
    assert calculation.value(scope, '2025-01-07', 'USD').amount == 10300
    assert calculation.value(scope, DAY, 'USD').amount is None
    complete = calculate_history(journal, scope, marks, '2025-01-02', CLOSE, 'USD', calculation=calculation)
    assert complete.time_weighted == pytest.approx(1.03 * 12200 / 11300 - 1)


def project(journal, marks):
    from datetime import datetime, timezone
    import pandas as pd
    from portfolio_app.market.prices import PriceService, UnavailableProvider
    from portfolio_app.portfolio.actual_portfolio import journal_positions

    frame = pd.DataFrame(columns=['position_id', 'id', 'name', 'instrument_type', 'reporting_currency'])
    return journal_positions(frame, journal, PriceService(UnavailableProvider()), reporting_currency='USD',
                             now=datetime(2025, 1, 7, tzinfo=timezone.utc), option_marks=marks)


def test_underlying_exposure_separate_from_funding_and_signed_pnl():
    from portfolio_app.exposure.portfolio_exposure import calculate_portfolio_exposure
    from portfolio_app.exposure.exposure_workspace import analysis_contributions, analysis_sources

    journal = opened()
    stamp = '2025-01-07'
    marks = {LOW.id: OptionMark(LOW, stamp, 55, 420, '.80'),
             HIGH.id: OptionMark(HIGH, stamp, 23, 420, '.45')}
    result = strategy_results(replay(journal, as_of=stamp), stamp, marks)[SPREAD.id]
    assert result.realized == 0
    assert result.gain == result.unrealized == 1200
    assert [leg.effective_shares for leg in result.legs] == [80, -45]
    valued = project(journal, marks)
    exposure = calculate_portfolio_exposure(valued, reporting_currency='USD')
    assert exposure.net_equity == 11200
    assert exposure.market_amount() == 35*420
    assert exposure.market_amount(gross=True) == 125*420
    sources = analysis_sources(valued, exposure)
    legs = sources.loc[sources.instrument_type.eq('option')].position_id.tolist()
    rows = analysis_contributions(exposure, sources, (), legs)
    assert set(rows.source_channel) == {'Option'}
    assert set(rows.asset_id) == {LOW.underlying_id}
    assert rows.value.sum() == 14700
    from portfolio_app.exposure.exposure_tables import asset_exposure_table
    table = asset_exposure_table(rows)
    assert table['Option-derived'].tolist() == [14700]
    assert table['Direct'].tolist() == [0]
    funded = analysis_contributions(exposure, sources, (), legs, measure='Funded value')
    assert set(funded.asset_id) == set(legs)
    assert funded.value.sum() == 3200

    marks[LOW.id] = replace(marks[LOW.id], delta=None)
    unknown = calculate_portfolio_exposure(project(journal, marks), reporting_currency='USD')
    assert unknown.net_equity == 11200 and not unknown.exposure_complete
    assert unknown.net_market_multiple is None
    marks[LOW.id] = replace(marks[LOW.id], delta='.8', premium=None)
    unknown = calculate_portfolio_exposure(project(journal, marks), reporting_currency='USD')
    assert unknown.net_equity is None and unknown.market_amount() == 14700
    assert unknown.net_market_multiple is None
    assert strategy_results(replay(journal, as_of=stamp), stamp, marks)[SPREAD.id].gain is None


def test_short_put_delta_and_no_credit_denominator():
    put = replace(LOW, right='put', strike=45)
    entry = trade('put', OptionFill(put.id, -2, 3, 'open', fee=1))
    journal = record_options(account(), (entry,), series=(put,), strategies=(SPREAD,))
    mark = OptionMark(put, DAY, 3, 50, '-.30')
    result = strategy_results(replay(journal, as_of=DAY), DAY, {put.id: mark})[SPREAD.id]
    assert result.legs[0].market_exposure == 3000
    assert result.legs[0].value == -600
    assert result.gain == -1
    assert result.return_on_debit is None
    with pytest.raises(DataError, match='signed delta'):
        replace(mark, delta='.30')
    later = '2025-12-22'
    assert strategy_results(replay(journal, as_of=later), later, {put.id: replace(mark, date=later)})[SPREAD.id].gain is None


def test_butterfly_net_zero_keeps_gross_and_roll_retains_realized_result():
    from portfolio_app.exposure.portfolio_exposure import calculate_portfolio_exposure
    from portfolio_app.performance.history_observations import ObservationStore
    from portfolio_app.performance.personal_performance import HistoryCalculation

    wing = replace(LOW, strike=500)
    following = replace(LOW, expiry='2026-03-20')
    enter = trade('fly', OptionFill(LOW.id, 1, 60, 'open'), OptionFill(HIGH.id, -2, 35, 'open'),
                  OptionFill(wing.id, 1, 20, 'open'))
    roll = trade('roll', OptionFill(LOW.id, -1, 65, 'close'),
                 OptionFill(following.id, 1, 70, 'open'), date=CLOSE)
    journal = record_options(account(), (enter, roll), series=(LOW, HIGH, wing, following), strategies=(SPREAD,))
    stamp = '2025-01-07'
    calculation = HistoryCalculation(journal, ObservationStore())
    before = calculation.accounts(stamp)
    after = calculation.accounts(CLOSE)
    assert before.cash[CASH] == 9000
    assert after.cash[CASH] == 8500
    assert before.options[SPREAD.id, LOW.id].quantity == 1
    assert after.options[SPREAD.id, LOW.id].quantity == 0
    assert after.options[SPREAD.id, following.id].cost == 7000
    assert strategy_results(after, CLOSE)[SPREAD.id].realized == 500
    marks = {c.id: OptionMark(c, stamp, price, 450, delta)
             for c, price, delta in [(LOW, 60, '.75'), (HIGH, 35, '.50'), (wing, 20, '.25')]}
    equivalent = record_options(account(), (enter,), series=(LOW, HIGH, wing), strategies=(SPREAD,))
    view = calculate_portfolio_exposure(project(equivalent, marks), reporting_currency='USD')
    assert view.net_equity == 10000
    assert view.market_amount() == 0
    assert view.market_amount(gross=True) == 200 * 450
    marks = {c.id: OptionMark(c, CLOSE, price) for c, price in [(following, 71), (HIGH, 35), (wing, 20)]}
    result = strategy_results(after, CLOSE, marks)[SPREAD.id]
    assert result.gain == 600
    assert result.return_on_debit is None


def test_replacing_entry_replays_fifo_and_retains_original_ownership():
    revised = replace(ENTRY, id='amend', replaces=ENTRY.id, fills=(replace(ENTRY.fills[0], price=36), ENTRY.fills[1]))
    journal = append_event(opened(EXIT), revised)
    assert ENTRY in journal.events
    result = strategy_results(replay(journal), CLOSE)[SPREAD.id]
    assert result.gain == 1100
    assert result.initial_debit == 2100
    assert replay(journal, as_of=DAY).cash[CASH] == 7900
    with pytest.raises(DataError, match='matching opposite'):
        append_event(journal, Event('void', DAY, 'void', replaces=revised.id))
    assert replay(journal).cash[CASH] == 11100


def test_price_dates_and_signed_account_history_include_only_relevant_series():
    from portfolio_app.performance.history_observations import HistoryScope, Observation, ObservationStore
    from portfolio_app.performance.personal_performance import HistoryCalculation

    scope = HistoryScope(accounts=('broker',))
    marks = ObservationStore((Observation('low', 'price', LOW.id, DAY, 35, 'USD'),
                              Observation('high', 'price', HIGH.id, DAY, 15, 'USD'),
                              Observation('foreign', 'price', 'another-contract', CLOSE, 40, 'USD')))
    calculation = HistoryCalculation(opened(), marks)
    assert calculation.value(scope, DAY, 'USD').amount == 10000
    assert calculation.observation_dates(scope, 'USD').chart_dates == {DAY}
    assert calculation.value(scope, '2025-12-22', 'USD').amount is None


def test_net_only_spread_preserves_group_without_inventing_prices():
    from portfolio_app.ledger.option_commands import allocate_charges
    entry = replace(ENTRY, fills=allocate_charges([replace(f, price=None) for f in ENTRY.fills], '0.03', 1),
                    net_premium=-2000)
    exit_trade = replace(EXIT, fills=tuple(replace(f, price=None) for f in EXIT.fills), net_premium=3200)
    journal = record_options(account(), (entry, exit_trade), series=(LOW, HIGH), strategies=(SPREAD,))
    result = strategy_results(replay(journal_from_dict(journal_to_dict(journal))), CLOSE)[SPREAD.id]
    assert result.gain == result.realized == D('1198.97')
    assert result.fees == D('.03') and result.taxes == 1
    assert all(leg.balance.realized is None for leg in result.legs)
    state = replay(journal, as_of=DAY)
    marks = {c.id: OptionMark(c, DAY, price) for c, price in [(LOW, 55), (HIGH, 23)]}
    open_result = strategy_results(state, DAY, marks)[SPREAD.id]
    assert open_result.unrealized == result.gain
    assert all(leg.unrealized is None for leg in open_result.legs)
    with pytest.raises(DataError, match='net premium'):
        replace(ENTRY, net_premium=2000)


@pytest.mark.parametrize('right,side,spot,shares', [('call', 1, 55, 100), ('call', -1, 55, -100),
                                                    ('put', 1, 45, -100), ('put', -1, 45, 100)])
@pytest.mark.parametrize('applied', [True, False])
def test_physical_delivery_cash_and_shares(right, side, spot, shares, applied):
    from portfolio_app.ledger.option_commands import deliver
    from portfolio_app.ledger.security_history import replay_securities
    from portfolio_app.portfolio.holdings import parse_holdings
    c = replace(LOW, right=right, strike=50)
    holdings = parse_holdings('id,name,ticker,shares,instrument_type\ninvented-stock,Invented,SYN,100,equity\n')
    entry = trade('enter', OptionFill(c.id, side, 2, 'open'))
    journal = record_options(account(), (entry,), series=(c,), strategies=(SPREAD,))
    if applied:
        from portfolio_app.ledger.holding_commands import prepare_confirmations
        holdings['holdings_confirmed_on'] = DAY
        journal = prepare_confirmations(journal, holdings, ['position-0'], source='holding_confirmation')
    delivered = deliver(journal, SPREAD.id, c.id, 1, CLOSE, spot, holdings=holdings,
                        position_id=holdings.iloc[0].position_id, opening_date=DAY, notice_date='2025-03-08')
    restored = journal_from_dict(journal_to_dict(delivered))
    state = replay(restored)
    assert state.cash[CASH] == 10000 - side * 200 - shares * 50
    assert strategy_results(state, CLOSE)[SPREAD.id].realized == side * 300
    stock = replay_securities(restored.securities).positions[holdings.iloc[0].position_id]
    assert stock.quantity == 100 + shares
    with pytest.raises(DataError):
        replay(replace(delivered, securities=()))
    if shares < 0:
        buyback = deliver(journal, SPREAD.id, c.id, 1, CLOSE, spot, cover=True)
        assert replay(buyback).cash[CASH] == 10000 + side * 300


def test_confirmed_cash_settlement_and_duplicate_reference():
    c = replace(LOW, settlement='cash')
    journal = record_options(account(), (trade('in', OptionFill(c.id, 1, 6, 'open'), reference='one'),),
                             series=(c,), strategies=(SPREAD,))
    settle = trade('out', OptionFill(c.id, -1, 8, 'settle'), date=c.expiry)
    with pytest.raises(DataError, match='Duplicate'):
        append_event(journal, replace(settle, reference='one'))
    assert replay(append_event(journal, settle)).cash[CASH] == 10200


def test_delivery_awaiting_reference_retains_cash_and_stock():
    from portfolio_app.ledger.option_commands import attribute_delivery, deliver
    from portfolio_app.ledger.security_history import replay_securities
    from portfolio_app.portfolio.holdings import parse_holdings
    c = replace(LOW,strike=50)
    holdings = parse_holdings('id,name,ticker,shares,instrument_type\ninvented-stock,Invented,SYN,0,equity\n')
    journal = record_options(account(), (trade('in',OptionFill(c.id,1,2,'open')),),series=(c,),strategies=(SPREAD,))
    position = holdings.iloc[0].position_id
    with pytest.raises(DataError, match='balance date'):
        deliver(journal, SPREAD.id, c.id, 1, CLOSE, None, holdings=holdings, position_id=position)
    pending = deliver(journal, SPREAD.id, c.id, 1, CLOSE, None, holdings=holdings,
                      position_id=position, opening_date=DAY)
    resolved = attribute_delivery(pending,pending.events[-1].id,55)
    for book,gain in ((pending,None),(resolved,300)):
        book = journal_from_dict(journal_to_dict(book))
        state = replay(book)
        assert state.cash[CASH]==4800
        assert replay_securities(book.securities).positions[position].quantity == 100
        assert strategy_results(state,CLOSE)[SPREAD.id].gain == gain
        from portfolio_app.performance.history_observations import HistoryScope, ObservationStore
        from portfolio_app.performance.personal_performance import calculate_history
        scope = HistoryScope(accounts=(SPREAD.performance_id,))
        assert calculate_history(book, scope, ObservationStore(), DAY, CLOSE, 'USD').gain == gain


def test_terms_adjustment_carries_basis_without_fake_trade():
    adjusted = replace(LOW,strike=200,revision='two for one')
    swap = trade('split',OptionFill(LOW.id,-1,0,'replace_out'),OptionFill(adjusted.id,2,0,'replace_in'),date=CLOSE)
    updated = record_options(opened(),(swap,),series=(adjusted,))
    state = replay(journal_from_dict(journal_to_dict(updated)))
    assert state.options[SPREAD.id,adjusted.id].cost == 3500
    assert state.options[SPREAD.id,LOW.id].quantity == 0
    assert state.cash == replay(opened()).cash and len(state.cash_movements)==2
    with pytest.raises(DataError):
        record_options(opened(),(replace(swap,fills=swap.fills[:1]),))


def test_display_combines_signed_legs_without_changing_sources():
    from portfolio_app.interface.views.positions.position_list import position_rows, strategy_rows
    marks = {LOW.id:OptionMark(LOW,DAY,55,420,.8),HIGH.id:OptionMark(HIGH,DAY,23,420,.45)}
    frame = project(opened(),marks)
    rows = strategy_rows(frame,position_rows(frame))
    combined = [r for r in rows if r['name']==SPREAD.name]
    assert len(combined)==1 and combined[0]['value']==3200 and combined[0]['exposure']==14700
    assert len(frame.loc[frame.instrument_type.eq('option')])==2
