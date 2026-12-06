"""Normal-workspace studies; settings writes never touch the actual journal."""
from portfolio_app.interface.shared.language import format_message, tr
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd
import streamlit as st

from portfolio_app.studies.generalized_studies import (
    CURRENCIES, CashPool, Collateral, InterestRate, Observation, Roll,
    ScenarioContract, ScenarioInput, ScheduledPayment, StudyPolicy,
    compare_policies, forward_paths, funding_cohorts, reconstruct,
)
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.storage import load_finite_json, save_document

SETTINGS_FILE = 'generalized-study-settings.json'
FORWARD = 'Forward Monte Carlo'
ROLLING = 'Rolling Monte Carlo'
SETTLEMENTS = 'Historical settlements'
PROXY = 'Historical proxy reconstruction'
COHORTS = 'Funding policy cohorts'
MONTE_CARLO = (FORWARD, ROLLING)
MODES = (*MONTE_CARLO, SETTLEMENTS, PROXY, COHORTS)


def load_study_settings(directory):
    path = Path(directory)/SETTINGS_FILE
    if not path.exists():
        return {}, None
    try:
        content = path.read_bytes()
        raw = load_finite_json(content)
        if raw.get('version') != 1 or not isinstance(raw.get('scenarios'), dict):
            raise ValueError('Unsupported study settings')
        if any(not isinstance(key, str) or not isinstance(value, dict) for key, value in raw['scenarios'].items()):
            raise ValueError('Invalid scenario settings')
        return raw['scenarios'], sha256(content).hexdigest()
    except (OSError, ValueError, TypeError) as exc:
        raise DataError(f'Cannot load generalized study settings: {exc}') from exc


def save_study_settings(directory, key, settings, expected_revision):
    current, _ = load_study_settings(directory)
    current[key] = settings
    try:
        content = json.dumps(dict(version=1, scenarios=current), indent=2, allow_nan=False)+'\n'
    except (ValueError, TypeError) as exc:
        raise DataError('Study settings contain invalid values.') from exc
    save_document(Path(directory)/SETTINGS_FILE, content, expected_revision)


def _records(frame):
    return frame.astype(object).where(pd.notna(frame), None).to_dict('records')


def _integer(value, label):
    try:
        if isinstance(value, bool) or float(value) != int(value):
            raise ValueError
        return int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise DataError(f'{label} must be a whole number.') from exc


def _draft_field(mode, name):
    # A proxy price is never evidence of an observed futures settlement.
    if name in ('history', 'history_source', 'history_currency'):
        kind = 'settlement' if mode == SETTLEMENTS else 'proxy' if mode in (PROXY, COHORTS) else 'legacy'
        return f'{kind}_{name}'
    if name == 'rolls':
        return {PROXY: 'historical_rolls', COHORTS: 'cohort_rolls'}.get(mode, 'forward_rolls')
    return name


def _study_draft(saved):
    # Existing version-one settings store the last study's inputs at the top level.
    mode = saved.get('mode', FORWARD)
    return {**saved.get('other_inputs', {}), **{_draft_field(mode, k): v
            for k, v in saved.items() if k != 'other_inputs'}}


def _benchmark_period(config):
    mode = config['mode']
    if mode in MONTE_CARLO:
        start, end = date.fromisoformat(config['start']), date.fromisoformat(config['end'])
    else:
        dates = [date.fromisoformat(row['date']) for row in config['history'] if row.get('date')]
        if len(dates) < 2:
            raise DataError('Enter dated observations to load benchmark rates for this study.')
        if mode == COHORTS:
            start = date.fromisoformat(config['start'])
            window = config['cohort_window']
            spans = [dates[i+window-1] - dates[i]
                     for i in range(0, len(dates)-window+1, config['cohort_step'])]
            if not spans:
                raise DataError('A complete cohort is needed to determine the benchmark period.')
            end = start + max(spans)
        else:
            start, end = min(dates), max(dates)
    last = min(end, date.today())
    return min(start, last-timedelta(days=30)), last


