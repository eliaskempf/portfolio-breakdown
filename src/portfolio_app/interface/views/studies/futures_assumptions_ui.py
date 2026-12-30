"""One live, persisted set of financial assumptions for all futures views."""
from portfolio_app.interface.shared.language import format_message, option_labels, tr
from portfolio_app.interface.shared.number_format import return_percent, signed_number, signed_percent
from datetime import date
from dataclasses import replace
import math

import streamlit as st

from portfolio_app.interface.views.studies.benchmark_notices import source_detail
from portfolio_app.studies.futures_comparison import ComparisonSettings, financing_from_estr
from portfolio_app.studies.futures_returns import load_return_estimate, refresh_return_history
from portfolio_app.studies.futures_market import VOL_FILE, load_observation, refresh_volatility
from portfolio_app.studies.futures_reference import estr_reference_for_start
from portfolio_app.studies.futures_workspace import load_comparison, save_comparison
from portfolio_app.portfolio.holdings import DataError


def _comparison_draft(position, directory, context, reference):
    stored, revision = load_comparison(directory, savings_rate=reference['estr_rate'] if reference else .03)
    dates = (position.quote_date, position.contract_expiry)
    draft_key = f'futures_shared_assumptions_{context}'
    draft = st.session_state.get(draft_key)
    settings = stored
    if draft and draft[0] == revision:
        settings = draft[1]
        if len(draft) > 2 and draft[2] != dates:
            settings = replace(settings, start_date=position.quote_date, until_expiry=bool(position.contract_expiry))
    key = f'futures_input_{context}_comparison_{revision}_{position.quote_date}_{position.contract_expiry}_'
    return stored, settings, revision, draft_key, key


def _starting_cash(settings, key):
    return st.number_input(tr('Starting cash (€)'), min_value=1., max_value=1e9, value=settings.comparison_capital,
                           step=1000., key=key+'capital')


def _margin_stress(settings, key):
    return st.number_input(tr('Margin requirement multiplier'), min_value=1., max_value=3.,
                           value=settings.margin_stress, step=.1, key=key+'stress')


def _scale_margin(settings, key):
    return st.checkbox(tr('Scale margin with contract value'), value=settings.scale_margin, key=key+'scale_margin')


def render_shock_assumptions(position, directory, context, reference):
    try:
        stored, draft, revision, draft_key, key = _comparison_draft(position, directory, context, reference)
        changes = dict(comparison_capital=_starting_cash(draft, key), margin_stress=_margin_stress(draft, key),
                       scale_margin=_scale_margin(draft, key))
        settings = replace(draft, **changes)
        dates = (position.quote_date, position.contract_expiry)
        st.session_state[draft_key] = (revision, settings, dates)
        if st.button(tr('Save collateral assumptions'), help=tr('Save the starting cash and margin rules shared with other sandbox studies.')):
            updated = replace(stored, **changes)
            save_comparison(directory, updated, revision)
            saved, new_revision = load_comparison(directory)
            if saved == updated:
                st.session_state[draft_key] = (new_revision, settings, dates)
            st.success(tr('Collateral assumptions saved.'))
    except (DataError, OSError) as exc:
        st.error(str(exc))
        return None
    return settings


