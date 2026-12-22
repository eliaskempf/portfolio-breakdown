"""One editor for dated cash bands, accepted targets and recommendation rules."""
from dataclasses import replace
from datetime import date, timedelta
from uuid import uuid4

import streamlit as st

from portfolio_app.derivatives.strategy_cash import coverage, releases, snapshot, strategy_members
from portfolio_app.derivatives.strategy_policy import Band, Policy, Product, Reserve, Rule, load_policy, save_policy, validate
from portfolio_app.exposure.exposure_targets import load_exposure_targets
from portfolio_app.interface.shared.currency_display import reporting_currency
from portfolio_app.interface.shared.language import tr
from portfolio_app.interface.shared.list_ui import ListColumn, render_list
from portfolio_app.interface.shared.money import format_money
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.storage import revision


def _select(label, options, value, key):
    return st.selectbox(label, list(options), index=list(options).index(value), format_func=options.get, key=key)


def _product(p, key, held, state, allocation, new):
    selected = p.position
    if new:
        left, right = st.columns(2)
        code = left.text_input(tr('Product code'), p.product, key=key+'code')
        expiry = right.date_input(tr('Expiry'), date.fromisoformat(p.expiry) if p.expiry else
                                  date.today()+timedelta(days=90), key=key+'expiry')
        multiplier = left.number_input(tr('Currency per index point'), value=float(p.multiplier), min_value=0., key=key+'mult')
        mark = right.number_input(tr('Planning price'), value=float(p.mark), min_value=0., key=key+'price')
        categories = {b.id: b.name for b in allocation.buckets} if allocation else {}
        if not categories:
            raise DataError('Save categories before adding a planning product.')
        bucket = _select(tr('Category'), categories, p.bucket if p.bucket in categories else next(iter(categories)), key+'bucket')
        p = replace(p, product=code.strip(), expiry=expiry.isoformat(), multiplier=multiplier, mark=mark, bucket=bucket)
        if not p.product:
            raise DataError('Enter the new product code.')
    elif len(held) > 1:
        labels = {i: state.positions[i].contract.expiry for i in held}
        selected = _select(tr('Adjustable expiry'), labels, selected if selected in labels else held[0], key+'expiry')
    left, middle, right = st.columns(3)
    target = left.number_input(tr('Target contracts'), value=p.target, min_value=-10000, max_value=10000,
                               placeholder=tr('Use held'), step=1, key=key+'target',
                               help=tr('Signed whole contracts. Leave blank to use the current quantity.'))
    margin = middle.number_input(tr('Margin per contract'), value=float(p.margin), min_value=0., key=key+'margin')
    fee = right.number_input(tr('Fee per contract'), value=float(p.fee), min_value=0., key=key+'fee')
    eligible = st.toggle(tr('Allow sizing'), p.eligible, key=key+'adjust')
    if eligible:
        a, b = st.columns(2)
        lower = a.number_input(tr('Lowest quantity'), value=p.lower, min_value=-10000, max_value=10000, key=key+'lo',
                               help=tr('Negative limits permit shorts. A positive lower bound requires a long position.'))
        upper = b.number_input(tr('Highest quantity'), value=p.upper, min_value=-10000, max_value=10000, key=key+'hi')
        minimum = a.number_input(tr('Minimum size if held'), value=p.minimum_size, min_value=1, key=key+'size')
        preference = b.number_input(tr('Preference rank'), value=p.preference, key=key+'rank',
                                    help=tr('Lower ranks win ties after turnover.'))
        p = replace(p, lower=lower, upper=upper, minimum_size=minimum, preference=preference)
    return replace(p, target=target, margin=margin, fee=fee, position=selected, eligible=eligible)


