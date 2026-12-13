"""Session-scoped display choices. Input widgets continue to return canonical values."""
from dataclasses import replace
from datetime import date, datetime
from functools import wraps
from numbers import Number
from string import Formatter

import streamlit as st
from streamlit.runtime.scriptrunner import get_script_run_ctx

from portfolio_app.localization import (
    LANGUAGES, REGIONS, PresentationPreferences, catalog, load_presentation, review_enabled, save_choice,
)


def preferences():
    ctx = get_script_run_ctx(suppress_warning=True)
    if ctx is None:
        return PresentationPreferences()
    result = getattr(ctx, '_portfolio_presentation', None)
    if result is None:
        if 'app_presentation' not in st.session_state:
            st.session_state['app_presentation'] = load_presentation()
        result = st.session_state['app_presentation']
        ctx._portfolio_presentation = result
    return result


def option_labels():
    """Bind the widget serializer to the same catalog used to draw its options."""
    return catalog(preferences().language, drafts=review_enabled()).gettext


def tr(message, *, context=None):
    language = preferences().language
    if language == 'en':
        return message
    translations = catalog(language, drafts=review_enabled())
    return translations.pgettext(context, message) if context else translations.gettext(message)


def guide_link(title, topic):
    from portfolio_app.runtime.documentation import guide_url
    if url := guide_url(topic, language=preferences().language):
        st.link_button(tr(title), url, type='tertiary', icon=':material/menu_book:')


def control_labels(controls, user_labels):
    """Keep Streamlit's wire labels unique without changing user names or option IDs."""
    used = set(user_labels.values())
    result = {}
    for key, label in controls.items():
        candidate = label
        if candidate in used:
            qualifier = tr('System option')
            candidate = f'{label} ({qualifier})'
            index = 2
            while candidate in used:
                candidate = f'{label} ({qualifier} {index})'
                index += 1
        used.add(candidate)
        result[key] = candidate
    return result | user_labels


def column_labels(*names):
    """Only application-defined headers are passed here. Keep underlying frame keys and cells intact."""
    if preferences().language == 'en':
        return {}
    translate = option_labels()
    return {name: translate(name) for name in names}


def display_date(value, region=None):
    """Format an already-typed date. Never parse field text to display it."""
    from babel.dates import format_date
    region = preferences().region if region is None else region
    return format_date(value, 'dd.MM.yyyy', locale='de_DE') if region == 'de-DE' else value.isoformat()


class _GermanDisplayFormatter(Formatter):
    """Format typed message arguments. Text, including identifiers, passes through verbatim."""

    separators = str.maketrans(',.', '.,')

    def format_field(self, value, format_spec):
        if isinstance(value, datetime):
            if format_spec == '%Y-%m-%d %H:%M UTC':
                return value.strftime('%d.%m.%Y %H:%M UTC')
            if not format_spec:
                return display_date(value, 'de-DE') + ' ' + value.timetz().isoformat()
        if isinstance(value, date) and format_spec in ('', '%Y-%m-%d', '%d %b %Y'):
            return display_date(value, 'de-DE')
        formatted = super().format_field(value, format_spec)
        if isinstance(value, Number) and not isinstance(value, bool):
            return formatted.translate(self.separators).replace('%', ' %')
        return formatted


_german_display = _GermanDisplayFormatter()


def format_message(template, **values):
    message = tr(template)
    if preferences().region == 'de-DE':
        return _german_display.vformat(message, (), values)
    return message.format_map(values)


def _save(field, value):
    try:
        save_choice(field, value)
    except OSError:
        st.session_state['presentation_save_failed'] = True
        return False
    result = replace(preferences(), **{field: value})
    st.session_state['app_presentation'] = result
    get_script_run_ctx()._portfolio_presentation = result
    return True


def _select_language(key):
    language = st.session_state[key]
    if language == preferences().language:
        return
    # In pinned Streamlit, selectbox and multiselect send *display labels* over
    # the wire. Decode with the old catalog before mounting the new serializers.
    # String-backed text inputs are safe to retain too. Never replay button,
    # uploader, file, editor or component events.
    from streamlit.runtime.state.common import user_key_from_element_id
    context = get_script_run_ctx()
    saved = {}
    for widget in context.session_state.get_widget_states():
        if widget.WhichOneof('value') in ('string_value', 'string_array_value'):
            widget_key = user_key_from_element_id(widget.id)
            if widget_key and not widget_key.startswith('app_regional_format_') and widget_key in st.session_state:
                saved[widget_key] = st.session_state[widget_key]
    if _save('language', language):
        for widget_key, value in saved.items():
            st.session_state[widget_key] = value
        if key == 'app_language_welcome':
            st.session_state['presentation_redraw'] = True
        other = 'app_language_menu' if key == 'app_language_welcome' else 'app_language_welcome'
        st.session_state.pop(other, None)
        st.session_state.pop('suggested_region', None)
        suggested = LANGUAGES[language].suggested_region
        if suggested in REGIONS and suggested != preferences().region:
            st.session_state['suggested_region'] = suggested


