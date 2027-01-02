"""Task-specific editors for the shared planning policy."""
from collections import Counter
from dataclasses import replace
from datetime import date
from hashlib import sha256

import streamlit as st

from portfolio_app.derivatives.planning_contracts import bind_recorded, strategy_category
from portfolio_app.derivatives.strategy_cash import strategy_members
from portfolio_app.derivatives.derivative_market import contract_product_label, product_label
from portfolio_app.derivatives.strategy_policy import (
    FILE, Band, Product, Reserve, load_policy, save_policy, validate,
)
from portfolio_app.exposure.exposure_targets import load_exposure_targets
from portfolio_app.interface.shared.currency_display import reporting_currency
from portfolio_app.interface.shared.language import format_message, option_labels, tr
from portfolio_app.interface.shared.list_ui import ListColumn, render_list
from portfolio_app.interface.views.derivatives.contract_dialog_ui import contract_dialog
from portfolio_app.interface.views.derivatives.strategy_rules_ui import edit_rules
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.storage import revision


def _select(label, options, value, key):
    return st.selectbox(label, list(options), index=list(options).index(value), format_func=options.get, key=key)


def _collateral(reserve, key):
    today = date.today()
    day = st.date_input(tr('Effective date'), today, max_value=today, key=key+'date',
                        help=tr('Earlier rates are kept. Saving for an existing date replaces that version.')).isoformat()
    band = reserve.band(day) or Band(day, .2, .25, .3)
    left, middle, right = st.columns(3)
    minimum = left.number_input(tr('Minimum (%)'), value=100.*band.minimum, min_value=0., key=key+day+'min')
    target = middle.number_input(tr('Target (%)'), value=100.*band.target, min_value=0., key=key+day+'goal')
    upper = right.number_input(tr('Upper (%)'), value=None if band.upper is None else 100.*band.upper,
                               min_value=0., placeholder=tr('No limit'), key=key+day+'high')
    updated = Band(day, minimum/100, target/100, None if upper is None else upper/100)
    with st.expander(tr('Collateral policy history')):
        from portfolio_app.interface.shared.language import display_date
        st.dataframe([{
            tr('Effective date'): display_date(date.fromisoformat(b.effective)),
            tr('Minimum (%)'): 100 * b.minimum,
            tr('Target (%)'): 100 * b.target,
            tr('Upper (%)'): None if b.upper is None else 100 * b.upper,
        } for b in reversed(reserve.bands)], hide_index=True, width='stretch')
        st.caption(tr('A new date changes the policy from that day onward. Saving the same date replaces that version. '
                      'P&L / target uses the target in effect each day. See Strategy coverage for available cash, '
                      'Cash & financing for cash movements and Settlement history for settlements.'))
    return reserve.with_band(updated) if reserve.band(day) is None or replace(band, effective=day) != updated else reserve


def release_options():
    return {'keep': tr('Keep'), 'upper': tr('Above upper, restore target'), 'target': tr('Release above target')}


def _funding(current, key):
    a, b = st.columns(2)
    with a:
        partial = _select(tr('Partial funding'), {'allow': tr('Allow'), 'minimum': tr('Require minimum'),
                          'target': tr('Require target')}, current.partial, key+'gate')
    with b:
        release = _select(tr('Excess cash'), release_options(), current.release, key+'excess')
    order = st.number_input(tr('Funding order'), min_value=0, value=current.order, key=key+'order',
                            help=tr('Lower numbers take priority when only one threshold can be met.'))
    band = current.band(date.today().isoformat())
    if release == 'upper' and (not band or band.upper is None):
        st.caption(tr('Set an upper limit in Collateral to enable this rule.'))
    return replace(current, partial=partial, release=release, order=order)


def _quantity_limits(product: Product) -> str:
    if not product.eligible:
        return '—'

    def span(low, high):
        if high is None:
            return format_message('{count} or more', count=low)
        if low == high:
            return str(low)
        if low == 0:
            return format_message('Up to {count}', count=high)
        return format_message('{low} to {high}', low=low, high=high)

    low, high, minimum = product.lower, product.upper, product.minimum_size
    if minimum == 1:
        return span(low, high)
    # A minimum size excludes small positions but can still allow zero.
    if high is None and 0 <= low < minimum:
        if low == 0:
            return format_message('0 or at least {count}', count=minimum)
        return span(minimum, high)
    choices = []
    if low <= -minimum:
        choices.append(span(low, min(product.highest, -minimum)))
    if low <= 0 <= product.highest:
        choices.append('0')
    if product.highest >= minimum:
        choices.append(span(max(low, minimum), high))
    return (' ' + tr('or') + ' ').join(choices)


def _product_name(p, names):
    return product_label(p.product, listed=p.listed) if p.product else names[p.id]


