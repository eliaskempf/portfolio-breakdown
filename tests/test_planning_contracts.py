"""Public product identities with invented prices, accounts and calendar dates."""
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
import json

import pytest

from portfolio_app.derivatives.contract_margin import Margins, Overnight
from portfolio_app.derivatives.derivative_market import CATALOG, make_contract
from portfolio_app.derivatives.planning_contracts import Listing, bind_recorded, planning_listing, resolve
from portfolio_app.derivatives.strategy_cash import snapshot, strategy_members
from portfolio_app.derivatives.strategy_policy import Band, Policy, Product, Reserve, Rule, load_policy, save_policy
from portfolio_app.ledger.account_journal import replay
from portfolio_app.ledger.futures_strategy import combine_investments
from portfolio_app.portfolio.holdings import DataError
from test_accounts_ui import launch_actual
from test_derivative_market import synthetic_statistics
from test_futures_strategies import FIRST, POOL, pair
from test_strategy_plan_ui import _contribution_workspace
from test_ui import activate, by_label

AUTO = Product('candidate', eligible=True, margin=1200, product='FMEU', multiplier=100, bucket='one', listed=True)
BAND = Band('2026-01-01', .2, .25, .3)
SERIES = Listing('FMEU', '2027-01-02', {'2027-01-15': 400., '2027-03-19': 410., '2027-06-18': 430.})


def test_listing_uses_one_statistics_response_and_ignores_daily_rows():
    code = AUTO.product
    spec = CATALOG[code]
    html = f'<script data-product="{spec.statistics_id}">{{"productId":"{spec.statistics_id}","busDate":"20010102"}}</script>'
    raw = synthetic_statistics(code)
    raw['dataRows'][0]['date'] = '20010301'
    calls = []
    def fetch(url):
        calls.append(url)
        return html if url == spec.source else json.dumps(raw)
    listing = planning_listing(code, fetch)
    assert len(calls) == 2
    assert listing.prices == {'2001-03-16': 410, '2001-06-15': 430}
    raw['dataRows'].append(raw['dataRows'][1])
    assert planning_listing(code, fetch).prices['2001-03-16'] is None


def test_automatic_quarter_uses_exact_price_and_preserves_a_fixed_override(tmp_path):
    policy = Policy((Reserve('group', (BAND,), (AUTO,)),))
    save_policy(tmp_path, policy, None)
    saved, _ = load_policy(tmp_path)
    assert saved == policy
    product = saved.reserves[0].products[0]
    assert resolve(product, 'EUR', '2027-01-02', SERIES)[0].mark == 410
    custom = replace(product, mark=415, mark_expiry='2027-03-19')
    assert resolve(custom, 'EUR', '2027-01-02', SERIES)[0].mark == 415
    june, stamp = resolve(custom, 'EUR', '2027-03-19', replace(SERIES, day='2027-03-18'))
    assert stamp == '2027-03-18'
    assert (june.expiry, june.mark) == ('2027-06-18', 430)
    fixed = replace(product, expiry='2027-06-18', mark=450)
    assert resolve(fixed, 'EUR', '2027-01-02', None) == (fixed, '')
    assert not product.expiry and not product.mark
    with pytest.raises(DataError, match='quarterly'):
        resolve(product, 'EUR', '2027-06-18', SERIES)
    with pytest.raises(DataError, match='settlement'):
        resolve(product, 'EUR', '2027-01-02', replace(SERIES, prices={**SERIES.prices, '2027-03-19': None}))
    with pytest.raises(DataError, match='currency'):
        resolve(product, 'USD', '2027-01-02', SERIES)


