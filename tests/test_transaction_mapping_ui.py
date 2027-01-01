"""Currency suggestions use public listings and explicitly invented holdings."""
import pytest
from streamlit.testing.v1 import AppTest

from portfolio_app.market.instruments import Instrument


def listing_key(app, asset):
    popup = next(x for x in app.get('popover') if x.proto.popover.help == 'Price listing · '+asset)
    return popup.proto.popover.id.split('-', 2)[2].removesuffix('_picker')


def listing_value(app, asset):
    return app.session_state[listing_key(app, asset)]


def set_listing(app, asset, ticker):
    # AppTest doesn't expose popover/component clicks; browser tests cover those.
    app.session_state[listing_key(app, asset)] = ticker
    return app.run()


def mapping_app(directory, currency):
    from pathlib import Path
    from portfolio_app.ledger.account_journal import Journal
    from portfolio_app.portfolio.positions import read_snapshot
    from portfolio_app.ingestion.transaction_csv import read_csv
    from portfolio_app.interface.views.ingestion.transaction_mapping_ui import render_mapping
    root = Path(directory)
    rows = read_csv('reference,date,type,asset,quantity,amount,currency\n'
                    'invented-a,2024-01-01,buy,ADA,1,10,EUR\n'
                    'invented-b,2024-01-01,buy,LTC,1,20,EUR\n')
    render_mapping(root, read_snapshot(root/'holdings.csv'), Journal(), rows,
                   'invented-import', currency=currency)


@pytest.mark.parametrize('currency', ['EUR', 'GBP'])
@pytest.mark.parametrize('available', [True, False])
def test_mixed_portfolio_fetches_preferred_currency_and_keeps_manual_choice(tmp_path, monkeypatch, currency, available):
    import portfolio_app.interface.views.ingestion.transaction_mapping_ui as ui
    (tmp_path/'holdings.csv').write_text(
        'id,name,ticker,instrument_type,shares\n'
        'invented-stock,Invented Company,INVENTED,equity,1\n'
        'invented-crypto,Invented Bitcoin holding,BTC-USD,crypto,1\n')
    queries = []
    def fetch(query, cache_dir, demo):
        queries.append(query)
        asset = query.split('-')[0]
        if '-' not in query:
            return [Instrument(asset+'-USD', asset+' USD', kind='CRYPTOCURRENCY')], ''
        return ([Instrument(query, asset+' '+currency, kind='CRYPTOCURRENCY')] if available else []), ''
    monkeypatch.setattr(ui, '_fetch', fetch)
    app = AppTest.from_function(mapping_app, args=(str(tmp_path), currency)).run()
    assert not app.exception
    assert sorted(queries) == sorted(['ADA', 'LTC', 'ADA-'+currency, 'LTC-'+currency])
    assert listing_value(app, 'ADA') == 'ADA-'+(currency if available else 'USD')
    set_listing(app, 'ADA', 'ADA-USD')
    assert not app.exception
    assert listing_value(app, 'ADA') == 'ADA-USD'
    assert len(queries) == 4  # Rerenders reuse both stages of the lookup.


def test_preferred_currency_does_not_resolve_ambiguous_assets_or_replace_existing_listing(tmp_path, monkeypatch):
    import portfolio_app.interface.views.ingestion.transaction_mapping_ui as ui
    (tmp_path/'holdings.csv').write_text(
        'id,name,ticker,instrument_type,shares\n'
        'invented-stock,Invented Company,INVENTED,equity,1\n'
        'invented-crypto,Invented Litecoin holding,LTC-USD,crypto,1\n')
    queries = []
    def fetch(query, cache_dir, demo):
        queries.append(query)
        if query == 'ADA':
            return [Instrument('ADA', 'Invented company'),
                    Instrument('ADA-USD', 'Cardano USD', kind='CRYPTOCURRENCY')], ''
        return [Instrument('ADA-EUR', 'Cardano EUR', kind='CRYPTOCURRENCY')], ''
    monkeypatch.setattr(ui, '_fetch', fetch)
    app = AppTest.from_function(mapping_app, args=(str(tmp_path), 'EUR')).run()
    assert not app.exception
    assert sorted(queries) == ['ADA', 'ADA-EUR']
    assert listing_value(app, 'ADA') == ''
    assert listing_value(app, 'LTC') == 'LTC-USD'


