"""Synthetic orders through the standard Add position dialog."""

from decimal import Decimal

import pytest

from portfolio_app.ledger.account_journal import load_journal, replay
from portfolio_app.market.instruments import Instrument
from test_accounts_ui import launch_actual
from test_actual_portfolio import invented
from test_ui import activate, by_label


@pytest.fixture(autouse=True)
def synthetic_option_fx(monkeypatch):
    from portfolio_app.market.fx import DatedRate, HistoricalFX

    monkeypatch.setattr(HistoricalFX, 'cached', lambda self, source, target, day: (DatedRate(.90, day, 'Synthetic'), False))


def click(app, label):
    by_label(app.button, label).click().run()
    assert not app.exception


def preview_template(app, name):
    app.session_state.position_edit_option_templates = True
    app.run()
    assert not app.exception
    by_label(app.get('button_group'), 'Leg template').set_value(name).run()


def apply_template(app, name):
    preview_template(app, name)
    click(app, 'Replace legs')


def entry(root, *, shortcut=False):
    invented(root)
    app = launch_actual(root)
    activate(app, 'Positions')
    if shortcut:
        click(app, 'Option strategies')
        click(app, 'Add option')
    else:
        click(app, 'Add position')
        by_label(app.get('button_group'), 'Position type').set_value('Option').run()
    assert not app.exception
    assert app.session_state.position_edit_dialog
    assert by_label(app.get('button_group'), 'Position type').value == 'Option'
    assert not any(w.label in ('Broker', 'Strategy name (optional)') for w in [*app.text_input, *app.selectbox])
    return app


def test_spread_popup_back_review_and_save(tmp_path):
    app = entry(tmp_path)
    by_label(app.get('button_group'), 'Contract entry').set_value('manual').run()
    apply_template(app, 'spread')
    by_label(app.text_input, 'Listing ticker').set_value('SYN')
    by_label(app.number_input, 'Strike 1').set_value(100.0)
    by_label(app.number_input, 'Strike 2').set_value(110.0)
    assert by_label(app.selectbox, 'Side 2').value == 'Sell'
    assert by_label(app.number_input, 'Contracts 2').value == 1
    click(app, 'Continue to trade details')
    by_label(app.selectbox, 'Cash account').set_value('new').run()
    by_label(app.text_input, 'Account name').set_value('Test broker')
    by_label(app.number_input, 'Actual opening cash (USD)').set_value(2000.0)
    by_label(app.number_input, 'Premium per unit 1 (USD)').set_value(8.0)
    by_label(app.number_input, 'Premium per unit 2 (USD)').set_value(4.0)
    click(app, 'Review transaction')
    assert load_journal(tmp_path)[1] is None
    click(app, 'Edit trade')
    assert by_label(app.number_input, 'Premium per unit 2 (USD)').value == 4.0
    click(app, 'Edit contracts')
    assert by_label(app.number_input, 'Strike 2').value == 110.0
    click(app, 'Continue to trade details')
    by_label(app.number_input, 'Premium per unit 2 (USD)').set_value(3.0)
    click(app, 'Review transaction')
    click(app, 'Save transaction')
    assert not app.session_state.get('position_edit_dialog')
    journal, _ = load_journal(tmp_path)
    (strategy,) = journal.option_strategies
    assert not strategy.funding
    assert '100' in strategy.name and '110' in strategy.name
    assert replay(journal).cash[strategy.account_id, 'USD'] == Decimal('1500')
    assert by_label(app.selectbox, 'Strategy details').value == 'Analysis'


def test_shortcut_single_contract_and_cancel(tmp_path):
    app = entry(tmp_path, shortcut=True)
    by_label(app.get('button_group'), 'Contract entry').set_value('manual').run()
    by_label(app.text_input, 'Listing ticker').set_value('SYN')
    by_label(app.number_input, 'Strike 1').set_value(50.0)
    click(app, 'Continue to trade details')
    assert not any(w.label == 'Strategy name (optional)' for w in app.text_input)
    click(app, 'Cancel')
    assert not load_journal(tmp_path)[0].option_series
    assert not app.session_state.get('position_edit_dialog')


