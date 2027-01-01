"""Focused corrections for historical market evidence, separate from transaction review."""
from portfolio_app.interface.shared.language import format_message, option_labels, tr
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from functools import cache, cached_property
import re
from uuid import uuid4

import pandas as pd
import streamlit as st
from portfolio_app.interface.shared.display_names import position_names

from portfolio_app.ledger.account_journal import effective_events
from portfolio_app.ledger.options import execution_cash
from portfolio_app.performance.history_valuation import option_subjects
from portfolio_app.performance.history_observations import (
    Observation, active_observations, add_observation, index_observations, lookup, rate, save_observations,
)
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.performance.history_diagnostics import issue_tree
from portfolio_app.interface.shared.money import format_money
from portfolio_app.performance.personal_performance import external_flows
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.ledger.security_history import replay_securities, selected_events


@dataclass(frozen=True)
class MissingInput:
    kind: str
    subject: str
    date: str
    currency: str = ''
    target: str = ''


def scope_names(directory, journal, scope, *, holdings=None):
    """Readable, scope-restricted names; missing display metadata never exposes IDs."""
    names = {identity: f'Holding {index+1}' for index, identity in enumerate(scope.positions)}
    try:
        if holdings is None:
            holdings = read_snapshot(directory / 'holdings.csv').holdings
        if 'name' in holdings:
            visible = holdings.loc[holdings.position_id.isin(names) & holdings.name.notna() & holdings.name.ne('')]
            names.update(position_names(visible))
    except (DataError, OSError):
        pass
    for book in journal.securities:
        if book.position_id in names:
            names.setdefault(book.instrument_id, names[book.position_id])
    for account in journal.accounts:
        if account.id in scope.accounts:
            names[account.id] = account.name
    names.update({key: s.name for key, s in journal.option_scopes.items() if key in scope.accounts})
    if journal.option_series:
        subjects = option_subjects(effective_events(journal), scope.accounts)
        names.update({c.id: c.label for c in journal.option_series if c.id in subjects})
    contracts = {contract.id: contract for contract in journal.contracts}
    for position in journal.positions:
        if position.account_id in scope.accounts:
            contract = contracts[position.contract_id]
            label = f'{contract.name or contract.product} · {contract.expiry}'
            names[position.id] = label
            names[position.contract_id] = label
    names[scope.key] = 'Selected portfolio' if len(scope.positions)+len(scope.accounts) > 1 else 'Position value'
    return names


class HistoryReasonFormatter:
    """Share display identities only across explanations from one journal and view."""

    def __init__(self, journal, get_names):
        self.journal = journal
        self.get_names = get_names

    @cached_property
    def _labels(self):
        names = dict(self.get_names())
        for book in self.journal.securities:
            for event in book.records:
                names[event.id] = f'{event.date or "Undated"} transaction'
        for event in self.journal.events:
            names[event.id] = f'{event.date} account entry'
        embedded = ((key, value) for key, value in names.items() if len(key) >= 16 or '-' in key or ':' in key)
        replacements = sorted(embedded, key=lambda pair: -len(pair[0]))
        return names, replacements

    def format(self, reasons, *, limit=None):
        if limit is not None and limit <= 0:
            return ()
        results = []
        for reason in issue_tree(reasons):
            causes = getattr(reason, 'causes', ())
            if causes:
                reason = str(reason).removesuffix(' '.join(causes)).rstrip()
            names, replacements = self._labels
            identity, separator, detail = reason.partition(': ')
            label = identity if re.fullmatch(r'\d{4}-\d{2}-\d{2}', identity) else names.get(identity, 'History')
            message = f'{label}: {detail}' if separator else reason
            message = message.replace('charges have not been confirmed', 'confirm transaction fees')
            for stored, label in replacements:
                if stored not in message:
                    continue
                message = re.sub(r'(?<![\w-])'+re.escape(stored)+r'(?![\w-])', lambda _: label, message)
            message = re.sub(r'\bsecurity:[^\s,;]+', 'payment', message)
            message = re.sub(r'\b[a-f0-9]{24,64}\b', 'record', message)
            if message not in results:
                results.append(message)
                if len(results) == limit:
                    break
        return tuple(results)


