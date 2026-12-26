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
from portfolio_app.taxes.tax_evidence import (FILE, load_inputs, save_inputs, evidence_key, read_market,
    request_market, cache_path)
from portfolio_app.taxes.tax_service import candidates, result_for, combined, observation_market, index_observations, distribution_evidence
from portfolio_app.taxes.vorabpauschale import RULES, EXEMPTIONS, CHURCH_RATES, GUIDANCE, LAW, number, estimate_tax, cents

EXEMPTION_LABELS = ['None / not applied', 'Mixed fund · 15%', 'Equity fund · 30%',
                    'Property fund · 60%', 'Foreign property fund · 80%']
DISTRIBUTIONS = ['Automatic', 'Unknown', 'Accumulating / no distributions', 'Market history', 'Manual total']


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


@st.fragment(run_every=1)
def _poll(directory, signature, instruments):
    from portfolio_app.market.market_data import coordinator
    if st.session_state.get('main_tabs') != 'Taxes' or st.session_state.get('tax_selection') != signature:
        return
    if any(coordinator.pending(directory, ('tax', signature[1], instrument)) for instrument in instruments):
        st.caption(tr('Loading tax evidence…'))
    else:
        st.rerun()


def _review(directory, raw, revision, item, year, manual, market, lots, fingerprint):
    key = evidence_key(year, item.instrument)
    token = sha256((key+item.key+str(revision)).encode()).hexdigest()[:16]
    generation = st.session_state.get('tax_edit_generation', 0)
    prefix = f'tax_review_{token}_{generation}_'
    with st.form(prefix+'form'):
        st.caption(tr('Fund inputs apply across all accounts. Prices and payouts are in EUR per share.'))
        is_fund = True if item.is_fund else st.checkbox(tr('Investment fund'), value=manual.get('is_fund', False), key=prefix+'fund')
        with st.expander(tr('Price overrides')):
            a, b = st.columns(2)
            start = a.text_input(tr('Year-start price override'), value=manual.get('start_price') or '',
                                 placeholder=str(market.get('start_price') or 'Missing'), key=prefix+'start')
            end = b.text_input(tr('Year-end price override'), value=manual.get('end_price') or '',
                               placeholder=str(market.get('end_price') or 'Missing'), key=prefix+'end')
            basis_options = ['Market-price estimate', 'Redemption prices', 'Statutory market-price fallback']
            basis = st.selectbox(tr('Price basis'), basis_options, format_func=option_labels(), index=basis_options.index(manual.get('price_basis', basis_options[0])), key=prefix+'basis')
        default_mode = manual.get('distribution_mode', 'Automatic')
        mode = st.selectbox(tr('Payouts (Ausschüttungen)'), DISTRIBUTIONS, format_func=option_labels(), index=DISTRIBUTIONS.index(default_mode), key=prefix+'mode',
            help=tr('Whole-year gross distributions per share, including payments before acquisition. An empty download does not prove zero.'))
        a, b = st.columns(2)
        total = a.text_input(tr('Annual payout override'), value=manual.get('distributions') or '', key=prefix+'distribution',
                             help=tr('Used with Manual total. For the ongoing year, enter the amount observed so far.'))
        expected = b.text_input(tr('Additional expected payouts'), value=manual.get('expected_distributions') or '0', key=prefix+'expected', disabled=year < date.today().year)
        exemption = st.selectbox(tr('Teilfreistellung'), list(EXEMPTIONS), index=EXEMPTIONS.index(Decimal(manual.get('exemption', '0'))),
                                format_func={value: tr(label) for value, label in zip(EXEMPTIONS, EXEMPTION_LABELS)}.__getitem__, key=prefix+'exemption')
        source = st.text_input(tr('Evidence / assumption'), value=manual.get('source', ''), key=prefix+'source',
            help=tr('Identify the fund document or state the assumption. Manual entries are not independently verified.'))
        split_review = st.checkbox(tr('Split quantities and per-share units reviewed'), value=manual.get('split_units_reviewed', False), key=prefix+'split') if item.holding.splits or market.get('splits') else False
        with st.expander(format_message('Acquisition lots · {account}', account=item.account)):
            ownership_key = evidence_key(year, item.key)
            override = raw.get('ownership', {}).get(ownership_key)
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
                             exemption=str(exemption), source=source.strip(), split_units_reviewed=split_review)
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
                st.error(str(exc))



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
    elif mode == 'Manual total':
        payout_evidence = manual_evidence
    elif mode == 'Accumulating / no distributions':
        payout_evidence = ' · '.join(filter(None, [tr('Assumed no distributions'), manual.get('source')]))
    elif _automatic_accumulation(manual, market):
        payout_evidence = tr('Verified accumulating share class')
    else:
        payout_evidence = tr('Market history') if mode == 'Automatic' else tr('Market history (selected)')
    if forecast and inputs.distributions is not None and number(manual.get('expected_distributions') or '0'):
        payout_evidence += tr(' + expected payouts')
    return [
        (tr('Year-start price'), money(inputs.start_price), price_evidence('start_price', market.get('start_date', ''), inputs.start_price)),
        (tr('Year-end price'), money(inputs.end_price), price_evidence('end_price', end_day, inputs.end_price)),
        (tr('Payouts per share'), money(inputs.distributions), payout_evidence),
        (tr('Teilfreistellung'), format_message('{exemption:.0%}', exemption=inputs.exemption), ''),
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
    if result.issues:
        st.caption(' · '.join(tr(issue) for issue in result.issues))
    elif _automatic_accumulation(manual, market) and inputs.distributions == 0:
        st.caption(tr('Accumulating · payouts €0'))
    with st.expander(tr('Inputs used in this estimate')):
        st.dataframe(pd.DataFrame(_fund_input_rows(item, manual, market, inputs, forecast),
            columns=['Input', 'Value', 'Evidence']), column_config=column_labels('Input', 'Value', 'Evidence'), hide_index=True, width='stretch')
        if market.get('distribution_source'):
            st.markdown(format_message('[Income policy]({distribution_source}) · verified {distribution_verified_on}',
                distribution_source=market['distribution_source'], distribution_verified_on=market['distribution_verified_on']))
        if market.get('source'):
            st.caption(market['source'])
        if market.get('error'):
            st.caption(market['error'])
    _review(directory, raw, revision, item, year, manual, market, lots, fingerprint)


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

    selected = st.multiselect(label, list(options), default=visible, format_func=options.get,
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
        fund_isins = frozenset(fund.isin for fund in funds)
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
            church = st.selectbox(tr('Church tax'), list(CHURCH_RATES), index=CHURCH_RATES.index(Decimal(raw['settings'].get('church_rate', '0'))),
                format_func=lambda r: f'{r:.0%}', key='tax_church')
        if church != Decimal(raw['settings'].get('church_rate', '0')):
            update = deepcopy(raw)
            update['settings']['church_rate'] = str(church)
            save_inputs(directory, update, revision)
            raw, revision = load_inputs(directory)
        market_items = {item.key for item in items if item.ticker and
                        (item.is_fund or raw['funds'].get(evidence_key(year, item.instrument), {}).get('is_fund'))}
        refresh_help = ('Select a fund with a linked ticker in Filter to refresh its prices and payouts.'
                        if not market_items else 'Demo prices and payouts are fixed.' if demo else 'Refresh prices and fund payouts.')
        retry = refresh_slot.button(tr('Refresh'), icon=':material/refresh:',
            disabled=demo or not market_items, key='tax_refresh', help=refresh_help)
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
        prepared, requested, pending = [], set(), False
        for item in items:
            manual = raw['funds'].get(evidence_key(year, item.instrument), {})
            fetched = cached_input('tax_market:'+evidence_key(year, item.instrument), file_stamp(cache_path(directory, year, item.instrument)),
                lambda: read_market(directory, year, item.instrument))
            recorded = observation_market(item, observations, year, boundary)
            # A failed fetch must not hide valid observations already in history.
            market = dict(recorded, **{k: v for k, v in fetched.items() if v is not None})
            market = distribution_evidence(item, market, policies)
            inputs, result, lots = result_for(item, year, manual, market, forecast=forecast,
                override=raw.get('ownership', {}).get(evidence_key(year, item.key)), fingerprint=fingerprint)
            needs_market = inputs.start_price is None or inputs.end_price is None or inputs.distributions is None
            # Revalidate dated payout observations when no manual/policy evidence supplies them.
            needs_market |= manual.get('distribution_mode', 'Automatic') in ('Automatic', 'Market history') and market.get('distribution_policy') != 'Accumulating'
            if not lots and not item.holding.issues:
                needs_market = False
            if item.instrument not in requested and not demo and (needs_market or retry) and item.key in market_items:
                requested.add(item.instrument)
                pending |= request_market(directory, year, item.instrument, item.ticker, force=retry)
            prepared.append((item, manual, market, inputs, result, lots))
        gross, tax, count, total = combined([p[4] for p in prepared], Decimal(str(allowance)), church)
        a, b, c = st.columns(3)
        a.metric(tr('Estimated tax') if count == total else tr('Partial tax subtotal'), money(tax.total) if count else '—',
            help=tr('Capital gains tax, solidarity surcharge and selected church tax, after the available allowance. No loss offsets.'))
        b.metric(tr('Vorabpauschale'), money(gross) if count else '—', help=tr('Fund amount before Teilfreistellung.'))
        c.metric(tr('Taxable amount'), money(tax.taxable) if count else '—', help=tr('After each fund’s selected Teilfreistellung, before allowance.'))
        bases = {inputs.basis for _, _, _, inputs, _, _ in prepared}
        basis = next(iter(bases)) if len(bases) == 1 else 'Mixed price bases'
        scope = format_message(' · {selected} of {total} fund holdings selected', selected=len(items), total=eligible_count) if len(items) < eligible_count else ''
        st.caption(format_message('{mode} · {basis}{scope} · {count}/{total} calculated · receipt {day}',
            mode=tr('Forecast' if forecast else 'Historical estimate'), basis=tr(basis), scope=scope,
            count=count, total=total, day=display_date(date.fromisoformat(RULES[year].receipt_date))))
        fund_rows = []
        for item, manual, market, inputs, result, lots in prepared:
            fund_rows.append({'id': item.key, 'Fund': item.name, 'Account': item.account,
                'Vorabpauschale': float(result.gross) if result.gross is not None else None,
                'Tax before allowance': float(estimate_tax(result.taxable, church_rate=church).total) if result.taxable is not None else None,
                'Status': ' · '.join(result.issues) or ('No shares at year-end' if not lots and not forecast else
                    'Accumulating' if _automatic_accumulation(manual, market) and inputs.distributions == 0 else 'Calculated')})
        display_rows = []
        for row, (item, _, _, _, result, _) in zip(fund_rows, prepared):
            name = labels[item.key]
            display_rows.append(dict(row, Fund=name,
                openLabel=format_message('Review inputs for {holding}', holding=f'{name} · {item.account}'),
                Status=' · '.join(tr(issue) for issue in result.issues) or tr(row['Status'])))
        context = f'tax_results_{workspace}_{year}'
        def review_holding(event):
            st.session_state['tax_edit_target'] = (context, event['id'])

        columns = [
            ListColumn('Fund', 'Fund', translate_label=True), ListColumn('Account', 'Account', translate_label=True),
            ListColumn('Vorabpauschale', 'Vorabpauschale', numeric=True, prefix='€', translate_label=True),
            ListColumn('Tax before allowance', 'Tax before allowance', numeric=True, prefix='€', translate_label=True),
            ListColumn('Status', 'Status', translate_label=True),
        ]
        list_key = f'tax_results_{st.session_state.get("tax_edit_generation", 0)}'
        render_list(display_rows, columns, title=tr('Fund tax estimates'), key=list_key, context=context,
                    on_open=review_holding, open_label=tr('Review inputs'))
        with st.expander(tr('Calculation and sources')):
            st.download_button(tr('Download fund estimates'),
                data=lambda: pd.DataFrame(fund_rows, columns=[column.key for column in columns]).to_csv(index=False),
                file_name=f'fund-tax-estimates-{year}.csv', mime='text/csv', on_click='ignore')
            _component_table(tax, RULES[year].basis_rate, count, total)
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
        if pending:
            _poll(directory, selection, tuple(requested))
    except (DataError, ValueError) as exc:
        st.error(str(exc))
