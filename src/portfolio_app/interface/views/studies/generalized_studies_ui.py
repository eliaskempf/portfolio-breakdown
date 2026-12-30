"""Normal-workspace studies; settings writes never touch the actual journal."""
from portfolio_app.interface.shared.language import format_message, option_labels, preferences, tr
from portfolio_app.interface.shared.money import format_money
from portfolio_app.interface.views.studies.benchmark_notices import bank_cells, bank_details, source_detail
from dataclasses import asdict
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd
import streamlit as st

from portfolio_app.studies.generalized_studies import (
    CURRENCIES, CashPool, Collateral, InterestRate, Observation, Roll,
    ScenarioContract, ScenarioInput, ScheduledPayment,
    compare_policies, forward_paths, funding_cohorts, reconstruct,
)
from portfolio_app.interface.views.studies.study_validation import (
    COHORTS, FORWARD, MODES, MONTE_CARLO, PROXY, ROLLING, SETTLEMENTS,
    _integer, active_currencies, policy, study_issues,
)
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.storage import load_finite_json, save_document

SETTINGS_FILE = 'generalized-study-settings.json'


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


def _bank_evidence(observed):
    # Keep one record per publication request, including only its actual effective dates.
    return dict(currency=observed.currency, benchmark=observed.benchmark, source=observed.source,
                day_count=observed.day_count, qualification=observed.qualification,
                provenance=asdict(observed.provenance) if observed.provenance else None,
                dates=observed.values.index.strftime('%Y-%m-%d').tolist())


def _retain_bank_evidence(records, previous, rows):
    """Keep only unchanged bank observations. Broker assumptions have no publisher."""
    from portfolio_app.studies.study_market import BENCHMARKS

    def key(row):
        return row.get('currency'), row.get('date'), row.get('source')

    before = {key(row): row.get('bank_credit') for row in previous}
    downloaded = {record['source'] for record in records}
    # Earlier versions saved only the benchmark URL in the editable table.
    downloaded.update(url for _, _, url in BENCHMARKS.values())
    reset = False
    valid = set()
    for row in rows:
        if row.get('source') in downloaded:
            if key(row) in before and row.get('bank_credit') == before[key(row)]:
                valid.add(key(row))
            else:
                row['source'] = 'Manual'
                reset = True
    kept = []
    # New imports come first. Repeated downloads may overlap by just a few days.
    for record in records:
        days = []
        for day in record['dates']:
            identity = record['currency'], day, record['source']
            if identity in valid:
                days.append(day)
                valid.remove(identity)
        if days:
            kept.append({**record, 'dates': days})
    return kept, reset


def _proxy_help(evidence):
    lines = [tr('Adjusted prices include fund costs and tracking differences. FX uses exact price dates. Check the index and return convention.')]
    if evidence['price']:
        lines.append(source_detail(evidence['price']))
    for unit, source in evidence['fx'].items():
        if source:
            lines.append(f"{tr('FX')} {unit} → {evidence['reporting']} · {source_detail(source)}")
    return '\n\n'.join(lines)


def _example(unit):
    return dict(product='SYNTH', currency=unit, multiplier=10., tick=.1, convention='price',
                expiry=(date.today()+timedelta(days=90)).isoformat(), quantity=2, mark=1000.,
                end=(date.today()+timedelta(days=42)).isoformat(), paths_count=40,
                initial_margin=1000., maintenance_margin=800.,
                pools=[dict(currency=c, bank=2500. if c == unit else 0., broker=2400. if c == unit else 0.,
                            fx=1., bank_credit=0., broker_credit=0., broker_debit=0.) for c in CURRENCIES])


def _policies(position, unit, cash):
    # A scenario top-up, never an instruction to reserve or move real money.
    target = max(0., cash or 0.)
    trigger = .9*target
    if position and position.get('band') and position.get('last_price'):
        gross = abs(position['quantity'])*float(position['contract'].multiplier)*float(position['last_price'])
        target, trigger = gross*position['band'].target, gross*position['band'].minimum
    baseline = dict(name=tr('No transfers'), enabled=False, target=0., trigger=0.,
                    sources=','.join([unit, *(c for c in CURRENCIES if c != unit)]), delay=1,
                    conversion_cost=0., transfer_fee=0., reenter=False, reset='never', mode='target',
                    proportional=False, withdraw_excess=False)
    return [baseline, dict(baseline, name=tr('Top up from bank'), enabled=True,
                           target=round(target, 2), trigger=round(trigger, 2))]


