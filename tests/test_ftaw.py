"""FTAW outright execution rules and saved contracts, using synthetic journals and observations."""
from dataclasses import asdict, replace
from decimal import Decimal
from hashlib import sha256
import json

import pytest

from portfolio_app.derivatives.derivative_market import (
    CATALOG, fetch_settlement, make_contract, next_maturity, recorded_product,
)
from portfolio_app.derivatives.derivative_types import PriceObservation
from portfolio_app.derivatives.eurex_quotes import quote_terms
from portfolio_app.derivatives.settlement_archive import SettlementArchive
from portfolio_app.ledger import account_journal as ledger
from portfolio_app.ledger.account_activity import correct_entry
from portfolio_app.ledger.account_observations import bind_mark, current_marks
from portfolio_app.portfolio.holdings import DataError
from test_derivative_market import synthetic_statistics


CURRENT = make_contract('FTAW', '2027-03-19')
LEGACY = replace(CURRENT, as_of='2026-12-24', tick=Decimal('0.01'), return_convention='unknown')


def journal(contract=CURRENT):
    return ledger.Journal(accounts=(ledger.Account('a', 'Invented account'),), contracts=(contract,),
                          positions=(ledger.PositionSpec('p', 'a', contract.id),))


def trade(method='', price='1000.01'):
    return ledger.Event('open', '2026-01-02', 'trade', position_id='p', quantity=1, price=price,
                        execution_method=method)


def test_ftaw_spec_and_method_corrections():
    spec = CATALOG['FTAW']
    assert (spec.index_code, spec.return_convention, spec.currency) == ('TAWNT01U', 'net', 'USD')
    assert (spec.tick * spec.multiplier, spec.trade_entry_tick * spec.multiplier) == (5, Decimal('0.10'))
    posted = ledger.append_event(journal(), trade('trade_entry'))
    assert ledger.journal_from_dict(ledger.journal_to_dict(posted)) == posted
    with pytest.raises(DataError, match='tick of 0.5'):
        correct_entry(posted, 'open', {'execution_method': 'order_book'})
    revised = correct_entry(posted, 'open', {'execution_method': 'order_book', 'price': '1000.5'})
    assert revised.events[0] == trade('trade_entry')
    assert ledger.effective_events(revised)[0].execution_method == 'order_book'


@pytest.mark.parametrize('contract', [CURRENT, LEGACY])
def test_explicit_outright_rules_apply_to_both_catalogue_versions(contract):
    with pytest.raises(DataError, match='tick of 0.5'):
        ledger.append_event(journal(contract), trade('order_book'))
    with pytest.raises(DataError, match='tick of 0.01'):
        ledger.append_event(journal(contract), trade('trade_entry', '1000.001'))
    ledger.append_event(journal(contract), trade('order_book', '1000.5'))
    ledger.append_event(journal(contract), trade('trade_entry'))


def test_execution_method_cannot_bypass_other_products_or_manual_terms():
    with pytest.raises(DataError, match='tick of 0.5'):
        ledger.append_event(journal(), trade())
    with pytest.raises(DataError, match='execution method'):
        trade('other')
    for contract in (make_contract('FMWN', CURRENT.expiry), replace(CURRENT, source='Manual specification')):
        with pytest.raises(DataError, match='verified contract'):
            ledger.append_event(journal(contract), trade('trade_entry'))


def test_unlabelled_old_fill_keeps_original_terms_mark_and_quote_identity():
    original = ledger.append_event(journal(LEGACY), trade())
    raw = ledger.journal_to_dict(original)
    assert 'execution_method' not in raw['events'][0]
    saved = ledger.journal_from_dict(raw)
    assert saved == original == ledger.add_contract(saved, CURRENT)
    assert recorded_product(LEGACY).return_convention == 'unknown'
    assert LEGACY.id == CURRENT.id
    assert quote_terms(LEGACY) == dict(quote_terms(CURRENT), tick='0.01', return_convention='unknown')
    mark = PriceObservation(LEGACY.id, '2026-01-05', '1000.1234', kind='manual', source='Synthetic')
    old_fields = asdict(trade())
    old_fields.pop('execution_method')
    payload = json.dumps([old_fields], default=str, sort_keys=True, separators=(',', ':'))
    bound = bind_mark(saved, 'p', mark)
    assert bound.basis_fingerprint == sha256(payload.encode()).hexdigest()
    assert current_marks(saved, {'p': bound}) == {'p': bound}