def readable_reasons(directory, journal, scope, reasons, *, names=None):
    """Remove storage identities from explanations; preserve the actual limitation."""
    formatter = HistoryReasonFormatter(journal, lambda: names if names is not None else scope_names(directory, journal, scope))
    return formatter.format(reasons)


def brief_reasons(messages):
    summary = ' '.join(messages[:3])
    return summary + (f' (+{len(messages)-3} more)' if len(messages) > 3 else '')


def _subjects(journal, scope):
    return ({b.position_id for b in journal.securities if b.position_id in scope.positions}
            | {b.instrument_id for b in journal.securities if b.position_id in scope.positions}
            | (option_subjects(effective_events(journal), scope.accounts) if journal.option_series else set())
            | {p.id for p in journal.positions if p.account_id in scope.accounts}
            | {p.contract_id for p in journal.positions if p.account_id in scope.accounts})


def _currencies(journal, scope, observations, target):
    currencies = {target}
    for book in journal.securities:
        if book.position_id in scope.positions:
            for event in selected_events(book):
                currencies.add(event.currency)
                currencies.update(charge.currency for charge in event.charges)
                currencies.update(cost.get('currency', '') for cost in event.costs)
    currencies.update(e.currency for e in effective_events(journal) if e.in_scope(scope.accounts))
    subjects = _subjects(journal, scope)
    currencies.update(o.currency for o in active_observations(observations) if o.subject in subjects)
    currencies.update(c.currency for c in journal.contracts if c.id in subjects)
    return currencies - {''}


def _missing_fx_lookup(observations):
    @cache
    def needs_fx(source, destination, stamp, *, closing=False):
        if source == destination:
            return False
        indexed = index_observations(observations)
        if closing:
            from portfolio_app.performance.history_valuation import valuation_fx
            value, _ = valuation_fx(indexed, source, destination, stamp)
        else:
            value = rate(indexed, source, destination, stamp)
        return value is None
    return needs_fx


def _dated_inputs(reasons, journal, scope, observations, *, needs_fx=None):
    """Return only the correctable market evidence named by this calculation."""
    subjects = None
    needs_fx = needs_fx or _missing_fx_lookup(observations)

    @cache
    def price_currency(subject):
        index = index_observations(observations)
        rows = index.scope_rows.get(('price', subject))
        if rows:
            # A correction saved later can apply to an older date.
            return index.active[rows[-1]].currency
        contract_id = next((p.contract_id for p in journal.positions if p.id == subject), subject)
        return next((c.currency for c in journal.contracts if c.id == contract_id), '')

    missing = set()
    for reason in issue_tree(reasons):
        identity, separator, detail = reason.partition(': ')
        if not separator:
            continue
        price = re.fullmatch(r'missing (?:price|exact-contract mark) on (\d{4}-\d{2}-\d{2})', detail)
        if price:
            if subjects is None:
                subjects = _subjects(journal, scope)
            if identity in subjects:
                missing.add(MissingInput('price', identity, price[1], price_currency(identity)))
        fx = re.search(r'([A-Z]{3})/([A-Z]{3}) FX on (\d{4}-\d{2}-\d{2})$', detail)
        if fx and needs_fx(fx[1], fx[2], fx[3], closing=detail.startswith('missing value or ')):
            missing.add(MissingInput('fx', fx[1]+'/'+fx[2], fx[3], fx[1], fx[2]))
    return missing


