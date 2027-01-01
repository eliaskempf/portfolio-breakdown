"""Only automatic observations for the same verified contract can change valuation."""
from dataclasses import replace
from datetime import timedelta
import json

import pytest

from portfolio_app.derivatives.eurex_quotes import parse_quote
from portfolio_app.derivatives.futures_quotes import FILE, QuoteCollector, record_result
from portfolio_app.derivatives.futures_valuation import load_valuations, select_valuations
from portfolio_app.ledger import account_journal as ledger
from portfolio_app.ledger.account_observations import bind_mark
from portfolio_app.portfolio.holdings import DataError
from test_eurex_quotes import NOW as PARSE_TIME, invented_response
from test_futures_freshness import NOW, quote, setup


def save(root, contract, mark, now=NOW):
    record_result(root, contract, mark, '', attempted_at=now, now=now)


def selection(root, journal, now=NOW):
    return load_valuations(root, journal, now=now)[0]['p']


@pytest.mark.parametrize('changes', [
    {'multiplier': '200'}, {'tick': '.1'}, {'return_convention': 'unknown'},
    {'last_trade_date': '2026-01-03'},
])
@pytest.mark.parametrize('legacy', [True, False])
def test_existing_trade_never_reprices_a_changed_contract(tmp_path, changes, legacy):
    _, journal, contract = setup(tmp_path)
    mark = quote(contract)
    save(tmp_path, contract, mark)
    path = tmp_path / FILE
    if legacy:
        data = json.loads(path.read_text())
        data['contracts'][contract.id].pop('terms', None)
        path.write_text(json.dumps(data))
    original = path.read_bytes()
    altered = replace(contract, **changes)
    changed = replace(journal, contracts=(altered,))
    assert selection(tmp_path, changed).status == 'basis'
    assert select_valuations(changed, automatic={contract.id: mark}, now=NOW)['p'].status == 'basis'
    manual = bind_mark(changed, 'p', replace(mark, date='2026-01-02', kind='manual',
                                             quote_at='', source='Invented manual'))
    assert select_valuations(changed, {'p': manual}, {contract.id: mark}, now=NOW)['p'].observation == manual
    assert selection(tmp_path, journal).observation == mark
    assert path.read_bytes() == original


@pytest.mark.parametrize('changes', [
    {'last_trade_date': '2026-03-19'}, {'final_settlement_date': '2026-03-23'},
])
@pytest.mark.parametrize('kind', ['mark', 'indicative', 'provisional_settlement'])
def test_saved_lifecycle_has_to_match_even_before_maturity(tmp_path, changes, kind):
    _, journal, contract = setup(tmp_path)
    mark = replace(quote(contract), kind=kind)
    save(tmp_path, contract, mark)
    path = tmp_path / FILE
    original = path.read_bytes()
    changed = replace(contract, **changes)
    withheld = selection(tmp_path, replace(journal, contracts=(changed,)))
    assert withheld.status == 'basis' and 'specification' in withheld.detail
    with pytest.raises(DataError, match='specification'):
        save(tmp_path, changed, replace(mark, price=800))
    assert path.read_bytes() == original
    relabelled = replace(contract, source='Synthetic revised note', name='Synthetic',
                         as_of='2026-01-01', multiplier='100.00', last_trade_date='',
                         final_settlement_date=contract.expiry)
    assert selection(tmp_path, replace(journal, contracts=(relabelled,))).observation == mark


def test_bind_only_after_success_and_skip_mismatch_before_a_forced_request(tmp_path):
    _, journal, contract = setup(tmp_path)
    record_result(tmp_path, contract, None, 'Invented outage', attempted_at=NOW, now=NOW)
    path = tmp_path / FILE
    assert 'terms' not in json.loads(path.read_text())['contracts'][contract.id]
    save(tmp_path, contract, quote(contract))
    altered = replace(contract, final_settlement_date='2026-03-24')
    changed = replace(journal, contracts=(altered,))
    ledger.save_journal(tmp_path, changed, ledger.load_journal(tmp_path)[1])
    original = path.read_bytes()
    requested = []
    worker = QuoteCollector(fetch=requested.append, now=lambda: NOW)
    worker._run(tmp_path, force=True)
    assert not requested
    assert not worker.error(tmp_path)
    assert path.read_bytes() == original
    assert not worker.schedule(tmp_path, changed, force=True)
    assert selection(tmp_path, journal).observation.price == 990


def test_invalid_observation_never_creates_a_history(tmp_path):
    _, _, contract = setup(tmp_path)
    mark = quote(contract)
    for altered in (replace(contract, last_trade_date='2026-01-06'), replace(contract, tick='.01')):
        with pytest.raises(DataError):
            save(tmp_path, altered, mark)
    assert not (tmp_path / FILE).exists()


def test_old_history_cannot_hide_a_usable_earlier_price(tmp_path):
    _, journal, contract = setup(tmp_path)
    older = quote(contract, stamp='2026-01-06T14:00:00+00:00', price=970)
    for mark in (older, quote(contract)):
        save(tmp_path, contract, mark)
    path = tmp_path / FILE
    data = json.loads(path.read_text())
    data['contracts'][contract.id].pop('terms', None)
    path.write_text(json.dumps(data))
    changed = replace(journal, contracts=(replace(contract, last_trade_date=older.date),))
    assert selection(tmp_path, changed).observation == older
    assert selection(tmp_path, journal).observation.price == 990


def test_wall_clock_rollback_keeps_the_earlier_usable_quote(tmp_path):
    _, journal, contract = setup(tmp_path)
    first = quote(contract, stamp='2026-01-07T10:00:00+00:00')
    save(tmp_path, contract, first)
    later = NOW + timedelta(hours=1)
    save(tmp_path, contract, quote(contract, price=975, retrieved=later), now=later)
    assert selection(tmp_path, journal).observation == first
    assert selection(tmp_path, journal, later).observation.price == 975


def test_widget_business_day_must_be_within_last_trading_day():
    contract, meta, raw = invented_response()
    with pytest.raises(DataError):
        parse_quote(replace(contract, last_trade_date='2026-10-14'), 'invented-notation',
                    meta, raw, now=PARSE_TIME)
    assert parse_quote(replace(contract, last_trade_date='2026-10-15'), 'invented-notation',
                       meta, raw, now=PARSE_TIME).price == 1000


@pytest.mark.parametrize('kind', ['mark', 'indicative', 'provisional_settlement'])
def test_displayed_context_no_longer_reports_current_after_clock_rollback(tmp_path, kind):
    _, journal, contract = setup(tmp_path)
    save(tmp_path, contract, replace(quote(contract), kind=kind))
    context = selection(tmp_path, journal).context
    for earlier in (NOW - timedelta(minutes=5), NOW - timedelta(minutes=20)):
        result = context.at(earlier)
        assert result.status == 'stale' and result.qualified
        assert 'clock' in result.detail
        assert result.observation.price == 990
    assert context.at(NOW).status != 'stale'