def _bank_rate_rows(existing, observed, pool):
    """Update observed bank rates while preserving other dated assumptions."""
    if pool is None or any(pd.isna(pool.get(field)) for field in ('broker_credit', 'broker_debit')):
        raise DataError(f'Enter broker credit and debit rates for {observed.currency} in the cash table.')
    updates = {stamp.date().isoformat(): float(rate) for stamp, rate in observed.values.items()}
    rows = []
    matched = set()
    for row in existing:
        day = row.get('date')
        if row.get('currency') == observed.currency and day in updates:
            row = {**row, 'bank_credit': updates[day], 'source': observed.source}
            matched.add(day)
        rows.append(row)
    for day, rate in updates.items():
        if day not in matched:
            rows.append(dict(date=day, currency=observed.currency, bank_credit=rate,
                broker_credit=pool['broker_credit'], broker_debit=pool['broker_debit'], source=observed.source))
    return rows


def render_generalized_studies(directory=None, *, positions=(), reporting_currency='EUR'):
    """`positions` supplies copied {id,name,contract,quantity,last_price} records."""
    st.subheader(tr('Futures studies'))
    st.caption('Hypothetical study · ' + reporting_currency, help=tr('Running a study never changes recorded holdings, cash or transactions. '
               'Scenarios use close-to-close observations and explicit assumptions, not broker liquidation rules.'))
    context = sha256(str(directory).encode()).hexdigest()[:10]
    records = {str(p['id']): p for p in positions}
    choices = ['Manual contract', *records]
    selected = st.selectbox(tr('Study position'), choices,
        format_func=lambda key: records[key].get('name', key) if key in records else key,
        key=f'generalized_position_{context}')
    position = records.get(selected)
    selected_contract = ScenarioContract.from_spec(position['contract']) if position else None
    identity = selected if position else 'manual'
    try:
        saved_all, revision = load_study_settings(directory) if directory else ({}, None)
    except DataError as exc:
        st.error(str(exc))
        return
    base_key = f'{identity}:{reporting_currency}'
    names = ['Default', *(k[len(base_key)+1:] for k in saved_all if k.startswith(base_key+':'))]
    scenario_name = st.selectbox(tr('Saved scenario'), names, accept_new_options=True,
        key=f'generalized_scenario_{context}_{identity}_{reporting_currency}')
    key = base_key if scenario_name == 'Default' else base_key+':'+scenario_name
    saved = saved_all.get(key, {})
    prefix = f'generalized_{context}_{sha256(key.encode()).hexdigest()[:10]}_'
    st.session_state.setdefault(prefix+'draft_revision', revision)
    draft_revision = st.session_state[prefix+'draft_revision']
    if revision != draft_revision:
        st.warning(tr('Saved study settings changed since this draft opened. Reload before saving; your draft is still visible.'))
    controls_area = st.container(key=prefix+'controls')
    results_area = st.container(key=prefix+'results')
    settings_area = st.container(key=prefix+'assumptions')
    if directory and settings_area.button(tr('Reload saved study settings'), key=prefix+'reload'):
        for state_key in list(st.session_state):
            if state_key.startswith(prefix):
                del st.session_state[state_key]
        st.rerun()
    if prefix+'draft' not in st.session_state:
        st.session_state[prefix+'draft'] = _study_draft(saved)
    draft = st.session_state[prefix+'draft']
    mode = controls_area.selectbox(tr('Study mode'), MODES, index=MODES.index(draft.get('mode', FORWARD)), key=prefix+'mode')
    config = {'mode': mode}
    draft['mode'] = mode

    def remember(name, value):
        config[name] = value
        draft[_draft_field(mode, name)] = value
        return value

    def number(label, name, default, **kwargs):
        return remember(name, st.number_input(label, value=draft.get(name, default), key=prefix+name, **kwargs))

    def text_input(label, name, default):
        field = _draft_field(mode, name)
        return remember(name, st.text_input(label, value=draft.get(field, default), key=prefix+field))

    def choose(label, name, options, default):
        field = _draft_field(mode, name)
        return remember(name, st.selectbox(label, options, index=options.index(draft.get(field, default)), key=prefix+field))

    def checkbox(label, name):
        return remember(name, st.checkbox(label, value=draft.get(name, False), key=prefix+name))

    def table(label, name, defaults, *, columns=None, help=None):
        st.caption(label, help=help)
        field = _draft_field(mode, name)
        generation = st.session_state.get(prefix+field+'_generation', 0)
        # A change in the cash grid's visible FX column remounts Streamlit's editor.
        # Seed the new layout from the same complete draft, including filtered columns.
        layout = '_dated_fx' if name == 'pools' and mode in (SETTLEMENTS, PROXY) else ''
        widget = prefix+field+layout+str(generation)
        bases = st.session_state.setdefault(prefix+'table_bases', {})
        if widget not in st.session_state or field not in bases:
            values = draft.get(field, defaults)
            bases[field] = pd.DataFrame(values) if values else pd.DataFrame(columns=defaults[0])
            if name == 'history' and mode in (PROXY, COHORTS):
                bases[field] = bases[field].drop(columns=['roll_entry', 'next_expiry'], errors='ignore')
        frame = st.data_editor(bases[field], num_rows='dynamic', hide_index=True, key=widget, column_config=columns or {})
        return remember(name, _records(frame))

    def import_table(name, rows):
        field = _draft_field(mode, name)
        draft[field] = rows
        generation = prefix+field+'_generation'
        st.session_state[generation] = st.session_state.get(generation, 0)+1

    with settings_area.expander(tr('Contract and scenario'), expanded=not bool(position)):
        if selected_contract:
            contract = selected_contract
            st.write(format_message('{product} · {expiry} · {currency} · multiplier {multiplier:g}',
                product=contract.product, expiry=contract.expiry, currency=contract.currency, multiplier=contract.multiplier))
        else:
            product = text_input('Product identifier', 'product', '')
            currency = choose('Contract currency', 'currency', CURRENCIES, reporting_currency)
            multiplier = number('Point multiplier', 'multiplier', 1., min_value=.000001)
            tick = number('Minimum tick', 'tick', .01, min_value=.000001)
            expiry = text_input('Contract last trading date', 'expiry', (date.today()+timedelta(days=90)).isoformat())
            convention = choose('Underlying return convention', 'convention', ['price', 'net', 'gross', 'unknown'], 'unknown')
            contract = None
    with controls_area:
        scenario_columns = st.columns(2)
        with scenario_columns[0]:
            number('Signed scenario contracts', 'quantity', int(position['quantity']) if position else 1, step=1)
        with scenario_columns[1]:
            number('Opening price in points', 'mark', float(position.get('last_price') or 1.) if position else 1., min_value=.000001)
        if mode in (FORWARD, ROLLING, COHORTS):
            text_input('Scenario start date', 'start', date.today().isoformat())
        if mode in MONTE_CARLO:
            text_input('Scenario end date', 'end', selected_contract.expiry if selected_contract else expiry)
    path_label = {FORWARD: 'Monte Carlo assumptions', ROLLING: 'Monte Carlo assumptions and rolls',
                  SETTLEMENTS: 'Observed settlements', PROXY: 'Historical proxy', COHORTS: 'Funding cohort inputs'}[mode]
    path_area = settings_area.expander(path_label, expanded=mode != FORWARD)
    cash_area = settings_area.expander(tr('Cash, collateral and currency'))
    with cash_area:
        st.caption(format_message('All totals report in {reporting_currency}. FX is {reporting_currency_next} per currency unit. '
            'These are separate scenario reserves, never additional assets in your portfolio. Foreign '
            'collateral supports margin after a haircut but does not pay settlement.',
            reporting_currency=reporting_currency, reporting_currency_next=reporting_currency))
        pools = table('Cash by location and currency', 'pools', [
            dict(currency=c, bank=0., broker=0., fx=1., bank_credit=0., broker_credit=0., broker_debit=0.) for c in CURRENCIES],
            columns={'fx': None} if mode in (SETTLEMENTS, PROXY) else None)
        st.caption(tr('Annual interest fields are decimals (0.03 = 3%). These are explicit constant assumptions; '
                   'EUR/USD accrue ACT/360 and GBP ACT/365. Forward FX defaults to the supplied constant rates.'))
        table('Dedicated noncash collateral; exclude amounts already in cash above', 'collateral',
            [dict(currency=reporting_currency, value=0., haircut=.2)])
        number('Initial margin per contract, contract currency', 'initial_margin', 0., min_value=0.)
        number('Maintenance margin per contract, contract currency', 'maintenance_margin', 0., min_value=0.)
        number('Foreign cash haircut (%)', 'haircut', 10., min_value=0., max_value=100.)
        number('Allowed settlement-currency debit', 'credit', 0., min_value=0.)
        checkbox('Scale margin with contract price', 'scale_margin')
    with settings_area.expander(tr('Funding policies, costs and manual payments')):
        st.caption(tr('Policy target and trigger are settlement-currency cash amounts. Source order determines which '
                   'bank currency funds a transfer first. Currency conversion occurs at dispatch; arrival follows '
                   'the maintenance check. Below maintenance triggers a close; equality does not.'))
        table('Baseline and candidate policies; disable funding for a no-transfer baseline', 'policies', [
            dict(name='No transfers', enabled=False, target=0., trigger=0., sources='EUR,USD,GBP', delay=3,
                 conversion_cost=0., transfer_fee=0., reenter=False, reset='never', mode='target', proportional=False, withdraw_excess=False),
            dict(name='Candidate', enabled=True, target=0., trigger=0., sources='EUR,USD,GBP', delay=3,
                 conversion_cost=0., transfer_fee=0., reenter=True, reset='monthly', mode='target', proportional=False, withdraw_excess=False)])
        st.caption(tr('Conversion cost is a decimal fraction; transfer fee is in contract currency. '
                   'Mode is target or buffer above maintenance. Proportional scales the target/buffer with price. '
                   'Optional monthly/quarterly excess withdrawals return settlement-currency cash to the bank with the same delay. '
                   'Add rows for parameter sweeps on identical paths.'))
        number('Fee per contract per side, contract currency', 'fee', 0., min_value=0.)
        number('Slippage per side in points', 'slippage', 0., min_value=0.)
        table('Optional manually scheduled payments; no tax calculations', 'payments',
            [dict(date='', currency=reporting_currency, amount=0., kind='tax', pool='broker')])
    with path_area:
        if mode in MONTE_CARLO:
            number('Monte Carlo paths', 'paths_count', 100, min_value=1, max_value=5000, step=1)
            number('Annual underlying growth assumption (%)', 'annual_return', 0.)
            number('Annual underlying volatility (%)', 'volatility', 20., min_value=0., max_value=300.)
        if mode != SETTLEMENTS:
            number('Effective carry after dividend/return-convention adjustment (%)', 'carry', 0.)
            choose('Carry day count', 'day_count', [360, 365], 360)
        if mode in (ROLLING, PROXY, COHORTS):
            roll_help = 'Enter a roll on an observation date if the path continues past the current contract expiry.'
            if mode == COHORTS:
                roll_help += ' Use the translated scenario dates for cohort rolls.'
            table('Roll calendar (required)' if mode == ROLLING else 'Roll calendar', 'rolls',
                  [dict(date='', next_expiry='')], help=roll_help)
        if mode in (PROXY, COHORTS):
            text_input('Underlying index identity for this scenario', 'history_benchmark', '')
            ticker = text_input('Optional free proxy ticker', 'ticker', '')
            years = choose('Proxy history years', 'history_years', [1, 3, 5, 10], 3)
            if st.button(tr('Load free proxy and dated FX'), key=prefix+'load_history', disabled=not ticker.strip(),
                         help=tr('Load dated prices and FX for a public listing. Verify that the index, currency and return convention match the contract.')):
                try:
                    rows, provenance = fetch_proxy_rows(ticker, years, reporting_currency, directory)
                    import_table('history', rows)
                    st.session_state[prefix+'download_provenance'] = provenance
                    st.rerun()
                except (DataError, ValueError, OSError) as exc:
                    st.error(str(exc))
            if provenance := st.session_state.get(prefix+'download_provenance'):
                st.info(provenance)
        if mode not in MONTE_CARLO:
            history_field = _draft_field(mode, 'history')
            # Older Monte Carlo settings could contain manually entered, untyped history.
            if not any(r.get('date') for r in draft.get(history_field, ())) and any(r.get('date') for r in draft.get('legacy_history', ())):
                if st.button(tr('Use previously saved observations'), key=prefix+history_field+'_legacy',
                             help=tr('Use these rows only if their prices are the evidence required by this study.')):
                    import_table('history', draft['legacy_history'])
                    for name in ('history_source', 'history_currency'):
                        field = _draft_field(mode, name)
                        if 'legacy_'+name in draft:
                            draft[field] = draft['legacy_'+name]
                            st.session_state.pop(prefix+field, None)
                    st.rerun()
            source = 'Settlement price source' if mode == SETTLEMENTS else 'Historical proxy source'
            text_input(source, 'history_source', '')
            choose('Historical series currency', 'history_currency', CURRENCIES,
                   selected_contract.currency if selected_contract else currency)
            row = dict(date='', price=0., EUR=1., USD=1., GBP=1.)
            if mode == SETTLEMENTS:
                row.update(roll_entry=None, next_expiry='')
                label = 'Observed settlements and dated FX. For a roll, enter the new contract price and expiry.'
            else:
                choose('Historical series return convention', 'history_convention', ['price', 'net', 'gross', 'unknown'], 'unknown')
                label = 'Proxy index levels and dated FX'
            table(label, 'history', [row])
        if mode == COHORTS:
            number('Cohort observations', 'cohort_window', 253, min_value=2, step=1)
            number('Cohort start step', 'cohort_step', 21, min_value=1, step=1)
            if checkbox('Restrict cohorts using prior 20-return volatility', 'gate'):
                number('Prior volatility limit (%)', 'threshold', 15., min_value=0.)
            st.caption(tr('Cohort dates are translated to the scenario start. FX movements use the opening FX rates. '
                       'Overlapping cohorts are dependent observations.'))
    with cash_area:
        benchmark_currency = st.selectbox(tr('Optional free bank-rate benchmark currency'), CURRENCIES, key=prefix+'rate_currency')
        if st.button(tr('Load free bank benchmark rates'), key=prefix+'load_rates'):
            try:
                from portfolio_app.studies.study_market import benchmark_history
                first, last = _benchmark_period(config)
                observed = benchmark_history(benchmark_currency, first.isoformat(), last.isoformat())
                current = next((r for r in pools if r['currency'] == benchmark_currency), None)
                rows = _bank_rate_rows(draft.get('rate_schedule', ()), observed, current)
                import_table('rate_schedule', rows)
                st.rerun()
            except (DataError, ValueError, TypeError, OSError, ImportError) as exc:
                st.error(str(exc))
        table('Optional dated annual rate overrides; known only from their effective date', 'rate_schedule',
            [dict(date='', currency=reporting_currency, bank_credit=0., broker_credit=0., broker_debit=0., source='Manual')])
        st.caption(tr('Downloaded benchmark rates apply only to bank yield; broker credit/debit assumptions remain explicit. '
                   'A prospective run holds the latest known input rate; historical overrides are never applied before their date.'))
    if selected_contract:
        config['contract_snapshot'] = dict(product=selected_contract.product, currency=selected_contract.currency,
            multiplier=selected_contract.multiplier, expiry=selected_contract.expiry, tick=selected_contract.tick,
            return_convention=selected_contract.return_convention)
    effective = config.copy()
    if mode in (SETTLEMENTS, PROXY):
        effective['pools'] = [{k: v for k, v in row.items() if k != 'fx'} for row in pools]
    # Download controls select evidence to load; the loaded observations drive the study.
    for field in ('ticker', 'history_years'):
        effective.pop(field, None)
    digest = sha256(json.dumps(effective, sort_keys=True, default=str).encode()).hexdigest()
    if directory and settings_area.button(tr('Save study settings'), key=prefix+'save'):
        try:
            mounted = {_draft_field(mode, name) for name in config}
            other = {name: value for name, value in draft.items() if name not in mounted}
            save_study_settings(directory, key, {**config, 'other_inputs': other}, draft_revision)
            st.session_state[prefix+'draft_revision'] = load_study_settings(directory)[1]
            st.success(tr('Scenario settings saved. Actual portfolio records are unchanged.'))
        except (DataError, OSError) as exc:
            st.error(str(exc))
    if controls_area.button(tr('Run study'), type='primary', key=prefix+'run'):
        try:
            if not contract:
                contract = ScenarioContract(product, currency, multiplier, expiry, tick, convention)
            scenario, path_source, policy_map = prepare_study(config, contract, reporting_currency)
            with st.spinner(tr('Running identical paths for every policy…')):
                result = compare_policies(scenario, path_source, policy_map)
            st.session_state[prefix+'result'] = (digest, result)
        except (DataError, ValueError, TypeError, KeyError, OverflowError) as exc:
            st.error(str(exc))
    with results_area:
        cached = st.session_state.get(prefix+'result')
        if cached:
            if cached[0] != digest:
                st.info(tr('Inputs changed. Run the study to refresh the results.'))
                return
            summary, runs, examples = cached[1]
            st.caption(format_message('Amounts in {reporting_currency}; frequencies are fractions. Every candidate uses identical '
                'paths and starting reserves. Cash and always-long index alternatives use the same starting '
                'capital without futures fees/taxes; the index benchmark is unavailable for settlement-only '
                'histories.',
                reporting_currency=reporting_currency))
            st.dataframe(summary, hide_index=True)
            with st.expander(tr('Policy components')):
                st.dataframe(runs.groupby('policy', sort=False)[['cash_benchmark', 'index_benchmark', 'market_pnl', 'fx_pnl',
                    'bank_interest', 'broker_interest', 'fees', 'taxes', 'transfer_costs']].median())
            chosen = st.selectbox(tr('Inspect first path'), list(examples), key=prefix+'inspect')
            example = examples[chosen]
            import plotly.graph_objects as go
            from portfolio_app.interface.shared.charts import chart_config, style_figure
            from portfolio_app.interface.shared.chart_hover import chart_hover
            figure = go.Figure()
            for column, label in [('wealth', 'Total value'), ('bank', 'Bank'), ('broker', 'Broker'), ('transit', 'In transit')]:
                figure.add_scatter(x=example.events.date, y=example.events[column], name=label, mode='lines')
            figure.update_layout(yaxis_title=reporting_currency, height=350,
                                 legend=dict(orientation='h', x=0, y=1.02, yanchor='bottom'))
            st.plotly_chart(chart_hover(style_figure(figure)), width='stretch', config=chart_config())
            for issue in example.issues:
                st.warning(issue)
            st.caption(format_message('Cash reconciliation error: {reconciliation_error:.8f} {reporting_currency}. Notional and '
                'eligible collateral columns use contract currency; currency-labelled cash columns use their '
                'native currencies.',
                reconciliation_error=example.reconciliation_error, reporting_currency=reporting_currency))
            with st.expander(tr('Path accounting details')):
                st.dataframe(example.events, hide_index=True)


