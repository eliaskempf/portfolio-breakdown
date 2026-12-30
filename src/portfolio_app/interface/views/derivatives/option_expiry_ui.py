"""Browse listed US expirations by calendar days remaining in New York."""

from datetime import date

from babel.dates import format_date
import streamlit as st

from portfolio_app.interface.shared.language import preferences, tr


def expiry_groups(dates, today):
    """Keep the original ISO value as the contract key, independent of presentation."""
    remaining = {}
    groups = {}
    for stamp in sorted(set(dates)):
        days = (date.fromisoformat(stamp) - today).days
        if days < 0:
            continue
        remaining[stamp] = days
        band = next((name for limit, name in ((0, 'today'), (30, 'short'), (180, 'medium'), (365, 'long'))
                     if days <= limit), 'extended')
        groups.setdefault(band, []).append(stamp)
    return remaining, groups


def listed_expiry(remaining, groups, key):
    labels = {
        'all': tr('All'),
        'today': '0DTE',
        'short': tr('Short · 1–30d'),
        'medium': tr('Medium · 31–180d'),
        'long': tr('Long · 181–365d'),
        'extended': tr('Over 1 year'),
    }
    dates = list(remaining)
    if len(groups) > 1:
        band_key = key + '_range'
        if st.session_state.get(band_key) not in groups:
            st.session_state[band_key] = 'all'
        band = st.segmented_control(
            tr('Days to expiry'), ['all', *groups], format_func=labels.get, required=True,
            key=band_key, wrap=True,
            help=tr('Calendar days from today in New York. 0DTE means the contract expires today.'),
        )
        dates = groups.get(band, dates)

    if st.session_state.get(key) and st.session_state[key] not in dates:
        st.session_state[key] = None
    language = preferences().language

    def label(stamp):
        short_date = format_date(date.fromisoformat(stamp), 'd MMM yyyy', locale=language)
        return f'{short_date} · {remaining[stamp]} DTE'

    with st.container(key='option_expiry_grid'):
        return st.pills(
            tr('Listed expiry'), dates, format_func=label, key=key, width='stretch', wrap=True,
        )