def _region_name(region):
    return tr('Current app formats') if region == 'current' else 'Deutsch (Deutschland)'


def _select_region(key, rendered_preferences):
    # A previous selectbox can still send its displayed label after the language
    # or format prompt has replaced it. Only apply the active control's choice.
    region = st.session_state.get(key)
    if preferences() == rendered_preferences and region in REGIONS:
        if not _save('region', region):
            st.session_state[key] = rendered_preferences.region


def language_controls(location):
    if st.session_state.pop('presentation_redraw', False):
        st.rerun()
    selected = preferences()
    if selected.language == 'qps-ploc':
        return
    key = 'app_language_' + location
    names = {code: language.name for code, language in LANGUAGES.items()}
    if location == 'menu':
        st.segmented_control(tr('Language'), list(LANGUAGES), default=selected.language, required=True,
                             format_func=names.__getitem__, key=key, on_change=_select_language, args=(key,))
        key = f'app_regional_format_{selected.language}_{selected.region}'
        st.segmented_control(tr('Regional format'), REGIONS, default=selected.region, required=True,
                             format_func={code: _region_name(code) for code in REGIONS}.__getitem__,
                             key=key, on_change=_select_region, args=(key, selected))
        from portfolio_app.interface.shared.money import display_money
        st.caption(f'{display_money(1234.56, "EUR", region=selected.region)} · {display_date(date(2026, 12, 31))}')
    else:
        st.selectbox(tr('Language'), list(LANGUAGES), index=list(LANGUAGES).index(selected.language),
                     format_func=names.__getitem__, key=key, on_change=_select_language, args=(key,))
    if st.session_state.pop('presentation_save_failed', False):
        st.error(tr('Could not save your preference. Try again.'))


def _dismiss_format():
    st.session_state.pop('suggested_region', None)


def format_prompt():
    region = st.session_state.get('suggested_region')
    if region is None:
        return False

    @st.dialog(tr('Also switch number and date formats?'), on_dismiss=_dismiss_format)
    def prompt():
        from portfolio_app.interface.shared.money import display_money
        for label, choice in [(tr('Current format'), preferences().region), (_region_name(region), region)]:
            day = date(2026, 12, 31)
            example = display_date(day, choice)
            st.text(f'{label} · {display_money(1234.56, "EUR", region=choice)} · {example}')
        if st.button(tr('Use German format') if region == 'de-DE' else tr('Use original app formats'), type='primary'):
            if _save('region', region):
                _dismiss_format()
                st.rerun()
            st.session_state.pop('presentation_save_failed', None)
            st.error(tr('Could not save your preference. Try again.'))
        if st.button(tr('Keep current format')):
            _dismiss_format()
            st.rerun()
    prompt()
    return True


def localized_dialog(message, **options):
    """Resolve the title at invocation, including for dialogs defined in imported modules."""
    def decorate(function):
        @wraps(function)
        def open_dialog(*args, **kwargs):
            return st.dialog(tr(message), **options)(function)(*args, **kwargs)
        return open_dialog
    return decorate


def translated_tabs(names, *, key, default=None, on_change='rerun'):
    """Streamlit returns the visible tab title. Keep routing on canonical names."""
    if preferences().language == 'en':
        return st.tabs(names, default=default, key=key, on_change=on_change)
    labels = {name: tr(name) for name in names}
    reverse = {label: name for name, label in labels.items()}
    active = st.session_state.get(key, default or names[0])
    active = active if active in labels else names[0]
    st.session_state[key] = active
    display_key = key + '_localized'
    if st.session_state.get(display_key) != labels[active]:
        st.session_state[display_key] = labels[active]

    def remember():
        st.session_state[key] = reverse[st.session_state[display_key]]
        if callable(on_change):
            on_change()

    return st.tabs(list(reverse), default=labels[default] if default else None,
                   key=display_key, on_change=remember)
