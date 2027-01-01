"""Explicit-run funding studies and event inspection."""
from portfolio_app.interface.shared.language import format_message, option_labels, tr
from portfolio_app.interface.shared.number_format import return_percent
from portfolio_app.interface.shared.chart_hover import chart_hover
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from portfolio_app.interface.shared.money import euros
from portfolio_app.interface.shared.charts import chart_config
from portfolio_app.interface.views.studies.benchmark_notices import estr_inputs, source_detail, with_input_notice

from portfolio_app.studies.futures_funding import FundingPolicy, FundingStudy, trailing_volatility
from portfolio_app.studies.futures_funding_data import load_funding_history, load_funding_settings, save_funding_settings
from portfolio_app.studies.futures_funding_study import paired_window, run_funding_study, run_identity, short_horizon_moves
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.funding_paths import HISTORY_FILES, resolved_history


@st.cache_data(show_spinner=False, max_entries=3)
def cached_study(position, settings, study, history):
    return run_funding_study(position, settings, study, history)


def policy_label(policy):
    return f"{'Target' if policy.mode == 'target' else 'Loss buffer'} €{policy.amount:,.0f}" + (' · scaled' if policy.proportional else '')


def _rules(prefix, initial):
    a, b, c = st.columns(3)
    delay = a.number_input(tr('Transfer delay (observations)'), min_value=1, max_value=21,
                          value=initial.delay, key=prefix+'delay')
    frequency = b.selectbox(tr('Cash reset'), ['monthly', 'quarterly'], format_func=option_labels(),
                           index=int(initial.frequency == 'quarterly'), key=prefix+'frequency')
    early = c.checkbox(tr('Early replenishment'), value=initial.trigger is not None, key=prefix+'early')
    trigger = c.slider(tr('Cushion remaining at request (%)'), 0, 100,
                       value=round(100*(initial.trigger if initial.trigger is not None else .5)), key=prefix+'trigger') if early else None
    scaling = a.checkbox(tr('Scale target / buffer with notional'), value=initial.proportional, key=prefix+'scaling')
    return dict(delay=delay, frequency=frequency, trigger=trigger/100 if trigger is not None else None, proportional=scaling)