def _rule_labels(reserves, labels, names):
    products = {}
    pinned = {}
    for reserve in reserves:
        if reserve.id not in labels:
            raise DataError('Strategy membership changed. Review the futures targets.')
        for p in reserve.products:
            if not p.product and p.id not in names:
                raise DataError('Strategy membership changed. Review the futures targets.')
            scope = ' · ' + labels[reserve.id] if len(reserves) > 1 else ''
            products[p.id] = _product_name(p, names) + scope
            if p.expiry:
                pinned[p.id] = p.expiry
    # Distinguish two explicitly pinned series only when their names collide.
    counts = Counter(products.values())
    for key, expiry in pinned.items():
        if counts[products[key]] > 1:
            products[key] += ' · ' + expiry
    return products


def _contracts(reserve, names, state, key, *, manual):
    held = {p.id: [i for i, v in state.positions.items() if v.spec.investment_id == p.id and v.quantity]
            for p in reserve.products}
    labels = {p.id: _product_name(p, names) for p in reserve.products}

    def current(p):
        if len(held[p.id]) > 1:
            return state.positions[p.position].quantity if p.position in held[p.id] else None
        return state.positions[held[p.id][0]].quantity if held[p.id] else 0

    rows = [dict(id=p.id, name=labels[p.id], held=current(p),
                 target=tr('Follow holdings') if p.target is None else str(p.target),
                 mode=tr('Optimizer managed' if p.eligible else 'Fixed quantity'),
                 limits=_quantity_limits(p)) for p in reserve.products]
    columns = [ListColumn('name', tr('Product')), ListColumn('held', tr('Current quantity'), numeric=True, decimals=0),
               ListColumn('target', tr('Target'))]
    if not manual:
        columns.append(ListColumn('mode', tr('Management')))
    if any(p.eligible for p in reserve.products):
        columns.append(ListColumn('limits', tr('Limits')))
    select = key+'selection'
    render_list(rows, columns, key=key+'table', context=key, title=tr('Contracts'),
                on_open=lambda event: st.session_state.__setitem__(select, event['id']))
    st.button(tr('Add contract') if manual else tr('Add eligible contract'), key=key+'add', icon=':material/add:',
              on_click=st.session_state.__setitem__, args=(select, None))
    return select


def _leverage(targets, policy, key, *, first_setup):
    preferred = targets.multiple if targets else policy.multiple
    lower, upper = policy.lower, policy.upper
    if first_setup and targets:
        lower, upper = max(0., preferred-.05), preferred+.05
    st.caption(tr('Equity exposure' if targets and targets.universe == 'equity' else 'Market exposure')
               +' / '+tr('Portfolio net equity'))
    if targets:
        st.button(tr('Edit exposure mix'), type='tertiary', icon=':material/arrow_forward:',
                  on_click=st.session_state.update, kwargs={'exposure_target_mode': 'Exposure targets'})
    a, b, c = st.columns(3)
    lower = a.number_input(tr('Lower leverage'), value=float(lower), min_value=0., key=key+'low')
    preferred = b.number_input(tr('Preferred leverage'), value=float(preferred), min_value=0.,
                               disabled=bool(targets), key=key+'multiple'+str(preferred),
                               help=tr('Edit the saved multiple in Exposure mix.') if targets else None)
    upper = c.number_input(tr('Upper leverage'), value=float(upper), min_value=0., key=key+'high',
                           help=tr('The optimizer prefers this range but may go outside it.'))
    maximum = st.number_input(tr('Hard maximum'), min_value=0., value=float(preferred) if policy.ceiling else policy.maximum,
                              placeholder=tr('No limit'), key=key+'maximum',
                              help=tr('Reject recommendations above this multiple, even when no alternative fits.'))
    return replace(policy, lower=lower, upper=upper, multiple=preferred, ceiling=False, maximum=maximum)


def _validate_targets(candidate, journal, state):
    validate(candidate)
    existing = {(i.spec.account_id, i.contract.product, i.contract.expiry) for i in state.positions.values()}
    active = {(i.spec.account_id, i.contract.product) for i in state.positions.values() if i.quantity}
    planned = set()
    automatic = set()
    members = {i.id: i.account_id for i in journal.investments}
    for reserve in candidate.reserves:
        account = next((members[i.id] for i in reserve.products if i.id in members), None)
        for product in reserve.products:
            if product.product:
                pair = account, product.product
                if pair in automatic or not product.expiry and (pair in planned or pair in active):
                    raise DataError('This product is already in the account. Edit its existing row.')
                if not product.expiry:
                    automatic.add(pair)
                planned.add(pair)
                identity = account, product.product, product.expiry
                if identity in existing:
                    raise DataError('Select each planned expiry only once.')
                existing.add(identity)
    if candidate.reserves and candidate.priority != 'off' and any(
            p.currency != candidate.currency for p in journal.investments
            if any(i.id == p.id for r in candidate.reserves for i in r.products)):
        st.warning(tr('Combined planning needs matching settlement and reporting currencies.'))


