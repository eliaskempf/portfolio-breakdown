"""Reviewable, atomic option operations in Positions."""

from dataclasses import replace
from datetime import date, datetime, timedelta
from uuid import uuid4

import streamlit as st

from portfolio_app.interface.shared.language import option_labels, tr
from portfolio_app.interface.views.derivatives.option_expiry_ui import days_remaining, expiry_title, listed_expiry
from portfolio_app.interface.views.derivatives.option_legs_ui import leg_controls, remove_leg
from portfolio_app.interface.views.derivatives.option_underlying_ui import choose_underlying
from portfolio_app.ledger.account_journal import (
    Event,
    OptionEvent,
    append_event,
    effective_events,
    record_options,
    replay,
    save_journal,
)
from portfolio_app.ledger.option_commands import allocate_charges, deliver
from portfolio_app.ledger.options import OptionFill, OptionSeries, execution_cash
from portfolio_app.market.option_market import NY, YahooOptions, chain_series
from portfolio_app.performance.option_performance import fund_strategy
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.workspace.workspace_lock import workspace_lock


def uid():
    return uuid4().hex


def _expiries(listing, key):
    """One date lookup per symbol and New York date, including during draft edits."""
    cache_key = key + 'lookup'
    cache = st.session_state.get(cache_key, {})
    today = datetime.now(NY).date()
    if cache.get('listing') != listing or cache.get('date') != today:
        cache = {'listing': listing, 'date': today, 'chains': {}}
        st.session_state[cache_key] = cache
        try:
            cache['remaining'] = days_remaining(YahooOptions().expiries(listing), today)
        except Exception as exc:
            cache['error'] = str(exc)
    if not cache.get('remaining'):
        st.warning(cache.get('error') or tr('No matching standard contracts.'))
        if st.button(tr('Retry lookup')):
            st.session_state[cache_key] = {}
            st.rerun()
        return None
    return cache


def _chain(cache, expiry):
    """Share chains across legs. Bound the cache to the maximum supported leg count."""
    chains = cache['chains']
    if expiry not in chains:
        if len(chains) >= 24:
            del chains[next(iter(chains))]
        try:
            chains[expiry] = YahooOptions().chain(cache['listing'], expiry), ''
        except Exception as exc:
            chains[expiry] = None, str(exc)
    chain, error = chains[expiry]
    if chain is None:
        st.warning(error or tr('No matching standard contracts.'))
        if st.button(tr('Retry lookup')):
            del chains[expiry]
            st.rerun()
    return chain