def test_roll_uses_current_terms_for_new_maturity_and_validates_each_outright():
    posted = ledger.append_event(journal(LEGACY), trade())
    later = next_maturity(LEGACY, '2027-06-18')
    assert later == make_contract('FTAW', later.expiry)
    both = ledger.add_position(ledger.add_contract(posted, later), ledger.PositionSpec('q', 'a', later.id))
    close = replace(trade('order_book', '1010.5'), date='2026-01-06', id='close', quantity=-1, group_id='roll')
    opening = replace(close, id='next', position_id='q', quantity=1, price='1011.01', execution_method='trade_entry')
    with pytest.raises(DataError, match='tick of 0.5'):
        ledger.roll(both, close=close, opening=replace(opening, execution_method='order_book'))
    rolled = ledger.roll(both, close=close, opening=opening)
    assert rolled.contracts == (LEGACY, later)
    assert ledger.replay(rolled).positions['q'].quantity == 1


def test_settlement_history_bridges_only_verified_catalogue_revision(tmp_path):
    archive = SettlementArchive(tmp_path)
    quote = PriceObservation(LEGACY.id, '2026-01-05', '1000.1234', source='Synthetic settlement',
                             observed_at='2026-01-06T12:00:00+00:00')
    archive.record(LEGACY, quote)
    assert archive.load(CURRENT, quote.date) == quote
    for conflict in (replace(CURRENT, source='Manual specification'), replace(CURRENT, multiplier=20),
                     replace(CURRENT, last_trade_date='2027-03-18')):
        with pytest.raises(DataError, match='specifications differ'):
            archive.load(conflict, quote.date)
        with pytest.raises(DataError, match='different facts'):
            ledger.add_contract(journal(LEGACY), conflict)


def test_snapshots_and_settlements_preserve_off_grid_precision():
    raw = synthetic_statistics('FTAW')
    raw['dataRows'][2]['dSettle'] = 430.123456
    contract = make_contract('FTAW', '2001-06-15')
    quote = fetch_settlement(contract, '2001-01-02', lambda _: json.dumps(raw))
    assert quote.price == Decimal('430.123456')
    start = ledger.Event('basis', '2001-01-01', 'snapshot', position_id='p', quantity=1, price='430.0234')
    settle = ledger.Event('settle', quote.date, 'settlement', position_id='p', price=quote.price)
    final = replace(settle, id='final', date=contract.expiry, kind='final_settlement', price='430.2678')
    saved = ledger.append_events(journal(contract), (start, settle, final))
    assert ledger.journal_from_dict(ledger.journal_to_dict(saved)).events == (start, settle, final)
    with pytest.raises(DataError, match='execution method'):
        replace(settle, execution_method='trade_entry')


def test_correct_legacy_trade_without_guessing_execution_method(tmp_path):
    from test_account_activity_ui import launch_activity
    from test_ui import by_label

    original = ledger.append_event(journal(LEGACY), trade())
    ledger.save_journal(tmp_path, original, None)
    app = launch_activity(tmp_path)
    app.session_state['accounts_activity_selected'] = 'open'
    app.run()
    by_label(app.button, 'Correct entry').click().run()
    method = by_label(app.get('button_group'), 'Execution method')
    assert method.value == ''
    method.set_value('trade_entry').run()
    by_label(app.button, 'Review correction').click().run()
    by_label(app.button, 'Save correction').click().run()
    assert not app.exception
    saved, _ = ledger.load_journal(tmp_path)
    assert saved.contracts == (LEGACY,)
    assert saved.events[0] == trade()
    assert saved.events[-1].execution_method == 'trade_entry'
