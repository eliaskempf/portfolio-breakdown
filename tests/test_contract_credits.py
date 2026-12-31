"""Contract specifications and price evidence are distinct, even for one product."""
from dataclasses import replace
from datetime import timedelta

import pandas as pd
import pytest

from portfolio_app.derivatives.derivative_market import make_contract
from portfolio_app.derivatives.futures_valuation import select_valuations, valuation_fields
from portfolio_app.interface.views.derivatives.investment_detail_ui import _history
from portfolio_app.ledger import account_journal as ledger
from test_futures_freshness import NOW, quote, setup


@pytest.mark.parametrize('product, day', [('FMWN', '2026-10-11'), ('FXXP', '2026-12-24')])
def test_contract_credit_is_for_the_stored_specification(tmp_path, product, day):
    _, journal, contract = setup(tmp_path, product)
    frame = _history(journal, ledger.replay(journal), ('p',), None)
    assert frame['Contract terms'].item() == 'Eurex · ' + day
    assert 'Price source' not in frame
    assert frame.Maturity.item() == contract.expiry


@pytest.mark.parametrize('changes', [
    {'source': ''}, {'source': 'Synthetic private note'}, {'as_of': '2026-01-02'},
    {'multiplier': '50'}, {'return_convention': 'unknown'}, {'tick': '.1'},
    {'source': 'Manual specification'},
])
def test_manual_or_mismatched_metadata_never_earns_a_catalogue_credit(tmp_path, changes):
    _, journal, contract = setup(tmp_path)
    journal = replace(journal, contracts=(replace(contract, **changes),))
    frame = _history(journal, ledger.replay(journal), ('p',), None)
    expected = 'Manual specification' if changes.get('source') == 'Manual specification' else 'Other or unknown'
    assert frame['Contract terms'].item() == expected
    assert 'Synthetic private note' not in frame.to_csv()


@pytest.mark.parametrize('with_mark', [True, False])
def test_details_show_the_selected_mark_and_its_own_clock(tmp_path, with_mark):
    _, journal, contract = setup(tmp_path)
    mark = replace(quote(contract, retrieved=NOW-timedelta(minutes=2)), kind='provisional_settlement')
    automatic = {contract.id: mark} if with_mark else {}
    selected = select_valuations(journal, automatic=automatic, now=NOW)['p']
    valued = pd.DataFrame([dict(position_id='p', contract_id=contract.id,
                                mark_price=float(selected.observation.price), **valuation_fields(selected))])
    valued.attrs['futures_freshness'] = {'p': selected.context}
    state = ledger.replay(journal)
    details = _history(journal, state, ('p',), valued).iloc[0]
    assert details['Price source'] == selected.observation.source
    assert details['Price date'] == selected.observation.date
    assert details['Quote time'] == (mark.quote_at if with_mark else '')
    assert details['Retrieved or entered'] == (mark.observed_at if with_mark else '')
    assert details['Price type'] == ('Provisional settlement' if with_mark else 'Recorded price')
    assert details['Contract terms'] == 'Eurex · 2026-10-11'
    valued.loc[0, 'quote_date'] = '2025-01-02'
    assert 'Retrieved or entered' not in _history(journal, state, ('p',), valued)
    valued.loc[0, 'contract_id'] = make_contract(contract.product, '2026-06-19').id
    assert 'Price source' not in _history(journal, state, ('p',), valued)
