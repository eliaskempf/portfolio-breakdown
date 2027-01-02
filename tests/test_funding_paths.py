"""A duplicate can rerun saved studies independently of the original working files."""
from contextlib import closing
from dataclasses import asdict
import json
from pathlib import Path
import subprocess
import sys

import pytest

from portfolio_app.demo_data.demo import create_demo_data
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.studies.futures_funding import FundingPolicy, FundingStudy
from portfolio_app.studies.futures_funding_data import (
    SETTINGS_FILE, load_funding_history, load_funding_settings, save_funding_settings,
)
from portfolio_app.workspace.backup import commit_restore, create_backup, inspect_backup
from portfolio_app.workspace.portfolio_files import duplicate, _portfolio_paths
from portfolio_app.workspace.workspace import inventory

STUDY = FundingStudy(900., FundingPolicy(500.), (FundingPolicy(300.),))


def write_history(path, value):
    if path.suffix == '.csv':
        path.write_text(f'date,eur_index\n2025-01-02,100\n2025-01-03,{value}\n')
    else:
        path.write_text(json.dumps(dict(version=1, ticker='SYNTH', currency='EUR',
                                        dates=['2025-01-02', '2025-01-03'], prices=[100, value])))


def saved_history(folder):
    (study, path), _ = load_funding_settings(folder)
    assert study == STUDY
    return Path(path), load_funding_history(path).prices.iloc[-1]


@pytest.mark.parametrize('name', ['futures-return-history.json', 'funding-history.csv'])
@pytest.mark.parametrize('legacy', [True, False])
def test_local_history_follows_its_workspace(tmp_path, name, legacy):
    original = create_demo_data(tmp_path / 'original')
    write_history(original / name, 121)
    if legacy:
        raw = dict(version=1, study=asdict(STUDY), history_path=str(original / name), extra='retained')
        (original / SETTINGS_FILE).write_text(json.dumps(raw))
    else:
        save_funding_settings(original, STUDY, original / name, None)
        assert json.loads((original / SETTINGS_FILE).read_bytes())['history_path'] == 'workspace://' + name
    before = inventory(original)
    clone = tmp_path / 'copy'
    duplicate(original, clone)
    assert inventory(original) == before
    if legacy:
        assert json.loads((clone / SETTINGS_FILE).read_bytes())['extra'] == 'retained'
    else:
        assert (original / SETTINGS_FILE).read_bytes() == (clone / SETTINGS_FILE).read_bytes()
    write_history(original / name, 152)
    assert saved_history(clone) == (clone / name, 121)
    assert saved_history(original) == (original / name, 152)
    if name.endswith('.csv'):
        assert name not in _portfolio_paths(original)  # Imports are outside the deletion scope.
    with closing(inspect_backup(create_backup(clone))) as draft:
        target = commit_restore(draft, tmp_path / 'restored', clone)
    assert saved_history(target) == (target / name, 121)
    assert inventory(target) == inventory(clone)


def test_user_selected_external_history_keeps_its_identity(tmp_path):
    original = create_demo_data(tmp_path / 'original')
    external = tmp_path / 'funding-history.csv'
    write_history(external, 145)
    write_history(original / external.name, 121)
    save_funding_settings(original, STUDY, str(external), None)
    copied = tmp_path / 'duplicate'
    duplicate(original, copied)
    assert (original / SETTINGS_FILE).read_bytes() == (copied / SETTINGS_FILE).read_bytes()
    assert saved_history(copied) == (external, 145)
    assert not (copied / external.name).exists()


@pytest.mark.parametrize('invalid', ['../funding-history.csv', '/tmp/other.json', 'unknown.csv'])
def test_workspace_history_reference_cannot_name_another_file(tmp_path, invalid):
    raw = dict(version=1, study=asdict(STUDY), history_path='workspace://' + invalid)
    (tmp_path / SETTINGS_FILE).write_text(json.dumps(raw))
    with pytest.raises(DataError, match='funding-study'):
        load_funding_settings(tmp_path)


@pytest.mark.parametrize('kind', ['is_symlink', 'is_junction'])
def test_link_check_never_opens_the_target(tmp_path, monkeypatch, kind):
    source = tmp_path / 'funding-history.csv'
    save_funding_settings(tmp_path, STUDY, source, None)
    original = getattr(Path, kind)
    monkeypatch.setattr(Path, kind, lambda p: p == source or original(p))
    with pytest.raises(DataError, match='link'):
        load_funding_settings(tmp_path)


def test_link_cannot_replace_the_referenced_input(tmp_path):
    source = tmp_path / 'funding-history.csv'
    save_funding_settings(tmp_path, STUDY, source, None)
    if sys.platform == 'win32':
        # A local directory junction requires no symlink privilege.
        (tmp_path / 'target').mkdir()
        subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', source.name, 'target'],
                       cwd=tmp_path, check=True, capture_output=True)
        assert source.is_junction()
    else:
        source.symlink_to(tmp_path / 'unrelated.csv')
        assert source.is_symlink()
    with pytest.raises(DataError, match='link'):
        load_funding_settings(tmp_path)