def render_generalized_studies(directory=None, *, positions=(), reporting_currency='EUR', example=False):
    context = sha256(str(directory).encode()).hexdigest()[:10]
    records = {str(p['id']): p for p in positions}
    selected = None
    if records:
        selected = st.selectbox(tr('Study position'), list(records), format_func=lambda key: records[key]['name'],
                                key=f'generalized_position_{context}')
    position = records.get(selected)
    selected_contract = ScenarioContract.from_spec(position['contract']) if position else None
    identity = selected if position else 'example' if example else 'manual'
    try:
        saved_all, revision = load_study_settings(directory) if directory else ({}, None)
    except DataError as exc:
        st.error(str(exc))
        return
    base_key = f'{identity}:{reporting_currency}'
    names = ['Default', *(k[len(base_key)+1:] for k in saved_all if k.startswith(base_key+':'))]
    mode_area, scenario_area = st.columns([2, 1]) if directory else (st.container(), None)
    scenario_name = scenario_area.selectbox(tr('Saved scenario'), names, accept_new_options=True,
        format_func=lambda name: tr('Default') if name == 'Default' else name,
        key=f'generalized_scenario_{context}_{identity}_{reporting_currency}') if directory else 'Default'
    key = base_key if scenario_name == 'Default' else base_key+':'+scenario_name
    saved = _example(reporting_currency) if example else saved_all.get(key, {})
    scope = ('isolated:' if len(records) > 1 else 'single:')+key
    prefix = f'generalized_{context}_{sha256(scope.encode()).hexdigest()[:10]}_'
    st.session_state.setdefault(prefix+'draft_revision', revision)
    draft_revision = st.session_state[prefix+'draft_revision']
    if saved and position:
        st.caption(tr('Saved scenario inputs · Compare with the recorded values below.'))
    if revision != draft_revision:
        st.warning(tr('Saved study settings changed since this draft opened. Reload before saving; your draft is still visible.'))
    contract_area = st.container()
    controls_area = st.container(key=prefix+'controls')
    results_area = st.container(key=prefix+'results')
    settings_area = st.container(key=prefix+'assumptions')
    actions = settings_area.container(horizontal=True)
    if actions.button(tr('Reset example') if example else tr('Reload saved study settings'), key=prefix+'reload'):
        for state_key in list(st.session_state):
            if state_key.startswith(prefix):
                del st.session_state[state_key]
        st.rerun()
    if prefix+'draft' not in st.session_state:
        st.session_state[prefix+'draft'] = _study_draft(saved)
    draft = st.session_state[prefix+'draft']
    mode = mode_area.selectbox(tr('Study mode'), MODES, format_func=option_labels(), index=MODES.index(draft.get('mode', FORWARD)), key=prefix+'mode')
    config = {'mode': mode}
    draft['mode'] = mode

    def remember(name, value):
        config[name] = value
        draft[_draft_field(mode, name)] = value
        return value

    def number(label, name, default, **kwargs):
        return remember(name, st.number_input(tr(label), value=draft.get(name, default), key=prefix+name, **kwargs))

    replacements = set()

    def replace_field(name, value):
        # Set the live widget as well as the draft. Reusing the same key with a
        # different default alone leaves the previous value in the browser.
        field = _draft_field(mode, name)
        draft[field] = st.session_state[prefix+field] = value
        replacements.add(field)

    def text_input(label, name, default, *, help=None, disabled=False):
        field = _draft_field(mode, name)
        value = None if field in replacements else draft.get(field, default)
        return remember(name, st.text_input(tr(label), value=value, key=prefix+field,
                                           help=help, disabled=disabled))

    def choose(label, name, options, default, *, disabled=False):
        field = _draft_field(mode, name)
        display = option_labels() if isinstance(default, str) else str
        index = None if field in replacements else options.index(draft.get(field, default))
        return remember(name, st.selectbox(tr(label), options, format_func=display,
                        index=index, key=prefix+field, disabled=disabled))

    def checkbox(label, name):
        return remember(name, st.checkbox(tr(label), value=draft.get(name, False), key=prefix+name))

    def table(label, name, defaults, *, columns=None, help=None):
        st.caption(tr(label), help=tr(help) if help else None)
        field = _draft_field(mode, name)
        generation = st.session_state.get(prefix+field+'_generation', 0)
        # A change in the cash grid's visible FX column remounts Streamlit's editor.
        # Seed the new layout from the same complete draft, including filtered columns.
        layout = '_dated_fx' if name == 'pools' and mode in (SETTLEMENTS, PROXY) else ''
        if name == 'rate_schedule' and draft.get('bank_evidence') and preferences().language != 'en':
            # The editor's read-only publication notes follow the selected language.
            layout = '_'+preferences().language
        widget = prefix+field+layout+str(generation)
        bases = st.session_state.setdefault(prefix+'table_bases', {})
        if widget not in st.session_state or field not in bases:
            values = draft.get(field, defaults)
            bases[field] = pd.DataFrame(values) if values else pd.DataFrame(columns=defaults[0])
            if name == 'rate_schedule' and draft.get('bank_evidence'):
                bases[field]['bank_rate_details'] = bank_cells(values, draft['bank_evidence'])
            if name == 'history' and mode in (PROXY, COHORTS):
                bases[field] = bases[field].drop(columns=['roll_entry', 'next_expiry'], errors='ignore')
            if name == 'history':
                for column in (*CURRENCIES, 'roll_entry'):
                    if column in bases[field]:
                        bases[field][column] = bases[field][column].astype(float)
        labels = {c: tr(c.replace('_', ' ').capitalize()) for c in bases[field] if c not in CURRENCIES}
        disabled = ['currency'] if name == 'pools' else False
        if name == 'rate_schedule' and 'bank_rate_details' in bases[field]:
            disabled = ['bank_rate_details']
        frame = st.data_editor(bases[field], num_rows='fixed' if name == 'pools' else 'dynamic',
                               disabled=disabled,
                               hide_index=True, key=widget, column_config=labels | (columns or {}))
        if name == 'rate_schedule' and 'bank_rate_details' in frame:
            frame = frame.drop(columns='bank_rate_details')
        return remember(name, _records(frame))

    def import_table(name, rows):
        field = _draft_field(mode, name)
        draft[field] = rows
        generation = prefix+field+'_generation'
        st.session_state[generation] = st.session_state.get(generation, 0)+1

    if selected_contract:
        contract = selected_contract
        currency, expiry = contract.currency, contract.expiry
        source = [format_message('{product} · {expiry} · {currency} · multiplier {multiplier:g}',
            product=contract.product, expiry=contract.expiry, currency=currency, multiplier=contract.multiplier)]
        if position.get('margin_date'):
            source.append(tr('Position margin')+' · '+position['margin_date'])
        elif position.get('estimate'):
            source.append(tr('Overnight estimates')+' · IBKR '+position['estimate'].strftime('%Y-%m-%d %H:%M UTC'))
        elif position.get('planned'):
            source.append(tr('Planned initial margin'))
        contract_area.caption(' · '.join(source))
    else:
        contract = None
        with contract_area.expander(tr('Contract and scenario'), expanded=not example):
            a, b, c = st.columns(3)
            with a:
                product = text_input('Product identifier', 'product', '')
                currency = choose('Contract currency', 'currency', CURRENCIES, reporting_currency)
            with b:
                multiplier = number('Point multiplier', 'multiplier', 1., min_value=.000001, format='%g')
                tick = number('Minimum tick', 'tick', .01, min_value=.000001, format='%g')
            with c:
                expiry = text_input('Contract last trading date', 'expiry', (date.today()+timedelta(days=90)).isoformat())
                convention = choose('Underlying return convention', 'convention', ['price', 'net', 'gross', 'unknown'], 'unknown')
    facts = position or {}
    stored = {r['currency']: r for r in draft.get('pools', [])}
    cash = {}
    def cash_inputs(unit, bank_area, broker_area):
        row = stored.get(unit, {})
        cash[unit] = {}
        for field, column, label in [('broker', broker_area, tr('Broker cash')), ('bank', bank_area, tr('Bank reserve'))]:
            default = facts.get('broker') if field == 'broker' and unit == currency else 0.
            cash[unit][field] = column.number_input(label+' · '+unit, value=row.get(field, default),
                min_value=0. if field == 'bank' else None, step=100., key=prefix+field+unit)

    with controls_area:
        st.caption(tr('Scenario assumptions')+' · '+currency, help=tr('Running a study never changes recorded holdings, cash or transactions. '
               'Scenarios use close-to-close observations and explicit assumptions, not broker liquidation rules.'))
        a, b, c, d = st.columns(4)
        with a:
            number('Signed scenario contracts', 'quantity', int(facts.get('quantity', 1)), step=1)
        with b:
            number('Opening price in points', 'mark', float(facts['last_price']) if facts.get('last_price') else None,
                   min_value=.000001, format='%g')
        cash_inputs(currency, d, c)
        a, b, c, d = st.columns(4)
        for column, name, label in [(a, 'initial_margin', 'Initial / contract'), (b, 'maintenance_margin', 'Maintenance / contract')]:
            # A late estimate replaces both untouched defaults, including a planned
            # initial margin. Saved and manually edited values (even blanks) win.
            widget = prefix+name
            edited = widget+'_edited'
            if facts.get('estimate') and not saved and not st.session_state.get(edited):
                if draft.get(name) != facts[name]:
                    st.session_state[widget] = facts[name]
            st.session_state.setdefault(widget, draft.get(name, facts.get(name)))
            remember(name, column.number_input(tr(label), value=None, key=widget, min_value=0., step=10.,
                     on_change=st.session_state.__setitem__, args=(edited, True)))
        if mode in (FORWARD, ROLLING, COHORTS):
            with c:
                text_input('Scenario start date', 'start', date.today().isoformat())
        if mode in MONTE_CARLO:
            with d:
                text_input('Scenario end date', 'end', expiry)
        if position:
            original = [format_message('{quantity:+d} contracts at {mark}', quantity=position['quantity'],
                                        mark=str(position['last_price']) if position['last_price'] else '—')]
            for label, name in [(tr('Broker cash'), 'broker'), (tr('Initial'), 'initial_margin'), (tr('Maintenance'), 'maintenance_margin')]:
                original.append(label+' '+format_money(facts.get(name), currency))
            st.caption(tr('Recorded inputs and estimates')+' · '+' · '.join(original))
    path_label = {FORWARD: 'Monte Carlo assumptions', ROLLING: 'Monte Carlo assumptions and rolls',
                  SETTLEMENTS: 'Observed settlements', PROXY: 'Historical proxy', COHORTS: 'Funding cohort inputs'}[mode]
    path_area = settings_area.expander(tr(path_label), expanded=mode != FORWARD)
    cash_area = settings_area.expander(tr('Cash, collateral and currency'))
    with cash_area:
        st.caption(format_message('All totals report in {reporting_currency}. FX is {reporting_currency_next} per currency unit. '
            'These are separate scenario reserves, never additional assets in your portfolio. Foreign '
            'collateral supports margin after a haircut but does not pay settlement.',
            reporting_currency=reporting_currency, reporting_currency_next=reporting_currency))
        for unit in CURRENCIES:
            if unit != currency:
                broker, bank = st.columns(2)
                cash_inputs(unit, bank, broker)
        rates = []
        for unit in CURRENCIES:
            fx = 1. if unit == reporting_currency else facts.get('fx') if unit == currency else None
            row = dict(currency=unit, fx=float(fx) if pd.notna(fx) else None,
                       bank_credit=0., broker_credit=0., broker_debit=0.)
            row.update({k: v for k, v in stored.get(unit, {}).items() if k in row})
            rates.append(row)
        draft['pools'] = rates
        pools = table('FX and annual interest rates', 'pools', rates,
            columns={'fx': None} if mode in (SETTLEMENTS, PROXY) else {'fx': st.column_config.NumberColumn(tr('FX'))})
        for row in pools:
            row.update(cash[row['currency']])
        st.caption(tr('Annual interest fields are decimals (0.03 = 3%). These are explicit constant assumptions; '
                   'EUR/USD accrue ACT/360 and GBP ACT/365. Forward FX defaults to the supplied constant rates.'))
        table('Dedicated noncash collateral; exclude amounts already in cash above', 'collateral',
            [dict(currency=reporting_currency, value=0., haircut=.2)])
        number('Foreign cash haircut (%)', 'haircut', 10., min_value=0., max_value=100.)
        number('Allowed settlement-currency debit', 'credit', 0., min_value=0.)
        checkbox('Scale margin with contract price', 'scale_margin')
    defaults = _policies(position, currency, cash[currency]['broker'])
    # Follow the starting reserve until the user edits or saves the candidate.
    previous = st.session_state.get(prefix+'suggested_policies')
    if (not saved.get('policies') and previous and previous != defaults
            and draft.get('policies') == previous):
        import_table('policies', defaults)
    st.session_state[prefix+'suggested_policies'] = defaults
    with controls_area.expander(tr('Funding policies')+' · '+currency):
        st.caption(tr('Policy target and trigger are settlement-currency cash amounts. Source order determines which '
                   'bank currency funds a transfer first. Currency conversion occurs at dispatch; arrival follows '
                   'the maintenance check. Below maintenance triggers a close; equality does not.'))
        policies = table('Transfers off keeps a no-transfer baseline. Delay is in observations.', 'policies', defaults,
            columns={'enabled': tr('Transfers'), 'reset': st.column_config.SelectboxColumn(tr('Reset'), options=['never', 'monthly', 'quarterly']),
                     'mode': st.column_config.SelectboxColumn(tr('Mode'), options=['target', 'buffer'])})
        st.caption(tr('Conversion cost is a decimal fraction; transfer fee is in contract currency. '
                   'Mode is target or buffer above maintenance. Proportional scales the target/buffer with price. '
                   'Optional monthly/quarterly excess withdrawals return settlement-currency cash to the bank with the same delay. '
                   'Add rows for parameter sweeps on identical paths.'))
    with settings_area.expander(tr('Execution costs and manual payments')):
        number('Fee per contract per side, contract currency', 'fee', float(facts.get('fee', 0.)), min_value=0.)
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
            from portfolio_app.derivatives.derivative_market import CATALOG
            known = CATALOG.get(selected_contract.product if selected_contract else product)
            identity_area = st.container()
            ticker = text_input('Optional free proxy ticker', 'ticker', '')
            years = choose('Proxy history years', 'history_years', [1, 3, 5, 10], 3)
            if st.button(tr('Load free proxy and dated FX'), key=prefix+'load_history', disabled=not ticker.strip(),
                         help=tr('Load dated prices and FX for a public listing. Verify that the index, currency and return convention match the contract.')):
                try:
                    rows, evidence = fetch_proxy_rows(ticker.strip(), years, reporting_currency, directory)
                    import_table('history', rows)
                    draft['proxy_evidence'] = evidence
                    replace_field('history_currency', evidence['currency'])
                    publisher = evidence['price']['origin'] if evidence['price'] else ''
                    replace_field('history_source', evidence['ticker']+' · '+publisher if publisher else '')
                    # The downloaded listing cannot certify either contract assumption.
                    replace_field('history_benchmark', '')
                    replace_field('history_convention', 'unknown')
                except (DataError, ValueError, OSError) as exc:
                    st.error(str(exc))
        if mode not in MONTE_CARLO:
            history_field = _draft_field(mode, 'history')
            # Older Monte Carlo settings could contain manually entered, untyped history.
            if not any(r.get('date') for r in draft.get(history_field, ())) and any(r.get('date') for r in draft.get('legacy_history', ())):
                if st.button(tr('Use previously saved observations'), key=prefix+history_field+'_legacy',
                             help=tr('Use these rows only if their prices are the evidence required by this study.')):
                    import_table('history', draft['legacy_history'])
                    for name in ('history_source', 'history_currency'):
                        if 'legacy_'+name in draft:
                            replace_field(name, draft['legacy_'+name])
            source_area = st.container()
            row = dict(date='', price=0., **{c: 1. if c == reporting_currency else None for c in CURRENCIES})
            if mode == SETTLEMENTS:
                row.update(roll_entry=None, next_expiry='')
                label = 'Observed settlements and dated FX. For a roll, enter the new contract price and expiry.'
            else:
                label = 'Proxy index levels and dated FX'
            previous = draft.get(history_field, ())
            rows = table(label, 'history', [row], help=tr('Enter dated FX for the contract, reporting currency and every currency used by cash, collateral or payments.'))
            evidence = draft.get('proxy_evidence') if mode != SETTLEMENTS else None
            if evidence and rows != previous:
                # FX edits alone must never unlock the native price unit.
                if len(rows) != len(previous) or any(
                        (old.get('date'), old.get('price')) != (new.get('date'), new.get('price'))
                        for old, new in zip(previous, rows)):
                    draft.pop('proxy_evidence')
                    evidence = None
                    replace_field('history_source', '')
                    replace_field('history_benchmark', '')
                    replace_field('history_convention', 'unknown')
                else:
                    evidence['fx'] = {unit: source for unit, source in evidence['fx'].items()
                                      if all(old.get(unit) == new.get(unit) for old, new in zip(previous, rows))}
            if mode != SETTLEMENTS:
                with identity_area:
                    text_input('Underlying index identity for this scenario', 'history_benchmark', '',
                               help=known.underlying if known else None)
            with source_area:
                source = 'Settlement price source' if mode == SETTLEMENTS else 'Historical proxy source'
                text_input(source, 'history_source', '', disabled=bool(evidence and evidence['price']),
                           help=_proxy_help(evidence) if evidence else None)
                choose('Historical series currency', 'history_currency', CURRENCIES,
                       selected_contract.currency if selected_contract else currency, disabled=bool(evidence))
                if mode != SETTLEMENTS:
                    choose('Historical series return convention', 'history_convention', ['price', 'net', 'gross', 'unknown'], 'unknown')
        if mode == COHORTS:
            number('Cohort observations', 'cohort_window', 253, min_value=2, step=1)
            number('Cohort start step', 'cohort_step', 21, min_value=1, step=1)
            if checkbox('Restrict cohorts using prior 20-return volatility', 'gate'):
                number('Prior volatility limit (%)', 'threshold', 15., min_value=0.)
            st.caption(tr('Cohort dates are translated to the scenario start. FX movements use the opening FX rates. '
                       'Overlapping cohorts are dependent observations.'))
    with cash_area:
        benchmark_currency = st.selectbox(tr('Optional free bank-rate benchmark currency'), CURRENCIES, key=prefix+'rate_currency')
        importing_rates = st.button(tr('Load free bank benchmark rates'), key=prefix+'load_rates')
        if importing_rates:
            try:
                from portfolio_app.studies.study_market import benchmark_history
                first, last = _benchmark_period(config)
                observed = benchmark_history(benchmark_currency, first.isoformat(), last.isoformat())
                current = next((r for r in pools if r['currency'] == benchmark_currency), None)
                rows = _bank_rate_rows(draft.get('rate_schedule', ()), observed, current)
                draft['bank_evidence'] = [_bank_evidence(observed), *draft.get('bank_evidence', ())]
                import_table('rate_schedule', rows)
            except (DataError, ValueError, TypeError, OSError, ImportError) as exc:
                st.error(str(exc))
        previous = draft.get('rate_schedule', ())
        rows = table('Dated annual rate overrides by effective date', 'rate_schedule',
            [dict(date='', currency=reporting_currency, bank_credit=0., broker_credit=0., broker_debit=0., source='Manual')],
            columns={'source': tr('Bank rate source')}, help='Publication may follow the effective date.')
        if importing_rates or (previous and previous != rows):
            prior = draft.get('bank_evidence', [])
            draft['bank_evidence'], reset = _retain_bank_evidence(prior, previous, rows)
            if reset or (not importing_rates and prior != draft['bank_evidence']):
                # Remount the editor so its visible and exported source labels match the draft.
                import_table('rate_schedule', rows)
                st.rerun()
        with st.container():
            for record in draft.get('bank_evidence', ()):
                st.caption(' · '.join([record['currency'], record['benchmark'], record['day_count']]),
                           help=bank_details(record))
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
    if directory and actions.button(tr('Save study settings'), key=prefix+'save'):
        try:
            mounted = {_draft_field(mode, name) for name in config}
            other = {name: value for name, value in draft.items() if name not in mounted}
            save_study_settings(directory, key, {**config, 'other_inputs': other}, draft_revision)
            st.session_state[prefix+'draft_revision'] = load_study_settings(directory)[1]
            st.success(tr('Scenario settings saved. Actual portfolio records are unchanged.'))
        except (DataError, OSError) as exc:
            st.error(str(exc))
    issues = study_issues(config, selected_contract, reporting_currency)
    with controls_area:
        if issues:
            st.warning('**'+tr('Review before running')+'**\n\n'+'\n'.join('- '+tr(issue) for issue in issues))
        if mode == COHORTS:
            st.caption(tr('Overlapping cohorts are dependent observations.'))
        if position and config['quantity']*position['quantity'] < 0:
            st.caption(tr('Direction changed. Review margins for the opposite side.'))
        if not any(r.get('bank') for r in pools) and any(p.get('enabled') for p in policies):
            st.caption(tr('No bank reserve for top-ups. Enter bank cash to fund transfers.'))
        if mode in MONTE_CARLO:
            st.caption(format_message('{count} paths · Growth {growth:g}% · Volatility {vol:g}% · {policies}',
                       count=config['paths_count'], growth=config['annual_return'], vol=config['volatility'],
                       policies=' / '.join(str(p.get('name') or '') for p in policies)))
        if not st.session_state.get(prefix+'result'):
            st.caption(tr('Same paths and reserves · Liquidation risk, cash shortfall, ending wealth and a sample path'))
        run = st.button(tr('Run study'), type='primary', key=prefix+'run', disabled=bool(issues))
    if run and not issues:
        try:
            if not contract:
                contract = ScenarioContract(product, currency, multiplier, expiry, tick, convention)
            scenario, path_source, policy_map = prepare_study(config, contract, reporting_currency)
            with st.spinner(tr('Running identical paths for every policy…')):
                result = compare_policies(scenario, path_source, policy_map)
            st.session_state[prefix+'result'] = (digest, result)
        except (DataError, ValueError, TypeError, KeyError, OverflowError) as exc:
            controls_area.error(tr(str(exc)))
    with results_area:
        cached = st.session_state.get(prefix+'result')
        if cached:
            if cached[0] != digest:
                st.info(tr('Inputs changed. Run the study to refresh the results.'))
                return
            from portfolio_app.interface.views.studies.study_results_ui import comparison
            comparison(cached[1], prefix, reporting_currency, draft.get('bank_evidence', ()))


