"""Browse actual listed dates, keeping the ISO contract identity independent of presentation."""

from datetime import date

from babel.dates import format_date
import streamlit as st

from portfolio_app.interface.shared.language import preferences, tr


def days_remaining(dates, today):
    remaining = {}
    for stamp in sorted(set(dates)):
        days = (date.fromisoformat(stamp) - today).days
        if days >= 0:
            remaining[stamp] = days
    return remaining


def expiry_title(leg=None):
    return tr('Expiry') if leg is None else f'{tr("Expiry")} {leg}'


def listed_expiry(remaining, key, *, leg=None):
    """Offer the same picker for the shared expiry and each independently dated leg."""
    language = preferences().language
    title = expiry_title(leg)

    def label(stamp):
        short_date = format_date(date.fromisoformat(stamp), 'd MMM yyyy', locale=language)
        return f'{short_date} · {remaining[stamp]} DTE'

    selected_key = key + '_selected'
    current = st.session_state.get(selected_key)
    if current in remaining:
        def change():
            st.session_state[selected_key] = None
            st.session_state[key] = None

        with st.container(horizontal=True, vertical_alignment='center', horizontal_alignment='distribute'):
            st.markdown(f'{title}　**{label(current)}**', width='content')
            button = tr('Change expiry') if leg is None else f'{tr("Change expiry")} {leg}'
            st.button(button, on_click=change)
        return current

    dates = list(remaining)
    if not dates:
        st.info(tr('No other listed expiry is available.'))
        return None
    years = sorted({stamp[:4] for stamp in dates})
    filters = {'all': tr('All')}
    if remaining[dates[0]] == 0:
        filters['today'] = '0DTE'
    if len(years) > 1:
        filters.update({year: year for year in years})
    if len(filters) > 1:
        year_key = key + '_year'
        if st.session_state.get(year_key) not in filters:
            st.session_state[year_key] = 'all'
        selected = st.segmented_control(
            title, list(filters), format_func=filters.get, required=True, key=year_key, wrap=True,
            help=tr('Calendar days from today in New York. 0DTE means the contract expires today.'),
        )
        if selected == 'today':
            dates = dates[:1]
        elif selected in years:
            dates = [stamp for stamp in dates if stamp.startswith(selected)]

    def choose():
        value = st.session_state[key]
        if value in dates:
            st.session_state[selected_key] = value

    if st.session_state.get(key) and st.session_state[key] not in dates:
        st.session_state[key] = None
    with st.container(key=f'option_expiry_grid_{leg or 1}'):
        st.pills(title, dates, format_func=label, key=key, width='stretch', wrap=True,
                 label_visibility='collapsed' if len(filters) > 1 else 'visible', on_change=choose)
    return None
