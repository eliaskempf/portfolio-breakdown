"""Option strategy book, simulation and the shared position dialog."""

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


def render_options(directory, snapshot, allocation, valued, *, demo=False, exposure=None, funds=(), detail_id=None, title=None):
    try:
        _render(directory, snapshot, allocation, demo, exposure, valued, funds, detail_id, title)
    except (DataError, ValueError, OSError) as exc:
        st.warning(tr(str(exc)))


def _render(directory, snapshot, allocation, demo, exposure, valued, funds, detail_id, title):
    if not detail_id:
        st.subheader(tr('Option strategies'))
    journal, revision = load_journal(directory)
    state = current_account_state(directory, journal, revision)
    quotes, quote_rev = read_quotes(directory)
    usable, marks = mark_snapshot(journal, quotes)
    results = strategy_results(state, date.today().isoformat(), marks, strategy_id=detail_id)
    key = f'position_edit_option_{detail_id}_' if detail_id else f'options_{directory.resolve()}_'
    review_key = 'position_edit_option_review' if detail_id else 'option_review'
    context = (key, revision, snapshot.revision)
    pending = st.session_state.get(review_key)
    if pending:
        if pending[0] == context:
            review(directory, snapshot, revision, journal, *pending[1:], in_dialog=bool(detail_id))
            return
        st.session_state.pop(review_key)
        st.warning(tr('Portfolio changed. Review the transaction again.'))
    if st.session_state.pop('option_saved', False):
        st.success(tr('Saved'))
    if warning := st.session_state.pop('option_model_warning', None):
        st.warning(tr(warning))
    if detail_id:
        if detail_id not in results:
            st.warning(tr('This position no longer exists.'))
            return
        identity = detail_id
    else:
        identity = _strategy_picker(snapshot, allocation, exposure, valued, funds,
                                    results, journal, key)
        if not identity:
            return
    result = results[identity]
    strategy = result.legs[0].balance.strategy
    views = {
        'Analysis': tr('Legs & payoff'),
        'Performance': tr('Performance'),
        'Evidence': tr('Prices & Greeks'),
        'Adjust': tr('Adjust'),
    }
    if any(x.balance.quantity for x in result.legs):
        views.update(Close=tr('Close'), Roll=tr('Roll'), Resolve=tr('Resolve'), Terms=tr('Replace terms'))
    if strategy.account_id:
        views['Capital'] = tr('Capital')
    views['Correct'] = tr('Correct')
    if result.transfer_pending:
        views['Transfer'] = tr('Share transfer price')
    if any(x.strategy_id == identity for x in state.pending.values()):
        views['Receive'] = tr('Post cash')
    if detail_id:
        from portfolio_app.interface.views.derivatives.option_position_ui import position_view

        action = position_view(directory, title, strategy, result, valued, journal, marks, usable, views, key, online=not demo)
        if not action:
            return
    else:
        st.markdown('**' + strategy.name + ' · ' + strategy.currency + '**')
        if not strategy.account_id:
            st.caption(tr('Cash account') + ' · ' + tr('Not tracked'))
        st.caption(' · '.join([
            f'{tr("Realized")} {amount(result.realized)}',
            f'{tr("Unrealized")} {amount(result.unrealized)}',
            f'{tr("Fees")} {amount(result.fees)}',
            f'{tr("Taxes")} {amount(result.taxes)}',
            f'{tr("Return on opening debit")} {percent(result.return_on_debit)}',
        ]))
        action = st.selectbox(
            tr('Strategy details'), list(views), format_func=views.get, key=key + 'view' + identity
        )
    if action == 'Analysis':
        legs_table(result, usable)
        analyse(result, usable)
        return
    if action == 'Performance':
        performance(directory, journal, strategy, key + identity, result, marks, online=not demo)
        return
    if action == 'Evidence':
        evidence(directory, journal, result, quotes, quote_rev, usable=usable)
        return
    with market_scope(directory):
        candidate, owner = edit_trade(
            directory,
            journal,
            state,
            snapshot,
            allocation,
            strategy,
            result,
            action,
            key + action + strategy.id,
            demo,
            selected=st.session_state.get(key + "execution") if detail_id else None,
        )
    if candidate is not None:
        st.session_state[review_key] = (context, candidate, owner)
        st.rerun()


def _strategy_picker(snapshot, allocation, exposure, valued, funds, results, journal, key):
    from portfolio_app.interface.views.positions.position_ui import _has_position_draft, open_option_entry

    draft = st.session_state.get('position_draft', {})
    resume = draft.get('position_edit_fields_entry_kind') == 'Option'
    blocked = _has_position_draft() and not resume
    toolbar = st.container(horizontal=True)
    modes = {'Book': tr('Strategies'), 'Sim': tr('Simulate')}
    if requested := st.session_state.pop('option_requested', None):
        st.session_state[key + 'mode'] = 'Book'
        st.session_state[key + 'selection'] = requested
        st.session_state[key + 'view' + requested] = 'Analysis'
    st.session_state.setdefault(key + 'mode', 'Book')
    mode = toolbar.segmented_control(
        tr('Options'),
        list(modes),
        format_func=modes.get,
        key=key + 'mode',
        required=True,
        label_visibility='collapsed',
    )
    toolbar.button(
        tr('Resume option') if resume else tr('Add option'),
        icon=':material/add:',
        on_click=open_option_entry,
        disabled=blocked,
        type='primary',
        help=tr('Finish or discard the draft in Positions first.') if blocked else None,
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
    if not results:
        st.caption(tr('No option trades yet.'))
        return
    accounts = {a.id: a.name for a in journal.accounts}
    for identity, item in results.items():
        owner = item.legs[0].balance.strategy
        status = '' if any(x.balance.quantity for x in item.legs) else ' · ' + tr('Closed')
        location = ' · ' + accounts[owner.account_id] if owner.account_id else ''
        label = f'{owner.name}{location}{status} · {tr("Value")} {amount(item.value)} · {tr("Gain")} {amount(item.gain)} {item.currency}'
        st.button(label, key=key + 'row' + identity, on_click=_select, args=(identity,), width='stretch')
    identity = st.session_state.get(key + 'selection')
    return identity if identity in results else next(iter(results))
