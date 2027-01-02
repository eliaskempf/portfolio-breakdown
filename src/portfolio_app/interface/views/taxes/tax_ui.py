"""On-demand Vorabpauschale estimates; ordinary status stays beside results."""
from portfolio_app.interface.shared.language import format_message, display_date, preferences, tr
from copy import deepcopy
from dataclasses import replace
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
    request_market, cache_path, market_key, market_download_batch, consistent_conversions)
from portfolio_app.taxes.tax_service import candidates, result_for, combined, observation_market, index_observations, distribution_evidence, issuer_profiles
from portfolio_app.taxes.vorabpauschale import RULES, CHURCH_RATES, GUIDANCE, LAW, number, estimate_tax, cents

from portfolio_app.interface.views.taxes.tax_editor import close_edit, edit_inputs, legacy_zero
from portfolio_app.interface.shared.account_scope import account_labels
from portfolio_app.interface.shared.visible_choices import select_scope
from portfolio_app.interface.views.taxes.tax_sources import (
    basiszins_source, export_sources, merge_market, quote_evidence, register_credit,
)


def money(value):
    from portfolio_app.interface.shared.money import euros
    return tr('Unavailable') if value is None else euros(cents(value))


def _component_table(tax, rule, count, total, include_sources):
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
    rate = f'{rule.basis_rate:.2%}'
    # Keep both the publisher and the unchanged rate in a native CSV,
    # including when the optional source column is off.
    basis = 'Basiszins' if include_sources else 'Basiszins · Source: Deutsche Bundesbank'
    rows.append((basis, rate))
    frame = pd.DataFrame(rows, columns=['Component', amount])
    if include_sources:
        frame['Source'] = [''] * len(components) + [basiszins_source(rule.year)]
    if presentation.language == 'en' and presentation.region == 'current':
        st.dataframe(frame, hide_index=True, width='stretch')
        return
    display_amounts[rate] = format_message('{rate:.2%}', rate=rule.basis_rate)
    heading = (tr('Amount') if count == total else
               format_message('Amount ({count}/{total} holdings calculated)', count=count, total=total))
    labels = {'Component': tr('Component'), amount: heading}
    if include_sources:
        labels['Source'] = tr('Source')
    st.dataframe(frame.style.format({'Component': lambda label: 'Basiszins' if label == basis else tr(label),
                                     amount: display_amounts.__getitem__}),
                 column_config=labels, hide_index=True, width='stretch')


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


def _references(directory, year, isins, *, demo, retry, cached_only=False):
    """Reuse the parsed index for all selected accounts. Refresh outside the render thread."""
    if not isins or demo:
        return {}, set()
    jobs = set()

    def snapshot(period):
        path = firds.cache_path(directory, period)
        stamp = file_stamp(path)
        cached = cached_input(f'tax_firds_{period}', stamp,
                              lambda: firds.read_snapshot(directory, period), immutable=True)
        if cached_only:
            return cached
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


def _automatic_accumulation(manual, market):
    return manual.get('distribution_mode', 'Automatic') == 'Automatic' and market.get('distribution_policy') == 'Accumulating'


def _rate_summary(manual, market, inputs):
    """Visible rate and locale-independent qualification for the existing CSV status."""
    if legacy_zero(manual):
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
            elif manual.get('payout_override') not in (None, ''):
                policy = 'Manual total'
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


def _fund_csv(rows, columns, prepared, forecast, include_sources):
    # Keep the original result columns first. Build the per-fund evidence only
    # on download, without sending private source notes to the result list.
    records = []
    for row, (item, manual, market, inputs, *_) in zip(rows, prepared, strict=True):
        record = {column.key: row[column.key] for column in columns}
        if credit := register_credit(manual, market):
            record['Status'] += ' · ' + credit
        if include_sources:
            record.update(export_sources(item, manual, market, inputs, forecast))
        records.append(record)
    return pd.DataFrame(records).to_csv(index=False)


