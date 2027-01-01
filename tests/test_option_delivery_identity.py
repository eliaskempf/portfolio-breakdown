"""Synthetic automatic delivery identity at read, edit and replay boundaries."""
from dataclasses import replace
from datetime import timedelta
import json
from types import SimpleNamespace

import pytest

from portfolio_app.market import option_market as market
from portfolio_app.market.acquisition import Provenance
from portfolio_app.market.option_reuse import carry_prices
from portfolio_app.portfolio.holdings import DataError
from test_option_market import NOW, SERIES, quote
from test_option_reused_prices import prices, series


FIRST, SECOND = SERIES
ORIGIN = Provenance('alternate', 'Synthetic venue', 'chain', NOW.isoformat())
LATER = NOW + timedelta(seconds=10)


def test_persisted_automatic_quote_must_belong_to_current_listing(tmp_path):
    q = market.select_quote(FIRST, quote(FIRST), 402, NOW, spot_time=NOW, provenance=ORIGIN)
    market.write_quotes(tmp_path, {FIRST.id: q}, None)
    records, revision = market.read_quotes(tmp_path)
    assert records[FIRST.id].symbol == FIRST.provider_symbol
    renamed = replace(FIRST, provider_symbol='NEWCODE')
    journal = SimpleNamespace(option_series=(renamed,))
    assert not market.current_marks(tmp_path, journal, NOW.date())
    assert market.read_quotes(tmp_path)[1] == revision
    manual = market.Quote(FIRST.id, q.date, None, None, 'Manual', LATER.isoformat(), delta='.5')
    with pytest.raises(DataError):
        carry_prices(renamed, records[FIRST.id], manual)
    # A complete trade at a new verified listing may lack the old spot.
    import pandas as pd
    from portfolio_app.market.contracts import OptionChain
    chain = OptionChain(pd.DataFrame([quote(renamed)]), None, {}, renamed.expiry, ORIGIN)
    provider = SimpleNamespace(chain=lambda *_: chain)
    state = SimpleNamespace(options={renamed.id: SimpleNamespace(contract=renamed, quantity=1)})
    assert not market.refresh_quotes(tmp_path, state, provider, LATER)
    result = market.current_marks(tmp_path, journal, NOW.date())[FIRST.id]
    assert result.premium == 18 and result.spot is None
    assert market.read_quotes(tmp_path)[0][FIRST.id].symbol == 'NEWCODE'


def test_observation_times_cannot_advance_during_cache_reuse():
    future = dict(quote(FIRST), lastTradeDate=LATER)
    assert market.select_quote(FIRST, future, 402, LATER, provenance=ORIGIN) is None
    assert market.select_quote(FIRST, future, 402, LATER, quote_time=LATER, provenance=ORIGIN) is None
    q = market.select_quote(FIRST, quote(FIRST), 402, LATER, quote_time=LATER, spot_time=LATER, provenance=ORIGIN)
    assert q.premium == 18 and q.ask is q.bid is q.spot is q.iv is None
    assert q.premium_time == NOW
    valid = market.select_quote(FIRST, quote(FIRST), 402, LATER, spot_time=NOW, provenance=ORIGIN)
    edit = market.Quote(FIRST.id, valid.date, None, None, 'Manual', LATER.isoformat(), delta='.5')
    used = carry_prices(FIRST, valid, edit)
    for field in ('spot_at', 'premium_at'):
        with pytest.raises(DataError):
            replace(used.reused, **{field: LATER.isoformat()})


def test_original_writer_retains_the_binding_after_saving_an_unrelated_quote(tmp_path):
    q = market.select_quote(FIRST, quote(FIRST), 402, NOW, spot_time=NOW, provenance=ORIGIN)
    market.write_quotes(tmp_path, {FIRST.id: q}, None)
    path = tmp_path / market.FILE
    version_one = json.loads(path.read_bytes())
    version_one.pop('quote_symbols')
    version_one['quotes'].append(dict(version_one['quotes'][0], contract_id=SECOND.id))
    path.write_text(json.dumps(version_one), encoding='utf-8')
    new = market.read_quotes(tmp_path)[0]
    assert new[FIRST.id] == q
    assert not market.usable_quotes([replace(FIRST, provider_symbol='NEWCODE')], new)


