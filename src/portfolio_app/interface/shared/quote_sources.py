"""Quote and conversion attribution on demand, with stable export labels."""
from portfolio_app.interface.shared.language import tr
from portfolio_app.market.conversion import ConvertedSource


def _observation_status(status, label):
    if status == 'cached fallback':
        return label('Refresh failed')
    if status == 'stale':
        return label('Stale observation')
    if status == 'cached':
        return label('Cached observation')
    return ''


def describe_legs(source, *, display=True):
    """Keep the original delivery, retrieval and current status together on each leg."""
    label = tr if display else str
    for leg in source.legs:
        if leg.status == 'identity':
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
        if len(parts) > 1:
            yield ' · '.join(parts)


def describe_source(source, *, display=True, status=''):
    label = tr if display else str
    parts = []
    if source:
        parts.append(source.origin)
        if source.provider not in ('local', 'calculated') and source.provider != source.origin:
            parts.append(source.provider)
        if source.fallback:
            parts.append(label('Backup source'))
        if isinstance(source, ConvertedSource):
            parts.extend(describe_legs(source, display=display))
        elif source.retrieved:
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
