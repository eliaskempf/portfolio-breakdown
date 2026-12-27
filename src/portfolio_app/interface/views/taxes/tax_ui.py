"""On-demand Vorabpauschale estimates; ordinary status stays beside results."""
from portfolio_app.interface.shared.language import column_labels, localized_dialog, format_message, display_date, option_labels, preferences, tr
from copy import deepcopy
from datetime import date
from decimal import Decimal
from hashlib import sha256

import pandas as pd
import streamlit as st
from portfolio_app.interface.shared.display_names import position_names, compact_fund_name

from portfolio_app.portfolio.holdings import DataError
from portfolio_app.interface.shared.list_ui import ListColumn, render_list
from portfolio_app.interface.shared.input_cache import cached_input, file_stamp, observation_snapshot
from portfolio_app.taxes import firds
from portfolio_app.taxes.tax_evidence import (FILE, load_inputs, save_inputs, evidence_key, read_market,
    request_market, cache_path)
from portfolio_app.taxes.tax_service import candidates, result_for, combined, observation_market, index_observations, distribution_evidence, issuer_profiles
from portfolio_app.taxes.vorabpauschale import RULES, EXEMPTIONS, CHURCH_RATES, GUIDANCE, LAW, number, estimate_tax, cents

EXEMPTION_LABELS = ['None / not applied', 'Mixed fund · 15%', 'Equity fund · 30%',
                    'Property fund · 60%', 'Foreign property fund · 80%']


def money(value):
    from portfolio_app.interface.shared.money import euros
    return tr('Unavailable') if value is None else euros(cents(value))


def _component_table(tax, basis_rate, count, total):
    from portfolio_app.interface.shared.money import display_money

    # Streamlit downloads the underlying column names and cell values. Only
    # column titles and Styler's display values should follow the UI locale.
    amount = 'Amount' if count == total else f'Amount ({count}/{total} holdings calculated)'
    components = [('Capital gains tax', tax.capital_tax), ('Solidarity surcharge', tax.solidarity),
                  ('Church tax', tax.church_tax), ('Allowance used', tax.allowance_used)]
    presentation = preferences()
    rows = []
    display_amounts = {}
    for label, value in components:
        rounded = cents(value) if count and value is not None else None
        canonical = display_money(rounded, 'EUR', missing='Unavailable', region='current')
        rows.append((label, canonical))
        display_amounts[canonical] = display_money(rounded, 'EUR', missing=tr('Unavailable'), region=presentation.region)
    rate = f'{basis_rate:.2%}'
    rows.append(('Basiszins', rate))
    frame = pd.DataFrame(rows, columns=['Component', amount])
    if presentation.language == 'en' and presentation.region == 'current':
        st.dataframe(frame, hide_index=True, width='stretch')
        return
    display_amounts[rate] = format_message('{rate:.2%}', rate=basis_rate)
    heading = (tr('Amount') if count == total else
               format_message('Amount ({count}/{total} holdings calculated)', count=count, total=total))
    st.dataframe(frame.style.format({'Component': tr, amount: display_amounts.__getitem__}),
                 column_config={'Component': tr('Component'), amount: heading}, hide_index=True, width='stretch')


def _poll(directory, signature, jobs):
    from portfolio_app.interface.shared.background_ui import status_fragment
    from portfolio_app.market.market_data import coordinator

    @status_fragment()
    def status(poll):
        if (st.session_state.get('main_tabs') != 'Taxes' or st.session_state.get('tax_selection') != signature
                or st.session_state.get('tax_edit_target')):
            return
        if any(coordinator.pending(directory, job) for job in jobs):
            st.caption(tr('Loading tax evidence…'))
            poll(1)
        else:
            st.rerun()

    status()