def _editor_key(directory, rev, journal_revision, context, section):
    scope = directory, rev, journal_revision, context, section
    return 'futures_editor_'+sha256(repr(scope).encode()).hexdigest()[:16]


def edit_contract(directory, journal, journal_revision, state, allocation, policy, rev, reserve, select, *,
                  parent_key=None, embedded=False):
    if select not in st.session_state:
        return
    name, members = strategy_members(journal)[reserve.id]
    first = next(i for i in journal.investments if i.id == members[0])
    account = next(a.name for a in journal.accounts if a.id == first.account_id)
    scope = f'{name} · {account} · {first.currency}'
    sizing = st.session_state[parent_key+'sizing'] if parent_key else policy.sizing
    starting = not policy.reserve(reserve.id)

    def commit(updated):
        # Merge this contract into the saved policy, never the other unsaved page controls.
        reserves = (*policy.reserves, updated) if starting else tuple(
            updated if r.id == updated.id else r for r in policy.reserves)
        removed = {p.id for p in reserve.products} - {p.id for p in updated.products}
        if any(removed.intersection(rule.products) for rule in policy.rules):
            raise DataError('This contract is still used in Advanced rules.')
        candidate = replace(policy, reserves=reserves, sizing=sizing if not rev else policy.sizing)
        candidate = candidate.preserve_history(policy)
        _validate_targets(candidate, journal, state)
        if revision(directory/'account-journal.json') != journal_revision:
            raise DataError('Account records changed. Reopen this review.')
        if candidate == policy and rev:
            return
        save_policy(directory, candidate, rev)
        if parent_key:
            # The new revision resets widget keys. Restore the page's pending choices once.
            st.session_state['futures_editor_return'] = (
                directory, journal_revision, candidate, st.session_state[parent_key+'managed'],
                sizing, reserve.id, 'Contracts',
            )

    contract_dialog(reserve, state, allocation, first.currency, select, scope, commit,
                    manual=sizing == 'manual', category=strategy_category(journal, state, reserve.id),
                    starting=starting, embedded=embedded)


def held_settings(directory, journal, journal_revision, state, allocation, identity, instance):
    # A position is already in a dialog. Use its body and scope drafts to this opening.
    from portfolio_app.interface.shared.input_cache import cached_input, file_stamp
    try:
        policy, rev = cached_input('held_contract_policy', file_stamp(directory/FILE),
                                   lambda: load_policy(directory), immutable=True)
    except DataError:
        return None
    if not policy.reserves:
        return None
    groups = strategy_members(journal)
    policy = bind_recorded(policy, groups, state)
    reserve = next((r for r in policy.reserves if identity in groups.get(r.id, ('', ()))[1]
                    and any(p.id == identity for p in r.products)), None)
    if not reserve:
        return None
    select = _editor_key(directory, rev, journal_revision, instance, identity)

    def render_editor():
        edit_contract(directory, journal, journal_revision, state, allocation, policy, rev, reserve, select, embedded=True)

    return select, render_editor


