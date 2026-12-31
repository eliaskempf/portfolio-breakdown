"""Contract selection, execution details and review in the shared position dialog."""

from datetime import date, timedelta
from html import escape

import streamlit as st

from portfolio_app.derivatives.derivative_types import CURRENCIES, money
from portfolio_app.interface.shared.language import display_date, format_message, option_labels, tr
from portfolio_app.interface.shared.money import format_money
from portfolio_app.interface.views.derivatives.option_trade_ui import (
    leg_editor,
    review,
    trade_candidate,
    trade_fills,
    uid,
)
from portfolio_app.ledger.account_journal import (
    Account,
    Event,
    add_account,
    append_event,
    effective_events,
    load_journal,
)
from portfolio_app.ledger.options import OptionStrategy, fill_cash
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.strategic import category_labels

FIELDS = 'position_edit_fields_option_'
CONTRACTS = 'position_edit_option_contracts'
REVIEW = 'position_edit_option_review'


def _change_step():
    st.session_state.position_edit_restore_draft = True
    st.rerun()


def _cancel():
    from portfolio_app.interface.views.positions.position_ui import _clear_editor

    if st.button(tr('Cancel'), help=tr('Discard this position draft without saving.')):
        _clear_editor()
        st.rerun()


def _choose_contracts(directory, snapshot, demo):
    from portfolio_app.interface.views.positions.position_ui import _remember_draft

    mode_box, currency_box = st.columns([3, 1])
    st.session_state.setdefault(FIELDS + 'currency', 'USD')
    currency = currency_box.selectbox(tr('Premium currency'), CURRENCIES, key=FIELDS + 'currency')
    rows = leg_editor(
        snapshot.holdings,
        currency,
        FIELDS,
        directory=directory,
        offline=demo,
        contracts_only=True,
        mode_box=mode_box,
    )
    with st.container(horizontal=True):
        submit = st.button(tr('Continue to trade details'), type='primary', disabled=not rows)
        _cancel()
    if not submit:
        return True
    if any(not c or not qty for c, qty, *_ in rows):
        raise DataError(tr('Choose an underlying, quantity and strike for each contract.'))
    if len({c.id for c, *_ in rows}) != len(rows):
        raise DataError(tr('Each leg needs a different contract. Combine repeated quantities in one leg.'))
    _remember_draft()
    st.session_state[CONTRACTS] = tuple((c, qty) for c, qty, *_ in rows)
    _change_step()


def _default_name(contracts):
    first = contracts[0][0]
    if len(contracts) == 1:
        return first.label
    if len(contracts) <= 4 and all(c.expiry == first.expiry for c, _ in contracts):
        terms = ' / '.join(f'{c.strike.normalize():f} {c.right}' for c, _ in contracts)
        return f'{first.listing} {first.expiry} · {terms}'
    if len(contracts) == 2:
        return first.listing + ' · ' + ' / '.join(
            f'{c.expiry} {c.strike.normalize():f} {c.right}' for c, _ in contracts
        )
    return format_message('{symbol} · {count} legs', symbol=first.listing, count=len(contracts))


def _restore_premium_inputs(contracts):
    # Reattach the values for the mode being mounted. Streamlit forgets widgets
    # removed from a previous render even when their draft values are present.
    draft = st.session_state.get('position_draft', {})
    if st.session_state[FIELDS + 'premium_mode'] == 'net':
        fields = ['total', 'payment']
    else:
        fields = ['price_' + c.id for c, _ in contracts]
    for suffix in fields:
        key = FIELDS + suffix
        if key in draft:
            st.session_state[key] = draft[key]