def prepare_study(config, contract, reporting_currency):
    """Validate UI values separately from Streamlit, without market or ledger I/O."""
    active = active_currencies(config, contract.currency, reporting_currency)
    pools = [r for r in config['pools'] if r['currency'] in active]
    mode = config['mode']
    if mode in (FORWARD, ROLLING, COHORTS):
        fx = {r['currency']: float(r['fx']) for r in pools}
        if fx.get(reporting_currency) != 1.:
            raise DataError('Reporting-currency FX must equal one.')
    scenario = ScenarioInput(contract, _integer(config['quantity'], 'Contracts'), float(config['mark']), reporting_currency,
        bank=tuple(CashPool(r['currency'], float(r['bank'])) for r in pools),
        broker=tuple(CashPool(r['currency'], float(r['broker'])) for r in pools),
        collateral=tuple(Collateral(r['currency'], float(r['value']), float(r['haircut'])) for r in config['collateral'] if r['value'] != 0),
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
        policies[name] = policy(row)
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
        history_fx = {r['date']: {c: float(r[c]) for c in active} for r in rows}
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
        from portfolio_app.market.service import market_for_cache
        from portfolio_app.analytics.risk_data import RiskHistoryService, AdjustedRiskReader
        cache = Path(directory)/'.cache'/'generalized-study-history' if directory else None
        service = RiskHistoryService(AdjustedRiskReader(market_for_cache(cache)), cache)
    observed = service.get(ticker, years, refresh=True)
    if observed.prices.empty or observed.status not in ('fresh', 'cached') or observed.currency not in CURRENCIES:
        raise DataError('Fresh supported-currency proxy history is unavailable. Enter identified manual observations.')

    def provenance(series):
        source = getattr(series, 'source', None)
        return asdict(source) if source else None

    evidence = dict(ticker=ticker, currency=observed.currency, reporting=reporting_currency,
                    price=provenance(observed), fx={})
    fx = {}
    for currency in CURRENCIES:
        if currency == reporting_currency:
            fx[currency] = pd.Series(1., index=observed.prices.index)
        else:
            rates = service.cash(currency, reporting_currency, years, refresh=True)
            if rates.status not in ('fresh', 'cached') or rates.currency != reporting_currency:
                raise DataError('Dated FX is unavailable. Existing observations are retained; manual entry remains available.')
            fx[currency] = rates.prices.reindex(observed.prices.index)
            evidence['fx'][currency] = provenance(rates)
    frame = pd.DataFrame(dict(price=observed.prices, **fx))
    if frame.isna().any().any():
        raise DataError('Proxy and FX dates do not fully align. Supply exact dated observations; no forward fill is applied.')
    rows = [dict(date=stamp.date().isoformat(), **row) for stamp, row in frame.to_dict('index').items()]
    return rows, evidence