def funding_controls(directory, context, *, details_area=None):
    details_area = details_area or st
    try:
        saved, revision = load_funding_settings(directory)
    except DataError as exc:
        st.error(str(exc)); return None, None
    study, source = saved if saved else (None, '')
    revision_key = f'futures_funding_revision_{context}'
    if revision_key not in st.session_state:
        st.session_state[revision_key] = revision
    key = f'futures_input_{context}_funding_'
    st.caption(tr('Hypothetical funding reserve'), help=tr('Study deposits, transfers and results never change your portfolio.'))
    reserve_col, policy_col, amount_col = st.columns(3)
    reserve = reserve_col.number_input(tr('Total study reserve (€)'), min_value=1., value=study.reserve if study else None,
                                step=1000., key=key+'reserve', placeholder=tr('Enter broker + bank cash'))
    base = study.baseline if study else FundingPolicy(0.)
    mode = policy_col.selectbox(tr('Baseline policy'), ['target', 'buffer'],
        format_func={'target': 'Broker cash target', 'buffer': 'Loss buffer above maintenance'}.get,
        index=int(base.mode == 'buffer'), key=key+'baseline_mode',
        help=tr('Every candidate is compared with this policy. Initial margin and opening costs can require more cash than the target.'))
    target_help = 'Enter the total cash you want at the broker, including the amount covering maintenance margin.'
    buffer_help = 'Enter the extra cash to hold above maintenance margin. A €100 buffer with €300 maintenance targets €400 at the broker.'
    amount_label = 'Baseline broker cash target (€)' if mode == 'target' else 'Baseline loss buffer (€)'
    baseline_amount = amount_col.number_input(amount_label, min_value=0., value=base.amount if study else None,
        step=1000., key=key+'baseline_amount', help=target_help if mode == 'target' else buffer_help)
    with details_area.expander(tr('Baseline funding rules')):
        st.caption(tr('Market, costs, rates and margin stress apply equally to the baseline and each candidate.'))
        baseline_rules = _rules(key+'baseline_', base)
    candidates = study.candidates if study else ()
    left, right = st.columns(2)
    targets = left.text_input(tr('Candidate broker targets (€; comma-separated)'),
        value=', '.join(str(p.amount) for p in candidates if p.mode == 'target'), key=key+'targets', help=target_help)
    buffers = right.text_input(tr('Candidate loss buffers (€; comma-separated)'),
        value=', '.join(str(p.amount) for p in candidates if p.mode == 'buffer'), key=key+'buffers', help=buffer_help)
    with details_area.expander(tr('Candidate funding rules')):
        rules = _rules(key+'candidate_', candidates[0] if candidates else FundingPolicy(0.))
        st.caption(tr('A loss-buffer policy adds its buffer to current maintenance. Initial-margin funding floors can increase actual cash usage. '
                   'Outgoing sweeps are immediate; incoming transfers arrive after the margin check and earn no interest in transit.'))
    with details_area.expander(tr('History, cohort & margin stress'), expanded=not bool(source)):
        if not source:
            for name in HISTORY_FILES:
                if (Path(directory)/name).is_file():
                    source = str(Path(directory).resolve()/name); break
        source = st.text_input(tr('History CSV, EUR return snapshot, or handoff directory'), value=source, key=key+'source')
        st.caption(tr('CSV columns: date, eur_index. Reads local data without changing it. Archived scripts are never executed.'))
        a, b = st.columns(2)
        years = a.selectbox(tr('Historical window (years)'), [1, 5], index=int(bool(study and study.years == 5)), key=key+'years')
        step = b.selectbox(tr('Start spacing (observations)'), [1, 21], index=int(bool(study and study.step == 21)), key=key+'step')
        low_vol = a.checkbox(tr('Low-volatility starts only'), value=study.low_vol_only if study else False, key=key+'cohort')
        threshold = b.number_input(tr('Opening volatility threshold (%)'), min_value=.1, max_value=100.,
            value=100*study.vol_threshold if study else 15., disabled=not low_vol, key=key+'threshold')
        vol_margin = st.checkbox(tr('Stress margins with trailing volatility'), value=study.volatility_margin if study else False, key=key+'vol_margin')
        st.caption(tr('Volatility stress uses 20 trailing simple returns × √260, with margin multiplier clipped to 1–3× relative to 15% volatility. '
                   'It multiplies the shared margin stress. Full warm-up is required. These are assumed requirements, not past broker margins.'))
    if reserve is None or baseline_amount is None or not (targets.strip() or buffers.strip()):
        st.info(tr('Enter a total reserve, one baseline amount and at least one candidate target or loss buffer.'))
        return None, source
    try:
        policies = tuple(FundingPolicy(float(value.strip()), mode=kind, **rules)
            for kind, values in [('target', targets), ('buffer', buffers)] for value in values.split(',') if value.strip())
        study = FundingStudy(reserve, FundingPolicy(baseline_amount, mode=mode, **baseline_rules), policies,
                             years, step, low_vol, threshold/100, vol_margin)
    except (ValueError, TypeError) as exc:
        st.error(format_message('Check study inputs: {exc}', exc=exc)); return None, source
    if details_area.button(tr('Save funding study settings'), key=f'futures_funding_save_{context}'):
        try:
            save_funding_settings(directory, study, source, st.session_state[revision_key])
        except (DataError, OSError) as exc:
            st.error(str(exc))
        else:
            _, st.session_state[revision_key] = load_funding_settings(directory)
            st.success(tr('Funding study settings saved. Portfolio cash and position unchanged.'))
    return study, source


