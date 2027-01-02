"""Synthetic current-day adjustments, including saved values rejected on refresh."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from portfolio_app.interface.views.derivatives import option_analysis_ui as ui
from portfolio_app.ledger.options import OptionSeries
from portfolio_app.market import option_market as options
from portfolio_app.portfolio.holdings import DataError


def series(side='C'):
    expiry = date.today() + timedelta(days=90)
    return OptionSeries('synthetic', 'SYN', 'USD', str(expiry), 100, 'call', 100,
                        provider_symbol='SYN' + expiry.strftime('%y%m%d') + side + '00100000')


def saved(contract):
    trade = datetime.combine(date.today(), datetime.min.time(), options.NY).replace(hour=10)
    stamp = (trade + timedelta(minutes=10)).isoformat()
    assumptions = ('Model\nOption chain · Synthetic venue (sample) · Alternative (incomplete) · Retrieved '
                   + stamp + '\nPremium · ' + trade.isoformat() + '\nSpot · ' + (trade + timedelta(minutes=2)).isoformat()
                   + '\nIV · Old estimate\nRate · Unrelated prior rate\nDividend history · Old history')
    return options.Quote(contract.id, str(date.today()), 7, 104, 'Synthetic venue last trade', stamp,
                         assumptions=assumptions)


def journal(*contracts):
    return SimpleNamespace(option_series=contracts)


def prices(root, monkeypatch, *contracts):
    monkeypatch.setattr(ui, 'tr', lambda text: text)
    app = AppTest.from_string("""
