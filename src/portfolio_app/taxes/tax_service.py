"""Prepare tax candidates and results without Streamlit or portfolio mutations."""
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto
from hashlib import sha256
from types import MappingProxyType
from typing import NamedTuple
import json

from portfolio_app.taxes.tax_history import project_holdings, depot_key, TaxHolding
from portfolio_app.taxes.tax_evidence import prepare_inputs
from portfolio_app.taxes.vorabpauschale import TaxLot, calculate_fund, estimate_tax, ZERO


@dataclass(frozen=True)
class Candidate:
    instrument: str
    depot: str
    name: str
    account: str
    ticker: str
    holding: TaxHolding
    is_fund: bool
    current_price: Decimal | None = None
    quote_date: str = ''
    isin: str = ''
    account_scope: tuple[str, str] | str = ''

    @property
    def key(self):
        return sha256(json.dumps((self.instrument, self.depot)).encode()).hexdigest()

    @property
    def label(self):
        return f'{self.name} · {self.account}'


def candidates(holdings, journal, as_of, funds=(), valued=None):
    """Include zero/closed positions. Current-value filters never define tax scope."""
    from portfolio_app.market.instruments import CATALOG_BY_TICKER, valid_isin
    rows = holdings.to_dict('records')
    identities = {r['id']: r.get('isin') or r['id'] for r in rows}
    by_position = {r['position_id']: r for r in rows}
    books = tuple(journal.securities) if journal else ()
    account_names = {a.id: a.name for a in journal.accounts} if journal else {}
    # An explicit custody identity wins over a display account. Keep distinct
    # account IDs apart even if their readable broker names happen to match.
    depots = {b.position_id: (b.custody_id or b.account_id or
              ('label:'+by_position[b.position_id]['account'] if b.position_id in by_position and by_position[b.position_id].get('account') else depot_key(b))) for b in books}
    projected = project_holdings(books, as_of, identities, depots)
    grouped = {(h.instrument, h.depot): h for h in projected}
    owners = {b.position_id: b for b in books}
    for row in rows:
        key = identities[row['id']], depots.get(row['position_id'], 'label:'+row['account'] if row.get('account') else 'position:'+row['position_id'])
        if key not in grouped:
            grouped[key] = TaxHolding(*key, (row['position_id'],), (), ('Applied ownership history missing',))
        elif row['position_id'] not in grouped[key].positions:
            from dataclasses import replace
            old = grouped[key]
            grouped[key] = replace(old, positions=(*old.positions, row['position_id']),
                                   issues=(*old.issues, 'Applied ownership history missing'))
    known_isins = {f.isin for f in funds}
    # Resolve a missing ISIN only via an unambiguous exact listing. Do not
    # change depot grouping or the keys of existing year-specific overrides.
    listing_ids = {}
    for fund in funds:
        if fund.proxy_source or fund.provider == 'manual':
            continue
        for ticker in fund.tickers:
            if ticker:
                listing_ids.setdefault(ticker, set()).add(fund.isin)
    values = {} if valued is None else {r['position_id']: r for r in valued.to_dict('records')}
    result = []
    for (instrument, depot), holding in grouped.items():
        members = [by_position[p] for p in holding.positions if p in by_position]
        row = members[0] if members else {}
        listing = CATALOG_BY_TICKER.get(row.get('ticker', ''))
        kind = row.get('instrument_type', '')
        ids = set(listing_ids.get(row.get('ticker'), ()))
        if listing and listing.isin:
            ids.add(listing.isin)
        explicit = row.get('isin') if row else instrument
        isin = valid_isin(explicit or (next(iter(ids)) if len(ids) == 1 else ''))
        is_fund = kind == 'etf' or instrument in known_isins or isin in known_isins or bool(listing and listing.kind == 'ETF')
        if kind in ('crypto', 'etc', 'physical', 'future'):
            continue
        book = next((owners[p] for p in holding.positions if p in owners), None)
        scope = (book.account_scope if book else None) or row.get('account', '')
        account = account_names.get(book.account_id, '') if book else ''
        account = account or row.get('account') or 'Unassigned account'
        current = values.get(row.get('position_id'), {})
        price = current.get('current_price')
        current_price = None
        if current.get('quote_currency') == 'EUR' and price is not None:
            try:
                numeric = Decimal(str(price))
                if numeric.is_finite() and numeric > 0:
                    current_price = numeric
            except ArithmeticError:
                pass
        result.append(Candidate(instrument, depot, row.get('name') or 'Unlinked investment fund', account,
                                row.get('ticker', ''), holding, is_fund, current_price,
                                str(current.get('price_observed_at', ''))[:10], isin, scope))
    return tuple(result)


