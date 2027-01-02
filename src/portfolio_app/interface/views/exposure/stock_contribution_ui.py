"""Stock-specific wealth attribution in Exposure details only."""
from portfolio_app.interface.shared.language import format_message, option_labels, preferences, tr, translated_tabs
from datetime import date, timedelta

import streamlit as st

from portfolio_app.interface.shared.currency_display import money, reporting_currency


def stock_detail_heading(name):
    with st.container(key='exposure_detail_heading'):
        st.subheader(name)
    st.html('''<style>
    [data-testid="stDialog"] > div:has(.st-key-exposure_detail_heading) {max-width:min(60rem, calc(100vw - 1rem));}
    [role="dialog"]:has(.st-key-exposure_detail_heading) > h2[slot="title"] {display:none;}
    .st-key-exposure_detail_heading {padding-right:2.5rem;}
    .st-key-exposure_detail_heading h3 {font-size:1.35rem!important;}
    .st-key-stock_contribution_result [data-testid="stColumn"] [data-testid="stVerticalBlock"] {gap:.4rem;}
    .st-key-stock_contribution_result [data-testid="stMetric"] {border:0;padding:0;}
    .st-key-stock_contribution_result [data-testid="stMetricValue"] {font-size:2rem;}
    </style>''')


def render_stock_detail_views(asset, *, key, sources, contribution):
    """Keep the source list ready on tab switch. Fetch market data only on demand."""
    if contribution is None:
        sources(True)
        return
    contribution_tab, source_tab = translated_tabs(['Contribution', 'Sources'], key=key, on_change='rerun')
    with source_tab:
        sources(source_tab.open)
    if contribution_tab.open:
        with contribution_tab, st.spinner(tr('Estimating contribution…')):
            contribution(asset)


def _dates(estimate, *, canonical=False):
    if estimate is None:
        return 'No covered interval' if canonical else tr('No covered interval')
    first, last = estimate.start, estimate.end
    if not canonical and preferences().region == 'de-DE':
        return format_message('{start:%d %b %Y} – {end:%d %b %Y}', start=first, end=last)
    if first.year != last.year:
        return f'{first:%d %b %Y} – {last:%d %b %Y}'
    return f'{first:%d %b} – {last:%d %b %Y}'

def render_stock_contribution(asset, selected, holdings, funds, directory, *, demo, companies, identities):
    key = f'stock_contribution_{companies}_{asset}'
    from portfolio_app.exposure.contribution_market import ContributionMarket, saved_opening_prices
    from portfolio_app.exposure.contribution_sources import ContributionArchive, contribution_sources
    from portfolio_app.exposure.stock_contribution import estimate_contribution
    from portfolio_app.interface.shared.input_cache import cached_input, observation_snapshot
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.portfolio.holdings import DataError
    from portfolio_app.ledger.security_history import selected_events
    from portfolio_app.performance.history_view import PERIODS, period_start
    period = st.segmented_control(tr('Contribution period'), PERIODS, default='All', format_func=option_labels(), required=True,
                                  key=key+'_range', label_visibility='collapsed')
    lifetime = period == 'All'
    today = date.today()
    end = today - timedelta(days=1)
    currency = reporting_currency()
    try:
        journal, _ = load_journal(directory)
        books = {b.position_id: b for b in journal.securities if b.active}
        if not any(pid in books for pid in selected.position_id):
            st.caption(tr('Unavailable · Applied, dated holding quantities are needed for this estimate.'))
            return
        first_purchases = None
        if lifetime:
            first_purchases = {}
            for pid in selected.position_id:
                if pid in books:
                    records = selected_events(books[pid])
                    first = next((e.date for e in records if e.kind == 'buy'), None)
                    if records and (not first or records[0].quantity):
                        first = records[0].date
                    if first and first <= end.isoformat():
                        first_purchases[pid] = date.fromisoformat(first)
            start = end
        else:
            start = period_start(period, today, date.min)
            if start >= end:
                st.caption(tr('This period has no completed close-to-close interval yet.'))
                return
        archive = cached_input('contribution_archive', str(directory.resolve()), ContributionArchive, immutable=True)
        sources = contribution_sources(asset, selected, holdings, funds, start, end, archive=archive,
                                       companies=companies, identities=identities, first_purchases=first_purchases)
        if not sources:
            st.caption(tr('No eligible funded shares or physical equity ETFs in this selection.'))
            return
        missing = {s.position for s in sources} - books.keys()
        if all(s.position in missing for s in sources):
            st.caption(tr('Unavailable · Applied, dated holding quantities are needed for this estimate.'))
            return
        selected_books = {s.position: books[s.position] for s in sources if s.position in books}
        if lifetime:
            start = min((first_purchases.get(s.position, end) for s in sources), default=end)
        observations, _ = observation_snapshot(directory)
        market = ContributionMarket(directory, currency, demo=demo, start=start, observations=observations)
        saved_price = saved_opening_prices(selected_books, observations, currency)
        if lifetime:
            estimates, as_of = _completed_lifetime(sources, journal.securities, end, market, saved_price)
            _render_lifetime(estimates, sources, selected, as_of, requested=end, market_notes=market.notes)
            return
        result = estimate_contribution(
            sources, journal.securities, start, end, market, saved_price=saved_price)
    except (DataError, OSError, ValueError) as exc:
        st.caption(format_message('Estimate unavailable · {exc}', exc=exc))
        return

    _render_period(result, sources, selected, missing, start, end, market.notes)


