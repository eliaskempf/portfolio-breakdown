"""Routing for public reference publications and explicitly selected providers.

A route can only be used for a capability and variant named here. Enrollment
is a release decision after permission, identity, parity and reliability checks.
No key, flag or availability failure overrides the compatibility list.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import TypeVar

from portfolio_app.market.acquisition import Capability, Coverage, Gateway, Request, Result, Route, Source

T = TypeVar('T')
ECB_XML = Source('ecb-xml', 'ECB')
ECB_EXR = Source('ecb-exr', 'ECB', 'ecb-data')
ECB_ESTR = Source('ecb-estr', 'ECB', 'ecb-data')
ECB_SNAPSHOT = Source('ecb-estr-page', 'ECB')
NY_FED = Source('ny-fed', 'New York Fed')
OFR = Source('ofr', 'New York Fed')
BOE_CSV = Source('boe-csv', 'Bank of England', 'boe')
BOE_XML = Source('boe-xml', 'Bank of England', 'boe')
TREASURY_CSV = Source('treasury-csv', 'US Treasury', 'treasury')
TREASURY_XML = Source('treasury-xml', 'US Treasury', 'treasury')
GOLD_API = Source('gold-api', 'Gold API')
METALCHARTS = Source('metalcharts', 'MetalCharts')
GOLDPRICE = Source('goldprice', 'Goldprice')
ESMA = Source('firds', 'ESMA')
INSIDER = Source('insider', 'Business Insider Markets')
OPENFIGI = Source('openfigi', 'OpenFIGI')
EUREX = Source('eurex', 'Eurex')
EUREX_WIDGET = Source('eurex-widget', 'Eurex via FactSet')
IBKR_TABLE = Source('ibkr-table', 'Interactive Brokers')
ISSUERS = {
    'www.ishares.com': Source('ishares', 'iShares', 'blackrock'),
    'www.blackrock.com': Source('blackrock', 'BlackRock'),
    'www.ssga.com': Source('ssga', 'State Street'),
    'etf.dws.com': Source('dws', 'Xtrackers'),
    'www.amundietf.lu': Source('amundi', 'Amundi'),
    'www.vanguard.co.uk': Source('vanguard', 'Vanguard'),
    'www.vaneck.com': Source('vaneck', 'VanEck'),
}


@dataclass(frozen=True)
class Policy:
    active: tuple[Source, ...]
    candidates: tuple[Source, ...] = ()


POLICIES = {
    (Capability.FIXING, 'EUR'): Policy((ECB_XML,), (ECB_EXR,)),
    (Capability.BENCHMARK, 'EUR'): Policy((ECB_ESTR,)),
    (Capability.BENCHMARK, 'snapshot'): Policy((ECB_SNAPSHOT,), (ECB_ESTR,)),
    (Capability.BENCHMARK, 'USD'): Policy((NY_FED,), (OFR,)),
    (Capability.BENCHMARK, 'GBP'): Policy((BOE_CSV,), (BOE_XML,)),
    (Capability.CURVE, 'USD'): Policy((TREASURY_CSV,), (TREASURY_XML,)),
    (Capability.METAL, 'XAU'): Policy((GOLD_API,), (METALCHARTS,)),
    **{(Capability.METAL, symbol): Policy((GOLD_API,)) for symbol in ('XAG', 'XPT', 'XPD')},
    # A delayed spot is a different observation. Automatic live-to-delayed
    # substitution would change valuation semantics.
    (Capability.METAL, 'delayed'): Policy((), (GOLDPRICE,)),
    (Capability.IDENTIFIERS, 'suggestions'): Policy((INSIDER,)),
    (Capability.IDENTIFIERS, 'verify'): Policy((), (OPENFIGI,)),
    (Capability.REGISTER, 'fund-policy'): Policy((ESMA,)),
    (Capability.PRODUCT, 'EUREX'): Policy((EUREX,)),
    (Capability.SETTLEMENT, 'EUREX'): Policy((EUREX,)),
    (Capability.DELAYED, 'EUREX'): Policy((EUREX_WIDGET,)),
    (Capability.MARGIN, 'IBKR'): Policy((IBKR_TABLE,)),
    **{(cap, issuer.id): Policy((issuer,)) for issuer in ISSUERS.values()
       for cap in (Capability.FUND, Capability.HOLDINGS)},
}


class Feeds:
    """Only public publications can share this gateway across workspaces."""
    def __init__(self, gateway: Gateway, policies=None):
        self.gateway = gateway
        self.policies = dict(POLICIES if policies is None else policies)

    def read(self, capability, variant, key, basis, loaders: Mapping[Source, Callable[[], T]], *,
             validate: Callable[[T], Coverage], ttl, retry=True, pin='', **options) -> Result[T]:
        policy = self.policies[capability, variant]
        routes = [Route(source, loaders[source], retry) for source in policy.active if source in loaders]
        request = Request(capability, (variant, key), basis, pin)
        return self.gateway.acquire(request, routes, validate=validate, ttl=ttl, **options)


@lru_cache(maxsize=1)
def _public(admission):
    return Feeds(Gateway(admission=admission, entries=64, max_bytes=48 * 1024**2))


def public_feeds():
    from portfolio_app.market.service import _ADMISSION
    return _public(_ADMISSION)
