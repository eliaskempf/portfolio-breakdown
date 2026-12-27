"""Presentation and active-portfolio settings, opened from the header."""
import streamlit as st
from streamlit.runtime.scriptrunner import get_script_run_ctx

from portfolio_app.portfolio.holdings import DataError
from portfolio_app.interface.shared.appearance_ui import appearance_controls
from portfolio_app.interface.shared.calendar_ui import week_start_control
from portfolio_app.interface.shared.currency_display import currency_symbol
from portfolio_app.interface.shared.language import language_controls, tr
from portfolio_app.interface.views.workspace.workspace_ui import close_menu_dialog


def render_settings(directory, *, demo, calendar, currency, context):
    def change_currency():
        close_menu_dialog()
        st.session_state['currency_change_requested'] = 'choose'

    def remember_unit():
        st.session_state.setdefault('performance_preferences', {})[context] = (
            '%' if st.session_state['settings_gain_unit'] == '%' else 'money')

    def remember_sold():
        st.session_state['show_sold_positions'] = st.session_state['settings_sold']

    @st.dialog(tr('Settings'), on_dismiss=close_menu_dialog)
    def settings():
        # This dialog controls the entire app. Redraw it with the current
        # language, format and view preferences after a dialog widget changes.
        if get_script_run_ctx().fragment_ids_this_run:
            st.rerun()
        appearance_controls()
        language_controls('menu')
        st.divider()
        from portfolio_app.interface.views.workspace.portfolio_ui import display_name
        st.text(tr('Demo portfolio') if demo else display_name(st.session_state.active_workspace_selection[1].active))
        if isinstance(calendar, DataError):
            st.error(str(calendar))
        else:
            week_start_control(directory, calendar)
        if currency is not None:
            with st.container(horizontal=True, vertical_alignment='center'):
                st.text(f"{tr('Portfolio currency')} · {currency}")
                st.button(tr('Change currency') + '…', on_click=change_currency)
        st.caption(tr('Temporary demo folder') if demo else tr('Portfolio folder'))
        st.code(str(directory.resolve()), language=None)
        if demo:
            st.caption(tr('Backups are available in personal portfolios.'))
        if currency is None:
            return
        st.markdown('**' + tr('Portfolio display') + '**')
        unit = st.session_state.get('performance_preferences', {}).get(context)
        st.segmented_control(tr('Performance display'), [currency_symbol(), '%'], required=True,
                             default='%' if unit == '%' else currency_symbol(), key='settings_gain_unit',
                             on_change=remember_unit)
        st.checkbox(tr('Show sold positions'), value=st.session_state.get('show_sold_positions', False),
                    key='settings_sold', on_change=remember_sold,
                    help=tr('Include zero-unit positions in Overview groups, Positions and Exposure. History, targets and planning weights are retained.'))
        st.button(tr('Done'), on_click=close_menu_dialog)
    settings()