def _fills(contracts):
    currency = contracts[0][0].currency
    with st.container(horizontal=True, horizontal_alignment='distribute', vertical_alignment='center'):
        heading = st.empty()
        net = False
        if len(contracts) > 1:
            modes = {'legs': tr('Per leg'), 'net': tr('Net premium')}
            st.session_state.setdefault(FIELDS + 'premium_mode', 'legs')
            net = st.segmented_control(
                tr('Premium entry'), list(modes), format_func=modes.get, required=True,
                label_visibility='collapsed', key=FIELDS + 'premium_mode',
                on_change=_restore_premium_inputs, args=(contracts,),
            ) == 'net'
        label = tr('Net premium') if net else tr('Premium per unit')
        heading.markdown(f'**{label} · {currency}**', width='content')
    rows = []
    for i, (contract, quantity) in enumerate(contracts, 1):
        side = tr('Buy') if quantity > 0 else tr('Sell')
        kind = tr('Call') if contract.right == 'call' else tr('Put')
        label = f'{side} {abs(quantity)} × {contract.listing} {contract.strike.normalize():f} {kind}'
        terms = f'{display_date(date.fromisoformat(contract.expiry))} · {contract.multiplier} {tr("units")}'
        st.html(
            f'<div class="option-fill"><strong>{escape(label)}</strong><span>{escape(terms)}</span></div>'
        )
        price = None
        if not net:
            price = st.number_input(
                f'{tr("Premium per unit")} {i} ({currency})',
                min_value=0.0,
                value=None,
                format='%.4f',
                key=FIELDS + 'price_' + contract.id,
                label_visibility='collapsed',
            )
        rows.append((contract, quantity, price, 'open'))
    total = None
    if net:
        st.session_state.setdefault(FIELDS + 'payment', 'Debit')
        side = st.segmented_control(
            tr('Payment'),
            ['Debit', 'Credit'],
            format_func=option_labels(),
            required=True,
            key=FIELDS + 'payment',
        )
        value = st.number_input(
            f'{tr("Total premium")} ({currency})',
            value=None,
            min_value=0.0,
            key=FIELDS + 'total',
            help=tr('Total for all contracts before fees and taxes.'),
        )
        if value is not None:
            total = -value if side == 'Debit' else value
    return rows, net, total


def _trade_name(contracts):
    # Recalculate a generated name on contract edits, preserving a custom name.
    default = _default_name(contracts)
    field, previous = FIELDS + 'title', FIELDS + 'generated_title'
    last = st.session_state.get(previous)
    if default != last and st.session_state.get(field) == last:
        st.session_state[field] = default
    st.session_state[previous] = default
    label = tr('Strategy name') if len(contracts) > 1 else tr('Position name')
    return st.text_input(label, placeholder=default, key=field).strip() or default


def _costs(rows, net, total, currency):
    inputs, result = st.columns([2, 1])
    dates, fees, taxes = inputs.container(key='option_cost_inputs').columns([1.7, 1, 1])
    day = dates.date_input(tr('Trade date'), max_value=date.today(), key=FIELDS + 'day')
    fee = fees.number_input(tr('Fees'), min_value=0.0, key=FIELDS + 'fee')
    tax = taxes.number_input(tr('Taxes'), min_value=0.0, key=FIELDS + 'tax')
    cash = None
    if total is not None or (not net and all(price for _, _, price, _ in rows)):
        try:
            fills = trade_fills(rows, fee, tax)
            series = {contract.id: contract for contract, *_ in rows}
            cash = fill_cash(fills, series, money(total) if net else None)
        except DataError:
            # Keep invalid drafts editable. Review runs the full trade validation.
            pass
    result.metric(tr('Net cash'), format_money(cash, currency, signed=True))
    return day, fee, tax


def _choice_label(name):
    return ''.join('\\' + ch if ch in '\\[]!<>*_`' else ch for ch in name)


def _assignment(brokers, allocation):
    # Keep the draft and prices in place while changing an assignment.
    broker_key, category_key = FIELDS + 'broker', FIELDS + 'category'
    picker = 'position_edit_option_picker'
    account = st.session_state.get(broker_key, next(iter(brokers), ''))
    categories = category_labels(allocation) if allocation else {}
    category = st.session_state.get(category_key, '')
    if account not in brokers:
        account = ''
    if category not in categories:
        category = ''
    active = st.session_state.get(picker)
    if active == broker_key and brokers:
        choices = {**brokers, '': tr('New broker account')}
        label = tr('Broker')
    elif active == category_key and categories:
        choices = {'': tr('Unassigned'), **categories}
        label = tr('Category')
    else:
        if brokers or categories:
            with st.container(horizontal=True):
                if brokers:
                    name = brokers.get(account, tr('New broker account'))
                    st.button(
                        f'{tr("Broker")} · {_choice_label(name)}', icon=':material/account_balance:',
                        type='tertiary', on_click=st.session_state.update, args=({picker: broker_key},),
                    )
                if categories:
                    label = (
                        f'{tr("Category")} · {_choice_label(categories[category])}'
                        if category else tr('Assign category')
                    )
                    st.button(
                        label, icon=':material/label:', type='tertiary',
                        on_click=st.session_state.update, args=({picker: category_key},),
                    )
        return account, category
    query = ''
    if len(choices) > 6:
        query = st.text_input(tr('Search'), key=picker + '_search_' + active).strip().casefold()
    with st.container(
        horizontal=True, vertical_alignment='center',
        height=175 if len(choices) > 6 else 'content', border=False,
    ):
        st.markdown(f'**{label}**', width='content')
        for identity, name in choices.items():
            if query in name.casefold():
                st.button(
                    _choice_label(name), key=f'{picker}_{active}_{identity}',
                    on_click=st.session_state.update, args=({active: identity, picker: None},),
                )
        st.button(tr('Back'), type='tertiary', on_click=st.session_state.update, args=({picker: None},))
    return account, category


