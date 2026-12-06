"""Resolve a selected Exposure identity against dated whole-fund holdings."""
from bisect import bisect_right
from collections import OrderedDict
from datetime import date
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pandas as pd
import yaml

from portfolio_app.exposure.stock_contribution import MAX_WEIGHT_AGE, Source, Weight
from portfolio_app.funds.constituents import text
from portfolio_app.funds.etf import constituent_resolver, group_fund_positions, matching_fund, validate_constituents
from portfolio_app.market.instruments import CATALOG_BY_TICKER, catalog_search
from portfolio_app.portfolio.holdings import DataError


def physical_equity(fund):
    return ((fund.equity_fund or fund.asset_class == 'equity') and not fund.proxy_source
            and fund.breakdown_basis == 'holdings' and fund.replication in ('', 'physical'))


# Other constituent metadata (country, duration, sector, etc.) is not consumed
# by the historical stock projection or the common constituent validator.
_ARCHIVE_COLUMNS = frozenset(('constituent_id', 'name', 'isin', 'ticker', 'weight', 'instrument_type',
                              'analysis_asset_id', 'analysis_asset_name', 'company_asset_id', 'yahoo_ticker'))


class ContributionArchive:
    """Bounded, session-owned cache of verified holding files, shared across stocks and periods."""

    def __init__(self, budget=48 * 1024 * 1024):
        self.budget = budget
        self._size = 0
        self._frames = OrderedDict()
        self._projections = OrderedDict()
        self._manifests = OrderedDict()

    def manifest(self, path, expected_revision):
        # Parse only a byte-for-byte identical revision once.
        content = path.read_bytes()
        previous = self._manifests.get(path)
        if previous is None or previous[0] != content:
            try:
                document = yaml.safe_load(content)
            except yaml.YAMLError as exc:
                raise DataError('Invalid ETF manifest for historical holdings.') from exc
            previous = (content, document, sha256(content).hexdigest())
            self._manifests[path] = previous
        self._manifests.move_to_end(path)
        if len(self._manifests) > 8:
            self._manifests.popitem(last=False)
        if expected_revision and previous[2] != expected_revision:
            raise DataError('Fund holdings changed. Reopen Exposure to use the latest breakdown.')
        return previous[1]

    def project(self, path, digest, project, scope=None):
        """Keep small per-stock weights even when the underlying frames exceed the budget."""
        try:
            content = path.read_bytes()
        except FileNotFoundError:
            return None
        if sha256(content).hexdigest() != digest:
            return None
        key = scope, digest
        if key in self._projections:
            self._projections.move_to_end(key)
            return self._projections[key]
        frame = self._validated_frame(content, digest)
        if frame is None:
            return None
        weights = project(frame)
        if scope is not None and (weights is None or len(weights) <= 16):
            self._projections[key] = weights
            if len(self._projections) > 8192:
                self._projections.popitem(last=False)
        return weights

    def _validated_frame(self, content, digest):
        if digest in self._frames:
            self._frames.move_to_end(digest)
            return self._frames[digest][0]
        try:
            frame = pd.read_csv(BytesIO(content), usecols=_ARCHIVE_COLUMNS.__contains__, dtype=str, keep_default_na=False)
            frame = validate_constituents(frame)
        except ValueError:
            # Even a checksum-matching document can be malformed. Its date must
            # interrupt any earlier weight until the next valid disclosure.
            return None
        size = int(frame.memory_usage(deep=True).sum())
        if size <= self.budget:
            while self._size + size > self.budget:
                self._size -= self._frames.popitem(last=False)[1][1]
            self._frames[digest] = frame, size
            self._size += size
        return frame


def dated_weights(fund, start, end, project, archive, scope=None):
    weights = {fund.as_of: project(fund.constituents) if physical_equity(fund) else None}
    if not fund.manifest_path:
        return weights
    raw = archive.manifest(fund.manifest_path, fund.manifest_revision)
    if not isinstance(raw, dict) or raw.get('isin', '').upper() != fund.isin or str(raw.get('as_of')) != str(fund.as_of):
        raise DataError('Fund holdings changed. Reopen Exposure to use the latest breakdown.')
    if fund.holdings_revision:
        current = fund.manifest_path.parent / raw['holdings_file']
        try:
            revision = sha256(current.read_bytes()).hexdigest()
        except FileNotFoundError:
            revision = None
        if revision != fund.holdings_revision:
            raise DataError('Fund holdings changed. Reopen Exposure to use the latest breakdown.')
    history = raw.get('holdings_history', {})
    if not isinstance(history, dict):
        raise DataError('Invalid dated holdings index.')
    for day, entry in history.items():
        stamp = date.fromisoformat(str(day))
        if stamp >= fund.as_of or not start - MAX_WEIGHT_AGE <= stamp <= end:
            continue
        weights[stamp] = None
        if not isinstance(entry, dict):
            continue
        if entry.get('physical') is True and entry.get('equity') is True:
            name = entry.get('file')
            if not isinstance(name, str) or Path(name).name != name:
                raise DataError('Invalid historical fund holdings reference.')
            weights[stamp] = archive.project(fund.manifest_path.parent / name, entry.get('sha256'), project, scope)
    return weights


