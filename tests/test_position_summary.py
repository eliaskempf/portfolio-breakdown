"""Shared position headlines use invented histories and offline charts only."""
from dataclasses import replace
import json
import pytest

from streamlit.testing.v1 import AppTest

from portfolio_app.ledger.account_journal import save_journal
from portfolio_app.performance.history_observations import HistoryScope, save_observations
from portfolio_app.performance.personal_performance import calculate_history
from portfolio_app.interface.shared.presentation import return_percent
from test_personal_performance import journal, observed
from test_ui import by_label


def launch(tmp_path, *, history=True, complete=True, estimated=False, demo=True):
    (tmp_path/'holdings.csv').write_text('position_key,id,name,ticker,shares,acquisition_price,acquisition_currency\n'
        'holding,invented,Invented holding,SYNTH,15,5.333333333333333,EUR\n')
    j, scope = journal(), HistoryScope(('holding',))
    book = j.securities[0]
    j = replace(j, version=5, securities=(replace(book, records=tuple(
        replace(e, estimated=estimated) if e.kind == 'buy' else e for e in book.records)),))
    store = observed(j, scope)
    if not complete:
        store = replace(store, reviews=())
    if history:
        save_journal(tmp_path, j, None)
        save_observations(tmp_path, store, None)
    app = AppTest.from_string(f'''
from pathlib import Path
from portfolio_app.interface.views.positions.position_detail import render_position_detail
from portfolio_app.portfolio.positions import read_snapshot
path = Path({str(tmp_path)!r})
row = read_snapshot(path/'holdings.csv').holdings.assign(
    current_value_reporting=300., unrealized_gain_reporting=220., cost_basis_reporting=80., return_pct=275.).iloc[0]
render_position_detail(row, path, demo={demo!r})
''', default_timeout=15).run()
    return app, calculate_history(j, scope, store, '2024-01-01', '2025-01-01')


def headlines(app):
    assert not app.exception
    return [(m.label, m.value, m.delta) for m in app.metric]


@pytest.mark.parametrize('estimated', [False, True])
def test_personal_headlines_are_identical_across_charts_ranges_and_tabs(tmp_path, estimated):
    app, result = launch(tmp_path, estimated=estimated)
    expected = [('Position value', '€300.00', '+€220.00'), ('Invested capital', '€80.00', ''),
                ('Annualized return · all history', return_percent(100*result.money_weighted), '')]
    assert headlines(app) == expected
    assert ('estimates' in by_label(app.metric, 'Position value').proto.help) == estimated
    assert ('Estimated return' in by_label(app.metric, 'Annualized return · all history').proto.help) == estimated
    assert not any(c.value.startswith('Estimated') for c in app.caption)
    by_label(app.get('button_group'), 'History type').set_value('Price').run()
    assert headlines(app) == expected
    by_label(app.get('button_group'), 'Period').set_value('1M').run()
    assert headlines(app) == expected
    by_label(app.get('button_group'), 'History type').set_value('Holdings').run()
    by_label(app.get('button_group'), 'Period').set_value('All').run()
    assert headlines(app) == expected
    assert 'Correct market data' not in [panel.label for panel in app.expander]
    figure = json.loads(app.get('plotly_chart')[0].proto.spec)
    assert figure['layout']['meta']['historyInspection']['metrics'] == []
    assert 'Total gain:' in figure['data'][0]['text'][-1]
    assert 'TWR:' in figure['data'][0]['text'][-1]
    by_label(app.get('button_group'), 'Position detail view').set_value('Details').run()
    assert headlines(app) == expected
    details = app.dataframe[0].value.set_index('Position').Details
    assert 'Correct market data' in [panel.label for panel in app.expander]
    assert details['Return on cost'] == return_percent(275)
    assert details['Unrealized gain'] == '+€220.00'