def _market_evidence(directory, year, items):
    signatures = {}

    def load():
        markets = {}
        for key, (path, signature) in signatures.items():
            _, _, instrument, ticker = key
            markets[key] = cached_input('tax_market:' + path.stem, signature,
                lambda: read_market(directory, year, instrument, ticker), immutable=True)
        return consistent_conversions(markets)

    today = date.today()
    for item in items:
        key = market_key(year, item.instrument, item.ticker)
        if key not in signatures:
            path = cache_path(directory, year, item.instrument, item.ticker)
            signatures[key] = path, (today, file_stamp(path), file_stamp(cache_path(directory, year, item.instrument)))
    return cached_input('tax_market_selection', signatures, load)


def render_taxes(directory, holdings, journal, funds=(), valued=None, *, demo=False):
    try:
        raw, revision = cached_input('tax_inputs', file_stamp(directory/FILE), lambda: load_inputs(directory))
        with st.container(horizontal=True, vertical_alignment='center'):
            st.subheader(tr('Vorabpauschale'))
            include_other = st.checkbox(tr('Include unclassified funds'), key='tax_include_other')
            refresh_slot = st.container(width='content')
        summary_slot = st.container()
        with st.container(key='tax_toolbar'):
            year_slot, allowance_slot, church_slot = st.columns([2.4, 1.15, 1])
        years = [y for y in reversed(RULES) if y <= date.today().year]
        year = year_slot.radio(tr('Calculation year'), years, key='tax_year', horizontal=True)
        forecast = year == date.today().year
        boundary = min(f'{year}-12-31', date.today().isoformat())
        fingerprint = sha256(repr((journal, holdings.to_dict('records'))).encode()).hexdigest()
        # Eligibility uses fund identities. Constituent rows and weights have no
        # bearing on which purchased lots appear in the calculator.
        fund_isins = frozenset((fund.isin, tuple(fund.tickers)) for fund in funds)
        all_items = cached_input('tax_candidates', (fingerprint, boundary, fund_isins),
            lambda: candidates(holdings, journal, boundary, funds, valued), immutable=True)
        quote_sources = {}
        if forecast and valued is not None:
            prices = {r['position_id']: r for r in valued.to_dict('records')}
            refreshed = []
            for item in all_items:
                quote = next((prices[p] for p in item.holding.positions if p in prices and prices[p].get('quote_currency') == 'EUR'), {})
                price = quote.get('current_price')
                try:
                    price = number(price) if price is not None else None
                except DataError:
                    price = None
                if price is not None:
                    quote_sources[item.key] = quote_evidence(quote, valued)
                refreshed.append(replace(item, current_price=price, quote_date=str(quote.get('price_observed_at', ''))[:10]))
            all_items = tuple(refreshed)
        accounts = account_labels((item.account_scope, item.account) for item in all_items)
        all_items = tuple(replace(item, account=accounts[item.account_scope])
                          if item.account != accounts[item.account_scope] else item for item in all_items)
        names = position_names(holdings, account='separate')
        labels = {item.key: next((names[pid] for pid in item.holding.positions if pid in names),
                                 compact_fund_name(item.name)) for item in all_items}
        items = [c for c in all_items if include_other or c.is_fund
                 or raw['funds'].get(evidence_key(year, c.instrument), {}).get('is_fund')]
        eligible_count = len(items)
        eligible_accounts = {c.account_scope for c in items}
        workspace = sha256(str(directory.resolve()).encode()).hexdigest()[:16]
        account_slot, fund_slot = st.columns([1, 1.65])
        with account_slot:
            chosen_accounts, unavailable_accounts = select_scope('Broker / account',
                {key: name for key, name in accounts.items() if key in eligible_accounts}, 'tax_accounts_'+workspace)
        options = {c.key: c for c in items if c.account_scope in chosen_accounts}
        with fund_slot:
            selected, unavailable_funds = select_scope('ETFs',
                {key: f'{labels[key]} · {item.account}' for key, item in options.items()}, 'tax_funds_'+workspace)
        items = [options[k] for k in selected]
        selection = (str(directory), year, tuple(selected))
        st.session_state['tax_selection'] = selection
        if st.session_state.get('tax_allowance_scope') != selection:
            st.session_state['tax_allowance_reset'] = bool(st.session_state.get('tax_allowance'))
            st.session_state['tax_allowance_scope'] = selection
            st.session_state['tax_allowance'] = 0.
        allowance = allowance_slot.number_input(format_message('Available allowance · {year} (€)', year=year + 1),
            min_value=0., step=100., key='tax_allowance',
            help=tr('Remaining allowance for the selected funds in the receipt year. Applied once; changing the scope resets it.'))
        church = church_slot.radio(tr('Church tax'), list(CHURCH_RATES), horizontal=True,
            index=CHURCH_RATES.index(Decimal(raw['settings'].get('church_rate', '0'))),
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
        refresh_help = ('Select a fund with a linked ticker or ISIN to refresh tax data.'
                        if not can_refresh else 'Demo prices and payouts are fixed.' if demo else 'Refresh prices, payouts and fund policies.')
        retry = refresh_slot.button(tr('Refresh'), icon=':material/refresh:',
            disabled=demo or not can_refresh, key='tax_refresh', help=tr(refresh_help))
        if allowance:
            st.session_state.pop('tax_allowance_reset', None)
        elif st.session_state.get('tax_allowance_reset'):
            st.caption(tr('Allowance reset to €0 for this selection.'))
        unavailable = unavailable_accounts + unavailable_funds
        if unavailable:
            summary = ', '.join(unavailable[:2])
            if len(unavailable) > 2:
                summary += f' (+{len(unavailable) - 2} more)'
            st.caption(format_message('Outside this selection · {summary}', summary=summary), help=', '.join(unavailable))
        if not items:
            if st.session_state.get('tax_edit_target'):
                close_edit()
            summary_slot.caption(tr('Select an account and a fund to see estimates.'))
            return
        from portfolio_app.analytics.fundamentals import load_fee_overrides
        store, observation_revision = observation_snapshot(directory)
        observations = cached_input('tax_observations', observation_revision,
                                    lambda: index_observations(store), immutable=True)
        policies = cached_input('tax_policies', file_stamp(directory/'fund-fees.json'), lambda: load_fee_overrides(directory/'fund-fees.json'))
        profiles = issuer_profiles(funds)
        references, jobs = _references(directory, year, automatic_isins, demo=demo, retry=retry)
        # Resetting a manual policy in the dialog should preview the cached
        # classification even when this holding is the only one selected.
        target = st.session_state.get('tax_edit_target')
        if target and (edited := options.get(target[1])) and edited.isin and edited.isin not in references:
            cached, _ = _references(directory, year, {edited.isin}, demo=demo, retry=False, cached_only=True)
            references.update(cached)
        prepared, requested = [], set()
        download = market_download_batch(refresh=retry)
        markets = _market_evidence(directory, year, items)
        for item in items:
            manual = manual_by_id[item.instrument]
            key = market_key(year, item.instrument, item.ticker)
            fetched = markets[key]
            recorded = observation_market(item, observations, year, boundary)
            # A failed fetch must not hide valid observations already in history.
            market = merge_market(recorded, fetched)
            market.update(quote_sources.get(item.key, {}))
            market = distribution_evidence(item, market, policies, year=year, reference=references.get(item.isin),
                                           profile=profiles.get(item.isin or item.instrument))
            inputs, result, lots = result_for(item, year, manual, market, forecast=forecast,
                override=raw.get('ownership', {}).get(evidence_key(year, item.key)), fingerprint=fingerprint)
            needs_market = inputs.start_price is None or inputs.end_price is None or inputs.distributions is None
            needs_market |= any(fetched.get(field) is not None and manual.get(field) in (None, '')
                                for field in ('start_price', 'end_price'))
            # Revalidate dated payout observations when no manual/policy evidence supplies them.
            mode = manual.get('distribution_mode', 'Automatic')
            needs_market |= (mode == 'Market history' or (mode == 'Distributing' and not manual.get('distributions'))
                             or (mode == 'Automatic' and (market.get('policy_assumed') or market.get('distribution_policy') != 'Accumulating')))
            if RULES[year].basis_rate <= 0 or (not lots and not item.holding.issues):
                needs_market = False
            if key not in requested and not demo and (needs_market or retry) and item.key in market_items:
                requested.add(key)
                if request_market(directory, year, item.instrument, item.ticker, force=retry, cached=fetched,
                                  download=download):
                    jobs.add(key)
            prepared.append((item, manual, market, inputs, result, lots))
        gross, tax, count, total = combined([p[4] for p in prepared], Decimal(str(allowance)), church)
        a, b, c = summary_slot.columns(3)
        a.metric(tr('Estimated tax') if count == total else tr('Partial tax subtotal'), money(tax.total) if count else '—',
            help=tr('Capital gains tax, solidarity surcharge and selected church tax, after the available allowance. No loss offsets.'))
        b.metric(tr('Vorabpauschale'), money(gross) if count else '—', help=tr('Fund amount before Teilfreistellung.'))
        c.metric(tr('Taxable amount'), money(tax.taxable) if count else '—', help=tr('After each fund’s selected Teilfreistellung, before allowance.'))
        with c.container():
            if any(result.gross and (legacy_zero(manual) or ('exemption' not in manual and 'exemption' not in market))
                   for _, manual, market, _, result, _ in prepared):
                st.caption(tr('0% Teilfreistellung applied · check marked funds'))
        bases = {inputs.basis for _, _, _, inputs, _, _ in prepared}
        basis = next(iter(bases)) if len(bases) == 1 else 'Mixed price bases'
        scope = format_message(' · {selected} of {total} fund holdings selected', selected=len(items), total=eligible_count) if len(items) < eligible_count else ''
        summary_slot.caption(f'{year} · ' + format_message('{mode} · {basis}{scope} · {count}/{total} calculated · receipt {day}',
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
        with st.container():
            st.markdown('**' + tr('Calculation and sources') + '**')
            include_sources = st.checkbox(tr('Include sources in CSV'), key='tax_export_sources')
            st.download_button(tr('Download fund estimates'),
                data=lambda: _fund_csv(fund_rows, columns, prepared, forecast, include_sources),
                file_name=f'fund-tax-estimates-{year}.csv', mime='text/csv', on_click='ignore')
            _component_table(tax, RULES[year], count, total, include_sources)
            st.caption(format_message('Basiszins {year} · **Source: Deutsche Bundesbank**', year=str(year)))
            st.markdown(format_message('[§18 InvStG]({law}) · [BMF guidance]({guidance}) · [Basiszins]({source})',
                law=LAW, guidance=GUIDANCE, source=RULES[year].source))
            if any(register_credit(manual, market) for _, manual, market, *_ in prepared):
                st.markdown(format_message('[ESMA FIRDS]({url}) · payout policy derived from ETF classification codes', url=firds.REGISTER))
            if any(isin in automatic_isins and ref.failed_on for isin, ref in references.items()):
                st.caption(tr('Policy refresh failed · using available evidence'))
            st.caption(tr('Current-year forecasts keep holdings and prices unchanged. Observed payouts plus any additional expected payouts are used. Market prices are estimates; no tax is posted.'))
            st.markdown(tr('[Teilfreistellung](https://www.gesetze-im-internet.de/invstg_2018/__20.html) · [Tax formula](https://www.gesetze-im-internet.de/estg/__32d.html) · [Solidarity surcharge](https://www.gesetze-im-internet.de/solzg_1995/__4.html)'))
        cache = st.session_state.get('parsed_inputs', {})
        for stale in [k for k in cache if k.startswith('tax_market:')][:-128]:
            cache.pop(stale, None)
        target = st.session_state.get('tax_edit_target')
        if target:
            entry = next((entry for entry in prepared if entry[0].key == target[1]), None)
            if target[0] == context and entry is not None:
                edit_inputs(directory, raw, revision, entry, year, forecast, fingerprint, labels[entry[0].key], church)
                return
            close_edit()
        if jobs:
            _poll(directory, selection, jobs)
    except (DataError, ValueError) as exc:
        st.error(tr(str(exc)))
