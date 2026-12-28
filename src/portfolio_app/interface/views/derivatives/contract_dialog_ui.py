"""One planning editor for held and eligible futures products."""
from dataclasses import replace
from uuid import uuid4

import streamlit as st

from portfolio_app.derivatives.derivative_market import contract_product_label, product_label
from portfolio_app.derivatives.strategy_policy import Product
from portfolio_app.interface.shared.language import localized_dialog, option_labels, tr
from portfolio_app.interface.shared.planning_labels import planning_category_labels
from portfolio_app.interface.shared.render_sections import render_sections
from portfolio_app.portfolio.holdings import DataError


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
    if adding:
        p = _new_product(p, key, currency)
        if p is None:
            return None
    if p.product:
        categories = planning_category_labels(allocation) if allocation else {}
        if adding and not categories:
            raise DataError('Save categories before adding a planning product.')
        if p.listed:
            data = listings({p.product}, wait_for_margin=adding, key=key)
            if data is None:
                return None
        key += p.product
        primary = st.container()
        advanced = st.expander(tr('Advanced settings'), key=key+'advanced')
        if p.listed:
            advanced.caption(f'{currency} {p.multiplier:g} / '+tr('point'))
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
            selected = st.selectbox(tr('Adjustable expiry'), held, format_func=labels.get, key=key+'expiry',
                                    index=held.index(selected) if selected in held else 0)
        primary = st.container()
        advanced = st.expander(tr('Advanced settings'), key=key+'advanced')
    eligible = p.eligible
    if not manual:
        management = advanced.radio(tr('Quantity management'), ['Fixed quantity', 'Optimizer managed'],
                                   index=int(p.eligible), format_func=option_labels(), horizontal=True, key=key+'adjust',
                                   help=tr('Only optimizer-managed quantities may change in a recommendation.'))
        eligible = management == 'Optimizer managed'
    compact = adding and eligible and not manual
    if compact:
        margin_field, low, high = primary.columns(3)
        target_field, fee_field = advanced.columns(2)
    else:
        target_field, margin_field = primary.columns(2)
        fee_field = advanced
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
        a, b = advanced.columns(2)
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
        with advanced:
            planning_estimate(contract, sides, key)
    if p.product and not p.bucket:
        raise DataError('Choose a category')
    if not priced:
        raise DataError('No settlement for this maturity. Enter a planning price in Futures targets.')
    if p.product and not margin:
        raise DataError('Enter an initial margin per contract.')
    return replace(p, target=target, margin=margin, fee=fee, position=selected, eligible=eligible)


def contract_dialog(reserve, state, allocation, currency, select, scope, commit, *, manual, category, starting, embedded):
    selected = st.session_state[select]
    adding = selected is None
    # A fast reopen can deliver the previous editor's widget state after Cancel.
    draft = st.session_state.setdefault(select+'_draft', uuid4().hex)
    if adding:
        product = Product('candidate:'+draft, eligible=not manual)
    else:
        product = next((p for p in reserve.products if p.id == selected), None)
        if not product:
            st.session_state.pop(select)
            st.session_state.pop(select+'_draft', None)
            return
    key = select+'_'+product.id+'_'+draft
    positions = [i for i, b in state.positions.items() if b.spec.investment_id == product.id]
    held = [i for i in positions if state.positions[i].quantity]

    def close():
        for field in (select, select+'_draft', key+'confirm'):
            st.session_state.pop(field, None)

    def show():
        if not adding:
            if product.product:
                st.subheader(product_label(product.product, listed=product.listed))
            elif positions:
                st.subheader(contract_product_label(state.positions[(held or positions)[-1]].contract))
        st.caption(scope + (' · '+tr('Planning only') if product.product else ''))
        if starting:
            st.caption(tr('Saving adds this strategy to managed strategies.'))
        sections = render_sections(key, 'fields', 'feedback', 'actions')
        changed = None
        with sections['fields']:
            try:
                changed = _product(product, key, held, state, allocation, currency,
                                   manual=manual, adding=adding, category=category)
            except DataError as error:
                sections['feedback'].info(tr(str(error)))
        with sections['actions'], st.container(horizontal=True, vertical_alignment='center'):
            if st.session_state.get(key+'confirm'):
                st.button(tr('Back'), key=key+'back', on_click=st.session_state.pop, args=(key+'confirm', None))
                if not st.button(tr('Remove planning contract'), key=key+'remove', type='primary'):
                    return
                products = tuple(p for p in reserve.products if p.id != selected)
            else:
                save = st.button(tr('Save contract'), key=key+'save', type='primary', disabled=changed is None)
                if st.button(tr('Cancel'), key=key+'cancel'):
                    close()
                    st.rerun()
                if product.product:
                    st.button(tr('Remove'), key=key+'ask', icon=':material/delete:',
                              on_click=st.session_state.__setitem__, args=(key+'confirm', True))
                if not save or changed is None:
                    return
                products = (*reserve.products, changed) if adding else tuple(
                    changed if p.id == selected else p for p in reserve.products)
        try:
            commit(replace(reserve, products=products))
        except DataError as error:
            sections['feedback'].warning(tr(str(error)))
            return
        close()
        st.rerun()

    if embedded:
        show()
    else:
        localized_dialog('Contract settings', width='large', on_dismiss=close)(show)()
