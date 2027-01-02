"""Provider sources, validated snapshot publication, and an ISIN discovery CLI.

Legacy integrations remain explicit. New providers resolve into the same Source
interface and never change saved positions. Files stay in the private workspace.
"""

import argparse
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date
from functools import partial
from hashlib import sha256
from math import fsum
from pathlib import Path
from tempfile import NamedTemporaryFile

import pandas as pd
import yaml

from portfolio_app.funds.providers import dws; from portfolio_app.funds.providers import ishares
from portfolio_app.funds.etf import FundSnapshot, delivery_stamp, load_funds, validate_constituents
from portfolio_app.funds.issuer_data import Holdings, documents_for, download
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.storage import revision as file_revision


@dataclass(frozen=True)
class Source:
    fund_id: str
    name: str
    tickers: tuple[str, ...]
    provider: str
    url: str
    parse: Callable[[bytes], tuple[date, pd.DataFrame, str]]
    proxy_source: str = ''
    asset_class: str = 'equity'
    replication: str = 'physical'
    breakdown_basis: str = 'holdings'
    product_url: str = ''
    wkn: str = ''
    summaries: dict = field(default_factory=dict)
    request_json: dict | None = None
    load_content: Callable | None = None


ECONOMIC_FUNDS = {
    'LU0290358497': ('overnight:eur-estr-plus-8.5bp', 'EUR overnight rate · Solactive €STR +8.5 Daily Total Return Index'),
    'LU1190417599': ('overnight:eur-estr', 'EUR overnight rate · ESTR Compounded Index'),
}


SOURCES = {
    'IE00B4K48X80': Source('ishares_core_msci_europe', 'iShares Core MSCI Europe UCITS ETF EUR (Acc)', (),
                          'iShares', ishares.holdings_url('251861'), ishares.parse_holdings_json),
    'DE0002635307': Source('ishares_stoxx_europe_600', 'iShares STOXX Europe 600 UCITS ETF (DE)', (),
                          'iShares', ishares.holdings_url('251931', site='ch', locale='en_CH'), ishares.parse_holdings_json),
    'IE0008471009': Source('ishares_euro_stoxx_50', 'iShares Core EURO STOXX 50 UCITS ETF EUR (Dist)', (),
                          'iShares', ishares.holdings_url('251781'), ishares.parse_holdings_json),
    'DE0005933931': Source('ishares_dax', 'iShares Core DAX UCITS ETF (DE)', (),
                          'iShares', ishares.holdings_url('251464'), ishares.parse_holdings_json),
    'IE0005042456': Source('ishares_ftse_100', 'iShares Core FTSE 100 UCITS ETF GBP (Dist)', (),
                          'iShares', ishares.holdings_url('251795'), ishares.parse_holdings_json),
    'IE00BJ0KDQ92': Source('xtrackers_world', 'Xtrackers MSCI World UCITS ETF 1C', ('XDWD.L', 'XDWD.DE'),
                          'Xtrackers', dws.SOURCE, dws.parse_holdings),
    'IE00BKM4GZ66': Source('ishares_em_imi', 'iShares Core MSCI EM IMI UCITS ETF', ('EIMI.L', 'IS3N.DE'),
                          'iShares', ishares.holdings_url('264659'), ishares.parse_holdings_json),
    'LU1681041460': Source('amundi_europe_momentum', 'Amundi MSCI Europe Momentum UCITS ETF', ('MCEU.PA',),
                          'iShares', ishares.download_url('272019'), ishares.parse_holdings,
                          'iShares Edge MSCI Europe Momentum Factor UCITS ETF; same-index proxy, not Amundi holdings'),
}


def source_for(fund: FundSnapshot, fetch=download) -> Source | None:
    # An explicit manual source must not fall back to the legacy ISIN registry.
    if fund.provider == 'manual':
        return None
    if fund.provider and fund.product_url:
        from portfolio_app.funds.etf_discovery import source_from_url
        return source_from_url(fund.product_url, fetch, expected_isin=fund.isin)[1]
    return SOURCES.get(fund.isin)