def index_observations(observations):
    from collections import defaultdict
    from portfolio_app.performance.history_observations import active_observations
    result = defaultdict(list)
    for observation in active_observations(observations):
        if observation.kind == 'price' and observation.currency == 'EUR' and observation.side == 'close':
            result[observation.subject].append(observation)
    return MappingProxyType({subject: tuple(prices) for subject, prices in result.items()})


def observation_market(candidate, observations, year, as_of):
    """Reuse EUR dated closes, without treating observed absence as distributions."""
    indexed = observations if isinstance(observations, Mapping) else index_observations(observations)
    prices = sorted((o for p in candidate.holding.positions for o in indexed.get(p, ())
                     if f'{year}-01-01' <= o.date <= as_of), key=lambda o: o.date)
    # A depot can group several positions in one share class. Do not mix
    # explicit listings. Older observations and manual closes can be untagged.
    listing = candidate.ticker.upper()
    if not listing:
        known = {o.listing.upper() for o in prices if o.listing}
        if len(known) == 1:
            listing, = known
    prices = [o for o in prices if not o.listing or o.listing.upper() == listing]
    if not prices:
        return {}
    def normalized(observation):
        amount = observation.amount
        for day, ratio in candidate.holding.splits:
            if day > observation.date:
                amount /= ratio
        return str(amount)
    first, last = prices[0], prices[-1]
    def endpoint(observation):
        # Two positions can disagree on a day's close. The order of the
        # journal must not silently decide which amount is taxable.
        if any(o.date == observation.date and o.amount != observation.amount for o in prices):
            return None
        return normalized(observation)
    def evidence(observation):
        from portfolio_app.market.observation_sources import saved_origin
        # Two positions can agree on the amount but have different sources.
        # Do not let their ordering determine the publisher named in exports.
        day = [row for row in prices if row.date == observation.date]
        listings = {row.listing for row in day}
        labels = {row.source for row in day}
        return {'listing': observation.listing if len(listings) == 1 else '',
                'origin': saved_origin('price', observation.source) if len(labels) == 1 else '',
                'manual': all(s == 'manual' or s.startswith('manual: ') for s in labels)}
    return {'start_price': endpoint(first) if first.date <= f'{year}-01-10' else None,
            'end_price': endpoint(last) if (date.fromisoformat(as_of)-date.fromisoformat(last.date)).days <= 10 else None,
            'start_date': first.date, 'end_date': last.date,
            'recorded_sources': {'start_price': evidence(first), 'end_price': evidence(last)},
            'source': 'Recorded EUR price observations', 'splits': [(d, str(r)) for d, r in candidate.holding.splits]}


def result_for(candidate, year, manual, market, *, forecast=False, override=None, fingerprint=''):
    inputs = prepare_inputs(year, manual, market, forecast=forecast,
                            current_price=candidate.current_price if forecast else None)
    issues = list(candidate.holding.issues)
    lots = candidate.holding.lots
    if override:
        if override.get('fingerprint') != fingerprint:
            issues.append('Reviewed remaining lots are stale; review changed history')
        elif not any('Unsupported' in s or 'tax review' in s or 'split' in s.lower() for s in issues):
            lots = tuple(TaxLot(Decimal(l['quantity']), l.get('acquired')) for l in override['lots'])
            issues = []
    if not candidate.is_fund and not manual.get('is_fund'):
        issues.append('Investment-fund status needs review')
    provider_splits = tuple((day, Decimal(ratio)) for day, ratio in market.get('splits', ()))
    relevant = lambda events: tuple((day, ratio) for day, ratio in events
        if f'{year}-01-01' <= day <= f'{year}-12-31'
        and any(l.quantity and (not l.acquired or l.acquired < day) for l in lots))
    if relevant(provider_splits) != relevant(candidate.holding.splits):
        # Manual EUR prices/distributions may use the reviewed ending share unit.
        if not manual.get('split_units_reviewed'):
            issues.append('Reconcile split quantities and per-share input units')
    return inputs, calculate_fund(inputs, lots, ownership_issues=issues), lots