def missing_inputs(view, journal, scope, observations, target):
    """Only explicit, dated missing prices/rates become correction tasks."""
    reasons = [reason for _, values in view.missing for reason in values]
    for result in (view.result, view.all_result):
        for field in ('value_reasons', 'flow_reasons', 'capital_reasons',
                      'money_weighted_reasons', 'time_weighted_reasons'):
            reasons.extend(getattr(result, field))
    needs_fx = _missing_fx_lookup(observations)
    missing = _dated_inputs(reasons, journal, scope, observations, needs_fx=needs_fx)
    # Flow diagnostics deliberately do not guess whether a missing cash amount is FX.
    # Offer a rate only when the amount and its actual currency are known.
    for cash in replay_securities(journal.securities).cash:
        if (cash.position_id in scope.positions) == (cash.account_id in scope.accounts and not cash.external):
            continue
        if (cash.amount is not None and cash.amount != 0 and view.all_start <= cash.date <= view.today
                and needs_fx(cash.currency, target, cash.date)):
            missing.add(MissingInput('fx', cash.currency+'/'+target, cash.date, cash.currency, target))
    series = {c.id: c for c in journal.option_series}
    for event in effective_events(journal):
        if not view.all_start <= event.date <= view.today:
            continue
        amount = execution_cash(event, series) if event.kind == 'option_trade' and event.performance_id in scope.accounts else event.amount
        if event.in_scope(scope.accounts) and amount and event.currency:
            if needs_fx(event.currency, target, event.date):
                missing.add(MissingInput('fx', event.currency+'/'+target, event.date, event.currency, target))
        if event.other_account_id in scope.accounts and event.other_amount and event.other_currency:
            if needs_fx(event.other_currency, target, event.date):
                missing.add(MissingInput('fx', event.other_currency+'/'+target, event.date, event.other_currency, target))
    return tuple(sorted(missing, key=lambda item: (item.date, item.kind, item.subject)))


def render_return_inputs(directory, journal, scope, observations, revision, reasons, key, *, indexed=None,
                         offered=None, exclude=()):
    """Open the existing evidence editor beside the metric without leaving its scope."""
    if not reasons:
        return
    dated = _dated_inputs(reasons, journal, scope, indexed or observations)
    issues = sorted(dated.difference(exclude), key=lambda i: (i.date, i.kind, i.subject))
    if offered is not None:
        offered.update(issues)
    many_reasons = sum(1 for _ in issue_tree(reasons)) > 3
    if not issues and not many_reasons:
        # A sibling metric already offers these repairs; keep the warning itself.
        return bool(dated)
    label = f'Missing inputs ({len(issues)})' if issues else 'Return details'
    if len(issues) == 1:
        label = 'Add price' if issues[0].kind == 'price' else 'Add exchange rate'
    panel = st.popover(label, key=key+'open', on_change='rerun')
    if not panel.open:
        return True
    with panel:
        names = scope_names(directory, journal, scope)
        if many_reasons:
            messages = readable_reasons(directory, journal, scope, reasons, names=names)
            reasons_panel = st.expander(format_message('Reasons ({messages_count})', messages_count=len(messages))) if issues else st.container()
            with reasons_panel:
                for message in messages:
                    st.text(message)
        if not issues:
            return True

        def describe(issue):
            subject = f'{issue.currency}/{issue.target}' if issue.kind == 'fx' else names.get(issue.subject, 'Holding')
            return f'{subject} · {issue.date}'
        issue = issues[0]
        if 1 < len(issues) <= 5:
            issue = st.radio(tr('Missing input'), issues, format_func=describe, key=key+'input')
        elif len(issues) > 5:
            issue = st.selectbox(tr('Missing input'), issues, format_func=describe, key=key+'input')
        else:
            st.caption(describe(issue))
        input_key = key+f'{issue.kind}_{issue.subject}_{issue.date}_'
        currency = issue.currency
        if issue.kind == 'price':
            currency = st.text_input(tr('Price currency'), value=currency, key=input_key+'currency').strip().upper()
        _save_form(directory, observations, revision, kind=issue.kind, subject=issue.subject,
                   stamp=issue.date, currency=currency, target=issue.target, key=input_key)
    return True


def scoped_observations(journal, scope, observations, target):
    subjects = _subjects(journal, scope)
    currencies = _currencies(journal, scope, observations, target)
    return tuple(o for o in active_observations(observations) if
                 o.kind == 'price' and o.subject in subjects
                 or o.kind == 'value' and o.subject == scope.key
                 or o.kind == 'fx' and o.currency in currencies and o.target in currencies)


