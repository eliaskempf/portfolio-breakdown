"""Downloads use invented holdings and injected market observations only."""
from dataclasses import replace
from datetime import date
from decimal import Decimal as D

import pytest
from streamlit.testing.v1 import AppTest

from portfolio_app.ledger.account_journal import Journal
from portfolio_app.ledger.history_commands import reconstruction_candidate
from portfolio_app.performance.history_observations import HistoryScope, Observation, ObservationStore, load_observations
from portfolio_app.performance.history_view import history_view
from portfolio_app.performance.personal_market import download_scope_observations
from portfolio_app.ledger.security_history import SecurityBook, SecurityEvent, Charge


def setup(root):
    (root/'holdings.csv').write_text('id,name,ticker,shares\ninvented,Invented,FAKE,2\n')
    trade = SecurityEvent('buy', 'buy', '2024-01-02', quantity=D(2), price=D(10), currency='EUR',
                          charges=(Charge(D(1), 'GBP'),), charges_known=True)
    book = reconstruction_candidate(SecurityBook('position-0', 'invented', ('2', '', ''), records=(trade,)),
                                    ('buy',), starts_at_zero=True)
    return Journal(version=2, securities=(book,)), HistoryScope(('position-0',))


def test_loader_uses_observed_and_recorded_currencies_and_keeps_manual_values(tmp_path, monkeypatch):
    import portfolio_app.performance.personal_market as market
    journal, scope = setup(tmp_path)
    original = Observation('manual', 'price', 'position-0', '2024-01-02', D(9), 'USD')
    store = ObservationStore((original,))
    calls = []
    def prices(ticker, identity, start, end):
        calls.append((ticker, start, end))
        return (replace(original, id='download', amount=D(11), source='Invented feed'),)
    def fx(source, target, start, end):
        calls.append((source, target, start, end))
        return (Observation(source, 'fx', source+'/'+target, start, D(1), source, target=target, source='Invented FX'),)
    monkeypatch.setattr(market, 'fetch_security_prices', prices)
    monkeypatch.setattr(market, 'fetch_fx', fx)
    updated, errors = download_scope_observations(tmp_path, journal, scope, store, '2024-01-01', '2024-02-01', 'EUR')
    assert not errors and updated.observations[0] == original
    assert len(updated.observations) == 3
    assert calls == [('FAKE', '2024-01-01', '2024-02-01'),
                     ('GBP', 'EUR', '2024-01-01', '2024-02-01'), ('USD', 'EUR', '2024-01-01', '2024-02-01')]


def test_empty_history_load_action_fetches_through_today_without_review_or_journal_changes(tmp_path, monkeypatch):
    import portfolio_app.performance.personal_market as market
    from portfolio_app.ledger.account_journal import save_journal, load_journal
    journal, scope = setup(tmp_path)
    save_journal(tmp_path, journal, None)
    assert not history_view(journal, scope, ObservationStore(), today=date.today()).useful
    calls = []
    def fetch(ticker, identity, start, end):
        calls.append((start, end))
        return tuple(Observation(str(i), 'price', identity, stamp, D(value), 'EUR', source='Invented feed')
                     for i, (stamp, value) in enumerate([('2024-01-02', 10), (end, 12)]))
    monkeypatch.setattr(market, 'fetch_security_prices', fetch)
    monkeypatch.setattr(market, 'fetch_fx', lambda *a: ())
    app = AppTest.from_string(f'''from pathlib import Path
from portfolio_app.ledger.account_journal import load_journal
from portfolio_app.performance.history_observations import HistoryScope
from portfolio_app.interface.views.history.history_ui import render_history_results
root = Path({str(tmp_path)!r})
render_history_results(root, load_journal(root)[0], HistoryScope(('position-0',)), key='test_')
''', default_timeout=20).run()
    assert not app.exception
    next(b for b in app.button if b.label == 'Load prices and FX').click().run()
    assert not app.exception
    assert calls == [('2024-01-01', date.today().isoformat())]
    store, _ = load_observations(tmp_path)
    assert not store.reviews and load_journal(tmp_path)[0] == journal
    view = history_view(journal, scope, store, today=date.today())
    assert view.useful and view.all_end == date.today().isoformat()
    assert view.all_result.money_weighted is None
    app.segmented_control[0].set_value('All').run()
    assert app.get('plotly_chart')