def _references(directory, year, isins, *, demo, retry):
    """Reuse the parsed index for all selected accounts. Refresh outside the render thread."""
    if not isins or demo:
        return {}, set()
    jobs = set()

    def snapshot(period):
        path = firds.cache_path(directory, period)
        stamp = file_stamp(path)
        cached = cached_input(f'tax_firds_{period}', stamp,
                              lambda: firds.read_snapshot(directory, period), immutable=True)
        # A read-only cache must not trigger endless downloads on rerun.
        from portfolio_app.market.market_data import coordinator
        key = firds.job_key(period)
        attempt = f'tax_firds_attempt_{period}'
        signature = (stamp, date.today())
        if coordinator.pending(directory, key):
            jobs.add(key)
        elif retry or st.session_state.get(attempt) != signature:
            if firds.request_snapshot(directory, period, cached, force=retry):
                st.session_state[attempt] = signature
                jobs.add(key)
        return cached

    # In early January the most recent publication can be in December.
    today = date.today()
    latest_year = firds.publication(today.year, today).year
    period = min(year, latest_year)
    historical = snapshot(period)
    result = {isin: historical for isin in isins}
    # Avoid a second download when history already supplies the class. Never
    # replace a mixed or conflicting historical classification with today's.
    missing = {isin for isin in isins if historical.policies.get(isin, 'Unknown') == 'Unknown'}
    if period < latest_year and missing and (not jobs or retry and historical.as_of):
        current = snapshot(latest_year)
        if current.as_of or not historical.failed_on:
            result.update(dict.fromkeys(missing, current))
    return result, jobs


def _policy_label(market):
    policy = market.get('distribution_policy')
    if not policy:
        return ''
    label = tr(policy)
    if market.get('policy_assumed'):
        label += format_message(' · {year} policy assumed', year=market['distribution_verified_on'][:4])
    return label


def _payout_method(manual, market, prefix):
    default = manual.get('distribution_mode', 'Automatic')
    labels = {'Automatic': tr('Automatic'), 'Accumulating / no distributions': tr('Accumulating / no distributions'),
              'Distributing': tr('Distributing'), 'Manual total': tr('Manual total')}
    if description := _policy_label(market):
        labels['Automatic'] += ' · ' + description
    # Keep previously saved choices editable. Only offer the explicit market
    # assumption when a downloaded total exists, including an observed zero.
    if market.get('distributions') is not None:
        observed = number(market['distributions'])
        labels['Market history'] = (tr('Market history') + ' · ' + money(observed)
                                    if observed else tr('Market history · assume zero payouts'))
    elif default == 'Market history':
        labels['Market history'] = tr('Market history')
    if default == 'Unknown':
        labels['Unknown'] = tr('Unknown')
    return st.radio(tr('Payouts (Ausschüttungen)'), list(labels), format_func=labels.get,
                    index=list(labels).index(default), key=prefix+'mode', horizontal=True,
                    help=tr('Whole-year gross distributions per share, including payments before acquisition. An empty download does not prove zero.'))


def _legacy_zero(manual):
    # Older editors saved zero even when the control was never touched.
    return ('exemption' in manual and not Decimal(manual['exemption'])
            and not manual.get('exemption_confirmed'))


def _exemption_label(manual, market, year):
    if _legacy_zero(manual):
        return tr('Saved 0% · review')
    if 'exemption' in manual:
        return tr('Manual override')
    if 'exemption' in market:
        if market['exemption_checked'][:4] != str(year):
            return format_message('Assumed from {year} profile', year=market['exemption_checked'][:4])
        return tr('Automatic')
    return tr('0% assumed')


def _exemption_choice(manual, market, prefix, year):
    automatic = (format_message('Automatic · {rate:.0%}', rate=market['exemption'])
                 if 'exemption' in market else tr('Automatic · 0% assumed'))
    if 'exemption' in market and market['exemption_checked'][:4] != str(year):
        automatic += ' · ' + _exemption_label({}, market, year)
    labels = {'Automatic': automatic}
    labels.update({value: tr(label) for value, label in zip(EXEMPTIONS, EXEMPTION_LABELS)})
    default = Decimal(manual['exemption']) if 'exemption' in manual else 'Automatic'
    if _legacy_zero(manual):
        default = 'Saved'
        labels[default] = tr('Saved 0% · review')
    return st.radio(tr('Teilfreistellung'), list(labels), index=list(labels).index(default),
                    format_func=labels.get, key=prefix+'exemption', horizontal=True,
                    help=tr('Use the German tax classification for this share class and year. Automatic uses the latest recorded classification if available.'))


