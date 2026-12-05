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
    """Mount only the selected view. Market requests start on the Contribution tab."""
    if contribution is None:
        sources()
        return
    source_tab, contribution_tab = st.tabs(['Sources', 'Contribution'], key=key, on_change='rerun')
    if source_tab.open:
        with source_tab:
            sources()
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
    from portfolio_app.exposure.contribution_sources import contribution_sources
    from portfolio_app.exposure.stock_contribution import estimate_contribution
    from portfolio_app.interface.shared.input_cache import observation_snapshot
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.portfolio.holdings import DataError
    headline, periods = st.columns([1.15, 1])
    period = periods.segmented_control('Contribution period', ['30 days', 'Year to date', '365 days'],
                                  default='Year to date', selection_mode='single', required=True, key=key+'_period')
    end = date.today() - timedelta(days=1)
    start = {'Year to date': date((end + timedelta(days=1)).year, 1, 1) - timedelta(days=1),
             '30 days': end - timedelta(days=30), '365 days': end - timedelta(days=365)}[period]
    currency = reporting_currency()
    market = ContributionMarket(directory, currency, demo=demo)
    try:
        journal, _ = load_journal(directory)
        books = {b.position_id: b for b in journal.securities if b.active}
        if not any(pid in books for pid in selected.position_id):
            st.caption('Unavailable · Applied, dated holding quantities are needed for this estimate.')
            return
        sources = contribution_sources(asset, selected, holdings, funds, start, end,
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
        result = estimate_contribution(
            sources, journal.securities, start, end, market, saved_price=saved_price)
    except (DataError, OSError, ValueError) as exc:
        st.caption(f'Estimate unavailable · {exc}')
        return

    combined = result.combined
    partial = not combined or combined.start > start or combined.end < end
    with headline.container(key='stock_contribution_result'):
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


def _render_split(rows, *, comparable):
    from html import escape
    # Anchor signed bars on a shared zero. Incomplete intervals have no common scale.
    amounts = [amount for _, amount, _ in rows if amount is not None]
    low, high = min([0., *amounts]), max([0., *amounts])
    extent = high - low
    body = []
    for label, amount, note in rows:
        bar = ''
        if comparable and extent and amount is not None:
            left = (min(0., amount) - low) / extent * 100
            width = abs(amount) / extent * 100
            bar = (f'<span class="contribution-bar" style="left:{left:.4f}%;width:{width:.4f}%"></span>'
                   f'<span class="contribution-zero" style="left:{-low / extent * 100:.4f}%"></span>')
        detail = f'<small>{escape(note)}</small>' if note else ''
        value = escape(money(amount, signed=True)) if amount is not None else 'Unavailable'
        body.append(f'<tr><th scope="row">{label}{detail}</th><td aria-hidden="true"><div>{bar}</div></td>'
                    f'<td>{value}</td></tr>')
    st.html('''<style>
    table.contribution-split {width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;}
    table.contribution-split :is(td,th) {border:0;border-top:1px solid color-mix(in srgb,currentColor 15%,transparent);
      padding:.65rem .15rem;font-size:.95rem;}
    .contribution-split th {text-align:left;font-weight:500;}
    .contribution-split small {display:block;font-weight:400;}
    .contribution-split td:last-child {text-align:right;font-weight:600;white-space:nowrap;}
    .contribution-split td:nth-child(2) {width:34%;padding-inline:.8rem;}
    .contribution-split td div {height:.45rem;position:relative;}
    .contribution-bar,.contribution-zero {position:absolute;height:100%;}
    .contribution-bar {background:#667db5;border-radius:2px;}
    .contribution-zero {border-left:1px solid currentColor;}
    </style>''' + '<table class="contribution-split" aria-label="Contribution by source"><tbody>'
            + ''.join(body) + '</tbody></table>')
