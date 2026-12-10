"""On-demand settlement history kept out of the main position summary."""
from portfolio_app.interface.shared.language import format_message, tr
import streamlit as st

from portfolio_app.derivatives.futures_mtm import daily_mtm, load_settlements, mtm_stats, refresh_settlements, settlement_dates
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.interface.shared.money import euros


def render_daily_mtm(position, directory):
    with st.expander(tr('Daily MTM')):
        if directory is None:
            st.info(tr('Open this position in its saved portfolio to load settlements.'))
            return
        try:
            settlement_dates(position)
            if not position.contracts:
                st.info(tr('Closed contract: historical contract quantities are needed to reconstruct daily MTM.'))
                return
            if st.button(tr('Load / refresh daily settlements'), key='future_mtm_refresh'):
                with st.spinner(tr('Reading dated Eurex settlements…')):
                    failed = refresh_settlements(directory, position, refresh=True)
                if failed:
                    st.warning(format_message('{failed_count} weekday(s) could not be refreshed. Previously verified observations are '
                        'retained.',
                        failed_count=len(failed)))
            quotes = load_settlements(directory).get(position.contract_expiry, [])
            table = daily_mtm(position, quotes)
        except (DataError, OSError) as exc:
            st.info(str(exc))
            return
        if table.empty or table['Settlement (points)'].notna().sum() == 0:
            st.info(tr('Load the current contract’s daily settlements to see MTM and statistics.'))
            return
        stats = mtm_stats(table)
        st.caption(tr('Current contract · constant saved quantity · gross P&L before fees · simulated MTM, not broker cash transfers'))
        if not stats['complete']:
            st.warning(tr('Some weekdays have no verified settlement (holiday or unavailable). Daily changes across those gaps and full-period statistics are withheld.'))
        cols = st.columns(4)
        for col, label, key in zip(cols, ['Settlement P&L', 'Best day', 'Worst day', 'Maximum drawdown'], ['total', 'best', 'worst', 'drawdown']):
            col.metric(label, euros(stats[key]))
        if stats['complete']:
            st.caption(format_message('{up} positive · {down} negative · {flat} unchanged observations',
                up=stats['up'], down=stats['down'], flat=stats['flat']))
        if stats['total'] is not None and abs(stats['total'] - position.pnl) > .01:
            st.caption(tr('The saved mock mark differs from the observed settlement; settlement P&L and the position’s marked gain differ.'))
        st.dataframe(table, hide_index=True, width='stretch', column_config={'Source': st.column_config.LinkColumn('Source')})