def _review(directory, raw, revision, item, year, manual, market, inputs, lots, fingerprint):
    key = evidence_key(year, item.instrument)
    token = sha256((key+item.key+str(revision)).encode()).hexdigest()[:16]
    generation = st.session_state.get('tax_edit_generation', 0)
    prefix = f'tax_review_{token}_{generation}_'
    st.caption(tr('Fund inputs apply across all accounts. Prices and payouts are in EUR per share.'))
    mode = _payout_method(manual, market, prefix)
    with st.form(prefix+'form', border=False):
        is_fund = True if item.is_fund else st.checkbox(tr('Investment fund'), value=manual.get('is_fund', False), key=prefix+'fund')
        total, expected = '', '0'
        with st.container():
            forecast = year == date.today().year
            accumulating = mode == 'Accumulating / no distributions' or (
                mode == 'Automatic' and market.get('distribution_policy') == 'Accumulating')
            if mode in ('Manual total', 'Distributing'):
                label = 'Gross payouts so far per share (€)' if forecast else 'Gross payouts per share (€)'
                observed = market.get('distributions') if market.get('distribution_count') else None
                placeholder = str(observed) if mode == 'Distributing' and observed is not None else ''
                total = st.text_input(tr(label), value=manual.get('distributions') or '', key=prefix+'distribution',
                                      placeholder=placeholder, help=tr('Distributing uses available market payouts when left blank. Manual total requires an amount.'))
            can_add = mode in ('Manual total', 'Distributing') or (mode == 'Market history' and market.get('distributions') is not None)
            can_add |= mode == 'Automatic' and not accumulating and bool(market.get('distribution_count'))
            if forecast and (can_add or number(manual.get('expected_distributions') or '0')):
                expected = st.text_input(tr('Additional expected payouts'), value=manual.get('expected_distributions') or '0', key=prefix+'expected')
        exemption = _exemption_choice(manual, market, prefix, year)
        missing_prices = inputs.start_price is None or inputs.end_price is None
        with st.expander(tr('Price overrides'), expanded=missing_prices):
            a, b = st.columns(2)
            start = a.text_input(tr('Year-start price override'), value=manual.get('start_price') or '',
                                 placeholder=str(market.get('start_price') or tr('Missing')), key=prefix+'start')
            end = b.text_input(tr('Year-end price override'), value=manual.get('end_price') or '',
                               placeholder=str((item.current_price if forecast else None) or market.get('end_price') or tr('Missing')), key=prefix+'end')
            basis_options = ['Market-price estimate', 'Redemption prices', 'Statutory market-price fallback']
            basis = st.radio(tr('Price basis'), basis_options, format_func=option_labels(), horizontal=True,
                             index=basis_options.index(manual.get('price_basis', basis_options[0])), key=prefix+'basis')
        source = st.text_input(tr('Evidence / assumption'), value=manual.get('source', ''), key=prefix+'source',
            help=tr('Identify the fund document or state the assumption. Manual entries are not independently verified.'))
        split_review = st.checkbox(tr('Split quantities and per-share units reviewed'), value=manual.get('split_units_reviewed', False), key=prefix+'split') if item.holding.splits or market.get('splits') else False
        ownership_key = evidence_key(year, item.key)
        override = raw.get('ownership', {}).get(ownership_key)
        review_lots = (override.get('fingerprint') != fingerprint if override else
                       bool(item.holding.issues) or any(l.quantity and not l.acquired for l in lots))
        with st.expander(format_message('Acquisition lots · {account}', account=item.account), expanded=review_lots):
            use_lots = st.checkbox(tr('Use reviewed remaining lots'), value=bool(override), key=prefix+'use_lots',
                                  help=tr('A calculator-only assumption. Portfolio transactions and balances remain unchanged. Re-review after history changes.'))
            rows = override['lots'] if override else [{'quantity': str(l.quantity), 'acquired': l.acquired or ''} for l in lots]
            table = pd.DataFrame([{'Shares': row['quantity'], 'Acquired': row.get('acquired') or ''} for row in rows], columns=['Shares', 'Acquired'])
            edited = st.data_editor(table, num_rows='dynamic', hide_index=True, key=prefix+'lots',
                                   column_config={**column_labels('Shares'), 'Acquired': st.column_config.TextColumn(tr('Acquired'), help=tr('YYYY-MM-DD; any known date before the calculation year suffices for older shares.'))})
        with st.container(horizontal=True):
            save = st.form_submit_button(tr('Save tax inputs'), type='primary')
            cancel = st.form_submit_button(tr('Cancel'))
        if cancel:
            _close_edit()
            st.rerun()
        if save:
            try:
                update = deepcopy(raw)
                value = dict(is_fund=is_fund, start_price=start.strip(), end_price=end.strip(), price_basis=basis,
                             distribution_mode=mode, distributions=total.strip(), expected_distributions=expected.strip() or '0',
                             source=source.strip(), split_units_reviewed=split_review)
                if exemption == 'Saved':
                    value['exemption'] = manual['exemption']
                elif exemption != 'Automatic':
                    value['exemption'] = str(exemption)
                    if exemption == 0:
                        value['exemption_confirmed'] = True
                if mode == 'Manual total' and not value['distributions']:
                    raise DataError('Enter gross payouts per share')
                if accumulating and number(value['expected_distributions']):
                    raise DataError('Set expected payouts to zero or choose a different payout method.')
                if any(value[f] for f in ('start_price', 'end_price', 'distributions')) and not value['source']:
                    raise DataError('Add the evidence source or an explicit assumption.')
                update['funds'][key] = value
                update.setdefault('ownership', {})
                if use_lots:
                    from portfolio_app.taxes.vorabpauschale import TaxLot
                    reviewed = []
                    for row in edited.to_dict('records'):
                        qty = number(row['Shares'], 'Shares')
                        acquired = str(row['Acquired']).strip()
                        lot = TaxLot(qty, acquired)
                        if not acquired or acquired > min(f'{year}-12-31', date.today().isoformat()):
                            raise DataError('Supply an acquisition date on or before the calculation boundary.')
                        reviewed.append({'quantity': str(lot.quantity), 'acquired': acquired})
                    update['ownership'][ownership_key] = {'lots': reviewed, 'fingerprint': fingerprint}
                else:
                    update['ownership'].pop(ownership_key, None)
                save_inputs(directory, update, revision)
                _close_edit()
                st.rerun()
            except (DataError, ValueError) as exc:
                st.error(tr(str(exc)))