import streamlit as st
from portfolio_app.market.option_market import read_quotes
from portfolio_app.interface.views.derivatives.option_analysis_ui import evidence
root = st.session_state.directory
quotes, revision = read_quotes(root)
evidence(root, st.session_state.journal, st.session_state.strat, quotes, revision)
""")
    app.session_state['directory'] = root
    app.session_state['journal'] = journal(*contracts)
    legs = [SimpleNamespace(balance=SimpleNamespace(contract=c, quantity=1)) for c in contracts]
    app.session_state['strat'] = SimpleNamespace(legs=legs)
    app.run()
    assert not app.exception
    return app


def edit(app, **values):
    prefix = app.session_state['option_mark_prefix']
    if values.keys() & {'iv', 'dividend', 'rate'}:
        app.checkbox(key=prefix + 'estimate').check().run()
    if values.keys() & {'gamma', 'theta', 'vega', 'rho'}:
        app.checkbox(key=prefix + 'broker').check().run()
    for key, value in values.items():
        app.number_input(key=app.session_state['option_mark_prefix'] + key).set_value(value)
    app.run()
    next(b for b in app.button if b.label == 'Save quote').click().run()
    assert not app.exception


@pytest.mark.parametrize('bad', ['put', 'shared'])
def test_rejected_quote_cannot_flow_back_into_valuation_as_manual(tmp_path, monkeypatch, bad):
    contract = series('P') if bad == 'put' else replace(series(), provider_symbol='opaque')
    others = [] if bad == 'put' else [replace(contract, strike=110)]
    book = journal(contract, *others)
    receipt = saved(contract)
    options.write_quotes(tmp_path, {contract.id: receipt}, None)
    assert not options.current_marks(tmp_path, book, date.today())
    app = prices(tmp_path, monkeypatch, *book.option_series)
    assert all(receipt.source not in c.value for c in app.caption)
    assert any('contract' in c.value for c in app.warning)
    assert options.read_quotes(tmp_path)[0] == {contract.id: receipt}
    edit(app, delta=.65)
    mark = options.current_marks(tmp_path, book, date.today())[contract.id]
    assert mark.source == 'Manual' and mark.delta == Decimal('.65')
    assert mark.premium is mark.spot is None
    edit(app, premium=8., spot=105.)
    revised = options.current_marks(tmp_path, book, date.today())[contract.id]
    assert revised.premium == 8 and revised.spot == 105


def test_manual_evidence_survives_an_opaque_collision_in_both_orders(tmp_path, monkeypatch):
    first = replace(series(), provider_symbol='opaque')
    other = replace(first, strike=110)
    explicit = replace(saved(first), source='Manual', assumptions='Manual')
    options.write_quotes(tmp_path, {first.id: explicit, other.id: saved(other)}, None)
    for book in (journal(first, other), journal(other, first)):
        assert options.current_marks(tmp_path, book, date.today()) == {first.id: explicit.mark(first)}
    app = prices(tmp_path, monkeypatch, first, other)
    edit(app, delta=.7)
    values, _ = options.read_quotes(tmp_path)
    assert values[first.id].premium == explicit.premium and values[other.id].source == saved(other).source


def test_price_draft_follows_one_contract_in_one_workspace(tmp_path, monkeypatch):
    contracts = [replace(series(), strike=n, provider_symbol='opaque-' + str(n)) for n in range(100, 107)]
    app = prices(tmp_path, monkeypatch, *contracts)
    prefix = app.session_state['option_mark_prefix']
    app.number_input(key=prefix + 'premium').set_value(4.).run()
    app.checkbox(key=prefix + 'broker').check().run()
    app.number_input(key=prefix + 'gamma').set_value(.2).run()
    app.text_input(key='mark_contract_filter').set_value('106 call').run()
    assert app.radio(key='mark_contract').value == contracts[-1].id
    assert all(n.value is None for n in app.number_input)
    assert not any(c.value for c in app.checkbox)
    app.text_input(key='mark_contract_filter').set_value('no such strike').run()
    assert not app.number_input and not app.button
    app.text_input(key='mark_contract_filter').set_value('106 call').run()
    prefix = app.session_state['option_mark_prefix']
    app.number_input(key=prefix + 'delta').set_value(.75).run()
    app.session_state['directory'] = tmp_path / 'other'
    app.run()
    assert not app.exception and app.number_input
    assert all(n.value is None for n in app.number_input)
    app.radio[1].set_value('Daily close').run()
    prefix = app.session_state['option_mark_prefix']
    app.number_input(key=prefix + 'closing').set_value(6.).run()
    app.text_input(key='mark_contract_filter').set_value('103 call').run()
    assert app.radio(key='mark_contract').value == contracts[3].id
    assert not app.exception and app.number_input[0].value is None
    assert not app.button and not list(tmp_path.rglob('*.json'))


@pytest.mark.parametrize('provided,carried', [({}, (7, 104)), ({'premium': 7.}, (None, 104)),
                                                ({'spot': 104.}, (7, None)), ({'spot': 104., 'premium': 7.}, None)])
def test_original_delivery_stays_with_only_prices_left_blank(tmp_path, monkeypatch, provided, carried):
    c = series()
    original = saved(c)
    options.write_quotes(tmp_path, {c.id: original}, None)
    app = prices(tmp_path, monkeypatch, c)
    assert any('blank' in row.value for row in app.caption)
    edit(app, delta=.61, **provided)
    for delta in ('.61', '.62'):
        q = options.read_quotes(tmp_path)[0][c.id]
        assert q.source == 'Manual' and q.premium == 7 and q.spot == 104 and q.delta == Decimal(delta)
        assert not options._can_replace(q, original)
        assert q.curve is q.prior_rate is q.rate is q.iv is q.dividend is None
        row = json.loads((tmp_path / options.FILE).read_bytes())
        assert row['version'] == 1 and 'reused' not in row['quotes'][0]
        legacy = options.Quote(**row['quotes'][0])
        assert legacy == (q.reused.without_prices(q) if carried else q)
        if not carried:
            assert q.reused is None and 'reused_inputs' not in row
            assert 'Synthetic venue' not in ui._summary(q)
        else:
            assert (q.reused.premium, q.reused.spot) == carried
            assert q.reused.symbol is None and q.reused.checked_symbol == c.provider_symbol
            assert q.reused.retrieved == original.retrieved
            assert q.reused.premium_at == (original.premium_time.isoformat() if carried[0] else None)
            assert bool(q.reused.spot_at) == bool(carried[1])
            assert q.mark(c).price_inputs
            for value in (ui._summary(q), ui._input_help([(c, q)]), q.mark(c).price_inputs):
                assert 'Synthetic venue' in value and 'Alternative (incomplete)' in value
                assert original.retrieved in value
                assert ('10:00:00' in value) == bool(carried[0])
                assert ('10:02:00' in value) == bool(carried[1])
                assert ('last trade' in value) == bool(carried[0])
                assert all(old not in value for old in ('Unrelated prior rate', 'Old estimate', 'Old history'))
        if delta == '.61':
            app = prices(tmp_path, monkeypatch, c)
            edit(app, delta=.62)
    app = prices(tmp_path, monkeypatch, c)
    edit(app, premium=8., spot=105.)
    assert options.read_quotes(tmp_path)[0][c.id].reused is None


def test_newer_date_does_not_inherit_older_inputs(tmp_path, monkeypatch):
    c = series()
    old = replace(saved(c), date=(date.today() - timedelta(days=1)).isoformat(), assumptions='')
    options.write_quotes(tmp_path, {c.id: old}, None)
    app = prices(tmp_path, monkeypatch, c)
    assert not any('blank' in row.value for row in app.caption)
    edit(app, delta=.6)
    q = options.read_quotes(tmp_path)[0][c.id]
    assert q.reused is q.premium is q.spot is None


@pytest.mark.parametrize('manual', [dict(delta=.5), dict(premium=8.), dict(premium=8., iv=22.)])
def test_later_symbol_conflict_withholds_carried_inputs_and_dependent_estimates(tmp_path, monkeypatch, manual):
    c = replace(series(), provider_symbol='opaque')
    options.write_quotes(tmp_path, {c.id: saved(c)}, None)
    edit(prices(tmp_path, monkeypatch, c), rate=2., dividend=0., gamma=.123, **manual)
    quotes, rev = options.read_quotes(tmp_path)
    assert quotes[c.id].delta is not None and quotes[c.id].iv is not None
    other = replace(c, strike=110)
    for group in ((c, other), (replace(c, provider_symbol='new-code'),)):
        q = options.usable_quotes(iter(group), quotes)[c.id]
        assert q.reused is None and q.spot is None and q.gamma == Decimal('.123')
        assert q.premium == manual.get('premium')
        assert q.delta == (Decimal('.5') if 'delta' in manual else None)
        assert q.iv == (Decimal('.22') if 'iv' in manual else None)
        assert options.current_marks(tmp_path, journal(*group), date.today())[c.id] == q.mark(group[0])
        app = prices(tmp_path, monkeypatch, *group)
        assert app.warning and not any('Synthetic venue' in row.value for row in app.caption)
        assert options.read_quotes(tmp_path)[1] == rev


@pytest.mark.parametrize('bad', ['mapping', 'orphan', 'date', 'symbol', 'key', 'owner', 'source', 'premium',
                                 'time', 'naive', 'mismatch', 'extra', 'derived', 'chain'])
def test_damaged_optional_price_receipt_never_silently_disappears(tmp_path, monkeypatch, bad):
    c = series()
    options.write_quotes(tmp_path, {c.id: saved(c)}, None)
    edit(prices(tmp_path, monkeypatch, c), delta=.61)
    path = tmp_path / options.FILE
    doc = json.loads(path.read_bytes())
    original = doc['reused_inputs'][c.id]
    if bad == 'mapping':
        doc['reused_inputs'] = []
    elif bad == 'orphan':
        doc['reused_inputs']['unknown'] = original
    elif bad == 'owner':
        doc['quotes'][0]['source'] = 'Automatic'
    elif bad == 'mismatch':
        doc['quotes'][0]['spot'] = '96'
    else:
        original.update({'date': dict(date='2020-01-02'), 'symbol': dict(symbol=' '), 'key': dict(contract_id='other'),
                         'source': dict(source='Manual'), 'premium': dict(premium='NaN'), 'time': dict(spot_at='bad'),
                         'naive': dict(retrieved='2020-01-02T00:00:00'), 'extra': dict(unknown='unsupported'),
                         'derived': dict(derived_iv=True), 'chain': dict(chain='ok\nRate · another input')}[bad])
    raw = json.dumps(doc).encode()
    path.write_bytes(raw)
    with pytest.raises(DataError):
        options.read_quotes(tmp_path)
    assert path.read_bytes() == raw

@pytest.mark.parametrize('provided', [{}, dict(delta=0), dict(spot=103, iv='.25'), dict(premium=7)])
def test_v1_rewrite_never_promotes_a_carried_price_or_dependent_estimate_to_manual(tmp_path, provided):
    from portfolio_app.market.option_reuse import carry_prices, estimate_manual

    c = series()
    edit = dict(premium=None, spot=None, rate='.03', dividend=0, assumptions='Manual')
    edit.update(provided)
    entered = replace(saved(c), source='Manual', **edit)
    q = estimate_manual(c, carry_prices(c, saved(c), entered))
    options.write_quotes(tmp_path, {c.id: q}, None)
    assert options.read_quotes(tmp_path)[0][c.id] == q
    path = tmp_path / options.FILE
    doc = json.loads(path.read_bytes())
    doc.pop('reused_inputs')
    path.write_text(json.dumps(doc), encoding='utf-8')
    old = options.read_quotes(tmp_path)[0][c.id]
    assert old.reused is None and old.premium == provided.get('premium') and old.spot == provided.get('spot')
    assert old.iv == (Decimal('.25') if 'iv' in provided else None)
    assert old.delta == (q.delta if 'iv' in provided else provided.get('delta'))


def test_midpoint_unknown_source_and_independent_model_inputs():
    from portfolio_app.market.option_reuse import carry_prices, estimate_manual

    c = series()
    when = datetime.combine(date.today(), datetime.min.time(), options.NY).replace(hour=10)
    row = dict(contractSymbol=c.provider_symbol, currency=c.currency, strike=c.strike, contractSize='REGULAR',
               bid=6.9, ask=7.1)
    automatic = options.select_quote(c, row, 104, when, quote_time=when, spot_time=when)
    entered = replace(saved(c), source='Manual', premium=None, spot=105, iv='.25', rate='.03', dividend=0,
                      assumptions='Manual')
    result = estimate_manual(c, carry_prices(c, automatic, entered))
    assert result.premium == 7 and result.delta and result.reused.spot is None
    assert 'Indicative midpoint' in ui._summary(result) and 'Source not recorded' in ui._summary(result)
    assert 'Yahoo' not in ui._summary(result) and 'last trade' not in ui._summary(result)
    # An explicit spot and IV are sufficient for delta without the old premium.
    conflict = replace(c, provider_symbol='changed')
    checked = options.usable_quotes([conflict], {c.id: result})[c.id]
    assert checked.premium is None and checked.spot == 105 and checked.delta == result.delta
    assert checked.iv == Decimal('.25') and checked.reused is None


def test_repeated_edits_keep_only_remaining_auto_field_and_do_not_invent_observation_times(tmp_path, monkeypatch):
    c = series()
    old = replace(saved(c), assumptions='Legacy')
    options.write_quotes(tmp_path, {c.id: old}, None)
    edit(prices(tmp_path, monkeypatch, c), delta=.61)
    q = options.read_quotes(tmp_path)[0][c.id]
    assert q.reused.premium_at is q.reused.spot_at is None
    assert old.retrieved in ui._summary(q)
    edit(prices(tmp_path, monkeypatch, c), premium=0.)
    q = options.read_quotes(tmp_path)[0][c.id]
    assert q.premium == 0 and q.reused.premium is None and q.reused.spot == 104
    assert 'last trade' not in ui._summary(q) and 'Source not recorded' in ui._summary(q)
    edit(prices(tmp_path, monkeypatch, c), spot=105., delta=.64)
    latest = options.read_quotes(tmp_path)[0][c.id]
    assert latest.reused is None and latest.premium == 0 and latest.spot == 105