def test_trade_details_follow_contract_edits_and_keep_custom_name(tmp_path):
    app = entry(tmp_path)
    by_label(app.get('button_group'), 'Contract entry').set_value('manual').run()
    by_label(app.text_input, 'Listing ticker').set_value('SYN')
    by_label(app.number_input, 'Strike 1').set_value(50.0)
    click(app, 'Continue to trade details')
    assert not any(w.label == 'Broker' for w in app.selectbox)
    assert not any(w.label == 'Premium entry' for w in app.get('button_group'))
    assert '50' in by_label(app.text_input, 'Position name (optional)').value
    assert by_label(app.number_input, 'Fees').value == by_label(app.number_input, 'Taxes').value == 0
    assert by_label(app.metric, 'Net cash').value == '—'
    click(app, 'Edit contracts')
    by_label(app.number_input, 'Strike 1').set_value(75.0)
    click(app, 'Continue to trade details')
    assert '75' in by_label(app.text_input, 'Position name (optional)').value
    by_label(app.text_input, 'Position name (optional)').set_value('Custom entry')
    click(app, 'Edit contracts')
    by_label(app.number_input, 'Strike 1').set_value(80.0)
    click(app, 'Continue to trade details')
    assert by_label(app.text_input, 'Position name (optional)').value == 'Custom entry'


def test_new_trade_posts_cash_without_settlement_or_reference_fields(tmp_path):
    app = entry(tmp_path)
    by_label(app.get('button_group'), 'Contract entry').set_value('manual').run()
    by_label(app.text_input, 'Listing ticker').set_value('SYN')
    by_label(app.number_input, 'Strike 1').set_value(100.0)
    click(app, 'Continue to trade details')
    by_label(app.number_input, 'Premium per unit 1 (USD)').set_value(1.25)
    by_label(app.text_input, 'Position name (optional)').set_value('Example <mark>contract</mark>')
    assert not any(w.label in ('Broker trade ID', 'Deferred cash date') for w in [*app.text_input, *app.date_input])
    assert not any('Capital for returns' in w.label for w in app.number_input)
    assert not any('settlement' in w.label.lower() for w in app.button)
    by_label(app.selectbox, 'Cash account').set_value('new').run()
    by_label(app.text_input, 'Account name').set_value('Synthetic broker')
    by_label(app.number_input, 'Actual opening cash (USD)').set_value(1000.0)
    by_label(app.number_input, 'Fees').set_value(2.0)
    by_label(app.number_input, 'Taxes').set_value(0.5)
    app.run()
    assert by_label(app.metric, 'Net cash').value == '-$127.50'
    click(app, 'Review transaction')
    summary = next(item.proto.body for item in app.get('html') if 'class="option-review"' in item.proto.body)
    assert 'Example &lt;mark&gt;contract&lt;/mark&gt;' in summary
    assert 'Posted cash after</dt><dd>$872.50' in summary
    assert 'Pending cash' not in summary
    click(app, 'Edit trade')
    assert by_label(app.number_input, 'Taxes').value == 0.5
    assert load_journal(tmp_path)[1] is None