# Explicit German tax categories only. A holdings snapshot's asset_class,
# including its default 'equity', is never evidence of Teilfreistellung.
_TAX_RATES = {'Aktienfonds': Decimal('.30'), 'Mischfonds': Decimal('.15'),
              'Immobilienfonds': Decimal('.60'), 'Auslands-Immobilienfonds': Decimal('.80'),
              'Keine Teilfreistellung': ZERO}


def issuer_profiles(funds):
    profiles = {}
    for fund in funds:
        if fund.proxy_source or fund.provider == 'manual':
            continue
        entry = fund.summaries.get('share_class')
        if not isinstance(entry, dict) or entry.get('isin') != fund.isin:
            continue
        try:
            checked = date.fromisoformat(entry['as_of'])
        except (KeyError, ValueError, TypeError):
            continue
        if checked <= date.today() and str(entry.get('source')).startswith('https://'):
            profiles[fund.isin] = entry
    return profiles


class PolicyOrigin(Enum):
    """Transient evidence type. A source URL alone cannot establish provenance."""
    PROFILE = auto()
    FEE_OVERRIDE = auto()
    FIRDS = auto()


class PolicyEntry(NamedTuple):
    policy: str
    day: str
    source: str
    origin: PolicyOrigin = PolicyOrigin.PROFILE


def distribution_evidence(candidate, market, overrides=None, *, year=None, reference=None, profile=None):
    """Resolve policy and tax class independently. Manual tax modes win in prepare_inputs."""
    from portfolio_app.analytics.fundamentals import PUBLIC_FEES
    from portfolio_app.taxes.firds import archive_url
    overrides = overrides or {}
    isin = candidate.isin or candidate.instrument
    override = overrides.get('isin:'+isin) or overrides.get('ticker:'+candidate.ticker)
    fee = override or PUBLIC_FEES.get(isin)
    profile = profile or {}
    category = profile.get('german_tax_category')
    if isinstance(category, str) and category in _TAX_RATES:
        market = dict(market, exemption=_TAX_RATES[category], exemption_source=profile['source'],
                      exemption_checked=profile['as_of'])
    sources = []
    if fee and fee.accumulating:
        origin = PolicyOrigin.FEE_OVERRIDE if override else PolicyOrigin.PROFILE
        sources.append(PolicyEntry('Accumulating', fee.verified_on, fee.source, origin))
    if profile.get('policy') in ('Accumulating', 'Distributing'):
        sources.append(PolicyEntry(profile['policy'], profile['as_of'], profile['source']))
    if reference and reference.as_of:
        policy = reference.policies.get(isin)
        if policy and policy != 'Unknown':
            sources.append(PolicyEntry(policy, reference.as_of.isoformat(), archive_url(reference.as_of),
                                       PolicyOrigin.FIRDS))
    if not sources:
        return market
    # Same-year observations take precedence over a later or older profile.
    # A mixed class can pay out. Only an unambiguous accumulating class gives zero.
    applicable = [s for s in sources if s.day[:4] == str(year)] or sources
    choice = applicable[0]
    if choice.policy == 'Conflict' or any(s.policy != choice.policy for s in applicable):
        return dict(market, distribution_policy='Conflict', conflicting_sources=applicable)
    return dict(market, distribution_policy=choice.policy, distribution_source=choice.source,
                distribution_verified_on=choice.day, distribution_origin=choice.origin,
                policy_assumed=bool(year and choice.day[:4] != str(year)))


def combined(results, allowance=ZERO, church_rate=ZERO):
    available = [r for r in results if r.gross is not None]
    gross = sum((r.gross for r in available), ZERO)
    tax = estimate_tax(sum((r.taxable for r in available), ZERO), allowance, church_rate)
    return gross, tax, len(available), len(results)