def test_partial_download_keeps_prices_and_exposes_missing_fx(tmp_path, monkeypatch):
    import portfolio_app.performance.personal_market as market
    journal, scope = setup(tmp_path)
    price = Observation('price', 'price', 'position-0', '2024-01-02', D(10), 'USD', source='Invented feed')
    monkeypatch.setattr(market, 'fetch_security_prices', lambda *a: (price,))
    def unavailable(*args):
        raise OSError('Invented outage')
    monkeypatch.setattr(market, 'fetch_fx', unavailable)
    updated, errors = download_scope_observations(tmp_path, journal, scope, ObservationStore(), '2024-01-01', '2024-02-01', 'EUR')
    assert updated.observations == (price,) and not updated.reviews
    assert len(errors) == 2 and all('retry historical FX' in error for error in errors)
    assert not history_view(journal, scope, updated, today=date(2024, 2, 1)).useful


def test_receiving_account_download_includes_currency_from_fx_leg(tmp_path, monkeypatch):
    import portfolio_app.performance.personal_market as market
    from portfolio_app.ledger.account_journal import Account, Event
    setup(tmp_path)
    journal = Journal(version=2, accounts=(Account('a', 'Invented source'), Account('b', 'Invented destination')),
        events=(Event('fx', '2024-01-02', 'fx', account_id='a', currency='USD', amount=D(10),
                      other_account_id='b', other_currency='GBP', other_amount=D(8)),))
    calls = []
    def fx(source, target, start, end):
        calls.append(source)
        return (Observation(source, 'fx', source+'/'+target, start, D(1), source, target=target, source='Invented FX'),)
    monkeypatch.setattr(market, 'fetch_fx', fx)
    updated, errors = download_scope_observations(tmp_path, journal, HistoryScope(accounts=('b',)),
        ObservationStore(), '2024-01-01', '2024-02-01', 'EUR')
    assert not errors and len(updated.observations) == 2
    assert calls == ['GBP', 'USD']


def test_accepted_futures_archive_marks_correct_values_without_cash_events(tmp_path,monkeypatch):
    from portfolio_app.ledger.account_journal import save_journal,load_journal
    from portfolio_app.derivatives.derivative_types import PriceObservation
    from portfolio_app.derivatives.settlement_archive import SettlementArchive
    from portfolio_app.performance.personal_performance import calculate_history
    from test_account_journal import invented,event,trade
    journal=replace(invented(),events=(event('opening','cash_open',account_id='broker',currency='EUR',amount=1000),
        trade('buy',1,100),event('settled','settlement',date='2026-01-06',position_id='future',price=110)))
    (tmp_path/'holdings.csv').write_text('id,name,ticker,shares\ninvented,Invented,,0\n')
    save_journal(tmp_path,journal,None)
    scope=HistoryScope(accounts=('broker',));contract=journal.contracts[0]
    archive=SettlementArchive(tmp_path)
    for stamp,price in [('2026-01-05',100),('2026-01-06',110),('2026-01-07',112)]:
        archive.record(contract,PriceObservation(contract.id,stamp,D(price),source='Invented archive'))
    import portfolio_app.performance.personal_market as market
    monkeypatch.setattr(market,'fetch_security_prices',lambda *a: (_ for _ in ()).throw(AssertionError('No security download needed')))
    store,errors=download_scope_observations(tmp_path,journal,scope,ObservationStore(),'2026-01-05','2026-01-07','EUR')
    result=calculate_history(journal,scope,store,'2026-01-05','2026-01-07')
    assert not errors and result.opening_value==1000 and result.ending_value==1120
    assert result.money_weighted is not None and not result.flow_reasons
    assert result.gain == 120 and result.time_weighted == pytest.approx(.12)
    # The original 100 of settled gain already resides in cash, plus 20 unsettled.
    archive.record(contract,PriceObservation(contract.id,'2026-01-07',D(113),source='Invented correction'))
    pending,_=download_scope_observations(tmp_path,journal,scope,store,'2026-01-05','2026-01-07','EUR')
    assert pending==store
    archive.accept_latest(contract,'2026-01-07',D(113))
    corrected,_=download_scope_observations(tmp_path,journal,scope,store,'2026-01-05','2026-01-07','EUR')
    assert calculate_history(journal,scope,corrected,'2026-01-05','2026-01-07').ending_value==1130
    assert len(corrected.observations)==len(store.observations)+1
    assert not corrected.reviews and load_journal(tmp_path)[0]==journal