def test_trade_selectors_preserve_broker_and_category_through_review(tmp_path):
    from portfolio_app.ledger.account_journal import Account, add_account, save_journal

    _, journal, _ = invented(tmp_path)
    journal = add_account(journal, Account('second', 'Invented account'))
    journal = add_account(journal, Account('reserved', 'New broker account'))
    save_journal(tmp_path, journal, None)
    (tmp_path / 'allocation.yaml').write_text(
        'version: 2\nbuckets:\n' + ''.join(f'  - {{id: b{i}, name: Group {i}}}\n' for i in range(10))
    )
    app = entry(tmp_path)
    by_label(app.get('button_group'), 'Contract entry').set_value('manual').run()
    by_label(app.text_input, 'Listing ticker').set_value('SYN')
    by_label(app.number_input, 'Strike 1').set_value(100.0)
    click(app, 'Continue to trade details')
    assert not any(w.label in ('Category', 'Broker') for w in app.radio)
    broker = by_label(app.selectbox, 'Cash account')
    assert broker.value == ''
    assert len(set(broker.options)) == len(broker.options) == 5
    assert by_label(app.selectbox, 'Category (optional)').value == ''
    by_label(app.number_input, 'Premium per unit 1 (USD)').set_value(1.25)
    by_label(app.selectbox, 'Category (optional)').set_value('b7')
    broker.set_value('second').run()
    assert not any(w.label == 'Account name' for w in app.text_input)
    by_label(app.number_input, 'Actual opening cash (USD)').set_value(1000.0)
    click(app, 'Review transaction')
    click(app, 'Edit trade')
    assert by_label(app.selectbox, 'Category (optional)').value == 'b7'
    assert by_label(app.selectbox, 'Cash account').value == 'second'
    click(app, 'Review transaction')
    click(app, 'Save transaction')
    journal, _ = load_journal(tmp_path)
    (strategy,) = journal.option_strategies
    assert strategy.bucket_id == 'b7' and strategy.account_id == 'second'
    assert replay(journal).cash[strategy.account_id, 'USD'] == Decimal('875')


def test_combined_credit_with_fees_and_custom_name(tmp_path):
    app = entry(tmp_path, shortcut=True)
    by_label(app.get('button_group'), 'Contract entry').set_value('manual').run()
    apply_template(app, 'spread')
    by_label(app.text_input, 'Listing ticker').set_value('SYN')
    by_label(app.number_input, 'Strike 1').set_value(110.0)
    by_label(app.number_input, 'Strike 2').set_value(100.0)
    click(app, 'Continue to trade details')
    by_label(app.get('button_group'), 'Premium entry').set_value('net').run()
    by_label(app.get('button_group'), 'Payment').set_value('Credit').run()
    by_label(app.number_input, 'Total premium (USD)').set_value(450.0)
    by_label(app.selectbox, 'Cash account').set_value('new').run()
    by_label(app.text_input, 'Account name').set_value('Test broker')
    by_label(app.number_input, 'Actual opening cash (USD)').set_value(1000.0)
    by_label(app.number_input, 'Fees').set_value(2.0)
    by_label(app.text_input, 'Strategy name (optional)').set_value('Test credit spread')
    click(app, 'Review transaction')
    click(app, 'Save transaction')
    journal, _ = load_journal(tmp_path)
    (strategy,) = journal.option_strategies
    assert strategy.name == 'Test credit spread'
    assert replay(journal).cash[strategy.account_id, 'USD'] == Decimal('1448')


