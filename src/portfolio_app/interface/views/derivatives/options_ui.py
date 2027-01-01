"""Positions → Options. Select one detail view, preserving the strategy across reruns."""

from datetime import date

import streamlit as st

from portfolio_app.derivatives.option_valuation import strategy_results
from portfolio_app.interface.shared.input_cache import current_account_state
from portfolio_app.interface.shared.language import tr
from portfolio_app.interface.views.derivatives.option_analysis_ui import (
    amount,
    analyse,
    evidence,
    legs_table,
    performance,
    percent,
    simulate,
)
from portfolio_app.interface.views.derivatives.option_trade_ui import edit_trade, review
from portfolio_app.ledger.account_journal import load_journal
from portfolio_app.market.option_market import mark_snapshot, read_quotes
from portfolio_app.market.service import market_scope
from portfolio_app.portfolio.holdings import DataError


def _select(identity):
    st.session_state.option_requested = identity


def render_options(directory, snapshot, allocation, valued, *, demo=False, exposure=None, funds=()):
    try:
        _render(directory, snapshot, allocation, demo, exposure, valued, funds)
    except (DataError, ValueError, OSError) as exc:
        st.warning(tr(str(exc)))


def _render(directory, snapshot, allocation, demo, exposure, valued, funds):
    st.subheader(tr('Options'))
    journal, revision = load_journal(directory)
    state = current_account_state(directory, journal, revision)
    quotes, quote_rev = read_quotes(directory)
    usable, marks = mark_snapshot(journal, quotes)
    results = strategy_results(state, date.today().isoformat(), marks)
    key = f'options_{directory.resolve()}_'
    context = (key, revision, snapshot.revision)
    pending = st.session_state.get('option_review')
    if pending:
        if pending[0] == context:
            review(directory, snapshot, revision, journal, *pending[1:])
            return
        st.session_state.pop('option_review')
        st.warning(tr('Portfolio changed. Review the transaction again.'))
    if st.session_state.pop('option_saved', False):
        st.success(tr('Saved'))
    if warning := st.session_state.pop('option_model_warning', None):
        st.warning(tr(warning))
    modes = {'Book': tr('Strategies'), 'New': tr('Add option'), 'Sim': tr('Simulate')}
    if requested := st.session_state.pop('option_requested', None):
        st.session_state[key + 'mode'] = 'Book'
        st.session_state[key + 'selection'] = requested
        period = st.session_state.pop('option_period', None)
        st.session_state[key + 'view' + requested] = 'Performance' if period else 'Analysis'
        if period:
            st.session_state['option_requested_dates'] = period
    mode = st.segmented_control(
        tr('Options'),
        list(modes),
        format_func=modes.get,
        key=key + 'mode',
        default='Book' if results else 'New',
        label_visibility='collapsed',
    )
    if mode == 'Sim':
        if exposure is None and valued is not None and not valued.empty:
            from portfolio_app.exposure.portfolio_exposure import calculate_portfolio_exposure
            from portfolio_app.interface.shared.currency_display import reporting_currency

            exposure = calculate_portfolio_exposure(
                valued, funds, allocation=allocation, reporting_currency=reporting_currency()
            )
        simulate(snapshot, results, key + 'sim', exposure)
        return
    strategy = result = None
    action = 'New'
    if mode != 'New':
        if not results:
            st.caption(tr('No option trades yet.'))
            return
        accounts = {a.id: a.name for a in journal.accounts}
        for identity, item in results.items():
            owner = item.legs[0].balance.strategy
            status = '' if any(x.balance.quantity for x in item.legs) else ' · ' + tr('Closed')
            label = f'{owner.name} · {accounts[owner.account_id]}{status} · {tr("Value")} {amount(item.value)} · {tr("Gain")} {amount(item.gain)} {item.currency}'
            st.button(label, key=key + 'row' + identity, on_click=_select, args=(identity,), width='stretch')
        identity = st.session_state.get(key + 'selection')
        identity = identity if identity in results else next(iter(results))
        result = results[identity]
        strategy = result.legs[0].balance.strategy
        st.markdown('**' + strategy.name + ' · ' + strategy.currency + '**')
        st.caption(
            ' · '.join(
                [
                    f'{tr("Realized")} {amount(result.realized)}',
                    f'{tr("Unrealized")} {amount(result.unrealized)}',
                    f'{tr("Fees")} {amount(result.fees)}',
                    f'{tr("Taxes")} {amount(result.taxes)}',
                    f'{tr("Return on opening debit")} {percent(result.return_on_debit)}',
                ]
            )
        )
        views = {
            'Analysis': tr('Legs & payoff'),
            'Performance': tr('Performance'),
            'Evidence': tr('Prices & Greeks'),
            'Adjust': tr('Adjust'),
        }
        if any(x.balance.quantity for x in result.legs):
            views.update(Close=tr('Close'), Roll=tr('Roll'), Resolve=tr('Resolve'), Terms=tr('Replace terms'))
        views.update(Capital=tr('Capital'), Correct=tr('Correct'))
        if result.transfer_pending:
            views['Transfer'] = tr('Share transfer price')
        if any(x.strategy_id == identity for x in state.pending.values()):
            views['Receive'] = tr('Post cash')
        action = st.radio(
            tr('Strategy details'), list(views), format_func=views.get, key=key + 'view' + identity, horizontal=True
        )
        if action == 'Analysis':
            legs_table(result)
            analyse(result, usable)
            return
        if action == 'Performance':
            performance(directory, journal, strategy, key + identity, result, marks)
            return
        if action == 'Evidence':
            evidence(directory, journal, result, quotes, quote_rev, usable=usable)
            return
    with market_scope(directory):
        candidate, owner = edit_trade(
            journal,
            state,
            snapshot,
            allocation,
            strategy,
            result,
            action,
            key + action + (strategy.id if strategy else ''),
            demo,
        )
    if candidate is not None:
        st.session_state.option_review = (context, candidate, owner)
        st.rerun()