def leg_editor(
    holdings,
    currency,
    key,
    *,
    offline,
    directory=None,
    net=False,
    simulation=False,
    contracts_only=False,
    mode_box=st,
):
    """Signed quantities and premiums per share. Any template can be edited."""
    aid, listing, listed = choose_underlying(
        holdings,
        key,
        directory,
        listed_available=currency == 'USD' and not offline,
        simulation=simulation,
        compact=contracts_only,
        mode_box=mode_box,
    )
    legs, individual, calendar = leg_controls(key)
    first = 1 if individual else None
    if listed:
        cache = _expiries(listing, key) if listing and aid else None
        expiry = listed_expiry(cache['remaining'], key + 'listed_expiry_' + listing, leg=first) if cache else None
        if not listing or not aid:
            st.selectbox(expiry_title(first), [], disabled=True, placeholder=tr('Choose an underlying first'))
    else:
        st.session_state.setdefault(key + 'expiry', date.today() + timedelta(days=365))
        day = st.date_input(expiry_title(first), key=key + 'expiry')
        if not day:
            return []
        expiry = day.isoformat()
    multiplier, style, settlement = 100, 'american', 'physical'
    if not listed:
        with st.expander(tr('Contract terms · standard 100')):
            st.session_state.setdefault(key + 'units', 100)
            multiplier = st.number_input(tr('Units per contract'), 1, 1000000, key=key + 'units')
            style = st.selectbox(
                tr('Exercise'),
                ['american', 'european'],
                key=key + 'style',
                format_func=lambda v: tr('American') if v == 'american' else tr('European'),
            )
            settlement = st.selectbox(
                tr('Settlement'),
                ['physical', 'cash'],
                key=key + 'settle',
                format_func=lambda v: tr('Delivery') if v == 'physical' else tr('Cash'),
            )
    if not contracts_only:
        st.caption(tr('Buy + / sell − · premium per unit'))
    rows = []
    series_by_date = {}
    awaiting_expiry = False
    for i, leg in enumerate(legs, 1):
        qty = leg.quantity
        prefix = leg.prefix(key)
        stamp = expiry
        if individual and i > 1:
            if not expiry:
                hint = tr('Choose an underlying first') if not listing else tr('Choose the first expiry')
                st.selectbox(expiry_title(i), [], disabled=True, placeholder=hint)
            elif listed:
                dates = cache['remaining']
                if calendar:
                    dates = {day: n for day, n in dates.items() if day != expiry}
                stamp = listed_expiry(dates, prefix + 'expiry_' + listing, leg=i)
            else:
                day = st.date_input(
                    expiry_title(i), None if calendar else date.fromisoformat(expiry),
                    key=prefix + 'date',
                )
                stamp = day.isoformat() if day else None
                if calendar and stamp == expiry:
                    st.info(tr('Select a different expiry for the second leg.'))
                    stamp = None
        if listed and stamp:
            chain = _chain(cache, stamp)
            if chain is None:
                return []
        # Reserve the action column even when the only leg cannot be removed.
        columns = st.columns([1, 1, 1, 1.2, 0.7], vertical_alignment='bottom')
        if len(legs) > 1:
            remove_leg(columns[-1], key, legs, i - 1, listing, listed, individual)
        if contracts_only:
            side, d, a, b = columns[:4]
            st.session_state.setdefault(prefix + 'side', 'Buy' if qty > 0 else 'Sell')
            direction = side.selectbox(
                f'{tr("Side")} {i}', ['Buy', 'Sell'], format_func=option_labels(), key=prefix + 'side'
            )
            qty = abs(qty)
        else:
            a, b, d, e = columns[:4]
        label = tr("Call or put") if contracts_only else tr("Right")
        st.session_state.setdefault(prefix + 'right', leg.right)
        right = a.selectbox(
            f'{label} {i}',
            ['call', 'put'],
            key=prefix + 'right',
            format_func=lambda value: tr('Call') if value == 'call' else tr('Put'),
        )
        if not stamp:
            awaiting_expiry = True
            # Sides, ratios and option rights do not require market data.
            b.selectbox(f'{tr("Strike")} {i}', [], disabled=True, placeholder=tr('Choose an expiry first'))
            c = None
        elif listed:
            if (stamp, right) not in series_by_date:
                series_by_date[stamp, right] = chain_series(chain, listing, aid, stamp, right)
            series = series_by_date[stamp, right]
            if not series:
                raise DataError(tr('No matching standard contracts.'))
            c = b.selectbox(
                f'{tr("Strike")} {i}',
                series,
                index=None,
                format_func=lambda c: str(c.strike),
                key=prefix + 'series' + listing + stamp + right,
            )
        else:
            strike = b.number_input(
                f'{tr("Strike")} {i}',
                min_value=0.0,
                value=float(100 + leg.strike_rank * 10) if simulation else None,
                format='%.4f',
                key=prefix + 'strike',
            )
            c = (
                OptionSeries(aid, listing, currency, stamp, strike, right, multiplier, style, settlement)
                if listing and aid and strike
                else None
            )
        qty_key = prefix + 'contracts'
        if contracts_only:
            st.session_state.setdefault(qty_key, qty)
        quantity = d.number_input(
            f'{tr("Contracts")} {i}',
            min_value=1 if contracts_only else None,
            value=None if contracts_only else qty,
            step=1,
            key=qty_key,
        )
        if contracts_only and quantity and direction == 'Sell':
            quantity = -quantity
        premium = (
            None
            if net or contracts_only
            else e.number_input(
                f'{tr("Premium")} {i}',
                min_value=0.0,
                value=10.0 / i if simulation else None,
                format='%.4f',
                key=prefix + 'premium',
            )
        )
        rows.append((c, quantity, premium, 'open'))
    if awaiting_expiry or (listed and any(c is None for c, *_ in rows)):
        return []
    return rows