def test_existing_preferred_pair_and_unrelated_crypto_results_need_no_extra_lookup(tmp_path, monkeypatch):
    import portfolio_app.interface.views.ingestion.transaction_mapping_ui as ui
    (tmp_path/'holdings.csv').write_text(
        'id,name,ticker,instrument_type,shares\n'
        'invented-stock,Invented Company,INVENTED,equity,1\n')
    queries = []
    def fetch(query, cache_dir, demo):
        queries.append(query)
        if query == 'ADA':
            return [Instrument('ADA-EUR', 'Cardano EUR', kind='CRYPTOCURRENCY')], ''
        return [Instrument('UNRELATED-USD', 'Invented unrelated token', kind='CRYPTOCURRENCY')], ''
    monkeypatch.setattr(ui, '_fetch', fetch)
    app = AppTest.from_function(mapping_app, args=(str(tmp_path), 'EUR')).run()
    assert not app.exception
    assert sorted(queries) == ['ADA', 'LTC']
    assert listing_value(app, 'ADA') == 'ADA-EUR'
    assert listing_value(app, 'LTC') == ''


def test_new_holding_name_survives_switch_in_same_update(tmp_path, monkeypatch):
    from portfolio_app.interface.views.ingestion import transaction_mapping_ui

    (tmp_path/'holdings.csv').write_text('id,name,ticker,instrument_type,shares\n'
                                        'invented-position,Invented holding,LTC-EUR,crypto,1\n')
    monkeypatch.setattr(transaction_mapping_ui, '_fetch', lambda *args: ([], ''))
    app = AppTest.from_function(mapping_app, args=(str(tmp_path), 'EUR')).run()
    holding = next(widget for widget in app.radio if widget.label == 'Holding · LTC')
    original = holding.value
    assert original
    holding_key = holding.key
    holding.set_value('').run()
    name = next(widget for widget in app.text_input if widget.label == 'Name · LTC')
    name_key = name.key
    name.set_value('Invented separate holding')
    app.radio(key=holding_key).set_value(original).run()
    assert not any(widget.key == name_key for widget in app.text_input)
    app.radio(key=holding_key).set_value('').run()
    assert not app.exception
    assert app.text_input(key=name_key).value == 'Invented separate holding'


def scoped_mapping_app(directory, assets):
    from pathlib import Path
    import streamlit as st
    from portfolio_app.ingestion.transaction_csv import read_csv
    from portfolio_app.interface.views.ingestion.transaction_mapping_ui import render_mapping
    from portfolio_app.ledger.account_journal import Journal
    from portfolio_app.portfolio.positions import read_snapshot
    from portfolio_app.interface.shared.import_state import clear_transaction_draft

    if st.session_state.pop('discard', False):
        clear_transaction_draft()
        return

    root = Path(st.session_state.get('workspace', directory))
    rows = read_csv('reference,date,type,asset,quantity,amount,currency\n' + ''.join(
        f'invented-{i},2024-01-01,buy,{asset},1,10,EUR\n' for i, asset in enumerate(assets)))
    mapping, additions, _ = render_mapping(root, read_snapshot(root/'holdings.csv'), Journal(), rows,
                                          st.session_state.get('token', 'first'), demo=st.session_state.get('demo', False))
    st.session_state.result = mapping, additions


def test_unstructured_csv_assets_stay_local_even_in_a_crypto_portfolio(tmp_path, monkeypatch):
    from portfolio_app.interface.views.ingestion import transaction_mapping_ui as ui

    (tmp_path/'holdings.csv').write_text('id,name,ticker,instrument_type,shares\n'
                                        'invented-position,Invented holding,LTC-EUR,crypto,1\n')
    private = ['Invented family account', 'Alice', 'wallet', '123456', 'synthetic@example.invalid',
               '0x' + 'a' * 40, 'bc1q' + 'x' * 38, 'US67066G1041', 'NOTE-42', 'AAA.HOME']
    public = ['ADA', 'BTC-USD', 'NVDA', 'BRK-B', 'EXS1.DE', 'VOD.L', '0700.HK', 'US67066G1040']
    queries = []
    def fetch(query, *_):
        queries.append(query)
        return [], ''
    monkeypatch.setattr(ui, '_fetch', fetch)
    app = AppTest.from_function(scoped_mapping_app, args=(str(tmp_path), private + public)).run()
    assert not app.exception
    assert sorted(queries) == sorted(public + ['ADA-EUR', 'NVDA-EUR'])
    assert all(listing_value(app, asset) == '' for asset in private)