def _previous_for_edit(observations, key):
    kind, subject, stamp, currency, target, side, boundary = key
    active = active_observations(observations)
    exact = next((row for row in active if row.key == key), None)
    if exact or kind != 'price':
        return exact
    # Personal valuation consumes one closing price in its native denomination.
    # A corrected price currency must supersede the old mark for that date.
    prices = [row for row in active if row.kind == 'price' and row.subject == subject
              and row.date == stamp and row.side == side and row.boundary == boundary]
    if len(prices) > 1:
        raise DataError('Multiple prices exist on this date. Enter the currency of the saved price to correct.')
    return prices[0] if prices else None


def save_manual_observation(directory, observations, revision, observation, *, replace_existing=False, provenance=None):
    previous = _previous_for_edit(observations, observation.key)
    if previous and not replace_existing:
        raise DataError('A value is already saved for this date. Use Replace saved value to correct it.')
    if previous:
        observation = replace(observation, replaces=previous.id)
        if provenance is None:
            provenance = {field: getattr(previous, field) for field in ('source', 'listing', 'calendar', 'exchange_timezone')}
    if provenance is not None:
        observation = replace(observation, **provenance)
    # Source text remains useful evidence, but user-entered prices must retain
    # manual precedence over automatic downloads, including repeated corrections.
    source = observation.source.strip() or 'manual'
    if source != 'manual' and not source.startswith('manual: '):
        source = 'manual: '+source
    observation = replace(observation, source=source)
    updated = add_observation(observations, observation)
    save_observations(directory, updated, revision)
    return updated


def _amount(text):
    try:
        value = Decimal(text.strip().replace(',', '.'))
        if not value.is_finite():
            raise ValueError
        return value
    except (InvalidOperation, ValueError):
        raise DataError('Enter a finite number without thousands separators.') from None


def _save_form(directory, observations, revision, *, kind, subject, stamp, currency,
               target='', side='close', boundary='', key):
    existing_key = (kind, subject, stamp, currency, target, side, boundary)
    try:
        previous = _previous_for_edit(observations, existing_key)
    except DataError as exc:
        st.caption(str(exc))
        return
    if kind == 'fx':
        label = format_message('1 {currency} equals ({target})', currency=currency, target=target)
    else:
        unit = currency or tr('currency required')
        label = (format_message('Price ({currency})', currency=unit) if kind == 'price'
                 else format_message('Total value ({currency})', currency=unit))
    # A pending edit belongs to one mark and the exact saved version the user saw.
    identity = sha256(repr((existing_key, previous.id if previous else None)).encode()).hexdigest()[:16]
    input_key = key + 'observation_' + identity + '_'
    amount = st.text_input(label, key=input_key+'amount')
    if previous:
        formatted = str(previous.amount) if kind == 'fx' else format_money(previous.amount, previous.currency)
        st.caption(format_message('Saved: {formatted} · The original stays in the correction history.', formatted=formatted))
    provenance = None
    if kind == 'price':
        provenance_key = input_key+'provenance_'
        with st.expander(tr('Quote provenance')):
            source = previous.source.removeprefix('manual: ') if previous else 'manual'
            source = st.text_input(tr('Source'), value=source, key=provenance_key+'source',
                help=tr('Your source description. Saving records a manual observation, not an automatically verified provider quote.'))
            listing = st.text_input(tr('Quote listing'), value=previous.listing if previous else '', key=provenance_key+'listing',
                help=tr('Listing used for this historical quote. This does not change the holding’s current listing.'))
            calendar = st.text_input(tr('Exchange calendar'), value=previous.calendar if previous else '', key=provenance_key+'calendar',
                help=tr('Optional supported exchange calendar code, such as XNYS. Supply only evidence for this quote’s exchange; blank leaves closure coverage unknown.'))
            zone = st.text_input(tr('Exchange timezone'), value=previous.exchange_timezone if previous else '', key=provenance_key+'zone',
                help=tr('Optional exchange timezone, such as America/New_York. These details are supplied by you and are not automatically verified.'))
            provenance = dict(source=source.strip() or 'manual', listing=listing.strip(),
                              calendar=calendar.strip(), exchange_timezone=zone.strip())
    if st.button(tr('Replace saved value') if previous else tr('Save value'), key=input_key+'save'):
        try:
            observation = Observation(uuid4().hex, kind, subject, stamp, _amount(amount), currency,
                                      target, side, boundary)
            save_manual_observation(directory, observations, revision, observation,
                                    replace_existing=previous is not None, provenance=provenance)
            st.rerun()
        except (DataError, ValueError, OSError) as exc:
            st.error(str(exc))