def _automatic_accumulation(manual, market):
    return manual.get('distribution_mode', 'Automatic') == 'Automatic' and market.get('distribution_policy') == 'Accumulating'


def _fund_input_rows(item, manual, market, inputs, forecast):
    manual_evidence = ' · '.join(filter(None, [tr('Manual override'), manual.get('source')]))
    def price_evidence(field, day, value):
        if manual.get(field) not in ('', None):
            return manual_evidence
        return day if value is not None else ''

    end_day = item.quote_date if forecast and item.current_price is not None else market.get('end_date', '')
    mode = manual.get('distribution_mode', 'Automatic')
    if inputs.distributions is None:
        payout_evidence = ''
    elif mode == 'Manual total' or (mode == 'Distributing' and manual.get('distributions')):
        payout_evidence = manual_evidence
    elif mode == 'Accumulating / no distributions':
        payout_evidence = ' · '.join(filter(None, [tr('Assumed no distributions'), manual.get('source')]))
    elif _automatic_accumulation(manual, market):
        payout_evidence = _policy_label(market)
    else:
        payout_evidence = tr('Market history') if mode == 'Automatic' else tr('Market history (selected)')
    if forecast and inputs.distributions is not None and number(manual.get('expected_distributions') or '0'):
        payout_evidence += tr(' + expected payouts')
    return [
        (tr('Year-start price'), money(inputs.start_price), price_evidence('start_price', market.get('start_date', ''), inputs.start_price)),
        (tr('Year-end price'), money(inputs.end_price), price_evidence('end_price', end_day, inputs.end_price)),
        (tr('Payouts per share'), money(inputs.distributions), payout_evidence),
        (tr('Teilfreistellung'), format_message('{exemption:.0%}', exemption=inputs.exemption), _exemption_label(manual, market, inputs.year)),
        (tr('Price basis'), tr(inputs.basis), ''),
    ]


def _close_edit():
    st.session_state.pop('tax_edit_target', None)
    # A submitted native form can retain client values after the dialog unmounts.
    st.session_state['tax_edit_generation'] = st.session_state.get('tax_edit_generation', 0) + 1


