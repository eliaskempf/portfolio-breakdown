"""A chart-first historical reconstruction with explicit quarterly roll boundaries."""
from portfolio_app.interface.shared.language import format_message, tr
from portfolio_app.interface.shared.number_format import signed_number
from portfolio_app.interface.shared.chart_hover import chart_hover
from datetime import date

import plotly.graph_objects as go
import streamlit as st
from portfolio_app.interface.shared.money import euros
from portfolio_app.interface.shared.charts import chart_config
from portfolio_app.interface.views.studies.benchmark_notices import publisher_notice, source_detail

from portfolio_app.studies.estr_evidence import disputed_history_day
from portfolio_app.studies.futures_history import HistoricalSettings, historical_projection
from portfolio_app.studies.futures_history_data import ESTR_SOURCE, load_history, refresh_history, unpack_history
from portfolio_app.studies.futures_market import PROXY_URL
from portfolio_app.studies.futures_reference import load_references
from portfolio_app.studies.futures_workspace import load_historical, save_historical
from portfolio_app.portfolio.holdings import DataError


def render_historical(position, directory, context, comparison, settings_area):
    st.subheader(tr('Historical quarters · reconstructed futures versus cash'))
    st.caption(tr('Hold the same number of contracts through 1, 2, 3… successive quarterly maturities. '
               'Quarter count changes the holding period, not simultaneous exposure.'))
    try:
        saved, revision = load_historical(directory)
        history = load_history(directory)
    except DataError as exc:
        st.error(str(exc))
        return
    key = f'futures_input_{context}_history_{revision}_'
    quarters = st.number_input(tr('Quarterly contracts in sequence'), min_value=1, max_value=12, value=saved.quarters, key=key+'quarters')
    with settings_area.container():
        st.subheader(tr('Historical comparison settings'))
        end = st.date_input(tr('Historical end date'), value=date.fromisoformat(saved.end_date or position.quote_date or date.today().isoformat()), key=key+'end')
        st.caption(tr('Starting cash, commissions, slippage, cash yield, financing source and margin treatment come from Shared futures assumptions.'))
        st.markdown(format_message('[EUR MSCI World ETF proxy]({proxy_url}) · [Historical ECB €STR]({estr_source})',
            proxy_url=PROXY_URL, estr_source=ESTR_SOURCE))
        if st.button(tr('Refresh historical comparison data')):
            try:
                with st.spinner(tr('Loading observed equity and cash-rate history…')):
                    refresh_history(directory, position.quote_date or date.today().isoformat())
            except (OSError, ValueError) as exc:
                st.error(str(exc))
            else:
                st.rerun()
        if history:
            price_days = history['price_dates']
            rate_days = history['rate_dates']
            st.caption(f"{history['ticker']} · {tr('Adjusted closes')} · {price_days[0]} – {price_days[-1]}",
                       help=source_detail(history.get('price_provenance')))
            estr = ' · '.join([publisher_notice('EUR'), ESTR_SOURCE, source_detail(history.get('rate_provenance'))])
            st.caption(format_message('ECB €STR · {first} – {last}', first=rate_days[0], last=rate_days[-1]), help=estr)
            st.caption(tr('Snapshot saved')+' · '+history['fetched_at'])
        settings = HistoricalSettings(quarters, end.isoformat())
        if st.button(tr('Save historical comparison')):
            try:
                save_historical(directory, settings, revision)
            except (OSError, ValueError) as exc:
                st.error(str(exc))
            else:
                st.success(tr('Historical comparison settings saved.'))
    if history is None:
        st.info(tr('Load historical comparison data in Settings & data below to draw the past comparison.'))
        return
    try:
        prices, rates = unpack_history(history)
        automatic = 'ecb' in (comparison.benchmark_source, comparison.financing_source)
        disputed = disputed_history_day(history, load_references(directory)) if automatic else None
        curve, legs, result = historical_projection(position, comparison, settings, prices, rates, disputed_day=disputed)
    except DataError as exc:
        st.error(tr(str(exc)))
        return
    st.caption(format_message('{iloc:%d %b %Y} → {curve_date_iloc:%d %b %Y} · {quarters} completed quarterly legs · {abs} '
        'contracts at a time · {description}',
        iloc=curve.date.iloc[0], curve_date_iloc=curve.date.iloc[-1], quarters=quarters, abs=abs(position.contracts), description='Short' if position.contracts < 0 else 'Long'))
    st.info(tr('Observed equity returns; reconstructed FMWN prices using the shared financing source. Actual historical FMWN daily settlements and IBKR margins are unavailable here.'))
    st.caption(tr('Cash benchmark: observed historical €STR.') if comparison.benchmark_source == 'ecb' else f'Cash benchmark: shared manual rate {comparison.savings_rate:.3%}.')
    financing_label = (f'Historical ECB €STR + spread ({signed_number(100*comparison.financing_spread, suffix=' pp')})'
                       if comparison.financing_source == 'ecb' else f'Manual rate {comparison.financing_rate:.3%}')
    st.caption(format_message('Financing source: {financing_label} · Shared commission €{roll_fee_per_side:g}/side · Slippage'
        ' {roll_slippage_points:g} points/side · Cash yield {cash_rate:.2%} · Margin {description}.',
        financing_label=financing_label, roll_fee_per_side=comparison.roll_fee_per_side, roll_slippage_points=comparison.roll_slippage_points, cash_rate=comparison.cash_rate, description='scales with contract value' if comparison.scale_margin else 'fixed in euros'))
    chart = go.Figure()
    chart.add_scatter(x=curve.date, y=curve.futures, mode='lines', name='FMWN reconstruction', line=dict(color='#5470c6'))
    chart.add_scatter(x=curve.date, y=curve.cash, mode='lines', name='Historical €STR cash' if comparison.benchmark_source == 'ecb' else 'Shared cash benchmark', line=dict(color='#1b9e77'))
    chart.add_scatter(x=curve.date, y=curve['index'], mode='lines', name='Index buy-and-hold (ETF proxy)', line=dict(color='#d99127'))
    for row in legs.iloc[:-1].itertuples():
        chart.add_vline(x=row.end.timestamp()*1000, line_dash='dot', line_color='#94a3b8')
    chart.update_layout(height=440, xaxis_title='Date · dotted lines mark rolls', yaxis_title='Value including starting cash (€)',
                        legend=dict(orientation='h', y=1.12), margin=dict(l=10, r=10, t=35, b=10))
    st.plotly_chart(chart_hover(chart), width='stretch', config=chart_config(zoom=True))
    st.caption(tr('Index buy-and-hold invests the same starting cash in the EUR MSCI World ETF proxy at the start of the selected period. '
               'It follows adjusted prices with reinvested distributions and stays invested throughout, without leverage or margin exits. '
               'It is always long and excludes additional trading costs and taxes; fund costs and tracking differences are embedded in the proxy.'))
    a, b, c = st.columns(3)
    a.metric(tr('Reconstructed futures end value'), euros(curve.futures.iloc[-1]) if result['eligible'] else 'Unavailable')
    b.metric(tr('Historical cash end value'), euros(curve.cash.iloc[-1]))
    c.metric(tr('Difference versus cash'), euros(curve.futures.iloc[-1]-curve.cash.iloc[-1]) if result['eligible'] else '—')
    if result['exit_date'] is not None or not result['eligible']:
        st.warning(f"{result['status']}" + (f" on {result['exit_date']:%d %b %Y}; no re-entry or top-ups." if result['exit_date'] is not None else '.'))
    else:
        st.caption(result['status'])
    st.caption(format_message('Past margin checks use the selected current requirements: initial {margin}, maintenance '
        '{maintenance_margin}. This is one historical path, not a breach probability.',
        margin=euros(position.margin * comparison.margin_stress), maintenance_margin=euros(position.maintenance_margin * comparison.margin_stress)))
    st.subheader(tr('Quarterly contract details'))
    details = legs.rename(columns=dict(start='Model entry date', end='Model close / roll date', expiry='Model maturity',
                                       entry_points='Reconstructed entry (points)', exit_points='Reconstructed exit (points)'))
    if comparison.financing_source == 'ecb':
        details['ECB €STR'] = estr
    st.dataframe(details, hide_index=True, width='stretch')
    st.caption(tr('Prices describe the scheduled legs even when the account model exits early.'))
    method = (
        tr('The EUR MSCI World ETF return path is scaled to the saved FMWN settlement. A flat financing curve uses '
                    'the selected shared source: earlier observed €STR plus the shared constant spread, or the explicit manual rate. '
                    'The spread is an assumption, not verified historical funding. This approximates quarterly futures prices; it does not '
                    'recover historical forward curves, basis, spreads or actual fills. The settlement anchor uses information known today.'),
        tr('Rolls close the old maturity and open the next on the last available proxy trading day before the third Friday. '
                    'A difference between old and new contract prices is not booked as profit. Costs apply per side, and each new leg '
                    'must meet initial margin. A maintenance breach closes the position with no subsequent re-entry.'),
        tr('The shared cash benchmark source selects observed €STR (with prior rates on non-publication days) or the shared manual rate. '
                    'Both accrue on ACT/360. '
                    'The futures cash balance earns the separately assumed yield, including after exit. Taxes, debt interest, '
                    'intraday breaches and historical broker margin changes are omitted. This is a reconstructed scenario, not an executable backtest.'),
    )
    st.caption(tr('Reconstruction method') + ' · ' + format_message(
        'Anchor: {reference_price:,.2f} points on {quote_date}; proxy anchor date {anchor_proxy_date}.',
        reference_price=position.reference_price, quote_date=position.quote_date,
        anchor_proxy_date=result['anchor_proxy_date']), help='\n\n'.join(method))