def test_summary_and_holdings_refresh_use_the_loaded_input_revisions(tmp_path, monkeypatch):
    from unittest.mock import Mock
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.ledger.security_history import history_fingerprint
    from portfolio_app.performance.personal_history_refresh import RefreshStatus, refresher
    from portfolio_app.portfolio.positions import read_snapshot

    from portfolio_app.interface.views.positions import position_detail
    from portfolio_app.market.history import DemoHistoryProvider, HistoryService
    market = HistoryService(DemoHistoryProvider(), tmp_path / '.cache' / 'history')
    monkeypatch.setattr(position_detail, 'history_for', lambda _: market)
    request = Mock(return_value=RefreshStatus())
    monkeypatch.setattr(refresher, 'request', request)
    app, _ = launch(tmp_path, demo=False)
    assert not app.exception
    request.reset_mock()
    by_label(app.get('button_group'), 'History type').set_value('Holdings').run()
    assert not app.exception
    saved, revision = load_journal(tmp_path)
    expected = (read_snapshot(tmp_path / 'holdings.csv').revision, revision)
    assert request.call_count >= 2
    for call in request.call_args_list:
        assert call.kwargs['input_revisions'] == expected
        assert call.kwargs['fingerprint'] == history_fingerprint(saved)


def test_recorded_details_reuse_the_validated_ledger_and_observations(tmp_path, monkeypatch):
    from unittest.mock import Mock
    from portfolio_app.ledger import security_history
    from portfolio_app.performance import gain_components, history_observations

    app, _ = launch(tmp_path)
    hashes = Mock(wraps=security_history.history_fingerprint)
    replays = Mock(wraps=gain_components.replay_securities)
    reads = Mock(wraps=history_observations.load_observations)
    monkeypatch.setattr(security_history, 'history_fingerprint', hashes)
    monkeypatch.setattr(gain_components, 'replay_securities', replays)
    monkeypatch.setattr(history_observations, 'load_observations', reads)
    by_label(app.get('button_group'), 'Position detail view').set_value('Details').run()
    assert not app.exception
    details = app.dataframe[0].value.set_index('Position').Details
    assert details['Recorded purchase payments'] == '€60.00'
    assert details['Unrealized gain'] == '+€220.00'
    replays.assert_not_called()
    hashes.assert_not_called()
    reads.assert_not_called()


def test_summary_only_uses_recorded_cost_and_leaves_annualized_return_unknown(tmp_path):
    app, _ = launch(tmp_path, history=False)
    assert headlines(app) == [('Position value', '€300.00', '+€220.00'),
        ('Invested capital', '€80.00', ''), ('Annualized return · all history', 'Unavailable', '')]
    assert not any(c.label == 'History type' for c in app.get('button_group'))
    assert any(c.value == 'Unrealized gain only' for c in app.caption)


def test_applied_history_shows_gain_and_return_without_confirmation(tmp_path):
    app, result = launch(tmp_path, complete=False)
    before = headlines(app)
    assert before[0] == ('Position value', '€300.00', '+€220.00')
    assert before[2] == ('Annualized return · all history', return_percent(100*result.money_weighted), '')
    by_label(app.get('button_group'), 'History type').set_value('Price').run()
    assert headlines(app) == before
    assert not any(c.value == 'History not confirmed' for c in app.caption)


@pytest.mark.parametrize('retired_by', ['another-position', 'workspace-switch'])
def test_retired_history_selector_ignores_queued_callback(tmp_path, monkeypatch, retired_by):
    from copy import deepcopy
    from portfolio_app.interface.views.positions.position_ui import request_position
    app, _ = launch(tmp_path)
    by_label(app.get('button_group'), 'History type').set_value('Price').run()
    assert app.session_state['position_history_preferences'] == {'holding': 'Price'}
    widget = by_label(app.get('button_group'), 'History type')
    metadata = app.session_state._state._state._new_widget_state.widget_metadata[widget.proto.id]
    state = dict(position_edit_selected='holding', position_edit_history_mode_holding='Price',
                 position_history_preferences={'holding': 'Price', 'other': 'Holdings'})
    monkeypatch.setattr('portfolio_app.interface.views.positions.position_detail.st.session_state', state)
    if retired_by == 'another-position':
        request_position('other', local=False)
    else:
        state.clear()
    assert 'position_edit_history_mode_holding' not in state
    before = deepcopy(state)
    # Streamlit snapshots changed callbacks before dispatch. An earlier opener
    # can retire this widget before its already-queued callback is invoked.
    metadata.callback(*(metadata.callback_args or ()), **(metadata.callback_kwargs or {}))
    assert state == before


