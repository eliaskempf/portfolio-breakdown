"""Task-specific editors for the shared planning policy."""
from dataclasses import replace
from datetime import date
from uuid import uuid4

import streamlit as st

from portfolio_app.derivatives.planning_contracts import bind_recorded, strategy_category
from portfolio_app.derivatives.strategy_cash import strategy_members
from portfolio_app.derivatives.derivative_market import contract_product_label, product_label
from portfolio_app.derivatives.strategy_policy import Band, Policy, Product, Reserve, Rule, load_policy, save_policy, validate
from portfolio_app.exposure.exposure_targets import load_exposure_targets
from portfolio_app.interface.shared.currency_display import reporting_currency
from portfolio_app.interface.shared.language import format_message, option_labels, tr
from portfolio_app.interface.shared.list_ui import ListColumn, render_list
from portfolio_app.interface.shared.planning_labels import planning_category_labels
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.storage import revision


def _select(label, options, value, key):
    return st.selectbox(label, list(options), index=list(options).index(value), format_func=options.get, key=key)


def _new_product(p, key, currency):
    from portfolio_app.derivatives.derivative_market import CATALOG
    options = {i: f'{i} · {spec.name}' for i, spec in CATALOG.items() if spec.currency == currency}
    options['Manual contract'] = tr('Manual contract')
    code = st.selectbox(tr('Futures product'), list(options), index=None, format_func=options.get, key=key+'code')
    if not code:
        return None
    if code != 'Manual contract':
        return replace(p, product=code, listed=True, multiplier=float(CATALOG[code].multiplier))
    code = st.text_input(tr('Product code'), key=key+'manual_code').strip()
    if not code:
        return None
    multiplier = st.number_input(tr('Currency per index point'), min_value=0., key=key+'mult')
    expiry = st.date_input(tr('Expiry'), value=None, key=key+'expiry')
    if not expiry:
        return None
    return replace(p, product=code, expiry=expiry.isoformat(), multiplier=multiplier)


def _product(p, key, held, state, allocation, currency, *, manual, adding, category):
    from portfolio_app.interface.views.derivatives.planning_listing_ui import listed_inputs, listings
    selected = p.position
    contract = None
    priced = True
    advanced = None
    if adding:
        p = _new_product(p, key, currency)
        if p is None:
            return None
    if p.product:
        categories = planning_category_labels(allocation) if allocation else {}
        if not categories:
            raise DataError('Save categories before adding a planning product.')
        if p.listed:
            data = listings({p.product}, wait_for_margin=adding)
            if data is None:
                return None
        key += p.product
        primary = st.container()
        advanced = st.expander(tr('Advanced settings'), key=key+'advanced')
        if p.listed:
            with advanced:
                result = listed_inputs(p, key, currency, data, required=primary)
            if result is None:
                return None
            p, contract, priced = result
        else:
            primary.caption(f'{p.product} · {p.expiry} · {currency} {p.multiplier:g} / '+tr('point'))
            mark = primary.number_input(tr('Planning price'), value=float(p.mark), min_value=0., format='%.4f',
                                        key=key+p.expiry+'price')
            p = replace(p, mark=mark)
        # Never silently replace a saved assignment, even after its category is deleted.
        default = category if adding else p.bucket
        index = list(categories).index(default) if default in categories else None
        owner = advanced if index is not None else primary
        bucket = owner.selectbox(tr('Category'), list(categories), format_func=categories.get, index=index,
                                 placeholder=tr('Choose a category'), key=key+'bucket',
                                 help=tr('Counts this contract’s planned market exposure toward this category.'))
        p = replace(p, bucket=bucket)
    else:
        if len(held) > 1:
            labels = {i: state.positions[i].contract.expiry for i in held}
            selected = _select(tr('Adjustable expiry'), labels, selected if selected in labels else held[0], key+'expiry')
        primary = st.container()
    details = advanced if advanced is not None else st.container()
    eligible = p.eligible
    if not manual:
        management = details.radio(tr('Quantity management'), ['Fixed quantity', 'Optimizer managed'],
                                   index=int(p.eligible), format_func=option_labels(), horizontal=True, key=key+'adjust',
                                   help=tr('Only optimizer-managed quantities may change in a recommendation.'))
        eligible = management == 'Optimizer managed'
    compact = advanced is not None and eligible and not manual
    if compact:
        margin_field, low, high = primary.columns(3)
        target_field, fee_field = advanced.columns(2)
    else:
        if advanced is not None:
            target_field, margin_field = primary.columns(2)
            fee_field = advanced
        else:
            target_field, margin_field, fee_field = primary.columns(3)
        if eligible:
            low, high = primary.columns(2)
    target = target_field.number_input(tr('Target contracts'), value=p.target, min_value=-10000, max_value=10000,
                                       placeholder=tr('Follow holdings'), step=1, key=key+'target',
                                       help=tr('Signed whole contracts. Leave blank to use the current quantity.'))
    fee = fee_field.number_input(tr('Fee per contract'), value=float(p.fee), min_value=0., key=key+'fee')
    if eligible:
        lower = low.number_input(tr('Lowest quantity'), value=p.lower, min_value=-10000, max_value=10000, key=key+'lo',
                                 help=tr('Negative limits permit shorts. A positive lower bound requires a long position.'))
        upper = high.number_input(tr('Highest quantity'), value=p.upper, min_value=-10000, max_value=10000,
                                  placeholder=tr('Automatic'), key=key+'hi',
                                  help=tr('Leave blank to size from available funding and margin. Enter a cap to restrict this product.'))
        a, b = details.columns(2)
        minimum = a.number_input(tr('Minimum nonzero quantity'), value=p.minimum_size if p.minimum_size > 1 else None,
                                 min_value=2, max_value=10000, placeholder=tr('Any whole quantity'), key=key+'size',
                                 help=tr('Optional. Enter 2 to skip single contracts. Zero is still possible if the limits allow it.'))
        preference = p.preference
        if not manual:
            preference = b.number_input(tr('Preference rank'), value=p.preference, key=key+'rank',
                                        help=tr('Lower ranks win ties after turnover.'))
        p = replace(p, lower=lower, upper=upper, minimum_size=minimum or 1, preference=preference)
    if held:
        contract = state.positions[selected if selected in held else held[0]].contract
    initial = float(p.margin)
    if contract:
        from portfolio_app.interface.views.derivatives.margin_ui import planning_estimate, suggested_margin
        quantities = [state.positions[i].quantity for i in held] + [target or 0]
        if eligible and not manual:
            quantities.extend([p.lower, p.highest])
        sides = [sign for sign in (1, -1) if any(q*sign > 0 for q in quantities)] or [1, -1]
        if adding and not initial:
            initial = suggested_margin(contract, sides)
    margin = margin_field.number_input(tr('Initial margin per contract'), value=initial, min_value=0., key=key+'margin')
    if contract:
        with details:
            planning_estimate(contract, sides, key)
    if p.product and not p.bucket:
        raise DataError('Choose a category')
    if not priced:
        raise DataError('No settlement for this maturity. Enter a planning price in Futures targets.')
    if p.product and not margin:
        raise DataError('Enter an initial margin per contract.')
    return replace(p, target=target, margin=margin, fee=fee, position=selected, eligible=eligible)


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
    with st.expander(tr('Rate history')):
        for b in reversed(reserve.bands):
            high = '—' if b.upper is None else f'{b.upper:.2%}'
            st.write(f'{b.effective} · {b.minimum:.2%} / {b.target:.2%} / {high}')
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


