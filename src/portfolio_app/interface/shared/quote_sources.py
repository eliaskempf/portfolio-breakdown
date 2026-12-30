"""Quote and conversion attribution on demand, with stable export labels."""
from portfolio_app.interface.shared.language import tr
from portfolio_app.market.conversion import ConvertedSource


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
            for leg in source.legs:
                stamp = leg.source.retrieved if leg.source else leg.fetched_at
                if stamp:
                    parts.append(leg.label())
                    if leg.source and leg.source.fallback:
                        parts.append(label('Backup source'))
                    parts.append(label('Retrieved') + ' ' + stamp)
        elif source.retrieved:
            parts.append(label('Retrieved') + ' ' + source.retrieved)
    else:
        parts.append(label('Source not recorded'))
    if status == 'cached fallback':
        parts.append(label('Refresh failed'))
    elif status == 'stale':
        parts.append(label('Stale observation'))
    elif status == 'cached':
        parts.append(label('Cached observation'))
    return ' · '.join(parts)