def test_cash_balance_has_local_reason_without_market_correction(tmp_path):
    app = AppTest.from_string(f"""
from pathlib import Path
from portfolio_app.ledger.account_journal import Journal
from portfolio_app.performance.position_summary import render_position_summary
from portfolio_app.performance.performance import position_performance
from test_cash_performance import cash
row = position_performance(cash()).iloc[0]
render_position_summary(row, Path({str(tmp_path)!r}), Journal(), has_history=False, demo=True)
""").run()
    assert not app.exception
    assert 'cash balance' in by_label(app.metric, 'Annualized return · all history').proto.help.lower()
    assert not app.get('popover')


@pytest.mark.parametrize('cost,expected', [('', 'N/A · Cash balance'), ('0.8', '▲ 25.00%')])
def test_cash_details_show_finite_return_only_with_recorded_basis(tmp_path, cost, expected):
    (tmp_path/'holdings.csv').write_text(
        'position_key,id,name,shares,acquisition_price,acquisition_currency,instrument_type\n'
        f'cash,cur,Invented balance,100,{cost},EUR,cash\n')
    app = AppTest.from_string(f"""
from pathlib import Path
from portfolio_app.interface.views.positions.position_detail import render_position_detail
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.performance.performance import position_performance
root = Path({str(tmp_path)!r})
holdings = read_snapshot(root/'holdings.csv').holdings.assign(
    current_value_reporting=100., current_price=1., quote_currency='USD')
row = position_performance(holdings).iloc[0]
render_position_detail(row, root, demo=True)
""").run()
    by_label(app.get('button_group'), 'Position detail view').set_value('Details').run()
    assert not app.exception
    assert app.dataframe[0].value.set_index('Position').Details['Return on cost'] == expected


def test_headline_watcher_updates_only_on_new_evidence_or_day(tmp_path, monkeypatch):
    from datetime import date, timedelta
    from portfolio_app.interface.shared import background_ui, input_cache
    from portfolio_app.performance import position_summary
    from portfolio_app.performance.history_observations import FILE

    calls, reads, intervals = [], [], []
    active = [True]
    revision = ['first']
    def register(*, run_every):
        assert run_every == 2
        def capture(fn):
            calls.append(fn)
            return lambda: fn(intervals.append)
        return capture
    monkeypatch.setattr(background_ui, 'status_fragment', register)
    def read(directory):
        reads.append(directory)
        return None, revision[0]
    monkeypatch.setattr(input_cache, 'observation_snapshot', read)
    class Rerender(Exception):
        pass
    def rerender():
        raise Rerender
    monkeypatch.setattr(background_ui, 'owner_refresh_after_poll', lambda: rerender)

    today = date.today()
    path = tmp_path / FILE
    path.write_text('first', encoding='utf-8')
    position_summary._watch_summary_evidence(tmp_path, input_cache.file_stamp(path), revision[0], today, lambda: active[0])
    tick, = calls
    tick(intervals.append)
    assert not reads
    path.write_text('same revision', encoding='utf-8')
    tick(intervals.append)
    tick(intervals.append)
    assert reads == [tmp_path]
    revision[0] = 'second'
    path.write_text('changed', encoding='utf-8')
    with pytest.raises(Rerender):
        tick(intervals.append)
    active[0] = False
    tick(intervals.append)
    assert intervals == [None] and reads == [tmp_path, tmp_path]
    active[0] = True
    with pytest.raises(Rerender):
        position_summary._watch_summary_evidence(tmp_path, input_cache.file_stamp(path), revision[0],
                                                 today - timedelta(days=1), lambda: True)


def test_headline_owner_survives_chart_switches_and_retires_with_the_dialog(monkeypatch):
    import streamlit as st
    from portfolio_app.interface.views.positions.position_detail import _position_view_guard
    state = dict(portfolio_workspace_context='first', position_edit_selected='invented',
                 position_edit_action='Details', position_edit_dialog=True, position_detail_generation=1)
    monkeypatch.setattr(st, 'session_state', state)
    checks = []
    active = _position_view_guard('invented', include_view=False, checked_journal=lambda: checks.append('headline'))
    original_chart = _position_view_guard('invented', checked_journal=lambda: checks.append('original chart'))
    state['position_edit_history_mode_invented'] = 'Price'
    assert active() and not original_chart()
    for key, replacement in [('position_edit_selected', 'other'), ('position_edit_action', 'Edit position'),
                             ('portfolio_workspace_context', 'second'), ('position_edit_dialog', False), ('position_detail_generation', 2)]:
        before = state[key]
        state[key] = replacement
        assert not active()
        state[key] = before
    assert checks == ['headline']


