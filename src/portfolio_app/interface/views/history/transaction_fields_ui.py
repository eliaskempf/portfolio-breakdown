"""Economic event fields shared by manual entry and correction of any source."""
from portfolio_app.interface.shared.language import tr
from datetime import date
from decimal import Decimal

import streamlit as st
from portfolio_app.interface.shared.display_names import position_names

from portfolio_app.interface.shared.dialog_runtime import rerun_after_dialog_edit
from portfolio_app.performance.cost_basis import component
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.ledger.security_history import AssetCharge, Charge

KINDS = {'swap', 'reward', 'asset_fee', 'transfer', 'transfer_in', 'transfer_out',
         'inventory_in', 'inventory_out', 'checkpoint'}


def transaction_actions(label, key, return_key, revision, holdings_revision, *, help=None, save_key='save', reviewing=False, allow_another=False):
    from portfolio_app.interface.views.history.history_ui import _capture_submit_revision, _history_action
    with st.container(horizontal=True):
        save = st.button(label, type='primary', key=key+save_key, help=help,
                         on_click=_capture_submit_revision, args=(key, revision, holdings_revision))
        another = allow_another and st.button(tr('Save and add another'), key=key+'save_another',
            on_click=_capture_submit_revision, args=(key, revision, holdings_revision))
        st.button(tr('Cancel'), key=key+'cancel', on_click=_history_action, args=(return_key, 'review' if reviewing else 'list'))
    return save or another


def order_input(value, key):
    # Legacy timestamp orders exceed JavaScript's safe integer range.
    return st.text_input(tr('Order within date'), value=str(value), key=key)


def parse_order(raw):
    if not raw.isdigit():
        raise DataError('Order within date must be a nonnegative whole number.')
    return int(raw)


def noncash_fields(event, snapshot, book, key):
    from dataclasses import replace
    from portfolio_app.interface.views.history.history_ui import _decimal
    left, right = st.columns(2)
    stamp = left.date_input(tr('Transaction date'), value=date.fromisoformat(event.date),
                           max_value=date.today(), key=key+'date')
    quantity = right.text_input(tr('Quantity'), value=str(event.quantity) if event.quantity else '', key=key+'quantity')
    fields = dict(date=stamp.isoformat())
    names = position_names(snapshot.holdings, account='always')
    received = valuation = cost_value = None
    if event.kind in ('swap', 'transfer'):
        instruments = snapshot.holdings.set_index('position_id')['id'].to_dict()
        options = [p for p in names if p != book.position_id and (instruments[p] == book.instrument_id) == (event.kind == 'transfer')]
        fields['other_position_id'] = st.selectbox(tr('Receiving holding'), options,
            index=options.index(event.other_position_id) if event.other_position_id in options else 0,
            format_func=names.get, key=key+'destination')
        if event.kind == 'swap':
            received = st.text_input(tr('Received quantity'),
                value=str(event.received_quantity) if event.received_quantity else '', key=key+'received')
    if event.kind in ('swap', 'reward', 'transfer_in', 'transfer_out', 'inventory_in', 'inventory_out'):
        left, right = st.columns([3,1])
        amount = event.valuation_amount if event.valuation_amount is not None else event.amount
        valuation = left.text_input(tr('Monetary value'), value=str(amount) if amount is not None else '',
            placeholder=tr('Blank if unknown'), key=key+'valuation')
        fields['valuation_currency'] = right.text_input(tr('Currency'), value=event.valuation_currency or event.currency or 'EUR', key=key+'currency').upper()
    has_cost = event.kind in ('transfer_in', 'inventory_in', 'checkpoint')
    if has_cost:
        with st.expander(tr('Acquisition cost')):
            if len(event.costs) > 1 or event.lots:
                st.caption(tr('Existing lot details are preserved. Use the starting-lots editor to change individual lots.'))
            else:
                cost = event.costs[0] if event.costs else {}
                cost_value = st.text_input(tr('Total acquisition cost'), value=cost.get('amount', ''), key=key+'cost')
                cost_currency = st.text_input(tr('Cost currency'), value=cost.get('currency') or 'EUR', key=key+'cost_currency').upper()
    if event.kind in ('inventory_in', 'inventory_out'):
        fields['flow_classification'] = st.selectbox(tr('Movement'), ['unresolved', 'external'],
            index=0 if event.flow_classification == 'unresolved' else 1,
            format_func=lambda v: 'Purpose unknown' if v == 'unresolved' else 'Transfer across the portfolio boundary', key=key+'flow')
    with st.expander(tr('Fees and details')):
        fee_fields = []
        defaults = event.charges or (Charge(Decimal(0) if event.charges_known else None, event.valuation_currency or event.currency or 'EUR'),)
        for i, charge in enumerate(defaults):
            left, right = st.columns([3,1])
            label = 'Fee' if len(defaults) == 1 else f'{charge.kind.title()} {i+1}'
            value = left.text_input(label, value=str(charge.amount) if charge.amount is not None else '', key=key+'fee'+str(i))
            currency = right.text_input(tr('Fee currency'), value=charge.currency, key=key+'fee_currency'+str(i)).upper()
            fee_fields.append((charge, value, currency, label))
        fee_units = asset_fee_fields(event, snapshot, key)
        fields['estimated'] = st.checkbox(tr('Estimated amounts'), value=event.estimated or event.valuation_quality == 'estimated', key=key+'estimated')
        order = order_input(event.sequence, key+'sequence')
        fields['note'] = st.text_input(tr('Note'), value=event.note, key=key+'note')

    # Streamlit discards widgets that are skipped during a rerun. Read all draft
    # fields before validation so an earlier typo cannot erase later inputs.
    fields['quantity'] = _decimal(quantity, field='Quantity')
    if 'other_position_id' in fields and not fields['other_position_id']:
        raise DataError('Add the other holding before recording this movement.')
    if received is not None:
        fields['received_quantity'] = _decimal(received, field='Received quantity')
    if valuation is not None:
        fields['valuation_amount'] = _decimal(valuation, optional=True, field='Monetary value')
        if event.kind in ('transfer_in', 'transfer_out'):
            fields.update(amount=fields['valuation_amount'], currency=fields['valuation_currency'])
    if cost_value is not None:
        part = component(fields['quantity'], _decimal(cost_value, optional=True, field='Total acquisition cost'), cost_currency)
        if 'purchase_origin' in cost:
            part['purchase_origin'] = cost['purchase_origin']
        if cost.get('quality') == 'estimated' and cost_value:
            part.update(quality='estimated', source=cost.get('source') or 'Supplied transaction')
        fields['costs'] = (part,)
    elif has_cost and fields['quantity'] != event.quantity:
        raise DataError('Adjust the individual lot quantities before changing this balance.')
    charges = [replace(c, amount=_decimal(v, optional=True, field=label), currency=cur) for c,v,cur,label in fee_fields]
    fields['charges_known'] = all(c.amount is not None for c in charges)
    fields['charges'] = tuple(c for c in charges if c.amount != 0)
    fields['asset_charges'] = parse_asset_fees(fee_units)
    fields['sequence'] = parse_order(order)
    if fields.get('valuation_amount') is not None:
        fields['valuation_quality'] = 'estimated' if fields['estimated'] else 'recorded'
        fields['valuation_source'] = event.valuation_source or 'Supplied transaction'
    else:
        fields.update(valuation_quality='recorded', valuation_source='')
    return fields