def render_funding(position, settings, provenance, directory, context, settings_area, *, stress=False):
    st.subheader(tr('Stress & history') if stress else tr('Funding policies'))
    st.caption(tr('Historical policy comparison'), help=tr('Historical moves applied to the current integer-contract position, including quarterly rolls. '
               'All candidates have the same reserve and starting exposure as the fixed baseline.'))
    study, source = funding_controls(directory, context, details_area=settings_area)
    history, error, identity = None, None, None
    if source:
        try:
            history = load_funding_history(resolved_history(directory, source))
        except DataError as exc:
            error = str(exc)
    else:
        error = 'Choose a local historical price source to run the study.'
    if provenance.get('financing_error') or provenance.get('benchmark_error'):
        error = provenance.get('financing_error') or provenance.get('benchmark_error')
    if study and history:
        identity, _ = run_identity(position, settings, study, history.digest)
    if error:
        st.info(error)
    run_key = f'futures_funding_result_{context}'
    if st.button(tr('Run funding study'), type='primary', disabled=study is None or history is None or bool(error), key=f'futures_funding_run_{context}'):
        try:
            with st.spinner(tr('Replaying paired historical windows…')):
                result = cached_study(position, settings, study, history)
            st.session_state[run_key] = (result, position, settings, study, history, provenance.get('dated_reference'))
        except (DataError, ValueError, OverflowError) as exc:
            st.error(str(exc))
    saved_run = st.session_state.get(run_key)
    if not saved_run:
        return
    result, run_position, run_settings, run_study, run_history, *references = saved_run
    # A previous run can remain visible while assumptions change. Keep its own evidence.
    notice = estr_inputs(run_settings, references[0] if references else None)
    if identity != result.metadata['identity'] or error:
        st.warning(tr('Results are stale: inputs or source changed. Showing the previous run; run the study again to apply edits.'))
    st.caption(format_message('{window_count:,} overlapping windows · {years} year(s) · {excluded_warmup} excluded for '
        'warm-up, {excluded_cohort} for opening volatility. Historical frequencies describe this '
        'cohort; they are not forecast liquidation probabilities.',
        window_count=result.metadata['window_count'], years=run_study.years, excluded_warmup=result.metadata['excluded_warmup'], excluded_cohort=result.metadata['excluded_cohort']),
        help=notice or None)
    if stress:
        render_stress(result, run_position, run_settings, run_study, run_history, context, notice)
    else:
        render_summary(result, run_study, notice)
    with st.expander(tr('Run assumptions & model')):
        st.caption(f"{run_history.source} · {result.metadata['source_start']} → {result.metadata['source_end']}")
        if evidence := result.metadata.get('price_provenance'):
            st.caption(source_detail(evidence))
        st.caption(format_message('Model {model} · Run {identity}',
            model=result.metadata['model'], identity=result.metadata['identity'][:10]))
        st.caption(run_history.qualification)
        st.write(format_message('Bank yield {savings_rate:.2%}; broker yield {cash_rate:.2%}; financing {financing_rate:.2%}. '
            'Dated starting rates stay constant during replay, with ACT/360 cash accrual. No historical '
            'rate reconstruction is implied.',
            savings_rate=run_settings.savings_rate, cash_rate=run_settings.cash_rate, financing_rate=run_settings.financing_rate))
        st.write(tr('P&L and interest precede the strict-below-maintenance check; due transfers arrive afterwards. '
                 'Rolls close the old contract before receipts and entry into the next maturity. Full re-entry requires initial margin plus costs. '
                 'No new exposure opens at the endpoint; open exposure is closed and cash in transit remains wealth. '
                 'No external deposits, partial liquidation, intraday prices, debit interest, taxes or broker netting are modeled.'))
        st.write(tr('Calendar spacing is preserved on a translated timeline. Quarterly rolls use the preceding available observation, '
                 'without exchange-holiday or banking-calendar reconstruction. Existing Monte Carlo views retain permanent exits and no top-ups.'))
        st.json(result.metadata)