@localized_dialog('Fund tax inputs', width='large', on_dismiss=_close_edit)
def _edit_inputs(directory, raw, revision, entry, year, forecast, fingerprint, label):
    item, manual, market, inputs, result, lots = entry
    st.markdown(f'**{label}** · {item.account} · {year}')
    with st.container():
        if result.issues:
            st.caption(' · '.join(tr(issue) for issue in result.issues))
        if 'exemption' not in manual and 'exemption' not in market:
            st.caption(tr('Check Teilfreistellung · 0% assumed until you choose a rate'))
    _review(directory, raw, revision, item, year, manual, market, inputs, lots, fingerprint)
    with st.expander(tr('Inputs used in this estimate')):
        st.dataframe(pd.DataFrame(_fund_input_rows(item, manual, market, inputs, forecast),
            columns=['Input', 'Value', 'Evidence']), column_config=column_labels('Input', 'Value', 'Evidence'), hide_index=True, width='stretch')
        if market.get('exemption_source'):
            st.markdown(format_message('[Share class and Teilfreistellung]({source}) · checked {day}',
                source=market['exemption_source'], day=display_date(date.fromisoformat(market['exemption_checked']))))
        sources = market.get('conflicting_sources', ())
        if market.get('distribution_source') and market['distribution_source'] != market.get('exemption_source'):
            sources = [(market['distribution_policy'], market['distribution_verified_on'], market['distribution_source'])]
        for policy, checked, source in sources:
            label = tr(policy)
            if source.startswith('https://firds.esma.europa.eu/'):
                label += ' · ESMA FIRDS'
            if source.startswith('https://'):
                st.markdown(f'[{label}]({source}) · {display_date(date.fromisoformat(checked))}')
            else:
                st.text(f'{label} · {source} · {checked}')
        if market.get('source'):
            st.caption(market['source'])
        if market.get('error'):
            st.caption(tr(market['error']))


def _rate_summary(manual, market, inputs):
    """Visible rate and locale-independent qualification for the existing CSV status."""
    if _legacy_zero(manual):
        return tr('Teilfreistellung · saved 0% · review'), 'Teilfreistellung 0% saved · review'
    if 'exemption' in manual:
        return format_message('Teilfreistellung {rate:.0%}', rate=inputs.exemption), ''
    if 'exemption' not in market:
        return tr('Teilfreistellung · 0% assumed'), 'Teilfreistellung 0% assumed'
    checked = market['exemption_checked']
    if checked[:4] != str(inputs.year):
        return (format_message('Teilfreistellung {rate:.0%} assumed · {year} profile', rate=inputs.exemption, year=checked[:4]),
                f'Teilfreistellung {inputs.exemption:.0%} assumed ({checked})')
    return (format_message('Teilfreistellung {rate:.0%} · {year} profile', rate=inputs.exemption, year=checked[:4]),
            f'Teilfreistellung {inputs.exemption:.0%} ({checked})')


def _fund_rows(prepared, labels, forecast, church):
    fund_rows, display_rows = [], []
    for item, manual, market, inputs, result, lots in prepared:
        status = result.issues
        if not status:
            if not lots and not forecast:
                status = ('No shares at year-end',)
            elif _automatic_accumulation(manual, market) and inputs.distributions == 0:
                status = ('Accumulating',)
            else:
                status = ('Calculated',)
        rate, qualification = _rate_summary(manual, market, inputs)
        mode = manual.get('distribution_mode', 'Automatic')
        policy = ''
        if mode == 'Automatic':
            if market.get('policy_assumed'):
                policy = 'Policy assumed from another year'
            elif market.get('distribution_policy') in ('Distributing', 'Mixed') and not result.issues:
                policy = market['distribution_policy']
        elif mode == 'Market history' and not market.get('distribution_count') and inputs.distributions is not None:
            policy = 'Zero payouts assumed'
        elif mode != 'Unknown' and not (mode == 'Distributing' and inputs.payout_issue in status):
            policy = mode
        row = {'id': item.key, 'Fund': item.name, 'Account': item.account,
               'Vorabpauschale': float(result.gross) if result.gross is not None else None,
               'Tax before allowance': float(estimate_tax(result.taxable, church_rate=church).total) if result.taxable is not None else None,
               'Status': ' · '.join(filter(None, (*status, policy, qualification)))}
        fund_rows.append(row)
        name = labels[item.key]
        display_rows.append(dict(row, Fund=name, exemption=rate, policy=tr(policy),
            openLabel=format_message('Review inputs for {holding}', holding=f'{name} · {item.account}'),
            Status=' · '.join(tr(issue) for issue in status)))
    return fund_rows, display_rows


