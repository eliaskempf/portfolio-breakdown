"""Invented six-year savings plan with monthly whole-fund holdings evidence."""
from datetime import date
from hashlib import sha256
import os

import pandas as pd
import pytest
import yaml

from portfolio_app.exposure import contribution_sources as history
from portfolio_app.exposure.contribution_lifetime import since_first_purchase
from portfolio_app.funds.etf import load_funds
from portfolio_app.ledger.security_history import SecurityBook, SecurityEvent


def broad_fund(directory):
    months = [d.date() for d in pd.date_range('2019-01-01', '2024-12-01', freq='MS')]
    size = 1600
    header = 'constituent_id,name,ticker,yahoo_ticker,isin,instrument_type,weight\n'
    rest = ''.join(f'c{i},Invented {i},FAKE{i},FAKE{i},,equity,0.000625\n' for i in range(2, size))
    archived = {}
    weights = []
    for i, month in enumerate(months):
        weight = .0004 + i * .000001
        weights.append(weight)
        contents = (header + f'c0,Invented 0,FAKE0,FAKE0,,equity,{weight:.6f}\n'
                    + f'c1,Invented 1,FAKE1,FAKE1,,equity,{.00125 - weight:.6f}\n' + rest).encode()
        digest = sha256(contents).hexdigest()
        filename = f'invented-{month}-{digest[:12]}.csv'
        (directory / filename).write_bytes(contents)
        if i < len(months) - 1:
            archived[str(month)] = dict(file=filename, sha256=digest, equity=True, physical=True)
    (directory / 'invented.yaml').write_text(yaml.safe_dump(dict(
        fund_id='invented', name='Invented global fund', isin='ZZ0000000001', tickers=['FAKEFUND'],
        as_of=str(months[-1]), source='synthetic', holdings_file=filename, equity_fund=True,
        holdings_history=archived)))
    positions = pd.DataFrame([dict(name='Invented global fund', position_id='fund', id='fund',
                                   isin='ZZ0000000001', ticker='FAKEFUND', instrument_type='etf')])
    return months, weights, positions, load_funds(directory)


class InventedMarket:
    def unit_splits(self, listing, start, end):
        return start, end, {}, set()

    def fx(self, unit, day):
        assert unit == 'EUR'
        return 1.

    def price(self, symbol, day):
        assert symbol == 'FAKEFUND'
        return 100.

    def change(self, symbol, opening, closing):
        assert symbol == 'FAKE0'
        return .001


def test_six_year_global_etf_savings_plan_shares_verified_archives_across_stocks(tmp_path, monkeypatch):
    months, weights, positions, funds = broad_fund(tmp_path)
    archive = history.ContributionArchive()
    end = date(2024, 12, 31)
    validated = []
    original = history.validate_constituents
    def validate(frame):
        validated.append(len(frame))
        return original(frame)
    monkeypatch.setattr(history, 'validate_constituents', validate)

    def sources(asset, start):
        return history.contribution_sources(asset, positions, positions, funds, start, end, archive=archive)
    events = [SecurityEvent('open', 'opening', str(months[0]), quantity=0)]
    for i, month in enumerate(months):
        events.append(SecurityEvent(f'buy-{i}', 'buy', str(month), sequence=1, quantity=3, price=100, currency='EUR'))
    book = SecurityBook('fund', 'fund', ('1', '', ''), records=tuple(events), active_ids=tuple(e.id for e in events))
    result = since_first_purchase(sources('c0', months[0]), [book], end, InventedMarket())['fund']
    expected_gain = sum((last - first).days * .001 * 100 * 3 * (i+1) * weight
                        for i, (first, last, weight) in enumerate(zip(months, [*months[1:], end], weights)))
    assert result.gain.amount == pytest.approx(expected_gain)
    assert result.cost == pytest.approx(sum(weights) * 300)
    assert result.return_on_cost == pytest.approx(expected_gain / (sum(weights) * 300))
    assert validated == [1600] * (len(months) - 1)
    for start in (months[0], months[-12], months[-2]):
        source, = sources('c1599', start)
        assert source.weights[start][0].listing == 'FAKE1599'
        assert source.weights[start][0].fraction == .000625
    assert len(validated) == len(months) - 1

    # Change bytes in place, keep the same length and restore mtime. A newer
    # checksum check still detects the changed file on all platforms.
    receipt = yaml.safe_load(funds[0].manifest_path.read_bytes())['holdings_history'][str(months[0])]
    path = tmp_path / receipt['file']
    contents = path.read_bytes()
    stat = path.stat()
    path.write_bytes(contents.replace(b'FAKE0,', b'FAKE9,'))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert sources('c0', months[0])[0].weights[months[0]] is None
    path.write_bytes(contents)
    assert sources('c0', months[0])[0].weights[months[0]][0].listing == 'FAKE0'
    assert len(validated) == len(months) - 1
    # A changed manifest receipt cannot reuse the former digest for an unchanged CSV.
    manifest = funds[0].manifest_path
    manifest.write_bytes(manifest.read_bytes().replace(receipt['sha256'].encode(), b'f' * 64))
    funds = load_funds(tmp_path)
    assert sources('c0', months[0])[0].weights[months[0]] is None