def _planning_label(p):
    return product_label(p.product, listed=p.listed) + ' · ' + (p.expiry or tr('Next quarterly expiry'))


def _contracts(reserve, names, state, allocation, currency, key, *, manual, category, actions):
    held = {p.id: [i for i, v in state.positions.items() if v.spec.investment_id == p.id and v.quantity]
            for p in reserve.products}
    labels = {p.id: (_planning_label(p) if p.product else names[p.id])
              for p in reserve.products}
    # A target on an overlapping roll applies only to its adjustable expiry.
    for p in reserve.products:
        if len(held[p.id]) > 1 and p.position in held[p.id]:
            labels[p.id] += ' · ' + state.positions[p.position].contract.expiry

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
    adding = key+'new'
    selected = st.session_state.get(select)
    if selected not in labels and selected != adding:
        st.button(tr('Add contract') if manual else tr('Add eligible contract'), key=key+'add', icon=':material/add:',
                  on_click=st.session_state.__setitem__, args=(select, adding))
        return reserve
    actions.button(tr('Cancel'), key=key+'cancel', on_click=st.session_state.pop, args=(select, None))
    new = selected == adding
    if new:
        p = Product(st.session_state.setdefault(adding+'id', 'candidate:'+uuid4().hex), eligible=not manual)
    else:
        p = next(p for p in reserve.products if p.id == selected)
    if not new:
        st.markdown('**'+labels[selected]+'**')
        if p.product and st.checkbox(tr('Remove planning contract'), key=key+p.id+'remove'):
            return replace(reserve, products=tuple(i for i in reserve.products if i != p))
    changed = _product(p, key+p.id, held.get(p.id, []), state, allocation, currency,
                       manual=manual, adding=new, category=category)
    if changed is None:
        return reserve
    products = (*reserve.products, changed) if new else tuple(changed if i == p else i for i in reserve.products)
    return replace(reserve, products=products)


