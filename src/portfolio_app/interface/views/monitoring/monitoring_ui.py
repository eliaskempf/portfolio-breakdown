"""Indicator exploration, saved rules and their recorded observations."""
from portfolio_app.interface.shared.language import guide_link, format_message, option_labels, tr
from portfolio_app.interface.shared.number_format import signed_percent
from portfolio_app.interface.shared.chart_hover import chart_hover
from dataclasses import replace
from datetime import date
from hashlib import sha256
from uuid import uuid4

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from portfolio_app.interface.shared.display_names import position_names, instrument_name
from portfolio_app.interface.shared.background_ui import refresh_allowed
from portfolio_app.interface.shared.input_cache import cached_input, monitoring_document

from portfolio_app.interface.shared.charts import style_figure
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.market.index_sources import index_etf
from portfolio_app.monitoring.monitoring import Rule, SeriesSpec, evaluate_series, indicator_frame, condition, utc_now
from portfolio_app.monitoring.monitoring_presentation import observation_time, alert_details, comparison_observation, sma_label
from portfolio_app.monitoring.monitoring_service import monitoring_for
from portfolio_app.monitoring.monitoring_store import (retired_rule, rule_from_dict, save_rule, delete_rule, mark_events)


def request_monitoring(*, symbol='', account=''):
    st.session_state.update(main_tabs='Monitoring', monitoring_view='Browse' if symbol else 'Account alerts',
                            monitoring_seed_symbol=symbol, monitoring_seed_account=account, position_edit_dialog=False)


def open_rule(identity):
    st.session_state['monitoring_route'] = identity
    st.session_state['position_edit_dialog'] = False


def apply_monitoring_route():
    if st.session_state.get('main_tabs', 'Monitoring') != 'Monitoring' or st.session_state.get('monitoring_route'):
        st.session_state.pop('monitoring_delete_requested', None)
    identity = st.session_state.pop('monitoring_route', None)
    if identity:
        st.session_state.update(main_tabs='Monitoring', monitoring_view='Tracked rules', monitoring_selected=identity,
                                workspace_notifications=False)


def _value(value, suffix='%'):
    return '—' if value is None else f'{value:,.2f}{suffix}'


def _proxy_label(ticker):
    return format_message('ETF proxy · {ticker}', ticker=ticker)


def _series_description(rule, ticker, *, origin='', provider='', currency=''):
    fields = (_proxy_label(ticker) if ticker else rule.series.convention,
              currency or rule.series.currency, origin or provider)
    return ' · '.join(field for field in fields if field)


def _proxy(evaluation):
    return evaluation.get('inputs', {}).get('proxy_ticker', '')


def describe(rule):
    if rule.kind == 'sma':
        spec = rule.series
        timing = {'daily': 'Daily close', 'monthly': 'Month-end close', 'intraday': 'Intraday observation'}[rule.cadence]
        if rule.comparison_window is not None:
            timing += f' · {rule.comparison_window}-session SMA'
        convention = spec.convention
        if rule.source_mode in {'etf', 'auto'}:
            convention = _proxy_label(index_etf(spec.symbol))
        return (f'{spec.name or spec.symbol} · {spec.currency or "Source currency"} · {convention} · '
                f'{timing} {"at or below" if rule.direction == "below" else "at or above"} {signed_percent(rule.threshold)} '
                f'relative to the {sma_label(rule)} · {"Developing period included" if rule.developing else "Completed periods"}')
    return (f'{"LTV" if rule.kind == "ltv" else "Maintenance headroom"} '
            f'{"at or above" if rule.direction == "above" else "at or below"} {rule.threshold:g}% · {rule.currency} · User-defined limit')


