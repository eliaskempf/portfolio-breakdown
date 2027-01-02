"""Portfolio-currency review and progressively disclosed cost conversion controls."""

from portfolio_app.interface.shared.language import format_message, tr
from portfolio_app.interface.shared.currency_display import reporting_currency
from decimal import Decimal
from hashlib import sha256

import pandas as pd
import streamlit as st
from portfolio_app.interface.shared.display_names import position_names
from portfolio_app.interface.shared.planning_labels import style_editor_labels

from portfolio_app.market.market_data import BackgroundPrices
from portfolio_app.performance.cost_basis import (FIELD, active_components, component, encode_components, estimate_missing,
    freeze_historical, opening_cost_row, resolve_cost, supplied_conversion)
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.portfolio_settings import REPORTING_CURRENCIES, load_settings, save_settings
from portfolio_app.workspace.storage import revision


# Compatibility import for position/cost editors; service construction is UI-free.
from portfolio_app.application import historical_for, valuation_requests


def reset_currency_views():
    from portfolio_app.interface.shared.state_lifecycle import transition
    transition(st.session_state, 'currency')
    st.session_state['currency_notice'] = 'Portfolio currency updated. Monetary planning inputs and previous plans have been cleared.'


def render_currency_dialog(directory, snapshot, settings, prices, historical):
    requested = st.session_state.get('currency_change_requested')
    if requested is None:
        return False

    def dismiss():
        st.session_state.pop('currency_change_requested', None)
        st.session_state.pop('currency_estimate_review', None)
        st.session_state.pop('currency_setting_choice', None)

    @st.dialog(tr('Change portfolio currency'), width='large', on_dismiss=dismiss)
    def review():
        from portfolio_app.portfolio.portfolio import prepare_portfolio
        from portfolio_app.portfolio.balances import patch_holdings
        from portfolio_app.portfolio.portfolio_settings import validate_currency_change
        target = st.segmented_control(tr('Portfolio currency'), REPORTING_CURRENCIES,
            default=requested if requested in REPORTING_CURRENCIES else settings.reporting_currency,
            required=True, key='currency_setting_choice')
        if target == settings.reporting_currency:
            if st.button(tr('Cancel currency change')):
                dismiss()
                st.rerun()
            return
        try:
            validate_currency_change(directory, target)
        except DataError as exc:
            st.error(str(exc))
            if st.button(tr('Cancel currency change')):
                dismiss()
                st.rerun()
            return
        with valuation_requests(prices, historical) as valuation_history:
            candidate = prepare_portfolio(snapshot.holdings, prices, reporting_currency=target, historical=valuation_history)
        held = candidate.loc[candidate.shares.gt(0)]
        from portfolio_app.performance.performance import cash_balance_only
        eligible = held.loc[~cash_balance_only(held)]
        missing = eligible.loc[eligible.cost_basis_reporting.isna()]
        st.write(f'{settings.reporting_currency} → {target}')
        st.caption(tr('Original purchases remain in their recorded currencies. Current values use current FX; gains need converted purchase costs.'))
        st.write(format_message('{sum} of {eligible_count} positions have comparable gains in {target}.',
            sum=eligible.unrealized_gain_reporting.notna().sum(), eligible_count=len(eligible), target=target))
        if len(eligible) < len(held):
            st.caption(tr('Cash balances without a recorded conversion basis are excluded from purchase-based performance. Their values still use current FX; FX gains and interest are not inferred.'))
        labels = position_names(missing)
        if not missing.empty:
            st.warning(format_message('{missing_count} positions have incomplete costs in {target} and will be excluded from gains. '
                'Their available current values still count.',
                missing_count=len(missing), target=target))
            table = missing[['name', 'performance_note']].rename(columns={'name': 'Position', 'performance_note': 'Missing information'})
            st.dataframe(style_editor_labels(table, 'Position', labels, identities=missing.position_id), hide_index=True)
        render_fx_progress(directory, prices)
        from portfolio_app.ledger.account_journal import load_journal
        journal, _ = load_journal(directory)
        for book in journal.securities:
            if book.active:
                labels.pop(book.position_id, None)
        selection = st.multiselect(tr('Estimate missing conversions for selected positions'), list(labels),
            format_func=lambda key: labels[key], key='currency_estimate_selection') if labels else []
        signature = (target, snapshot.revision, settings.revision, tuple(selection))
        saved = st.session_state.get('currency_estimate_review')
        if selection and st.button(tr('Review FX estimates')):
            try:
                changes, records = {}, []
                for identity in selection:
                    row = opening_cost_row(held.loc[held.position_id.eq(identity)].iloc[0])
                    parts = estimate_missing(active_components(row), target, prices, historical)
                    changes[identity] = {FIELD: encode_components(parts, row)}
                    for part in parts:
                        conversion = part.get('conversions', {}).get(target, {})
                        if conversion.get('method') == 'estimate':
                            records.append({'Position': labels[identity], 'Original cost': f"{Decimal(part['amount']):,.2f} {part['currency']}",
                                f'Cost ({target})': f"{Decimal(conversion['amount']):,.2f}", 'Rate': f"1 {part['currency']} = {Decimal(conversion['rate']):.8g} {target}",
                                'Rate observed': conversion['observed_on']})
                saved = dict(signature=signature, changes=changes, records=records)
                st.session_state['currency_estimate_review'] = saved
            except DataError as exc:
                st.error(str(exc))
        valid_review = saved is not None and saved['signature'] == signature
        confirmed = False
        if selection and valid_review:
            st.dataframe(pd.DataFrame(saved['records']), hide_index=True)
            st.warning(tr('These estimates use current FX for historical costs and may hide currency gains or losses. The reviewed rates will stay fixed.'))
            token = sha256(repr(saved).encode()).hexdigest()[:12]
            confirmed = st.checkbox(tr('Use these FX estimates for the selected positions'), key='currency_estimate_confirm_' + token)
        st.caption(tr('Applying clears monetary planning inputs and calculated plans.'))
        if st.session_state.get('position_draft'):
            st.warning(tr('Applying also discards your unsaved position edit.'))
        with st.container(horizontal=True):
            apply = st.button(tr('Apply currency change'), type='primary', disabled=bool(selection) and not confirmed)
            cancel = st.button(tr('Cancel currency change'))
        if apply:
            try:
                from portfolio_app.workspace.workspace_lock import workspace_lock
                with workspace_lock(directory):
                    if revision(directory / 'holdings.csv') != snapshot.revision or load_settings(directory).revision != settings.revision:
                        raise DataError('Portfolio changed during review. Reopen the currency review.')
                    validate_currency_change(directory, target)
                    if selection:
                        patch_holdings(directory / 'holdings.csv', saved['changes'], expected_revision=snapshot.revision)
                    save_settings(directory, target, settings.revision)
            except (DataError, OSError) as exc:
                st.error(format_message('Currency change was not completed: {exc}', exc=exc))
            else:
                st.session_state.pop('currency_change_requested', None)
                st.session_state.pop('currency_setting_choice', None)
                reset_currency_views()
                st.rerun()
        if cancel:
            dismiss()
            st.rerun()
    review()
    return True