def contribution_sources(asset, selected, holdings, funds, start, end, *, companies=False, identities=None, archive=None, first_purchases=None):
    """Use the selected source scope, including funds that have since sold the stock."""
    archive = archive if archive is not None else ContributionArchive()
    resolve = constituent_resolver(holdings)
    identities = identities or {}

    def company(key, isin):
        security = 'security:' + isin if isin else 'instrument:' + key
        return identities.get(security, security)

    def direct_key(row):
        return text(row.get('analysis_asset_id')) or (
            company(row['id'], row.get('isin', '')) if companies else row['id'])

    # Reuse a held listing only for the same instrument type and security.
    listings = {(row.instrument_type, row.isin): row.ticker for row in holdings.itertuples()
                if getattr(row, 'instrument_type', '') in ('equity', 'etf') and row.isin and row.ticker}

    # Issuer-local symbols can collide across exchanges. Only a matching security ID
    # and full name can corroborate an ISIN-less row against a held stock listing.
    held_by_identity = {}
    for row in holdings.itertuples():
        if getattr(row, 'instrument_type', '') == 'equity' and row.ticker:
            held_by_identity.setdefault((row.id, row.name.strip().casefold()), set()).add(row.ticker)

    def listing_for(isin, kind):
        if not isin:
            return ''
        key = kind, isin
        if key not in listings:
            # Unknown stock listings are resolved only when a dated return is needed.
            fallback = 'isin:' + isin if kind == 'equity' else ''
            listings[key] = next((r.ticker for r in catalog_search(isin)
                                  if r.isin == isin and r.kind == kind.upper()), fallback)
        return listings[key]

    def direct_member(row):
        kind = text(row.get('instrument_type'))
        # Assets can already have established stock identity from an ETF row even when
        # a legacy direct listing lacks an explicit type. A fund is never its own stock.
        if direct_key(row) != asset:
            return False
        return kind == 'equity' or (not companies and kind in ('', 'unknown') and matching_fund(row, funds) is None)

    direct_members = [r for r in holdings.to_dict('records') if direct_member(r)]
    isins = {r['isin'] for r in direct_members if r.get('isin')}
    tickers = {r['ticker'] for r in direct_members if r.get('ticker')}
    ids = {asset, *(r['id'] for r in direct_members)}
    if companies:
        for reference in (asset, *(k for k, v in identities.items() if v == asset)):
            kind, _, key = reference.partition(':')
            if kind == 'security':
                isins.add(key)
            elif kind == 'instrument':
                ids.add(key)
    # A provider may rename its row or reuse its ID for a different security.
    # Carry the stock's verified ISIN across dates and funds only when current
    # snapshots agree on its analytical identity (including explicit separations).
    def current_identity(item):
        return text(item.get('analysis_asset_id')) or (
            company(item['constituent_id'], item['isin']) if companies else resolve(item)[0])

    linked_isins = set()
    for fund in funds:
        rows = fund.constituents
        candidates = rows.constituent_id.isin(ids) | rows['isin'].isin(isins) | rows.ticker.isin(tickers)
        for column in ('analysis_asset_id', 'company_asset_id'):
            if column in rows:
                candidates |= rows[column].eq(asset)
        for item in rows.loc[candidates & rows['isin'].ne('')].to_dict('records'):
            if current_identity(item) == asset:
                linked_isins.add(item['isin'])
    linked_isins.discard('')
    if linked_isins:
        for fund in funds:
            for item in fund.constituents.loc[fund.constituents['isin'].isin(linked_isins)].to_dict('records'):
                if current_identity(item) != asset:
                    linked_isins.discard(item['isin'])
    isins.update(linked_isins)
    sources = []
    histories = {}
    identity_revision = None
    positions = selected.to_dict('records')
    fund_starts = {}
    if first_purchases is not None:
        for fund, members in zip(funds, group_fund_positions(funds, positions)):
            fund_starts[fund.isin] = min((first_purchases.get(p['position_id'], end) for p in members), default=end)
    for position in positions:
        if position.get('exposure_kind') == 'non_equity':
            continue
        ticker = text(position.get('ticker'))
        if direct_member(position):
            sources.append(Source(position['position_id'], ticker or listing_for(text(position.get('isin')), 'equity')))
            continue
        fund = matching_fund(position, funds)
        if fund is None or not physical_equity(fund):
            continue
        if fund.isin not in histories:
            # Merge choices belong to this particular security/fund. Never use
            # one merged share class's return for another class or for an ADR.
            current = {row.constituent_id: (row.isin, text(getattr(row, 'analysis_asset_id', '')))
                       for row in fund.constituents.itertuples()}

            member_ids = ids.union(key for key, (_, link) in current.items() if link == asset)
            member_isins = isins.union(isin for isin, link in current.values() if isin and link == asset)

            def share_class(key, isin):
                return ('isin', isin) if isin else ('constituent', key)

            current_rows = fund.constituents
            candidates = (current_rows.constituent_id.isin(member_ids) | current_rows['isin'].isin(member_isins)
                          | current_rows.ticker.isin(tickers))
            if 'company_asset_id' in current_rows:
                candidates |= current_rows.company_asset_id.eq(asset)
            known_classes = {share_class(row['constituent_id'], row['isin'])
                             for row in current_rows.loc[candidates].to_dict('records')
                             if row.get('instrument_type') in (None, '', 'equity') and row['weight']
                             and current_identity(row) == asset}

            def project(frame):
                weights = []
                disclosed_classes = set()
                match = (frame.constituent_id.isin(member_ids) | frame['isin'].isin(member_isins) |
                         frame.ticker.isin(tickers))
                if 'company_asset_id' in frame:
                    match |= frame.company_asset_id.eq(asset)
                for item in frame.loc[match].to_dict('records'):
                    if item.get('instrument_type') not in (None, '', 'equity'):
                        continue
                    key, isin = item['constituent_id'], item['isin']
                    current_isin, link = current.get(key, ('', ''))
                    if isin and current_isin and isin != current_isin and isin not in linked_isins:
                        continue
                    if isin and key in ids and member_isins and isin not in member_isins:
                        continue
                    identity = link if current_isin == isin else ''
                    if not identity and isin in linked_isins:
                        identity = asset
                    if not identity:
                        identity = company(key, isin) if companies else resolve(item)[0]
                    if identity != asset:
                        continue
                    # A fund's local ticker can name another security on the price feed.
                    # Known ISINs use the held listing, catalogue, or a deferred verified lookup.
                    disclosed_classes.add(share_class(key, isin))
                    if not item['weight']:
                        continue
                    symbol = listing_for(isin, 'equity') if isin else text(item.get('yahoo_ticker')).strip().upper()
                    if not symbol and not isin:
                        held_symbols = held_by_identity.get((key, item['name'].strip().casefold()), ())
                        if len(held_symbols) == 1:
                            symbol = next(iter(held_symbols))
                        elif item['ticker']:
                            symbol = 'local:' + item['ticker']
                    weights.append(Weight(symbol, item['weight']))
                if weights and (len(known_classes) <= 1 or known_classes <= disclosed_classes):
                    return tuple(weights)
                # A nested fund or unidentified security can contain the stock.
                kinds = frame.get('instrument_type')
                exhaustive = kinds is None or not kinds.isin(('etf', 'unknown')).any()
                if exhaustive and frame.weight.sum() >= 1 - 1e-12:
                    return tuple(weights)
                return None

            scope = None
            if fund.manifest_path:
                if identity_revision is None:
                    # Include the complete resolver inputs, reviewed links and current fund
                    # metadata. Historical weights depend on those identities across funds.
                    from portfolio_app.exposure.exposure_workspace import analytical_signature
                    inputs = holdings if holdings.index.is_unique else holdings.reset_index(drop=True)
                    identity_revision = analytical_signature(inputs, funds, identities, companies)
                scope = (identity_revision, asset, fund.isin)
            first = fund_starts.get(fund.isin, start)
            weights = dated_weights(fund, first, end, project, archive, scope)
            histories[fund.isin] = weights, sorted(weights)
        weights, dates = histories[fund.isin]
        # Include current holders even when the latest disclosure cannot price the
        # requested period. Former holders need a dated weight in this position's window.
        if not weights[fund.as_of]:
            first = start if first_purchases is None else first_purchases.get(position['position_id'], end)
            previous = bisect_right(dates, first) - 1
            carried = previous >= 0 and first - dates[previous] <= MAX_WEIGHT_AGE and weights[dates[previous]]
            if not carried and not any(weights[d] for d in dates[previous + 1:] if d <= end):
                continue
        if not ticker:
            ticker = listing_for(fund.isin, 'etf')
            if not ticker:
                for alias in fund.tickers:
                    known = CATALOG_BY_TICKER.get(alias)
                    if known and (known.kind != 'ETF' or known.isin != fund.isin):
                        continue
                    if alias and matching_fund({'ticker': alias}, funds) is fund:
                        ticker = alias
                        break
        sources.append(Source(position['position_id'], ticker, weights))
    return sources