def prepare_study(config, contract, reporting_currency):
    """Validate UI values separately from Streamlit, without market or ledger I/O."""
    pools = config['pools']
    mode = config['mode']
    if mode in (FORWARD, ROLLING, COHORTS):
        fx = {r['currency']: float(r['fx']) for r in pools}
        if fx.get(reporting_currency) != 1.:
            raise DataError('Reporting-currency FX must equal one.')
    scenario = ScenarioInput(contract, _integer(config['quantity'], 'Contracts'), float(config['mark']), reporting_currency,
        bank=tuple(CashPool(r['currency'], float(r['bank'])) for r in pools),
        broker=tuple(CashPool(r['currency'], float(r['broker'])) for r in pools),
        collateral=tuple(Collateral(r['currency'], float(r['value']), float(r['haircut'])) for r in config['collateral']),
        initial_margin=float(config['initial_margin']), maintenance_margin=float(config['maintenance_margin']),
        fee_per_side=float(config['fee']), slippage_points=float(config['slippage']),
        foreign_cash_haircut=float(config['haircut'])/100, settlement_credit_limit=float(config['credit']),
        rates=tuple(InterestRate(r['currency'], float(r['bank_credit']), float(r['broker_credit']),
            float(r['broker_debit']), day_count=365 if r['currency'] == 'GBP' else 360) for r in pools)
            + tuple(InterestRate(r['currency'], float(r['bank_credit']), float(r['broker_credit']),
                float(r['broker_debit']), r['date'], 365 if r['currency'] == 'GBP' else 360)
                for r in config.get('rate_schedule', ()) if r.get('date')),
        payments=tuple(ScheduledPayment(r['date'], r['currency'], float(r['amount']), r['kind'], r['pool'])
                       for r in config['payments'] if r.get('date')),
        scale_margin=bool(config['scale_margin']))
    policies = {}
    for row in config['policies']:
        name = str(row['name']).strip()
        if not name or name in policies:
            raise DataError('Policy names must be nonempty and unique.')
        policies[name] = (StudyPolicy(float(row['target']), float(row['trigger']),
            tuple(c.strip().upper() for c in row['sources'].split(',')), _integer(row['delay'], 'Transfer delay'),
            float(row['conversion_cost']), float(row['transfer_fee']), bool(row['reenter']), row['reset'])
            if row['enabled'] else None)
        if policies[name] is not None:
            from dataclasses import replace
            policies[name] = replace(policies[name], mode=row.get('mode', 'target'),
                proportional=bool(row.get('proportional', False)), withdraw_excess=bool(row.get('withdraw_excess', False)))
    if mode != SETTLEMENTS:
        rolls = () if mode == FORWARD else tuple(Roll(r['date'], r['next_expiry']) for r in config['rolls'] if r.get('date'))
        common = dict(net_carry=float(config['carry'])/100, day_count=int(config['day_count']), rolls=rolls)
    if mode in MONTE_CARLO:
        dates = pd.bdate_range(config['start'], config['end']).union(pd.DatetimeIndex([config['start'], config['end']])).sort_values()
        if mode == ROLLING and not rolls:
            raise DataError('Rolling Monte Carlo needs an explicit roll calendar.')
        if int(config['paths_count'])*len(dates)*len(policies) > 2_000_000:
            raise DataError('Reduce paths, policies or horizon to at most two million observation-policy steps.')
        paths = forward_paths(scenario, dates, {d.date().isoformat(): fx for d in dates},
            paths=int(config['paths_count']), annual_return=float(config['annual_return'])/100,
            volatility=float(config['volatility'])/100, **common)
    else:
        if not config['history_source'].strip():
            raise DataError('Identify the historical source; no history is generated automatically.')
        rows = [r for r in config['history'] if r.get('date')]
        if len(rows) < 2:
            raise DataError('Enter at least two dated historical observations.')
        if any(date.fromisoformat(r['date']) > date.today() for r in rows):
            raise DataError('Historical observations cannot be in the future.')
        if config['history_currency'] != contract.currency:
            raise DataError('Historical prices must be in contract currency.')
        history_fx = {r['date']: {c: float(r[c]) for c in CURRENCIES} for r in rows}
        if mode == SETTLEMENTS:
            paths = [tuple(Observation(r['date'], float(r['price']), history_fx[r['date']],
                float(r['roll_entry']) if r.get('roll_entry') is not None else None,
                r.get('next_expiry') or '', config['history_source']) for r in rows)]
        else:
            proxy = pd.Series([float(r['price']) for r in rows], index=pd.to_datetime([r['date'] for r in rows]))
            if not config.get('history_benchmark', '').strip():
                raise DataError('Identify the underlying index before using a proxy.')
            # Shared adapter validates metadata and protects against substitution.
            from portfolio_app.studies.study_market import QualifiedHistory, validate_history_for_contract
            from portfolio_app.derivatives.derivative_market import CATALOG
            qualified = QualifiedHistory(proxy, config['history_benchmark'], config['history_currency'],
                config['history_convention'], config['history_source'], 'Explicit study proxy; not actual futures fills.')
            product = CATALOG.get(contract.product)
            validate_history_for_contract(qualified, contract,
                benchmark=product.underlying if product else config['history_benchmark'])
            qualifications = dict(proxy_currency=config['history_currency'], proxy_convention=config['history_convention'])
            if contract.return_convention == 'unknown':
                raise DataError('Identify the contract return convention before proxy reconstruction.')
            if mode == PROXY:
                paths = [reconstruct(scenario, proxy, history_fx, source=config['history_source']+' · approximate reconstruction', **common, **qualifications)]
            elif mode == COHORTS:
                paths = funding_cohorts(scenario, proxy, history_fx, start=config['start'], opening_fx=fx,
                    window=int(config['cohort_window']), step=int(config['cohort_step']),
                    low_volatility=float(config['threshold'])/100 if config['gate'] else None, **common, **qualifications)
            else:
                raise DataError('Unsupported study mode.')
    return scenario, paths, policies