def _open_changes(legs, action, net):
    rows = []
    for leg in legs:
        b = leg.balance
        st.write(b.contract.label, f'× {b.quantity}')
        a, d = st.columns(2)
        qty = a.number_input(
            tr('Signed change'), value=-b.quantity if action in ('Close', 'Roll') else 0, step=1, key=action + b.id
        )
        price = (
            None
            if net
            else d.number_input(
                tr('Fill price'), min_value=0.0, value=None, format='%.4f', key=action + b.id + 'price'
            )
        )
        if qty:
            effect = 'open' if qty * b.quantity > 0 else 'close' if abs(qty) <= abs(b.quantity) else 'reverse'
            if action in ('Close', 'Roll') and effect != 'close':
                raise DataError(tr('Use Adjust to add or reverse.'))
            rows.append((b.contract, qty, price, effect))
    return rows


def _charges(key):
    a, b = st.columns(2)
    return a.number_input(tr('Fees'), min_value=0.0, key=key + 'fee'), b.number_input(
        tr('Taxes'), min_value=0.0, key=key + 'tax'
    )


def review(directory, snapshot, revision, before, journal, strategy, *, adding=False):
    state = replay(journal)
    key = strategy.account_id, strategy.currency
    st.markdown(tr('**Review changes**'))
    account = next(a for a in journal.accounts if a.id == strategy.account_id)
    st.write(' · '.join((strategy.name, account.name, strategy.currency)))
    previous = next((s for s in before.option_strategies if s.id == strategy.id), None)
    for change in strategy.funding:
        if not previous or change not in previous.funding:
            st.write(change.date, tr('Allocated capital'), str(change.amount))
    events = journal.events[len(before.events) :]
    contracts = {c.id: c for c in journal.option_series}
    for event in events:
        if isinstance(event, OptionEvent):
            net_cash = execution_cash(event, contracts)
            st.write(event.date, tr('Net cash'), str(net_cash), strategy.currency, event.value_date)
            st.dataframe(
                [
                    {
                        tr('Contract'): contracts[f.contract_id].label,
                        tr('Action'): (tr('Buy') if f.quantity > 0 else tr('Sell'))
                        if adding
                        else tr(f.effect),
                        tr('Contracts'): abs(f.quantity) if adding else f.quantity,
                        tr('Units per contract'): contracts[f.contract_id].multiplier,
                        tr('Fill price'): None if f.price is None else str(f.price),
                        tr('Fees'): str(f.fee),
                        tr('Taxes'): str(f.tax),
                    }
                    for f in event.fills
                ],
                hide_index=True,
            )
            if event.fills[0].effect == 'replace_out':
                for f in event.fills:
                    c = contracts[f.contract_id]
                    st.write(c.label, c.revision, tr('Units per contract'), c.multiplier)
            if event.transfer_pending:
                st.warning(tr('Missing share transfer price.'))
            if event.cover_price is not None:
                st.write(tr('Confirmed simultaneous cover at this price'), str(event.cover_price))
            if event.delivery_id:
                book, record = next(
                    (book, r)
                    for book in journal.securities
                    for r in book.records
                    if r.id == event.delivery_id
                )
                st.write(
                    tr('Strike') if event.transfer_pending else tr('Share transfer price'),
                    str(record.price),
                    book.position_id,
                    event.notice_date,
                )
                c = contracts[event.fills[0].contract_id]
                st.write(
                    tr('Share delivery'),
                    -event.fills[0].quantity * c.multiplier * (1 if c.right == 'call' else -1),
                    '@',
                    str(c.strike),
                )
        elif event.kind == 'receive':
            st.write(event.date, tr('Post cash'), str(replay(before).pending[event.reference].amount))
        elif event.kind == 'cash_open':
            st.write(event.date, tr('Actual opening cash'), str(event.amount))
    prior = replay(before)
    st.write(tr('Posted cash'), str(prior.cash.get(key, 0)), '→', str(state.cash.get(key, 0)))
    if state.pending:
        st.write(
            tr('Pending cash'),
            str(sum(p.amount for p in state.pending.values() if (p.account_id, p.currency) == key)),
        )
    if strategy.funding:
        st.write(tr('Allocated capital'), str(sum(x.amount for x in strategy.funding)))
    actions = st.container(horizontal=True)
    if actions.button(tr('Save transaction'), type='primary'):
        with workspace_lock(directory):
            if read_snapshot(directory / 'holdings.csv').revision != snapshot.revision:
                raise DataError(tr('Holdings changed. Review again.'))
            save_journal(directory, journal, revision)
        st.session_state.update(
            option_requested=strategy.id, option_saved=True, option_return_to_positions=True
        )
        if adding:
            from portfolio_app.interface.views.positions.position_ui import _clear_editor

            _clear_editor()
            st.session_state.positions_workflow_request = 'Options'
        st.session_state.pop('option_review', None)
        st.rerun()
    if adding:
        return actions
    if actions.button(tr('Cancel')):
        st.session_state.pop('option_review', None)
        st.rerun()