def cost_conversion_controls(parts, target, directory, prices, *, key, demo=False):
    """Convert a summary cost without changing its original currency."""
    if len(parts) != 1 or parts[0]['currency'] == target or not parts[0]['amount']:
        return parts
    part = parts[0]
    st.caption(format_message('Convert this cost to {target}. For multiple purchase dates, enter the combined converted cost or record each trade in Transactions.', target=target))
    method = st.selectbox(tr('Purchase conversion'), ['Keep saved conversion', 'Leave unresolved', 'Purchase date', 'Exchange rate', 'Converted total cost', 'Latest FX estimate'] if part['date'] or part.get('conversions') else ['Leave unresolved', 'Purchase date', 'Exchange rate', 'Converted total cost', 'Latest FX estimate'], key=key + 'method')
    if method != 'Keep saved conversion':
        part['conversions'].pop(target, None)
    if method == 'Purchase date':
        day = st.date_input(tr('Purchase date'), value=__import__('datetime').date.fromisoformat(part['date']) if part['date'] else None, key=key + 'date', max_value=__import__('datetime').date.today())
        part['date'] = day.isoformat() if day else ''
    elif method == 'Exchange rate':
        rate = st.number_input(format_message('1 {currency} in {target}', currency=part['currency'], target=target), min_value=0., value=None, format='%.8f', key=key + 'rate')
        if rate is not None:
            supplied_conversion(part, target, rate=rate)
    elif method == 'Converted total cost':
        amount = st.number_input(format_message('Total buy-in ({target})', target=target), min_value=0., value=None, format='%.8f', key=key + 'amount')
        if amount is not None:
            supplied_conversion(part, target, amount=amount)
    historical = historical_for(directory, demo=demo)
    if method == 'Latest FX estimate':
        try:
            parts = estimate_missing(parts, target, prices, historical)
            conversion = parts[0]['conversions'].get(target)
            if conversion is None:
                st.caption(tr('Historical conversion is available; no latest-FX estimate is needed.'))
                return freeze_historical(parts, target, historical)
            st.warning(format_message('Estimate: 1 {currency} = {decimal:.8g} {target}; observed {observed_on}. This may hide '
                'currency gains or losses.',
                currency=part['currency'], decimal=Decimal(conversion['rate']), target=target, observed_on=conversion['observed_on']))
            token = sha256(repr(conversion).split('saved_at')[0].encode()).hexdigest()[:12]
            if not st.checkbox(tr('Confirm this FX approximation'), key=key + 'confirm_' + token):
                parts[0]['conversions'].pop(target, None)
        except DataError as exc:
            st.warning(str(exc))
    resolved = resolve_cost(parts, target, historical)
    if resolved.amount is None:
        st.warning(resolved.note + ' The position remains included in available current-value totals.')
    else:
        st.caption(format_message('Converted cost: {amount:,.2f} {target} · {value}',
            amount=resolved.amount, target=target, value=resolved.note or 'Recorded cost'))
    render_fx_progress(directory, prices)
    if method == 'Keep saved conversion':
        return parts
    return freeze_historical(parts, target, historical)


def ui_prices(directory, demo=False):
    from portfolio_app.market.prices import PriceService, StaticProvider, UnavailableProvider
    from portfolio_app.market.market_data import prices_for
    if demo:
        try:
            return PriceService(StaticProvider(directory / 'demo_prices.json'))
        except (OSError, ValueError):
            return PriceService(UnavailableProvider())
    return prices_for(directory)


def render_fx_progress(directory, prices=None):
    from portfolio_app.market.market_data import coordinator
    workspace = str(directory.resolve())
    revision, pending = coordinator.channel_state(workspace, 'valuation')
    reader = prices if isinstance(prices, BackgroundPrices) else None
    if reader:
        revision = reader.display_revision
        pending = reader.submit_waiting() or pending
    from portfolio_app.interface.shared.background_ui import status_fragment

    @status_fragment()
    def progress(poll):
        waiting = reader is not None and reader.submit_waiting()
        current, still_pending = coordinator.channel_state(workspace, 'valuation')
        if waiting or still_pending:
            st.caption(tr('Loading exchange rates…'))
            poll(.5)
        elif pending or current != revision:
            st.rerun()
    progress()
