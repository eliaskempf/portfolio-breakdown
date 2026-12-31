"""Fund and account review. Preview edits in the dialog before saving them."""
from copy import deepcopy
from datetime import date
from decimal import Decimal
from hashlib import sha256

import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.language import (column_labels, display_date, format_message,
    localized_dialog, option_labels, tr)
from portfolio_app.interface.shared.money import euros
from portfolio_app.interface.shared.render_sections import render_sections
from portfolio_app.interface.shared.source_text import literal_label, source_url
from portfolio_app.interface.views.taxes.tax_sources import current_source, observation_source, policy_entries
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.position_entry import compact_decimal, decimal_input
from portfolio_app.taxes.tax_evidence import evidence_key, save_inputs
from portfolio_app.taxes.tax_service import PolicyOrigin, result_for
from portfolio_app.taxes.vorabpauschale import EXEMPTIONS, TaxLot, cents, estimate_tax, number

EXEMPTION_LABELS = ['None / not applied', 'Mixed fund · 15%', 'Equity fund · 30%',
                    'Property fund · 60%', 'Foreign property fund · 80%']
ACCUMULATING = 'Accumulating / no distributions'
BASES = ['Market-price estimate', 'Redemption prices', 'Statutory market-price fallback']


def legacy_zero(manual):
    # Older editors saved zero even when the control was never touched.
    return ('exemption' in manual and not Decimal(manual['exemption'])
            and not manual.get('exemption_confirmed'))


def close_edit():
    st.session_state.pop('tax_edit_target', None)
    st.session_state.pop('tax_edit_draft', None)
    st.session_state.pop('tax_edit_prefix', None)
    st.session_state['tax_edit_generation'] = st.session_state.get('tax_edit_generation', 0) + 1


def _active_draft(key):
    # A queued widget event can outlive Cancel or arrive after a new review opens.
    prefix = st.session_state.get('tax_edit_prefix')
    if prefix and key.startswith(prefix):
        return st.session_state.get('tax_edit_draft')
    return None


def _reset(key, automatic):
    draft = _active_draft(key)
    if draft is not None:
        st.session_state[key] = automatic
        draft[key] = None


def _remember(key):
    # A conditional input can unmount while switching policy. Keep the
    # actual draft so a remount never turns a market value into an override.
    draft = _active_draft(key)
    if draft is not None and key in st.session_state:
        value = st.session_state[key]
        draft[key] = None if value in ('', None) else value


def _status(key, manual, automatic, label, status):
    if manual:
        with st.container(horizontal=True, vertical_alignment='center', gap='xsmall'):
            caption = 'Confirm this rate' if st.session_state[key] == 'Saved' else 'Manually set'
            st.caption(tr(caption), width='content')
            st.button(tr(label), key=key+'_reset', type='tertiary', on_click=_reset, args=(key, automatic))
    elif status:
        st.caption(status)


def _choice(key, title, labels, saved, detected, placeholder, status, reset, help_text):
    # The displayed option and the decision to override it are independent.
    # This also preserves manual choices that happen to match today's evidence.
    draft = st.session_state.tax_edit_draft.get(key, saved)
    explicit = draft is not None
    options = list(labels)
    initial = draft if explicit else detected
    selected = st.radio(tr(title), options, index=options.index(initial) if initial is not None else None,
                        horizontal=True, format_func=labels.get, key=key,
                        on_change=_remember, args=(key,), help=help_text)
    if selected is None:
        status = ' · '.join(filter(None, (tr(placeholder), status)))
    _status(key, explicit, detected, reset, status)
    return selected, explicit


def _source(policy, day, source, origin=PolicyOrigin.PROFILE):
    label = tr(policy)
    if origin is PolicyOrigin.FIRDS:
        label += ' · ' + tr('Derived from ESMA FIRDS classification codes')
    elif origin is PolicyOrigin.FEE_OVERRIDE:
        label += ' · ' + tr('Saved fund fee')
    stamp = display_date(date.fromisoformat(day))
    if source.startswith('https://') and (link := source_url(source)):
        return f'[{label}]({link}) · {stamp}'
    return f'{label} · {literal_label(source)} · {stamp}'