def _rules(saved, labels, key, unit):
    st.markdown('**'+tr('Quantity rules')+'**', help=tr('Apply a group minimum to the positive long exposure gap before rounding.'))
    count = st.session_state.get(key+'count', len(saved))
    st.button(tr('Add rule'), key=key+'add_rule', icon=':material/add:',
              on_click=st.session_state.__setitem__, args=(key+'count', count+1))
    result = []
    for index in range(count):
        rule = saved[index] if index < len(saved) else Rule((), 1)
        prefix = key+'rule'+str(index)
        with st.container(border=True):
            if st.checkbox(tr('Remove rule'), key=prefix+'remove'):
                continue
            ids = st.multiselect(tr('Products'), list(labels), format_func=labels.get,
                                 default=[i for i in rule.products if i in labels], key=prefix+'ids')
            a, b = st.columns(2)
            with a:
                condition = _select(tr('Desired futures notional'), {'always': tr('Always'), '>': '>', '>=': '≥'},
                                    rule.condition, prefix+'when')
                direction = _select(tr('Count'), {'long': tr('Long'), 'short': tr('Short'), 'gross': tr('Absolute')},
                                    rule.direction, prefix+'direction')
            threshold = b.number_input(tr('Threshold')+f' ({unit})', min_value=0., value=float(rule.threshold),
                                       disabled=condition == 'always', key=prefix+'trigger')
            minimum = b.number_input(tr('Required contracts'), min_value=1, value=rule.minimum, key=prefix+'minimum')
            result.append(Rule(tuple(ids), minimum, condition, threshold, direction))
    return tuple(result)


def _leverage(targets, policy, key):
    preferred = targets.multiple if targets else policy.multiple
    lower, upper = policy.lower, policy.upper
    if not policy.reserves and targets:
        lower, upper = max(0., preferred-.05), preferred+.05
    st.caption(tr('Equity exposure' if targets and targets.universe == 'equity' else 'Market exposure')
               +' / '+tr('Portfolio net equity'))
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


def _editor(journal, state, allocation, policy, key, section, actions):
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
        left, right = st.columns([2, 1])
        selected = left.multiselect(tr('Managed strategies'), list(labels), format_func=labels.get,
                                    default=[r.id for r in policy.reserves if r.id in labels], key=key+'managed')
        with right:
            sizing = _select(tr('Position sizing'), {'manual': tr('Manual'), 'advisory': tr('Advisory'),
                              'dynamic': tr('Dynamic')}, policy.sizing, key+'sizing')
        policy = replace(policy, sizing=sizing)
        if sizing != 'manual':
            if st.button(tr('Portfolio leverage'), key=key+'leverage', icon=':material/arrow_forward:',
                         on_click=st.session_state.update, kwargs={'exposure_target_mode': 'Exposure targets',
                                                                  'planning_exposure_section': 'Portfolio leverage'}):
                return policy
        view = st.segmented_control(tr('Strategy settings'), ['Contracts', 'Collateral', 'Advanced rules'],
                                    required=True, default='Contracts', format_func=tr, key=key+'view') if selected else None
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
        products = {p.id: labels[r.id] + ' · ' + (_planning_label(p) if p.product else names[p.id])
                    for r in reserves for p in r.products}
        policy = replace(policy, rules=_rules(policy.rules, products, key, policy.currency))
    elif selected:
        identity = selected[0] if len(selected) == 1 else st.selectbox(
            tr('Strategy'), selected, format_func=labels.get, key=key+'strategy')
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
            current = _contracts(current, names, state, allocation, items[groups[identity][1][0]].currency,
                                 group_key, manual=sizing == 'manual', actions=actions,
                                 category=strategy_category(journal, state, identity))
        reserves[index] = current
    if not selected and policy.rules:
        if not st.checkbox(tr('Remove group rules and stop managing all strategies'), key=key+'confirm_clear'):
            return policy
    return replace(policy, reserves=tuple(reserves), rules=policy.rules if selected else ())


def render_editor(directory, journal, state, allocation, journal_revision, *, section):
    from hashlib import sha256
    try:
        policy, rev = load_policy(directory)
        targets, target_rev = load_exposure_targets(directory, allocation) if section == 'Portfolio leverage' else (None, None)
        key = 'futures_editor_'+sha256(repr((directory, rev, journal_revision, target_rev, section)).encode()).hexdigest()[:16]
        initial = policy if rev else replace(policy, currency=reporting_currency(), priority='minimum', sizing='advisory')
        body = st.container()
        actions = st.container(horizontal=True, vertical_alignment='center')
        save = actions.container(width='content')
        if section == 'Portfolio leverage':
            with body:
                candidate = _leverage(targets, initial, key)
        else:
            if section == 'Futures targets':
                initial = bind_recorded(initial, strategy_members(journal), state)
            with body:
                candidate = _editor(journal, state, allocation, initial, key, section, actions)
        if not rev and not candidate.reserves and section == 'Futures targets':
            return
        candidate = candidate.preserve_history(policy)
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
        if candidate == policy or not rev and candidate == initial:
            return
        label = {'Funding': 'Save funding settings', 'Portfolio leverage': 'Save leverage',
                 'Futures targets': 'Save futures targets'}[section]
        if save.button(tr(label), type='primary', key=key+'save',
                       help=tr('Changes planning settings only. No trades or transfers are recorded.')):
            if revision(directory/'account-journal.json') != journal_revision or (
                    section == 'Portfolio leverage' and revision(directory/'exposure-targets.json') != target_rev):
                raise DataError('Account records changed. Reopen this review.')
            save_policy(directory, candidate, rev)
            st.rerun()
    except DataError as error:
        st.info(tr(str(error)))