def render_shared_assumptions(position, directory, context, reference, settings_area):
    try:
        _, saved, revision, draft_key, key = _comparison_draft(position, directory, context, reference)
    except DataError as exc:
        st.error(str(exc))
        return None, None
    pending = st.session_state.pop(f'futures_apply_estr_{context}', None)
    if pending is not None:
        st.session_state[key+'savings'] = pending
        st.session_state[key+'benchmark_source'] = 'ecb'
    pending_vol = st.session_state.pop(f'futures_apply_vol_{context}', None)
    if pending_vol is not None:
        st.session_state[key+'vol'] = pending_vol
    try:
        historical = load_observation(directory, VOL_FILE)
    except DataError as exc:
        st.warning(str(exc))
        historical = None
    capital = _starting_cash(saved, key)
    with settings_area:
        strategy_area = st.container()
    mode = strategy_area.radio(tr('Holding strategy'), ['Single-contract / custom horizon', 'Hold & roll quarterly'], format_func=option_labels(),
                    index=int(saved.rolling), horizontal=True, key=key+'strategy')
    rolling = mode == 'Hold & roll quarterly'
    rolling_years = strategy_area.number_input(tr('Rolling holding period (years)'), min_value=1, max_value=30,
                                   value=saved.rolling_years, key=key+'years') if rolling else saved.rolling_years
    with settings_area.expander(tr('Shared futures assumptions')):
        a, b = st.columns(2)
        start = a.date_input(tr('Simulation start date'),
            value=date.fromisoformat(saved.start_date or position.quote_date or date.today().isoformat()), key=key+'start')
        reference_error = None
        try:
            dated_reference = estr_reference_for_start(directory, reference, start)
        except DataError as exc:
            dated_reference = None
            reference_error = str(exc)
        until_expiry = b.checkbox(tr('End at contract last trading day'), value=saved.until_expiry and bool(position.contract_expiry),
                                 disabled=rolling or not position.contract_expiry, key=key+'expiry')
        a, b, c = st.columns(3)
        minimum = a.number_input(tr('Minimum collateral (€)'), min_value=1., value=saved.capital_min, step=1000., key=key+'min')
        maximum = b.number_input(tr('Maximum collateral (€)'), min_value=1., value=saved.capital_max, step=1000., key=key+'max')
        months = c.number_input(tr('Holding period (months)'), min_value=1, max_value=60, value=saved.months,
                                disabled=rolling or until_expiry, key=key+'months')
        a, b, c = st.columns(3)
        benchmark_source = c.radio(tr('Cash benchmark source'), ['ecb', 'manual'],
            format_func=lambda value: 'ECB €STR' if value == 'ecb' else 'Manual rate',
            index=0 if saved.benchmark_source == 'ecb' else 1, key=key+'benchmark_source', horizontal=True)
        savings = a.number_input(tr('Cash benchmark rate (% per year)'), min_value=-10., max_value=20., value=100*(dated_reference['estr_rate'] if benchmark_source == 'ecb' and dated_reference else saved.savings_rate),
                                  step=.01, format='%.3f', disabled=benchmark_source == 'ecb',
                                  key=key+('savings' if benchmark_source == 'manual' else 'savings_ecb_'+str(dated_reference['estr_reference_date'] if dated_reference else 'missing')))
        benchmark_error = None
        if benchmark_source == 'ecb':
            if dated_reference:
                savings = 100*dated_reference['estr_rate']
                a.caption(format_message('Using {savings:.3f}% · ECB {estr_reference_date}',
                    savings=savings, estr_reference_date=dated_reference['estr_reference_date']))
            else:
                benchmark_error = reference_error or 'No ECB snapshot or saved history on or before the simulation start. Load historical comparison data or select a manual cash benchmark.'
        cash = b.number_input(tr('Futures cash yield (% per year)'), min_value=-10., max_value=20., value=100*saved.cash_rate,
                               step=.01, format='%.3f', key=key+'cash')
        fees = 0.  # Legacy aggregate fees are no longer a separate assumption.
        if reference:
            st.caption(format_message('ECB €STR snapshot: {estr_rate:.3%}, reference date {estr_reference_date}. Select Manual rate '
                'to override the cash benchmark, e.g. a money-market rate net of costs.',
                estr_rate=reference['estr_rate'], estr_reference_date=reference['estr_reference_date']))
            if st.button(tr('Use saved ECB €STR rate')):
                # Apply on the next run before the widget is constructed.
                st.session_state[f'futures_apply_estr_{context}'] = reference['estr_rate']*100
                st.rerun()
        else:
            st.caption(tr('3% is a hypothetical fallback. Load ECB / IBKR reference data above to use published inputs.'))
        st.caption(tr('Both rates use a constant overnight ACT/360 approximation. This is a gross cash benchmark, not a bank offer '
                   'or an investable guarantee. Futures cash yield defaults to 0%; it is not inferred from €STR or IBKR deposit rates.'))
        a, b = st.columns(2)
        volatility = a.number_input(tr('Annual futures volatility (%)'), min_value=0., max_value=100., value=100*saved.volatility, step=1., key=key+'vol')
        with b:
            stress = _margin_stress(saved, key)
        if st.button(tr('Refresh historical volatility proxy')):
            try:
                with st.spinner(tr('Loading adjusted EUR MSCI World ETF history…')):
                    refresh_volatility(directory, start.isoformat())
            except (OSError, ValueError) as exc:
                st.error(str(exc))
            else:
                st.rerun()
        if historical:
            st.caption(format_message('MSCI World ETF proxy · {ticker} · adjusted EUR closes · {start_date} to {end_date} · '
                '{observations} returns · annualised volatility {volatility:.2%}',
                ticker=historical['ticker'], start_date=historical['start_date'], end_date=historical['end_date'],
                observations=historical['observations'], volatility=historical['volatility']),
                help=source_detail(historical.get('price_provenance')))
            applicable = date.fromisoformat(historical['end_date']) <= start
            if st.button(tr('Use historical volatility proxy'), disabled=not applicable):
                st.session_state[f'futures_apply_vol_{context}'] = historical['volatility']*100
                st.rerun()
            calibrated = applicable and math.isclose(volatility/100, historical['volatility'], abs_tol=1e-8)
            st.caption(tr('Using the saved historical volatility proxy.') if calibrated else tr('Volatility is a manual assumption; the saved estimate is not applied.'))
            if not applicable:
                st.warning(tr('The volatility history extends beyond your start date. Refresh it for this date to avoid look-ahead.'))
        else:
            st.warning(tr('Volatility is an uncalibrated assumption. Load a historical proxy or supply your own estimate.'))
        st.caption(tr('Historical ETF volatility is a proxy, not implied FMWN volatility or a forecast. '
                   'Futures financing is embedded in prices; it is not an extra margin-loan interest charge. '
                   'Use the margin multiplier to stress a higher requirement throughout the experiment.'))
        index_return, financing = saved.index_return, saved.financing_rate
        roll_fee, slippage, scale_margin = saved.roll_fee_per_side, saved.roll_slippage_points, saved.scale_margin
        historical_drift = saved.historical_drift
        return_estimate = None
        return_error = None
        st.markdown(tr('**Index growth and financing · both strategies**'))
        return_source = st.radio(tr('Index growth source'), ['Historical MSCI World EUR proxy', 'Manual assumption'], format_func=option_labels(),
            index=0 if saved.historical_drift else 1, key=key+'growth_source', horizontal=True)
        historical_drift = return_source == 'Historical MSCI World EUR proxy'
        if st.button(tr('Refresh historical index returns')):
            try:
                with st.spinner(tr('Loading up to ten years of adjusted EUR MSCI World history…')):
                    refresh_return_history(directory, start.isoformat())
            except (OSError, ValueError) as exc:
                st.error(str(exc))
            else:
                st.rerun()
        try:
            return_estimate = load_return_estimate(directory, start.isoformat())
        except DataError as exc:
            return_error = str(exc)
        if historical_drift and return_estimate:
            index_return = return_estimate['index_return']
            st.caption(format_message('Adjusted EUNL.DE EUR closes · {start_date} to {end_date} · {observations} daily returns · '
                'CAGR {cagr} · fitted GBM drift {index_return}. This estimates index growth. Financing is modelled separately.',
                start_date=return_estimate['start_date'], end_date=return_estimate['end_date'],
                observations=return_estimate['observations'], cagr=return_percent(return_estimate['cagr'] * 100),
                index_return=signed_percent(index_return * 100)), help=source_detail(return_estimate.get('price_provenance')))
        a, b = st.columns(2)
        if historical_drift:
            a.metric(tr('Historical index drift used'), signed_percent(index_return * 100) if return_estimate else 'Load history')
        else:
            index_return = a.number_input(tr('Annual index net-total-return drift (%)'), min_value=-50., max_value=50.,
                value=100*saved.index_return, step=1., key=key+'index_return')/100
        sources = {'ecb': 'ECB €STR + spread', 'manual': 'Manual rate'}
        financing_source = b.radio(tr('Financing source'), list(sources), format_func=sources.get,
            index=list(sources).index(saved.financing_source), key=key+'financing_source', horizontal=True)
        financing_error = None
        financing_label = sources[financing_source]
        spread = saved.financing_spread
        if financing_source == 'ecb':
            spread = st.number_input(tr('Financing spread over €STR (percentage points)'), min_value=-10., max_value=10.,
                value=100*spread, step=.05, format='%.2f', key=key+'financing_spread')/100
            financing_label += " · " + signed_number(100*spread, suffix=" pp")
            if dated_reference:
                try:
                    financing = financing_from_estr(dated_reference['estr_rate'], spread)
                except DataError as exc:
                    financing_error = str(exc)
                financing_label += f" · ECB {dated_reference['estr_reference_date']} ({dated_reference['estr_rate']:.3%})"
            else:
                financing_error = reference_error or 'Load an ECB observation on or before the simulation start (reference or historical comparison data), or select a manual rate.'
            st.caption(tr('Approximation: €STR plus a constant spread, default +0.50 percentage points (50 basis points). '
                       'The spread has only a short recent comparison with FMWN settlements; it is not validated over years. '
                       'Forward simulations hold the starting rate constant. Historical quarters use earlier observed €STR '
                       'on each date plus this same spread. The spread does not increase cash savings or collateral interest.'))
        else:
            financing = st.number_input(tr('Futures financing rate (% per year)'), min_value=-10., max_value=20.,
                value=100*saved.financing_rate, step=.01, key=key+'financing')/100
        if financing_error:
            st.warning(financing_error)
        else:
            st.caption(format_message('Financing used: {financing:.3%} per year · {financing_label}. Shared by both forward '
                'strategies.',
                financing=financing, financing_label=financing_label))
        a, b = st.columns(2)
        roll_fee = a.number_input(tr('Commission per contract per side (€)'), min_value=0.,
            value=saved.roll_fee_per_side, step=1., key=key+'roll_fee')
        slippage = b.number_input(tr('Slippage per contract per side (points)'), min_value=0.,
            value=saved.roll_slippage_points, step=.01, key=key+'slippage')
        scale_margin = _scale_margin(saved, key)
        st.caption(tr('Historical growth uses up to ten years of adjusted EUR ETF prices, with at least three years required. '
                   'GBM drift equals annual log growth plus half annual log variance; historical CAGR is not inserted as drift. '
                   'The proxy includes fund costs and tracking differences. Historical performance is not a return forecast. '
                   'Financing follows the selected dated source or an explicit manual rate. Missing source data is never silently replaced by 3%. '
                   'Each roll closes and reopens the same quantity. Commission and slippage apply on every side, including entry and final exit. '
                   'All strategies use the same per-side costs and margin rule. Zero execution costs are an optimistic assumption. '
                   'Scaled margin holds today’s margin/notional ratio constant; it does not predict future IBKR requirements.'))
    try:
        settings = ComparisonSettings(months, savings/100, cash/100, volatility/100, 0.,
                                      fees, stress, minimum, maximum, saved.levels,
                                      start.isoformat(), until_expiry, comparison_capital=capital,
                                      rolling=rolling, rolling_years=rolling_years, index_return=index_return,
                                      financing_rate=financing, roll_fee_per_side=roll_fee,
                                      roll_slippage_points=slippage, scale_margin=scale_margin, historical_drift=historical_drift,
                                      financing_source=financing_source, benchmark_source=benchmark_source,
                                      financing_spread=spread)
    except DataError as exc:
        st.error(str(exc))
        return None, None
    st.session_state[draft_key] = (revision, settings, (position.quote_date, position.contract_expiry))
    with settings_area:
        if st.session_state.pop(f'futures_shared_saved_{context}', False):
            st.success(tr('Shared futures assumptions saved in the sandbox.'))
        if st.button(tr('Save shared futures assumptions')):
            try:
                save_comparison(directory, settings, revision)
            except (DataError, OSError) as exc:
                st.error(str(exc))
            else:
                st.session_state[f'futures_shared_saved_{context}'] = True
                st.rerun()
    return settings, dict(estimate=return_estimate, error=return_error, financing_error=financing_error,
                          financing_label=financing_label, benchmark_error=benchmark_error, dated_reference=dated_reference)