def test_opening_private_picker_sends_nothing_until_explicit_query(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from portfolio_app.interface.shared import listing_picker as picker

    state = {'import_tx_chosen_listings': {}}
    popup = nullcontext()
    popup.open = True
    monkeypatch.setattr(picker, 'st', SimpleNamespace(session_state=state,
                        popover=lambda *a, **kw: popup, container=lambda **kw: nullcontext()))
    monkeypatch.setattr(picker, 'render_search_box', lambda *a, **kw: None)
    queries = []
    def search(terms, *_):
        queries.extend(terms)
        return {term: ([], '') for term in terms}
    def render():
        return picker.render_listing_picker('Private CSV label', {}, '', key='test', directory=tmp_path,
                    currency='EUR', demo=False, searches=search, allow_clear=True, automatic_query='')

    assert render() == '' and queries == []
    state['test_search'] = {'query': 'An explicit fund name'}
    assert render() == '' and queries == ['an explicit fund name']
    state['test_search'] = {'query': ''}
    assert render() == '' and queries == ['an explicit fund name']


def test_retry_discard_only_the_current_lookup_and_its_preferred_pair(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import Mock
    from portfolio_app.interface.shared import listing_picker as picker
    from portfolio_app.interface.views.ingestion import transaction_mapping_ui as ui

    cache = {}
    state = {'import_tx_chosen_listings': {}, 'import_tx_listing_cache': cache}
    popup = nullcontext()
    popup.open = True
    screen = SimpleNamespace(session_state=state, popover=lambda *a, **kw: popup,
                             container=lambda **kw: nullcontext(), button=lambda *a, **kw: True, rerun=Mock())
    monkeypatch.setattr(picker, 'st', screen)
    monkeypatch.setattr(ui, 'st', screen)
    monkeypatch.setattr(picker, 'render_search_box', lambda *a, **kw: None)
    def fetch(term, *_):
        if term == 'ADA':
            return [Instrument('ADA-USD', 'Invented USD', kind='CRYPTOCURRENCY')], ''
        return [], 'Unavailable' if term == 'ADA-EUR' else ''
    monkeypatch.setattr(ui, '_fetch', fetch)
    ui.searches(['OTHER'], tmp_path, False)
    picker.render_listing_picker('ADA', {}, '', key='test', directory=tmp_path, currency='EUR', demo=False,
                                 searches=ui.searches, allow_clear=True, automatic_query='ADA')
    screen.rerun.assert_called_once()
    assert set(cache) == {('OTHER', False)}


@pytest.mark.parametrize('change', ['workspace', 'token', 'demo'])
def test_manual_listing_and_search_memo_belong_to_one_import(tmp_path, monkeypatch, change):
    from portfolio_app.interface.views.ingestion import transaction_mapping_ui as ui

    queries = []
    def fetch(query, *_):
        queries.append(query)
        return [Instrument('XYZ', 'Invented security')], ''
    monkeypatch.setattr(ui, '_fetch', fetch)
    app = AppTest.from_function(scoped_mapping_app, args=(str(tmp_path), ['XYZ'])).run()
    assert not app.exception
    chosen = Instrument('OTHER', 'Manual', kind='ETF', isin='SYNTHETIC001', currency='USD')
    app.session_state['import_tx_chosen_listings'][listing_key(app, 'XYZ')]['OTHER'] = chosen
    set_listing(app, 'XYZ', 'OTHER')
    assert listing_value(app, 'XYZ') == 'OTHER' and queries == ['XYZ']
    manual = app.session_state.result
    assert manual[1][0]['ticker'] == 'OTHER' and manual[1][0]['isin'] == chosen.isin
    app.session_state[change] = {'workspace': str(tmp_path/'other'), 'token': 'second', 'demo': True}[change]
    app.run()
    assert not app.exception
    assert listing_value(app, 'XYZ') == 'XYZ'
    assert 'OTHER' not in app.session_state['import_tx_chosen_listings'][listing_key(app, 'XYZ')]
    assert queries == ['XYZ', 'XYZ']
    # Even the same symbol in a different draft cannot supply the source
    # details for an already reviewed selection.
    app.session_state['import_tx_chosen_listings'][listing_key(app, 'XYZ')]['OTHER'] = Instrument('OTHER', 'Another listing')
    set_listing(app, 'XYZ', 'OTHER')
    del app.session_state[change]
    app.run()
    assert not app.exception and listing_value(app, 'XYZ') == 'OTHER'
    assert app.session_state.result == manual
    assert app.session_state['import_tx_chosen_listings'][listing_key(app, 'XYZ')]['OTHER'] == chosen
    assert queries == ['XYZ'] * 3
    app.session_state.discard = True
    app.run()
    assert not app.exception and 'import_tx_chosen_listings' not in app.session_state
    assert not any(key.startswith('import_tx_') for key in app.session_state['import_controls'])


def test_missing_listing_identity_cannot_silently_create_an_unlisted_position(tmp_path, monkeypatch):
    from portfolio_app.interface.views.ingestion import transaction_mapping_ui as ui

    monkeypatch.setattr(ui, '_fetch', lambda *_: ([Instrument('XYZ', 'Invented')], ''))
    app = AppTest.from_function(scoped_mapping_app, args=(str(tmp_path), ['XYZ'])).run()
    set_listing(app, 'XYZ', 'UNKNOWN')
    assert not app.exception
    assert app.session_state.result == ({}, [])
    assert any('Choose the price listing again' in warning.value for warning in app.warning)
    set_listing(app, 'XYZ', '')
    assert not app.exception and not app.warning
    mapping, additions = app.session_state.result
    assert mapping and len(additions) == 1 and not additions[0]['ticker']


def test_listing_memo_bounds_size_and_age_without_renewing_errors(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from portfolio_app.interface.views.ingestion import transaction_mapping_ui as ui

    cache, clock, queries = {}, [0.], []
    monkeypatch.setattr(ui, 'st', SimpleNamespace(session_state={'import_tx_listing_cache': cache}))
    monkeypatch.setattr(ui, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(ui, '_MAX_SEARCHES', 2)
    def fetch(query, *_):
        queries.append(query)
        return [], 'Unavailable' if query == 'ERROR' else ''
    monkeypatch.setattr(ui, '_fetch', fetch)
    for now in (0, 14, 15, 119, 120):
        clock[0] = now
        ui.searches(['ERROR', 'OK'], tmp_path, False)
    assert queries.count('OK') == 2 and queries.count('ERROR') == 3
    terms = ['AAA', 'BBB', 'CCC']
    assert set(ui.searches(terms, tmp_path, False)) == set(terms)
    assert len(cache) == 2


def test_csv_asset_label_is_never_an_external_image(tmp_path):
    asset = '![Invented](https://example.invalid/invented)'
    (tmp_path/'holdings.csv').write_text('id,name,ticker,instrument_type,shares\n'
                                        'invented-position,Invented holding,LTC-EUR,crypto,1\n')
    app = AppTest.from_function(scoped_mapping_app, args=(str(tmp_path), [asset])).run()
    assert not app.exception
    assert any(r'\!\[Invented\]' in label.value for label in app.markdown)
    assert all(asset not in label.value for label in app.markdown)

@pytest.mark.parametrize('extended', [False, True])
def test_same_named_destinations_select_the_exact_position(tmp_path, monkeypatch, extended):
    from portfolio_app.interface.views.ingestion import transaction_mapping_ui as ui

    extra = ('third,third,Fund · Desk · XYZ,QRS,equity,1,\n'
             'fourth,fourth,Choose a holding,DEF,equity,1,\n'
             'last,last,New position,GHI,equity,1,\n') if extended else ''
    (tmp_path/'holdings.csv').write_text(
        'position_key,id,name,ticker,instrument_type,shares,account\n'
        'first,first,Fund,XYZ,equity,1,Desk\n'
        'second,second,Fund,ABC,equity,1,Desk\n' + extra, encoding='utf-8')
    monkeypatch.setattr(ui, '_fetch', lambda *_: pytest.fail('A local match needs no public lookup'))
    app = AppTest.from_function(scoped_mapping_app, args=(str(tmp_path), ['Fund'])).run()
    assert not app.exception and app.session_state.result == ({}, [])
    choice = next(w for w in [*app.selectbox, *app.radio] if w.label == 'Holding · Fund')
    assert len(choice.options) == len(set(choice.options))
    assert 'Fund · Desk · ABC' in choice.options
    if extended:
        assert 'Choose a holding (System option)' in choice.options
        assert 'New position (System option)' in choice.options
    for target, ticker in [('first', 'XYZ'), ('second', 'ABC')]:
        choice = next(w for w in [*app.selectbox, *app.radio] if w.label == 'Holding · Fund')
        choice.set_value(target).run()
        assert not app.exception and listing_value(app, 'Fund') == ticker
        mapped, additions = app.session_state.result
        assert list(mapped.values()) == [target] and not additions


def test_new_destination_does_not_inherit_the_price_of_a_position_named_new(tmp_path, monkeypatch):
    from portfolio_app.interface.views.ingestion import transaction_mapping_ui as ui

    (tmp_path/'holdings.csv').write_text(
        'position_key,id,name,ticker,instrument_type,shares,account\n'
        'new,invented,Fund,XYZ,equity,1,Desk\n')
    monkeypatch.setattr(ui, '_fetch', lambda *_: pytest.fail('A local match needs no public lookup'))
    app = AppTest.from_function(scoped_mapping_app, args=(str(tmp_path), ['Fund'])).run()
    assert not app.exception and listing_value(app, 'Fund') == 'XYZ'
    choice = next(w for w in [*app.selectbox, *app.radio] if w.label == 'Holding · Fund')
    choice.set_value('').run()
    assert not app.exception
    assert listing_value(app, 'Fund') == ''
    assert app.session_state.result[1][0]['ticker'] == ''

def test_removed_destination_requires_a_fresh_choice_without_changing_import(tmp_path, monkeypatch):
    from portfolio_app.interface.views.ingestion import transaction_mapping_ui as ui

    path = tmp_path/'holdings.csv'
    head = 'position_key,id,name,ticker,instrument_type,shares,account\n'
    replacement = 'second,second,Fund,ABC,equity,1,Desk\n'
    path.write_text(head + 'first,first,Fund,XYZ,equity,1,Desk\n' + replacement)
    monkeypatch.setattr(ui, '_fetch', lambda *_: pytest.fail('A local match needs no public lookup'))
    app = AppTest.from_function(scoped_mapping_app, args=(str(tmp_path), ['Fund'])).run()
    choice = next(w for w in app.radio if w.label == 'Holding · Fund')
    choice.set_value('first').run()
    assert listing_value(app, 'Fund') == 'XYZ'
    path.write_text(head + replacement)
    app.run()
    assert not app.exception and app.session_state.result == ({}, [])
    choice = next(w for w in app.radio if w.label == 'Holding · Fund')
    assert choice.value is None
    choice.set_value('second').run()
    assert not app.exception and listing_value(app, 'Fund') == 'ABC'


@pytest.mark.parametrize('previous', ['NEW', 'OLD'])
@pytest.mark.parametrize('lookup', ['new', 'US0378331005', 'automatic'])
def test_conflicting_enrichment_blocks_only_the_disputed_import_listing(monkeypatch, tmp_path, previous, lookup):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from portfolio_app.interface.shared import listing_picker as picker
    from portfolio_app.market.acquisition import Failure, Unavailable

    query = '' if lookup == 'automatic' else lookup
    state = {'import_tx_chosen_listings': {}, 'test_picker': True, 'test_search': {'query': query}}
    popup = nullcontext()
    popup.open = True
    messages = []
    screen = SimpleNamespace(session_state=state, popover=lambda *a, **kw: popup,
                             container=lambda **kw: nullcontext(), button=lambda *a, **kw: False)
    monkeypatch.setattr(picker, 'st', screen)
    def control(query, groups, message, *_args, on_selected_change, **kwargs):
        messages.append(message)
        if len(messages) == 1:
            state['test_search']['selected'] = {'query': query, 'ticker': 'NEW',
                                                'receipt': groups[0]['listings'][0]['receipt']}
            on_selected_change()
    monkeypatch.setattr(picker, 'render_search_box', control)
    def conflict(*_):
        if lookup != 'new':
            return Instrument('NEW', 'Synthetic', isin='DE0005933931')
        raise Unavailable(Failure.CONFLICT)
    monkeypatch.setattr(picker.InstrumentSearch, 'details', conflict)
    found = [Instrument('NEW', 'Synthetic')]
    for _ in range(2):
        result = picker.render_listing_picker('Private CSV label', {}, previous, key='test', directory=tmp_path,
                    currency='EUR', demo=False, searches=lambda terms, *_: {k: (found, '') for k in terms},
                    allow_clear=True, automatic_query='US0378331005' if lookup == 'automatic' else '')
        assert result == (None if previous == 'NEW' else 'OLD')
    assert 'conflict' in messages[-1].lower()
    assert state['import_controls']['test'] == previous and not state['import_tx_chosen_listings']


@pytest.mark.parametrize('change', ['identifier', 'unit', 'name', 'reopen', 'late', 'closed', 'old-clear', 'unchanged', 'clear'])
def test_import_picker_accepts_only_the_rendered_choice_from_this_opening(tmp_path, monkeypatch, change):
    from contextlib import nullcontext
    from dataclasses import replace
    from types import SimpleNamespace
    from portfolio_app.interface.shared import listing_picker as picker

    popup = nullcontext()
    popup.open = True
    state = {'import_tx_chosen_listings': {}, 'test_picker': True,
             'test_search_generation': 'first', 'test_search': {'query': 'new'}}
    screen = SimpleNamespace(session_state=state, popover=lambda *a, **kw: popup,
                             container=lambda **kw: nullcontext(), button=lambda *a, **kw: False)
    monkeypatch.setattr(picker, 'st', screen)
    details = []
    def enrich(_, item):
        details.append(item)
        return item
    monkeypatch.setattr(picker.InstrumentSearch, 'details', enrich)
    rendered = []
    def control(query, groups, message, *_args, on_selected_change, **kwargs):
        row = groups[0]['listings'][0]
        rendered.append((row.get('receipt'), on_selected_change))
    monkeypatch.setattr(picker, 'render_search_box', control)
    first = Instrument('NEW', 'Synthetic', 'Venue', 'ETF', 'DE0005933931', 'GBP')
    def render(item):
        picker.render_listing_picker('Private CSV label', {}, 'OLD', key='test', directory=tmp_path,
            currency='EUR', demo=False, searches=lambda terms, *_: {k: ([item], '') for k in terms},
            allow_clear=True, automatic_query='')
    render(first)
    if change in ('reopen', 'old-clear'):
        state['test_search_generation'] = 'another opening'
    edits = {'identifier': dict(isin='US0378331005'), 'unit': dict(currency='GBp'), 'name': dict(name='Other')}
    render(replace(first, **edits.get(change, {})))
    if change == 'closed':
        state['test_picker'] = False
    if change == 'late':
        state['test_search_generation'] = 'renewed after rendering'
    clear = change.endswith('clear')
    state['test_search']['selected'] = dict(query='new', ticker='' if clear else 'NEW',
                                            receipt='first' if clear else rendered[0][0])
    rendered[-1][1]()
    assert state['import_controls']['test'] == {'unchanged': 'NEW', 'clear': ''}.get(change, 'OLD')
    assert details == ([first] if change == 'unchanged' else [])
    if not details:
        assert not state['import_tx_chosen_listings']


@pytest.mark.parametrize('bad', [
    {'isin': 'DE0005933931'}, {'currency': 'GBp'}, {'kind': 'ETF'}, {'exchange': 'Other'},
    'rejected', 'otherwise valid', 'all conflict',
])
def test_refreshed_identity_dispute_blocks_an_automatic_mapping_until_reviewed(tmp_path, monkeypatch, bad):
    from dataclasses import replace
    import portfolio_app.interface.views.ingestion.transaction_mapping_ui as ui
    from portfolio_app.market.acquisition import Failure, Unavailable
    from portfolio_app.market.instruments import InstrumentSearch, normalize_results

    first = Instrument('SYN', 'Synthetic', 'Venue', 'EQUITY', 'US0378331005', 'GBP')
    answer = [first]
    def search(*args):
        if answer == 'all conflict':
            raise Unavailable(Failure.CONFLICT)
        return answer
    directory = InstrumentSearch(tmp_path)
    monkeypatch.setattr(directory.market, 'search', search)
    monkeypatch.setattr(ui, 'InstrumentSearch', lambda *args: directory)
    app = AppTest.from_function(scoped_mapping_app, args=(str(tmp_path), ['SYN'])).run()
    assert not app.exception
    assert listing_value(app, 'SYN') == 'SYN'
    assert app.session_state.result[1][0]['isin'] == first.isin
    if isinstance(bad, dict):
        answer = [replace(first, **bad)]
    elif bad == 'all conflict':
        answer = bad
    else:
        answer = normalize_results([dict(symbol='SYN', quoteType='EQUITY', currency=x)
                                    for x in ('GBP', 'GBp')] + [dict(symbol='ALT', quoteType='EQUITY')])
        if bad == 'otherwise valid':
            answer = [replace(first, currency='GBP', isin='')]
    app.session_state['import_tx_listing_cache'].clear()
    app.run()
    assert not app.exception
    if bad == 'otherwise valid':
        assert app.session_state.result[1][0]['isin'] == first.isin
        return
    assert app.session_state.result == ({}, [])
    assert any('Choose the price listing again' in warning.value for warning in app.warning)
    # Expiry or a missing provider does not clear a previous conflict.
    answer = []
    app.session_state['import_tx_listing_cache'].clear()
    app.run()
    assert not app.exception and app.session_state.result == ({}, [])
    set_listing(app, 'SYN', '')
    assert not app.exception and app.session_state.result[1][0]['ticker'] == ''

@pytest.mark.parametrize('mixed', [False, True])
@pytest.mark.parametrize('selected', ['NVDA', 'OTHER'])
def test_reselected_listing_keeps_the_scope_of_a_refreshed_dispute(tmp_path, monkeypatch, mixed, selected):
    from types import SimpleNamespace
    from portfolio_app.interface.views.ingestion import transaction_mapping_ui as ui
    from portfolio_app.market.instruments import InstrumentSearch

    replies = [dict(symbol='NVDA', quoteType='EQUITY', currency='USD', isin='US67066G1040')]
    calls = []
    def search(query, **_):
        calls.append(query)
        return SimpleNamespace(quotes=replies)
    monkeypatch.setattr('yfinance.Search', search)
    directory = InstrumentSearch(tmp_path/'initial')
    monkeypatch.setattr(ui, 'InstrumentSearch', lambda *args: directory)
    app = AppTest.from_function(scoped_mapping_app, args=(str(tmp_path), ['NVDA'])).run()
    assert not app.exception and listing_value(app, 'NVDA') == 'NVDA'
    key = listing_key(app, 'NVDA')
    # Model the completed picker callback, including deliberate reselection.
    assert app.session_state['import_controls'].pop(key + '_suggested') == 'NVDA'
    if selected == 'OTHER':
        app.session_state['import_tx_chosen_listings'][key][selected] = Instrument('OTHER', 'Manual')
    set_listing(app, 'NVDA', selected)
    assert app.session_state.result[1][0]['ticker'] == selected
    replies[0] = dict(replies[0], isin='US0378331005')
    if mixed:
        replies.append(dict(symbol='ALT', quoteType='EQUITY'))
    directory = InstrumentSearch(tmp_path/'refreshed')
    for _ in range(2):
        app.session_state['import_tx_listing_cache'].clear()
        app.run()
        assert not app.exception
        if selected == 'OTHER':
            assert app.session_state.result[1][0]['ticker'] == selected
        else:
            assert app.session_state.result == ({}, [])
            assert any('Choose the price listing again' in warning.value for warning in app.warning)
    assert calls == ['NVDA', 'NVDA']


def test_a_failed_automatic_lookup_cannot_dispute_an_unrelated_explicit_listing(tmp_path, monkeypatch):
    from portfolio_app.interface.views.ingestion import transaction_mapping_ui as ui
    from portfolio_app.market.acquisition import Failure, Unavailable
    from portfolio_app.market.instruments import InstrumentSearch

    answered = True
    def search(*args):
        if answered:
            return [Instrument('SYN', 'Synthetic')]
        raise Unavailable(Failure.CONFLICT)
    directory = InstrumentSearch(tmp_path)
    monkeypatch.setattr(directory.market, 'search', search)
    monkeypatch.setattr(ui, 'InstrumentSearch', lambda *args: directory)
    app = AppTest.from_function(scoped_mapping_app, args=(str(tmp_path), ['SYN'])).run()
    key = listing_key(app, 'SYN')
    chosen = Instrument('OTHER', 'Manual', kind='ETF', isin='DE0005933931', currency='USD')
    app.session_state['import_tx_chosen_listings'][key]['OTHER'] = chosen
    set_listing(app, 'SYN', 'OTHER')
    assert app.session_state.result[1][0]['ticker'] == 'OTHER'
    answered = False
    app.session_state['import_tx_listing_cache'].clear()
    app.run()
    assert not app.exception
    assert app.session_state.result[1][0]['ticker'] == 'OTHER'
