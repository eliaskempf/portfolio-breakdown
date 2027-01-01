"""Shared native chart, history controls and loading states for position dialogs."""
from portfolio_app.interface.shared.language import format_message, tr
from portfolio_app.interface.shared.quote_sources import describe_source
from portfolio_app.interface.shared.chart_hover import chart_hover, money_history_axes
from bisect import bisect_left
from dataclasses import dataclass, replace

import plotly.graph_objects as go
import streamlit as st

from portfolio_app.interface.shared.background_ui import owner_refresh_after_poll, status_fragment
from portfolio_app.interface.shared.render_sections import render_sections

from portfolio_app.interface.shared.charts import chart_config, style_figure, PALETTE
from portfolio_app.interface.shared.currency_display import reporting_currency
from portfolio_app.market.contracts import FXPair
from portfolio_app.market.history import CACHE_ERROR, HistoryResult, HistoryService, DemoHistoryProvider, PERIODS
from portfolio_app.market.market_data import history_for


@dataclass
class _MarketReading:
    period: str
    units: str
    source: tuple[HistoryResult, bool]
    display: HistoryResult
    retry_needed: dict[str, bool]
    pending: bool


def render_market_history(ticker, data_dir, *, key, demo=False, manual=False,
                          heading='Market-price history', index_points=False, is_active=None,
                          expected_currency=None, native_currency=None, service=None, compact=False, render_details=None,
                          native_only=False, overlay=None, window: tuple[str, str] | None = None,
                          caption='Instrument closing prices in {currency} · Excludes dividend reinvestment · Not your personal return history'):
    if not compact and heading:
        st.markdown(f'**{heading}**')
    if service is None:
        service = HistoryService(DemoHistoryProvider(data_dir), data_dir / '.cache' / 'history') if demo else history_for(data_dir)
    def quote(symbol, period, **options):
        if hasattr(service, 'snapshot'):
            return service.snapshot(symbol, period, **options)
        result = service.get(symbol, period, **options)
        return result, not demo and service.pending(symbol, period)

    def selectable_currency(source):
        native = expected_currency or source[0].currency or native_currency
        return native if native and not native_only and not index_points and native != reporting_currency() else None

    def read(source, period, history_currency):
        result, pending = source
        if result.prices and expected_currency and result.currency != expected_currency:
            result = HistoryResult(note='History returned an unexpected currency; the reference chart is withheld.')
        # Keep each input's retry state before conversion combines their statuses.
        retry_needed = {ticker: result.status in {'stale', 'unavailable'}}
        if result.prices and not index_points and result.currency != history_currency:
            from portfolio_app.market.history import convert_price_history
            legs = {}
            for units in {result.currency, history_currency} - {'EUR'}:
                symbol = FXPair(units).key
                legs[units], checking = quote(symbol, period)
                fx = legs[units]
                retry_needed[symbol] = not fx.prices or fx.currency != 'EUR' or fx.status in {'stale', 'unavailable'}
                pending = pending or checking
            result = convert_price_history(result, history_currency, legs)
        if window and result.prices:
            # The parent selected a calendar range within a supported provider window.
            first = bisect_left(result.dates, window[1])
            if first:
                result = replace(result, dates=result.dates[first:], prices=result.prices[first:])
        return _MarketReading(period, history_currency, source, result, retry_needed, pending)

    publication = None
    @st.fragment
    def market_result():
        nonlocal publication
        if is_active is not None and not is_active():
            return
        ready, publication = publication, None
        if render_details:
            heading = st.container()
        with st.container(horizontal=True, horizontal_alignment='distribute', vertical_alignment='bottom'):
            period = window[0] if window else st.segmented_control(
                tr('Period'), list(PERIODS), default='1Y', required=True,
                key=key+'period', label_visibility='collapsed',
            ) or '1Y'
            if ready is not None and ready.period != period:
                ready = None
            source = ready.source if ready is not None else quote(ticker, period, manual=manual)
            native = selectable_currency(source)
            # Fixed price levels (e.g. option strikes) share the native quote unit.
            units = (expected_currency or source[0].currency) if native_only else reporting_currency()
            if native:
                units = st.segmented_control(tr('Currency'), [units, native], default=units, required=True,
                    key=key+'currency_code', help=tr('Chart currency. Conversion uses historical exchange rates.'))
        reading = ready if ready is not None and ready.units == units else read(source, period, units)
        result = reading.display
        if render_details:
            with heading:
                render_details(result)
        sections = render_sections(key, 'market_plot', 'market_description', 'market_status')
        if result.prices:
            with sections['market_plot']:
                _draw_prices(result, index_points, overlay=overlay)
            if not compact:
                sections['market_description'].caption(caption.format(currency=result.currency))

        elif window and source[0].prices and not reading.pending and result.status != 'unavailable':
            sections['market_plot'].caption(tr('No closing prices in this period.'))

        redraw_chart = owner_refresh_after_poll()

        mounted = False
        @st.fragment
        def market_status():
            if is_active is not None and not is_active():
                return
            result = reading.display
            details = render_sections(key, 'market_retrieved', 'market_note', 'market_refresh')
            if result.prices and not compact:
                if result.source and result.source.provider == 'calculated':
                    message = format_message('Oldest history input retrieved {fetched_at}', fetched_at=result.fetched_at)
                else:
                    message = format_message('History last retrieved: {fetched_at}', fetched_at=result.fetched_at)
                details['market_retrieved'].caption(message, help=describe_source(result.source))
            if index_points and result.prices and result.status == 'stale':
                from datetime import date
                from portfolio_app.interface.shared.language import display_date
                last = display_date(date.fromisoformat(result.dates[-1][:10]))
                label = (format_message('Saved {source} index through {date}', source=result.source.origin, date=last)
                         if result.source else format_message('Saved index through {date}', date=last))
                if CACHE_ERROR in result.note.splitlines():
                    label += ' · ' + tr(CACHE_ERROR)
                if reading.pending:
                    details['market_note'].caption(label)
                else:
                    details['market_note'].warning(tr('Refresh failed') + ' · ' + label)
            elif (result.note and (not compact or CACHE_ERROR in result.note.splitlines())
                  or result.status in {'stale', 'unavailable'}):
                failed = not reading.pending and result.status in {'stale', 'unavailable'}
                message = details['market_note'].warning if failed else details['market_note'].info
                text = ' · '.join(tr(line) for line in result.note.splitlines())
                message(text or tr('Stale observation' if result.prices else 'Unavailable'))
            with details['market_refresh']:
                if reading.pending:
                    st.caption(tr('Updating market-price history in the background…'))
                elif not demo and result.status in {'stale', 'unavailable'} and ticker and not manual:
                    if st.button(tr('Retry history'), key=key+'retry'):
                        for symbol, needs_retry in reading.retry_needed.items():
                            if needs_retry:
                                service.get(symbol, period, refresh=True)
                        reading.pending = True
                        st.rerun(scope='fragment')

            redraw_status = owner_refresh_after_poll()

            @status_fragment()
            def watch(poll):
                nonlocal publication, reading
                if not reading.pending or (is_active is not None and not is_active()):
                    return
                if any(service.pending(symbol, period) for symbol in reading.retry_needed):
                    poll(2)
                    return
                if not mounted:
                    # Finish mounting the enclosing page before publishing locally.
                    poll(.1)
                    return
                source = quote(ticker, period, manual=manual)
                updated = read(source, period, units)
                options_changed = selectable_currency(source) != native
                # A valid displayed series stays visible until its replacement
                # is complete. With no series yet, offer newly known native units.
                if updated.pending and (reading.display.prices or not options_changed):
                    reading.retry_needed = updated.retry_needed
                    poll(2)
                    return
                previous, reading = reading.display, updated
                current = updated.display
                details_changed = render_details and (
                    current.fetched_at, current.note, current.source) != (previous.fetched_at, previous.note, previous.source)
                if options_changed or details_changed or (current.dates, current.prices, current.currency) != (previous.dates, previous.prices, previous.currency):
                    publication = updated
                    redraw_chart()
                else:
                    redraw_status()
            watch()

        with sections['market_status']:
            market_status()
        mounted = True
        return reading.display
    return market_result()


def _draw_prices(result, index_points, *, overlay=None):
    units = 'Index points' if index_points else result.currency
    figure = style_figure(go.Figure(go.Scatter(x=result.dates, y=result.prices, mode='lines',
        name='Price', line=dict(color=PALETTE[0], width=2.5), hovertemplate='Price: %{y:,.2f} '+units+'<extra></extra>')))
    figure.update_layout(height=340, yaxis_title=units, margin=dict(l=0, r=0, t=12, b=0))
    if not index_points:
        money_history_axes(figure, result.currency)
    if overlay:
        overlay(figure)
    st.plotly_chart(chart_hover(figure), width='stretch', config=chart_config())