def test_multi_source_refresh_discards_failed_source_and_validates_once(tmp_path, monkeypatch):
    import portfolio_app.performance.personal_market as market
    (tmp_path/'holdings.csv').write_text('id,name,ticker,shares\na,First,FAKE-A,1\nb,Second,FAKE-B,1\nc,Third,FAKE-C,1\n')
    scope = HistoryScope(('position-0', 'position-1', 'position-2'))
    original = Observation('old', 'price', 'position-0', '2024-01-01', 7, 'EUR', source='Invented feed')
    store = ObservationStore((original,))
    corrected = replace(original, id='first', amount=D(9))
    discarded = replace(original, id='shared-id', subject='position-1', currency='USD')
    conflict = replace(discarded, id='first', date='2024-01-02')
    accepted = replace(discarded, subject='position-2', currency='GBP')
    groups = {'FAKE-A': (corrected,), 'FAKE-B': (discarded, conflict), 'FAKE-C': (accepted,)}
    rates = []
    def fx(source, target, start, end):
        rates.append(source)
        return (Observation('rate', 'fx', source+'/'+target, start, 1, source, target=target),)
    monkeypatch.setattr(market, 'fetch_security_prices', lambda ticker, *_: groups[ticker])
    monkeypatch.setattr(market, 'fetch_fx', fx)
    builds = []
    validate = ObservationStore.__post_init__
    def counted(snapshot):
        builds.append(len(snapshot.observations))
        validate(snapshot)
    monkeypatch.setattr(ObservationStore, '__post_init__', counted)
    updated, errors = download_scope_observations(tmp_path, Journal(), scope, store, '2024-01-01', '2024-01-02', 'EUR')
    assert errors == ['position-1: DataError; retry historical prices']
    assert rates == ['GBP'] and builds == [4]
    assert updated.observations[:3] == (original, replace(corrected, replaces='old'), accepted)
    assert store.observations == (original,)


def test_explicit_cross_key_corrections_validate_at_each_source(tmp_path, monkeypatch):
    import portfolio_app.performance.personal_market as market
    (tmp_path/'holdings.csv').write_text('id,name,ticker,shares\na,First,FAKE-A,1\nb,Second,FAKE-B,1\nc,Third,FAKE-C,1\n')
    scope = HistoryScope(('position-0', 'position-1', 'position-2'))
    original = Observation('original', 'price', 'position-2', '2024-01-01', 7, 'USD', source='Invented feed')
    moved = replace(original, id='moved', subject='position-0', currency='GBP', replaces=original.id)
    invalid = replace(moved, id='invalid', subject='position-1')
    restored = replace(original, id='restored', amount=D(8), currency='EUR')
    groups = {'FAKE-A': (moved,), 'FAKE-B': (invalid,), 'FAKE-C': (restored,)}
    monkeypatch.setattr(market, 'fetch_security_prices', lambda ticker, *_: groups[ticker])
    rate = Observation('rate', 'fx', 'GBP/EUR', '2024-01-01', 1, 'GBP', target='EUR')
    calls = []
    def fx(source, *_):
        calls.append(source)
        return (rate,)
    monkeypatch.setattr(market, 'fetch_fx', fx)
    updated, errors = download_scope_observations(tmp_path, Journal(), scope, ObservationStore((original,)),
                                                  '2024-01-01', '2024-01-02', 'EUR')
    assert errors == ['position-1: DataError; retry historical prices']
    assert calls == ['GBP']
    assert updated.observations == (original, moved, restored, rate)
    assert updated.active == (moved, restored, rate)