def test_warm_stock_projection_survives_frame_eviction_and_respects_reviewed_links(tmp_path, monkeypatch):
    from dataclasses import replace
    months, _, positions, funds = broad_fund(tmp_path)
    archive = history.ContributionArchive(budget=1)
    validated = []
    original = history.validate_constituents
    def validate(frame):
        validated.append(len(frame))
        return original(frame)
    monkeypatch.setattr(history, 'validate_constituents', validate)

    def stock(asset, selected_funds):
        source, = history.contribution_sources(asset, positions, positions, selected_funds,
                                               months[-4], months[-1], archive=archive)
        return source.weights[months[-4]]
    assert stock('c0', funds)[0].listing == 'FAKE0'
    reads = len(validated)
    assert reads >= 3
    assert stock('c0', funds)[0].listing == 'FAKE0'
    assert len(validated) == reads

    current = funds[0].constituents.copy()
    current.loc[current.constituent_id.eq('c0'), ['analysis_asset_id', 'analysis_asset_name']] = ['issuer', 'Invented issuer']
    current['analysis_asset_id'] = current.analysis_asset_id.fillna('')
    current['analysis_asset_name'] = current.analysis_asset_name.fillna('')
    reviewed = [replace(funds[0], constituents=current)]
    assert history.contribution_sources('c0', positions, positions, reviewed,
                                        months[-4], months[-1], archive=archive) == []
    assert stock('issuer', reviewed)[0].listing == 'FAKE0'
    assert len(validated) > reads


def test_oversized_snapshot_is_validated_each_time_without_exceeding_cache_budget(tmp_path):
    contents = b'constituent_id,name,ticker,isin,weight\na,Invented Alpha,FAKEA,,1\n'
    path = tmp_path / 'invented.csv'
    path.write_bytes(contents)
    digest = sha256(contents).hexdigest()
    archive = history.ContributionArchive(budget=1)
    def identity(frame):
        return frame

    first = archive.project(path, digest, identity)
    second = archive.project(path, digest, identity)
    assert first.equals(second) and first is not second
    assert archive.project(path, '0' * 64, identity) is None
    assert archive.project(tmp_path / 'missing.csv', digest, identity) is None


def test_recent_etf_plan_loads_disclosures_only_from_its_first_selected_purchase(tmp_path, monkeypatch):
    months, _, positions, funds = broad_fund(tmp_path)
    archive = history.ContributionArchive()
    visited = []
    original = archive.project
    def track(path, *args):
        visited.append(path)
        return original(path, *args)
    monkeypatch.setattr(archive, 'project', track)
    # The same ETF is held through two accounts with different inception dates.
    second = positions.assign(position_id='second')
    selected = pd.concat([positions, second])
    end = date(2024, 12, 31)
    dates = {'fund': months[-1], 'second': months[-2], 'unrelated': months[0]}
    sources = history.contribution_sources('c0', selected, selected, funds, months[0], end,
                                          archive=archive, first_purchases=dates)
    assert len(visited) == 2  # One prior snapshot within 31 days, one November snapshot.
    assert sorted(sources[0].weights) == months[-3:]
    assert sources[1].weights is sources[0].weights