def _market_form(directory, journal, scope, observations, revision, names, target, key, *, issue=None, kind='price', end):
    kind = issue.kind if issue else kind
    identities = [b.position_id for b in journal.securities if b.position_id in scope.positions]
    identities += [p.id for p in journal.positions if p.account_id in scope.accounts]
    if kind == 'price' and not identities:
        st.caption(tr('No position history in this selection.'))
        return
    subject = issue.subject if issue else ''
    if kind == 'price':
        if issue:
            st.caption(names.get(subject, tr('Selected holding')))
        else:
            subject = identities[0] if len(identities) == 1 else st.selectbox(tr('Holding'), identities, format_func=names.get, key=key+'subject')
    stamp = st.date_input(tr('Date'), value=date.fromisoformat(issue.date if issue else end), max_value=date.today(), key=key+'date').isoformat()
    previous = lookup(observations, 'price', subject, stamp) if kind == 'price' else None
    if kind == 'price' and previous is None:
        aliases = {b.position_id: b.instrument_id for b in journal.securities}
        aliases.update({p.id: p.contract_id for p in journal.positions})
        alias = aliases.get(subject)
        previous = lookup(observations, 'price', alias, stamp) if alias else None
        if previous is not None:
            subject = previous.subject
    currency = issue.currency if issue else previous.currency if previous else ''
    currency_key = key+f'currency_{subject}_{stamp}' if kind == 'price' else key+'currency'
    currency = st.text_input(tr('Price currency') if kind == 'price' else tr('From currency'), value=currency, key=currency_key).strip().upper()
    converted = st.text_input(tr('To currency'), value=issue.target if issue else target, key=key+'target').strip().upper() if kind == 'fx' else ''
    if kind == 'fx':
        subject = currency+'/'+converted
    _save_form(directory, observations, revision, kind=kind, subject=subject, stamp=stamp,
               currency=currency, target=converted, key=key)


def _advanced(directory, journal, scope, observations, revision, view, target, names, key):
    action = st.selectbox(tr('Correction'), ['Total valuation', 'Value around a cash flow', 'Cash adjustment meaning'], format_func=option_labels(), key=key+'action')
    if action == 'Cash adjustment meaning':
        adjustments = [e for e in effective_events(journal) if e.kind == 'cash_adjust'
                       and e.account_id in scope.accounts and view.all_start <= e.date <= view.today]
        if not adjustments:
            st.caption(tr('No cash adjustments in this selection.'))
            return
        choices = dict(observations.classifications)
        labels = {'boundary': tr('Unresolved balance correction'), 'external': tr('Contribution or withdrawal'),
                  'income': tr('Investment income'), 'expense': tr('Investment expense')}
        for event in adjustments:
            choices[event.id] = st.selectbox(f'{event.date} · {names.get(event.account_id, "Account")} · {format_money(event.amount, event.currency)}',
                list(labels), index=list(labels).index(choices.get(event.id, 'boundary')), format_func=labels.get, key=key+'class_'+event.id)
        if st.button(tr('Save classifications'), key=key+'class_save'):
            try:
                save_observations(directory, replace(observations, classifications=tuple(choices.items()), reviews=()), revision)
                st.rerun()
            except (DataError, ValueError, OSError) as exc:
                st.error(str(exc))
        return
    boundary, side = '', 'close'
    if action == 'Value around a cash flow':
        flows, _ = external_flows(journal, scope, observations, view.all_start, view.today, target)
        if not flows:
            st.caption(tr('No contributions or withdrawals in this interval.'))
            return
        labels = {f.id: f'{f.date} · {format_money(f.amount, target)}' for f in flows}
        boundary = st.selectbox(tr('Contribution or withdrawal'), list(labels), format_func=labels.get, key=key+'flow')
        stamp = next(f.date for f in flows if f.id == boundary)
        timing = {'before': tr('Before the cash flow'), 'after': tr('After the cash flow')}
        side = st.radio(tr('Value measured'), list(timing), format_func=timing.get, horizontal=True, key=key+'side')
        st.caption(tr('Use the value of the entire selection immediately before or after this cash flow.'))
    else:
        stamp = st.date_input(tr('Date'), value=date.fromisoformat(view.all_end), max_value=date.today(), key=key+'date').isoformat()
        st.caption(tr('Value of the entire selection at the end of the day. This overrides its calculated value for this date.'))
    currency = st.text_input(tr('Currency'), value=target, key=key+'currency').strip().upper()
    _save_form(directory, observations, revision, kind='value', subject=scope.key, stamp=stamp,
               currency=currency, side=side, boundary=boundary, key=key)