def _plot(rule, series, *, key='monitoring_chart_', show_condition=True, tracked=True):
    # Calculate with all source history before clipping; a display window must
    # never shorten the SMA's warm-up or change a saved rule's live evaluation.
    now = utc_now()
    local_day = pd.Timestamp(now).tz_convert(series.timezone).date()
    frame = cached_input('monitoring_chart_history', (series, rule.period, rule.window, rule.comparison_window, rule.cadence, local_day),
                         lambda: indicator_frame(rule, series, now=now), immutable=True)
    if frame.empty:
        st.info(tr('No completed observations available.'))
        return
    symbol = series.proxy_ticker or rule.series.symbol
    description = _series_description(rule, series.proxy_ticker, currency=series.currency,
                                      origin=series.source.origin if series.source else '')
    if series.proxy_ticker:
        st.caption(description,
                   help=tr('ETF closing prices can differ from the index. The displayed averages use ETF history only.'))
    chart_key = key+sha256((symbol+rule.series.basis).encode()).hexdigest()[:10]+'_'
    toolbar, details = st.columns([4, 1], vertical_alignment='bottom')
    ranges = ['1 year', '3 years', '5 years', '10 years', 'All history', 'Dotcom (1999–2003)', 'GFC (2007–2009)', 'Custom dates']
    selected = toolbar.selectbox(tr('Chart period'), ranges, index=1, key=chart_key+'range',
        help=tr('Changes the chart only. SMA calculations use earlier history for warm-up; saved alerts always evaluate the latest eligible observation.'))
    latest = frame.index[-1]
    start, end = frame.index[0].date(), latest.date()
    if rule.cadence == 'intraday' and series.quote_at:
        end = max(end, pd.Timestamp(series.quote_at).date())
    if selected.endswith(('year', 'years')):
        start = (latest-pd.DateOffset(years=int(selected.split()[0]))).date()
    elif selected == 'Dotcom (1999–2003)':
        start, end = date(1999,1,1), date(2003,12,31)
    elif selected == 'GFC (2007–2009)':
        start, end = date(2007,1,1), date(2009,12,31)
    elif selected == 'Custom dates':
        a,b = st.columns(2)
        start = a.date_input(tr('Start date'), value=start, min_value=date(1900,1,1), max_value=date.today(), key=chart_key+'start')
        end = b.date_input(tr('End date'), value=end, min_value=date(1900,1,1), max_value=date.today(), key=chart_key+'end')
    with details.popover(tr('Data details'), width='stretch'):
        st.write(description)
        st.write(format_message('Available history: {dates} to {series_dates}',
            dates=series.dates[0], series_dates=series.dates[-1]))
        stamp = series.source.retrieved if series.source else series.fetched_at
        st.write(tr('Retrieved')+' '+observation_time(stamp))
        st.write(series.note)
    if start > end:
        st.warning(tr('Start date must be on or before end date.'))
        return
    display = frame.loc[str(start):str(end)]
    if display.empty:
        st.info(format_message('No observations in this period. Available history: {dates} to {series_dates}.',
            dates=series.dates[0], series_dates=series.dates[-1]))
        return
    figure = go.Figure()
    pair = rule.comparison_window is not None
    left_label = f'{rule.comparison_window}-session SMA' if pair else 'Completed close'
    right_label = sma_label(rule) if pair else 'SMA'
    figure.add_scatter(x=display.index, y=display.comparison_sma if pair else display.price,
                       name=left_label, line=dict(color='#5470c6'))
    figure.add_scatter(x=display.index, y=display.sma, name=right_label, line=dict(color='#e6a23c'))
    if show_condition:
        if not pair or rule.threshold != 0:
            figure.add_scatter(x=display.index, y=display.sma*(1+rule.threshold/100), name='Trigger boundary', line=dict(color='#cf4446', dash='dash'))
        warning = rule.threshold + (rule.warning_band if rule.direction == 'below' else -rule.warning_band)
        if rule.warning_band:
            figure.add_scatter(x=display.index, y=display.sma*(1+warning/100), name='Approaching boundary', line=dict(color='#d3ac57', dash='dot'))
    current = evaluate_series(rule, series, now=now, frame=frame)
    if rule.cadence == 'intraday' and series.quote is not None and series.quote_at and start <= pd.Timestamp(series.quote_at).date() <= end:
        figure.add_scatter(x=[series.quote_at], y=[series.quote], name='Latest observation', mode='markers', marker=dict(size=10))
        if current.reference is not None:
            figure.add_scatter(x=[series.quote_at], y=[current.reference], name='Current SMA reference', mode='markers', marker=dict(size=10, symbol='diamond'))
    figure = style_figure(figure)
    figure.update_layout(height=440, yaxis_title=series.currency, legend=dict(orientation='h'), margin=dict(l=12,r=12,t=20,b=30),
                         meta=dict(symbol=symbol, basis=rule.series.basis, start=str(start), end=str(end)))
    with st.container(key='tour_monitoring_chart'):
        st.plotly_chart(chart_hover(figure), width='stretch')
    historical = end < latest.date()
    row = display.iloc[-1]
    value = row.distance if historical else current.value
    reference = row.sma if historical else current.reference
    quality = pd.notna(row.distance) if historical else current.quality == 'valid'
    columns = st.columns(2 + int(pair) + int(show_condition))
    a,b = columns[:2]
    a.metric(tr('Distance from SMA'), signed_percent(value) if quality else '—', help=tr('At the final close in the selected historical period, or the latest eligible observation for a current chart.'))
    if pair:
        compared = row.comparison_sma if historical else current.inputs.get('comparison_sma')
        b.metric(left_label, _value(compared, ' '+series.currency) if quality else '—')
    reference_column = columns[2] if pair else b
    reference_column.metric(right_label, _value(reference, ' '+series.currency) if quality else '—')
    if show_condition:
        if historical:
            label, help_text = 'Historical condition', 'The final close in this chart period is shown for reference. Viewing it does not create alerts.'
        elif not tracked:
            label, help_text = 'Preview condition', 'This preview does not create alerts. Monitoring uses the saved rule.'
        elif not rule.enabled:
            label, help_text = 'Paused rule condition', 'This chart shows the latest eligible observation. Resume the rule to check for alerts.'
        else:
            label = 'Rule status'
            side = 'above' if rule.direction == 'below' else 'below'
            help_text = (f'After an alert, a valid check with the distance from SMA strictly {side} '
                         f'{signed_percent(warning)} returns the rule to Normal and rearms it. '
                         'Acknowledging silences the alert. Stale or unavailable data leaves the episode open.')
        columns[-1].metric(label, condition(float(value), rule).title() if quality else 'Unavailable', help=help_text)
    if historical:
        st.caption('Historical close · '+observation_time(display.index[-1].date().isoformat()))
    elif current.quality != 'valid':
        st.info(current.note)
    if display.distance.isna().any():
        st.caption(tr('SMA unavailable where the source has insufficient earlier observations.'))


