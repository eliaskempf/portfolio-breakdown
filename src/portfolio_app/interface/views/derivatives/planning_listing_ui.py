"""Public planning data, requested only for the products in the current view."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from time import monotonic

import streamlit as st

from portfolio_app.derivatives.derivative_market import CATALOG, make_contract
from portfolio_app.derivatives.planning_contracts import Listing, planning_listing
from portfolio_app.interface.shared.background_ui import status_fragment
from portfolio_app.interface.shared.language import tr
from portfolio_app.portfolio.holdings import DataError


@st.cache_resource
def _workers():
    return ThreadPoolExecutor(max_workers=4, thread_name_prefix='planning-listings')


@st.cache_resource(ttl=900, max_entries=len(CATALOG), show_spinner=False)
def _request(code):
    return _workers().submit(planning_listing, code)


def _retry(codes):
    failures = st.session_state['planning_listing_failures']
    for code in codes:
        failures[code] = 0.


def listings(codes, *, wait_for_margin=False, key='planning'):
    if not codes:
        return {}
    if not st.session_state.get('live_margin_data'):
        return st.session_state.get('offline_planning_listings', {})
    # Keep successful lookups shared. A transient failure only backs off this
    # session briefly, and the user can retry immediately without losing inputs.
    failures = st.session_state.setdefault('planning_listing_failures', {})
    now = monotonic()
    products = codes.intersection(CATALOG)
    tasks = {code: _request(code) for code in products if failures.get(code, 0.) <= now}

    def pending():
        from portfolio_app.interface.views.derivatives.margin_ui import _overnight
        margin_pending = wait_for_margin and _overnight(lambda _: None)[1]
        return margin_pending or any(not task.done() for task in tasks.values())

    if pending():
        @status_fragment()
        def waiting(poll):
            if not pending():
                st.rerun()
            st.caption(tr('Loading Eurex maturities and settlements…'))
            poll(.5)
        waiting()
        # A retry keeps the manual maturity and price fields mounted.
        if not products.intersection(failures) or any(
                code not in failures and not task.done() for code, task in tasks.items()):
            return None
    results = {}
    failed = []
    for code in sorted(products):
        task = tasks.get(code)
        results[code] = Listing(code, '', {})
        if task is None:
            failed.append(code)
        elif task.done():
            try:
                results[code] = task.result()
            except (DataError, OSError):
                _request.clear(code)
                failures[code] = monotonic() + 30
                failed.append(code)
            else:
                failures.pop(code, None)
    if failed:
        st.button(tr('Retry Eurex data')+' · '+', '.join(failed), key=key+'_retry_listings',
                  icon=':material/refresh:', on_click=_retry, args=(tuple(failed),))
    return results


def planning_data(policy, day):
    return listings({p.product for r in policy.reserves if r.band(day) for p in r.products
                     if p.listed and (not p.expiry or not p.mark)})


def listed_inputs(product, key, currency, data, *, required):
    """The first option follows the calendar. Specific dates pin only the planning series."""
    code = product.product
    spec = CATALOG.get(code)
    if not spec or spec.currency != currency or float(spec.multiplier) != product.multiplier:
        raise DataError('Review the listed product and settlement currency in Futures targets.')
    listing = data.get(code, Listing(code, '', {}))
    day = date.today().isoformat()
    nearest = listing.next_quarter(day)
    dates = sorted({d for d in listing.prices if d > day} | ({product.expiry} if product.expiry else set()))
    labels = {'': tr('Next quarterly expiry') + (' · ' + nearest if nearest else ' · ' + tr('Unavailable')),
              **{d: d for d in dates}, 'manual': tr('Manual maturity')}
    # Missing inputs must remain reachable without opening advanced settings.
    if (product.expiry or nearest) <= day:
        maturity = price = required
    else:
        maturity, price = st.columns(2)
    pinned = maturity.selectbox(tr('Planning maturity'), list(labels), format_func=labels.get,
                                index=list(labels).index(product.expiry), key=key+'series',
                                help=tr('Follows the next listed quarter until a position is opened. Select a date to pin it.'))
    if pinned == 'manual':
        chosen = maturity.date_input(tr('Manual maturity'), value=None, key=key+'date')
        if not chosen:
            return None
        pinned = chosen.isoformat()
    expiry = pinned or nearest
    if not expiry or expiry <= day:
        required.info(tr('Choose a future maturity or enter a verified date manually.'))
        return None
    quote = listing.settlement(expiry, day)
    override = product.mark if (product.expiry or product.mark_expiry) == expiry else 0
    if not quote and not override:
        price = required
    mark = price.number_input(tr('Planning price'), min_value=0., value=float(override) if override else None,
                              placeholder=f'{quote:.4f}'.rstrip('0').rstrip('.') if quote else tr('Enter price'), format='%.4f',
                              key=key+expiry+'price',
                              help=tr('Leave blank to follow the Eurex settlement. A manual price applies to this expiry only.'))
    if mark == 0:
        raise DataError('Enter a positive price or leave the field blank for the settlement.')
    if not mark and quote:
        price.caption(tr('Eurex settlement')+' · '+listing.day)
    contract = make_contract(code, expiry)
    product = replace(product, expiry=pinned, mark=mark or 0, mark_expiry=expiry if mark and not pinned else '')
    return product, contract, bool(mark or quote)