def _policy(manual, market, prefix):
    saved = manual.get('distribution_mode', 'Automatic')
    labels = {ACCUMULATING: tr('Accumulating'), 'Distributing': tr('Distributing'),
              'Manual total': tr('Manual total')}
    observed = market.get('distributions')
    if observed is not None:
        amount = number(observed)
        labels['Market history'] = (tr('Market history') + ' · ' + euros(amount)
                                    if amount else tr('Market history · assume zero payouts'))
    elif saved == 'Market history':
        labels['Market history'] = tr('Market history')
    if saved == 'Unknown':
        labels['Unknown'] = tr('Unknown')
    policy = market.get('distribution_policy')
    detected = {'Accumulating': ACCUMULATING, 'Distributing': 'Distributing'}.get(policy)
    status = tr('Automatically detected') if detected else ''
    if (not detected and policy != 'Conflict' and not manual.get('payout_override')
            and market.get('distribution_count') and observed and number(observed)):
        detected, status = 'Market history', tr('Observed payouts')
    if market.get('policy_assumed'):
        status = format_message('Assumed from {year} profile', year=market['distribution_verified_on'][:4])
    help_text = tr('Whole-year gross distributions per share, including payments before acquisition. An empty download does not prove zero.')
    mode = st.session_state.tax_edit_draft.get(prefix+'mode', None if saved == 'Automatic' else saved)
    if mode is None:
        for source in policy_entries(market):
            help_text += '\n\n' + _source(*source)
    if observed is not None and (mode or detected) == 'Market history':
        # Market history can be selected without a separate amount field.
        help_text += '\n\n' + tr('Market history') + ' · ' + observation_source(market, 'distributions', display=True)
    selected, explicit = _choice(prefix+'mode', 'Distribution policy', labels,
        None if saved == 'Automatic' else saved, detected, 'Select distribution policy',
        status, 'Reset policy', help_text)
    return selected, selected if explicit else 'Automatic'


def _exemption(manual, market, prefix, year):
    labels = {value: tr(label) for value, label in zip(EXEMPTIONS, EXEMPTION_LABELS)}
    saved = Decimal(manual['exemption']) if 'exemption' in manual else None
    if legacy_zero(manual):
        saved = 'Saved'
        labels[saved] = tr('Saved 0% · review')
    status = tr('Check Teilfreistellung')
    help_text = tr('Use the German tax classification for this share class and year. Automatic uses the latest recorded classification if available.')
    if 'exemption' in market:
        checked = market['exemption_checked']
        status = (tr('Automatically detected') if checked[:4] == str(year) else
                  format_message('Assumed from {year} profile', year=checked[:4]))
        if st.session_state.tax_edit_draft.get(prefix+'exemption', saved) is None:
            help_text += '\n\n' + _source('Teilfreistellung', checked, market['exemption_source'])
    selected, explicit = _choice(prefix+'exemption', 'Teilfreistellung', labels, saved, market.get('exemption'),
        'None · 0% assumed', status, 'Reset rate', help_text)
    if not explicit:
        return {}
    if selected == 'Saved':
        return {'exemption': manual['exemption']}
    return {'exemption': str(selected), **({'exemption_confirmed': True} if selected == 0 else {})}


def _amount(key, label, saved, detected, status, reset, help_text=None):
    value = compact_decimal(detected)
    draft = st.session_state.tax_edit_draft.get(key, saved)
    explicit = draft not in (None, '')
    initial = str(draft) if explicit else value
    field = st.text_input(tr(label), value=initial, placeholder=tr('Missing'), key=key,
                          on_change=_remember, args=(key,), help=tr('Manually set') if explicit else help_text).strip()
    if not field and value:
        status = format_message('Using {amount}', amount=euros(number(value)))
    _status(key, bool(field and explicit), value, reset, status)
    return field if explicit else ''


def _prices(item, manual, market, prefix, forecast):
    current = forecast and item.current_price is not None
    prices = {}
    for column, field, label, reset in zip(st.columns(2), ('start_price', 'end_price'),
            ('Year-start price', 'Year-end price'), ('Reset start price', 'Reset end price')):
        latest = current and field == 'end_price'
        amount = item.current_price if latest else market.get(field)
        day = item.quote_date if latest else market.get(field.replace('price', 'date'))
        status = tr('Recorded EUR close') if field in market.get('recorded_fields', ()) else tr('Market price')
        if latest:
            status = tr(market.get('quote_label', 'Latest market price'))
        if amount is None:
            status = ''
        elif day:
            try:
                status += ' · ' + display_date(date.fromisoformat(day))
            except ValueError:
                pass  # A provider's unparseable timestamp is not a verified date.
        with column:
            prices[field] = _amount(prefix+field, label, manual.get(field), amount, status, reset,
                current_source(item, market, display=True) if latest else observation_source(market, field, display=True))
    prices['price_basis'] = BASES[0]
    if all(prices[field] for field in ('start_price', 'end_price')):
        prices['price_basis'] = st.radio(tr('Price basis'), BASES, format_func=option_labels(), horizontal=True,
            index=BASES.index(manual.get('price_basis', BASES[0])), key=prefix+'basis')
    return prices