def _scope_multiselect(label, options, key):
    """Keep the chosen scope even while some holdings are temporarily ineligible."""
    intent_key = 'tax_filter_intent_' + key
    intent = st.session_state.get(intent_key)
    visible = list(options) if intent is None else [value for value in intent if value in options]
    # A remounted multiselect initializes its browser chips from default.
    widget_key = key + '_' + sha256(repr(options).encode()).hexdigest()[:16]

    def remember():
        chosen = st.session_state[widget_key]
        if chosen and len(chosen) == len(options):
            st.session_state.pop(intent_key, None)
        else:
            st.session_state[intent_key] = {value: options[value] for value in chosen}

    selected = st.multiselect(tr(label), list(options), default=visible, format_func=options.get,
                              key=widget_key, on_change=remember)
    unavailable = [name for value, name in (intent or {}).items() if value not in options]
    return selected, unavailable


def render_taxes(directory, holdings, journal, funds=(), valued=None, *, demo=False):
    try:
        raw, revision = cached_input('tax_inputs', file_stamp(directory/FILE), lambda: load_inputs(directory))
        with st.container(key='tax_toolbar'):
            title, year_slot, filter_slot, settings_slot, refresh_slot = st.columns([3, 1, 1.1, 1.3, 1], vertical_alignment='bottom')
        title.subheader(tr('Vorabpauschale'))
        years = [y for y in reversed(RULES) if y <= date.today().year]
        year = year_slot.selectbox(tr('Calculation year'), years, key='tax_year', label_visibility='collapsed')
        forecast = year == date.today().year
        boundary = min(f'{year}-12-31', date.today().isoformat())
        fingerprint = sha256(repr((journal, holdings.to_dict('records'))).encode()).hexdigest()
        # Eligibility uses fund identities. Constituent rows and weights have no
        # bearing on which purchased lots appear in the calculator.
        fund_isins = frozenset((fund.isin, tuple(fund.tickers)) for fund in funds)
        all_items = cached_input('tax_candidates', (fingerprint, boundary, fund_isins),
            lambda: candidates(holdings, journal, boundary, funds, valued), immutable=True)
        if forecast and valued is not None:
            from dataclasses import replace
            prices = {r['position_id']: r for r in valued.to_dict('records')}
            refreshed = []
            for item in all_items:
                quote = next((prices[p] for p in item.holding.positions if p in prices and prices[p].get('quote_currency') == 'EUR'), {})
                price = quote.get('current_price')
                try:
                    price = number(price) if price is not None else None
                except DataError:
                    price = None
                refreshed.append(replace(item, current_price=price, quote_date=str(quote.get('price_observed_at', ''))[:10]))
            all_items = tuple(refreshed)
        names = position_names(holdings, account='separate')
        labels = {item.key: next((names[pid] for pid in item.holding.positions if pid in names),
                                 compact_fund_name(item.name)) for item in all_items}
        with filter_slot.popover(tr('Filter'), width='stretch'):
            include_other = st.checkbox(tr('Include unclassified funds'), key='tax_include_other')
            items = [c for c in all_items if include_other or c.is_fund or raw['funds'].get(evidence_key(year, c.instrument), {}).get('is_fund')]
            eligible_count = len(items)
            accounts = sorted({c.account for c in items})
            workspace = sha256(str(directory.resolve()).encode()).hexdigest()[:16]
            chosen_accounts, unavailable_accounts = _scope_multiselect('Broker / account',
                {account: account for account in accounts}, 'tax_accounts_'+workspace)
            items = [c for c in items if c.account in chosen_accounts]
            options = {c.key: c for c in items}
            selected, unavailable_funds = _scope_multiselect('ETFs',
                {key: f'{labels[key]} · {item.account}' for key, item in options.items()}, 'tax_funds_'+workspace)
        items = [options[k] for k in selected]
        selection = (str(directory), year, tuple(selected))
        st.session_state['tax_selection'] = selection
        if st.session_state.get('tax_allowance_scope') != selection:
            st.session_state['tax_allowance_reset'] = bool(st.session_state.get('tax_allowance'))
            st.session_state['tax_allowance_scope'] = selection
            st.session_state['tax_allowance'] = 0.
        with settings_slot.popover(tr('Tax settings'), width='stretch'):
            allowance = st.number_input(format_message('Available allowance · {year} (€)', year=year + 1), min_value=0., step=100., key='tax_allowance',
                help=tr('Remaining allowance for the selected funds in the receipt year. Applied once; changing the scope resets it.'))
            church = st.radio(tr('Church tax'), list(CHURCH_RATES), horizontal=True, index=CHURCH_RATES.index(Decimal(raw['settings'].get('church_rate', '0'))),
                format_func=lambda r: f'{r:.0%}', key='tax_church')
        if church != Decimal(raw['settings'].get('church_rate', '0')):
            update = deepcopy(raw)
            update['settings']['church_rate'] = str(church)
            save_inputs(directory, update, revision)
            raw, revision = load_inputs(directory)
        manual_by_id = {i.instrument: raw['funds'].get(evidence_key(year, i.instrument), {}) for i in items}
        confirmed = [i for i in items if i.is_fund or manual_by_id[i.instrument].get('is_fund')]
        market_items = {i.key for i in confirmed if i.ticker}
        automatic_isins = {i.isin for i in confirmed if i.isin and RULES[year].basis_rate > 0
                           and manual_by_id[i.instrument].get('distribution_mode', 'Automatic') == 'Automatic'
                           and (i.holding.lots or i.holding.issues or evidence_key(year, i.key) in raw.get('ownership', {}))}
        can_refresh = bool(market_items or automatic_isins)
        refresh_help = ('Select a fund with a linked ticker or ISIN in Filter to refresh tax data.'
                        if not can_refresh else 'Demo prices and payouts are fixed.' if demo else 'Refresh prices, payouts and fund policies.')
        retry = refresh_slot.button(tr('Refresh'), icon=':material/refresh:',
            disabled=demo or not can_refresh, key='tax_refresh', help=tr(refresh_help))
        if allowance:
            st.session_state.pop('tax_allowance_reset', None)
        elif st.session_state.get('tax_allowance_reset'):
            st.caption(tr('Allowance reset to €0 for this selection. Adjust it in Tax settings.'))
        unavailable = unavailable_accounts + unavailable_funds
        if unavailable:
            summary = ', '.join(unavailable[:2])
            if len(unavailable) > 2:
                summary += f' (+{len(unavailable) - 2} more)'
            st.caption(format_message('Outside this selection · {summary}', summary=summary), help=', '.join(unavailable))
        if not items:
            if st.session_state.get('tax_edit_target'):
                _close_edit()
            st.caption(tr('No funds selected · adjust Filter'))
            return
        from portfolio_app.analytics.fundamentals import load_fee_overrides
        store, observation_revision = observation_snapshot(directory)
        observations = cached_input('tax_observations', observation_revision,
                                    lambda: index_observations(store), immutable=True)
        policies = cached_input('tax_policies', file_stamp(directory/'fund-fees.json'), lambda: load_fee_overrides(directory/'fund-fees.json'))
        profiles = issuer_profiles(funds)
        references, jobs = _references(directory, year, automatic_isins, demo=demo, retry=retry)
        prepared, requested = [], set()
        for item in items:
            manual = manual_by_id[item.instrument]
            fetched = cached_input('tax_market:'+evidence_key(year, item.instrument), file_stamp(cache_path(directory, year, item.instrument)),
                lambda: read_market(directory, year, item.instrument))
            recorded = observation_market(item, observations, year, boundary)
            # A failed fetch must not hide valid observations already in history.
            market = dict(recorded, **{k: v for k, v in fetched.items() if v is not None})
            market = distribution_evidence(item, market, policies, year=year, reference=references.get(item.isin),
                                           profile=profiles.get(item.isin or item.instrument))
            inputs, result, lots = result_for(item, year, manual, market, forecast=forecast,
                override=raw.get('ownership', {}).get(evidence_key(year, item.key)), fingerprint=fingerprint)
            needs_market = inputs.start_price is None or inputs.end_price is None or inputs.distributions is None
            # Revalidate dated payout observations when no manual/policy evidence supplies them.
            mode = manual.get('distribution_mode', 'Automatic')
            needs_market |= (mode == 'Market history' or (mode == 'Distributing' and not manual.get('distributions'))
                             or (mode == 'Automatic' and (market.get('policy_assumed') or market.get('distribution_policy') != 'Accumulating')))
            if RULES[year].basis_rate <= 0 or (not lots and not item.holding.issues):
                needs_market = False
            if item.instrument not in requested and not demo and (needs_market or retry) and item.key in market_items:
                requested.add(item.instrument)
                if request_market(directory, year, item.instrument, item.ticker, force=retry, cached=fetched):
                    jobs.add(('tax', year, item.instrument))
            prepared.append((item, manual, market, inputs, result, lots))
        gross, tax, count, total = combined([p[4] for p in prepared], Decimal(str(allowance)), church)
        a, b, c = st.columns(3)
        a.metric(tr('Estimated tax') if count == total else tr('Partial tax subtotal'), money(tax.total) if count else '—',
            help=tr('Capital gains tax, solidarity surcharge and selected church tax, after the available allowance. No loss offsets.'))
        b.metric(tr('Vorabpauschale'), money(gross) if count else '—', help=tr('Fund amount before Teilfreistellung.'))
        c.metric(tr('Taxable amount'), money(tax.taxable) if count else '—', help=tr('After each fund’s selected Teilfreistellung, before allowance.'))
        with c.container():
            if any(result.gross and (_legacy_zero(manual) or ('exemption' not in manual and 'exemption' not in market))
                   for _, manual, market, _, result, _ in prepared):
                st.caption(tr('0% Teilfreistellung applied · check marked funds'))
        bases = {inputs.basis for _, _, _, inputs, _, _ in prepared}
        basis = next(iter(bases)) if len(bases) == 1 else 'Mixed price bases'
        scope = format_message(' · {selected} of {total} fund holdings selected', selected=len(items), total=eligible_count) if len(items) < eligible_count else ''
        st.caption(format_message('{mode} · {basis}{scope} · {count}/{total} calculated · receipt {day}',
            mode=tr('Forecast' if forecast else 'Historical estimate'), basis=tr(basis), scope=scope,
            count=count, total=total, day=display_date(date.fromisoformat(RULES[year].receipt_date))))
        fund_rows, display_rows = _fund_rows(prepared, labels, forecast, church)
        context = f'tax_results_{workspace}_{year}'
        def review_holding(event):
            st.session_state['tax_edit_target'] = (context, event['id'])

        columns = [
            ListColumn('Fund', 'Fund', translate_label=True, secondary='exemption'), ListColumn('Account', 'Account', translate_label=True),
            ListColumn('Vorabpauschale', 'Vorabpauschale', numeric=True, prefix='€', translate_label=True),
            ListColumn('Tax before allowance', 'Tax before allowance', numeric=True, prefix='€', translate_label=True),
            ListColumn('Status', 'Status', translate_label=True, secondary='policy'),
        ]
        list_key = f'tax_results_{st.session_state.get("tax_edit_generation", 0)}'
        render_list(display_rows, columns, title=tr('Fund tax estimates'), key=list_key, context=context,
                    on_open=review_holding, open_label=tr('Review inputs'))
        with st.expander(tr('Calculation and sources')):
            st.download_button(tr('Download fund estimates'),
                data=lambda: pd.DataFrame(fund_rows, columns=[column.key for column in columns]).to_csv(index=False),
                file_name=f'fund-tax-estimates-{year}.csv', mime='text/csv', on_click='ignore')
            _component_table(tax, RULES[year].basis_rate, count, total)
            if references:
                st.markdown(format_message('[ESMA FIRDS]({url}) · payout policy derived from ETF classification codes', url=firds.REGISTER))
                if any(ref.failed_on for ref in references.values()):
                    st.caption(tr('Policy refresh failed · using available evidence'))
            st.caption(tr('Current-year forecasts keep holdings and prices unchanged. Observed payouts plus any additional expected payouts are used. Market prices are estimates; no tax is posted.'))
            st.markdown(format_message('[§18 InvStG]({law}) · [BMF guidance]({guidance}) · [Basiszins]({source})',
                law=LAW, guidance=GUIDANCE, source=RULES[year].source))
            st.markdown(tr('[Teilfreistellung](https://www.gesetze-im-internet.de/invstg_2018/__20.html) · [Tax formula](https://www.gesetze-im-internet.de/estg/__32d.html) · [Solidarity surcharge](https://www.gesetze-im-internet.de/solzg_1995/__4.html)'))
        cache = st.session_state.get('parsed_inputs', {})
        for stale in [k for k in cache if k.startswith('tax_market:')][:-128]:
            cache.pop(stale, None)
        target = st.session_state.get('tax_edit_target')
        if target:
            entry = next((entry for entry in prepared if entry[0].key == target[1]), None)
            if target[0] == context and entry is not None:
                _edit_inputs(directory, raw, revision, entry, year, forecast, fingerprint, labels[entry[0].key])
                return
            _close_edit()
        if jobs:
            _poll(directory, selection, jobs)
    except (DataError, ValueError) as exc:
        st.error(tr(str(exc)))