def test_opening_a_matching_investment_preserves_rules_and_uses_held_expiry(tmp_path):
    raw, journal = pair(tmp_path)
    contract = make_contract('FMEU', '2027-06-18')
    journal = replace(journal, contracts=(journal.contracts[0], contract),
                      positions=(journal.positions[0], replace(journal.positions[1], contract_id=contract.id)))
    journal = combine_investments(journal, POOL)
    state = replay(journal)
    candidate = replace(AUTO, upper=4, lower=-3, target=2, preference=3, fee=1.5)
    policy = Policy((Reserve(POOL.id, (BAND,), (Product(FIRST), candidate)),), rules=(Rule((candidate.id,), 1),))
    assert bind_recorded(policy, {POOL.id: ('Other', (FIRST,))}, state) == policy
    bound = bind_recorded(policy, strategy_members(journal), state)
    assert bound.rules[0].products == ('second',)
    pools, _ = snapshot(journal, state, raw, bound, '2027-01-02')
    leg = pools[0].legs[1]
    assert leg.position == 'q' and leg.quantity == -1 and '2027-06-18' in leg.name
    assert (leg.saved, leg.spec.lower, leg.spec.upper, leg.spec.preference, leg.spec.fee) == (2, -3, 4, 3, 1.5)
    assert leg.unit == 810 * 100 * 100


def test_add_eligible_product_and_plan_without_pinning_expiry(tmp_path):
    journal = _contribution_workspace(tmp_path)
    pid = journal.investments[0].id
    policy = Policy((Reserve(pid, (BAND,), (Product(pid, margin=500),)),), sizing='dynamic', priority='minimum')
    save_policy(tmp_path, policy, None)
    app = launch_actual(tmp_path)
    app.session_state['offline_planning_listings'] = {'FMEU': Listing('FMEU', datetime.now().date().isoformat(),
        {'2034-03-17': 80., '2034-06-16': 90.})}
    app.session_state['offline_margin_table'] = Overnight(datetime.now(timezone.utc), {
        ('FMEU', 1): Margins(Decimal(1200), Decimal(950))})
    activate(app, 'Rebalance', 'Targets')
    by_label(app.get('button_group'), 'Targets to edit').set_value('Futures targets').run()
    by_label(app.button, 'Add eligible contract').click().run()
    by_label(app.selectbox, 'Futures product').set_value('FMEU').run()
    assert not app.exception
    picker = by_label(app.selectbox, 'Planning maturity')
    assert picker.options[0] == 'Next quarterly expiry · 2034-03-17'
    assert by_label(app.number_input, 'Initial margin per contract').value == 1200
    by_label(app.number_input, 'Planning price').set_value(85.).run()
    by_label(app.selectbox, 'Planning maturity').set_value('2034-06-16').run()
    assert by_label(app.number_input, 'Planning price').value is None
    by_label(app.selectbox, 'Planning maturity').set_value('').run()
    by_label(app.number_input, 'Planning price').set_value(None).run()
    by_label(app.number_input, 'Target contracts').set_value(1).run()
    by_label(app.button, 'Save contract').click().run()
    assert not app.exception
    saved, revision = load_policy(tmp_path)
    candidate = saved.reserves[0].products[-1]
    assert candidate.listed and not candidate.expiry and not candidate.mark and candidate.margin == 1200
    activate(app, 'Rebalance', 'Plan')
    by_label(app.button, 'Calculate plan').click().run()
    assert not app.exception
    assert by_label(app.metric, 'Final leverage')
    assert load_policy(tmp_path)[1] == revision


def test_unavailable_optional_product_keeps_existing_plan_and_required_quantity_fails(tmp_path):
    raw, journal = pair(tmp_path)
    journal = combine_investments(journal, POOL)
    state = replay(journal)
    def pools(product):
        policy = Policy((Reserve(POOL.id, (BAND,), (Product(FIRST), Product('second'), product)),))
        return snapshot(journal, state, raw, policy, '2027-01-21', listings={'FMEU': SERIES})[0]
    leg = pools(AUTO)[0].legs[-1]
    assert leg.unavailable and not leg.spec.eligible and not leg.saved
    assert AUTO.eligible
    with pytest.raises(DataError, match='settlement'):
        pools(replace(AUTO, target=1))
    with pytest.raises(DataError, match='settlement'):
        pools(replace(AUTO, lower=1))
    override = replace(AUTO, mark=425, mark_expiry='2027-03-19')
    leg = pools(override)[0].legs[-1]
    assert not leg.unavailable and not leg.settlement_day and leg.unit == 425 * 100 * 100


