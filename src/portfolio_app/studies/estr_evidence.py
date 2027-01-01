"""Compatibility of separately saved €STR inputs in one study workspace."""
from bisect import bisect_left
from decimal import Decimal

from portfolio_app.market.acquisition import read_source
from portfolio_app.market.feeds import ADH_EUR, ECB_ESTR, ECB_SNAPSHOT
from portfolio_app.market.rate_evidence import can_correct
from portfolio_app.portfolio.holdings import DataError

_OFFICIAL = {ECB_ESTR.id, ECB_SNAPSHOT.id}


def _dates(record):
    return record['rate_dates'] if 'rate_dates' in record else [record['estr_reference_date']]


def validate_confirmations(record):
    """Only earlier official deliveries of dates still in this document count."""
    if 'rate_confirmations' not in record:
        return
    data = record['rate_confirmations']
    source = read_source(record.get('rate_provenance'))
    allowed = {ECB_ESTR.id} if 'rate_dates' in record else _OFFICIAL
    dates = set(_dates(record))
    if (not source or source.origin != ECB_ESTR.origin or not isinstance(data, dict)
            or not data or not data.keys() <= allowed - {source.provider}
            or any(not isinstance(days, list) or not days or len(days) > len(dates)
                   or days != sorted(set(days)) or not set(days) <= dates for days in data.values())):
        raise ValueError('Invalid saved ECB confirmation.')


def retain_confirmations(previous, incoming):
    """Carry prior official confirmations through an equal delivery.

    The current delivery and its time remain the attribution. History has a
    single authority. Its mirrors can only extend matching intervals. In a
    snapshot, a changed value must start a new set of confirmations.
    """
    before = read_source(previous.get('rate_provenance'))
    after = read_source(incoming.get('rate_provenance'))
    if not before or not after or ('rate_dates' in incoming and after.provider == ECB_ESTR.id):
        return
    if 'estr_reference_date' in incoming and (
            previous['estr_reference_date'] != incoming['estr_reference_date']
            or previous['estr_rate'] != incoming['estr_rate']
            or ('estr_percent' in previous and Decimal(previous['estr_percent']) != Decimal(incoming['estr_percent']))):
        return
    known = previous.get('rate_confirmations', {}).copy()
    if before.provider in _OFFICIAL:
        known[before.provider] = _dates(previous)
    known.pop(after.provider, None)
    if known:
        dates = set(_dates(incoming))
        keep = {key: sorted(dates.intersection(days)) for key, days in known.items()}
        if any(keep.values()):
            incoming['rate_confirmations'] = {key: days for key, days in keep.items() if days}


def can_revise_estr(previous, day, current, *, history=False):
    """Check time and authority independently of the latest matching mirror."""
    before = read_source(previous.get('rate_provenance'))
    publishers = (ECB_ESTR,) if history else (ECB_ESTR, ECB_SNAPSHOT)
    if not current:
        return False
    for publisher in publishers:
        if (current.provider, current.origin) != (publisher.id, publisher.origin):
            continue
        if before is None:
            return True
        confirmed = {p for p, days in previous.get('rate_confirmations', {}).items() if day in days}
        if before.provider != ADH_EUR.id:
            confirmed.add(before.provider)
        return (not confirmed or publisher.id in confirmed) and can_correct(before, current, publisher)
    return False


def check_estr_pair(history, snapshot, *, incoming_history=False):
    """Keep the original documents separate. Only a publisher can revise an overlap."""
    if not history or not snapshot:
        return
    day = snapshot['estr_reference_date']
    dates = history['rate_dates']
    if not dates[0] <= day <= dates[-1]:
        return
    index = bisect_left(dates, day)
    if dates[index] != day:
        if incoming_history:
            raise DataError('The historical ECB series omits the saved reference date.')
    else:
        exact = history.get('rate_percent', {}).get(day)
        single = snapshot.get('estr_percent')
        if (snapshot['estr_rate'] == history['rates'][index]
                and (exact is None or single is None or Decimal(exact) == Decimal(single))):
            return
    prior, incoming = (snapshot, history) if incoming_history else (history, snapshot)
    before = read_source(prior.get('rate_provenance'))
    after = read_source(incoming.get('rate_provenance'))
    # Separate documents have no common sequence number to break a tie.
    ordered = not before or (after and after.request_time > before.request_time)
    if ordered and can_revise_estr(prior, day, after, history=incoming_history):
        return
    raise DataError('The ECB rate conflicts with another saved study. Refresh the official observations.')


def disputed_history_day(history, snapshot):
    """A later snapshot can invalidate one history rate or an older carry.

    Only the calculation knows whether that date is actually used. Do not
    overwrite a history with a rate taken from a different publication.
    """
    if not snapshot:
        return None
    day = snapshot['estr_reference_date']
    if day > history['rate_dates'][-1]:
        return day  # An earlier history must not carry through a known release.
    try:
        check_estr_pair(history, snapshot, incoming_history=True)
    except DataError:
        return day
    return None
