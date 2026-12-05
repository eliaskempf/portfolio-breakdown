"""Stock-specific wealth attribution in Exposure details only."""
from datetime import date, timedelta

import streamlit as st

from portfolio_app.interface.shared.currency_display import money, reporting_currency


def stock_detail_heading(name):
    with st.container(key='exposure_detail_heading'):
        st.subheader(name)
    st.html('''<style>
    [role="dialog"]:has(.st-key-exposure_detail_heading) {max-width:min(60rem, calc(100vw - 1rem));}
    [role="dialog"]:has(.st-key-exposure_detail_heading) > h2[slot="title"] {display:none;}
    .st-key-exposure_detail_heading {padding-right:2.5rem;}
    .st-key-exposure_detail_heading h3 {font-size:1.35rem!important;}
    .st-key-stock_contribution_result [data-testid="stMetric"] {border:0;padding:0;}
    .st-key-stock_contribution_result [data-testid="stMetricValue"] {font-size:2rem;}
    </style>''')


def render_stock_detail_views(asset, *, key, sources, contribution):
    """Keep the source list ready on tab switch. Fetch market data only on demand."""
    if contribution is None:
        sources(True)
        return
    source_tab, contribution_tab = st.tabs(['Sources', 'Contribution'], key=key, on_change='rerun')
    with source_tab:
        sources(source_tab.open)
    if contribution_tab.open:
        with contribution_tab:
            contribution(asset)


def _dates(estimate):
    if estimate is None:
        return 'No covered interval'
    first, last = estimate.start, estimate.end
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
    period = st.segmented_control('Contribution period', PERIODS, default='1Y', required=True,
                                  key=key+'_range', label_visibility='collapsed')
    lifetime = period == 'All'
    today = date.today()
    end = today - timedelta(days=1)
    currency = reporting_currency()
    try:
        journal, _ = load_journal(directory)
        books = {b.position_id: b for b in journal.securities if b.active}
        if not any(pid in books for pid in selected.position_id):
            st.caption('Unavailable · Applied, dated holding quantities are needed for this estimate.')
            return
        if lifetime:
            earliest = min((e.date for pid in selected.position_id if pid in books for e in selected_events(books[pid])
                            if e.kind == 'buy' and e.date <= end.isoformat()), default=str(end))
            start = date.fromisoformat(earliest)
        else:
            start = period_start(period, today, date.min)
            if start >= end:
                st.caption('This period has no completed close-to-close interval yet.')
                return
        market = ContributionMarket(directory, currency, demo=demo, start=start)
        archive = cached_input('contribution_archive', str(directory.resolve()), ContributionArchive, immutable=True)
        sources = contribution_sources(asset, selected, holdings, funds, start, end, archive=archive,
                                       companies=companies, identities=identities)
        if not sources:
            st.caption('No eligible funded shares or physical equity ETFs in this selection.')
            return
        missing = {s.position for s in sources} - books.keys()
        if all(s.position in missing for s in sources):
            st.caption('Unavailable · Applied, dated holding quantities are needed for this estimate.')
            return
        selected_books = {s.position: books[s.position] for s in sources if s.position in books}
        saved_price = saved_opening_prices(selected_books, observation_snapshot(directory)[0], currency)
        if lifetime:
            from portfolio_app.exposure.contribution_lifetime import since_first_purchase
            estimates = since_first_purchase(sources, journal.securities, end, market, saved_price=saved_price)
            _render_lifetime(estimates, sources, selected, end)
            return
        result = estimate_contribution(
            sources, journal.securities, start, end, market, saved_price=saved_price)
    except (DataError, OSError, ValueError) as exc:
        st.caption(f'Estimate unavailable · {exc}')
        return

    combined = result.combined
    partial = not combined or combined.start > start or combined.end < end
    with st.container(key='stock_contribution_result'):
        st.metric('Estimated contribution to wealth', money(combined.amount, signed=True) if combined else 'Unavailable',
                  help='Direct shares plus eligible ETF holdings over the same covered dates. '
                       'The estimate uses opening exposure and daily stock returns including dividends and currency movements.')
        if combined:
            st.caption(('Partial period · ' if partial else '') + _dates(combined))
        else:
            st.caption('No shared covered period. Available estimates appear below.')

    channel_rows = []
    for i, (label, channel) in enumerate((('Direct shares', result.direct), ('ETF-derived', result.etf))):
        amount = result.common_split[i] if combined else channel.amount if channel else None
        note = ''
        if not any((source.weights is None) == (i == 0) for source in sources):
            note = 'No selected source'
        elif not combined and channel:
            note = _dates(channel)
        channel_rows.append((label, amount, note))
    _render_split(channel_rows, comparable=bool(combined))

    with st.popover('Coverage by source'):
        st.caption(f'Requested period · {start:%d %b %Y} – {end:%d %b %Y}')
        rows = []
        names = selected.set_index('position_id')
        for source in sources:
            estimate = result.by_position[source.position]
            detail = _dates(estimate)
            if source.position in missing:
                detail = 'Missing dated quantity history'
            elif not estimate and source.weights:
                detail = f'Latest fund holdings {max(source.weights):%d %b %Y} · No covered interval'
            position = names.loc[source.position]
            rows.append({'Position': position['name'], 'Source': 'Direct' if source.weights is None else 'ETF',
                         'Covered period': detail,
                         'Estimate': money(estimate.amount, signed=True) if estimate else 'Unavailable'})
        st.dataframe(rows, hide_index=True, width='stretch')
        if combined:
            for label, estimate in (('Direct shares', result.direct), ('ETF-derived', result.etf)):
                if estimate and (estimate.start, estimate.end) != (combined.start, combined.end):
                    st.caption(f'{label} · {money(estimate.amount, signed=True)} · {_dates(estimate)}')
        if market.notes:
            st.caption(' '.join(sorted(market.notes)))
        st.caption('Direct shares and enabled physical equity ETFs. Trades change the next day’s exposure. '
                   'Fund weights are carried forward for up to 31 days. Figures exclude fees and taxes.')


