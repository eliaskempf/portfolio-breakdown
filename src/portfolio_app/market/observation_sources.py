"""Match legacy observation text against exact public labels before reuse."""
from portfolio_app.market.acquisition import Capability
from portfolio_app.market.service import YAHOO, listed_sources


_SUFFIX = {'price': ' Close, split normalization reversed', 'fx': ' historical FX'}


def observation_label(kind, provider, origin):
    publisher = 'Yahoo' if (provider, origin) == (YAHOO.id, YAHOO.origin) else f'{origin} ({provider})'
    return publisher + _SUFFIX[kind]


def saved_origin(kind, text):
    """Never infer a publisher from a free-form suffix or a user-entered note."""
    capability = Capability.FX if kind == 'fx' else Capability.ACTIONS
    for delivery in (YAHOO, *listed_sources(capability)):
        label = observation_label(kind, delivery.id, delivery.origin)
        if label == text:
            if kind == 'fx':
                return label
            return YAHOO.origin if delivery == YAHOO else label.removesuffix(_SUFFIX[kind])
    return ''