@pytest.mark.parametrize('conflict', [
    dict(source='Other feed', amount=D(8)), dict(listing='OTHER'), dict(calendar='OTHER'),
    dict(exchange_timezone='UTC'), dict(currency='GBP'),
])
def test_saved_price_conflict_rejects_the_whole_contradictory_download(tmp_path, monkeypatch, conflict):
    from portfolio_app.performance import personal_market
    from portfolio_app.performance.history_observations import save_observations

    (tmp_path/'holdings.csv').write_text('id,name,ticker,shares\na,First,FAKE-A,1\nb,Second,FAKE-B,1\n')
    original = Observation('old', 'price', 'position-0', '2024-01-02', 7, 'EUR', source='A feed',
                           listing='FAKE-A', calendar='XETR', exchange_timezone='Europe/Berlin')
    save_observations(tmp_path, ObservationStore((original,)), None)
    saved, revision = load_observations(tmp_path)
    extra = replace(original, id='extra', date='2024-01-03')
    invalid = replace(original, id='conflict', **conflict)
    accepted = replace(original, id='independent', subject='position-1', listing='FAKE-B')
    groups = {'FAKE-A': (extra, invalid), 'FAKE-B': (accepted,)}
    monkeypatch.setattr(personal_market, 'fetch_security_prices', lambda ticker, *_: groups[ticker])
    scope = HistoryScope(('position-0', 'position-1'))
    merged, errors = download_scope_observations(tmp_path, Journal(), scope, saved,
                                                '2024-01-02', '2024-01-03', 'EUR')
    assert errors == ['position-0: DataError; retry historical prices']
    assert merged.observations == (original, accepted)
    assert load_observations(tmp_path) == (saved, revision)


def test_confirmed_conversion_is_protected_but_same_publisher_can_correct_it():
    from portfolio_app.performance.personal_market import merge_download
    from portfolio_app.portfolio.holdings import DataError
    original = Observation('old', 'fx', 'USD/EUR', '2024-01-02', D('0.8'), 'USD', target='EUR', source='Feed')
    saved = ObservationStore((original,))
    assert merge_download(saved, (replace(original, id='agree', source='Other'),)) is saved
    revised = replace(original, id='new', amount=D('0.81'))
    with pytest.raises(DataError, match='conflicts'):
        merge_download(saved, (replace(revised, source='Other'),))
    assert merge_download(saved, (revised,)).active == (replace(revised, replaces='old'),)


def test_manual_price_still_wins_when_automatic_quote_changes_denomination():
    from portfolio_app.performance.personal_market import merge_download
    prior = Observation('manual', 'price', 'position-0', '2024-01-02', 7, 'EUR', source='manual: bulletin')
    saved = ObservationStore((prior,))
    assert merge_download(saved, (replace(prior, id='new', source='Other', currency='USD'),)) is saved


def test_one_forced_pass_publishes_one_listing_value_with_independent_position_evidence(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import pandas as pd
    from portfolio_app.market import service
    from portfolio_app.market.contracts import DailyBars
    from portfolio_app.market.market_data import Refreshable

    calls = []

    def data(request):
        calls.append(request)
        frame = pd.DataFrame({'Close': [100. * len(calls)], 'Stock Splits': [0.]},
                             index=pd.to_datetime(['2024-01-03']))
        return DailyBars(frame, 'EUR', zone='UTC', instrument=request.instrument, basis=request.basis)

    market = service.Market(adapters={'yahoo': SimpleNamespace(daily=data)})
    monkeypatch.setattr(service, 'market_for', lambda directory: market)
    (tmp_path/'holdings.csv').write_text('id,name,ticker,shares\na,First,SYN,1\nb,Second,SYN,1\n')
    scope = HistoryScope(('position-0', 'position-1'))

    def download(force):
        assert force
        return download_scope_observations(tmp_path, Journal(), scope, ObservationStore(),
                                           '2024-01-02', '2024-01-03', 'EUR')

    for i in [1, 2]:
        store, errors = Refreshable(download, True)()
        assert not errors
        assert {o.subject for o in store.active} == set(scope.positions)
        assert len({o.id for o in store.active}) == 2
        assert {o.amount for o in store.active} == {D(100 * i)}
        assert len(calls) == i
