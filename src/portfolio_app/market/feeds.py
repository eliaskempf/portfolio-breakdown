"""Routing for public reference publications and explicitly selected providers.

A route can only be used for a capability and variant named here. Enrollment
is a release decision after permission, identity, parity and reliability checks.
No key, flag or availability failure overrides the compatibility list.
"""
from __future__ import annotations

from collections.abc import Callable, Hashable, Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import TypeVar

from portfolio_app.market.acquisition import (
    Attempt, Capability, Coverage, Failure, Gateway, Request, Result, Route, Source, Unavailable,
)

T = TypeVar('T')
ECB_XML = Source('ecb-xml', 'ECB', 'ecb-www')
ECB_EXR = Source('ecb-exr', 'ECB', 'ecb-data')
BUNDESBANK = Source('bundesbank-ecb', 'ECB')
FRANKFURTER = Source('frankfurter-ecb', 'ECB')
# Evaluate the two bulk formats separately. Quotas, access denials and
# recovery probes still apply to all requests to the same service.
BUNDESBANK_BASKET = Source('bundesbank-ecb-basket', 'ECB', BUNDESBANK.scope)
FRANKFURTER_BASKET = Source('frankfurter-ecb-basket', 'ECB', FRANKFURTER.scope)
NBB_STAT = Source('nbb-stat', 'ECB')
DATAHUB_ECB = Source('datahub-ecb', 'ECB', 'datahub-core')
ECB_ESTR = Source('ecb-estr', 'ECB', 'ecb-data')
ADH_EUR = Source('agent-data-hub-estr', 'ECB', 'agent-data-hub')
ECB_SNAPSHOT = Source('ecb-estr-page', 'ECB', 'ecb-www')
NY_FED = Source('ny-fed', 'New York Fed')
OFR = Source('ofr', 'New York Fed')
BOE_CSV = Source('boe-csv', 'Bank of England', 'boe')
BOE_XML = Source('boe-xml', 'Bank of England', 'boe')
TREASURY_CSV = Source('treasury-csv', 'US Treasury', 'treasury')
TREASURY_XML = Source('treasury-xml', 'US Treasury', 'treasury')
YIELDWATCH = Source('yieldwatch', 'US Treasury')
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


@dataclass(frozen=True)
class SharedDocument:
    """The same complete public file can back more than one selection."""
    variant: str
    key: Hashable
    validate: Callable
    size: Callable
    ttl: float
    refresh: bool = False


_UNSUPPORTED = Policy(())
POLICIES = {
    # Each currency uses either the single-currency or the basket readers.
    # Dated eligibility and the transfer budget are enforced per request.
    (Capability.FIXING, 'EUR'): Policy(
        (ECB_XML, ECB_EXR, BUNDESBANK, BUNDESBANK_BASKET, FRANKFURTER, FRANKFURTER_BASKET),
        (NBB_STAT, DATAHUB_ECB),
    ),
    (Capability.BENCHMARK, 'EUR'): Policy((ECB_ESTR, ADH_EUR)),
    (Capability.BENCHMARK, 'snapshot'): Policy((ECB_ESTR, ECB_SNAPSHOT, ADH_EUR)),
    (Capability.BENCHMARK, 'USD'): Policy((NY_FED, OFR)),
    (Capability.BENCHMARK, 'GBP'): Policy((BOE_CSV, BOE_XML)),
    (Capability.CURVE, 'USD'): Policy((TREASURY_CSV, TREASURY_XML, YIELDWATCH)),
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
    # iShares publishes its holdings on BlackRock. VanEck supports one
    # reviewed export without any catalogue discovery.
    **{(Capability.FUND, issuer.id): Policy((issuer,)) for issuer in ISSUERS.values() if issuer.id != 'vaneck'},
    **{(Capability.HOLDINGS, issuer.id): Policy((issuer,)) for issuer in ISSUERS.values() if issuer.id != 'ishares'},
}


