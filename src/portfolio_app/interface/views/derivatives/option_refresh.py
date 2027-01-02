"""Nonblocking checks of tracked series. Failure state never rewrites saved marks."""
from collections import OrderedDict
from dataclasses import replace
from datetime import date, datetime, timezone
from threading import Lock
from time import monotonic

import streamlit as st

from portfolio_app.interface.shared.language import tr
from portfolio_app.market.market_data import Refreshable, coordinator
from portfolio_app.market.option_market import OptionCheck, read_quotes, recorded_marks, update_market


_checks = OrderedDict()
_lock = Lock()


def _scope(journal, state):
    # The same chain may be needed after opening a new leg or closing an
    # existing one. Bind the check to the recorded terms and open balances.
    return (tuple((c.id, c.provider_symbol) for c in journal.option_series),
            tuple((key, leg.quantity, leg.lots[-1].date if leg.lots else '') for key, leg in state.options.items()))


def _publish(workspace, scope, check):
    """Report a newly failed check or recovery even when the price is unchanged."""
    with _lock:
        prior_scope, prior = _checks.pop(workspace, (None, None))
        if scope != prior_scope:
            prior = None
        if check.history_incomplete is None:
            check = replace(check, history_incomplete=prior.history_incomplete if prior else False)
        _checks[workspace] = scope, check
        if len(_checks) > 16:
            _checks.popitem(last=False)
        return check != (prior or OptionCheck(history_incomplete=False))


def _read(directory, journal, state, workspace, scope):
    quotes, _ = read_quotes(directory)
    marks = recorded_marks(journal, quotes, today=date.today())
    with _lock:
        saved_scope, check = _checks.get(workspace, (None, None))
    if scope != saved_scope:
        return marks, ''
    from portfolio_app.derivatives.option_valuation import value_leg
    available = set()
    absent = set()
    if check.marks:
        day = date.today().isoformat()
        for leg in state.options.values():
            if leg.quantity:
                # Legs on the same contract can have different opening days.
                # A saved trade before the latest fill cannot price that leg.
                seen = absent if value_leg(leg, marks, day).value is None else available
                seen.add(leg.contract.id)
    retained = missing = incomplete = False
    for issue in check.marks:
        key = issue.contract_id
        if quotes.get(key) != issue.saved:
            continue  # Manual edit, restoration or a subsequent successful write.
        missing |= key in absent
        if key not in available:
            continue
        marks[key] = replace(marks[key], refresh_failed=issue.premium_failed,
                             inputs_incomplete=not issue.premium_failed)
        retained |= issue.premium_failed
        incomplete |= not issue.premium_failed
    notices = []
    if retained:
        notices.append(tr('Option refresh failed. Using saved premiums.'))
    if missing:
        notices.append(tr('Some option premiums are unavailable.'))
    if incomplete:
        notices.append(tr('Some option model inputs could not be refreshed.'))
    if check.history_incomplete:
        notices.append(tr('The last check found gaps in option closing prices.'))
    return marks, ' '.join(notices)


def portfolio_snapshot(directory, journal, state, *, online=False, force=False):
    if not journal.option_series:
        return {}, ''
    workspace = str(directory.resolve())
    scope = _scope(journal, state)
    if online and any(c.provider_symbol for c in journal.option_series):
        now = datetime.now(timezone.utc)
        key = str(('option_refresh', workspace))
        previous, stamp, last = st.session_state.get(key, (None, '', 0.0))
        history = force or stamp != now.date() or previous != scope
        if history or monotonic() - last >= 900:

            def work(refresh):
                changed, check = update_market(directory, journal, state, history=history or refresh)
                health_changed = _publish(workspace, scope, check)
                return changed or health_changed

            if coordinator.request(workspace, 'option marks', Refreshable(work, force, scope), channel='valuation'):
                st.session_state[key] = scope, now.date(), monotonic()
    return _read(directory, journal, state, workspace, scope)


def portfolio_marks(directory, journal, state, **kwargs):
    return portfolio_snapshot(directory, journal, state, **kwargs)[0]