def _resolve(journal, holdings, legs, strategy, day, extra, key):
    leg = st.selectbox(tr('Contract'), legs, format_func=lambda x: x.balance.contract.label)
    b = leg.balance
    c = b.contract
    modes = {'expire': tr('Expired worthless')}
    if c.settlement == 'physical':
        modes['deliver'] = tr('Exercise / assignment')
    else:
        modes['settle'] = tr('Cash settlement')
    key += b.id
    mode = st.radio(tr('Confirmed outcome'), list(modes), format_func=modes.get, horizontal=True)
    if mode == 'deliver':
        count = st.number_input(tr('Contracts'), 1, abs(b.quantity), abs(b.quantity))
        ref = st.number_input(
            tr('Share transfer price'), key=key + 'transfer', min_value=0.0, value=None, format='%.4f'
        )
        notice = st.date_input(tr('Notice date'), None, max_value=date.today())
        cover = b.quantity * (1 if c.right == 'call' else -1) < 0 and st.checkbox(
            tr('Confirmed simultaneous cover at this price')
        )
        position, start, old = '', None, ''
        if not cover:
            items = {
                r.position_id: f'{r.name} · {r.account} · {r.shares}'
                for r in holdings.loc[holdings.id.eq(c.underlying_id)].itertuples()
            }
            if not items:
                st.info(tr('Add the underlying holding first. Use zero shares if opening it through delivery.'))
                return None
            position = st.selectbox(tr('Delivery holding'), list(items), format_func=items.get)
            book = next((b for b in journal.securities if b.position_id == position), None)
            if book and book.active:
                from portfolio_app.ledger.security_history import selected_events

                match = {
                    e.id: f'{e.date} · {e.kind} {e.quantity} · {e.gross}'
                    for e in selected_events(book)
                    if e.date == day and e.kind in ('buy', 'sell')
                }
                if match:
                    choices = {'': tr('New delivery'), **match}
                    old = st.selectbox(tr('Link existing trade'), list(choices), format_func=choices.get)
            else:
                start = st.date_input(tr('Shares confirmed on'), None)
        fee, tax = _charges(key)
        if st.button(tr('Review transaction')):
            return deliver(
                journal,
                strategy.id,
                c.id,
                count,
                day,
                ref,
                holdings=holdings,
                position_id=position,
                opening_date=start.isoformat() if start else '',
                notice_date=notice.isoformat() if notice else '',
                fee=fee,
                tax=tax,
                cover=cover,
                security_id=old,
                **extra,
            )
    else:
        amount = (
            0
            if mode == 'expire'
            else st.number_input(tr('Settlement per unit'), key=key + 'settled', min_value=0.0, value=None)
        )
        fee, tax = _charges(key)
        if st.button(tr('Review transaction')):
            return record_options(
                journal,
                (
                    OptionEvent(
                        uid(),
                        day,
                        'option_trade',
                        strategy_id=strategy.id,
                        account_id=strategy.account_id,
                        currency=strategy.currency,
                        fills=(OptionFill(c.id, -b.quantity, amount, mode, fee, tax),),
                        **extra,
                    ),
                ),
            )