def _trade_details(journal, contracts, allocation):
    currency = contracts[0][0].currency
    with st.container(key='option_premiums'):
        rows, net, total = _fills(contracts)
        day, fee, tax = _costs(rows, net, total, currency)
    brokers = {a.id: a.name for a in journal.accounts if a.kind == 'broker'}
    title = _trade_name(contracts)
    account, category = _assignment(brokers, allocation)
    cash = next(
        (
            e
            for e in effective_events(journal)
            if e.kind == 'cash_open' and e.account_id == account and e.currency == currency
        ),
        None,
    )
    name = None
    if cash is None:
        if account:
            a, b = st.columns(2)
        else:
            broker_name, a, b = st.columns(3)
            name = broker_name.text_input(tr('Account name'), key=FIELDS + 'account').strip()
        cutoff = (day or date.today()) - timedelta(days=1)
        if (st.session_state.get(FIELDS + 'cash_day') or date.today()) > cutoff:
            st.session_state[FIELDS + 'cash_day'] = cutoff
        stamp = a.date_input(tr('Cash opening date'), max_value=cutoff, key=FIELDS + 'cash_day')
        opening = b.number_input(
            f'{tr("Actual opening cash")} ({currency})',
            value=None,
            key=FIELDS + 'opening_' + account + currency,
            help=tr('Use cash already held at this broker. Avoid duplicating an existing balance.'),
        )
    with st.container(horizontal=True):
        submit = st.button(tr('Review transaction'), type='primary')
        if st.button(tr('Edit contracts')):
            from portfolio_app.interface.views.positions.position_ui import _remember_draft

            _remember_draft()
            st.session_state.pop(CONTRACTS)
            _change_step()
        _cancel()
    if not submit:
        return None
    if not day:
        raise DataError(tr('Enter a trade date.'))
    if (net and total is None) or (not net and any(not price for _, _, price, _ in rows)):
        raise DataError(tr('Enter the premium from your trade confirmation.'))
    if not account:
        if not name:
            raise DataError(tr('Enter the broker account name.'))
        account = uid()
        journal = add_account(journal, Account(account, name))
    if cash is None:
        if opening is None:
            raise DataError(tr('Confirm the opening cash before trading.'))
        journal = append_event(
            journal,
            Event(
                uid(), stamp.isoformat(), 'cash_open', account_id=account, currency=currency, amount=opening
            ),
        )
    elif cash.date > day.isoformat():
        raise DataError(tr('Confirm the opening cash before trading.'))
    strategy = OptionStrategy(uid(), title, account, currency, category)
    return trade_candidate(journal, strategy, rows, day.isoformat(), total, fee, tax, {}, new=True)


def option_entry(directory, snapshot, allocation, *, demo):
    """Reuse the position draft lifecycle. Only the reviewed journal can be saved."""
    from portfolio_app.interface.views.positions.position_ui import _remember_draft

    try:
        contracts = st.session_state.get(CONTRACTS)
        if not contracts:
            return _choose_contracts(directory, snapshot, demo)
        journal, revision = load_journal(directory)
        context = directory.resolve(), snapshot.revision, revision
        pending = st.session_state.get(REVIEW)
        if pending and pending[0] == context:
            actions = review(directory, snapshot, revision, journal, *pending[1:], adding=True)
            with actions:
                if st.button(tr('Edit trade')):
                    st.session_state.pop(REVIEW)
                    _change_step()
                _cancel()
            return True
        if pending:
            st.session_state.pop(REVIEW)
            st.warning(tr('Portfolio changed. Review the transaction again.'))
        result = _trade_details(journal, contracts, allocation)
        if result:
            _remember_draft()
            st.session_state[REVIEW] = (context, *result)
            st.rerun()
        return True
    except (DataError, OSError, ValueError) as exc:
        st.warning(tr(str(exc)))
        return True