class Feeds:
    """Only public publications can share this gateway across workspaces."""
    def __init__(self, gateway: Gateway, policies=None):
        self.gateway = gateway
        self.policies = dict(POLICIES if policies is None else policies)

    def read(self, capability, variant, key, basis, loaders: Mapping[Source, Callable[[], T]], *,
             validate: Callable[[T], Coverage], ttl, retry=True, pin='', **options) -> Result[T]:
        policy = self.policies.get((capability, variant), _UNSUPPORTED)
        intervals = {GOLD_API: 30., OFR: 86400.}
        one_attempt = {GOLD_API, OFR, ADH_EUR, NBB_STAT, DATAHUB_ECB}
        routes = [Route(source, loaders[source], retry and source not in one_attempt,
                        minimum_interval=intervals.get(source, 0.))
                  for source in policy.active if source in loaders]
        # Check enrollment for the requested variant first. Share only the
        # raw, validated delivery, never its caller-specific projection.
        if isinstance(key, SharedDocument):
            if not pin or len(loaders) != 1:
                raise ValueError('A shared publication requires one pinned delivery.')
            validate, ttl = key.validate, key.ttl
            options.update(size=key.size, project=None, refresh=key.refresh)
            variant, key = key.variant, key.key
        request = Request(capability, (variant, key), basis, pin)
        return self.gateway.acquire(request, routes, validate=validate, ttl=ttl, **options)

    def select(self, capability, variant, basis, publications, *, validate, select,
               ttl, size, timeout=40., pin='', project=None, lifetimes=None, prior_editions=None):
        """Select from complete publications with different request granularity.

        For example, an annual conversion can use a bulk file or a single
        currency mirror. Coalesce on the actual file, then require *one* file
        to satisfy the entire calculation. Missing coverage for one consumer
        must not invalidate that document for others.
        """
        eligible = [s for s in self.policies.get((capability, variant), _UNSUPPORTED).active
                    if s in publications and (not pin or s.id == pin)]
        deadline = self.gateway.clock() + min(60., timeout)
        attempts, failures = 3, []
        for i, source in enumerate(eligible):
            left = deadline - self.gateway.clock()
            if left < .1 or attempts <= 0:
                failures.append(Attempt(source.id, Failure.BUDGET, True))
                break
            key, load = publications[source]
            slots = min(attempts, len(eligible) - i)
            lifetime = (lifetimes or {}).get(source, ttl)
            document = None
            if prior_editions and source in prior_editions:
                prior, covers = prior_editions[source]
                document = self.gateway.earlier_edition(
                    Request(capability, (variant, key), basis), source, lifetime,
                    earlier=(variant, prior), covers=covers)
                left = deadline - self.gateway.clock()
                if left < .1:
                    failures.append(Attempt(source.id, Failure.BUDGET, True))
                    break
            if document is None:
                document = self.read(
                    capability, variant, key, basis, {source: load}, validate=validate, pin=source.id,
                    ttl=lifetime, size=size, project=project,
                    timeout=left / slots, max_attempts=attempts - slots + 1)
            attempts -= sum(not f.suppressed for f in document.failures)
            if document.value is not None:
                attempts -= int(not document.cached)
                try:
                    value, coverage = select(source, document)
                except Unavailable as exc:
                    failures.extend(document.failures)
                    failures.append(Attempt(source.id, exc.reason, document.cached))
                    continue
                origin = replace(document.source, coverage=coverage,
                                 fallback=failures[0].reason if failures else document.source.fallback)
                return replace(document, value=value, source=origin, failures=(*failures, *document.failures))
            failures.extend(document.failures)
        return Result(failures=tuple(failures) or (Attempt(pin, Failure.UNSUPPORTED),))


@lru_cache(maxsize=1)
def _public(admission):
    return Feeds(Gateway(admission=admission, entries=64, max_bytes=64 * 1024**2))


def public_feeds():
    from portfolio_app.market.service import _ADMISSION
    return _public(_ADMISSION)