def test_previously_saved_listed_maturity_remains_fixed_and_offline(tmp_path):
    from dataclasses import asdict
    from portfolio_app.derivatives.strategy_policy import FILE

    pinned = replace(AUTO, expiry='2027-06-18', mark=435)
    policy = Policy((Reserve('group', (BAND,), (pinned,)),))
    old = asdict(policy)
    old['reserves'][0]['products'][0].pop('mark_expiry')
    (tmp_path / FILE).write_text(json.dumps(old))
    loaded, _ = load_policy(tmp_path)
    assert loaded == policy
    assert resolve(loaded.reserves[0].products[0], 'EUR', '2027-01-02', None) == (pinned, '')


def test_strategy_category_uses_pool_or_unambiguous_active_positions(tmp_path):
    from types import SimpleNamespace
    from portfolio_app.derivatives.planning_contracts import strategy_category

    _, journal = pair(tmp_path)
    combined = combine_investments(journal, replace(POOL, bucket_id='shared'))
    state = replay(combined)
    assert strategy_category(combined, state, POOL.id) == 'shared'
    assert strategy_category(journal, state, FIRST) == 'one'
    other = replace(state.positions['q'], spec=replace(state.positions['q'].spec, investment_id=FIRST))
    mixed = SimpleNamespace(positions={'p': state.positions['p'], 'q': other})
    assert strategy_category(journal, mixed, FIRST) == ''
    mixed.positions['q'] = replace(other, quantity=0)
    assert strategy_category(journal, mixed, FIRST) == 'one'


def _product_form(tmp_path, *, category='core', saved='', quote=80., german=False):
    from streamlit.testing.v1 import AppTest
    from portfolio_app.localization import save_choice

    if german:
        save_choice('language', 'de')
    app = AppTest.from_string("""
import streamlit as st
from portfolio_app.derivatives.strategy_policy import Product
from portfolio_app.interface.views.derivatives.contract_dialog_ui import _product
from portfolio_app.portfolio.allocation import Allocation, Bucket
from portfolio_app.portfolio.holdings import DataError
config = Allocation((Bucket('other', 'Other'), Bucket('parent', 'Parent'), Bucket('core', 'Core', parent='parent')))
saved = st.session_state.saved
product = Product('draft', eligible=True, margin=1200, product='FMEU' if saved else '', bucket=saved,
                  listed=bool(saved), multiplier=100 if saved else 0)
try:
    st.session_state.draft = _product(product, 'draft_', [], None, config, 'EUR', manual=False,
                                      adding=not saved, category=st.session_state.category)
except DataError as error:
    st.session_state.draft = None
    st.info(str(error))
""")
    app.session_state['saved'] = saved
    app.session_state['category'] = category
    app.session_state['offline_planning_listings'] = {'FMEU': Listing('FMEU', datetime.now().date().isoformat(),
        {'2034-03-17': quote})}
    app.run()
    if not saved:
        app.selectbox(key='draft_code').set_value('FMEU').run()
    assert not app.exception
    return app


@pytest.mark.parametrize('german', [False, True])
def test_eligible_category_defaults_and_overrides(tmp_path, german):
    app = _product_form(tmp_path, german=german)
    assert app.session_state.draft.bucket == 'core'
    panel, = app.expander
    assert panel.label == ('Erweiterte Einstellungen' if german else 'Advanced settings')
    category = panel.selectbox(key='draft_FMEUbucket')
    assert category.options[-1] == 'Parent › Core'
    category.set_value('other').run()
    assert app.session_state.draft.bucket == 'other'
    assert not app.exception


