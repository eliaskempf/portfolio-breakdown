"""Stock-specific wealth attribution in Exposure details only."""
from datetime import date, timedelta

import streamlit as st

from portfolio_app.interface.shared.currency_display import money, reporting_currency


def render_stock_contribution(asset, selected, holdings, funds, directory, *, demo, companies, identities):
    key = f'stock_contribution_{companies}_{asset}'
    panel = st.expander('Estimated contribution to wealth', key=key, on_change='rerun')
    if not panel.open:
        return
    from portfolio_app.exposure.contribution_market import ContributionMarket, saved_opening_prices
    from portfolio_app.exposure.contribution_sources import contribution_sources
    from portfolio_app.exposure.stock_contribution import estimate_contribution
    from portfolio_app.interface.shared.input_cache import observation_snapshot
    from portfolio_app.ledger.account_journal import load_journal
    from portfolio_app.portfolio.holdings import DataError
    with panel:
        period = st.segmented_control('Contribution period', ['1 month', 'Year to date', '1 year'],
                                      default='Year to date', selection_mode='single', required=True, key=key+'_period')
        end = date.today() - timedelta(days=1)
        start = {'Year to date': date((end + timedelta(days=1)).year, 1, 1) - timedelta(days=1),
                 '1 month': end - timedelta(days=30), '1 year': end - timedelta(days=365)}[period]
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

        def coverage(result):
            return f'{result.start:%d %b %Y} – {result.end:%d %b %Y}' if result else 'No covered interval'

        combined = result.combined
        st.metric('Combined estimate', money(combined.amount if combined else None, signed=True),
                  help='Direct and ETF-derived contributions over their latest common covered interval.')
        st.caption(coverage(combined))
        for column, title, channel, amount in zip(st.columns(2), ('Direct shares', 'ETF-derived'),
                                                (result.direct, result.etf), result.common_split or (None, None)):
            shown = amount if combined else channel.amount if channel else None
            column.metric(title, money(shown, signed=True))
            has_source = any((s.weights is None) == (title == 'Direct shares') for s in sources)
            if not has_source:
                column.caption('No selected source')
            elif not combined:
                column.caption(coverage(channel))
            elif channel and (channel.start, channel.end) != (combined.start, combined.end):
                column.caption(f'{money(channel.amount, signed=True)} · {coverage(channel)}')
        if missing:
            st.caption('Some selected positions lack applied, dated quantities.')
        if combined is None or combined.start > start or combined.end < end:
            st.caption('Partial coverage · Check opening balances, dated ETF weights and market history.')
            with st.popover('Coverage by source'):
                names = selected.set_index('position_id')['name']
                for source in sources:
                    estimate = result.by_position[source.position]
                    label = names[source.position]
                    basis = 'ETF' if source.weights is not None else 'Direct'
                    value = money(estimate.amount, signed=True) if estimate else 'Unavailable'
                    detail = coverage(estimate)
                    if source.position in missing:
                        detail = 'Missing dated quantity history'
                    elif not estimate and source.weights:
                        detail = f'No covered interval · latest fund holdings {max(source.weights):%d %b %Y}'
                    st.caption(f'{basis} · {label} · {value} · {detail}')
        if market.notes:
            st.caption(' '.join(sorted(market.notes)))
        st.caption('Selected direct shares and enabled physical equity ETFs.',
                   help='Each day uses opening shares, opening prices and the most recent fund weights, up to 31 days old. '
                        'Split- and dividend-adjusted stock returns include exchange-rate changes. Trades affect subsequent '
                        'days. Fund expenses, taxes, futures and proxy baskets are excluded. Each figure shows a continuous covered period.')
