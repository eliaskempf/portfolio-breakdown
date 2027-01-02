"""Reviewed option lifecycle commands. Return immutable journal candidates for one save."""

from dataclasses import replace
from uuid import uuid4

from portfolio_app.derivatives.derivative_types import ZERO, decimal, money
from portfolio_app.ledger.account_journal import OptionEvent, append_event, effective_events, replay
from portfolio_app.ledger.options import OptionFill
from portfolio_app.ledger.security_history import SecurityEvent, append_evidence, selected_events
from portfolio_app.portfolio.holdings import DataError


def allocate_charges(fills, fee=ZERO, tax=ZERO):
    """Split group charges by absolute units. Round cumulative shares to conserve cents."""
    total = sum(abs(f.quantity) for f in fills)
    fee, tax = money(fee), money(tax)
    if not total or min(fee, tax) < 0:
        raise DataError('Enter fills and nonnegative charges.')
    prior_fee = prior_tax = ZERO
    result, count = [], 0
    for fill in fills:
        count += abs(fill.quantity)
        fees, taxes = money(fee * count / total), money(tax * count / total)
        result.append(replace(fill, fee=fill.fee + fees - prior_fee, tax=fill.tax + taxes - prior_tax))
        prior_fee, prior_tax = fees, taxes
    return tuple(result)


def _delivery(contract, fill):
    direction = 1 if contract.right == 'call' else -1
    units = -fill.quantity * direction * contract.multiplier
    return units, contract.strike + direction * fill.price


def validate_deliveries(journal, events, contracts):
    """Reject detached option/stock corrections and duplicate booked deliveries."""
    links = {e.id: (b, e) for b in journal.securities for e in selected_events(b) if e.source == 'option_delivery'}
    seen = set()
    for event in events:
        if not isinstance(event, OptionEvent):
            continue
        if event.reference:
            key = event.scope_id, event.reference
            if key in seen:
                raise DataError('Duplicate option execution reference.')
            seen.add(key)
        if not event.delivery_id and event.cover_price is None:
            continue
        fill = event.fills[0]
        contract = contracts.get(fill.contract_id)
        if not contract:
            raise DataError('Unknown option series.')
        units, price = _delivery(contract, fill)
        if event.cover_price is not None:
            if units >= 0 or price != event.cover_price:
                raise DataError('Simultaneous cover must offset a share sale at the recorded price.')
            continue
        pair = links.pop(event.delivery_id, None)
        if pair is None:
            raise DataError('Missing or duplicated share delivery.')
        book, record = pair
        if (
            book.account_id != event.account_id
            or book.instrument_id != contract.underlying_id
            or record.kind != ('buy' if units > 0 else 'sell')
            or record.quantity != abs(units)
            or record.date != event.date
            or record.value_date != event.value_date
            or price != record.price
            or record.currency != event.currency
            or record.charges
        ):
            raise DataError('Share delivery differs from its option event.')
    if links:
        raise DataError('Resolve the linked share delivery together with its option event.')