def test_saved_category_is_preserved_and_missing_values_are_primary(tmp_path):
    app = _product_form(tmp_path, saved='other')
    assert app.session_state.draft.bucket == 'other'
    for category, saved in [('', ''), ('deleted', ''), ('core', 'deleted')]:
        app = _product_form(tmp_path, category=category, saved=saved, quote=None)
        assert not app.session_state.draft
        assert by_label(app.selectbox, 'Category').value is None
        panel, = app.expander
        assert all(w.label != 'Category' for w in panel.selectbox)
        assert all(w.label != 'Planning price' for w in panel.number_input)
        by_label(app.selectbox, 'Category').set_value('other').run()
        by_label(app.number_input, 'Planning price').set_value(99.).run()
        assert app.session_state.draft.bucket == 'other'
        assert app.session_state.draft.mark == 99.


def test_eligible_list_omits_maturities_even_during_a_roll():
    from streamlit.testing.v1 import AppTest
    from list_helpers import list_frame

    app = AppTest.from_string("""
from types import SimpleNamespace
import streamlit as st
from portfolio_app.derivatives.derivative_market import make_contract
from portfolio_app.derivatives.strategy_policy import Product, Reserve
from portfolio_app.interface.views.derivatives.strategy_policy_ui import _contracts

def held(expiry, quantity):
    return SimpleNamespace(spec=SimpleNamespace(investment_id='rolling'),
                           contract=make_contract('FMWN', expiry), quantity=quantity)

state = SimpleNamespace(positions={'old': held('2034-03-17', 2), 'new': held('2034-06-16', 3)})
products = (Product('rolling', position='new'),
            Product('auto', product='FMEU', listed=True),
            Product('pinned', product='FDXS', listed=True, expiry='2034-06-16'),
            Product('custom', product='INV', expiry='2034-03-17'))
_contracts(Reserve('group', (), products), {'rolling': 'FMWN · MSCI World EUR'}, state,
           'example', manual=False)
""").run()
    assert not app.exception
    rows = list_frame(app, 'Contracts').set_index('id')
    assert rows.name.to_dict() == {
        'rolling': 'FMWN · MSCI World EUR', 'auto': 'FMEU · MSCI Europe EUR NTR',
        'pinned': 'FDXS · Micro-DAX', 'custom': 'INV',
    }
    assert rows.loc['rolling', 'held'] == 3


def test_contract_dialog_preserves_automatic_expiry_and_validates_removal(tmp_path):
    from list_helpers import list_data

    journal = _contribution_workspace(tmp_path)
    pid = journal.investments[0].id
    pending = replace(AUTO, bucket='core', margin=500, target=1)
    reserve = Reserve(pid, (BAND,), (Product(pid, margin=500), pending))
    policy = Policy((reserve,), sizing='advisory', rules=(Rule((pending.id,), 1),))
    save_policy(tmp_path, policy, None)
    app = launch_actual(tmp_path)
    app.session_state['offline_planning_listings'] = {
        'FMEU': Listing('FMEU', datetime.now().date().isoformat(), {'2034-03-17': 80.})}
    activate(app, 'Futures')
    by_label(app.get('button_group'), 'Account workspace').set_value('Collateral').run()
    key = list_data(app, 'Strategy contracts')['context']
    app.session_state[key+'open'] = pending.id
    app.run()
    assert by_label(app.selectbox, 'Planning maturity').value == ''
    by_label(app.number_input, 'Initial margin per contract').set_value(600.).run()
    by_label(app.button, 'Remove').click().run()
    by_label(app.button, 'Remove planning contract').click().run()
    assert app.warning and load_policy(tmp_path)[0] == policy
    by_label(app.button, 'Back').click().run()
    assert by_label(app.number_input, 'Initial margin per contract').value == 600.
    by_label(app.button, 'Save contract').click().run()
    assert not app.exception
    saved = load_policy(tmp_path)[0]
    assert saved.rules == policy.rules
    assert saved.reserves[0].products[-1] == replace(pending, margin=600.)
