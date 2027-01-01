"""Compact everyday buy/sell entry shared by new and existing positions."""
from portfolio_app.interface.shared.language import format_message, tr
from dataclasses import replace
from datetime import date
from uuid import uuid4

import streamlit as st

from portfolio_app.interface.shared.render_sections import render_sections

from portfolio_app.interface.shared.currency_display import reporting_currency
from portfolio_app.interface.shared.input_cache import cached_input, current_account_state
from portfolio_app.ledger.security_history import Charge, SecurityEvent, append_evidence, duplicate_candidates
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.position_entry import decimal_input
from portfolio_app.portfolio.portfolio_settings import REPORTING_CURRENCIES


def trade_inputs(prefix, journal, *, kind='buy', draft=None):
    # Widgets that disappear during a type switch lose their frontend state.
    # Retain form values separately, including sale-only charges.
    if draft is None:
        draft = {}
    left, right = st.columns(2)
    stamp = left.date_input(tr('Trade date'), value=draft.get('date', date.today()), max_value=date.today(), key=prefix+'trade_date')
    default_currency = draft.get('currency') or reporting_currency()
    currencies = list(REPORTING_CURRENCIES)
    if default_currency not in currencies:
        currencies.append(default_currency)
    currency = right.selectbox(tr('Trade currency'), currencies, accept_new_options=True,
        index=currencies.index(default_currency), key=prefix+'trade_currency').strip().upper()
    amounts = st.columns(4 if kind == 'sell' else 3)
    left, middle, right = amounts[:3]
    quantity_label = 'Quantity bought' if kind == 'buy' else 'Quantity sold'
    quantity = left.text_input(tr(quantity_label), value=draft.get('quantity', ''), key=prefix+'trade_quantity')
    price = middle.text_input(tr('Unit price'), value=draft.get('price', ''), key=prefix+'trade_price')
    fees = right.text_input(tr('Fees'), value=draft.get('fees', '0'), key=prefix+'trade_fees',
        help=tr('Total fees in the trade currency, entered separately from the unit price.'))
    taxes = amounts[3].text_input(tr('Taxes paid / withheld'), value=draft.get('taxes', '0'), key=prefix+'trade_taxes',
        help=tr('Actual taxes deducted from this sale in the trade currency. Enter 0 if none. Recorded separately from fees.')) if kind == 'sell' else '0'
    draft.update(date=stamp, quantity=quantity, price=price, fees=fees, currency=currency)
    if kind == 'sell':
        draft['taxes'] = taxes
    try:
        if stamp is None:
            raise DataError(tr('Enter a trade date.'))
        qty = decimal_input(quantity, quantity_label, positive=True)
        unit_price = decimal_input(price, 'Unit price')
        charge = decimal_input(fees, 'Fees')
        tax = decimal_input(taxes, 'Taxes paid / withheld')
        identity = st.session_state.setdefault(prefix+'trade_id', uuid4().hex)
        sequence = max([e.sequence for b in journal.securities for e in b.records]+[e.sequence for e in journal.events]+[0])+1
        # Keep explicit zero sale charges so either amount can be corrected later.
        event = SecurityEvent(identity, kind, stamp.isoformat(), quantity=qty, price=unit_price,
            currency=currency, charges=tuple(Charge(amount, currency, kind=charge_kind)
                for amount, charge_kind in ((charge, 'fee'), (tax, 'tax')) if amount or kind == 'sell'), charges_known=True,
            sequence=sequence)
        total = event.gross + charge if kind == 'buy' else event.gross - charge - tax
        st.caption(f'{"Total paid" if kind == "buy" else "Net proceeds"}: {total:,.2f} {currency}')
        return event, None
    except (DataError, ValueError) as exc:
        return None, str(exc)


def _current_quantity(directory, journal, revision, book):
    from portfolio_app.ledger.trade_commands import current_trade_quantity
    if not book.active or revision is None:
        return current_trade_quantity(journal, book)
    # The current balance is stable across keystrokes, unlike the proposed trade.
    return cached_input('trade_quantity', (str(directory.resolve()), revision, book.position_id),
                        lambda: current_trade_quantity(journal, book), immutable=True)


def _opening_balance(directory, book, prefix, draft, quantity, expected, cancel_button):
    from portfolio_app.ledger.trade_commands import save_opening_date
    st.markdown(format_message('**Opening balance** · {quantity:,f} units', quantity=quantity))
    stamp = st.date_input(format_message('Balance date (before {trade_date})', trade_date=draft['date']),
                          value=None, max_value=date.today(), key=prefix+'opening_date',
                          help=tr('Enter the date you held this quantity, before the new trade.'))
    invalid = stamp and stamp >= draft['date']
    if invalid:
        st.error(tr('Choose a balance date before the trade date.'))
    with st.container(horizontal=True):
        save = st.button(tr('Save opening balance'), type='primary', disabled=not stamp or invalid,
                         key=prefix+'save_opening')
        st.button(tr('Back to trade'), key=prefix+'back_to_trade',
                  on_click=draft.update, args=({'setting_opening': False},))
        if cancel_button:
            cancel_button()
    if save and stamp and not invalid:
        try:
            revision = save_opening_date(directory, book.position_id, stamp, draft['date'],
                expected_holdings_revision=expected[0], expected_journal_revision=expected[1])
        except (DataError, OSError, ValueError) as exc:
            st.error(str(exc))
            return
        st.session_state[prefix+'trade_revisions'] = (revision, expected[1])
        draft['setting_opening'] = False
        st.rerun()