def _amend(journal, strategy):
    events = [
        e
        for e in effective_events(journal)
        if isinstance(e, OptionEvent)
        and e.strategy_id == strategy.id
        and not e.delivery_id
        and e.cover_price is None
        and not e.fills[0].effect.startswith('replace_')
    ]
    if not events:
        return
    contracts = {c.id: c for c in journal.option_series}
    event = st.selectbox(
        tr('Correct execution'),
        events,
        format_func=lambda e: f'{e.date} · {e.reference or e.id[:6]} · {execution_cash(e, contracts)}',
    )
    allocate = event.net_premium is not None and st.toggle(
        tr('Supply individual fill prices'), key='split' + event.id
    )
    values = []
    for i, f in enumerate(event.fills):
        st.write(contracts[f.contract_id].label, tr(f.effect))
        a, b, d, e = st.columns(4)
        q = a.number_input(tr('Contracts'), value=f.quantity, step=1, key=f'{event.id}q{i}')
        price = (
            b.number_input(
                tr('Fill price'),
                value=float(f.price) if f.price is not None else None,
                format='%.4f',
                key=f'{event.id}p{i}',
            )
            if f.price is not None or allocate
            else None
        )
        fee = d.number_input(tr('Fees'), value=float(f.fee), key=f'{event.id}f{i}')
        tax = e.number_input(tr('Taxes'), value=float(f.tax), key=f'{event.id}t{i}')
        values.append((q, price, fee, tax))
    net = None if allocate else event.net_premium
    if net is not None:
        net = st.number_input(tr('Net premium'), value=float(net), key='net' + event.id)
    if st.button(tr('Review correction')):
        if any(f.quantity * v[0] <= 0 for f, v in zip(event.fills, values)):
            raise DataError(tr('Check the trade direction.'))
        fills = tuple(
            OptionFill(f.contract_id, q, p, f.effect, fee, tax) for f, (q, p, fee, tax) in zip(event.fills, values)
        )
        corrected = replace(event, id=uid(), replaces=event.id, fills=fills, net_premium=net)
        if allocate and execution_cash(corrected, contracts) != execution_cash(event, contracts):
            raise DataError(tr('Individual prices and charges must reconcile to recorded cash.'))
        return append_event(journal, corrected)