def render_history_data(directory, journal, scope, observations, revision, view, target, key):
    panel = st.expander(tr('Correct market data'), key=key+'market_data', on_change='rerun')
    if not panel.open:
        return
    with panel:
        if view is None:
            # Position details do not otherwise need a history chart.
            from portfolio_app.interface.views.history.history_ui import prepared_history_view
            view = prepared_history_view(directory, journal, scope, observations, revision, 'All', target=target)
        names = scope_names(directory, journal, scope)
        issues = missing_inputs(view, journal, scope, observations, target)
        options = (['Missing prices or rates'] if issues else []) + ['Correct a price', 'Correct an exchange rate', 'Advanced corrections']
        action = st.selectbox(tr('Correction'), options, format_func=option_labels(), key=key+'data_action', label_visibility='collapsed')
        if action == 'Missing prices or rates':
            labels = {}
            for i, issue in enumerate(issues):
                if issue.kind == 'fx':
                    label = format_message('{currency}/{target} exchange rate', currency=issue.currency, target=issue.target)
                else:
                    label = format_message('{name} price', name=names.get(issue.subject, tr('Holding')))
                labels[i] = f'{issue.date} · {label}'
            chosen = st.selectbox(tr('Missing input'), list(labels), format_func=labels.get, key=key+'missing')
            issue = issues[chosen]
            _market_form(directory, journal, scope, observations, revision, names, target,
                         key+f'missing_{issue.kind}_{issue.subject}_{issue.date}_', issue=issue, end=view.all_end)
        elif action == 'Advanced corrections':
            _advanced(directory, journal, scope, observations, revision, view, target, names, key+'advanced_')
        else:
            kind = 'price' if action == 'Correct a price' else 'fx'
            _market_form(directory, journal, scope, observations, revision, names, target, key+kind+'_', kind=kind, end=view.all_end)
        saved = st.expander(tr('Saved market data'), key=key+'saved_data', on_change='rerun')
        if saved.open:
            with saved:
                values = scoped_observations(journal, scope, observations, target)
                st.dataframe(pd.DataFrame([{'Date':o.date,
                    'Data': 'Exchange rate' if o.kind == 'fx' else names.get(o.subject, 'Holding'),
                    'Value':str(o.amount) if o.kind == 'fx' else format_money(o.amount, o.currency),
                    'Currency':f'{o.currency}/{o.target}' if o.kind == 'fx' else o.currency,
                    'Timing':{'close':'End of day', 'before':'Before cash flow', 'after':'After cash flow'}[o.side],
                    'Source': 'Manual' if o.source == 'manual' else o.source,
                    'Quote listing': o.listing, 'Exchange calendar': o.calendar,
                    'Exchange timezone': o.exchange_timezone} for o in values]),
                    hide_index=True, width='stretch')