def render_trade(directory, snapshot, journal, revision, position_id, prefix, *, kind='buy', on_saved=None, on_review=None, on_another=None,
                 reviewing=False, cancel_button=None, inputs_prefix=None, after_inputs=None):
    from portfolio_app.ledger.history_commands import book_for, save_history
    from portfolio_app.ledger.trade_commands import (
        TradeReviewRequired, default_to_history, overlaps_holding, pending_opening, preview_trade, save_trade,
    )
    from portfolio_app.ledger.history_order import OrderReviewRequired
    row = snapshot.holdings.loc[snapshot.holdings.position_id.eq(position_id)].iloc[0]
    book = book_for(journal, row)
    expected = st.session_state.setdefault(prefix+'trade_revisions', (snapshot.revision, revision))
    if expected != (snapshot.revision, revision):
        st.warning(tr('History or holdings changed. Close and reopen this form before saving.'))
        if cancel_button:
            cancel_button()
        return
    sections = render_sections(prefix, 'fields', 'preview', 'actions')
    with sections['fields']:
        draft = st.session_state.setdefault(prefix+'draft', {})
        opening_date = row.get('holdings_confirmed_on', '') if not book.active else ''
        if 'review' not in draft:
            draft['review'] = reviewing or default_to_history(book, opening_date=opening_date)
        if draft.get('setting_opening'):
            _opening_balance(directory, book, prefix, draft, _current_quantity(directory, journal, revision, book), expected, cancel_button)
            return
        event, error = trade_inputs(inputs_prefix or prefix, journal, kind=kind, draft=draft)
        if after_inputs:
            after_inputs()
        trade_date = draft['date']
        pending = pending_opening(book)
        covered = bool(trade_date and overlaps_holding(book, trade_date.isoformat(), opening_date))
        review_only = reviewing or covered or pending
        review = review_only or draft['review']
        needs_opening = not review and not book.active and not opening_date
        if pending and not reviewing:
            st.caption(tr('Opening balance pending review'))
        elif review and not reviewing and not book.active and not opening_date:
            st.caption(tr('This balance has no date. Review the trade before changing the balance.'))
        elif covered and not reviewing:
            st.caption(tr('This trade may already be included in the balance. Review it before applying.'))
        elif needs_opening:
            st.warning(format_message(
                'Without a date for your {quantity:,f} units, we can’t tell whether this trade is already included.',
                quantity=_current_quantity(directory, journal, revision, book)))
        elif not review and opening_date:
            st.caption(format_message('Existing holding: {shares:g} units as of {confirmed}', shares=row.shares, confirmed=opening_date))
    with sections['preview']:
        accept_duplicate = False
        if not review and not needs_opening and event:
            candidate = append_evidence(book, (event,))
            candidate = replace(candidate, active_ids=(*book.active_ids, event.id))
            if any(event.id in pair for pair in duplicate_candidates(candidate)):
                accept_duplicate = st.checkbox(tr('This is a separate trade'), key=prefix+kind+'_duplicate')
            try:
                proposed = preview_trade(journal, snapshot.holdings, position_id, event,
                                         opening_date=opening_date, accept_duplicate=accept_duplicate)
                st.markdown(format_message('**Holding after save** · {before:,f} → {after:,f}',
                                           before=_current_quantity(directory, journal, revision, book),
                                           after=proposed.quantity))
                if book.account_id:
                    before, after = current_account_state(directory, journal, revision), proposed.accounts
                    for key in sorted(set(before.cash) | set(after.cash)):
                        if before.cash.get(key) != after.cash.get(key):
                            value = after.cash.get(key)
                            st.caption(format_message('Linked cash ({key}): {description}',
                                key=key[1], description='Unknown' if key in after.unknown_cash else f'{value:,.2f}'))
            except (TradeReviewRequired, OrderReviewRequired):
                review = review_only = True
            except (DataError, ValueError) as exc:
                error = str(exc)
        if error and (draft['quantity'] or draft['price']):
            st.caption(error)
    with sections['actions']:
        with st.container(horizontal=True):
            another = False
            if needs_opening:
                st.button(tr('Set opening balance'), type='primary', disabled=not trade_date,
                          key=prefix+'set_opening', on_click=draft.update, args=({'setting_opening': True},))
                save = False
            else:
                label = tr('Save and review') if review else tr('Save purchase') if kind == 'buy' else tr('Save sale')
                save = st.button(label, type='primary', key=prefix+kind+('_save_review' if review else '_save_trade'))
            if review and on_another:
                another = st.button(tr('Save and add another'), key=prefix+kind+'_save_another')
            if not review_only:
                alternative = (tr('Record as existing history') if not review else
                               tr('Record as new purchase') if kind == 'buy' else tr('Record as new sale'))
                st.button(alternative, key=prefix+kind+('_switch_to_trade' if review else '_switch_to_review'),
                          help=tr('Switch the preview without saving.'),
                          on_click=draft.update, args=({'review': not review},))
            if cancel_button:
                cancel_button()
        if not (save or another):
            return
        if error:
            st.error(error)
            return
        revisions = dict(expected_holdings_revision=expected[0], expected_journal_revision=expected[1])
        try:
            if review:
                candidate = append_evidence(book, (event,))
                save_history(directory, candidate, **revisions)
            else:
                save_trade(directory, event, position_id=position_id, opening_date=opening_date,
                           accept_duplicate=accept_duplicate, **revisions)
        except (DataError, OSError, ValueError) as exc:
            st.error(str(exc))
            return
        for key in list(st.session_state):
            if key.startswith(prefix):
                del st.session_state[key]
        if review:
            from portfolio_app.interface.shared.dialog_runtime import rerun_after_dialog_edit
            if another:
                on_another(candidate, event)
            elif on_review:
                on_review()
            rerun_after_dialog_edit()
        else:
            if on_saved:
                on_saved()
            st.rerun()