def edit_trade(directory, journal, state, snapshot, allocation, strategy, result, action, key, offline):
    legs = [leg for leg in result.legs if leg.balance.quantity] if result else []
    if action == 'Transfer':
        from portfolio_app.ledger.option_commands import attribute_delivery

        choices = [
            e
            for e in effective_events(journal)
            if isinstance(e, OptionEvent) and e.strategy_id == strategy.id and e.transfer_pending
        ]
        event = st.selectbox(
            tr('Share delivery'), choices, format_func=lambda e: f'{e.date} · {e.fills[0].contract_id}'
        )
        price = st.number_input(
            tr('Share transfer price'), value=None, min_value=0.0, format='%.4f', key=key + event.id
        )
        if st.button(tr('Review correction')):
            return attribute_delivery(journal, event.id, price), strategy
        return None, None
    if action == 'Correct':
        return _amend(journal, strategy), strategy
    day = st.date_input(tr('Effective date'), date.today(), max_value=date.today(), key=key + 'day')
    stamp = day.isoformat()
    if action == 'Terms':
        b = st.selectbox(
            tr('Contract'), [leg.balance for leg in legs], format_func=lambda x: x.contract.label
        )
        old = b.contract
        revision = st.text_input(tr('New deliverable revision')).strip()
        strike = st.number_input(tr('Strike'), value=float(old.strike), format='%.4f', key=b.id + 'strike')
        units = st.number_input(tr('Units per contract'), 1, value=old.multiplier, key=b.id + 'units')
        quantity = st.number_input(tr('Contracts'), value=b.quantity, key=b.id + 'count')
        if st.button(tr('Review transaction')):
            c = replace(old, strike=strike, multiplier=units, revision=revision, provider_symbol='')
            fills = (
                OptionFill(old.id, -b.quantity, 0, 'replace_out'),
                OptionFill(c.id, quantity, 0, 'replace_in'),
            )
            event = OptionEvent(
                uid(),
                stamp,
                'option_trade',
                strategy_id=strategy.id,
                account_id=strategy.account_id,
                currency=strategy.currency,
                fills=fills,
            )
            return record_options(
                journal, (event,), series=() if any(x.id == c.id for x in journal.option_series) else (c,)
            ), strategy
        return None, None
    if action == 'Capital':
        suggestion = result.initial_debit if not strategy.funding else None
        amount = st.number_input(
            tr('Allocate + / release −'), key=key + 'capital', value=float(suggestion) if suggestion else None
        )
        if st.button(tr('Review allocation')):
            candidate = fund_strategy(journal, strategy.id, stamp, amount)
            return candidate, next(s for s in candidate.option_strategies if s.id == strategy.id)
        return None, None
    if action == 'Receive':
        pending = [x for x in state.pending.values() if x.strategy_id == strategy.id]
        item = st.selectbox(
            tr('Pending cash'), pending, format_func=lambda x: f'{x.due_date} · {x.amount} {x.currency}'
        )
        if item and st.button(tr('Confirm posting')):
            return append_event(
                journal,
                Event(
                    uid(),
                    stamp,
                    'receive',
                    account_id=strategy.account_id,
                    currency=strategy.currency,
                    reference=item.id,
                ),
            ), strategy
        return None, None
    with st.expander(tr('Settlement date and reference')):
        due = st.date_input(tr('Deferred cash date'), None, min_value=day, key=key + 'due')
        reference = st.text_input(tr('Broker reference'), key=key + 'ref').strip()
    extra = dict(value_date=due.isoformat() if due else '', reference=reference)
    if action == 'Resolve':
        return _resolve(journal, snapshot.holdings, legs, strategy, stamp, extra, key), strategy
    currency = strategy.currency
    net = st.toggle(tr('One net premium for all legs'), key=key + 'net')
    total = (
        st.number_input(tr('Credit + / debit − before charges'), value=None, key=key + 'total')
        if net
        else None
    )
    rows = _open_changes(legs, action, net)
    if action == 'Roll' or action == 'Adjust' and (not legs or st.checkbox(tr('Add new legs'))):
        additions = leg_editor(
            snapshot.holdings, currency, key, directory=directory, offline=offline, net=net
        )
        if not additions:
            return None, None
        rows.extend(additions)
    fee, tax = _charges(key)
    if not st.button(tr('Review transaction'), type='primary'):
        return None, None
    if (
        not rows
        or any(not c or not qty or not net and not price for c, qty, price, _ in rows)
        or net
        and total is None
    ):
        raise DataError(tr('Enter complete terms, quantities and actual premiums.'))
    if action == 'Roll' and not any(effect == 'close' for _, _, _, effect in rows):
        raise DataError(tr('Select a leg to close.'))
    return trade_candidate(journal, strategy, rows, stamp, total, fee, tax, extra)


def trade_candidate(journal, strategy, rows, stamp, total, fee, tax, extra, *, new=False, capital=None):
    fills = allocate_charges(
        [OptionFill(c.id, qty, price, effect) for c, qty, price, effect in rows], fee, tax
    )
    event = OptionEvent(
        uid(),
        stamp,
        'option_trade',
        strategy_id=strategy.id,
        account_id=strategy.account_id,
        currency=strategy.currency,
        fills=fills,
        net_premium=total,
        **extra,
    )
    known = {c.id for c in journal.option_series}
    candidate = record_options(
        journal,
        (event,),
        series=tuple(c for c, *_ in rows if c.id not in known),
        strategies=(strategy,) if new else (),
    )
    if capital:
        candidate = fund_strategy(candidate, strategy.id, stamp, capital)
        strategy = next(s for s in candidate.option_strategies if s.id == strategy.id)
    return candidate, strategy