def deliver(
    journal,
    strategy_id,
    contract_id,
    count,
    day,
    reference_price,
    *,
    holdings=None,
    position_id='',
    opening_date='',
    notice_date='',
    fee=ZERO,
    tax=ZERO,
    cover=False,
    reference='',
    value_date='',
    security_id='',
):
    """Exchange stock at a reviewed transfer price and book the difference from strike on the option.

    A confirmed simultaneous cover has no residual stock. The cover and strike cash
    net to the same signed option transfer, with the cover price retained as evidence.
    """
    from portfolio_app.ledger.history_commands import book_for, proposed_journal
    from portfolio_app.ledger.security_history import recorded_balance

    balance = replay(journal, as_of=day).options.get((strategy_id, contract_id))
    if type(count) is not int or count <= 0 or balance is None or count > abs(balance.quantity):
        raise DataError('Select open contracts for this delivery.')
    strategy, contract = balance.strategy, balance.contract
    pending = reference_price is None
    if pending and cover:
        raise DataError('A simultaneous cover requires the actual cover price.')
    # Until attribution is supplied the broker strike is the actual share
    # execution. No strategy return can be inferred from this allocation.
    price = contract.strike if pending else decimal(reference_price, 'Share transfer price')
    if price <= 0:
        raise DataError('Confirm a positive share transfer price.')
    premium = (price - contract.strike) * (1 if contract.right == 'call' else -1)
    long = balance.quantity > 0
    fill = OptionFill(contract.id, -count if long else count, premium, 'exercise' if long else 'assign', fee, tax)
    units, _ = _delivery(contract, fill)
    event = OptionEvent(
        uuid4().hex,
        day,
        'option_trade',
        strategy_id=strategy.id,
        fills=(fill,),
        account_id=strategy.account_id,
        currency=strategy.currency,
        reference=reference,
        notice_date=notice_date,
        value_date=value_date,
        transfer_pending=pending,
        cover_price=price if cover else None,
        delivery_id='' if cover else security_id or uuid4().hex,
    )
    opening = next(
        (
            e
            for e in effective_events(journal)
            if e.kind == 'cash_open' and e.account_id == strategy.account_id and e.currency == strategy.currency
        ),
        None,
    )
    if strategy.account_id and (not opening or day < opening.date or day == opening.date and opening.source != 'confirmed_zero_start'):
        raise DataError('Delivery needs a prior linked cash opening.')
    if money(price * units) != price * units or money(contract.strike * units) != contract.strike * units:
        raise DataError('Use transfer and strike totals in whole cents.')
    if cover:
        if units >= 0:
            raise DataError('A simultaneous cover requires delivery of shares to the counterparty.')
        return append_event(journal, event)
    if holdings is None:
        raise DataError('Choose a matching share holding for delivery.')
    selected = holdings.loc[holdings.position_id.eq(position_id) & holdings.id.eq(contract.underlying_id)]
    if len(selected) != 1:
        raise DataError('Choose the exact underlying holding.')
    row = selected.iloc[0]
    book = book_for(journal, row)
    if book.active and not book.account_id and all(e.kind in ('opening', 'checkpoint') for e in selected_events(book)):
        # Delivery identifies the broker explicitly. No prior payment can move accounts.
        book = replace(book, account_id=strategy.account_id)
    if book.active and book.account_id != strategy.account_id:
        raise DataError('Select a holding linked to this broker account.')
    if book.active and any(e.kind in ('opening', 'checkpoint') and e.date >= day for e in selected_events(book)):
        raise DataError('Confirm the share balance date before delivery.')
    if not book.active:
        if book.records:
            raise DataError('Resolve pending share history first.')
        stamp = row.get('holdings_confirmed_on', '') or opening_date
        quantity, costs = recorded_balance(row, None)
        if not stamp or stamp >= day or any(part.get('date', '') > stamp for part in costs):
            raise DataError('Confirm the share balance date before delivery.')
        start = SecurityEvent(
            uuid4().hex,
            'opening',
            stamp,
            quantity=quantity,
            costs=costs if quantity else (),
            source='holding_snapshot',
        )
        book = replace(append_evidence(book, (start,)), account_id=strategy.account_id, active_ids=(start.id,))
    record = SecurityEvent(
        event.delivery_id,
        'buy' if units > 0 else 'sell',
        day,
        quantity=abs(units),
        price=price,
        currency=contract.currency,
        charges_known=True,
        source='option_delivery',
        value_date=value_date,
    )
    if security_id:
        # Reuse an existing strike-price execution without duplicating cash.
        old = next((e for e in selected_events(book) if e.id == security_id), None)
        if (
            not old
            or old.date != day
            or old.kind != record.kind
            or old.quantity != abs(units)
            or old.gross != contract.strike * abs(units)
            or old.currency != contract.currency
            or old.charges
            or not old.charges_known
            or old.value_date != value_date
        ):
            raise DataError('Only an exact, charge-free strike execution can be linked.')
        record = replace(record, id=uuid4().hex, replaces=old.id, sequence=old.sequence)
        event = replace(event, delivery_id=record.id)
    book = replace(
        append_evidence(book, (record,)),
        active_ids=tuple(i for i in book.active_ids if i != security_id) + (record.id,),
    )
    candidate = proposed_journal(journal, (book,), check_order=True)
    return append_event(candidate, event)


def attribute_delivery(journal, identity, transfer_price):
    """Replace both sides together. The broker strike cash and share count stay unchanged."""
    from portfolio_app.ledger.history_commands import replace_book

    event = next(
        (
            e
            for e in effective_events(journal)
            if isinstance(e, OptionEvent) and e.id == identity and e.transfer_pending
        ),
        None,
    )
    if not event:
        raise DataError('Select a pending share delivery.')
    fill = event.fills[0]
    contract = next(c for c in journal.option_series if c.id == fill.contract_id)
    units, strike = _delivery(contract, fill)
    price = decimal(transfer_price, 'Share transfer price')
    if price <= 0 or money(price * units) != price * units:
        raise DataError('Confirm a positive price and whole cents.')
    book, record = next(
        (b, r) for b in journal.securities for r in selected_events(b) if r.id == event.delivery_id
    )
    corrected = replace(record, id=uuid4().hex, replaces=record.id, price=price)
    active = tuple(corrected.id if i == record.id else i for i in book.active_ids)
    book = replace(append_evidence(book, (corrected,)), active_ids=active)
    premium = (price - strike) * (1 if contract.right == 'call' else -1)
    replacement = replace(
        event,
        id=uuid4().hex,
        replaces=event.id,
        transfer_pending=False,
        delivery_id=corrected.id,
        fills=(replace(fill, price=premium),),
    )
    return append_event(replace_book(journal, book), replacement)