def fetch_proxy_rows(ticker, years, reporting_currency, directory=None, *, service=None):
    """Free adjusted history plus exact-date FX; never infer instrument semantics."""
    if service is None:
        from portfolio_app.analytics.risk_data import RiskHistoryService, YahooRiskHistoryProvider
        cache = Path(directory)/'.cache'/'generalized-study-history' if directory else None
        service = RiskHistoryService(YahooRiskHistoryProvider(), cache)
    observed = service.get(ticker, years, refresh=True)
    if observed.prices.empty or observed.status not in ('fresh', 'cached') or observed.currency not in CURRENCIES:
        raise DataError('Fresh supported-currency proxy history is unavailable. Enter identified manual observations.')
    fx = {}
    for currency in CURRENCIES:
        if currency == reporting_currency:
            fx[currency] = pd.Series(1., index=observed.prices.index)
        else:
            rates = service.cash(currency, reporting_currency, years, refresh=True)
            if rates.status not in ('fresh', 'cached') or rates.currency != reporting_currency:
                raise DataError('Dated FX is unavailable. Existing observations are retained; manual entry remains available.')
            fx[currency] = rates.prices.reindex(observed.prices.index)
    frame = pd.DataFrame(dict(price=observed.prices, **fx))
    if frame.isna().any().any():
        raise DataError('Proxy and FX dates do not fully align. Supply exact dated observations; no forward fill is applied.')
    rows = [dict(date=stamp.date().isoformat(), **row, roll_entry=None, next_expiry='') for stamp, row in frame.to_dict('index').items()]
    return rows, (f'{ticker}: adjusted history in {observed.currency}; source Yahoo Finance. '
                  'FX supplied on exact price dates. Fund costs and tracking differences remain in the proxy. '
                  'Enter this source and confirm identity/currency/return convention before running.')
