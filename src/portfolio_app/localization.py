"""Presentation preferences for the local application, independent of workspaces."""
from dataclasses import dataclass
from functools import lru_cache
import gettext
import os
import re

from portfolio_app.settings import package_path, state_path
from portfolio_app.workspace.atomic_file import staged_text


@dataclass(frozen=True)
class PresentationPreferences:
    language: str = 'en'
    region: str = 'current'


@dataclass(frozen=True)
class InterfaceLanguage:
    name: str
    suggested_region: str | None = None
    guide_directory: str = ''


LANGUAGES = {
    'en': InterfaceLanguage('English', suggested_region='current'),
    'de': InterfaceLanguage('Deutsch', suggested_region='de-DE', guide_directory='de/'),
}
REGIONS = ('current', 'de-DE')


def review_enabled():
    """Include unfinished catalog entries during an explicit editorial review."""
    return os.environ.get('PORTFOLIO_LOCALIZATION_REVIEW') == '1'


def _read(field, choices, default):
    try:
        value = (state_path() / 'presentation' / field).read_text(encoding='ascii').strip()
    except (OSError, UnicodeError):
        return default
    return value if value in choices else default


def load_presentation():
    if os.environ.get('PORTFOLIO_PSEUDO_LOCALE') == '1':
        return PresentationPreferences('qps-ploc')
    return PresentationPreferences(_read('language', LANGUAGES, 'en'), _read('region', REGIONS, 'current'))


def show_demo():
    return _read('demo', ('show', 'hide'), 'show') == 'show'


def save_choice(field, value):
    choices = {'language': LANGUAGES, 'region': REGIONS, 'demo': ('show', 'hide')}
    if field not in choices or value not in choices[field]:
        raise ValueError('Invalid presentation preference')
    # Separate atomic files let concurrent language and format choices compose.
    target = state_path() / 'presentation' / field
    target.parent.mkdir(parents=True, exist_ok=True)
    with staged_text(target, lambda handle: handle.write(value + '\n'), sync=True) as staged:
        staged.replace(target)


class _DisplayTranslations(gettext.GNUTranslations):
    """gettext reserves the empty message for the header, available via info()."""
    def gettext(self, message):
        return '' if message == '' else super().gettext(message)


class PseudoTranslations(gettext.NullTranslations):
    """Expand only application copy for the synthetic localization audit."""
    _tokens = re.compile(r'(Portfolio Breakdown|ETF breakdown|Breakdown|\{[^{}]*\}|https?://[^\s)]+)')
    _letters = str.maketrans({'a': 'áá', 'e': 'ëë', 'i': 'ï', 'o': 'öö', 'u': 'ü'})

    def gettext(self, message):
        if message == '':
            return ''
        words = self._tokens.split(message)
        return '⟦' + ''.join(part if index % 2 else part.translate(self._letters)
                              for index, part in enumerate(words)) + '⟧'

    def pgettext(self, context, message):
        return self.gettext(message)

    def ngettext(self, singular, plural, n):
        return self.gettext(singular if n == 1 else plural)


@lru_cache(maxsize=2 * (len(LANGUAGES) + 1))
def catalog(language, *, drafts=False):
    if language == 'qps-ploc':
        return PseudoTranslations()
    if language == 'en':
        return gettext.NullTranslations()
    # Keep one reviewable text source in the wheel and frozen bundles.
    # Compile it once in memory without writing to installation or user folders.
    from io import BytesIO
    from babel.messages.pofile import read_po
    from babel.messages.mofile import write_mo
    if language not in LANGUAGES:
        raise ValueError('Unsupported interface language')
    with package_path('locales', language, 'LC_MESSAGES', 'portfolio.po').open('rb') as source:
        messages = read_po(source, locale=language)
    binary = BytesIO()
    write_mo(binary, messages, use_fuzzy=drafts)
    binary.seek(0)
    return _DisplayTranslations(binary)


@lru_cache(maxsize=len(LANGUAGES) + 1)
def window_control_labels(language):
    """Provide the native window labels for the active interface language."""
    translate = catalog(language).gettext
    return {key: translate(key) for key in ('Window controls', 'Toggle fullscreen (F11)', 'Windowed',
            'Fullscreen', 'Exit', 'Close Portfolio Breakdown', 'Loading is taking longer than expected.', 'Show application')}


def desktop_text(message):
    """Use the saved UI language before Streamlit or a native window exists."""
    return catalog(load_presentation().language, drafts=review_enabled()).gettext(message)


def webview_language_options():
    language = load_presentation().language
    if language == 'en':
        return {}
    from webview.localization import original_localization
    translate = catalog(language, drafts=review_enabled()).gettext
    return {'localization': {key: translate(value) for key, value in original_localization.items()}}