def render_summary(result, study, notice=''):
    frame = result.summary.copy()
    frame['Policy'] = [policy_label(study.candidates[int(i)]) for i in frame.candidate]
    risk = go.Figure()
    for column, label in [('liquidation_frequency', 'Any liquidation'), ('roll_failure_frequency', 'Cannot fund a roll'), ('shortfall_frequency', 'Reserve shortfall')]:
        risk.add_bar(x=frame.Policy, y=frame[column], name=label)
    risk.update_layout(barmode='group', yaxis_title='Paired historical windows (%)', yaxis_range=[0, 100], height=330)
    st.plotly_chart(chart_hover(risk), width='stretch', config=chart_config(zoom=True))
    returns = go.Figure()
    for column, label in [('mean_delta', 'Mean difference'), ('median_delta', 'Median difference'), ('worst_delta', 'Worst difference'), ('lower_tail_mean', 'Worst 1% mean')]:
        returns.add_scatter(x=frame.Policy, y=frame[column], mode='lines+markers', name=label)
    returns.add_hline(y=0, line_color='#94a3b8')
    returns.update_layout(yaxis_title='Final wealth difference versus fixed baseline (€)', height=350)
    st.plotly_chart(chart_hover(returns), width='stretch', config=chart_config(zoom=True))
    st.caption(tr('Differences include the entire broker + bank + transit reserve. Tail values are historical observations, not future loss bounds. '
               'Each row uses its eligible paired windows; compare feasibility counts before ranking policies.'))
    names = dict(paired_windows='Paired windows', infeasible_windows='Infeasible windows', opening_cash='Mean actual opening cash (€)',
        average_broker='Mean cash held at broker (€)', missed_intervals='Mean missed intervals', mean_delta='Mean difference (€)',
        worst_delta='Worst difference (€)', lower_tail_mean='Worst 1% mean (€)')
    st.dataframe(with_input_notice(frame[['Policy', *names]].rename(columns=names), notice),
                 hide_index=True, width='stretch')
    attribution = go.Figure()
    for column, label, sign in [('delta_market_pnl', 'Market exposure', 1), ('delta_carry_pnl', 'Carry / basis', 1),
        ('delta_bank_interest', 'Bank interest', 1), ('delta_broker_interest', 'Broker interest', 1), ('delta_costs', 'Extra execution costs', -1)]:
        attribution.add_bar(x=frame.Policy, y=sign*frame[column], name=label)
    attribution.update_layout(barmode='relative', yaxis_title='Mean contribution to relative wealth (€)', height=330)
    st.plotly_chart(chart_hover(attribution), width='stretch', config=chart_config(zoom=True))
    st.caption(tr('Carry / basis is the exact residual between contract settlement P&L and unfinanced index movement; it is not an additional deduction.'))