def _completed_lifetime(sources, books, end, market, saved_price=None):
    from portfolio_app.exposure.contribution_lifetime import since_first_purchase
    from portfolio_app.ledger.security_history import selected_events

    while True:
        market.pending_end = None
        estimates = since_first_purchase(sources, books, end, market, saved_price=saved_price)
        through = market.pending_end or end
        # A first ETF purchase has a cost but no close-to-close return yet. It
        # still belongs after the previous completed close if its venue is open.
        open_trades = {s.position: day for s in sources if (day := market.completed_through(s.listing, end)) < end}
        if open_trades:
            for book in books:
                if book.position_id in open_trades and any(
                    e.date == str(end) and e.kind in ('buy', 'sell') for e in selected_events(book)
                ):
                    through = min(through, open_trades[book.position_id])
        if through >= end:
            return estimates, end
        end = through


def _covered_period_subtotal(estimates):
    from math import fsum
    from portfolio_app.exposure.stock_contribution import Estimate
    if not estimates:
        return None
    first = estimates[0]
    if any((e.start, e.end) != (first.start, first.end) for e in estimates):
        return None
    return Estimate(fsum(e.amount for e in estimates), first.start, first.end)


def _render_period(result, sources, selected, missing, start, end, market_notes):
    combined = result.combined
    covered = [e for e in result.by_position.values() if e is not None]
    shown = combined or _covered_period_subtotal(covered)
    show_sources = not combined and bool(covered)
    summary = st.container(key='stock_contribution_result')
    if combined:
        summary, split = summary.columns([2, 3], gap='medium')
    with summary:
        label = tr('Contribution from covered sources') if show_sources and shown else tr('Estimated contribution to wealth')
        st.metric(label, money(shown.amount, signed=True) if shown else tr('Unavailable'),
                  help=tr('Direct shares plus eligible ETF holdings over the same covered dates. '
                       'The estimate uses opening exposure and daily stock returns including dividends and currency movements.'))
        if combined:
            partial = combined.start > start or combined.end < end
            st.caption(format_message('Partial period · {dates}', dates=_dates(combined)) if partial else _dates(combined))
        elif shown:
            st.caption(format_message('{covered_count} of {sources_count} sources · {dates}',
                covered_count=len(covered), sources_count=len(sources), dates=_dates(shown)))
        elif covered:
            st.caption(tr('Source estimates cover different dates. Each amount appears with its own period below.'))
        else:
            st.caption(tr('No shared covered period.'))

    if combined:
        channel_rows = []
        for i, label in enumerate(('Direct shares', 'ETF-derived')):
            has_source = any((s.weights is None) == (i == 0) for s in sources)
            channel_rows.append((label, result.common_split[i], '' if has_source else tr('No selected source')))
        with split:
            _render_split(channel_rows, comparable=True)

    rows = []
    names = selected.set_index('position_id')
    for source in sources:
        estimate = result.by_position[source.position]
        detail = estimate or 'No covered interval'
        if source.position in missing:
            detail = 'Missing dated quantity history'
        elif not estimate and source.weights:
            detail = max(source.weights)
        position = names.loc[source.position]
        rows.append({'Position': position['name'], 'Source': 'Direct' if source.weights is None else 'ETF',
                     'Covered period': detail,
                     'Estimate': estimate.amount if estimate else None})
    if show_sources:
        _source_table(rows)
    with st.popover(tr('Coverage by source')):
        st.caption(format_message('Requested period · {start:%d %b %Y} – {end:%d %b %Y}', start=start, end=end))
        if not show_sources:
            _source_table(rows)
        for direct, label, estimate in ((True, 'Direct shares', result.direct), (False, 'ETF-derived', result.etf)):
            has_sources = any((s.weights is None) == direct for s in sources)
            if estimate and has_sources and (not combined or (estimate.start, estimate.end) != (combined.start, combined.end)):
                st.caption(f'{tr(label)} · {money(estimate.amount, signed=True)} · {_dates(estimate)}')
        if market_notes:
            st.caption(' '.join(tr(note) for note in sorted(market_notes)))
        st.caption(tr('Direct shares and enabled physical equity ETFs. Trades change the next day’s exposure. '
                   'Fund weights are carried forward for up to 31 days. Figures exclude fees and taxes.'))


