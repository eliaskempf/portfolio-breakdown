"""Directional changes retain numeric source values for calculations and sorting."""
from math import isfinite
from portfolio_app.interface.shared.language import preferences, tr
from portfolio_app.localization import catalog


def _magnitude(value):
    if preferences().region == 'de-DE':
        from babel.numbers import format_decimal
        return format_decimal(f'{abs(value):.2f}', format='#,##0.00', locale='de_DE')
    return f'{abs(value):,.2f}'


def percentage(value, digits=1):
    """A plain percentage, supplied in percentage points."""
    text = f'{value:.{digits}f}'
    return text.replace('.', ',') + ' %' if preferences().region == 'de-DE' else text + '%'


def return_percent(value) -> str:
    if value is None or not isfinite(value):
        return '—'
    direction = '▲ ' if value > 0 else '▼ ' if value < 0 else ''
    suffix = ' %' if preferences().region == 'de-DE' else '%'
    return direction + _magnitude(value) + suffix


def signed_number(value, *, suffix='') -> str:
    if value is None or not isfinite(value):
        return '—'
    sign = '+' if value > 0 else '-' if value < 0 else ''
    if suffix == '%' and preferences().region == 'de-DE':
        suffix = ' %'
    return sign + _magnitude(value) + suffix


def signed_percent(value) -> str:
    return signed_number(value, suffix='%')


def return_metric(value, *, cash_balance=False) -> str:
    """Headline and detail return status; a finite percentage always takes precedence."""
    if value is not None and isfinite(value):
        return return_percent(value)
    return tr('N/A · Cash balance') if cash_balance else tr('Unavailable')


def annualized_qualifiers(value: float | None, days: int, estimated: bool) -> str:
    """Qualify the annualized rate only when the headline can display it."""
    if value is None or not isfinite(value):
        return ''
    text = ''
    if 0 < days < 365:
        text = catalog(preferences().language).ngettext(
            ' Annualized from a short interval of {days} day.',
            ' Annualized from a short interval of {days} days.', days).format(days=days)
    if estimated:
        text += tr(' Estimated return uses supplied estimates in dated transaction inputs.')
    return text


def change_columns(frame, *, percent=(), points=()):
    """Style changes without converting numeric columns to sortable strings."""
    formats = {key: return_percent for key in percent if key in frame}
    formats.update({key: signed_number for key in points if key in frame})
    return frame.style.format(formats) if formats else frame