def _render_lifetime(estimates, sources, selected, end):
    from portfolio_app.exposure.contribution_lifetime import total_lifetime
    total = total_lifetime(list(estimates.values()), end)
    gain, percentage = st.columns(2)
    gain.metric('Estimated gain since first purchase', money(total.gain.amount, signed=True) if total.gain else 'Unavailable')
    rate = total.return_on_cost
    percentage.metric('Return on purchase cost', f'{rate:+.2%}' if rate is not None else 'Unavailable',
                      help='Estimated gain divided by all gross purchases attributed to this stock. Sales do not reduce that cost.')
    if total.gain:
        cost = ' · Attributed purchase cost ' + money(total.cost) if total.cost is not None else ''
        st.caption(_dates(total.gain) + cost)
    else:
        st.caption('Lifetime history is incomplete. See coverage by source for the missing evidence.')
    rows = []
    for direct, label in ((True, 'Direct shares'), (False, 'ETF-derived')):
        members = [estimates[s.position] for s in sources if (s.weights is None) == direct]
        result = total_lifetime(members, end)
        amount = result.gain.amount if result.gain else None if members else 0.
        note = 'No selected source' if not members else ''
        if result.return_on_cost is not None:
            note = f'{result.return_on_cost:+.2%} on {money(result.cost)} purchased'
        rows.append((label, amount, note))
    _render_split(rows, comparable=bool(total.gain))
    with st.popover('Coverage by source'):
        names = selected.set_index('position_id')['name']
        for source in sources:
            result = estimates[source.position]
            st.markdown('**' + str(names.loc[source.position]) + '**')
            if result.gain:
                st.write(f'{money(result.gain.amount, signed=True)} · {_dates(result.gain)}')
            if result.reason:
                st.caption(result.reason)
        st.caption('Direct gain includes trade-price differences from the close. ETF gain starts at the purchase-day close. '
                   'Each fund purchase uses the stock weight on that date. Fund rebalancing adds no investor purchase cost. '
                   'All figures are gross of fees and taxes.')


def _render_split(rows, *, comparable):
    from html import escape
    magnitude = sum(abs(amount) for _, amount, _ in rows if amount is not None)
    chart = comparable and magnitude > 0 and all(amount is not None for _, amount, _ in rows)
    mixed = chart and min(amount for _, amount, _ in rows) < 0 < max(amount for _, amount, _ in rows)
    segments, labels = [], []
    for i, (label, amount, note) in enumerate(rows):
        value = escape(money(amount, signed=True)) if amount is not None else 'Unavailable'
        details = []
        if chart and amount:
            share = abs(amount) / magnitude
            order = 0 if mixed and amount < 0 else i + 1
            segments.append(f'<span class="split-color-{i}" style="width:{share:.6%};order:{order}"></span>')
            if not mixed:
                details.append(f'{share:.0%} of {"loss" if amount < 0 else "gain"}')
        if note:
            details.append(escape(note))
        labels.append(f'<div><dt><i class="split-color-{i}"></i>{label}</dt><dd>{value}</dd>'
                      f'<small>{" · ".join(details)}</small></div>')
    track = ''
    if chart:
        marker = ''
        caption = ''
        if mixed:
            zero = sum(-amount for _, amount, _ in rows if amount < 0) / magnitude
            marker = f'<b class="split-zero" style="left:{zero:.6%}"></b>'
            caption = '<small>Loss on the left · gain on the right</small>'
        track = f'<div class="split-track" aria-hidden="true">{"".join(segments)}{marker}</div>{caption}'
    st.html('''<style>
    .contribution-split {color:inherit;font-variant-numeric:tabular-nums;}
    .contribution-split dl {display:grid;grid-template-columns:1fr 1fr;gap:1rem;margin:.75rem 0 0;}
    .contribution-split dt {display:flex;align-items:center;gap:.45rem;font-weight:500;}
    .contribution-split dd {margin:0;font-size:1.15rem;font-weight:600;}
    .contribution-split small {color:var(--st-text-color);opacity:.8;}
    .contribution-split i {width:.65rem;height:.65rem;border-radius:2px;display:inline-block;}
    .split-color-0 {background:#3877ac;} .split-color-1 {background:#c78639;}
    .split-zero {position:absolute;height:100%;border-left:2px solid currentColor;}
    .split-track {position:relative;display:flex;height:.85rem;overflow:hidden;border-radius:.25rem;}
    .split-track span + span {box-shadow:inset 1px 0 var(--st-background-color);}
    </style>''' + '<section class="contribution-split" aria-label="Contribution by source">'
            + track + '<dl>' + ''.join(labels) + '</dl></section>')