@pytest.mark.parametrize('changed_file', ['holdings.csv', 'account-journal.json'])
def test_open_position_reuses_inputs_until_the_selected_sources_change(tmp_path, monkeypatch, changed_file):
    from portfolio_app.interface.shared import dialog_runtime
    from portfolio_app.interface.views.positions.position_ui import _checked_position_journal, position_dialog_sources
    from portfolio_app.workspace import storage
    import streamlit as st

    holdings = tmp_path / 'holdings.csv'
    journal_file = tmp_path / 'account-journal.json'
    holdings.write_text('invented first holding')
    journal_file.write_text('invented journal fixture')
    revisions = tuple(storage.revision(source) for source in (holdings, journal_file))
    stamps = position_dialog_sources(tmp_path)[:2]
    journal_snapshot = object(), revisions[1]
    reads = []
    revision = storage.revision

    def track_revision(source):
        reads.append(source)
        return revision(source)

    class RefreshOwner(Exception):
        pass

    def rerender():
        raise RefreshOwner

    monkeypatch.setattr(storage, 'revision', track_revision)
    monkeypatch.setattr(dialog_runtime, 'local_dialog_updates', lambda: lambda fn: fn)
    monkeypatch.setattr(st, 'rerun', rerender)
    current = _checked_position_journal(holdings, stamps, revisions, journal_snapshot)
    assert current() is journal_snapshot and reads == []
    source = tmp_path / changed_file
    temporary = source.with_suffix('.new')
    temporary.write_bytes(source.read_bytes())
    temporary.replace(source)
    assert current() is journal_snapshot
    assert current() is journal_snapshot and reads == [source]

    source.write_text('invented replacement')
    with pytest.raises(RefreshOwner):
        current()
    source.unlink()
    with pytest.raises(RefreshOwner):
        current()


@pytest.mark.parametrize('currency,has_rate,stale', [
    ('USD', True, False), ('GBP', False, False), ('GBP', False, True), ('EUR', True, False)])
def test_position_details_explain_the_current_quote_conversion(tmp_path, currency, has_rate, stale):
    import json
    (tmp_path/'holdings.csv').write_text(
        'id,name,ticker,shares,acquisition_price,acquisition_currency\n'
        'invented,Invented Loom,TEST-LOOM,4,19,GBP\n')
    quote_date, rate_date = '2025-03-07T10:00:00+00:00', '2025-03-06T09:00:00+00:00'
    (tmp_path/'prices.json').write_text(json.dumps({
        'prices': {'TEST-LOOM': {'price': 25, 'currency': currency, 'observed_at': quote_date}},
        'fx': {'USD': {'price': .8, 'currency': 'EUR', 'observed_at': rate_date}},
    }))
    app = AppTest.from_string(f"""
from datetime import datetime, timedelta
from pathlib import Path
from portfolio_app.interface.views.positions.position_detail import render_position_detail
from portfolio_app.market.prices import PriceService, StaticProvider
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.portfolio.valuation import value_holdings
from portfolio_app.performance.performance import position_performance
root = Path({str(tmp_path)!r})
checked = datetime.fromisoformat({quote_date!r}) + timedelta(days={8 if stale else 1})
prices = PriceService(StaticProvider(root/'prices.json'), now=lambda: checked)
valued = value_holdings(read_snapshot(root/'holdings.csv').holdings, prices)
render_position_detail(position_performance(valued).iloc[0], root, demo=True)
""").run()
    by_label(app.get('button_group'), 'Position detail view').set_value('Details').run()
    assert not app.exception
    details = app.dataframe[0].value.set_index('Position').Details
    assert details['Quote date'] == quote_date
    assert details['Average buy-in'] == '£19.00'
    if currency == 'EUR':
        assert not any(key.startswith('Exchange rate') for key in details.index)
    elif has_rate:
        assert details['Exchange rate (EUR per USD)'] == '0.8'
        assert details['Exchange rate date'] == rate_date
    else:
        assert details['Exchange rate (EUR per GBP)'] == 'Unavailable'
        assert 'Exchange rate date' not in details.index
        expected = 'Missing GBP/EUR exchange rate'
        if stale:
            expected += '. Using a stale price.'
        assert any(caption.value == expected for caption in app.caption)


