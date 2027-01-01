"""Quote and conversion attribution on demand, with stable export labels."""
import re

from portfolio_app.interface.shared.language import format_message, tr
from portfolio_app.market.conversion import ConvertedSource


def describe_price_inputs(inputs):
    """Translate the labels in an option price receipt, retaining delivery names and times."""
    labels = {'Premium': tr('Premium'), 'Spot': tr('Spot'), 'Option chain': tr('Option chain'),
              'Rate': tr('Rate'), 'Dividend history': tr('Dividend history'),
              'Source not recorded': tr('Source not recorded'), 'Implied by premium': tr('Implied by premium'),
              'Chain estimate without a separate timestamp': tr('Chain estimate without a separate timestamp')}

    def field(token):
        if token.startswith('Retrieved '):
            return tr('Retrieved') + token[len('Retrieved'):]
        if token.startswith('Alternative ('):
            return tr('Alternative') + token[len('Alternative'):]
        return labels.get(token, token)

    return ' · '.join(field(token) for token in inputs.split(' · '))


def display_valuation_note(note):
    """Localize the app's warnings without rewriting a provider's explanation."""
    if not isinstance(note, str) or not note:
        return note
    rate = price = ''
    if note.endswith('Using a stale exchange rate.'):
        note = note.removesuffix('Using a stale exchange rate.').removesuffix(' ')
        rate = tr('Using a stale exchange rate.')
    if note.endswith('Using a stale price.'):
        note = note.removesuffix('Using a stale price.').removesuffix(' ')
        price = tr('Using a stale price.')
    if match := re.match(r'Missing ([A-Z]{3}/[A-Z]{3}) exchange rate(?=: |$)', note):
        note = format_message('Missing {pair} exchange rate', pair=match[1]) + note[match.end():]
    if note and (price or rate) and not note.endswith(('.', '!', '?')):
        note += '.'
    return ' '.join(filter(None, (note, price, rate)))


def _observation_status(status, label):
    if status == 'cached fallback':
        return label('Refresh failed')
    if status == 'stale':
        return label('Stale observation')
    if status == 'cached':
        return label('Cached observation')
    return ''


def _calculation(legs, label):
    """Keep the original delivery, retrieval and current status together on each leg."""
    expression = ['1'] if legs[0].inverse else []
    for leg in legs:
        if expression:
            expression.append('÷' if leg.inverse else '×')
        if leg.status == 'identity':
            expression.append('1')
            continue
        parts = [leg.label()]
        stamp = leg.source.retrieved if leg.source else leg.fetched_at
        if leg.source is None:
            parts.append(label('Source not recorded'))
        elif leg.source.fallback:
            parts.append(label('Backup source'))
        if stamp:
            parts.append(label('Retrieved') + ' ' + stamp)
        if state := _observation_status(leg.status, label):
            parts.append(state)
        expression.append(' · '.join(parts))
    return ' '.join(expression)


def describe_source(source, *, display=True, status=''):
    label = tr if display else str
    parts = []
    if isinstance(source, ConvertedSource) and source.legs:
        parts.append(_calculation(source.legs, label))
        if any(leg.status == status or (status == 'stale' and leg.status == 'cached fallback')
               for leg in source.legs):
            status = ''
    elif source:
        parts.append(source.origin)
        if source.provider not in ('local', 'calculated') and source.provider != source.origin:
            parts.append(source.provider)
        if source.fallback:
            parts.append(label('Backup source'))
        if source.retrieved:
            parts.append(label('Retrieved') + ' ' + source.retrieved)
    else:
        parts.append(label('Source not recorded'))
    if state := _observation_status(status, label):
        parts.append(state)
    return ' · '.join(parts)


def describe_rate(sources, status, *, display=True):
    """Keep entry direction and observation days for direct, inverse and cross conversions."""
    if status in ('identity', 'not_required'):
        return ''
    if sources.manual_fx:
        parts = [tr('Manually set') if display else 'Manually set']
        parts.extend(f'{base}/{quote} {day}'.strip() for base, quote, day in sources.manual_fx)
        return ' · '.join(parts)
    return describe_source(sources.fx, status=status, display=display)