def _publication(raw):
    """Identify normalized holdings and any basket independently of a later alias edit."""
    return tuple(raw.get(key) for key in ('as_of', 'holdings_file', 'basket_file', 'provider', 'source',
                                         'proxy_source', 'asset_class', 'replication', 'breakdown_basis'))


def _mounted(fund, raw):
    return {fund.manifest_path.parent / raw[key]: revision
            for key, revision in (('holdings_file', fund.holdings_revision), ('basket_file', fund.basket_revision))
            if raw.get(key)}


def _stamp(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def capture_files(fund, prior):
    """Distinguish a pre-existing damaged CSV from an edit during a download."""
    if fund.manifest_revision and (not prior or sha256(prior).hexdigest() != fund.manifest_revision):
        raise DataError('ETF configuration changed. Please reload before updating.')
    raw = yaml.safe_load(prior) if prior else {}
    if not isinstance(raw, dict):
        raise DataError('Invalid ETF configuration.')
    mounted = _mounted(fund, raw)
    # An in-place edit can preserve both length and the filesystem timestamp.
    return {path: (_stamp(path), file_revision(path)) for path in mounted}


def _verify_files(mounted, captured, payloads):
    versions = {path: _stamp(path) for path in mounted}
    contents = {path: path.read_bytes() if stamp else None for path, stamp in versions.items()}
    digests = {path: sha256(body).hexdigest() if body is not None else None for path, body in contents.items()}
    if captured is not None and captured != {path: (versions[path], digests[path]) for path in mounted}:
        raise DataError('ETF holdings or basket changed during download. Please reload before updating.')
    for path, revision in mounted.items():
        if revision and digests[path] != revision:
            # Only repair files already damaged at fetch time, and only
            # when the validated issuer response reproduces their exact bytes.
            if captured is not None and any(dest == path and sha256(body).hexdigest() == revision
                                            for dest, body in payloads):
                continue
            raise DataError('ETF holdings or basket changed. Please reload before updating.')
    return versions, contents


def _preserve_csv(path, original):
    """A content-addressed CSV may have been corrected in place."""
    folder = path.parent / '.backups'
    folder.mkdir(exist_ok=True)
    backup = folder / f'{sha256(original).hexdigest()}.csv'
    if not backup.exists():
        with backup.open('xb') as handle:
            handle.write(original)
    if backup.read_bytes() != original:
        raise DataError('Could not preserve the previous ETF file.')


def _check_installation(fund, manifest, *, installing):
    """Discovery and manual setup can choose different names for one fund."""
    for path in manifest.parent.glob('*.yaml'):
        if path == manifest:
            if installing:
                raise DataError('ETF configuration changed. Please reload before updating.')
            continue
        try:
            raw = yaml.safe_load(path.read_bytes())
            conflict = raw['isin'].upper() == fund.isin or raw['fund_id'] == fund.fund_id
            wkn = raw.get('wkn', '').strip().upper()
        except (OSError, KeyError, TypeError, AttributeError, ValueError, yaml.YAMLError) as exc:
            raise DataError('Could not verify existing ETF identities. Please reload before updating.') from exc
        if conflict:
            raise DataError('ETF configuration changed. Please reload before updating.')
        if wkn and wkn == fund.wkn.strip().upper():
            raise DataError('The WKN belongs to another fund. Review the position identifiers.')


def publish_snapshot(fund: FundSnapshot, frame: pd.DataFrame, stamp: date, *, source: Source | None = None,
                     notes: str = '', basket: pd.DataFrame | None = None, prior: bytes | None = None,
                     today: date | None = None, retrieved_at: str = '', captured=None) -> FundSnapshot:
    """Publish validated CSVs before switching the manifest; preserve prior files."""
    if fund.manifest_path is None:
        raise DataError('A private snapshot destination is required')
    if stamp < fund.as_of or stamp > (today or date.today()):
        raise DataError('Provider returned an older or future snapshot; keeping the previous holdings')
    manifest = fund.manifest_path
    raw = yaml.safe_load(prior) if prior else {
        'fund_id': fund.fund_id, 'name': fund.name, 'isin': fund.isin, 'tickers': list(fund.tickers),
    }
    if prior == b'' or not isinstance(raw, dict) or str(raw.get('isin', '')).upper() != fund.isin:
        raise DataError('ETF configuration changed; reload before updating')
    if prior is not None and (str(raw.get('as_of')) != fund.as_of.isoformat() or
                              (fund.manifest_revision and sha256(prior).hexdigest() != fund.manifest_revision)):
        raise DataError('ETF configuration changed; reload before updating')
    mounted = _mounted(fund, raw)
    prior_ids = {r.isin: r.constituent_id for r in fund.constituents.itertuples() if r.isin}
    frame = frame.copy()
    frame['constituent_id'] = [prior_ids.get(r.isin, r.constituent_id) if r.isin else r.constituent_id for r in frame.itertuples()]
    from portfolio_app.funds.fund_summary import with_maturity
    frame = with_maturity(validate_constituents(frame), stamp)
    updated = replace(fund, as_of=stamp, constituents=frame, notes=notes, basket=basket, basket_revision='')
    if source:
        if fund.wkn and source.wkn and fund.wkn != source.wkn:
            raise DataError('Provider WKN conflicts with the saved fund identity; review the snapshot.')
        updated = replace(updated, source=source.url, equity_fund=source.asset_class == 'equity',
                          proxy_source=source.proxy_source, provider=source.provider, product_url=source.product_url,
                          asset_class=source.asset_class, replication=source.replication,
                          breakdown_basis='proxy' if source.proxy_source else source.breakdown_basis,
                          summaries=source.summaries, wkn=source.wkn or fund.wkn,
                          tickers=tuple(dict.fromkeys((*fund.tickers, *source.tickers))))
    previous_publication = _publication(raw)
    new_wkn = updated.wkn and updated.wkn != raw.get('wkn')
    payloads = []
    if prior and stamp > date.fromisoformat(str(raw['as_of'])):
        # Keep the effective (possibly corrected) revision for each past holdings date.
        # Orphaned CSVs alone cannot establish the fund or its replication method.
        previous = manifest.parent / raw['holdings_file']
        try:
            content = previous.read_bytes() if previous.resolve().is_relative_to(manifest.parent.resolve()) else None
        except FileNotFoundError:
            content = None
        entry = {'physical': False, 'equity': False}
        if content is not None:
            digest = sha256(content).hexdigest()
            prefix = f'{manifest.stem}-holdings_file-{raw["as_of"]}-'
            filename = f'{prefix}{digest[:12]}.csv'
            # A damaged versioned file cannot establish the previous weights.
            if previous.name == filename or not previous.name.startswith(prefix):
                if previous.name != filename:
                    payloads.append((manifest.parent / filename, content))
                entry = dict(file=filename, sha256=digest,
                             equity=bool(raw.get('equity_fund') or raw.get('asset_class') == 'equity'),
                             physical=raw.get('breakdown_basis', 'holdings') == 'holdings' and
                             not raw.get('proxy_source') and raw.get('replication', '') in ('', 'physical'))
                if raw.get('retrieved_at'):
                    entry.update(retrieved_at=raw['retrieved_at'], provider=raw.get('provider', ''), source=raw['source'])
        raw.setdefault('holdings_history', {})[str(raw['as_of'])] = entry
    for key, table in [('holdings_file', frame), ('basket_file', basket)]:
        if table is None:
            raw.pop(key, None)
            continue
        csv = validate_constituents(table, allow_signed=key == 'basket_file').to_csv(
            index=False, lineterminator='\n').encode('utf-8')
        revision = sha256(csv).hexdigest()
        if key == 'holdings_file':
            updated = replace(updated, holdings_revision=revision)
        else:
            updated = replace(updated, basket_revision=revision)
        filename = f'{manifest.stem}-{key}-{stamp}-{revision[:12]}.csv'
        raw[key] = filename
        payloads.append((manifest.parent / filename, csv))
    raw.update(as_of=stamp.isoformat(), tickers=list(updated.tickers))
    for key in ('source', 'equity_fund', 'proxy_source', 'notes', 'provider', 'product_url', 'asset_class',
                'replication', 'breakdown_basis', 'wkn', 'summaries'):
        raw[key] = getattr(updated, key)
    # Preserve the first delivery of the saved publication. The coordinator
    # records later check times independently. A manual import has no delivery.
    if updated.provider == 'manual':
        retrieved_at = ''
    elif previous_publication == _publication(raw) and raw.get('retrieved_at'):
        retrieved_at = raw['retrieved_at']
    if retrieved_at:
        raw['retrieved_at'] = delivery_stamp(retrieved_at)
    else:
        raw.pop('retrieved_at', None)
    updated = replace(updated, retrieved_at=raw.get('retrieved_at', ''))
    manifest_bytes = yaml.safe_dump(raw, sort_keys=False).encode('utf-8')
    payloads.append((manifest, manifest_bytes))
    from portfolio_app.workspace.workspace_lock import workspace_lock
    with workspace_lock(manifest.parent.parent):
        manifest.parent.mkdir(parents=True, exist_ok=True)
        if prior is None or new_wkn:
            _check_installation(updated, manifest, installing=prior is None)
        versions, mounted_bytes = _verify_files(mounted, captured, payloads)
        staged = []
        try:
            for destination, payload in payloads:
                # Preserve the file revision used by mounted views. A changed
                # manifest must still pass the optimistic write check below.
                previous = (mounted_bytes[destination] if destination in mounted_bytes else
                            destination.read_bytes() if destination.exists() else None)
                if any(_stamp(path) != version for path, version in versions.items()):
                    raise DataError('ETF holdings or basket changed during publication. Please reload before updating.')
                if destination == manifest and previous != prior:
                    raise DataError('ETF configuration changed during download; reload before updating')
                if previous == payload:
                    continue
                if previous is not None and destination != manifest:
                    _preserve_csv(destination, previous)
                with NamedTemporaryFile(mode='wb', dir=manifest.parent, suffix='.tmp', delete=False) as handle:
                    staged.append(Path(handle.name))
                    handle.write(payload)
                if any(_stamp(path) != version for path, version in versions.items()):
                    raise DataError('ETF holdings or basket changed during publication. Please reload before updating.')
                if (destination.read_bytes() if destination.exists() else None) != previous:
                    raise DataError('ETF configuration changed during download; reload before updating')
                staged[-1].replace(destination)
                if destination in versions:
                    versions[destination] = _stamp(destination)
        finally:
            for path in staged:
                path.unlink(missing_ok=True)
    return replace(updated, manifest_revision=sha256(manifest_bytes).hexdigest())


def record_aliases(fund: FundSnapshot, source: Source) -> FundSnapshot:
    """Attach issuer-verified identifiers to an existing snapshot, without changing its composition."""
    if fund.wkn and source.wkn and fund.wkn != source.wkn:
        raise DataError('Provider WKN conflicts with the saved fund identity; review the snapshot.')
    tickers = tuple(dict.fromkeys((*fund.tickers, *source.tickers)))
    wkn = source.wkn or fund.wkn
    if tickers == fund.tickers and wkn == fund.wkn:
        return fund
    prior = fund.manifest_path.read_bytes()
    updated = replace(fund, tickers=tickers, wkn=wkn)
    return publish_snapshot(updated, fund.constituents, fund.as_of, notes=fund.notes, basket=fund.basket,
                            prior=prior, retrieved_at=fund.retrieved_at)


def check_refresh_coverage(fund: FundSnapshot, stamp: date, frame, basket=None):
    """Avoid silently replacing same-date issuer evidence with a partial export.

    Reviewed imports use publish_snapshot directly. A different portfolio
    date can have different holdings, weights and disclosure conventions.
    """
    if stamp != fund.as_of:
        return
    if fsum(frame['weight']) + 1e-12 < fsum(fund.constituents['weight']):
        raise DataError('Issuer coverage decreased for the same date. Keeping the previous holdings. '
                        'Review the new breakdown before importing it.')
    if fund.basket is not None and not fund.basket.empty and (basket is None or basket.empty):
        raise DataError('The issuer export omitted the saved substitute basket for this date.')


def refresh_snapshot(fund: FundSnapshot, *, fetch: Callable[[str], bytes] | None = None,
                     today: date | None = None, source: Source | None = None) -> FundSnapshot:
    fetch = documents_for(fetch or download)
    if fund.manifest_path is None:
        raise DataError('No configured provider integration for this ETF')
    prior = fund.manifest_path.read_bytes() if fund.manifest_path.exists() else None
    captured = capture_files(fund, prior)
    source = source or source_for(fund, fetch)
    if source is None:
        raise DataError('No configured provider integration for this ETF')
    stamp, frame, notes, basket = retrieve_snapshot(fund.isin, source, fetch)
    check_refresh_coverage(fund, stamp, frame, basket)
    return publish_snapshot(fund, frame, stamp, source=source, notes=notes, basket=basket, prior=prior,
                            today=today, retrieved_at=fetch.retrieved_at, captured=captured)


def retrieve_snapshot(isin: str, source: Source, fetch=download):
    basis = 'proxy' if source.proxy_source else source.breakdown_basis
    fetch = partial(documents_for(fetch).holdings, Holdings(isin, source.provider, source.url, basis))
    if source.load_content is not None:
        content = source.load_content(fetch)
    else:
        content = fetch(source.url) if source.request_json is None else fetch(source.url, json_body=source.request_json)
    stamp, frame, notes = source.parse(content)
    basket = None
    if source.breakdown_basis == 'economic':
        if isin not in ECONOMIC_FUNDS:
            raise DataError('No verified economic interpretation for this synthetic ETF')
        basket = frame if not frame.empty else None
        identity, name = ECONOMIC_FUNDS[isin]
        frame = pd.DataFrame([dict(constituent_id=identity,
            name=name, ticker='', isin='', weight=1.,
            instrument_type='overnight_rate', exposure_kind='non_equity', market_currency='EUR')])
        notes = ('Economic exposure represents the overnight-rate benchmark, not a deposit or a portfolio of bonds. '
                 'Substitute basket securities are excluded from portfolio allocation. ' + notes)
    return stamp, frame, notes, basket


def install_snapshot(directory: Path, isin: str, *, fetch: Callable[[str], bytes] | None = None,
                     source: Source | None = None, today: date | None = None, product_url: str = '') -> FundSnapshot:
    """Discover and install a fund without changing any source position."""
    isin = isin.strip().upper()
    fetch = documents_for(fetch or download)
    existing = next((f for f in load_funds(directory) if f.isin == isin), None)
    if existing and not product_url and source is None:
        return refresh_snapshot(existing, fetch=fetch, today=today)
    if source is None:
        from portfolio_app.funds.etf_discovery import Discovery
        isin, source = Discovery(fetch).resolve({'isin': isin}, product_url=product_url)
    path = directory / f'{source.fund_id}.yaml'
    if existing is None and path.exists():
        raise DataError('A different fund already uses this manifest name')
    fund = existing or FundSnapshot(source.fund_id, source.name, isin, source.tickers, date.min, source.url,
                                    pd.DataFrame(columns=['isin', 'constituent_id']), path)
    return refresh_snapshot(fund, fetch=fetch, today=today, source=source)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('isin')
    parser.add_argument('--product-url', default='')
    parser.add_argument('--data-dir', type=Path, required=True)
    args = parser.parse_args()
    from portfolio_app.funds.etf_setup import snapshot_writer
    with snapshot_writer(args.data_dir):
        fund = install_snapshot(args.data_dir / 'etfs', args.isin, product_url=args.product_url)
    print(f'{fund.name}: {len(fund.constituents)} components, dated {fund.as_of}' + (' (proxy)' if fund.proxy_source else ''))


if __name__ == '__main__':
    main()