def asset_fee_fields(event, snapshot, key):
    names = position_names(snapshot.holdings, account='always')
    asset_fees = []
    for i, charge in enumerate(event.asset_charges):
        st.caption('Fee paid from '+names.get(charge.position_id, charge.position_id))
        amount = st.text_input(tr('Fee units'), value=str(charge.quantity), key=key+'asset_fee'+str(i))
        asset_fees.append((charge.position_id, amount, 'Fee units'))
    if names and st.checkbox(tr('Additional fee paid in units'), key=key+'extra_asset_fee'):
        payer = st.selectbox(tr('Fee holding'), list(names), format_func=names.get, key=key+'fee_payer')
        amount = st.text_input(tr('Additional fee units'), key=key+'extra_units')
        asset_fees.append((payer, amount, 'Additional fee units'))
    return asset_fees


def parse_asset_fees(inputs):
    from portfolio_app.interface.views.history.history_ui import _decimal
    charges = []
    for position, raw, label in inputs:
        amount = _decimal(raw, field=label)
        if amount:
            charges.append(AssetCharge(position, amount))
    return tuple(charges)


def render_noncash_form(directory, journal, revision, snapshot, book, event, key, *, editing, return_key, reviewing=False):
    from dataclasses import replace
    from uuid import uuid4
    from portfolio_app.ledger.history_commands import correct_transaction, save_history
    from portfolio_app.ledger.security_history import append_evidence
    from portfolio_app.interface.views.history.history_ui import _history_action
    form = st.container()
    label = tr('Save and review') if reviewing else tr('Save changes') if editing else tr('Save transaction')
    save = transaction_actions(label, key, return_key, revision, snapshot.revision, reviewing=reviewing)
    try:
        with form:
            fields = noncash_fields(event, snapshot, book, key)
        candidate = (correct_transaction(book, event.id, **fields) if editing else
                     append_evidence(book, (replace(event, id=uuid4().hex, **fields),)))
        if save:
            expected = st.session_state.pop(key+'submitted_revision')
            save_history(directory, candidate, expected_journal_revision=expected[0], expected_holdings_revision=expected[1])
            _history_action(return_key, 'review' if reviewing else 'list')
            rerun_after_dialog_edit()
    except (DataError, ValueError) as exc:
        (form.error if save else form.caption)(str(exc))