def _render_lifetime(estimates, sources, selected, end, *, requested=None, market_notes=()):
    from portfolio_app.exposure.contribution_lifetime import total_lifetime
    covered = [result for result in estimates.values() if result.gain is not None]
    incomplete = len(covered) < len(estimates)
    show_sources = incomplete and bool(covered)
    total = total_lifetime(covered, end)
    summary = st.container(key='stock_contribution_result')
    if not incomplete:
        summary, split = summary.columns([2, 3], gap='medium')
    gain_label = tr('Lifetime gain from covered sources') if show_sources else tr('Estimated gain since first purchase')
    summary.metric(gain_label, money(total.gain.amount, signed=True) if total.gain else tr('Unavailable'))
    rate = total.return_on_cost
    rate_label = tr('Return on covered purchase cost') if show_sources else tr('Return on purchase cost')
    rate_text = format_message('{rate:+.2%}', rate=rate) if rate is not None else tr('Unavailable')
    summary.caption(f'{rate_label} · **{rate_text}**',
                    help=tr('Estimated gain divided by all gross purchases attributed to this stock for the displayed sources.'))
    if total.gain:
        details = _dates(total.gain)
        if incomplete:
            details = format_message('{covered_count} of {sources_count} sources · {dates}',
                                     covered_count=len(covered), sources_count=len(sources), dates=details)
        if total.cost is not None:
            details = format_message('{details} · Attributed purchase cost {cost}', details=details, cost=money(total.cost))
        summary.caption(details)
    else:
        summary.caption(tr('Lifetime history is incomplete. See the coverage for each source below.'))
    if requested and end < requested:
        summary.caption(format_message('As of {end:%d %b %Y} · Awaiting a completed market close or exchange rate.', end=end))
    if not incomplete:
        rows = []
        for direct, label in ((True, 'Direct shares'), (False, 'ETF-derived')):
            members = [estimates[s.position] for s in sources if (s.weights is None) == direct]
            result = total_lifetime(members, end)
            amount = result.gain.amount if result.gain else 0.
            note = '' if members else tr('No selected source')
            if result.return_on_cost is not None:
                note = format_message('{rate:+.2%} on {cost} purchased', rate=result.return_on_cost, cost=money(result.cost))
            rows.append((label, amount, note))
        with split:
            _render_split(rows, comparable=True)

    names = selected.set_index('position_id')['name']
    rows = []
    for source in sources:
        result = estimates[source.position]
        row = {'Position': names.loc[source.position], 'Source': 'Direct' if source.weights is None else 'ETF',
               'Lifetime gain': result.gain.amount if result.gain else None,
               'Coverage': result.gain or result.reason}
        if result.covered_period:
            row['Covered-period gain'] = result.covered_period.amount
            row['Covered period'] = result.covered_period
        rows.append(row)
    if incomplete:
        _source_table(rows)
    with st.popover(tr('Coverage by source')):
        if not incomplete:
            _source_table(rows)
        for source in sources:
            result = estimates[source.position]
            if result.gain and result.reason:
                st.caption(f'{names.loc[source.position]} · {tr(result.reason)}')
        if market_notes:
            st.caption(' '.join(tr(note) for note in sorted(market_notes)))
        st.caption(tr('Direct gain includes trade-price differences from the close. ETF gain starts at the purchase-day close. '
                   'Each fund purchase uses the stock weight on that date. Fund rebalancing adds no investor purchase cost. '
                   'All figures are gross of fees and taxes.'))


