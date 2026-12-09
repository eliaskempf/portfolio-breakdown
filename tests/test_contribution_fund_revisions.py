"""Revisions of explicitly invented ETF disclosures in the contribution view."""
from dataclasses import replace
from datetime import date

import pandas as pd
import yaml
import pytest

from portfolio_app.exposure.contribution_sources import ContributionArchive, dated_weights
from portfolio_app.funds.etf import FundCatalog, FundSnapshot, load_funds
from portfolio_app.funds.etf_sources import publish_snapshot
from portfolio_app.portfolio.holdings import DataError


def first_disclosure(directory):
    frame = pd.DataFrame([{'name': 'Invented equity', 'constituent_id': 'example',
                           'ticker': 'EXAMPLE', 'isin': '', 'weight': .4}])
    snapshot = FundSnapshot('invented', 'Invented equity fund', 'ZZ0000000000', (), date.min,
                            'synthetic', frame, directory / 'fund.yaml', equity_fund=True)
    return publish_snapshot(snapshot, frame, date(2025, 1, 2))


def test_same_date_correction_invalidates_mounted_weights_and_publishers(tmp_path):
    published = first_disclosure(tmp_path)
    loaded, = load_funds(tmp_path)
    assert loaded.manifest_revision == published.manifest_revision
    archive = ContributionArchive()

    def weights(fund):
        return dated_weights(fund, fund.as_of, fund.as_of,
                             lambda frame: frame.weight.iloc[0], archive)[fund.as_of]

    assert weights(loaded) == .4
    corrected = publish_snapshot(loaded, loaded.constituents.assign(weight=.6), loaded.as_of,
                                 prior=loaded.manifest_path.read_bytes())
    for stale in (published, loaded):
        with pytest.raises(DataError, match='Reopen Exposure'):
            weights(stale)
        # A caller starting a second refresh can already see the current manifest
        # while holding the older parsed frame, even for an identical holdings date.
        with pytest.raises(DataError, match='reload before updating'):
            publish_snapshot(stale, stale.constituents, stale.as_of, prior=stale.manifest_path.read_bytes())
    reopened, = load_funds(tmp_path)
    assert weights(reopened) == weights(corrected) == .6


def test_editing_a_manual_csv_invalidates_mounted_weights_without_a_manifest_change(tmp_path, monkeypatch):
    from pathlib import Path
    from portfolio_app.interface.shared import input_cache

    directory = tmp_path / 'etfs'
    directory.mkdir()
    monkeypatch.setattr(input_cache.st, 'session_state', {})
    published = first_disclosure(directory)
    manifest = published.manifest_path
    raw = yaml.safe_load(manifest.read_bytes())
    original = directory / raw['holdings_file']
    manual = directory / 'manual.csv'
    original.rename(manual)
    raw['holdings_file'] = manual.name
    manifest.write_text(yaml.safe_dump(raw))

    catalog = FundCatalog()
    mounted, = catalog.load(directory)
    session_revision = input_cache.fund_sources(tmp_path)
    archive = ContributionArchive()

    def weight(snapshot):
        return dated_weights(snapshot, snapshot.as_of, snapshot.as_of,
                             lambda frame: frame.weight.item(), archive)[snapshot.as_of]

    assert weight(mounted) == .4
    # Some filesystems give same-size writes in rapid succession identical timestamps.
    original_stat = Path.stat
    unchanged = manual.stat()
    monkeypatch.setattr(Path, 'stat', lambda path, *args, **kwargs: unchanged if path == manual
                        else original_stat(path, *args, **kwargs))
    manual.write_bytes(manual.read_bytes().replace(b'0.4', b'0.6'))
    with pytest.raises(DataError, match='Reopen Exposure'):
        weight(mounted)
    with pytest.raises(DataError, match='reload before updating'):
        publish_snapshot(mounted, mounted.constituents, mounted.as_of, prior=manifest.read_bytes())
    reopened, = catalog.load(directory)
    assert weight(reopened) == .6
    assert input_cache.fund_sources(tmp_path) != session_revision


def test_empty_prior_manifest_cannot_replace_the_disclosure(tmp_path):
    published = first_disclosure(tmp_path)
    published.manifest_path.write_bytes(b'')
    with pytest.raises(DataError, match='reload before updating'):
        publish_snapshot(published, published.constituents, published.as_of, prior=b'')
    assert published.manifest_path.read_bytes() == b''


def test_stale_snapshot_cannot_roll_back_newer_published_date(tmp_path):
    stale = first_disclosure(tmp_path)
    current = publish_snapshot(stale, stale.constituents, date(2025, 2, 3),
                               prior=stale.manifest_path.read_bytes())
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    for previous in (stale, replace(stale, manifest_revision='')):
        with pytest.raises(DataError, match='reload before updating'):
            publish_snapshot(previous, previous.constituents, date(2025, 1, 15),
                             prior=current.manifest_path.read_bytes())
    assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    reopened, = load_funds(tmp_path)
    assert reopened.as_of == current.as_of


@pytest.mark.parametrize('bad_csv', [b'constituent_id,name,ticker,isin,weight\nex,"unclosed',
                                     b'constituent_id,name,ticker,isin,weight\nex,Example,EX,,8.0\n',
                                     b'\xff\xfe\xff'])
def test_invalid_historical_csv_limits_only_its_own_disclosure(tmp_path, bad_csv):
    from hashlib import sha256
    from portfolio_app.exposure.stock_contribution import Source, Weight, opening_weights

    first = first_disclosure(tmp_path)
    middle = publish_snapshot(first, first.constituents.assign(weight=.5), date(2025, 1, 6),
                              prior=first.manifest_path.read_bytes())
    last = publish_snapshot(middle, middle.constituents.assign(weight=.6), date(2025, 1, 13),
                            prior=middle.manifest_path.read_bytes())
    path = last.manifest_path
    raw = yaml.safe_load(path.read_text())
    entry = raw['holdings_history'][middle.as_of.isoformat()]
    (path.parent / entry['file']).write_bytes(bad_csv)
    entry['sha256'] = sha256(bad_csv).hexdigest()
    path.write_text(yaml.safe_dump(raw))
    last, = load_funds(tmp_path)
    weights = dated_weights(last, first.as_of, last.as_of, lambda frame: (Weight('EXAMPLE', frame.weight.iloc[0]),),
                            ContributionArchive())
    source = Source('p', 'FUND', weights)
    assert opening_weights(source, first.as_of, sorted(weights)) == (Weight('EXAMPLE', .4),)
    assert opening_weights(source, date(2025, 1, 10), sorted(weights)) is None
    assert opening_weights(source, last.as_of, sorted(weights)) == (Weight('EXAMPLE', .6),)


def test_file_stamp_detects_same_time_replacement_without_resolving_ancestors(tmp_path, monkeypatch):
    import os
    from pathlib import Path
    from portfolio_app.interface.shared.input_cache import file_stamp

    path = tmp_path / 'synthetic.csv'
    replacement = tmp_path / 'new.csv'
    path.write_text('one')
    replacement.write_text('two')
    if not path.stat().st_ino or not replacement.stat().st_ino:
        pytest.skip('Filesystem does not supply file IDs')
    timestamp = path.stat().st_mtime_ns
    os.utime(replacement, ns=(timestamp, timestamp))
    monkeypatch.setattr(Path, 'resolve', lambda *args: pytest.fail('Unexpected path traversal'))
    original = file_stamp(path)
    assert file_stamp(path) == original
    replacement.replace(path)
    assert file_stamp(path) != original
    path.unlink()
    assert file_stamp(path) != original