def _reserve(current, name, members, names, state, allocation, key):
    today = date.today()
    initial = current.band(today.isoformat()) or Band(today.isoformat(), .2, .25, .3)
    with st.expander(name, expanded=True):
        effective = st.date_input(tr('Effective date'), today, max_value=today,
                                  key=key+'date', help=tr('A new date keeps earlier rates. The same date replaces that version.'))
        day = effective.isoformat()
        band = current.band(day) or initial
        if current.bands:
            st.caption(' · '.join(f'{b.effective}  {b.target:.2%}' for b in current.bands))
        a, b, c = st.columns(3)
        minimum = a.number_input(tr('Minimum (%)'), value=100.*band.minimum, min_value=0., key=key+day+'min')
        target = b.number_input(tr('Target (%)'), value=100.*band.target, min_value=0., key=key+day+'goal')
        upper = c.number_input(tr('Upper (%)'), value=None if band.upper is None else 100.*band.upper,
                               min_value=0., placeholder=tr('No limit'), key=key+day+'high')
        updated = Band(day, minimum/100, target/100, None if upper is None else upper/100)
        if current.band(day) is None or replace(band, effective=day) != updated:
            current = current.with_band(updated)
        with a:
            partial = _select(tr('Partial funding'), {'allow': tr('Allow'), 'minimum': tr('Require minimum'),
                              'target': tr('Require target')}, current.partial, key+'gate')
        with b:
            release = _select(tr('Excess cash'), {'keep': tr('Keep'), 'upper': tr('Above upper, restore target'),
                              'target': tr('Release above target')}, current.release, key+'excess')
        order = c.number_input(tr('Funding order'), min_value=0, value=current.order, key=key+'order',
                               help=tr('Lower numbers take priority when only one threshold can be met.'))
        if release == 'upper' and upper is None:
            st.caption(tr('Without an upper limit this release rule stays inactive.'))
        existing = {p.id: p for p in current.products}
        products = []
        for identity in members:
            held = [i for i, v in state.positions.items() if v.spec.investment_id == identity and v.quantity]
            label = names[identity]
            st.markdown(label)
            products.append(_product(existing.get(identity, Product(identity)), key+identity, held, state, allocation, False))
        extras = [p for p in current.products if p.product]
        count = st.number_input(tr('Additional planning products'), min_value=0, value=len(extras), key=key+'count',
                                help=tr('Unopened contracts use manual prices. No trades are recorded.'))
        for index in range(count):
            draft = key+'new'+str(index)
            product = extras[index] if index < len(extras) else Product(
                st.session_state.setdefault(draft+'identity', 'candidate:'+uuid4().hex), eligible=True)
            product = _product(product, draft, [], state, allocation, True)
            names[product.id] = product.product
            products.append(product)
    return replace(current, products=tuple(products), partial=partial, release=release, order=order)


def _rules(saved, labels, key, unit):
    count = st.number_input(tr('Quantity rules'), min_value=0, value=len(saved), key=key+'rules',
                            help=tr('Apply a group minimum to the positive long exposure gap before rounding.'))
    result = []
    for index in range(count):
        rule = saved[index] if index < len(saved) else Rule((), 1)
        prefix = key+'rule'+str(index)
        with st.container(border=True):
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


def _editor(directory, journal, state, allocation, policy, key):
    unit = reporting_currency()
    groups = strategy_members(journal)
    accounts = {a.id: a.name for a in journal.accounts}
    items = {i.id: i for i in journal.investments}
    names = {i.id: i.name for i in journal.investments}
    labels = {}
    for i, (name, members) in groups.items():
        first = items[members[0]]
        labels[i] = f'{name} · {accounts[first.account_id]} · {first.currency}'
    selected = st.multiselect(tr('Managed strategies'), list(labels), format_func=labels.get,
                              default=[r.id for r in policy.reserves if r.id in labels], key=key+'managed')
    left, right = st.columns(2)
    with left:
        priority = _select(tr('Contribution priority'), {'off': tr('Off'), 'minimum': tr('Minimum first'),
            'target': tr('Target first'), 'proportional': tr('Proportional'), 'release': tr('Releases only')},
            policy.priority, key+'priority')
    with right:
        sizing = _select(tr('Position sizing'), {'manual': tr('Manual'), 'advisory': tr('Advisory'),
                          'dynamic': tr('Dynamic')}, policy.sizing, key+'sizing')
    if priority == 'off':
        st.caption(tr('Cash routing is off. Coverage remains available under Futures.'))
    elif selected:
        st.caption(tr('Category targets apply to capital after the target reserve. Plan transfers only after settlement.'))
    multiple, lower, upper, ceiling = policy.multiple, policy.lower, policy.upper, policy.ceiling
    if sizing != 'manual':
        targets, _ = load_exposure_targets(directory, allocation)
        if targets:
            multiple = targets.multiple
            st.caption(tr('Uses saved exposure targets') + f' · {multiple:g}×')
        a, b, c = st.columns(3)
        lower = a.number_input(tr('Lower leverage'), value=float(lower if policy.reserves else max(0, multiple-.05)),
                               min_value=0., key=key+'low')
        multiple = b.number_input(tr('Preferred leverage'), value=float(multiple), min_value=0., disabled=bool(targets),
                                  key=key+'multiple'+str(targets.multiple if targets else ''))
        upper = c.number_input(tr('Upper leverage'), value=float(upper if policy.reserves else multiple+.05),
                               min_value=0., key=key+'high')
        ceiling = st.toggle(tr('Never exceed preferred leverage'), ceiling, key=key+'ceiling')
    reserves = tuple(_reserve(policy.history(i) or Reserve(i, (), ()), labels[i], groups[i][1],
                              names, state, allocation, key+i) for i in selected)
    products = {p.id: names[p.id] for r in reserves for p in r.products}
    rules = _rules(policy.rules, products, key, unit) if products else ()
    return Policy(reserves, priority, sizing, multiple, lower, upper, ceiling, rules, unit).preserve_history(policy)