def _source_table(rows):
    # Keep the native grid's CSV values and keys in their original format.
    from portfolio_app.exposure.stock_contribution import Estimate
    from portfolio_app.interface.shared.money import display_money
    import pandas as pd

    original = []
    formats = {}
    currency = reporting_currency()
    for row in rows:
        record = {}
        for column, value in row.items():
            if column == 'Position':
                record[column] = value
                continue
            if column in ('Estimate', 'Lifetime gain', 'Covered-period gain'):
                raw = display_money(value, currency, signed=True, missing='Unavailable')
                shown = money(value, signed=True, missing=tr('Unavailable'))
            elif isinstance(value, Estimate):
                raw, shown = _dates(value, canonical=True), _dates(value)
            elif isinstance(value, date):
                message = 'Latest fund holdings {date:%d %b %Y} · No covered interval'
                raw, shown = message.format(date=value), format_message(message, date=value)
            else:
                raw, shown = value, tr(value) if value else value
            record[column] = raw
            if raw != shown:
                formats.setdefault(column, {})[raw] = shown
        original.append(record)
    frame = pd.DataFrame(original)
    if formats:
        frame = frame.style.format({column: (lambda cell, labels=labels: labels.get(cell, cell))
                                    for column, labels in formats.items()}, na_rep='')
    columns = dict.fromkeys(column for row in rows for column in row)
    st.dataframe(frame, column_config={column: tr(column) for column in columns}, hide_index=True, width='stretch')


def _render_split(rows, *, comparable):
    from html import escape
    magnitude = sum(abs(amount) for _, amount, _ in rows if amount is not None)
    chart = comparable and magnitude > 0 and all(amount is not None for _, amount, _ in rows)
    mixed = chart and min(amount for _, amount, _ in rows) < 0 < max(amount for _, amount, _ in rows)
    segments, labels = [], []
    for i, (label, amount, note) in enumerate(rows):
        value = escape(money(amount, signed=True)) if amount is not None else tr('Unavailable')
        details = []
        if chart and amount:
            share = abs(amount) / magnitude
            order = 0 if mixed and amount < 0 else i + 1
            segments.append(f'<span class="split-color-{i}" style="width:{share:.6%};order:{order}"></span>')
            if not mixed:
                details.append(escape(format_message('{share:.0%} of loss' if amount < 0 else '{share:.0%} of gain', share=share)))
        if note:
            details.append(escape(note))
        labels.append(f'<div><dt><i class="split-color-{i}"></i>{escape(tr(label))}</dt><dd>{value}</dd>'
                      f'<small>{" · ".join(details)}</small></div>')
    track = ''
    if chart:
        marker = ''
        caption = ''
        if mixed:
            zero = sum(-amount for _, amount, _ in rows if amount < 0) / magnitude
            marker = f'<b class="split-zero" style="left:{zero:.6%}"></b>'
            caption = '<small>' + escape(tr('Loss on the left · gain on the right')) + '</small>'
        track = f'<div class="split-track" aria-hidden="true">{"".join(segments)}{marker}</div>{caption}'
    st.html('''<style>
    .contribution-split {color:inherit;font-variant-numeric:tabular-nums;}
    .contribution-split dl {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));overflow-wrap:anywhere;gap:1rem;margin:0 0 .6rem;padding:0;}
    .contribution-split dt {display:flex;align-items:center;gap:.45rem;font-size:.875rem;font-weight:500;}
    .contribution-split dd {margin:0;font-size:1.15rem;font-weight:600;}
    .contribution-split small {color:var(--st-text-color);opacity:.8;}
    .contribution-split i {width:.65rem;height:.65rem;border-radius:2px;display:inline-block;}
    .split-color-0 {background:#3877ac;} .split-color-1 {background:#c78639;}
    .split-zero {position:absolute;height:100%;border-left:2px solid currentColor;}
    .split-track {position:relative;display:flex;height:.5rem;overflow:hidden;border-radius:.25rem;}
    .split-track span + span {box-shadow:inset 1px 0 var(--st-background-color);}
    </style>''' + f'<section class="contribution-split" aria-label="{escape(tr("Contribution by source"))}">'
            + '<dl>' + ''.join(labels) + '</dl>' + track + '</section>')