def _freshness(key, minutes, *, label='Maximum data age'):
    units = {'Minutes':1, 'Hours':60, 'Days':1440}
    initial_unit = 'Days' if minutes % 1440 == 0 else 'Hours' if minutes % 60 == 0 else 'Minutes'
    a,b = st.columns([2,1])
    unit = b.selectbox(tr('Age unit'), list(units), index=list(units).index(initial_unit), key=key+'unit')
    value = a.number_input(label, min_value=1, value=max(1,minutes//units[unit]), step=1, key=key+'amount_'+unit,
        help=tr('Older observations withhold new signals and all-clears. Intraday observations may become stale overnight. This does not change the five-minute checking interval.'))
    return int(value)*units[unit]


def _delivery(key, existing=None):
    options = ['dialog', 'banner', 'center']
    return st.selectbox(tr('Alert presentation'), options, index=options.index(existing.delivery) if existing else 0,
        format_func=lambda x: {'dialog':'Pop-up + Monitoring banner', 'banner':'Banner only', 'center':'Notification center only'}[x], key=key+'delivery', help=tr('Popups can appear on any tab. Banners and check status appear in Monitoring; all alerts are also recorded in Notifications.'))


def _rule_controls(key, existing=None):
    columns = st.columns([1, 1, 1])
    direction = columns[0].selectbox(tr('Trigger direction'), ['below','above'], index=1 if existing and existing.direction == 'above' else 0, format_func=lambda x: 'At or '+x, key=key+'direction')
    a,b = columns[1:]
    threshold = a.number_input(tr('Distance from SMA trigger (%)'), value=float(existing.threshold) if existing else None, step=.5, key=key+'threshold', placeholder=tr('Enter a threshold to create a rule'), help=tr('Leave empty to explore prices and SMA without rule bands. Negative values are below the SMA. Equality triggers the alert.'))
    example = ('approaching begins at -1% as the distance falls' if direction == 'below'
               else 'approaching begins at -3% as the distance rises')
    warning = b.number_input(tr('Approaching band (percentage points)'), min_value=0., value=float(existing.warning_band) if existing else 1., step=.5, key=key+'warning', disabled=threshold is None,
        help=format_message('For a -2% trigger and a 1 percentage point band, {example}. Use 0 for a trigger without an '
            'approaching warning.',
            example=example))
    return direction, threshold, warning


def _update_suggested_name(name_key, suggestion_key, suggestion):
    previous = st.session_state.get(suggestion_key)
    if name_key not in st.session_state or st.session_state[name_key] == previous:
        st.session_state[name_key] = suggestion
    st.session_state[suggestion_key] = suggestion


def browse_draft_key():
    # A new draft needs new widget identities on both the server and the browser.
    if 'monitoring_browse_id' not in st.session_state:
        st.session_state['monitoring_browse_id'] = uuid4().hex
    return 'monitoring_browse_' + st.session_state['monitoring_browse_id'] + '_'


def _clear_browse_draft():
    for key in list(st.session_state):
        if key.startswith('monitoring_browse_'):
            del st.session_state[key]


def _rule_edit_key(prefix, rule):
    instance = st.session_state.get('monitoring_rule_edit_instance', '')
    return f'{prefix}{rule.id}_{rule.revision}_{instance}_'


def _browse(directory, holdings, *, demo=False, existing=None):
    from portfolio_app.monitoring.monitoring_catalog import BENCHMARKS, KNOWN_REFERENCES, portfolio_instruments
    key = _rule_edit_key('monitoring_edit_', existing) if existing else browse_draft_key()
    if existing:
        symbol, name = existing.series.symbol, existing.series.name
        st.markdown(format_message('**Edit {name}**', name=existing.name))
    else:
        holdings_choices = portfolio_instruments(holdings)
        seed = st.session_state.pop('monitoring_seed_symbol', '')
        stale_holding = (st.session_state.get(key+'source') == 'Portfolio assets' and key+'holding' in st.session_state
                         and st.session_state[key+'holding'] not in holdings_choices)
        if seed or stale_holding:
            _clear_browse_draft()
            key = browse_draft_key()
        if seed:
            st.session_state[key+'source'] = 'Portfolio assets' if seed in holdings_choices else 'Index ETFs' if seed in BENCHMARKS else 'Provider ticker'
            if seed in holdings_choices:
                st.session_state[key+'holding'] = seed
            elif seed in BENCHMARKS:
                st.session_state[key+'index'] = seed.split(':')[1]
                st.session_state[key+'index_currency'] = BENCHMARKS[seed].currency
            else:
                st.session_state[key+'symbol'] = seed
        elif stale_holding:
            # A sold or removed asset's condition must not silently target another holding.
            st.session_state[key+'source'] = 'Portfolio assets'
            st.info(tr('The selected asset is no longer held. Choose an instrument for a new rule.'))
        source = st.segmented_control(tr('Instrument source'), ['Index ETFs','Portfolio assets','Provider ticker'], format_func=option_labels(),
            default=None if key+'source' in st.session_state else 'Index ETFs', required=True, key=key+'source',
            help=tr('Index ETFs use exchange prices of funds tracking broad equity benchmarks. Choose a portfolio asset or enter another ticker to monitor it directly.')) or 'Index ETFs'
        if source == 'Index ETFs':
            from portfolio_app.market.index_sources import INDEX_NAMES
            a,b = st.columns([3,1])
            code = a.selectbox(tr('Market index'), list(INDEX_NAMES), format_func=INDEX_NAMES.get, key=key+'index')
            currency = b.selectbox(tr('ETF currency'), ['EUR','USD','GBP'], format_func=option_labels(), key=key+'index_currency',
                help=tr('Trading currency of the ETF. Portfolio currency does not affect this rule.'))
            symbol = f'MSCI:{code}:NETR:{currency}'
            name = INDEX_NAMES[code]
        elif source == 'Portfolio assets':
            if not holdings_choices:
                st.info(tr('No currently held assets have a market ticker. Choose a market index or enter a provider ticker.'))
                return
            display = {row.ticker: instrument_name(row) for row in holdings.itertuples()
                       if getattr(row, 'ticker', '') in holdings_choices}
            symbol = st.selectbox(tr('Portfolio asset'), list(holdings_choices), format_func=lambda x: display[x]+' · '+x, key=key+'holding')
            name = holdings_choices[symbol]
        else:
            symbol = st.text_input(tr('Provider ticker'), placeholder=tr('e.g. SPY, BTC-EUR or an exchange-specific ETF ticker'), key=key+'symbol',
                help=tr('Use the exact Yahoo Finance symbol, including its exchange or quote-currency suffix.')).strip().upper()
            name = symbol
            if not symbol:
                return
    reference = KNOWN_REFERENCES.get(symbol)
    basis_options = ['close'] if reference else ['close', 'adjusted']
    ticker = index_etf(symbol)
    confirmed = True
    if ticker:
        if existing and existing.retired_index:
            confirmed = st.checkbox(format_message('Use {ticker} for this rule', ticker=ticker),
                key=key+'use_etf', help=tr('Preview only until saved. ETF alerts can differ from index alerts.'))
        comparison_column, preset_column, cadence_column = st.columns(3)
    else:
        comparison_column, basis_column, preset_column, cadence_column = st.columns(4)
    mode = comparison_column.selectbox(tr('Comparison'), ['Price vs. SMA', 'SMA vs. SMA'], format_func=option_labels(),
        index=int(bool(existing and existing.comparison_window is not None)), key=key+'comparison')
    pair = mode == 'SMA vs. SMA'
    source_mode = 'etf' if ticker else 'direct'
    if ticker:
        basis = 'close'
    else:
        basis = basis_column.selectbox(tr('Price basis'), basis_options, index=basis_options.index(existing.series.basis) if existing else 0,
                             format_func=lambda x: 'Published index levels' if reference else 'Closing prices (split adjusted)' if x == 'close' else 'Dividend-adjusted history', key=key+'basis_'+('index' if reference else 'market'), help=tr('Indices use their published return convention. Closing prices include provider split adjustments; dividend-adjusted history is a separate choice.'))
    # A user-selected instrument or ETF does not pin the data delivery.
    provider = existing.series.source if existing else ''
    spec = SeriesSpec(symbol, reference.name if reference else name,
        reference.currency if reference else existing.series.currency if existing else '', basis,
        provider, reference.convention if reference else 'Dividend adjusted' if basis == 'adjusted' else 'Closing price')
    comparison_window = None
    if pair:
        comparison_window = preset_column.number_input(tr('Comparison SMA (sessions)'), 2, 1000,
            value=existing.comparison_window if existing and existing.comparison_window else 5, key=key+'comparison_window')
        window = cadence_column.number_input(tr('Reference SMA (sessions)'), 2, 1000,
            value=existing.window if existing and existing.period == 'sessions' else 200, key=key+'reference_window')
        period, cadence = 'sessions', 'daily'
    else:
        preset = preset_column.selectbox(tr('SMA preset'), ['200 sessions', '10 months', 'Custom'], format_func=option_labels(), index=2 if existing else 0, key=key+'preset')
        if preset == 'Custom':
            a,b = st.columns(2)
            period_options = ['sessions','months']
            period = a.selectbox(tr('SMA periods'), period_options,
                index=period_options.index(existing.period) if existing else 0, key=key+'period_Custom')
            window = int(b.number_input(tr('SMA window'), min_value=2, max_value=1000,
                value=existing.window if existing else 200, step=1, key=key+'window_Custom'))
        else:
            period, window = ('months',10) if preset == '10 months' else ('sessions',200)
        cadences = ['daily', 'monthly'] + ([] if symbol.startswith('MSCI:') else ['intraday'])
        cadence = cadence_column.selectbox(tr('Evaluate on'), cadences, index=cadences.index(existing.cadence) if existing else 0,
            format_func=lambda x: {'daily':'Completed daily close', 'monthly':'Completed month-end close', 'intraday':'Latest intraday observation'}[x], key=key+'cadence_'+('msci' if symbol.startswith('MSCI:') else 'market'), help=tr('Daily and month-end decisions use completed closes. Index ETFs use completed closes only.'))
    with st.container(key='tour_monitoring_condition'):
        direction, threshold, warning = _rule_controls(key, existing)
    if not existing:
        st.caption(tr('Untracked preview'), help=tr('Browsing and entering a condition do not enable alerts. Enter a threshold and choose Track rule to start monitoring.'))
    age_default = existing.max_age_minutes if existing else 30 if cadence == 'intraday' else 10080
    timing, refresh_slot, _ = st.columns([2,1.8,4.5])
    with timing.popover(tr('Timing & data freshness'), icon=':material/schedule:'):
        developing = st.checkbox(tr('Include developing period'), value=bool(existing and existing.developing), key=key+'developing', disabled=cadence != 'intraday',
            help=tr('Intraday only: use the latest observation plus N−1 completed periods. Otherwise the reference uses completed periods only. Months finalize when the next calendar month begins.')) and cadence == 'intraday'
        age = _freshness(key+'age_'+cadence+'_', age_default)
    service = monitoring_for(directory, demo=demo)
    refresh = refresh_slot.button(tr('Refresh market data'), key=key+'refresh',
        help=tr('Refresh the selected instrument’s prices and history. This does not check saved rules.'))
    series = service.browse(spec, refresh=refresh, mode=source_mode)
    default_name = existing.name if existing else f'{spec.name or symbol} SMA {window}'
    if pair and not existing:
        default_name = f'{spec.name or symbol} SMA {comparison_window} vs. {window}'
    rule = Rule(existing.id if existing else uuid4().hex, default_name, comparison_window=comparison_window,
        series=spec, window=window, period=period, cadence=cadence, developing=developing, source_mode=source_mode,
        # The calculation definition needs a finite threshold. This placeholder
        # is never shown as a condition or saved while the draft is incomplete.
        direction=direction, threshold=threshold if threshold is not None else 0., warning_band=warning, max_age_minutes=age)
    if series and series.dates:
        spec = replace(spec, currency=series.currency) if not spec.currency else spec
        rule = replace(rule, series=spec)
    with st.container(key='tour_monitoring_save'):
        name_slot, delivery_slot, action_slot = st.columns([3, 2, 2], vertical_alignment='bottom')
        name_key = key+'name_'+sha256((symbol+mode).encode()).hexdigest()[:10]
        _update_suggested_name(name_key, key+'suggested_name', default_name)
        name_input = name_slot.text_input(tr('Rule name'), key=name_key)
        with delivery_slot:
            delivery = _delivery(key, existing)
        actions = action_slot.container(horizontal=True)
        if actions.button(tr('Save changes') if existing else tr('Track rule'), key=key+'save', type='primary',
                            disabled=not confirmed or threshold is None or not name_input.strip() or not series or not series.dates,
                            help=tr('Enter a trigger threshold and name, and load market history before saving.')):
            saved = replace(rule, name=name_input, delivery=delivery, revision=existing.revision+1 if existing else 1,
                            enabled=existing.enabled if existing else True, created_at=utc_now().isoformat())
            save_rule(directory, saved, expected_rule_revision=existing.revision if existing else None)
            if not existing:
                _clear_browse_draft()
            st.session_state.pop('monitoring_editing', None)
            open_rule(saved.id)
            service.schedule(rules_changed=True)
            st.rerun()
        if existing:
            _cancel_rule_edit(actions)
    if series and series.dates:
        _plot(rule, series, key=key+'chart_', show_condition=threshold is not None, tracked=False)
    else:
        if series and series.proxy_ticker:
            st.caption(_proxy_label(series.proxy_ticker))
        st.info(series.note if series else tr('Loading indicator history…'))


def _cancel_rule_edit(actions):
    actions.button(tr('Cancel editing'), key='monitoring_cancel_edit',
                   on_click=st.session_state.pop, args=('monitoring_editing', None))


def _account_editor(directory, holdings, journal, *, demo=False, existing=None):
    from portfolio_app.ledger.account_journal import replay
    if not journal or not journal.accounts:
        from portfolio_app.interface.views.derivatives.accounts_ui import _key as account_key
        key = account_key(directory)
        st.caption(tr('An account is required for an account alert.'))
        st.button(tr('Create account'), key='monitoring_create_first_account', on_click=st.session_state.update,
                  kwargs={'main_tabs': 'Positions', 'positions_workflow_request': 'Accounts & futures',
                          key+'view': 'Cash & financing', key+'cash_action': 'Create account'})
        if existing:
            _cancel_rule_edit(st)
        return
    key = _rule_edit_key('monitoring_account_', existing) if existing else 'monitoring_account_'
    names = {a.id:a.name for a in journal.accounts}
    seed = st.session_state.pop('monitoring_seed_account', '')
    if seed in names:
        st.session_state[key+'account'] = seed
    account = st.selectbox(tr('Monitored account'), list(names), index=list(names).index(existing.account_id) if existing and existing.account_id in names else 0, format_func=names.get, key=key+'account')
    kind = st.selectbox(tr('Account metric'), ['ltv','coverage'], index=int(bool(existing and existing.kind == 'coverage')),
                        format_func=lambda x: 'Loan-to-value (LTV)' if x == 'ltv' else 'Maintenance headroom', key=key+'kind',
                        help=tr('LTV uses recorded loans and negative cash against selected gross backing assets. Maintenance headroom uses pledged collateral after haircuts: (collateral − requirement) / requirement × 100%.'))
    currency = st.selectbox(tr('Rule currency'), ['EUR','USD','GBP'], format_func=option_labels(), index=['EUR','USD','GBP'].index(existing.currency) if existing else 0, key=key+'currency')
    backing, cash = (), ()
    if kind == 'ltv':
        linked = {l.position_id for l in journal.holding_links if l.account_id == account}
        cash_ids = {l.position_id for l in journal.cash_links}
        labels = position_names(holdings.loc[holdings.position_id.isin(linked-cash_ids) & holdings.instrument_type.ne('cash')])
        if not labels:
            st.caption(tr('Link securities to this account under Accounts & futures → Collateral to make them available here.'))
        backing = tuple(st.multiselect(tr('Backing securities'), list(labels), default=[x for x in existing.backing if x in labels] if existing else [], format_func=labels.get, key=key+account+'backing'))
        units = sorted({unit for owner,unit in replay(journal).cash if owner == account})
        cash = tuple(st.multiselect(tr('Backing cash balances'), units, default=[x for x in existing.cash if x in units] if existing else [], key=key+account+'cash'))
        threshold_text = st.text_input(tr('Maximum LTV (%)'), value=str(existing.threshold) if existing else '', key=key+'ltv_limit',
            help=tr('Your own upper limit, not an inferred liquidation threshold. Debt includes loans and negative cash; backing includes selected assets and positive cash without haircuts. Pending transfers and futures notional are excluded.'))
        warning_text = st.text_input(tr('Warning LTV (%)'), value=str(existing.threshold-existing.warning_band) if existing else '', key=key+'ltv_warning')
    else:
        threshold_text = st.text_input(tr('Trigger at headroom (%)'), value=str(existing.threshold) if existing else '', key=key+'coverage_limit',
            help=tr('Your own lower limit based on entered requirements. These alerts do not model a broker’s liquidation rules.'))
        warning_text = st.text_input(tr('Warn at headroom (%)'), value=str(existing.threshold+existing.warning_band) if existing else '', key=key+'coverage_warning')
    metric_name = 'LTV' if kind == 'ltv' else 'maintenance headroom'
    _update_suggested_name(key+'name', key+'suggested_name', existing.name if existing else f'{names[account]} {metric_name}')
    name = st.text_input(tr('Account rule name'), key=key+'name')
    delivery = _delivery(key, existing)
    with st.popover(tr('Data freshness'), icon=':material/schedule:'):
        age = _freshness(key+'age_', existing.max_age_minutes if existing else 10080, label='Maximum valuation / FX age')
    fields = ((name, 'rule name'), (threshold_text, 'trigger percentage'), (warning_text, 'warning percentage'))
    missing = [label for value, label in fields if not value.strip()]
    if missing:
        st.caption('Required to save: ' + ', '.join(missing) + '.')
    actions = st.container(horizontal=True)
    save = actions.button(tr('Save account rule'), type='primary', key=key+'save')
    if existing:
        _cancel_rule_edit(actions)
    if save:
        if missing:
            st.error(tr('Complete the required fields above.'))
            return
        try:
            threshold, warning = float(threshold_text), float(warning_text)
        except ValueError as exc:
            raise DataError('Enter both trigger and warning percentages.') from exc
        rule = Rule(existing.id if existing else uuid4().hex, name, kind=kind, revision=existing.revision+1 if existing else 1,
            account_id=account, currency=currency, backing=backing, cash=cash, direction='above' if kind == 'ltv' else 'below',
            threshold=threshold, warning_band=threshold-warning if kind == 'ltv' else warning-threshold,
            delivery=delivery, created_at=utc_now().isoformat(), max_age_minutes=age, enabled=existing.enabled if existing else True)
        save_rule(directory, rule, expected_rule_revision=existing.revision if existing else None)
        st.session_state.pop('monitoring_editing', None)
        open_rule(rule.id)
        monitoring_for(directory, demo=demo).schedule(rules_changed=True)
        st.rerun()


def _account_inputs(rule, values, holdings, journal):
    names = position_names(holdings)
    inputs = values.get('inputs', {})
    def asset_name(identity):
        return names.get(identity, identity.replace('cash:', 'Cash · '))
    if rule.kind == 'ltv':
        a,b = st.columns(2)
        a.metric(tr('Recorded debt'), _value(inputs.get('debt'), ' '+rule.currency))
        b.metric(tr('Selected backing value'), _value(inputs.get('asset_value'), ' '+rule.currency))
        entries = [{'Obligation':identity.replace('negative-cash:', 'Negative cash · ').replace('loan:', 'Loan · '),
                    'Value ('+rule.currency+')':amount} for identity,amount in inputs.get('obligations', {}).items()]
        if entries:
            st.dataframe(pd.DataFrame(entries), hide_index=True, width='stretch')
        assets = [{'Backing asset':asset_name(identity), 'Value ('+rule.currency+')':amount}
                  for identity,amount in inputs.get('backing', {}).items()]
        if assets:
            st.dataframe(pd.DataFrame(assets), hide_index=True, width='stretch')
        if inputs.get('debt_entries'):
            with st.expander(tr('Recorded balance and debt dates')):
                st.dataframe(pd.DataFrame([{'Date':e['date'], 'Entry':e['action'].replace('_',' ').title()}
                    for e in inputs['debt_entries']]), hide_index=True, width='stretch')
    else:
        a,b,c = st.columns(3)
        a.metric(tr('Eligible collateral'), _value(inputs.get('collateral'), ' '+rule.currency))
        b.metric(tr('Maintenance requirement'), _value(inputs.get('maintenance'), ' '+rule.currency))
        c.metric(tr('Headroom'), _value(inputs.get('headroom'), ' '+rule.currency))
        assets = [{'Backing asset':asset_name(row['asset']), 'Reserved units / cash':row['reserved'],
                   'Haircut (%)':row['haircut_pct'], 'Eligible value ('+rule.currency+')':row['eligible_value'],
                   'Note':row['issue']} for row in inputs.get('backing', [])]
        if assets:
            st.dataframe(pd.DataFrame(assets), hide_index=True, width='stretch')
        if inputs.get('requirements'):
            st.dataframe(pd.DataFrame([{'Requirement date':r['date'], 'Source':r['source']}
                for r in inputs['requirements']]), hide_index=True, width='stretch')


def _tracked(directory, holdings, journal, doc, *, demo=False):
    rules = {r['id']:rule_from_dict(r) for r in doc['rules']}
    if not rules:
        st.info(tr('No tracked rules yet. Browse an indicator or create an account alert.'))
        return
    records = []
    for rule in rules.values():
        state = doc['states'].get(rule.id, {})
        latest = state.get('latest', {}) if state.get('quality') == 'not_applicable' else state.get('last_valid', {})
        value = latest.get('value')
        status = tr('Source retired') if rule.retired_index else 'Paused' if not rule.enabled else state.get('condition', 'Waiting').title()
        label = rule.name + (' · ' + _proxy_label(_proxy(latest)) if _proxy(latest) else '')
        records.append({'Rule': label, 'Status': status,
            'Data': '—' if rule.retired_index else state.get('quality','Waiting'), 'Value (%)': value, 'Trigger (%)': rule.threshold,
            'Distance to trigger (pp)': abs(value-rule.threshold) if value is not None else None,
            'Observed': latest.get('observed_at','—')})
    with st.container(key='tour_monitoring_tracked'):
        frame = pd.DataFrame(records)
        change_rows = [i for i, rule in enumerate(rules.values()) if rule.kind == 'sma']
        styled = frame.style.format({name: signed_percent for name in ('Value (%)', 'Trigger (%)')},
            subset=pd.IndexSlice[change_rows, ['Value (%)', 'Trigger (%)']])
        st.dataframe(styled, hide_index=True, width='stretch')
    if st.session_state.get('monitoring_selected') not in rules:
        st.session_state['monitoring_selected'] = next(iter(rules))
    identity = st.selectbox(tr('Rule details'), list(rules), format_func=lambda x:rules[x].name, key='monitoring_selected',
        disabled=st.session_state.get('monitoring_editing') == st.session_state['monitoring_selected'])
    rule = rules[identity]
    if st.session_state.get('monitoring_delete_requested') != identity:
        st.session_state.pop('monitoring_delete_requested', None)
    st.caption(describe(rule))
    if rule.retired_index:
        st.warning(tr('Direct index updates have ended. Alerts are paused. Edit the rule to use an ETF.'))
    if st.session_state.get('monitoring_editing') == identity:
        if rule.kind == 'sma':
            _browse(directory, holdings, demo=demo, existing=rule)
        else:
            _account_editor(directory, holdings, journal, demo=demo, existing=rule)
        return
    a,b,c = st.columns(3)
    if a.button(tr('Resume rule') if not rule.enabled else tr('Pause rule'), key='monitoring_pause', disabled=rule.retired_index):
        st.session_state.pop('monitoring_delete_requested', None)
        save_rule(directory, replace(rule, revision=rule.revision+1, enabled=not rule.enabled, created_at=utc_now().isoformat()), expected_rule_revision=rule.revision)
        monitoring_for(directory, demo=demo).schedule(rules_changed=True)
        st.rerun()
    def edit_rule():
        st.session_state.pop('monitoring_delete_requested', None)
        st.session_state['monitoring_editing'] = identity
        st.session_state['monitoring_rule_edit_instance'] = uuid4().hex
    b.button(tr('Edit rule'), key='monitoring_edit', on_click=edit_rule)
    if c.button(tr('Delete rule'), key='monitoring_delete'):
        st.session_state.pop('monitoring_editing', None)
        st.session_state['monitoring_delete_requested'] = identity
    if st.session_state.get('monitoring_delete_requested') == identity:
        st.warning(tr('Delete this saved rule? Recorded observations and alerts will remain in History.'))
        with st.container(horizontal=True):
            st.button(tr('Cancel deletion'), key='monitoring_delete_cancel',
                      on_click=st.session_state.pop, args=('monitoring_delete_requested', None))
            confirm = st.button(tr('Confirm deletion'), key='monitoring_delete_confirm')
        if confirm:
            delete_rule(directory, identity, rule.revision)
            st.session_state.pop('monitoring_delete_requested', None)
            st.rerun()
    state = doc['states'].get(identity, {})
    latest = state.get('latest', {})
    if rule.retired_index:
        _history(doc, identity)
        return
    if latest.get('quality') != 'valid' and latest.get('note'):
        st.warning(latest['note'])
    if rule.kind == 'sma':
        series = monitoring_for(directory,demo=demo).browse(
            rule.series, mode=rule.source_mode)
        if series and series.dates:
            _plot(rule, series, key='monitoring_chart_'+rule.id+'_')
    else:
        valid = state.get('latest', {}) if state.get('quality') == 'not_applicable' else state.get('last_valid', {})
        st.metric(tr('LTV') if rule.kind == 'ltv' else tr('Maintenance headroom'), _value(valid.get('value')))
        if valid.get('note'):
            st.caption(valid['note'])
        _account_inputs(rule, valid, holdings, journal)
    _history(doc, identity)


def _history(doc, identity=None):
    st.markdown(tr('**Recorded observations**'))
    observations = [x for x in doc['observations'] if identity is None or x['rule_id'] == identity]
    st.caption(tr('Recorded from rule creation onward. Gaps are not continuous monitoring. Recovered daily/monthly closes are labeled; intraday and account observations are never backfilled.'))
    if observations:
        rows = [{'Rule': doc['definitions'].get(f"{x['rule_id']}:{x['revision']}",{}).get('name',x['rule_id']),
                 'Revision':x['revision'], 'Observed':x['evaluation']['observed_at'], 'Recorded':x['recorded_at'],
                 'Value (%)':x['evaluation']['value'], 'Condition':x['evaluation']['condition'],
                 'Data':x['evaluation']['quality'], 'Recovered':x['recovered'], 'Note':x['evaluation']['note']} for x in observations]
        frame = pd.DataFrame(rows[-1000:][::-1])
        shown = observations[-1000:][::-1]
        change_rows = [i for i, item in enumerate(shown) if doc['definitions'].get(f"{item['rule_id']}:{item['revision']}", {}).get('kind') == 'sma']
        st.dataframe(frame.style.format({'Value (%)': signed_percent}, subset=pd.IndexSlice[change_rows, ['Value (%)']]), hide_index=True, width='stretch')
        if identity:
            valid = [x for x in observations if x['evaluation']['quality'] == 'valid' and x['evaluation']['value'] is not None]
            if valid:
                chart = go.Figure(go.Scatter(x=[x['recorded_at'] for x in valid], y=[x['evaluation']['value'] for x in valid], mode='markers', name='Observed metric (%)'))
                definition = doc['definitions'].get(f"{valid[-1]['rule_id']}:{valid[-1]['revision']}", {})
                if definition.get('kind') == 'sma':
                    chart.update_traces(text=[signed_percent(x['evaluation']['value']) for x in valid],
                        hovertemplate='%{x}<br>Distance from SMA: %{text}<extra></extra>')
                st.plotly_chart(chart_hover(style_figure(chart)), width='stretch')
    else:
        st.info(tr('No observations recorded yet.'))
    st.markdown(tr('**Alert history**'))
    events = [x for x in doc['events'] if identity is None or x['rule_id'] == identity]
    if events:
        st.dataframe(pd.DataFrame([dict({k:e.get(k) for k in ('name','condition','observed_at','recorded_at','acknowledged','resolved','recovered')},
                                        proxy=_proxy(e['evaluation'])) for e in events[::-1]]), hide_index=True, width='stretch')
    else:
        st.caption(tr('No alert episodes yet.'))


def render_monitoring(directory, holdings, journal, *, demo=False):
    apply_monitoring_route()
    view = st.segmented_control(tr('Monitoring view'), ['Browse','Tracked rules','Account alerts','History'], format_func=option_labels(),
                                default='Browse', required=True, key='monitoring_view') or 'Browse'
    guide_link('Monitoring and alerts', 'monitoring/')
    if view != 'Tracked rules':
        st.session_state.pop('monitoring_delete_requested', None)
    try:
        doc = monitoring_document(directory)
        if view == 'Tracked rules' and doc['rules']:
            service = monitoring_for(directory, demo=demo)
            status, check = st.columns([4,1.5], vertical_alignment='center')
            status.caption('Last rule check · '+observation_time(service.last_success),
                help=tr('Last completed evaluation pass over all enabled saved rules. Individual results may be stale or unavailable; see the Data column below. Checks run every five minutes while the app is open, on any tab.'))
            enabled = any(rule['enabled'] for rule in doc['rules'])
            if check.button(tr('Check all rules now'), key='monitoring_refresh', width='stretch', disabled=not enabled,
                            help=tr('Check every enabled rule.') if enabled else tr('Resume a rule to check it.')):
                service.schedule(refresh=True)
            if service.error:
                st.warning(service.error)
        _monitoring_banners(doc)
        if view == 'Browse':
            _browse(directory, holdings, demo=demo)
        elif view == 'Tracked rules':
            _tracked(directory, holdings, journal, doc, demo=demo)
        elif view == 'Account alerts':
            _account_editor(directory, holdings, journal, demo=demo)
        else:
            _history(doc)
    except (DataError, OSError) as exc:
        st.error(str(exc))


def watch_monitoring(directory, *, demo=False, evaluate_rules=True, visible=True, starting_revision=None):
    """Watch requested charts, and evaluate saved rules outside the guided tour."""
    if not visible and not evaluate_rules:
        return
    service = monitoring_for(directory, demo=demo)
    directory = service.directory
    try:
        doc = monitoring_document(directory)
    except DataError:
        return  # The Monitoring view reports the corrupt document.
    enabled = evaluate_rules and any(r['enabled'] for r in doc['rules'])
    from portfolio_app.market.market_data import coordinator
    from portfolio_app.interface.shared.background_ui import status_fragment
    revision = starting_revision
    if revision is None:
        revision, _ = coordinator.channel_state(directory, 'monitoring')
    @status_fragment(run_every=60 if enabled else None)
    def heartbeat(poll):
        nonlocal revision
        if enabled:
            service.schedule()
        current, pending = coordinator.channel_state(directory, 'monitoring')
        if current != revision and refresh_allowed():
            # Background rule evaluations need a page update on other views
            # only when their visible notifications have changed.
            if visible or monitoring_document(directory)['events'] != doc['events']:
                st.rerun()
            revision = current
        if pending:
            poll(.5)
    heartbeat()


def _monitoring_banners(doc):
    for raw in doc['rules']:
        if not raw['enabled'] or raw['delivery'] == 'center' or retired_rule(raw):
            continue
        state = doc['states'].get(raw['id'], {})
        if state.get('condition') in {'approaching', 'triggered'}:
            if not any(e['rule_id'] == raw['id'] and e['revision'] == raw['revision'] and
                       e['condition'] == state['condition'] and not e['acknowledged'] and not e['resolved'] for e in doc['events']):
                continue
            status = state['condition']
            latest = state.get('last_valid', {})
            message = f"{raw['name']} · {status.title()} · {signed_percent(latest.get('value')) if raw['kind'] == 'sma' else _value(latest.get('value'))} · observed {latest.get('observed_at','—')}"
            if raw.get('comparison_window') is not None:
                observed = comparison_observation(rule_from_dict(raw), latest)
                message = f"{raw['name']} · {status.title()} · {observed} · observed {latest['observed_at']}"
            if _proxy(latest):
                message += ' · ' + _proxy_label(_proxy(latest))
            if latest.get('value') is None and latest.get('note'):
                message += ' · '+latest['note']
            if state.get('quality') != 'valid':
                message += ' · Current data unavailable; showing last valid condition'
            with st.container(border=True):
                (st.error if status == 'triggered' else st.warning)(message)
                st.button(tr('View rule'), key='monitoring_banner_'+raw['id'], on_click=open_rule, args=(raw['id'],))


def render_alert_dialog(directory):
    # All tabs, including Browse and inline editors, can receive alerts.
    # Streamlit permits only one modal per run; queue behind another modal.
    if st.session_state.get('tour_welcome') or st.session_state.get('position_edit_dialog') or any(
        value for key,value in st.session_state.items() if key.endswith(('_dialog_open','_dialog_requested'))):
        return
    try:
        doc = monitoring_document(directory)
    except DataError:
        return
    rules = {r['id']:r for r in doc['rules'] if r['enabled'] and r['delivery'] == 'dialog' and not retired_rule(r)}
    events = [e for e in doc['events'] if e['rule_id'] in rules and e['revision'] == rules[e['rule_id']]['revision']
              and e['condition'] == 'triggered' and not e['acknowledged'] and not e.get('resolved')
              and doc['states'].get(e['rule_id'],{}).get('quality') == 'valid']
    shown = st.session_state.setdefault('monitoring_presented', [])
    events = [e for e in events if e['id'] not in shown]
    if not events:
        return
    def dismiss():
        shown.extend(e['id'] for e in events if e['id'] not in shown)
    def review(identity):
        dismiss()
        open_rule(identity)
    @st.dialog(tr('Monitoring alert'), width='large', icon=':material/notification_important:', on_dismiss=dismiss)
    def dialog():
        if st.session_state.get('monitoring_route'):
            st.rerun()
        st.html('<style>[role="dialog"]:has(.st-key-monitoring_alert_body) [slot="title"] p {font-size:1.5rem;font-weight:750;}</style>')
        with st.container(key='monitoring_alert_body'):
            for event in events:
                rule = rule_from_dict(rules[event['rule_id']])
                render_alert_event(directory, rule, event, review=review)
    dialog()


def acknowledge_event(directory, event_id):
    """Persist the click before a concurrent polling fragment can interrupt rendering."""
    mark_events(directory, [event_id], acknowledge=True)
    st.rerun()


def render_alert_event(directory, rule, event, *, review=None):
    """Shared alert explanation and acknowledgment for delivery and the isolated tour."""
    condition_text, observed = alert_details(rule, event['evaluation'])
    st.markdown(format_message('Your rule **{name}** has triggered.', name=event['name']))
    if _proxy(event['evaluation']):
        st.caption(_proxy_label(_proxy(event['evaluation'])))
    st.markdown('**Condition:** '+condition_text)
    st.markdown('**Observed:** '+observed)
    st.caption(observation_time(event['observed_at']) + (' · Recovered completed-close event' if event.get('recovered') else ''))
    with st.expander(tr('Observation details')):
        evaluation = event['evaluation']
        if rule.kind == 'sma':
            inputs = evaluation.get('inputs', {})
            st.write(_series_description(rule, _proxy(evaluation), origin=inputs.get('origin'),
                                         provider=inputs.get('provider'), currency=inputs.get('currency')))
            a,b = st.columns(2)
            if rule.comparison_window is None:
                a.metric(tr('Observed price'), _value(evaluation.get('price'), ' '+rule.series.currency))
            else:
                a.metric(format_message('{comparison_window}-session SMA', comparison_window=rule.comparison_window), _value(evaluation['inputs']['comparison_sma'], ' '+rule.series.currency))
            b.metric(sma_label(rule), _value(evaluation.get('reference'), ' '+rule.series.currency))
        else:
            st.write('Recorded account inputs · '+rule.currency)
        if evaluation.get('note'):
            st.write(evaluation['note'])
    acknowledge, details = st.columns(2) if review is not None else (st, None)
    if details is not None:
        details.button(tr('View rule'), key='monitoring_dialog_'+event['id'], on_click=review, args=(event['rule_id'],), width='stretch')
    acknowledge.button(tr('Acknowledge alert'), type='primary', key='monitoring_ack_'+event['id'], width='stretch',
                       on_click=acknowledge_event, args=(directory, event['id']),
                       help=tr('Silence this alert episode. The rule remains enabled and rearms after recovery.'))