def _editor(directory, journal, journal_revision, state, allocation, initial, rev, key, section):
    policy = initial
    active = None
    groups = strategy_members(journal)
    accounts = {a.id: a.name for a in journal.accounts}
    items = {i.id: i for i in journal.investments}
    names = {i.id: i.name for i in journal.investments}
    for balance in state.positions.values():
        if balance.spec.investment_id in names:
            names[balance.spec.investment_id] = contract_product_label(balance.contract)
    labels = {}
    for i, (name, members) in groups.items():
        first = items[members[0]]
        labels[i] = f'{name} · {accounts[first.account_id]} · {first.currency}'
    if section == 'Funding':
        priority = _select(tr('Contribution priority'), {'off': tr('Off'), 'minimum': tr('Minimum first'),
            'target': tr('Target first'), 'proportional': tr('Proportional'), 'release': tr('Releases only')},
            policy.priority, key+'priority')
        policy = replace(policy, priority=priority)
        if not policy.reserves:
            st.caption(tr('Choose managed strategies in Futures targets.'))
            return policy
        selected = [r.id for r in policy.reserves]
        if set(selected) - labels.keys():
            raise DataError('Strategy membership changed. Review the futures targets.')
        view = 'Funding'
    else:
        managed = [r.id for r in policy.reserves if r.id in labels]
        sizing = policy.sizing
        default_view = 'Contracts'
        resume = st.session_state.pop('futures_editor_return', None)
        if resume and resume[:3] == (directory, journal_revision, policy):
            managed, sizing, active, default_view = resume[3:]
        left, right = st.columns([3, 2])
        selected = left.multiselect(tr('Managed strategies'), list(labels), format_func=labels.get,
                                    default=managed, key=key+'managed')
        modes = {'manual': tr('Manual'), 'advisory': tr('Advisory'), 'dynamic': tr('Dynamic')}
        sizing = right.radio(tr('Position sizing'), list(modes), format_func=modes.get, horizontal=True,
                             index=list(modes).index(sizing), key=key+'sizing')
        policy = replace(policy, sizing=sizing)
        if sizing != 'manual':
            if st.button(tr('Portfolio leverage'), key=key+'leverage', icon=':material/arrow_forward:',
                         on_click=st.session_state.update, kwargs={'exposure_target_mode': 'Portfolio leverage'}):
                return policy
        view = st.segmented_control(tr('Strategy settings'), ['Contracts', 'Collateral', 'Advanced rules'],
                                    required=True, default=default_view,
                                    format_func=tr, key=key+'view') if selected else None
    reserves = []
    for identity in selected:
        previous = policy.history(identity)
        current = previous or Reserve(identity, (Band(date.today().isoformat(), .2, .25, .3),), ())
        if section != 'Funding':
            old = {p.id: p for p in current.products}
            members = tuple(old.get(i, Product(i)) for i in groups[identity][1])
            current = replace(current, products=members+tuple(p for p in current.products if p.product))
        reserves.append(current)
    if view == 'Advanced rules':
        # Rule saves, like contract saves, leave pending page edits alone.
        if set(selected) != {r.id for r in initial.reserves}:
            st.caption(tr('Rules use saved strategies. Save futures targets to update the available products.'))
        if initial.reserves:
            products = _rule_labels(initial.reserves, labels, names)

            def commit(rules):
                candidate = replace(initial, rules=rules)
                _validate_targets(candidate, journal, state)
                if revision(directory/'account-journal.json') != journal_revision:
                    raise DataError('Account records changed. Reopen this review.')
                save_policy(directory, candidate, rev)
                st.session_state['futures_editor_return'] = (
                    directory, journal_revision, candidate, selected, sizing, None, 'Advanced rules',
                )

            edit_rules(initial.rules, products, policy.currency, key, commit)
    elif selected:
        identity = selected[0] if len(selected) == 1 else st.selectbox(
            tr('Strategy'), selected, format_func=labels.get, key=key+'strategy',
            index=selected.index(active) if active in selected else 0)
        if len(selected) == 1:
            st.markdown('**'+groups[identity][0]+'**')
        index = selected.index(identity)
        current = reserves[index]
        group_key = key+identity
        if view == 'Collateral':
            current = _collateral(current, group_key)
        elif view == 'Funding':
            current = _funding(current, group_key)
        else:
            select = _contracts(current, names, state, group_key, manual=sizing == 'manual')
            edit_contract(directory, journal, journal_revision, state, allocation, initial, rev, current, select,
                          parent_key=key)
        reserves[index] = current
    if not selected and policy.rules:
        if not st.checkbox(tr('Remove group rules and stop managing all strategies'), key=key+'confirm_clear'):
            return policy
    return replace(policy, reserves=tuple(reserves), rules=policy.rules if selected else ())


def render_editor(directory, journal, state, allocation, journal_revision, *, section):
    try:
        policy, rev = load_policy(directory)
        targets, target_rev = load_exposure_targets(directory, allocation) if section == 'Portfolio leverage' else (None, None)
        key = _editor_key(directory, rev, journal_revision, target_rev, section)
        initial = policy if rev else replace(policy, currency=reporting_currency(), priority='minimum', sizing='advisory')
        # Every editor validates the complete policy, including newly opened products.
        initial = bind_recorded(initial, strategy_members(journal), state)
        if section == 'Portfolio leverage':
            candidate = _leverage(targets, initial, key, first_setup=rev is None)
        else:
            candidate = _editor(directory, journal, journal_revision, state, allocation, initial, rev, key, section)
        if not rev and not candidate.reserves and section == 'Futures targets':
            return
        candidate = candidate.preserve_history(policy)
        _validate_targets(candidate, journal, state)
        # Futures targets can save the new link itself. Other editors only
        # offer to save when their own settings have changed.
        baseline = policy if rev and section == 'Futures targets' else initial
        if candidate == baseline or candidate == policy:
            return
        label = {'Funding': 'Save funding settings', 'Portfolio leverage': 'Save leverage',
                 'Futures targets': 'Save futures targets'}[section]
        if st.button(tr(label), type='primary', key=key+'save',
                     help=tr('Changes planning settings only. No trades or transfers are recorded.')):
            if revision(directory/'account-journal.json') != journal_revision or (
                    section == 'Portfolio leverage' and revision(directory/'exposure-targets.json') != target_rev):
                raise DataError('Account records changed. Reopen this review.')
            save_policy(directory, candidate, rev)
            st.rerun()
    except DataError as error:
        st.info(tr(str(error)))