def render_stress(result, position, settings, study, history, context, notice=''):
    key = f'futures_input_{context}_funding_detail_'
    candidate = st.selectbox(tr('Funding policy to inspect'), list(range(len(study.candidates))),
        format_func=lambda i: policy_label(study.candidates[i]), key=key+'candidate')
    mode = st.radio(tr('Historical replay selection'), ['Study window', 'Selected period / crisis'], format_func=option_labels(), horizontal=True, key=key+'mode')
    if mode == 'Study window':
        subset = result.windows.loc[result.windows.candidate.eq(candidate)].sort_values('delta_wealth', na_position='last')
        choices = list(range(len(subset)))
        selected = st.selectbox(tr('Window (worst relative result first)'), choices,
            format_func=lambda i: f"{subset.iloc[i].start:%Y-%m-%d} → {subset.iloc[i].end:%Y-%m-%d}", key=key+'window_'+result.metadata['identity'])
        row = subset.iloc[selected]
        prices = history.prices.loc[row.start:row.end]
    else:
        periods = {'Custom': None, 'Financial crisis': ('2007-10-31', '2009-06-30'),
                   'COVID': ('2020-02-19', '2020-06-30'), '2022': ('2021-12-31', '2022-12-30')}
        period = st.selectbox(tr('Historical period'), list(periods), key=key+'period')
        initial = periods[period] or (history.prices.index[0].date(), history.prices.index[-1].date())
        a, b = st.columns(2)
        start = a.date_input(tr('Source start date'), pd.Timestamp(initial[0]).date(), key=key+'start_'+period)
        end = b.date_input(tr('Source end date'), pd.Timestamp(initial[1]).date(), key=key+'end_'+period)
        if pd.Timestamp(start) < history.prices.index[0] or pd.Timestamp(end) > history.prices.index[-1] or end <= start:
            st.info(tr('The selected period must fit the available history and end after its start.')); return
        prices = history.prices.loc[str(start):str(end)]
    try:
        rows, logs, baseline = paired_window(position, settings, study, prices, trailing_volatility(history.prices), record=True, candidate=candidate)
        moves = short_horizon_moves(history.prices, study.candidates[candidate].delay, short=position.contracts < 0)
    except (DataError, ValueError) as exc:
        st.warning(str(exc)); return
    row, ledger = rows[0], logs[candidate]
    if not row['paired_eligible']:
        st.warning(format_message('Infeasible opening reserve. Candidate requires {opening_cash}; baseline requires '
            '{baseline_opening_cash}.',
            opening_cash=euros(row['opening_cash']), baseline_opening_cash=euros(row['baseline_opening_cash']))); return
    a, b, c = st.columns(3)
    a.metric(tr('Actual opening broker cash'), euros(row['opening_cash']))
    b.metric(tr('Final difference versus baseline'), euros(row['delta_wealth']))
    c.metric(tr('Missed exposure intervals'), row['missed_intervals'])
    st.caption(format_message('Historical source {start:%Y-%m-%d} → {end:%Y-%m-%d}; translated simulation '
        '{simulation_start:%Y-%m-%d} → {simulation_end:%Y-%m-%d}.',
        start=row['start'], end=row['end'], simulation_start=row['simulation_start'], simulation_end=row['simulation_end']))
    fig = go.Figure()
    for column, label in [('broker', 'Broker cash'), ('bank', 'Bank cash'), ('transit', 'In transit'), ('maintenance', 'Maintenance requirement'), ('headroom', 'Loss headroom')]:
        fig.add_scatter(x=ledger.date, y=ledger[column], name=label, mode='lines')
    for column, label, symbol in [('liquidation', 'Liquidation', 'x'), ('reentry', 'Re-entry', 'triangle-up')]:
        events = ledger.loc[ledger[column]]
        fig.add_scatter(x=events.date, y=events.broker, mode='markers', name=label, marker=dict(symbol=symbol, size=10))
    fig.update_layout(yaxis_title='Cash / requirement (€)', xaxis_title='Simulation date', height=370)
    st.plotly_chart(chart_hover(fig), width='stretch', config=chart_config(zoom=True))
    relative = go.Figure()
    relative.add_scatter(x=ledger.date, y=ledger.wealth-baseline.wealth, name='Wealth difference', mode='lines')
    relative.add_hline(y=0)
    relative.update_layout(yaxis_title='Wealth versus baseline (€)', xaxis_title='Simulation date', height=280)
    st.plotly_chart(chart_hover(relative), width='stretch', config=chart_config(zoom=True))
    st.caption(format_message('Across all raw proxy windows of {observations} observations, worst running adverse move: '
        '{worst_running}; 1st percentile: {p01_running}. {description} are adverse. This separate '
        'raw-move summary excludes margin, financing and transfers; it is not a cash requirement.',
        observations=moves['observations'], worst_running=return_percent(moves['worst_running'] * 100), p01_running=return_percent(moves['p01_running'] * 100), description='Rises' if position.contracts < 0 else 'Falls'))
    with st.expander(tr('Event ledger · candidate and baseline')):
        st.dataframe(with_input_notice(ledger, notice), hide_index=True, width='stretch')
        st.dataframe(with_input_notice(baseline, notice), hide_index=True, width='stretch')
