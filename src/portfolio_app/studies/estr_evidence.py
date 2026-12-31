"""Compatibility of separately saved €STR inputs in one study workspace."""
from bisect import bisect_left
from decimal import Decimal

from portfolio_app.market.acquisition import read_source
from portfolio_app.market.feeds import ADH_EUR, ECB_ESTR, ECB_SNAPSHOT
from portfolio_app.market.rate_evidence import can_correct
from portfolio_app.portfolio.holdings import DataError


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
    authorities = (ECB_ESTR,) if incoming_history else (ECB_ESTR, ECB_SNAPSHOT)
    for publisher in authorities:
        if after and (after.provider, after.origin) == (publisher.id, publisher.origin):
            if before is None or (before.provider in (publisher.id, ADH_EUR.id)
                                  and can_correct(before, after, publisher)):
                return
    raise DataError('The ECB rate conflicts with another saved study. Refresh the official observations.')