@pytest.mark.parametrize('bad', ['premium', 'spot', 'neither', 'undated'])
def test_legacy_observations_cannot_postdate_delivery_or_block_a_valid_repair(tmp_path, bad):
    row = quote(FIRST)
    if bad == 'spot':
        row['lastTradeDate'] = NOW - timedelta(minutes=2)
    q = market.select_quote(FIRST, row, 402, NOW, spot_time=NOW)
    received = NOW - timedelta(seconds=1) if bad in ('spot', 'premium') else NOW
    legacy = replace(q, symbol=None, retrieved=received.isoformat(), delta='.52',
                     assumptions='' if bad == 'undated' else q.assumptions)
    market.write_quotes(tmp_path, {FIRST.id: legacy}, None)
    path = tmp_path / market.FILE
    original = path.read_bytes()
    usable = market.usable_quotes(SERIES, market.read_quotes(tmp_path)[0])
    assert path.read_bytes() == original
    if bad == 'premium':
        assert not usable
    elif bad == 'spot':
        visible = usable[FIRST.id]
        assert visible.premium == 18 and visible.spot is visible.iv is visible.delta is None
        entered = market.Quote(FIRST.id, q.date, None, None, 'Manual', LATER.isoformat(), delta='.6')
        edit = carry_prices(FIRST, visible, entered)
        assert edit.premium == 18 and edit.delta == entered.delta and edit.spot is None
    else:
        assert usable == {FIRST.id: legacy}
        return
    import pandas as pd
    from portfolio_app.market.contracts import OptionChain
    chain = OptionChain(pd.DataFrame([row]), None, {}, FIRST.expiry, ORIGIN)
    provider = SimpleNamespace(chain=lambda *_: chain)
    state = SimpleNamespace(options={FIRST.id: SimpleNamespace(contract=FIRST, quantity=1)})
    assert not market.refresh_quotes(tmp_path, state, provider, LATER)
    repaired = market.read_quotes(tmp_path)[0][FIRST.id]
    assert repaired.symbol == FIRST.provider_symbol and repaired.premium == 18 and repaired.spot is None


@pytest.mark.parametrize('bad', ['mapping', 'owner', 'empty', 'orphan', 'date', 'symbol'])
def test_unreadable_listing_receipts_do_not_overwrite_a_valid_quote(tmp_path, bad):
    q = market.select_quote(FIRST, quote(FIRST), 402, NOW, spot_time=NOW, provenance=ORIGIN)
    market.write_quotes(tmp_path, {FIRST.id: q}, None)
    path = tmp_path / market.FILE
    doc = json.loads(path.read_bytes())
    assert doc['quote_symbols'][FIRST.id] == FIRST.provider_symbol
    if bad == 'mapping':
        doc['quote_symbols'] = []
    elif bad == 'owner':
        doc['quotes'][0]['source'] = 'Manual'
    elif bad == 'empty':
        doc['quote_symbols'][FIRST.id] = ''
    elif bad == 'orphan':
        doc['quote_symbols'][SECOND.id] = 'OTHER'
    elif bad == 'symbol':
        doc['quote_symbols'][FIRST.id] = 'DIFFERENT'
    else:
        doc['quotes'][0]['retrieved'] = (NOW - timedelta(seconds=1)).isoformat()
    raw = json.dumps(doc).encode()
    path.write_bytes(raw)
    with pytest.raises(DataError):
        market.read_quotes(tmp_path)
    assert path.read_bytes() == raw


@pytest.mark.parametrize('bad', ['put', 'shared'])
def test_csv_help_offers_only_a_key_that_resolves_to_the_selected_contract(tmp_path, monkeypatch, bad):
    first = series('P') if bad == 'put' else replace(series(), provider_symbol='opaque')
    contracts = [first] if bad == 'put' else [first, replace(first, strike=110)]
    app = prices(tmp_path, monkeypatch, *contracts)
    app.radio[1].set_value('CSV').run()
    assert not app.exception
    header, hint = [item.value for item in app.code]
    assert hint == first.id
    row, = market.csv_closes(f'{header}\n{hint},2025-01-03,18,USD', contracts)
    assert row == (first, '2025-01-03', 18)


@pytest.mark.parametrize('text', [
    'contract,contract,date,close,currency\nSYN-A,SYN-B,2025-01-03,18,USD',
    'contract,date,close,close,currency\nSYN-A,2025-01-03,4,40,USD',
    'contract,date,close,Close,currency\nSYN-A,2025-01-03,4,40,USD',
    'contract,date,close,currency\nSYN-A,2025-01-03,4,USD,extra',
    'contract,date,close,currency,note\nSYN-A,2025-01-03,4,USD',
    'contract,date,close,currency,note\nSYN-A,2025-01-03,4,USD,"unclosed',
])
def test_ambiguous_closing_price_csv_is_rejected_as_a_whole(text):
    with pytest.raises(DataError):
        market.csv_closes(text, SERIES)