def render_editor(directory, journal, state, allocation, journal_revision):
    try:
        policy, rev = load_policy(directory)
        from hashlib import sha256
        key = 'futures_editor_'+sha256(repr((directory, rev, journal_revision)).encode()).hexdigest()[:16]
        candidate = _editor(directory, journal, state, allocation, policy, key)
        validate(candidate)
        if candidate.reserves and candidate.priority != 'off' and any(
                p.currency != candidate.currency for p in journal.investments
                if any(i.id == p.id for r in candidate.reserves for i in r.products)):
            st.caption(tr('Combined planning needs matching settlement and reporting currencies.'))
        if candidate == policy:
            return
        if st.toggle(tr('Review futures targets'), key=key+'review'+sha256(repr(candidate).encode()).hexdigest()[:10]):
            st.caption(tr('Saving changes planning settings only. Existing trades and allocations stay unchanged.'))
            names = {i.id: i.name for i in journal.investments}
            for r in candidate.reserves:
                st.write(' · '.join(f'{p.product or names[p.id]}  {p.target if p.target is not None else tr("Use held")}'
                                    for p in r.products))
            if st.button(tr('Save futures targets'), type='primary', key=key+'save'):
                if revision(directory/'account-journal.json') != journal_revision:
                    raise DataError('Account records changed. Reopen this review.')
                save_policy(directory, candidate, rev)
                st.rerun()
    except DataError as error:
        st.info(tr(str(error)))


def render_coverage(directory, journal, state, valued, key):
    if not journal.investments:
        return
    try:
        policy, _ = load_policy(directory)
        pools, accounts = snapshot(journal, state, valued, policy, date.today().isoformat())
        if pools:
            targets = {p.reserve.id: coverage(p, {l.spec.id: l.saved for l in p.legs}) for p in pools}
            now = releases(pools, accounts, targets, automate=False)
            later = releases(pools, accounts, targets, conditional=True, automate=False)
            for p in pools:
                i = p.reserve.id
                unit = p.account[1]
                st.markdown(p.name + ' · ' + next(a.name for a in journal.accounts if a.id == p.account[0]))
                st.caption(tr('Strategy value')+' '+format_money(p.equity/100, unit)+' · '+tr('Usable cash')+' '+format_money(p.cash/100, unit))
                rows = []
                for label, level, release in [(tr('Held'), coverage(p, {}), now[i]), (tr('After trades'), targets[i], later[i])]:
                    if rows and level.matches:
                        continue
                    rows.append(dict(name=label, gross=level.gross/100, ratio=100*level.usable/level.gross if level.gross else None,
                                     minimum=level.to_minimum/100, target=level.to_target/100, excess=level.excess/100,
                                     release=release/100))
                columns = [ListColumn('name', unit), ListColumn('gross', tr('Gross notional'), numeric=True),
                           ListColumn('ratio', tr('Cash (%)'), numeric=True), ListColumn('minimum', tr('To minimum'), numeric=True),
                           ListColumn('target', tr('To target'), numeric=True), ListColumn('excess', tr('Above upper'), numeric=True),
                           ListColumn('release', tr('Releasable'), numeric=True)]
                render_list(rows, columns, key=key+i+'cash', context=key, title=tr('Strategy collateral'))
                account = accounts[p.account]
                if issue := targets[i].issue or account.issue:
                    st.caption(tr(issue))
                if account.pending:
                    st.caption(tr('Pending payments prevent releases.'))
    except DataError as error:
        st.info(tr(str(error)))
    st.button(tr('Edit futures targets'), key=key+'policy', on_click=st.session_state.update,
              kwargs={'main_tabs': 'Rebalance', 'rebalance_tabs': 'Targets', 'exposure_target_mode': 'Futures targets'})