def test_listed_picker_requires_current_search_selection(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import pandas as pd
    from portfolio_app.interface.views.derivatives import option_underlying_ui as picker

    eligible = pd.DataFrame([dict(ticker='SYN', name='Synthetic', instrument_type='equity', isin='')])
    state = {'test_chosen': Instrument('', 'Incomplete')}
    rendered = []

    def search_box(query, groups, message, **kwargs):
        rendered.append((query, groups, kwargs))

    monkeypatch.setattr(picker, 'st', SimpleNamespace(session_state=state))
    monkeypatch.setattr(picker, 'render_search_box', search_box)
    monkeypatch.setattr(picker, 'cached_search', lambda *_: ([], ''))
    assert picker._listed_underlying(eligible, 'test_', tmp_path) == ''
    assert rendered[-1][:2] == ('', [])
    key = rendered[-1][2]['key']
    state[key] = {'query': 'syn'}
    assert picker._listed_underlying(eligible, 'test_', tmp_path) == ''
    assert rendered[-1][1][0]['listings'][0]['ticker'] == 'SYN'
    state[key] = {'query': 'other', 'selected': {'query': 'syn', 'ticker': 'SYN'}}
    rendered[-1][2]['on_selected_change']()
    assert not state['test_chosen'].ticker
    state[key] = {'query': ''}
    assert picker._listed_underlying(eligible, 'test_', tmp_path) == ''
    assert rendered[-1][:2] == ('', [])


def listed_chain(ticker, expiry, strikes=(100,)):
    """Synthetic standard contracts with a distinct identity for each date, right and strike."""
    from types import SimpleNamespace
    import pandas as pd

    def side(right):
        prefix = ticker + expiry[2:].replace('-', '') + right
        return pd.DataFrame([
            dict(strike=n, currency='USD', contractSymbol=f'{prefix}{n * 1000:08d}', contractSize='REGULAR')
            for n in strikes
        ])

    return SimpleNamespace(
        calls=side('C'), puts=side('P'), underlying={'symbol': ticker, 'currency': 'USD'}, expiry=expiry
    )


def test_listing_lookup_is_scoped_to_symbol_and_expiry(tmp_path, monkeypatch):
    from portfolio_app.market.option_market import YahooOptions

    calls = []

    def dates(self, ticker):
        calls.append(ticker)
        return ('2033-06-17', '2033-12-16')

    def chain(self, ticker, expiry):
        calls.append((ticker, expiry))
        return listed_chain(ticker, expiry)

    monkeypatch.setattr(YahooOptions, 'expiries', dates)
    monkeypatch.setattr(YahooOptions, 'chain', chain)
    app = entry(tmp_path)
    assert by_label(app.get('button_group'), 'Contract entry').value == 'listed'
    assert not calls
    app.session_state.position_edit_fields_option_mode = None
    app.run()
    assert by_label(app.get('button_group'), 'Contract entry').value == 'listed'
    assert by_label(app.selectbox, 'Expiry').disabled
    assert by_label(app.selectbox, 'Strike 1').disabled
    by_label(app.selectbox, 'Side 1').set_value('Sell')
    by_label(app.number_input, 'Contracts 1').set_value(3).run()
    assert by_label(app.button, 'Continue to trade details').disabled
    assert not calls
    app.session_state.position_edit_fields_option_chosen = Instrument('SYN', 'Synthetic')
    app.run()
    assert calls == ['SYN']
    assert by_label(app.selectbox, 'Strike 1').disabled
    by_label(app.get('button_group'), 'Expiry').set_value('2033-12-16').run()
    assert by_label(app.selectbox, 'Side 1').value == 'Sell'
    assert by_label(app.number_input, 'Contracts 1').value == 3
    assert by_label(app.button, 'Continue to trade details').disabled
    by_label(app.selectbox, 'Strike 1').select_index(0).run()
    assert not by_label(app.button, 'Continue to trade details').disabled
    assert calls == ['SYN', ('SYN', '2033-12-16')]
    click(app, 'Change underlying')
    assert by_label(app.selectbox, 'Strike 1').disabled
    assert by_label(app.button, 'Continue to trade details').disabled
    assert by_label(app.number_input, 'Contracts 1').value == 3
    app.session_state.position_edit_fields_option_chosen = Instrument('XYZ', 'Other')
    app.run()
    assert by_label(app.get('button_group'), 'Expiry').value is None
    assert calls[-1] == 'XYZ'

    by_label(app.get('button_group'), 'Contract entry').set_value('manual').run()
    assert by_label(app.text_input, 'Listing ticker').value == 'XYZ'
    by_label(app.text_input, 'Listing ticker').set_value('OTHER').run()
    assert calls == ['SYN', ('SYN', '2033-12-16'), 'XYZ']


def test_non_usd_contracts_use_manual_terms(tmp_path):
    app = entry(tmp_path)
    by_label(app.selectbox, 'Premium currency').set_value('EUR').run()
    for kind in ('Listed investment', 'Option'):
        by_label(app.get('button_group'), 'Position type').set_value(kind).run()
    assert by_label(app.selectbox, 'Premium currency').value == 'EUR'
    assert not app.exception
    assert not any(w.label == 'Contract entry' for w in app.get('button_group'))
    assert by_label(app.text_input, 'Listing ticker').value == ''
    assert by_label(app.number_input, 'Strike 1').value is None


def test_retry_failed_lookup_keeps_selected_underlying(tmp_path, monkeypatch):
    from portfolio_app.market.option_market import YahooOptions

    responses = iter([(), ('2033-06-17',)])
    monkeypatch.setattr(YahooOptions, 'expiries', lambda self, ticker: next(responses))
    app = entry(tmp_path)
    app.session_state.position_edit_fields_option_chosen = Instrument('SYN', 'Synthetic')
    app.run()
    click(app, 'Retry lookup')
    assert len(by_label(app.get('button_group'), 'Expiry').options) == 1


def test_expiry_dates_use_calendar_days_and_exclude_expired_contracts():
    from datetime import date, timedelta
    from portfolio_app.interface.views.derivatives.option_expiry_ui import days_remaining

    today = date(2028, 2, 29)
    dates = [(today + timedelta(days=n)).isoformat() for n in (-1, 0, 1, 30, 31, 180, 181, 365, 366)]
    remaining = days_remaining([*reversed(dates), dates[1]], today)
    assert list(remaining.values()) == [0, 1, 30, 31, 180, 181, 365, 366]


def test_calendar_preserves_both_listed_series_through_review_and_save(tmp_path, monkeypatch):
    from portfolio_app.market.option_market import YahooOptions

    dates = ('2033-06-17', '2033-12-16')
    calls = []

    def chain(self, ticker, expiry):
        calls.append((ticker, expiry))
        return listed_chain(ticker, expiry)

    monkeypatch.setattr(YahooOptions, 'expiries', lambda self, ticker: dates)
    monkeypatch.setattr(YahooOptions, 'chain', chain)
    app = entry(tmp_path)
    app.session_state.position_edit_fields_option_chosen = Instrument('SYN', 'Synthetic')
    app.run()
    by_label(app.get('button_group'), 'Expiry').set_value(dates[0]).run()
    apply_template(app, 'calendar')
    by_label(app.selectbox, 'Strike 1').select_index(0).run()
    assert by_label(app.selectbox, 'Side 1').value == 'Sell'
    assert by_label(app.button, 'Continue to trade details').disabled
    by_label(app.get('button_group'), 'Expiry 2').set_value(dates[1]).run()
    by_label(app.selectbox, 'Strike 2').select_index(0).run()
    click(app, 'Continue to trade details')
    click(app, 'Edit contracts')
    assert by_label(app.selectbox, 'Strike 1').value.expiry == dates[0]
    assert by_label(app.selectbox, 'Strike 2').value.expiry == dates[1]
    assert calls == [('SYN', day) for day in dates]
    click(app, 'Continue to trade details')
    by_label(app.selectbox, 'Cash account').set_value('new').run()
    by_label(app.text_input, 'Account name').set_value('Synthetic broker')
    by_label(app.number_input, 'Actual opening cash (USD)').set_value(1000.0)
    by_label(app.number_input, 'Premium per unit 1 (USD)').set_value(4.0)
    by_label(app.number_input, 'Premium per unit 2 (USD)').set_value(7.0)
    click(app, 'Review transaction')
    click(app, 'Save transaction')
    journal, _ = load_journal(tmp_path)
    assert {c.expiry: c.provider_symbol for c in journal.option_series} == {
        '2033-06-17': 'SYN330617C00100000', '2033-12-16': 'SYN331216C00100000',
    }
    assert replay(journal).cash[journal.option_strategies[0].account_id, 'USD'] == Decimal('700')


def test_custom_legs_can_share_one_of_two_chains(tmp_path, monkeypatch):
    from portfolio_app.market.option_market import YahooOptions

    dates = ('2033-06-17', '2033-12-16')
    calls = []

    def chain(self, ticker, expiry):
        calls.append(expiry)
        return listed_chain(ticker, expiry, (100, 110))

    monkeypatch.setattr(YahooOptions, 'expiries', lambda self, ticker: dates)
    monkeypatch.setattr(YahooOptions, 'chain', chain)
    app = entry(tmp_path)
    app.session_state.position_edit_fields_option_chosen = Instrument('SYN', 'Synthetic')
    app.run()
    by_label(app.get('button_group'), 'Expiry').set_value(dates[0]).run()
    click(app, 'Add leg')
    click(app, 'Add leg')
    by_label(app.checkbox, 'Different maturities').set_value(True).run()
    for leg in (2, 3):
        by_label(app.get('button_group'), f'Expiry {leg}').set_value(dates[1]).run()
    for leg, index in enumerate((0, 0, 1), 1):
        by_label(app.selectbox, f'Strike {leg}').select_index(index).run()
    click(app, 'Continue to trade details')
    contracts = [c for c, qty in app.session_state.position_edit_option_contracts]
    assert [c.expiry for c in contracts] == [dates[0], dates[1], dates[1]]
    assert calls == list(dates)


def test_manual_calendar_requires_a_distinct_second_date(tmp_path):
    from datetime import date

    app = entry(tmp_path)
    by_label(app.get('button_group'), 'Contract entry').set_value('manual').run()
    apply_template(app, 'calendar')
    by_label(app.text_input, 'Listing ticker').set_value('SYN')
    by_label(app.date_input, 'Expiry 1').set_value(date(2033, 6, 17)).run()
    by_label(app.date_input, 'Expiry 2').set_value(date(2033, 6, 17)).run()
    assert by_label(app.button, 'Continue to trade details').disabled
    by_label(app.date_input, 'Expiry 2').set_value(date(2033, 12, 16)).run()
    by_label(app.number_input, 'Strike 1').set_value(100.0)
    by_label(app.number_input, 'Strike 2').set_value(110.0)
    click(app, 'Continue to trade details')
    contracts = [c for c, qty in app.session_state.position_edit_option_contracts]
    assert [c.expiry for c in contracts] == ['2033-06-17', '2033-12-16']


def test_template_direction_matches_the_legs_and_can_be_changed(tmp_path):
    app = entry(tmp_path)
    preview_template(app, 'spread')
    groups = app.get('button_group')
    assert by_label(groups, 'Leg template').options[0] == 'Vertical spread'
    assert by_label(groups, 'Direction').options == ['Bull', 'Bear']
    by_label(groups, 'Call or put').set_value('put')
    by_label(groups, 'Direction').set_value(True).run()
    click(app, 'Replace legs')
    assert [by_label(app.selectbox, f'Side {i}').value for i in (1, 2)] == ['Sell', 'Buy']
    assert [by_label(app.selectbox, f'Call or put {i}').value for i in (1, 2)] == ['put', 'put']
    preview_template(app, 'iron_condor')
    direction = by_label(app.get('button_group'), 'Direction')
    assert direction.formatted_values == ['Short']
    direction.set_value(True).run()
    click(app, 'Replace legs')
    assert [by_label(app.selectbox, f'Side {i}').value for i in range(1, 5)] == ['Sell', 'Buy', 'Buy', 'Sell']
    preview_template(app, 'ratio')
    assert by_label(app.get('button_group'), 'Direction').options == ['Buy 1, sell 2', 'Sell 1, buy 2']


def test_iron_condor_preview_is_optional_and_editable(tmp_path):
    app = entry(tmp_path)
    by_label(app.get('button_group'), 'Contract entry').set_value('manual').run()
    assert not any(w.label == 'Structure' for w in app.get('button_group'))
    by_label(app.text_input, 'Listing ticker').set_value('SYN')
    by_label(app.number_input, 'Strike 1').set_value(99.0)
    preview_template(app, 'iron_condor')
    assert by_label(app.number_input, 'Strike 1').value == 99.0
    assert not any(w.label == 'Strike 2' for w in app.number_input)
    click(app, 'Replace legs')
    for i, strike in enumerate([90, 95, 105, 110], 1):
        field = by_label(app.number_input, f'Strike {i}')
        assert field.value is None
        field.set_value(float(strike))
    click(app, 'Continue to trade details')
    assert [(c.listing, c.right, c.strike, qty) for c, qty in app.session_state.position_edit_option_contracts] == [
        ('SYN', 'put', 90, 1), ('SYN', 'put', 95, -1), ('SYN', 'call', 105, -1), ('SYN', 'call', 110, 1),
    ]
    click(app, 'Edit contracts')
    by_label(app.number_input, 'Contracts 3').set_value(2).run()
    click(app, 'Remove leg 2')
    assert by_label(app.number_input, 'Contracts 2').value == 2
    assert by_label(app.selectbox, 'Side 2').value == 'Sell'
    assert by_label(app.selectbox, 'Call or put 2').value == 'call'
    assert by_label(app.number_input, 'Strike 2').value == 105.0
    assert by_label(app.number_input, 'Strike 3').value == 110.0
    click(app, 'Add leg')
    assert by_label(app.number_input, 'Strike 4').value is None


def test_removing_first_leg_preserves_next_expiry_and_terms(tmp_path):
    from datetime import date

    app = entry(tmp_path)
    by_label(app.get('button_group'), 'Contract entry').set_value('manual').run()
    by_label(app.text_input, 'Listing ticker').set_value('SYN')
    click(app, 'Add leg')
    by_label(app.checkbox, 'Different maturities').set_value(True).run()
    by_label(app.date_input, 'Expiry 2').set_value(date(2033, 12, 16)).run()
    by_label(app.selectbox, 'Side 2').set_value('Sell')
    by_label(app.selectbox, 'Call or put 2').set_value('put')
    by_label(app.number_input, 'Strike 2').set_value(123.0).run()
    click(app, 'Remove leg 1')
    click(app, 'Continue to trade details')
    ((contract, qty),) = app.session_state.position_edit_option_contracts
    assert (contract.expiry, contract.right, contract.strike, qty) == ('2033-12-16', 'put', 123, -1)


def test_preview_reverses_all_sides_and_preserves_strike_groups():
    from portfolio_app.interface.views.derivatives.option_legs_ui import template_legs

    assert [(leg.quantity, leg.right, leg.strike_rank) for leg in template_legs('fly', 'put', reverse=True)] == [
        (-1, 'put', 0), (2, 'put', 1), (-1, 'put', 2)
    ]
    assert [leg.strike_rank for leg in template_legs('iron_fly')] == [0, 1, 1, 2]
    assert [leg.strike_rank for leg in template_legs('iron_condor')] == [0, 1, 2, 3]


def test_standalone_default_saves_without_broker_cash_or_deposit(tmp_path):
    app = entry(tmp_path)
    by_label(app.get('button_group'), 'Contract entry').set_value('manual').run()
    by_label(app.text_input, 'Listing ticker').set_value('SYN')
    by_label(app.number_input, 'Strike 1').set_value(100.0)
    click(app, 'Continue to trade details')
    assert by_label(app.selectbox, 'Cash account').value == ''
    assert not any(w.label == 'Account name' for w in app.text_input)
    assert not any('opening cash' in w.label for w in app.number_input)
    by_label(app.number_input, 'Premium per unit 1 (USD)').set_value(1.25)
    by_label(app.number_input, 'Fees').set_value(2.0)
    click(app, 'Review transaction')
    summary = next(item.proto.body for item in app.get('html') if 'class="option-review"' in item.proto.body)
    assert 'Not tracked' in summary and '-$127.00' in summary
    assert 'Posted cash' not in summary
    click(app, 'Save transaction')
    journal, _ = load_journal(tmp_path)
    assert not journal.accounts and len(journal.events) == 1
    assert not journal.option_strategies[0].account_id
    assert not replay(journal).cash
    assert 'Capital' not in by_label(app.selectbox, 'Strategy details').options
    assert not app.exception