def _payouts(manual, market, prefix, forecast, selected, mode):
    total, expected = '', '0'
    observed = market.get('distributions') if market.get('distribution_count') else None
    saved = manual.get('distributions') if manual.get('distribution_mode') == 'Distributing' else manual.get('payout_override')
    can_enter = selected in ('Manual total', 'Distributing') or (mode == 'Automatic' and saved not in ('', None))
    show_expected = forecast and (can_enter or selected == 'Market history'
                                  or number(manual.get('expected_distributions') or '0'))
    fields = st.columns(2) if can_enter and show_expected else (st.container(),)
    if can_enter:
        with fields[0]:
            label = 'Gross payouts so far per share (€)' if forecast else 'Gross payouts per share (€)'
            if selected == 'Manual total':
                key = prefix+'total'
                initial = manual.get('distributions') if manual.get('distribution_mode') == 'Manual total' else None
                total = st.text_input(tr(label), value=st.session_state.tax_edit_draft.get(key, initial) or '',
                                      key=key, on_change=_remember, args=(key,), help=tr('Manually set')).strip()
            else:
                total = _amount(prefix+'paid', label, saved, observed,
                    tr('Observed payouts') if observed is not None else '', 'Reset payouts',
                    observation_source(market, 'distributions', display=True) if observed is not None else None)
    if show_expected:
        with fields[-1]:
            key = prefix+'expected'
            initial = st.session_state.tax_edit_draft.get(key, manual.get('expected_distributions'))
            expected = st.text_input(tr('Additional expected payouts'), value=initial or '0',
                                     key=key, on_change=_remember, args=(key,)).strip() or '0'
    values = dict(distribution_mode=mode, distributions='', expected_distributions=expected)
    if total:
        values['payout_override' if mode == 'Automatic' else 'distributions'] = total
    return values


def _ownership(item, override, fingerprint, prefix, year):
    if not override and not item.holding.issues and all(l.acquired or not l.quantity for l in item.holding.lots):
        return None
    label = format_message('Complete acquisition history · {account}', account=item.account)
    if not st.checkbox(label, value=bool(override), key=prefix+'use_lots',
                       help=tr('A calculator-only assumption. Portfolio transactions and balances remain unchanged. Re-review after history changes.')):
        return None
    stale = override and override['fingerprint'] != fingerprint
    reviewed = not stale or st.checkbox(tr('Confirm lots after history changes'), key=prefix+'confirm_lots')
    if not reviewed:
        return override
    rows = override['lots'] if override else [{'quantity': str(l.quantity), 'acquired': l.acquired or ''} for l in item.holding.lots]
    table = pd.DataFrame([{'Shares': row['quantity'], 'Acquired': row.get('acquired') or ''} for row in rows], columns=['Shares', 'Acquired'])
    edited = st.data_editor(table, num_rows='dynamic', hide_index=True, key=prefix+'lots',
        column_config={**column_labels('Shares'), 'Acquired': st.column_config.TextColumn(tr('Acquired'),
            help=tr('YYYY-MM-DD; any known date before the calculation year suffices for older shares.'))})
    if edited.empty and not st.checkbox(tr('Confirm no remaining shares'), key=prefix+'zero_lots'):
        raise DataError('Enter the remaining shares or confirm zero holdings.')
    lots = []
    for row in edited.to_dict('records'):
        lot = TaxLot(number(row['Shares'], 'Shares'), str(row['Acquired']).strip())
        if not lot.acquired or lot.acquired > min(f'{year}-12-31', date.today().isoformat()):
            raise DataError('Supply an acquisition date on or before the calculation boundary.')
        lots.append({'quantity': str(lot.quantity), 'acquired': lot.acquired})
    return {'lots': lots, 'fingerprint': fingerprint}


