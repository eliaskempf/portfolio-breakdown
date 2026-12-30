"""Contract selection, execution details and review in the shared position dialog."""

from datetime import date, timedelta

import streamlit as st

from portfolio_app.derivatives.derivative_types import CURRENCIES
from portfolio_app.interface.shared.language import format_message, option_labels, tr
from portfolio_app.interface.views.derivatives.option_trade_ui import (
    _charges,
    leg_editor,
    review,
    trade_candidate,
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
from portfolio_app.ledger.options import OptionStrategy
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


def _fills(contracts):
    currency = contracts[0][0].currency
    net = len(contracts) > 1 and st.toggle(tr('One net premium for all legs'), key=FIELDS + 'net')
    rows = []
    for i, (contract, quantity) in enumerate(contracts, 1):
        side = tr('Buy') if quantity > 0 else tr('Sell')
        kind = tr('Call') if contract.right == 'call' else tr('Put')
        label = (
            f'{side} {abs(quantity)} × {contract.listing} {contract.strike.normalize():f} {kind}'
            f' · {contract.expiry} · {contract.multiplier} {tr("units")}'
        )
        if net:
            st.write(label)
            price = None
        else:
            leg, premium = st.columns([2, 1], vertical_alignment='bottom')
            leg.write(label)
            price = premium.number_input(
                f'{tr("Premium per unit")} {i} ({currency})',
                min_value=0.0,
                value=None,
                format='%.4f',
                key=FIELDS + 'price_' + contract.id,
                help=tr('Actual fill per unit, before fees and taxes.'),
            )
        rows.append((contract, quantity, price, 'open'))
    total = None
    if net:
        direction, amount = st.columns(2)
        st.session_state.setdefault(FIELDS + 'payment', 'Debit')
        side = direction.segmented_control(
            tr('Payment'),
            ['Debit', 'Credit'],
            format_func=option_labels(),
            required=True,
            key=FIELDS + 'payment',
        )
        value = amount.number_input(
            f'{tr("Total premium")} ({currency})',
            value=None,
            min_value=0.0,
            key=FIELDS + 'total',
            help=tr('Total for all contracts before fees and taxes.'),
        )
        if value is not None:
            total = -value if side == 'Debit' else value
    return rows, net, total


def _trade_details(journal, contracts, allocation):
    currency = contracts[0][0].currency
    st.markdown(f'**{tr("Trade details")} · {currency}**')
    rows, net, total = _fills(contracts)
    brokers = {a.id: a.name for a in journal.accounts if a.kind == 'broker'}
    brokers[''] = tr('New broker account')
    dates, accounts = st.columns(2)
    day = dates.date_input(tr('Trade date'), max_value=date.today(), key=FIELDS + 'day')
    account = accounts.selectbox(tr('Broker'), list(brokers), format_func=brokers.get, key=FIELDS + 'broker')
    name = None if account else st.text_input(tr('Account name'), key=FIELDS + 'account').strip()
    cash = next(
        (
            e
            for e in effective_events(journal)
            if e.kind == 'cash_open' and e.account_id == account and e.currency == currency
        ),
        None,
    )
    if cash is None:
        a, b = st.columns(2)
        cutoff = day - timedelta(days=1)
        if st.session_state.get(FIELDS + 'cash_day', date.today()) > cutoff:
            st.session_state[FIELDS + 'cash_day'] = cutoff
        stamp = a.date_input(tr('Cash opening date'), max_value=cutoff, key=FIELDS + 'cash_day')
        opening = b.number_input(
            f'{tr("Actual opening cash")} ({currency})',
            value=None,
            key=FIELDS + 'opening_' + account + currency,
            help=tr('Use cash already held at this broker. Avoid duplicating an existing balance.'),
        )
    category = ''
    if allocation:
        choices = {'': tr('Unassigned'), **category_labels(allocation)}
        category = st.selectbox(
            tr('Category'), list(choices), format_func=choices.get, key=FIELDS + 'category'
        )
    with st.expander(tr('Fees, taxes and settlement')):
        fee, tax = _charges(FIELDS)
        due = st.date_input(tr('Deferred cash date'), None, min_value=day, key=FIELDS + 'due')
        reference = st.text_input(tr('Broker reference'), key=FIELDS + 'ref').strip()
    default = _default_name(contracts)
    with st.expander(tr('Name and return settings (optional)')):
        label = tr('Strategy name') if len(contracts) > 1 else tr('Position name')
        title = st.text_input(label, placeholder=default, key=FIELDS + 'title').strip()
        capital = st.number_input(
            tr('Allocate existing cash for returns (optional)'),
            min_value=0.0,
            value=None,
            key=FIELDS + 'capital',
            help=tr('Uses existing cash for performance tracking only.'),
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
    strategy = OptionStrategy(uid(), title or default, account, currency, category)
    extra = dict(value_date=due.isoformat() if due else '', reference=reference)
    return trade_candidate(
        journal, strategy, rows, day.isoformat(), total, fee, tax, extra, new=True, capital=capital
    )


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