def test_missing_rate_and_quote_age_are_localized_without_rewriting_provider_text(monkeypatch):
    from portfolio_app.interface.shared import language
    from portfolio_app.interface.shared.quote_sources import display_valuation_note
    from portfolio_app.localization import PresentationPreferences

    monkeypatch.setattr(language, 'preferences', lambda: PresentationPreferences('de', 'current'))
    missing = 'Missing GBP/EUR exchange rate'
    assert display_valuation_note(missing) == 'Wechselkurs GBP/EUR fehlt'
    assert display_valuation_note(missing + ' Using a stale price.') == (
        'Wechselkurs GBP/EUR fehlt. Der verwendete Kurs ist veraltet.')
    assert display_valuation_note(missing + ': no observation! Using a stale price.') == (
        'Wechselkurs GBP/EUR fehlt: no observation! Der verwendete Kurs ist veraltet.')
    assert display_valuation_note('Provider: ' + missing) == 'Provider: ' + missing


@pytest.mark.parametrize('source,label', [('', 'Manual unit price'), ('snapshot', 'Snapshot unit price')])
def test_position_details_use_the_recorded_date_for_manual_prices(tmp_path, source, label):
    (tmp_path/'prices.json').write_text('{"prices": {}, "fx": {}}')
    (tmp_path/'holdings.csv').write_text(
        'id,name,ticker,shares,quantity_unit,manual_price,manual_price_date,manual_price_currency,import_source\n'
        f'invented,Invented Loom,TEST-LOOM,2,pieces,275,2026-03-08,EUR,{source}\n')
    app = AppTest.from_string(f"""
from pathlib import Path
from portfolio_app.interface.views.positions.position_detail import render_position_detail
from portfolio_app.market.prices import PriceService, StaticProvider
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.portfolio.valuation import value_holdings
from portfolio_app.performance.performance import position_performance
root = Path({str(tmp_path)!r})
valued = value_holdings(read_snapshot(root/'holdings.csv').holdings, PriceService(StaticProvider(root/'prices.json')))
render_position_detail(position_performance(valued).iloc[0], root, demo=True)
""").run()
    by_label(app.get('button_group'), 'Position detail view').set_value('Details').run()
    assert not app.exception
    details = app.dataframe[0].value.set_index('Position').Details
    assert details[label] == '€275.00'
    assert details['Valuation date'] == '2026-03-08'
    assert 'Market price' not in details and 'Quote date' not in details


@pytest.mark.parametrize('known_gross,realized_label,realized_amount', [
    (None, 'Recorded realized gain', '—'),
    (42, 'Known realized gain (partial)', '+€0.00'),
    (60, 'Known realized gain (partial)', '+€18.00'),
])
def test_realized_gain_discloses_only_covered_disposals(tmp_path, known_gross, realized_label, realized_amount):
    from portfolio_app.ledger.security_history import Charge, SecurityEvent

    app, _ = launch(tmp_path, history=False)
    initial = journal()
    events = (SecurityEvent('opening', 'opening', '2024-01-01', quantity=2, currency='EUR'),
              SecurityEvent('purchase', 'buy', '2024-02-01', quantity=4, amount=80, currency='EUR', charges_known=True),
              SecurityEvent('mixed-sale', 'sell', '2024-03-01', quantity=3, amount=90, currency='EUR', charges_known=True))
    if known_gross is not None:
        events += (SecurityEvent('known-sale', 'sell', '2024-04-01', quantity=2, amount=known_gross, currency='EUR',
                                 charges=(Charge(2, 'EUR'),), charges_known=True),)
    book = replace(initial.securities[0], records=events, active_ids=tuple(e.id for e in events))
    save_journal(tmp_path, replace(initial, securities=(book,)), None)
    by_label(app.get('button_group'), 'Position detail view').set_value('Details').run()
    assert not app.exception
    details = app.dataframe[0].value.set_index('Position').Details
    assert details[realized_label] == realized_amount
    assert details['Recorded sale proceeds (net)'] == {None:'€90.00', 42:'€130.00', 60:'€148.00'}[known_gross]