def _preview(result, church):
    if result.issues:
        st.caption(' · '.join(tr(issue) for issue in result.issues))
        return
    tax = estimate_tax(result.taxable, church_rate=church)
    a, b, c = st.columns(3)
    a.metric(tr('Vorabpauschale'), euros(result.gross))
    b.metric(tr('Taxable amount'), euros(cents(result.taxable)))
    c.metric(tr('Tax before allowance'), euros(tax.total))


@localized_dialog('Fund tax inputs', width='medium', on_dismiss=close_edit)
def edit_inputs(directory, raw, revision, entry, year, forecast, fingerprint, label, church):
    item, manual, market, *_ = entry
    fund_key = evidence_key(year, item.instrument)
    ownership_key = evidence_key(year, item.key)
    token = sha256((fund_key+item.key+str(revision)).encode()).hexdigest()[:16]
    prefix = f'tax_review_{token}_{st.session_state.get("tax_edit_generation", 0)}_'
    st.session_state['tax_edit_prefix'] = prefix
    st.session_state.setdefault('tax_edit_draft', {})
    st.markdown(f'**{label}** · {item.account} · {year}')
    st.caption(tr('Fund inputs apply across all accounts. Prices and payouts are in EUR per share.'))
    sections = render_sections(prefix, 'fund', 'choices', 'payouts', 'prices', 'history', 'preview', 'actions')
    with sections['fund']:
        is_fund = item.is_fund or st.checkbox(tr('Investment fund'), value=manual.get('is_fund', False), key=prefix+'fund_check')
    with sections['choices']:
        left, right = st.columns(2)
        with left:
            selected, mode = _policy(manual, market, prefix)
        with right:
            exemption = _exemption(manual, market, prefix, year)
    with sections['payouts']:
        payouts = _payouts(manual, market, prefix, forecast, selected, mode)
    with sections['prices']:
        prices = _prices(item, manual, market, prefix, forecast)
        if market.get('error'):
            st.caption(tr(market['error']))
        if manual.get('source'):
            st.caption(format_message('Saved note · {note}', note=manual['source']))
    value = dict(manual, is_fund=is_fund, **prices)
    for field in ('exemption', 'exemption_confirmed', 'payout_override'):
        value.pop(field, None)
    value.update(exemption)
    value.update(payouts)
    error = ''
    try:
        for field in ('start_price', 'end_price', 'distributions', 'payout_override', 'expected_distributions'):
            if value.get(field) not in (None, '') and value[field] != manual.get(field):
                try:
                    value[field] = str(decimal_input(value[field], field))
                except DataError:
                    raise DataError('Enter a nonnegative amount without thousands separators.') from None
        with sections['history']:
            if item.holding.splits or market.get('splits'):
                value['split_units_reviewed'] = st.checkbox(tr('Split quantities and per-share units reviewed across all accounts'),
                    value=manual.get('split_units_reviewed', False), key=prefix+'split')
            ownership = _ownership(item, raw.get('ownership', {}).get(ownership_key), fingerprint, prefix, year)
        with sections['preview']:
            _, result, _ = result_for(item, year, value, market, forecast=forecast,
                                      override=ownership, fingerprint=fingerprint)
            if value['distribution_mode'] == 'Manual total' and not value['distributions']:
                error = 'Enter gross payouts per share'
            if selected == ACCUMULATING and number(value['expected_distributions']):
                error = 'Set expected payouts to zero or choose a different payout method.'
            if error:
                st.caption(tr(error))
            else:
                _preview(result, church)
    except (ValueError, ArithmeticError) as exc:
        error = str(exc) if isinstance(exc, DataError) else 'Check amounts and acquisition dates.'
        sections['preview'].error(tr(error))
    with sections['actions'], st.container(horizontal=True):
        if st.button(tr('Save tax inputs'), type='primary', key=prefix+'save', disabled=bool(error)):
            update = deepcopy(raw)
            update['funds'][fund_key] = value
            if ownership:
                update.setdefault('ownership', {})[ownership_key] = ownership
            else:
                update.get('ownership', {}).pop(ownership_key, None)
            try:
                save_inputs(directory, update, revision)
            except ValueError as exc:
                sections['preview'].error(tr(str(exc)))
            else:
                close_edit()
                st.rerun()
        if st.button(tr('Cancel'), key=prefix+'cancel'):
            close_edit()
            st.rerun()
